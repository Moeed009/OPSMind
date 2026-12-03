"""Super Admin monitoring, AI usage, integrations health, system health, and security log APIs."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.superadmin.common import Pagination
from app.api.superadmin_deps import SuperAdminCtx
from app.schemas import superadmin as S
from app.services import platform_monitoring as svc

router = APIRouter(tags=["superadmin-monitoring"], include_in_schema=False)


@router.get("/overview", response_model=S.OverviewOut)
def get_overview(ctx: SuperAdminCtx) -> S.OverviewOut:
    return svc.get_overview(ctx.db)


@router.get("/workflows", response_model=S.WorkflowsMonitoringOut)
def get_workflows_monitoring(
    ctx: SuperAdminCtx,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> S.WorkflowsMonitoringOut:
    return svc.get_workflows_monitoring(ctx.db, days=days)


@router.get("/ai-usage", response_model=S.AiUsageOut)
def get_ai_usage(
    ctx: SuperAdminCtx,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> S.AiUsageOut:
    return svc.get_ai_usage(ctx.db, days=days)


@router.get("/integrations", response_model=S.IntegrationsOut)
def get_integrations_health(ctx: SuperAdminCtx) -> S.IntegrationsOut:
    return svc.get_integrations_health(ctx.db)


@router.get("/system-health", response_model=S.SystemHealthOut)
def get_system_health(ctx: SuperAdminCtx) -> S.SystemHealthOut:
    return svc.get_system_health(ctx.db)


@router.get("/security-logs", response_model=S.Paginated[S.SecurityLogOut])
def get_security_logs(
    ctx: SuperAdminCtx,
    pg: Pagination,
    action: Annotated[str | None, Query(max_length=100)] = None,
    outcome: Annotated[str | None, Query(max_length=32)] = None,
    target_id: Annotated[str | None, Query(max_length=128)] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
) -> S.Paginated[S.SecurityLogOut]:
    return svc.list_security_logs(
        ctx.db,
        action=action,
        outcome=outcome,
        target_id=target_id,
        since=since,
        until=until,
        page=pg.page,
        page_size=pg.page_size,
    )
