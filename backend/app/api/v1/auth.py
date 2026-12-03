from __future__ import annotations

import base64
import json
import logging
import time
import uuid
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.config import get_settings
from app.core.payload_crypto import payload_crypto
from app.core.rate_limit import enforce_rate_limit
from app.core.security import (
    AuthError,
    RecoveryTokenError,
    decode_recovery_token,
    decode_session_start_cookie,
    decode_token,
    encode_session_start_cookie,
)
from app.db.models import User
from app.db.rls import set_rls_context
from app.db.session import get_session_factory
from app.schemas.auth import (
    AuthSessionResponse,
    AuthUserResponse,
    LoginRequest,
    MessageResponse,
    PasswordResetRequest,
    PublicKeyResponse,
    SignupRequest,
    SignupResponse,
)
from app.services.email import get_effective_email_config, send_password_reset_email
from app.services.platform_guard import assert_not_super_admin, is_super_admin_identity
from app.services.supabase_auth import SupabaseAuthError, SupabaseAuthService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["authentication"])


class PasswordResetConfirmPayload(BaseModel):
    token_hash: str | None = Field(default=None, max_length=512)
    access_token: str | None = Field(default=None, max_length=4096)
    new_password: str | None = Field(default=None, max_length=128)
    encrypted: str | None = None
    encrypted_key: str | None = None
    iv: str | None = None
    ciphertext: str | None = None


def _provider_error(exc: SupabaseAuthError, *, operation: str) -> HTTPException:
    logger.warning(
        "Supabase auth error during %s: status=%s message=%s",
        operation,
        exc.status_code,
        exc.message,
    )
    message = exc.message.lower()
    if operation == "login" and exc.status_code in (400, 401):
        return HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if operation == "signup" and exc.status_code in (400, 409, 422):
        if "already" in message or "registered" in message or "exists" in message:
            return HTTPException(
                status.HTTP_409_CONFLICT, "An account with this email already exists"
            )
        return HTTPException(
            status.HTTP_400_BAD_REQUEST, "Unable to create account with the supplied details"
        )
    if exc.status_code == 429:
        return HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests. Please try again later."
        )
    if exc.status_code >= 500 or exc.status_code == 503:
        return HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Authentication provider is temporarily unavailable",
        )
    return HTTPException(
        status.HTTP_400_BAD_REQUEST, "Authentication request could not be completed"
    )


def _extract_user(data: dict[str, Any]) -> dict[str, Any]:
    user = data.get("user") if isinstance(data.get("user"), dict) else data
    user_id = user.get("id")
    email = user.get("email")
    if not user_id or not email:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Authentication provider returned an incomplete user"
        )
    try:
        uuid.UUID(str(user_id))
    except ValueError:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Authentication provider returned an invalid user ID"
        ) from None
    metadata = user.get("user_metadata") or user.get("raw_user_meta_data") or {}
    full_name = (
        metadata.get("full_name") or metadata.get("name")
        if isinstance(metadata, dict)
        else None
    )
    return {"id": str(user_id), "email": str(email).lower(), "full_name": full_name}


def _sync_local_user(user_data: dict[str, Any]) -> None:
    user_id = uuid.UUID(user_data["id"])
    assert_not_super_admin(None, user_id=user_id, email=user_data.get("email"))
    factory = get_session_factory()
    try:
        with factory() as session, session.begin():
            assert_not_super_admin(session, user_id=user_id, email=user_data.get("email"))
            set_rls_context(session, user_id=user_id)
            user = session.scalar(select(User).where(User.id == user_id))
            if user is None:
                session.add(
                    User(
                        id=user_id,
                        email=user_data["email"],
                        full_name=user_data.get("full_name"),
                        is_active=True,
                    )
                )
            else:
                if not user.is_active:
                    raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled")
                user.email = user_data["email"]
                if user_data.get("full_name"):
                    user.full_name = user_data["full_name"]
    except HTTPException:
        raise
    except (IntegrityError, SQLAlchemyError, RuntimeError) as exc:
        logger.error(
            "User profile sync failed for user %s: %s",
            user_data.get("email"),
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Your authentication succeeded, but your OpsMind profile could not be "
            "synchronized. Please try logging in again.",
        ) from exc


