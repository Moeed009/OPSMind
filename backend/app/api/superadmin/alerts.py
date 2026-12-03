"""Super Admin platform alerts (/superadmin/alerts/*)."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from app.api.superadmin.common import Pagination
from app.api.superadmin_deps import SuperAdminCtx
from app.db.platform_session import get_platform_engine
from app.schemas import superadmin as S
from app.services import platform_alerts as svc

router = APIRouter(prefix="/alerts", tags=["superadmin-alerts"], include_in_schema=False)


@router.get("", response_model=S.Paginated[S.AlertOut])
def list_alerts(
    ctx: SuperAdminCtx,
    pg: Pagination,
    alert_status: Annotated[
        Literal["open", "acknowledged", "resolved"] | None, Query(alias="status")
    ] = None,
    severity: Annotated[Literal["critical", "warning"] | None, Query()] = None,
    kind: Annotated[str | None, Query(max_length=40)] = None,
) -> S.Paginated[S.AlertOut]:
    return svc.list_alerts(
        ctx.db,
        alert_status=alert_status,
        severity=severity,
        kind=kind,
        page=pg.page,
        page_size=pg.page_size,
    )


@router.get("/summary", response_model=S.AlertSummaryOut)
def get_summary(ctx: SuperAdminCtx) -> S.AlertSummaryOut:
    """Open alert counts. Also runs the infrastructure checks, so a dead Beat is noticed here."""
    return svc.get_summary(ctx.db, engine=get_platform_engine())


@router.post("/{alert_id}/acknowledge", response_model=S.AlertOut)
def acknowledge_alert(
    alert_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.AlertOut:
    return svc.acknowledge_alert(
        ctx.db, admin=ctx.admin, request=request, alert_id=alert_id, reason=body.reason
    )
