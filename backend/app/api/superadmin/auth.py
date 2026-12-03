"""Platform Super Admin authentication, TOTP MFA, and session management (/superadmin/auth/*)."""
from __future__ import annotations

import hmac
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.orm import Session

from app.api.superadmin_deps import (
    SuperAdminCtx,
    SuperAdminEnrollCtx,
    SuperAdminLogoutCtx,
)
from app.api.v1.auth import _resolve_login_credentials
from app.connectors.errors import CryptoError
from app.core.config import get_settings
from app.core.rate_limit import enforce_rate_limit, get_client_ip
from app.core.superadmin_security import (
    SUPERADMIN_MFA_ENROLL_SCOPE,
    SUPERADMIN_SCOPE,
    SuperAdminAuthError,
    decode_superadmin_token,
    encode_superadmin_access_token,
    encode_superadmin_mfa_challenge_token,
    encode_superadmin_refresh_token,
    hash_jti,
    superadmin_session_seconds_left,
)
from app.core.totp import (
    TOTP_ISSUER,
    build_otpauth_uri,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    verify_recovery_code,
    verify_totp,
)
from app.db.models.platform_admin import (
    PlatformAdmin,
    PlatformAdminMfaChallenge,
    PlatformAdminRecoveryCode,
    PlatformAdminSession,
)
from app.db.platform_session import get_platform_session_factory
from app.schemas.auth import LoginRequest
from app.services.platform_security_log import extract_request_meta, record_platform_security_event
from app.services.supabase_auth import SupabaseAuthError, SupabaseAuthService

logger = logging.getLogger("opsmind.platform.auth")

router = APIRouter(prefix="/auth", tags=["superadmin-auth"], include_in_schema=False)

_INVALID_CREDENTIALS_MSG = "Invalid Super Admin credentials"
_PROVIDER_UNAVAILABLE = "Authentication provider is temporarily unavailable"
_REFRESH_GRACE_WINDOW_SECONDS = 5
_MAX_UA_LENGTH = 256


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SuperAdminOut(_StrictModel):
    id: uuid.UUID
    email: str
    full_name: str | None = None
    last_login_at: datetime | None = None
    mfa_enabled: bool = False
    mfa_required: bool = False
    mfa_enrollment_required: bool = False
    recovery_codes_remaining: int = 0


class SuperAdminSessionOut(_StrictModel):
    admin: SuperAdminOut | None = None
    expires_in: int
    mfa_required: bool = False
    mfa_enrollment_required: bool = False


class MfaCodeRequest(_StrictModel):
    code: str = Field(min_length=4, max_length=64)


class MfaSetupOut(_StrictModel):
    otpauth_uri: str
    manual_key: str
    issuer: str
    account: str


class MfaConfirmOut(_StrictModel):
    admin: SuperAdminOut
    expires_in: int
    recovery_codes: list[str]


class MfaRecoveryCodesOut(_StrictModel):
    recovery_codes: list[str]
    recovery_codes_remaining: int


class SuperAdminSessionItemOut(_StrictModel):
    sid: uuid.UUID
    ip_address: str | None = None
    user_agent: str | None = None
    mfa: bool
    is_current: bool
    is_enrollment_only: bool
    is_expired: bool
    created_at: datetime
    last_seen_at: datetime | None = None
    expires_at: datetime
    revoked_at: datetime | None = None
    revoked_reason: str | None = None


class PaginatedSuperAdminSessionsOut(_StrictModel):
    items: list[SuperAdminSessionItemOut]
    total: int
    page: int
    page_size: int
    other_active_count: int


class RevokeSessionRequest(_StrictModel):
    reason: str = Field(min_length=3, max_length=200)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("Reason must be at least 3 non-whitespace characters")
        return cleaned


class RevokeAllSessionsRequest(RevokeSessionRequest):
    keep_current: bool = True


class RevokeAllSessionsOut(_StrictModel):
    revoked_count: int


def _truncate_ua(ua: str | None) -> str | None:
    if not ua:
        return None
    return ua[:_MAX_UA_LENGTH]


def _sa_cookie_attributes() -> dict[str, Any]:
    settings = get_settings()
    return {
        "httponly": True,
        "secure": settings.auth_cookie_secure,
        "samesite": settings.auth_cookie_samesite,
        "path": "/superadmin",
    }


def _set_sa_cookies(
    response: Response,
    *,
    access_token: str,
    access_ttl: int,
    refresh_token: str | None,
    refresh_ttl: int | None,
) -> None:
    settings = get_settings()
    opts = _sa_cookie_attributes()
    response.set_cookie(
        settings.superadmin_access_cookie_name,
        access_token,
        max_age=max(60, access_ttl),
        **opts,
    )
    if refresh_token is not None and refresh_ttl is not None:
        response.set_cookie(
            settings.superadmin_refresh_cookie_name,
            refresh_token,
            max_age=max(300, refresh_ttl),
            **opts,
        )
    else:
        response.delete_cookie(settings.superadmin_refresh_cookie_name, **opts)
    response.delete_cookie(settings.superadmin_mfa_cookie_name, **opts)


def _set_mfa_challenge_cookie(response: Response, *, token: str, ttl: int) -> None:
    settings = get_settings()
    opts = _sa_cookie_attributes()
    response.delete_cookie(settings.superadmin_access_cookie_name, **opts)
    response.delete_cookie(settings.superadmin_refresh_cookie_name, **opts)
    response.set_cookie(
        settings.superadmin_mfa_cookie_name,
        token,
        max_age=max(60, ttl),
        **opts,
    )