def _cookie_attributes() -> dict[str, Any]:
    settings = get_settings()
    return {
        "httponly": True,
        "secure": settings.auth_cookie_secure,
        "samesite": settings.auth_cookie_samesite,
        "path": "/",
    }


def _set_session_cookies(
    response: Response,
    data: dict[str, Any],
    *,
    user_id: str | None = None,
    session_auth_time: float | None = None,
) -> None:
    settings = get_settings()
    access_token = data.get("access_token")
    refresh_token = data.get("refresh_token")
    if not access_token:
        return
    expires_in = int(data.get("expires_in") or 3600)
    cookie_options = _cookie_attributes()
    response.set_cookie(
        settings.auth_access_cookie_name,
        str(access_token),
        max_age=max(60, expires_in),
        **cookie_options,
    )
    if refresh_token:
        response.set_cookie(
            settings.auth_refresh_cookie_name,
            str(refresh_token),
            max_age=60 * 60 * 24 * 30,
            **cookie_options,
        )
    if user_id and (settings.superadmin_jwt_secret or "").strip():
        signed_session_start = encode_session_start_cookie(
            user_id=user_id,
            auth_time=session_auth_time if session_auth_time is not None else time.time(),
            secret=settings.superadmin_jwt_secret.strip(),
        )
        response.set_cookie(
            settings.auth_session_cookie_name,
            signed_session_start,
            max_age=60 * 60 * 24 * 30,
            **cookie_options,
        )


def _clear_session_cookies(response: Response) -> None:
    settings = get_settings()
    cookie_options = _cookie_attributes()
    response.delete_cookie(settings.auth_access_cookie_name, **cookie_options)
    response.delete_cookie(settings.auth_refresh_cookie_name, **cookie_options)
    response.delete_cookie(settings.auth_session_cookie_name, **cookie_options)


def _error_clearing_cookies(status_code: int, detail: str) -> JSONResponse:
    res = JSONResponse(status_code=status_code, content={"detail": detail})
    _clear_session_cookies(res)
    return res


def _session_response(data: dict[str, Any], user: dict[str, Any]) -> AuthSessionResponse:
    return AuthSessionResponse(
        user=AuthUserResponse(**user),
        expires_in=int(data.get("expires_in") or 3600),
    )


def _resolve_login_credentials(payload: LoginRequest) -> tuple[str, str]:
    settings = get_settings()
    if payload.encrypted:
        try:
            data = payload_crypto.decrypt(payload.encrypted)
            email = str(data.get("email") or "").strip().lower()
            password = str(data.get("password") or "")
            if not email or not password:
                raise ValueError("Email and password are required")
            return email, password
        except Exception as exc:
            logger.warning("Decryption error during login: %s", exc)
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Invalid encrypted authentication payload"
            ) from exc
    if settings.environment.lower() == "production":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Encrypted authentication payload is required",
        )
    if not payload.email or not payload.password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Email and password are required")
    return str(payload.email).strip().lower(), payload.password


def _resolve_signup_credentials(payload: SignupRequest) -> tuple[str, str, str | None]:
    settings = get_settings()
    if payload.encrypted:
        try:
            data = payload_crypto.decrypt(payload.encrypted)
            email = str(data.get("email") or "").strip().lower()
            password = str(data.get("password") or "")
            full_name = data.get("full_name")
            if not email or not password:
                raise ValueError("Email and password are required")
            if len(password) < 12:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "Password must be at least 12 characters",
                )
            return email, password, full_name
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Decryption error during signup: %s", exc)
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Invalid encrypted authentication payload"
            ) from exc
    if settings.environment.lower() == "production":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Encrypted authentication payload is required",
        )
    if not payload.email or not payload.password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Email and password are required")
    if len(payload.password) < 12:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Password must be at least 12 characters",
        )
    return str(payload.email).strip().lower(), payload.password, payload.full_name


