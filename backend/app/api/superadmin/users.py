"""Super Admin user management endpoints (/superadmin/users/*)."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.superadmin.common import Pagination
from app.api.superadmin_deps import SuperAdminCtx
from app.db.enums import Role
from app.schemas import superadmin as S
from app.services import platform_users as svc

router = APIRouter(prefix="/users", tags=["superadmin-users"], include_in_schema=False)


@router.get("", response_model=S.Paginated[S.PlatformUserOut])
def list_users(
    ctx: SuperAdminCtx,
    pg: Pagination,
    q: Annotated[str | None, Query(max_length=120)] = None,
    company_id: Annotated[uuid.UUID | None, Query()] = None,
    role: Annotated[Role | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
) -> S.Paginated[S.PlatformUserOut]:
    return svc.list_users(
        ctx.db,
        q=q,
        company_id=company_id,
        role=role,
        is_active=is_active,
        page=pg.page,
        page_size=pg.page_size,
    )


@router.get("/{user_id}", response_model=S.PlatformUserOut)
def get_user(user_id: uuid.UUID, ctx: SuperAdminCtx) -> S.PlatformUserOut:
    return svc.get_user_detail(ctx.db, user_id, admin=ctx.admin)


@router.post("/{user_id}/disable", response_model=S.PlatformUserOut)
def disable_user(
    user_id: uuid.UUID,
    ctx: SuperAdminCtx,
    request: Request,
    body: S.UserActionRequest | None = None,
) -> S.PlatformUserOut:
    return svc.set_user_active(
        ctx.db,
        admin=ctx.admin,
        request=request,
        user_id=user_id,
        active=False,
        reason=body.reason if body else None,
    )


@router.post("/{user_id}/enable", response_model=S.PlatformUserOut)
def enable_user(
    user_id: uuid.UUID,
    ctx: SuperAdminCtx,
    request: Request,
    body: S.UserActionRequest | None = None,
) -> S.PlatformUserOut:
    return svc.set_user_active(
        ctx.db,
        admin=ctx.admin,
        request=request,
        user_id=user_id,
        active=True,
        reason=body.reason if body else None,
    )


@router.post("/{user_id}/revoke-sessions", response_model=S.PlatformUserOut)
def revoke_user_sessions(
    user_id: uuid.UUID,
    ctx: SuperAdminCtx,
    request: Request,
    body: S.UserActionRequest | None = None,
) -> S.PlatformUserOut:
    return svc.revoke_user_sessions(
        ctx.db,
        admin=ctx.admin,
        request=request,
        user_id=user_id,
        reason=body.reason if body else None,
    )