def _clear_sa_cookies(response: Response) -> None:
    settings = get_settings()
    opts = _sa_cookie_attributes()
    response.delete_cookie(settings.superadmin_access_cookie_name, **opts)
    response.delete_cookie(settings.superadmin_refresh_cookie_name, **opts)
    response.delete_cookie(settings.superadmin_mfa_cookie_name, **opts)


def _remaining_recovery_codes(db: Session, admin_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count(PlatformAdminRecoveryCode.id)).where(
                PlatformAdminRecoveryCode.admin_id == admin_id,
                PlatformAdminRecoveryCode.used_at.is_(None),
            )
        )
        or 0
    )


def _to_out(
    db: Session,
    admin: PlatformAdmin,
    *,
    enrollment_only: bool = False,
) -> SuperAdminOut:
    settings = get_settings()
    mfa_req = settings.superadmin_mfa_required
    return SuperAdminOut(
        id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        last_login_at=admin.last_login_at,
        mfa_enabled=bool(admin.mfa_enabled),
        mfa_required=mfa_req,
        mfa_enrollment_required=bool(enrollment_only or (mfa_req and not admin.mfa_enabled)),
        recovery_codes_remaining=_remaining_recovery_codes(db, admin.id) if admin.mfa_enabled else 0,
    )


def _to_session_item(
    row: PlatformAdminSession, *, current_sid: uuid.UUID
) -> SuperAdminSessionItemOut:
    return SuperAdminSessionItemOut(
        sid=row.sid,
        ip_address=row.ip_address,
        user_agent=row.user_agent,
        mfa=bool(row.mfa),
        is_current=(row.sid == current_sid),
        is_enrollment_only=(row.current_jti_hash is None),
        is_expired=(row.expires_at <= datetime.now(UTC)),
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        revoked_reason=row.revoked_reason,
    )


def _create_session_row(
    db: Session,
    *,
    admin: PlatformAdmin,
    ip: str | None,
    ua: str | None,
    mfa: bool,
    refresh_jti: str | None,
    ttl_seconds: int,
) -> PlatformAdminSession:
    now_dt = datetime.now(UTC)
    sid = uuid.uuid4()
    sess = PlatformAdminSession(
        sid=sid,
        admin_id=admin.id,
        current_jti_hash=hash_jti(refresh_jti) if refresh_jti else None,
        ip_address=ip,
        user_agent=_truncate_ua(ua),
        mfa=bool(mfa),
        last_seen_at=now_dt,
        expires_at=now_dt + timedelta(seconds=max(60, ttl_seconds)),
    )
    db.add(sess)
    db.flush()
    record_platform_security_event(
        db,
        action="superadmin.session_created",
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="platform_admin_session",
        target_id=str(sid),
        ip_address=ip,
        user_agent=ua,
        details={"mfa": bool(mfa), "enrollment_only": refresh_jti is None},
    )
    return sess


def _is_provider_outage(exc: SupabaseAuthError) -> bool:
    return exc.status_code >= 500 or exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS


def _sa_error_clearing_cookies(status_code: int, detail: str) -> JSONResponse:
    res = JSONResponse(status_code=status_code, content={"detail": detail})
    _clear_sa_cookies(res)
    return res


def _store_new_recovery_codes(db: Session, admin_id: uuid.UUID) -> list[str]:
    db.execute(
        delete(PlatformAdminRecoveryCode).where(PlatformAdminRecoveryCode.admin_id == admin_id)
    )
    plaintext_codes = generate_recovery_codes()
    for code in plaintext_codes:
        salt_hex, hash_hex = hash_recovery_code(code)
        db.add(
            PlatformAdminRecoveryCode(
                admin_id=admin_id,
                code_salt=salt_hex,
                code_hash=hash_hex,
            )
        )
    return plaintext_codes