def _resolve_password_reset_confirm(
    payload: PasswordResetConfirmPayload,
) -> tuple[str | None, str | None, str]:
    encrypted_b64 = payload.encrypted
    if not encrypted_b64 and payload.encrypted_key and payload.iv and payload.ciphertext:
        envelope = {
            "k": payload.encrypted_key,
            "iv": payload.iv,
            "d": payload.ciphertext,
        }
        encrypted_b64 = base64.b64encode(json.dumps(envelope).encode("utf-8")).decode("utf-8")

    if encrypted_b64:
        try:
            data = payload_crypto.decrypt(encrypted_b64)
        except Exception as exc:
            logger.warning("Decryption error during password reset confirmation: %s", exc)
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Invalid encrypted authentication payload"
            ) from exc
        raw_token_hash = data.get("token_hash")
        raw_access_token = data.get("access_token")
        raw_password = data.get("new_password") if "new_password" in data else data.get("password")
    else:
        raw_token_hash = payload.token_hash
        raw_access_token = payload.access_token
        raw_password = payload.new_password

    token_hash = str(raw_token_hash).strip() if isinstance(raw_token_hash, str) else None
    access_token = str(raw_access_token).strip() if isinstance(raw_access_token, str) else None
    new_password = raw_password if isinstance(raw_password, str) else ""

    if not new_password or len(new_password) < 12:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Password must be at least 12 characters",
        )
    if len(new_password) > 128:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Password must be at most 128 characters",
        )
    if not token_hash and not access_token:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Either token_hash or access_token is required",
        )
    return token_hash or None, access_token or None, new_password


@router.get("/public-key", response_model=PublicKeyResponse)
def get_auth_public_key() -> PublicKeyResponse:
    """Returns RSA-OAEP public key for client-side zero-knowledge payload encryption."""
    return PublicKeyResponse(public_key=payload_crypto.public_key_pem)


@router.post("/signup", response_model=SignupResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, request: Request, response: Response) -> SignupResponse:
    settings = get_settings()
    enforce_rate_limit(
        request,
        scope="auth:signup:ip",
        limit=settings.auth_signup_rate_limit_per_minute,
        settings=settings,
    )
    email, password, full_name = _resolve_signup_credentials(payload)
    assert_not_super_admin(None, email=email)
    enforce_rate_limit(
        request,
        scope="auth:signup:email",
        identifier=email,
        limit=settings.auth_signup_rate_limit_per_minute,
        settings=settings,
    )
    try:
        data = SupabaseAuthService().signup(email, password, full_name)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except SupabaseAuthError as exc:
        raise _provider_error(exc, operation="signup") from None

    user = _extract_user(data)
    _sync_local_user(user)
    has_session = bool(data.get("access_token") and data.get("refresh_token"))
    if has_session:
        _set_session_cookies(response, data, user_id=user["id"])
    return SignupResponse(
        message="Account created successfully"
        if has_session
        else "Account created. Please check your email to confirm your account.",
        confirmation_required=not has_session,
        user=AuthUserResponse(**user),
    )


@router.post("/login", response_model=AuthSessionResponse)
def login(payload: LoginRequest, request: Request, response: Response) -> AuthSessionResponse:
    settings = get_settings()
    enforce_rate_limit(
        request,
        scope="auth:login:ip",
        limit=settings.auth_login_rate_limit_per_minute,
        settings=settings,
    )
    email, password = _resolve_login_credentials(payload)
    assert_not_super_admin(None, email=email)
    enforce_rate_limit(
        request,
        scope="auth:login:email",
        identifier=email,
        limit=settings.auth_login_rate_limit_per_minute,
        settings=settings,
    )
    try:
        data = SupabaseAuthService().login(email, password)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except SupabaseAuthError as exc:
        raise _provider_error(exc, operation="login") from None

    if not data.get("access_token") or not data.get("refresh_token"):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Login did not return an authenticated session"
        )
    user = _extract_user(data)
    _sync_local_user(user)
    _set_session_cookies(response, data, user_id=user["id"])
    return _session_response(data, user)


