from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import TenantContext
from app.api.rbac import require_permission
from app.core.permissions import Permission
from app.db.models import AuditLog, User

router = APIRouter(prefix="/audit-logs", tags=["audit-logs"])

AuditReadCtx = Annotated[TenantContext, Depends(require_permission(Permission.AUDIT_READ))]


class AuditLogItemOut(BaseModel):
    id: uuid.UUID
    actor_user_id: uuid.UUID | None = None
    actor_email: str | None = None
    action: str
    entity_type: str | None = None
    entity_id: str | None = None
    metadata: dict[str, Any] = {}
    created_at: datetime


class AuditLogListOut(BaseModel):
    items: list[AuditLogItemOut]
    total: int


@router.get("", response_model=AuditLogListOut)
def list_audit_logs(
    ctx: AuditReadCtx,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    action: Annotated[str | None, Query(max_length=120)] = None,
    entity_type: Annotated[str | None, Query(max_length=120)] = None,
) -> AuditLogListOut:
    filters = [AuditLog.tenant_id == ctx.tenant_id]
    if action and action.strip():
        filters.append(AuditLog.action.ilike(f"%{action.strip()}%"))
    if entity_type and entity_type.strip():
        filters.append(AuditLog.entity_type == entity_type.strip())

    total = int(ctx.db.scalar(select(func.count(AuditLog.id)).where(*filters)) or 0)

    rows = ctx.db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(*filters)
        .order_by(AuditLog.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    items = [
        AuditLogItemOut(
            id=log.id,
            actor_user_id=log.actor_user_id,
            actor_email=email,
            action=log.action,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            metadata=dict(log.details or {}),
            created_at=log.created_at,
        )
        for log, email in rows
    ]
    return AuditLogListOut(items=items, total=total)