@router.post("/login", response_model=SuperAdminSessionOut)
def superadmin_login(
    payload: LoginRequest,
    request: Request,
    response: Response,
) -> SuperAdminSessionOut:
    settings = get_settings()
    ip, ua = extract_request_meta(request)
    try:
        enforce_rate_limit(
            request,
            scope="superadmin:login:ip",
            limit=max(
                settings.superadmin_login_ip_rate_limit_per_minute,
                settings.superadmin_login_rate_limit_per_minute,
            ),
            settings=settings,
            fail_closed=True,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="rate_limited",
                ip_address=ip,
                user_agent=ua,
                details={"reason": "rate_limit_ip"},
            )
        raise

    email, password = _resolve_login_credentials(payload)
    try:
        enforce_rate_limit(
            request,
            scope="superadmin:login:ip_email",
            identifier=f"{get_client_ip(request)}:{email}",
            limit=settings.superadmin_login_rate_limit_per_minute,
            settings=settings,
            fail_closed=True,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="rate_limited",
                actor_email=email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "rate_limit_ip_email"},
            )
        raise

    with get_platform_session_factory()() as db, db.begin():
        admin = db.scalar(
            select(PlatformAdmin).where(
                PlatformAdmin.email == email,
                PlatformAdmin.singleton_key.is_(True),
            )
        )
        if admin is None:
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="failed",
                actor_email=email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "not_platform_admin"},
            )
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG)

        try:
            supa_data = SupabaseAuthService().login(email, password)
        except RuntimeError as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
        except SupabaseAuthError as exc:
            if _is_provider_outage(exc):
                record_platform_security_event(
                    action="superadmin.login_failed",
                    outcome="failed",
                    actor_admin_id=admin.id,
                    actor_email=email,
                    ip_address=ip,
                    user_agent=ua,
                    details={"reason": f"auth_provider_unavailable_{exc.status_code}"},
                )
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, _PROVIDER_UNAVAILABLE
                ) from None
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "invalid_credentials"},
            )
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG) from None

        supa_user = supa_data.get("user") if isinstance(supa_data.get("user"), dict) else {}
        supa_uid_raw = supa_user.get("id")
        try:
            supa_uid = uuid.UUID(str(supa_uid_raw))
        except (ValueError, TypeError):
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "invalid_provider_user"},
            )
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG) from None

        if supa_uid != admin.supabase_user_id:
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "uid_mismatch"},
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Super Admin identity mismatch")

        if SupabaseAuthService.is_user_banned(supa_user):
            record_platform_security_event(
                action="superadmin.login_failed",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "supabase_user_banned"},
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Super Admin account is suspended")

        # Branch 1: MFA is enrolled -> issue a short-lived single-use challenge cookie only.
        if admin.mfa_enabled:
            challenge_ttl = max(60, int(settings.superadmin_mfa_challenge_ttl_seconds))
            challenge = PlatformAdminMfaChallenge(
                id=uuid.uuid4(),
                admin_id=admin.id,
                attempts=0,
                max_attempts=5,
                expires_at=datetime.now(UTC) + timedelta(seconds=challenge_ttl),
            )
            db.add(challenge)
            db.flush()
            mfa_tok, mfa_ttl = encode_superadmin_mfa_challenge_token(
                admin_id=admin.id,
                supabase_user_id=admin.supabase_user_id,
                email=admin.email,
                challenge_id=challenge.id,
                settings=settings,
            )
            record_platform_security_event(
                db,
                action="superadmin.mfa_challenge_issued",
                outcome="succeeded",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                target_type="platform_admin",
                target_id=str(admin.id),
                ip_address=ip,
                user_agent=ua,
            )
            _set_mfa_challenge_cookie(response, token=mfa_tok, ttl=mfa_ttl)
            return SuperAdminSessionOut(
                admin=None,
                expires_in=mfa_ttl,
                mfa_required=True,
                mfa_enrollment_required=False,
            )

        # Branch 2: MFA is required (e.g. production) but not yet enrolled -> limited-scope session.
        if settings.superadmin_mfa_required:
            access_ttl_est = int(settings.superadmin_access_token_ttl_minutes) * 60
            sess = _create_session_row(
                db,
                admin=admin,
                ip=ip,
                ua=ua,
                mfa=False,
                refresh_jti=None,
                ttl_seconds=access_ttl_est,
            )
            access_tok, access_ttl = encode_superadmin_access_token(
                admin_id=admin.id,
                supabase_user_id=admin.supabase_user_id,
                email=admin.email,
                sid=sess.sid,
                scope=SUPERADMIN_MFA_ENROLL_SCOPE,
                mfa=False,
                settings=settings,
            )
            record_platform_security_event(
                db,
                action="superadmin.login_mfa_enrollment_required",
                outcome="succeeded",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                target_type="platform_admin",
                target_id=str(admin.id),
                ip_address=ip,
                user_agent=ua,
            )
            _set_sa_cookies(
                response,
                access_token=access_tok,
                access_ttl=access_ttl,
                refresh_token=None,
                refresh_ttl=None,
            )
            return SuperAdminSessionOut(
                admin=_to_out(db, admin, enrollment_only=True),
                expires_in=access_ttl,
                mfa_required=False,
                mfa_enrollment_required=True,
            )

        # Branch 3: MFA not enabled and not required (local dev/test default).
        admin.last_login_at = datetime.now(UTC)
        refresh_jti = uuid.uuid4().hex
        refresh_ttl_est = int(settings.superadmin_refresh_token_ttl_hours) * 3600
        sess = _create_session_row(
            db,
            admin=admin,
            ip=ip,
            ua=ua,
            mfa=False,
            refresh_jti=refresh_jti,
            ttl_seconds=refresh_ttl_est,
        )
        access_tok, access_ttl = encode_superadmin_access_token(
            admin_id=admin.id,
            supabase_user_id=admin.supabase_user_id,
            email=admin.email,
            sid=sess.sid,
            scope=SUPERADMIN_SCOPE,
            mfa=False,
            settings=settings,
        )
        refresh_tok, refresh_ttl = encode_superadmin_refresh_token(
            admin_id=admin.id,
            supabase_user_id=admin.supabase_user_id,
            email=admin.email,
            sid=sess.sid,
            jti=refresh_jti,
            mfa=False,
            settings=settings,
        )
        record_platform_security_event(
            db,
            action="superadmin.login_succeeded",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            ip_address=ip,
            user_agent=ua,
        )
        _set_sa_cookies(
            response,
            access_token=access_tok,
            access_ttl=access_ttl,
            refresh_token=refresh_tok,
            refresh_ttl=refresh_ttl,
        )
        return SuperAdminSessionOut(
            admin=_to_out(db, admin),
            expires_in=access_ttl,
            mfa_required=False,
            mfa_enrollment_required=False,
        )


