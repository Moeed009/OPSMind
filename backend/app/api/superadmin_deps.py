"""Backend-only Super Admin authentication dependency and PlatformDb isolation."""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import AuthError, decode_token
from app.core.superadmin_security import (
    SUPERADMIN_MFA_ENROLL_SCOPE,
    SUPERADMIN_SCOPE,
    SuperAdminAuthError,
    decode_superadmin_token,
)
from app.db.models.platform_admin import PlatformAdmin
from app.db.platform_session import get_platform_session_factory

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class SuperAdminContext:
    admin: PlatformAdmin
    db: Session
    scope: str = SUPERADMIN_SCOPE
    mfa: bool = False


def _is_valid_tenant_token(token: str) -> bool:
    try:
        decode_token(token)
        return True
    except AuthError:
        return False


def _access_claims(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    *,
    allow_enroll_scope: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    token = (
        credentials.credentials
        if credentials
        else request.cookies.get(settings.superadmin_access_cookie_name)
    )
    tenant_cookie = request.cookies.get(settings.auth_access_cookie_name)

    if not token:
        if tenant_cookie and _is_valid_tenant_token(tenant_cookie):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Platform Super Admin access required",
            )
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Not authenticated as platform Super Admin",
            headers={"WWW-Authenticate": "Bearer"},
        )

    allowed = (
        (SUPERADMIN_SCOPE, SUPERADMIN_MFA_ENROLL_SCOPE)
        if allow_enroll_scope
        else (SUPERADMIN_SCOPE,)
    )
    try:
        return decode_superadmin_token(
            token, expected_type="access", allowed_scopes=allowed, settings=settings
        )
    except SuperAdminAuthError:
        # Distinguish an enrollment-only Super Admin session trying to reach full endpoints (403)
        # from invalid/expired tokens (401) and tenant tokens (403).
        if not allow_enroll_scope:
            try:
                decode_superadmin_token(
                    token,
                    expected_type="access",
                    allowed_scopes=(SUPERADMIN_MFA_ENROLL_SCOPE,),
                    settings=settings,
                )
            except SuperAdminAuthError:
                pass
            else:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "MFA enrollment is required before accessing platform endpoints",
                ) from None
        if _is_valid_tenant_token(token) or (
            tenant_cookie and _is_valid_tenant_token(tenant_cookie)
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Tenant session tokens cannot access platform Super Admin endpoints",
            ) from None
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or expired Super Admin session",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


@contextmanager
def _open_context(
    claims: dict[str, Any], *, require_mfa_when_enabled: bool = True
) -> Iterator[SuperAdminContext]:
    admin_id = uuid.UUID(str(claims["admin_id"]))
    supa_uid = uuid.UUID(str(claims["sub"]))
    iat = float(claims["iat"])
    scope = str(claims.get("scope", SUPERADMIN_SCOPE))
    mfa = bool(claims.get("mfa", False))

    with get_platform_session_factory()() as db, db.begin():
        admin = db.scalar(
            select(PlatformAdmin).where(
                PlatformAdmin.id == admin_id,
                PlatformAdmin.supabase_user_id == supa_uid,
                PlatformAdmin.singleton_key.is_(True),
            )
        )
        if admin is None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Super Admin account not found or revoked",
            )
        if admin.sessions_revoked_at is not None and iat < admin.sessions_revoked_at.timestamp():
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Super Admin session has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if require_mfa_when_enabled and admin.mfa_enabled and not mfa:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "MFA verification required for this Super Admin session",
                headers={"WWW-Authenticate": "Bearer"},
            )
        yield SuperAdminContext(admin=admin, db=db, scope=scope, mfa=mfa)


def require_super_admin(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> Iterator[SuperAdminContext]:
    with _open_context(_access_claims(request, credentials, allow_enroll_scope=False)) as ctx:
        yield ctx


def require_super_admin_mfa_enroll(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> Iterator[SuperAdminContext]:
    """Allow both full Super Admin sessions and limited MFA-enrollment-only sessions."""
    with _open_context(
        _access_claims(request, credentials, allow_enroll_scope=True),
        require_mfa_when_enabled=False,
    ) as ctx:
        yield ctx


def require_super_admin_logout(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> Iterator[SuperAdminContext]:
    """Like `require_super_admin`, but also accepts enrollment-only or refresh-only sessions."""
    try:
        claims = _access_claims(request, credentials, allow_enroll_scope=True)
    except HTTPException:
        settings = get_settings()
        refresh_token = request.cookies.get(settings.superadmin_refresh_cookie_name)
        if credentials is not None or not refresh_token:
            raise
        try:
            claims = decode_superadmin_token(
                refresh_token, expected_type="refresh", settings=settings
            )
        except SuperAdminAuthError:
            claims = None
        if claims is None:
            raise
    with _open_context(claims, require_mfa_when_enabled=False) as ctx:
        yield ctx


# scope="function": commit before the response is sent, so success is never reported for a failed
# commit and an immediate refetch sees the change.
SuperAdminCtx = Annotated[SuperAdminContext, Depends(require_super_admin, scope="function")]
SuperAdminEnrollCtx = Annotated[
    SuperAdminContext, Depends(require_super_admin_mfa_enroll, scope="function")
]
SuperAdminLogoutCtx = Annotated[
    SuperAdminContext, Depends(require_super_admin_logout, scope="function")
]


def _extract_platform_db(ctx: SuperAdminCtx) -> Session:
    return ctx.db


PlatformDb = Annotated[Session, Depends(_extract_platform_db)]