@router.post("/refresh", response_model=AuthSessionResponse)
def refresh(request: Request, response: Response) -> AuthSessionResponse | JSONResponse:
    settings = get_settings()
    refresh_token = request.cookies.get(settings.auth_refresh_cookie_name)
    if not refresh_token:
        return _error_clearing_cookies(status.HTTP_401_UNAUTHORIZED, "Refresh session not found")
    try:
        data = SupabaseAuthService().refresh(refresh_token)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except SupabaseAuthError:
        return _error_clearing_cookies(
            status.HTTP_401_UNAUTHORIZED, "Refresh session is invalid or expired"
        )

    user = _extract_user(data)
    user_uuid = uuid.UUID(user["id"])
    cookie_auth_time = decode_session_start_cookie(
        request.cookies.get(settings.auth_session_cookie_name),
        expected_user_id=user_uuid,
        secret=(settings.superadmin_jwt_secret or "").strip(),
    )

    jwt_auth_time: float | None = None
    fresh_access = data.get("access_token")
    if isinstance(fresh_access, str) and fresh_access:
        try:
            jwt_auth_time = decode_token(fresh_access).auth_time
        except AuthError:
            jwt_auth_time = None

    with get_session_factory()() as session, session.begin():
        assert_not_super_admin(session, user_id=user_uuid, email=user.get("email"))
        set_rls_context(session, user_id=user_uuid)
        user_row = session.scalar(select(User).where(User.id == user_uuid))
        if user_row is not None and not user_row.is_active:
            return _error_clearing_cookies(status.HTTP_403_FORBIDDEN, "This account is disabled")
        if user_row is not None and user_row.sessions_revoked_at is not None:
            cutoff = user_row.sessions_revoked_at.timestamp()
            # Fail closed: once sessions_revoked_at is set, refresh requires a valid signed
            # session-start cookie proving authentication occurred AFTER sessions_revoked_at,
            # and any JWT `amr` original-auth timestamp must also be >= cutoff.
            revoked = (
                cookie_auth_time is None
                or cookie_auth_time < cutoff
                or (jwt_auth_time is not None and jwt_auth_time < cutoff)
            )
            if revoked:
                if isinstance(fresh_access, str) and fresh_access:
                    try:
                        SupabaseAuthService().logout(fresh_access)
                    except (SupabaseAuthError, RuntimeError):
                        pass
                return _error_clearing_cookies(
                    status.HTTP_401_UNAUTHORIZED,
                    "Session has been revoked. Please log in again.",
                )

    _sync_local_user(user)
    _set_session_cookies(
        response,
        data,
        user_id=user["id"],
        session_auth_time=cookie_auth_time,
    )
    return _session_response(data, user)


@router.post(
    "/password/reset-request", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED
)
def request_password_reset(payload: PasswordResetRequest, request: Request) -> MessageResponse:
    settings = get_settings()
    email = str(payload.email).strip().lower()
    enforce_rate_limit(
        request,
        scope="auth:reset_request:ip",
        limit=settings.auth_reset_request_rate_limit_per_minute,
        settings=settings,
    )
    enforce_rate_limit(
        request,
        scope="auth:reset_request:email",
        identifier=email,
        limit=settings.auth_reset_request_rate_limit_per_minute,
        settings=settings,
    )
    if is_super_admin_identity(None, email=email):
        return MessageResponse(
            message="If an account exists for this email, password reset instructions will be sent."
        )

    email_dispatched = False
    config = get_effective_email_config()

    if config.is_configured and settings.supabase_service_role_key:
        try:
            service = SupabaseAuthService()
            redirect_target = f"{settings.frontend_url.rstrip('/')}/reset-password"
            link_data = service.generate_recovery_link(email, redirect_to=redirect_target)
            props = (
                link_data.get("properties")
                if isinstance(link_data.get("properties"), dict)
                else {}
            )
            hashed_token = link_data.get("hashed_token") or props.get("hashed_token")
            if hashed_token:
                query = urlencode({"token_hash": str(hashed_token), "type": "recovery"})
                reset_url = f"{settings.frontend_url.rstrip('/')}/reset-password?{query}"
                success, err = send_password_reset_email(email, reset_url)
                if success and "simulated" not in err.lower():
                    email_dispatched = True
                else:
                    logger.info(
                        "Custom SMTP not active or simulated (%s), delegating to Supabase recovery mailer",
                        err,
                    )
            else:
                logger.warning("Supabase generate_link did not return a hashed_token")
        except SupabaseAuthError as exc:
            if exc.status_code == 429:
                raise _provider_error(exc, operation="reset") from None
            # Do not reveal whether the email exists in Supabase Auth.
            if exc.status_code in (400, 404, 422) and "not found" in exc.message.lower():
                email_dispatched = True
            else:
                logger.warning(
                    "Supabase admin generate_link failed (status=%s), falling back to recover",
                    exc.status_code,
                )
        except Exception as exc:
            logger.warning("Failed during custom SMTP recovery link generation: %s", exc)

    if not email_dispatched:
        try:
            SupabaseAuthService().request_password_reset(email)
        except RuntimeError as exc:
            logger.error("Supabase reset service unavailable: %s", exc)
        except SupabaseAuthError as exc:
            logger.warning(
                "Supabase reset request returned status %s: %s",
                exc.status_code,
                exc.message,
            )
            if exc.status_code == 429:
                raise _provider_error(exc, operation="reset") from None

    return MessageResponse(
        message="If an account exists for this email, password reset instructions will be sent."
    )