@router.post("/mfa/verify", response_model=SuperAdminSessionOut)
def superadmin_mfa_verify(
    payload: MfaCodeRequest,
    request: Request,
    response: Response,
) -> SuperAdminSessionOut | JSONResponse:
    settings = get_settings()
    ip, ua = extract_request_meta(request)
    try:
        enforce_rate_limit(
            request,
            scope="superadmin:mfa:verify:ip",
            limit=settings.superadmin_mfa_verify_rate_limit_per_minute,
            settings=settings,
            fail_closed=True,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            record_platform_security_event(
                action="superadmin.mfa_verify_failed",
                outcome="rate_limited",
                ip_address=ip,
                user_agent=ua,
                details={"reason": "rate_limit_ip"},
            )
        raise

    challenge_cookie = request.cookies.get(settings.superadmin_mfa_cookie_name)
    if not challenge_cookie:
        record_platform_security_event(
            action="superadmin.mfa_verify_failed",
            outcome="failed",
            ip_address=ip,
            user_agent=ua,
            details={"reason": "missing_challenge_cookie"},
        )
        return _sa_error_clearing_cookies(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG)

    try:
        claims = decode_superadmin_token(
            challenge_cookie, expected_type="mfa_challenge", settings=settings
        )
    except SuperAdminAuthError:
        record_platform_security_event(
            action="superadmin.mfa_verify_failed",
            outcome="failed",
            ip_address=ip,
            user_agent=ua,
            details={"reason": "invalid_or_expired_challenge"},
        )
        return _sa_error_clearing_cookies(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG)

    admin_id = uuid.UUID(str(claims["admin_id"]))
    supa_uid = uuid.UUID(str(claims["sub"]))
    challenge_id = uuid.UUID(str(claims["challenge_id"]))
    now_dt = datetime.now(UTC)

    with get_platform_session_factory()() as db, db.begin():
        admin = db.scalar(
            select(PlatformAdmin).where(
                PlatformAdmin.id == admin_id,
                PlatformAdmin.supabase_user_id == supa_uid,
                PlatformAdmin.singleton_key.is_(True),
            )
        )
        challenge = db.scalar(
            select(PlatformAdminMfaChallenge)
            .where(
                PlatformAdminMfaChallenge.id == challenge_id,
                PlatformAdminMfaChallenge.admin_id == admin_id,
            )
            .with_for_update()
        )
        if (
            admin is None
            or not admin.mfa_enabled
            or not admin.mfa_secret_ciphertext
            or not admin.mfa_secret_key_id
            or challenge is None
            or challenge.consumed_at is not None
            or challenge.expires_at <= now_dt
            or challenge.attempts >= challenge.max_attempts
        ):
            record_platform_security_event(
                db,
                action="superadmin.mfa_verify_failed",
                outcome="failed",
                actor_admin_id=admin.id if admin else admin_id,
                actor_email=admin.email if admin else None,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "challenge_unavailable"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG
            )

        try:
            secret_b32 = decrypt_totp_secret(
                admin.mfa_secret_ciphertext,
                admin.mfa_secret_key_id,
                admin_id=admin.id,
            )
        except CryptoError:
            logger.error("Super Admin MFA secret decryption failed")
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "MFA verification is temporarily unavailable",
            ) from None

        matched_step = verify_totp(
            secret_b32,
            payload.code,
            last_used_step=admin.mfa_last_totp_step,
        )
        used_recovery: PlatformAdminRecoveryCode | None = None
        if matched_step is None:
            unused_codes = db.scalars(
                select(PlatformAdminRecoveryCode).where(
                    PlatformAdminRecoveryCode.admin_id == admin.id,
                    PlatformAdminRecoveryCode.used_at.is_(None),
                )
            ).all()
            for rc in unused_codes:
                if verify_recovery_code(
                    payload.code, salt_hex=rc.code_salt, hash_hex=rc.code_hash
                ):
                    used_recovery = rc
                    break

        if matched_step is None and used_recovery is None:
            challenge.attempts += 1
            invalidated = challenge.attempts >= challenge.max_attempts
            if invalidated:
                challenge.consumed_at = now_dt
            record_platform_security_event(
                db,
                action="superadmin.mfa_verify_failed",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                target_type="platform_admin",
                target_id=str(admin.id),
                ip_address=ip,
                user_agent=ua,
                details={
                    "reason": "invalid_code",
                    "attempts": challenge.attempts,
                    "challenge_invalidated": invalidated,
                },
            )
            if invalidated:
                return _sa_error_clearing_cookies(
                    status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG
                )
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": _INVALID_CREDENTIALS_MSG},
            )

        # Valid TOTP or recovery code -> consume challenge (single-use) and issue full MFA session.
        challenge.consumed_at = now_dt
        if matched_step is not None:
            admin.mfa_last_totp_step = matched_step
        if used_recovery is not None:
            used_recovery.used_at = now_dt
            record_platform_security_event(
                db,
                action="superadmin.mfa_recovery_code_used",
                outcome="succeeded",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                target_type="platform_admin",
                target_id=str(admin.id),
                ip_address=ip,
                user_agent=ua,
                details={"remaining_after_use": _remaining_recovery_codes(db, admin.id)},
            )

        admin.last_login_at = now_dt
        refresh_jti = uuid.uuid4().hex
        refresh_ttl_est = int(settings.superadmin_refresh_token_ttl_hours) * 3600
        sess = _create_session_row(
            db,
            admin=admin,
            ip=ip,
            ua=ua,
            mfa=True,
            refresh_jti=refresh_jti,
            ttl_seconds=refresh_ttl_est,
        )
        access_tok, access_ttl = encode_superadmin_access_token(
            admin_id=admin.id,
            supabase_user_id=admin.supabase_user_id,
            email=admin.email,
            sid=sess.sid,
            scope=SUPERADMIN_SCOPE,
            mfa=True,
            settings=settings,
        )
        refresh_tok, refresh_ttl = encode_superadmin_refresh_token(
            admin_id=admin.id,
            supabase_user_id=admin.supabase_user_id,
            email=admin.email,
            sid=sess.sid,
            jti=refresh_jti,
            mfa=True,
            settings=settings,
        )
        record_platform_security_event(
            db,
            action="superadmin.mfa_verify_succeeded",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            ip_address=ip,
            user_agent=ua,
            details={"method": "recovery_code" if used_recovery is not None else "totp"},
        )
        record_platform_security_event(
            db,
            action="superadmin.login_succeeded",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            ip_address=ip,
            user_agent=ua,
            details={"mfa": True},
        )
        _set_sa_cookies(
            response,
            access_token=access_tok,
            access_ttl=access_ttl,
            refresh_token=refresh_tok,
            refresh_ttl=refresh_ttl,
        )
        return SuperAdminSessionOut(
            admin=_to_out(db, admin),
            expires_in=access_ttl,
            mfa_required=False,
            mfa_enrollment_required=False,
        )


