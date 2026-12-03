"""Super Admin emergency controls (/superadmin/ops/*)."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, status

from app.api.superadmin.common import Pagination
from app.api.superadmin_deps import SuperAdminCtx
from app.db.enums import RunStatus
from app.schemas import superadmin as S
from app.services import platform_operations as svc

router = APIRouter(prefix="/ops", tags=["superadmin-operations"], include_in_schema=False)

TenantFilter = Annotated[uuid.UUID | None, Query()]


@router.get("/runs", response_model=S.Paginated[S.OpsRunOut])
def list_runs(
    ctx: SuperAdminCtx,
    pg: Pagination,
    tenant_id: TenantFilter = None,
    run_status: Annotated[RunStatus | None, Query(alias="status")] = None,
) -> S.Paginated[S.OpsRunOut]:
    """Active runs, or runs in one status when `status` is given."""
    return svc.list_runs(
        ctx.db, tenant_id=tenant_id, run_status=run_status, page=pg.page, page_size=pg.page_size
    )


@router.post("/runs/{run_id}/cancel", response_model=S.RunCancelOut)
def cancel_run(
    run_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.RunCancelOut:
    return svc.request_run_cancel(
        ctx.db, admin=ctx.admin, request=request, run_id=run_id, reason=body.reason
    )


@router.get("/workflows", response_model=S.Paginated[S.OpsWorkflowOut])
def list_workflows(
    ctx: SuperAdminCtx, pg: Pagination, tenant_id: TenantFilter = None
) -> S.Paginated[S.OpsWorkflowOut]:
    return svc.list_workflows(ctx.db, tenant_id=tenant_id, page=pg.page, page_size=pg.page_size)


@router.post("/workflows/{workflow_id}/pause", response_model=S.WorkflowControlOut)
def pause_workflow(
    workflow_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.WorkflowControlOut:
    return svc.pause_workflow(
        ctx.db, admin=ctx.admin, request=request, workflow_id=workflow_id, reason=body.reason
    )


@router.post("/workflows/{workflow_id}/resume", response_model=S.WorkflowControlOut)
def resume_workflow(
    workflow_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.WorkflowControlOut:
    return svc.resume_workflow(
        ctx.db, admin=ctx.admin, request=request, workflow_id=workflow_id, reason=body.reason
    )


@router.get("/connections", response_model=S.Paginated[S.OpsConnectionOut])
def list_connections(
    ctx: SuperAdminCtx, pg: Pagination, tenant_id: TenantFilter = None
) -> S.Paginated[S.OpsConnectionOut]:
    return svc.list_connections(ctx.db, tenant_id=tenant_id, page=pg.page, page_size=pg.page_size)


@router.post(
    "/connections/{connection_id}/poll",
    response_model=S.PollQueuedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def force_poll(
    connection_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.PollQueuedOut:
    return svc.force_poll(
        admin=ctx.admin, request=request, connection_id=connection_id, reason=body.reason
    )


@router.get("/ai-control", response_model=S.AiControlOut)
def get_ai_control(ctx: SuperAdminCtx) -> S.AiControlOut:
    return svc.get_ai_control(ctx.db)


@router.post("/ai-control", response_model=S.AiControlOut)
def set_ai_control(
    body: S.AiControlRequest, ctx: SuperAdminCtx, request: Request
) -> S.AiControlOut:
    return svc.set_ai_control(ctx.db, admin=ctx.admin, request=request, body=body)


@router.get("/storage-cleanup", response_model=S.Paginated[S.StorageJobOut])
def list_storage_jobs(
    ctx: SuperAdminCtx,
    pg: Pagination,
    job_status: Annotated[Literal["pending", "dead"] | None, Query(alias="status")] = None,
) -> S.Paginated[S.StorageJobOut]:
    return svc.list_storage_jobs(
        ctx.db, job_status=job_status, page=pg.page, page_size=pg.page_size
    )


@router.post("/storage-cleanup/{job_id}/retry", response_model=S.StorageJobOut)
def retry_storage_job(
    job_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.StorageJobOut:
    return svc.retry_storage_job(
        ctx.db, admin=ctx.admin, request=request, job_id=job_id, reason=body.reason
    )
