"""Platform Super Admin user management service (never touches or promotes Super Admin)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.enums import Role
from app.db.models import Membership, PlatformAdmin, Tenant, User
from app.schemas import superadmin as S
from app.services.platform_guard import is_super_admin_identity
from app.services.platform_sanitize import escape_like
from app.services.platform_security_log import extract_request_meta, record_platform_security_event
from app.services.supabase_auth import SupabaseAuthError, SupabaseAuthService


def _log_user_failure(
    *,
    admin: PlatformAdmin,
    request: Request | None,
    action: str,
    user_id: uuid.UUID,
    status_code: int,
    detail: str,
    reason: str | None = None,
) -> HTTPException:
    ip, ua = extract_request_meta(request)
    record_platform_security_event(
        None,
        action=action,
        outcome="failed",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="user",
        target_id=str(user_id),
        ip_address=ip,
        user_agent=ua,
        details={"reason": reason, "error": detail, "http_status": status_code},
    )
    return HTTPException(status_code, detail)


def _attach_memberships(db: Session, users: list[User]) -> list[S.PlatformUserOut]:
    if not users:
        return []
    uids = [u.id for u in users]
    rows = db.execute(
        select(
            Membership.user_id,
            Tenant.id.label("tenant_id"),
            Tenant.name.label("tenant_name"),
            Tenant.slug.label("tenant_slug"),
            Membership.role,
        )
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .where(Membership.user_id.in_(uids))
        .order_by(Tenant.name.asc())
    ).all()
    by_user: dict[uuid.UUID, list[S.UserMembershipOut]] = {}
    for r in rows:
        by_user.setdefault(r.user_id, []).append(
            S.UserMembershipOut(
                tenant_id=r.tenant_id,
                tenant_name=r.tenant_name,
                tenant_slug=r.tenant_slug,
                role=r.role.value,
            )
        )
    return [
        S.PlatformUserOut(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            is_active=u.is_active,
            created_at=u.created_at,
            sessions_revoked_at=u.sessions_revoked_at,
            memberships=by_user.get(u.id, []),
        )
        for u in users
    ]


def list_users(
    db: Session,
    *,
    q: str | None,
    company_id: uuid.UUID | None,
    role: Role | None,
    is_active: bool | None,
    page: int,
    page_size: int,
) -> S.Paginated[S.PlatformUserOut]:
    stmt = select(User)
    if q and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        stmt = stmt.where(
            User.email.ilike(pattern, escape="\\")
            | func.coalesce(User.full_name, "").ilike(pattern, escape="\\")
        )
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if company_id is not None or role is not None:
        m_sub = select(Membership.user_id)
        if company_id is not None:
            m_sub = m_sub.where(Membership.tenant_id == company_id)
        if role is not None:
            m_sub = m_sub.where(Membership.role == role)
        stmt = stmt.where(User.id.in_(m_sub))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(User.created_at.desc(), User.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return S.Paginated[S.PlatformUserOut](
        items=_attach_memberships(db, rows),
        total=total,
        page=page,
        page_size=page_size,
    )


def get_user_detail(db: Session, user_id: uuid.UUID, *, admin: PlatformAdmin | None = None) -> S.PlatformUserOut:
    if (
        (admin is not None and (admin.id == user_id or admin.supabase_user_id == user_id))
        or is_super_admin_identity(db, user_id=user_id)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Platform Super Admin cannot be managed via user endpoints",
        )
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return _attach_memberships(db, [user])[0]


def _load_target_user(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    user_id: uuid.UUID,
    action: str,
    reason: str | None,
) -> User:
    if admin.id == user_id or admin.supabase_user_id == user_id or is_super_admin_identity(db, user_id=user_id):
        raise _log_user_failure(
            admin=admin,
            request=request,
            action=action,
            user_id=user_id,
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform Super Admin cannot be disabled, enabled, or modified here",
            reason=reason,
        )
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise _log_user_failure(
            admin=admin,
            request=request,
            action=action,
            user_id=user_id,
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
            reason=reason,
        )
    return user


def set_user_active(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    user_id: uuid.UUID,
    active: bool,
    reason: str | None,
) -> S.PlatformUserOut:
    action = "superadmin.user_enabled" if active else "superadmin.user_disabled"
    user = _load_target_user(
        db, admin=admin, request=request, user_id=user_id, action=action, reason=reason
    )
    user.is_active = active
    if not active:
        user.sessions_revoked_at = datetime.now(UTC)

    supabase_banned = not active
    supabase_sync = "skipped_unconfigured"
    try:
        SupabaseAuthService().admin_set_ban(user.id, banned=supabase_banned)
        supabase_sync = "synced"
    except RuntimeError:
        supabase_sync = "skipped_unconfigured"
    except SupabaseAuthError as exc:
        if exc.status_code == 404:
            supabase_sync = "user_not_in_supabase"
        else:
            raise _log_user_failure(
                admin=admin,
                request=request,
                action=action,
                user_id=user_id,
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Supabase Admin ban sync failed ({exc.status_code})",
                reason=reason,
            ) from None

    ip, ua = extract_request_meta(request)
    record_platform_security_event(
        db,
        action=action,
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip,
        user_agent=ua,
        details={"reason": reason, "is_active": active, "supabase_sync": supabase_sync},
    )
    db.flush()
    return _attach_memberships(db, [user])[0]


def revoke_user_sessions(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    user_id: uuid.UUID,
    reason: str | None,
) -> S.PlatformUserOut:
    action = "superadmin.user_sessions_revoked"
    user = _load_target_user(
        db, admin=admin, request=request, user_id=user_id, action=action, reason=reason
    )
    user.sessions_revoked_at = datetime.now(UTC)

    supabase_logout = False
    try:
        supabase_logout = bool(SupabaseAuthService().admin_logout_user(user.id))
    except RuntimeError:
        supabase_logout = False

    ip, ua = extract_request_meta(request)
    record_platform_security_event(
        db,
        action=action,
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="user",
        target_id=str(user.id),
        ip_address=ip,
        user_agent=ua,
        details={
            "reason": reason,
            "sessions_revoked_at": user.sessions_revoked_at.isoformat(),
            "supabase_admin_logout": supabase_logout,
        },
    )
    db.flush()
    return _attach_memberships(db, [user])[0]