@router.post("/mfa/setup", response_model=MfaSetupOut)
def superadmin_mfa_setup(ctx: SuperAdminEnrollCtx, request: Request) -> MfaSetupOut:
    ip, ua = extract_request_meta(request)
    admin = ctx.admin
    if admin.mfa_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "MFA is already enabled for this account")

    secret_b32 = generate_totp_secret()
    try:
        ciphertext, key_id = encrypt_totp_secret(secret_b32, admin_id=admin.id)
    except CryptoError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Encryption keyring is not configured"
        ) from exc

    admin.mfa_secret_ciphertext = ciphertext
    admin.mfa_secret_key_id = key_id
    record_platform_security_event(
        ctx.db,
        action="superadmin.mfa_setup_initiated",
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="platform_admin",
        target_id=str(admin.id),
        ip_address=ip,
        user_agent=ua,
        details={"key_id": key_id},
    )
    return MfaSetupOut(
        otpauth_uri=build_otpauth_uri(secret_b32, admin.email, issuer=TOTP_ISSUER),
        manual_key=secret_b32,
        issuer=TOTP_ISSUER,
        account=admin.email,
    )


@router.post("/mfa/confirm", response_model=MfaConfirmOut)
def superadmin_mfa_confirm(
    payload: MfaCodeRequest,
    ctx: SuperAdminEnrollCtx,
    request: Request,
    response: Response,
) -> MfaConfirmOut:
    settings = get_settings()
    ip, ua = extract_request_meta(request)
    admin = ctx.admin
    if admin.mfa_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "MFA is already enabled for this account")
    if not admin.mfa_secret_ciphertext or not admin.mfa_secret_key_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "MFA setup has not been initiated")

    try:
        secret_b32 = decrypt_totp_secret(
            admin.mfa_secret_ciphertext, admin.mfa_secret_key_id, admin_id=admin.id
        )
    except CryptoError:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not decrypt pending MFA secret"
        ) from None

    matched_step = verify_totp(secret_b32, payload.code)
    if matched_step is None:
        record_platform_security_event(
            action="superadmin.mfa_enroll_failed",
            outcome="failed",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            ip_address=ip,
            user_agent=ua,
            details={"reason": "invalid_verification_code"},
        )
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG)

    now_dt = datetime.now(UTC)
    admin.mfa_enabled = True
    admin.mfa_enrolled_at = now_dt
    admin.mfa_last_totp_step = matched_step
    admin.last_login_at = now_dt

    plaintext_codes = _store_new_recovery_codes(ctx.db, admin.id)
    refresh_jti = uuid.uuid4().hex
    refresh_ttl_est = int(settings.superadmin_refresh_token_ttl_hours) * 3600
    ctx.session.mfa = True
    ctx.session.current_jti_hash = hash_jti(refresh_jti)
    ctx.session.previous_jti_hash = None
    ctx.session.previous_rotated_at = None
    ctx.session.expires_at = now_dt + timedelta(seconds=refresh_ttl_est)
    ctx.session.last_seen_at = now_dt

    access_tok, access_ttl = encode_superadmin_access_token(
        admin_id=admin.id,
        supabase_user_id=admin.supabase_user_id,
        email=admin.email,
        sid=ctx.session.sid,
        scope=SUPERADMIN_SCOPE,
        mfa=True,
        settings=settings,
    )
    refresh_tok, refresh_ttl = encode_superadmin_refresh_token(
        admin_id=admin.id,
        supabase_user_id=admin.supabase_user_id,
        email=admin.email,
        sid=ctx.session.sid,
        jti=refresh_jti,
        mfa=True,
        settings=settings,
    )
    record_platform_security_event(
        ctx.db,
        action="superadmin.mfa_enrolled",
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="platform_admin",
        target_id=str(admin.id),
        ip_address=ip,
        user_agent=ua,
        details={"recovery_codes_issued": len(plaintext_codes)},
    )
    _set_sa_cookies(
        response,
        access_token=access_tok,
        access_ttl=access_ttl,
        refresh_token=refresh_tok,
        refresh_ttl=refresh_ttl,
    )
    return MfaConfirmOut(
        admin=_to_out(ctx.db, admin),
        expires_in=access_ttl,
        recovery_codes=plaintext_codes,
    )


