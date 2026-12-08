from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, UserDb
from app.core.security import is_session_revoked
from app.db.models import Membership, Tenant, User
from app.schemas.tenant import MeOut, TenantOut
from app.services.platform_guard import assert_not_super_admin

router = APIRouter(tags=["Current_user"])


@router.get("/current_user", response_model=MeOut)
@router.get("/me", response_model=MeOut, include_in_schema=False)
def read_current_user(user: CurrentUser, db: UserDb) -> MeOut:
    assert_not_super_admin(db, user_id=user.id, email=user.email)
    row = db.scalar(select(User).where(User.id == user.id))
    if row is not None and not row.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "User is inactive")
    if row is not None and is_session_revoked(
        sessions_revoked_at=row.sessions_revoked_at,
        issued_at=user.issued_at,
        auth_time=user.auth_time,
    ):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Session has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    rows = db.execute(
        select(
            Tenant.id,
            Tenant.name,
            Tenant.slug,
            Tenant.region,
            Tenant.plan,
            Membership.role,
        )
        .join(Membership, Membership.tenant_id == Tenant.id)
        .where(Membership.user_id == user.id)
        .order_by(Tenant.created_at, Tenant.id)
    ).all()

    return MeOut(
        id=user.id,
        email=row.email if row else user.email,
        full_name=row.full_name if row else None,
        tenants=[TenantOut(**r._mapping) for r in rows],
    )
