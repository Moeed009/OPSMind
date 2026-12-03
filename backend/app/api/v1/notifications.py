from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict

from app.api.deps import TenantContext
from app.api.rbac import require_permission
from app.core.permissions import Permission
from app.services import notifications as notif_svc

router = APIRouter(prefix="/notifications", tags=["notifications"])

ReadTenantCtx = Annotated[TenantContext, Depends(require_permission(Permission.TENANT_READ))]


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    department_id: uuid.UUID | None = None
    type: str
    severity: str
    title: str
    body: str
    link_url: str | None = None
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class NotificationListOut(BaseModel):
    items: list[NotificationOut]
    unread_count: int


class NotificationPreferencesSchema(BaseModel):
    approvals: bool = True
    run_failures: bool = True
    connector_alerts: bool = True
    billing: bool = True
    team: bool = True


@router.get("/unread-count")
def get_unread_count(ctx: ReadTenantCtx) -> dict[str, int]:
    count = notif_svc.get_unread_count(
        ctx.db, tenant_id=ctx.tenant_id, user_id=ctx.user.id
    )
    return {"unread_count": count}


@router.get("/preferences", response_model=NotificationPreferencesSchema)
def get_preferences(ctx: ReadTenantCtx) -> NotificationPreferencesSchema:
    prefs = notif_svc.get_notification_preferences(
        ctx.db, tenant_id=ctx.tenant_id, user_id=ctx.user.id
    )
    return NotificationPreferencesSchema(**prefs)


@router.put("/preferences", response_model=NotificationPreferencesSchema)
def update_preferences(
    payload: NotificationPreferencesSchema,
    ctx: ReadTenantCtx,
) -> NotificationPreferencesSchema:
    prefs = notif_svc.update_notification_preferences(
        ctx.db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user.id,
        updates=payload.model_dump(),
    )
    return NotificationPreferencesSchema(**prefs)


@router.get("", response_model=NotificationListOut)
def get_notifications(
    ctx: ReadTenantCtx,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    unread_only: Annotated[bool, Query()] = False,
) -> NotificationListOut:
    items, unread_count = notif_svc.list_user_notifications(
        ctx.db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user.id,
        limit=limit,
        unread_only=unread_only,
    )
    return NotificationListOut(
        items=[NotificationOut.model_validate(item) for item in items],
        unread_count=unread_count,
    )


@router.patch("/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: uuid.UUID, ctx: ReadTenantCtx) -> NotificationOut:
    item = notif_svc.mark_notification_read(
        ctx.db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user.id,
        notification_id=notification_id,
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found.")
    return NotificationOut.model_validate(item)


@router.post("/read-all")
def mark_all_read(ctx: ReadTenantCtx) -> dict[str, int]:
    updated = notif_svc.mark_all_notifications_read(
        ctx.db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user.id,
    )
    return {"updated": updated}


@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
def dismiss_notification(notification_id: uuid.UUID, ctx: ReadTenantCtx) -> Response:
    deleted = notif_svc.delete_notification(
        ctx.db,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user.id,
        notification_id=notification_id,
    )
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