@router.post("/mfa/recovery-codes/regenerate", response_model=MfaRecoveryCodesOut)
def superadmin_regenerate_recovery_codes(
    payload: MfaCodeRequest,
    ctx: SuperAdminCtx,
    request: Request,
) -> MfaRecoveryCodesOut:
    ip, ua = extract_request_meta(request)
    admin = ctx.admin
    if not admin.mfa_enabled or not admin.mfa_secret_ciphertext or not admin.mfa_secret_key_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "MFA is not enabled for this account")

    try:
        secret_b32 = decrypt_totp_secret(
            admin.mfa_secret_ciphertext, admin.mfa_secret_key_id, admin_id=admin.id
        )
    except CryptoError:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not verify MFA code"
        ) from None

    matched_step = verify_totp(
        secret_b32, payload.code, last_used_step=admin.mfa_last_totp_step
    )
    if matched_step is None:
        record_platform_security_event(
            action="superadmin.mfa_recovery_regenerate_failed",
            outcome="failed",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            ip_address=ip,
            user_agent=ua,
            details={"reason": "invalid_totp_code"},
        )
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS_MSG)

    admin.mfa_last_totp_step = matched_step
    plaintext_codes = _store_new_recovery_codes(ctx.db, admin.id)
    record_platform_security_event(
        ctx.db,
        action="superadmin.mfa_recovery_codes_regenerated",
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="platform_admin",
        target_id=str(admin.id),
        ip_address=ip,
        user_agent=ua,
        details={"recovery_codes_issued": len(plaintext_codes)},
    )
    return MfaRecoveryCodesOut(
        recovery_codes=plaintext_codes,
        recovery_codes_remaining=len(plaintext_codes),
    )