@router.post("/password/reset", response_model=MessageResponse)
def confirm_password_reset(
    payload: PasswordResetConfirmPayload,
    request: Request,
    response: Response,
) -> MessageResponse:
    settings = get_settings()
    enforce_rate_limit(
        request,
        scope="auth:reset_confirm:ip",
        limit=settings.auth_reset_confirm_rate_limit_per_minute,
        settings=settings,
    )
    token_hash, access_token, new_password = _resolve_password_reset_confirm(payload)

    try:
        service = SupabaseAuthService()
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    session_access_token: str
    if token_hash:
        try:
            verified = service.verify_recovery_token(token_hash)
        except SupabaseAuthError as exc:
            if exc.status_code in (400, 401, 403, 404, 410, 422):
                raise HTTPException(
                    status.HTTP_401_UNAUTHORIZED,
                    "Password reset link is invalid or expired",
                ) from None
            raise _provider_error(exc, operation="reset") from None

        verified_token = verified.get("access_token")
        if not isinstance(verified_token, str) or not verified_token.strip():
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Password reset link is invalid or expired",
            )
        session_access_token = verified_token.strip()
    else:
        assert access_token is not None
        try:
            decode_recovery_token(access_token)
        except RecoveryTokenError:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Token is not a valid password recovery session",
            ) from None
        except AuthError:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Password reset link is invalid or expired",
            ) from None
        session_access_token = access_token

    try:
        service.update_password(session_access_token, new_password)
    except SupabaseAuthError as exc:
        if exc.status_code in (400, 401, 403):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Password could not be updated. Request a new reset link.",
            ) from None
        raise _provider_error(exc, operation="reset") from None

    try:
        service.logout(session_access_token)
    except SupabaseAuthError as exc:
        logger.warning(
            "Failed to revoke temporary recovery session after password reset (status=%s): %s",
            exc.status_code,
            exc.message,
        )

    _clear_session_cookies(response)
    return MessageResponse(
        message="Password updated successfully. Please log in with your new password."
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response) -> Response:
    settings = get_settings()
    access_token = request.cookies.get(settings.auth_access_cookie_name)
    refresh_token = request.cookies.get(settings.auth_refresh_cookie_name)

    if access_token or refresh_token:
        try:
            service = SupabaseAuthService()
            revoked = False
            if access_token:
                access_usable = True
                try:
                    decode_token(access_token)
                except AuthError:
                    # If JWT verification fails (e.g. expired), only trust logout directly if no refresh token
                    access_usable = not bool(refresh_token)

                if access_usable:
                    try:
                        service.logout(access_token)
                        revoked = True
                    except SupabaseAuthError as exc:
                        logger.warning(
                            "Supabase logout with access token failed (status=%s): %s",
                            exc.status_code,
                            exc.message,
                        )

            if not revoked and refresh_token:
                try:
                    refreshed = service.refresh(refresh_token)
                    fresh_access = refreshed.get("access_token")
                    if isinstance(fresh_access, str) and fresh_access:
                        service.logout(fresh_access)
                except SupabaseAuthError as exc:
                    logger.warning(
                        "Supabase refresh-and-revoke during logout failed (status=%s): %s",
                        exc.status_code,
                        exc.message,
                    )
        except RuntimeError as exc:
            logger.warning("SupabaseAuthService unavailable during logout: %s", exc)

    _clear_session_cookies(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