@router.post("/refresh", response_model=SuperAdminSessionOut)
def superadmin_refresh(request: Request, response: Response) -> SuperAdminSessionOut | JSONResponse:
    settings = get_settings()
    ip, ua = extract_request_meta(request)
    try:
        enforce_rate_limit(
            request,
            scope="superadmin:refresh:ip",
            limit=settings.superadmin_refresh_rate_limit_per_minute,
            settings=settings,
            fail_closed=True,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="rate_limited",
                ip_address=ip,
                user_agent=ua,
                details={"reason": "rate_limit_ip"},
            )
        raise

    refresh_token = request.cookies.get(settings.superadmin_refresh_cookie_name)
    if not refresh_token:
        record_platform_security_event(
            action="superadmin.refresh_rejected",
            outcome="failed",
            ip_address=ip,
            user_agent=ua,
            details={"reason": "missing_refresh_cookie"},
        )
        return _sa_error_clearing_cookies(
            status.HTTP_401_UNAUTHORIZED, "Super Admin refresh session not found"
        )

    try:
        claims = decode_superadmin_token(refresh_token, expected_type="refresh", settings=settings)
    except SuperAdminAuthError:
        record_platform_security_event(
            action="superadmin.refresh_rejected",
            outcome="failed",
            ip_address=ip,
            user_agent=ua,
            details={"reason": "invalid_or_expired_token"},
        )
        return _sa_error_clearing_cookies(
            status.HTTP_401_UNAUTHORIZED, "Super Admin refresh session is invalid or expired"
        )

    admin_id = uuid.UUID(str(claims["admin_id"]))
    supa_uid = uuid.UUID(str(claims["sub"]))
    sid = uuid.UUID(str(claims["sid"]))
    presented_jti = str(claims["jti"])
    presented_hash = hash_jti(presented_jti)
    iat = float(claims["iat"])
    session_start = int(claims["session_start"])
    token_mfa = bool(claims.get("mfa", False))
    now_dt = datetime.now(UTC)

    if superadmin_session_seconds_left(session_start, settings=settings) <= 0:
        record_platform_security_event(
            action="superadmin.refresh_rejected",
            outcome="failed",
            actor_admin_id=admin_id,
            actor_email=str(claims.get("email") or "") or None,
            ip_address=ip,
            user_agent=ua,
            details={"reason": "max_session_lifetime_exceeded"},
        )
        return _sa_error_clearing_cookies(
            status.HTTP_401_UNAUTHORIZED, "Super Admin session has reached its maximum length"
        )

    with get_platform_session_factory()() as db, db.begin():
        admin = db.scalar(
            select(PlatformAdmin).where(
                PlatformAdmin.id == admin_id,
                PlatformAdmin.supabase_user_id == supa_uid,
                PlatformAdmin.singleton_key.is_(True),
            )
        )
        if admin is None:
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin_id,
                actor_email=str(claims.get("email") or "") or None,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "platform_admin_not_found"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_403_FORBIDDEN, "Super Admin account not found"
            )
        if admin.sessions_revoked_at is not None and iat < admin.sessions_revoked_at.timestamp():
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "session_revoked"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_401_UNAUTHORIZED, "Super Admin session was revoked"
            )
        if admin.mfa_enabled and not token_mfa:
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "mfa_claim_missing"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_401_UNAUTHORIZED, "Super Admin MFA verification is required"
            )

        session = db.scalar(
            select(PlatformAdminSession)
            .where(
                PlatformAdminSession.sid == sid,
                PlatformAdminSession.admin_id == admin.id,
            )
            .with_for_update()
        )
        if (
            session is None
            or session.revoked_at is not None
            or session.expires_at <= now_dt
            or not session.current_jti_hash
        ):
            record_platform_security_event(
                db,
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                target_type="platform_admin_session",
                target_id=str(sid),
                ip_address=ip,
                user_agent=ua,
                details={"reason": "session_not_active"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_401_UNAUTHORIZED, "Super Admin session was revoked or expired"
            )

        if not hmac.compare_digest(presented_hash, session.current_jti_hash):
            # Check bounded <=5s grace window for a legitimate parallel refresh.
            if (
                session.previous_jti_hash
                and session.previous_rotated_at is not None
                and hmac.compare_digest(presented_hash, session.previous_jti_hash)
                and (now_dt - session.previous_rotated_at)
                <= timedelta(seconds=_REFRESH_GRACE_WINDOW_SECONDS)
            ):
                record_platform_security_event(
                    db,
                    action="superadmin.refresh_rejected",
                    outcome="failed",
                    actor_admin_id=admin.id,
                    actor_email=admin.email,
                    target_type="platform_admin_session",
                    target_id=str(sid),
                    ip_address=ip,
                    user_agent=ua,
                    details={"reason": "parallel_refresh_grace_window"},
                )
                return JSONResponse(
                    status_code=status.HTTP_409_CONFLICT,
                    content={"detail": "Session refresh already completed; retry with latest cookies"},
                    headers={"Retry-After": "1"},
                )

            # Replay of an already-rotated token outside the grace window -> revoke whole session.
            session.revoked_at = now_dt
            session.revoked_reason = "refresh_reuse_detected"
            record_platform_security_event(
                db,
                action="superadmin.refresh_reuse_detected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                target_type="platform_admin_session",
                target_id=str(sid),
                ip_address=ip,
                user_agent=ua,
                details={"reason": "rotated_token_replayed"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_401_UNAUTHORIZED, "Super Admin refresh token reuse detected"
            )

        try:
            supa_user = SupabaseAuthService().get_admin_user(admin.supabase_user_id)
        except RuntimeError as exc:
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "auth_provider_unavailable"},
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, _PROVIDER_UNAVAILABLE
            ) from exc
        except SupabaseAuthError as exc:
            # Only a missing account ends the session. Outages, throttling or a rejected service
            # key say nothing about the admin, so keep the cookies and let the client retry.
            if exc.status_code != status.HTTP_404_NOT_FOUND:
                logger.warning("Super Admin refresh lookup failed: status=%s", exc.status_code)
                record_platform_security_event(
                    action="superadmin.refresh_rejected",
                    outcome="failed",
                    actor_admin_id=admin.id,
                    actor_email=admin.email,
                    ip_address=ip,
                    user_agent=ua,
                    details={"reason": f"auth_provider_unavailable_{exc.status_code}"},
                )
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE, _PROVIDER_UNAVAILABLE
                ) from None
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": f"supabase_admin_lookup_{exc.status_code}"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_401_UNAUTHORIZED, "Super Admin account could not be verified"
            )

        if SupabaseAuthService.is_user_banned(supa_user):
            record_platform_security_event(
                action="superadmin.refresh_rejected",
                outcome="failed",
                actor_admin_id=admin.id,
                actor_email=admin.email,
                ip_address=ip,
                user_agent=ua,
                details={"reason": "supabase_user_banned"},
            )
            return _sa_error_clearing_cookies(
                status.HTTP_403_FORBIDDEN, "Super Admin account is suspended"
            )

        new_refresh_jti = uuid.uuid4().hex
        session.previous_jti_hash = session.current_jti_hash
        # Not now_dt: the provider call above can outlast the whole grace window.
        session.previous_rotated_at = datetime.now(UTC)
        session.current_jti_hash = hash_jti(new_refresh_jti)
        session.last_seen_at = now_dt

        access_tok, access_ttl = encode_superadmin_access_token(
            admin_id=admin.id,
            supabase_user_id=admin.supabase_user_id,
            email=admin.email,
            sid=session.sid,
            session_start=session_start,
            scope=SUPERADMIN_SCOPE,
            mfa=token_mfa,
            settings=settings,
        )
        refresh_tok, refresh_ttl = encode_superadmin_refresh_token(
            admin_id=admin.id,
            supabase_user_id=admin.supabase_user_id,
            email=admin.email,
            sid=session.sid,
            jti=new_refresh_jti,
            session_start=session_start,
            mfa=token_mfa,
            settings=settings,
        )
        record_platform_security_event(
            db,
            action="superadmin.session_refreshed",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin_session",
            target_id=str(session.sid),
            ip_address=ip,
            user_agent=ua,
        )
        _set_sa_cookies(
            response,
            access_token=access_tok,
            access_ttl=access_ttl,
            refresh_token=refresh_tok,
            refresh_ttl=refresh_ttl,
        )
        return SuperAdminSessionOut(
            admin=_to_out(db, admin),
            expires_in=access_ttl,
            mfa_required=False,
            mfa_enrollment_required=False,
        )


@router.get("/sessions", response_model=PaginatedSuperAdminSessionsOut)
def superadmin_list_sessions(
    ctx: SuperAdminCtx,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> PaginatedSuperAdminSessionsOut:
    total = int(
        ctx.db.scalar(
            select(func.count(PlatformAdminSession.sid)).where(
                PlatformAdminSession.admin_id == ctx.admin.id
            )
        )
        or 0
    )
    is_active = and_(
        PlatformAdminSession.revoked_at.is_(None),
        PlatformAdminSession.expires_at > datetime.now(UTC),
    )
    other_active_count = int(
        ctx.db.scalar(
            select(func.count(PlatformAdminSession.sid)).where(
                PlatformAdminSession.admin_id == ctx.admin.id,
                PlatformAdminSession.sid != ctx.session.sid,
                is_active,
            )
        )
        or 0
    )
    rows = ctx.db.scalars(
        select(PlatformAdminSession)
        .where(PlatformAdminSession.admin_id == ctx.admin.id)
        .order_by(
            is_active.desc(),
            PlatformAdminSession.created_at.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return PaginatedSuperAdminSessionsOut(
        items=[_to_session_item(r, current_sid=ctx.session.sid) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        other_active_count=other_active_count,
    )


@router.post("/sessions/revoke-all", response_model=RevokeAllSessionsOut)
def superadmin_revoke_all_sessions(
    payload: RevokeAllSessionsRequest,
    ctx: SuperAdminCtx,
    request: Request,
    response: Response,
) -> RevokeAllSessionsOut:
    ip, ua = extract_request_meta(request)
    now_dt = datetime.now(UTC)
    stmt = select(PlatformAdminSession).where(
        PlatformAdminSession.admin_id == ctx.admin.id,
        PlatformAdminSession.revoked_at.is_(None),
        PlatformAdminSession.expires_at > now_dt,
    )
    if payload.keep_current:
        stmt = stmt.where(PlatformAdminSession.sid != ctx.session.sid)
    targets = ctx.db.scalars(stmt).all()
    reason_short = payload.reason[:120]
    for sess in targets:
        sess.revoked_at = now_dt
        sess.revoked_reason = reason_short
    if not payload.keep_current:
        _clear_sa_cookies(response)
    record_platform_security_event(
        ctx.db,
        action="superadmin.sessions_revoked_all",
        outcome="succeeded",
        actor_admin_id=ctx.admin.id,
        actor_email=ctx.admin.email,
        target_type="platform_admin",
        target_id=str(ctx.admin.id),
        ip_address=ip,
        user_agent=ua,
        details={
            "reason": payload.reason,
            "keep_current": payload.keep_current,
            "revoked_count": len(targets),
        },
    )
    return RevokeAllSessionsOut(revoked_count=len(targets))


@router.post("/sessions/{sid}/revoke", response_model=SuperAdminSessionItemOut)
def superadmin_revoke_session(
    sid: uuid.UUID,
    payload: RevokeSessionRequest,
    ctx: SuperAdminCtx,
    request: Request,
    response: Response,
) -> SuperAdminSessionItemOut:
    ip, ua = extract_request_meta(request)
    target = ctx.db.scalar(
        select(PlatformAdminSession).where(
            PlatformAdminSession.sid == sid,
            PlatformAdminSession.admin_id == ctx.admin.id,
        )
    )
    if target is None:
        # Own transaction: the 404 below rolls back ctx.db.
        record_platform_security_event(
            action="superadmin.session_revoked",
            outcome="failed",
            actor_admin_id=ctx.admin.id,
            actor_email=ctx.admin.email,
            target_type="platform_admin_session",
            target_id=str(sid),
            ip_address=ip,
            user_agent=ua,
            details={"reason": "not_found"},
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Super Admin session not found")

    if target.revoked_at is None:
        target.revoked_at = datetime.now(UTC)
        target.revoked_reason = payload.reason[:120]
    if target.sid == ctx.session.sid:
        _clear_sa_cookies(response)

    record_platform_security_event(
        ctx.db,
        action="superadmin.session_revoked",
        outcome="succeeded",
        actor_admin_id=ctx.admin.id,
        actor_email=ctx.admin.email,
        target_type="platform_admin_session",
        target_id=str(target.sid),
        ip_address=ip,
        user_agent=ua,
        details={"reason": payload.reason, "revoked_current": target.sid == ctx.session.sid},
    )
    return _to_session_item(target, current_sid=ctx.session.sid)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def superadmin_logout(ctx: SuperAdminLogoutCtx, request: Request, response: Response) -> Response:
    ip, ua = extract_request_meta(request)
    now_dt = datetime.now(UTC)
    ctx.admin.sessions_revoked_at = now_dt
    ctx.session.revoked_at = now_dt
    ctx.session.revoked_reason = "logout"
    # sessions_revoked_at ends every session, so the other rows must not keep showing as active.
    ctx.db.execute(
        update(PlatformAdminSession)
        .where(
            PlatformAdminSession.admin_id == ctx.admin.id,
            PlatformAdminSession.sid != ctx.session.sid,
            PlatformAdminSession.revoked_at.is_(None),
            PlatformAdminSession.expires_at > now_dt,
        )
        .values(revoked_at=now_dt, revoked_reason="logout_other_session")
    )
    record_platform_security_event(
        ctx.db,
        action="superadmin.logout",
        outcome="succeeded",
        actor_admin_id=ctx.admin.id,
        actor_email=ctx.admin.email,
        target_type="platform_admin_session",
        target_id=str(ctx.session.sid),
        ip_address=ip,
        user_agent=ua,
    )
    _clear_sa_cookies(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=SuperAdminOut)
def superadmin_me(ctx: SuperAdminEnrollCtx) -> SuperAdminOut:
    return _to_out(
        ctx.db,
        ctx.admin,
        enrollment_only=(ctx.scope == SUPERADMIN_MFA_ENROLL_SCOPE),
    )
