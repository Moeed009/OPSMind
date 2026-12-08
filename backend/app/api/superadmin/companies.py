from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.superadmin.common import Pagination
from app.api.superadmin_deps import SuperAdminCtx
from app.db.enums import Plan, TenantStatus
from app.db.platform_session import get_platform_session_factory
from app.schemas import superadmin as S
from app.services import platform_companies as svc
from app.services.platform_security_log import extract_request_meta, record_platform_security_event
from app.services.storage_cleanup import finish_storage_cleanup

router = APIRouter(prefix="/companies", tags=["superadmin-companies"], include_in_schema=False)


@router.get("", response_model=S.Paginated[S.CompanySummary])
def list_companies(
    ctx: SuperAdminCtx,
    pg: Pagination,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: Annotated[TenantStatus | None, Query()] = None,
    plan: Annotated[Plan | None, Query()] = None,
) -> S.Paginated[S.CompanySummary]:
    return svc.list_companies(
        ctx.db, q=q, status_filter=status, plan=plan, page=pg.page, page_size=pg.page_size
    )


@router.get("/{tenant_id}", response_model=S.CompanyDetail)
def get_company(tenant_id: uuid.UUID, ctx: SuperAdminCtx) -> S.CompanyDetail:
    return svc.company_detail(ctx.db, tenant_id)


@router.get("/{tenant_id}/members", response_model=S.Paginated[S.CompanyMemberOut])
def get_company_members(
    tenant_id: uuid.UUID, ctx: SuperAdminCtx, pg: Pagination
) -> S.Paginated[S.CompanyMemberOut]:
    return svc.list_company_members(ctx.db, tenant_id, page=pg.page, page_size=pg.page_size)


@router.get("/{tenant_id}/departments", response_model=S.Paginated[S.CompanyDepartmentOut])
def get_company_departments(
    tenant_id: uuid.UUID, ctx: SuperAdminCtx, pg: Pagination
) -> S.Paginated[S.CompanyDepartmentOut]:
    return svc.list_company_departments(ctx.db, tenant_id, page=pg.page, page_size=pg.page_size)


@router.get("/{tenant_id}/connections", response_model=S.Paginated[S.CompanyConnectionOut])
def get_company_connections(
    tenant_id: uuid.UUID, ctx: SuperAdminCtx, pg: Pagination
) -> S.Paginated[S.CompanyConnectionOut]:
    return svc.list_company_connections(ctx.db, tenant_id, page=pg.page, page_size=pg.page_size)


@router.get("/{tenant_id}/stats", response_model=S.CompanyStats)
def get_company_stats(tenant_id: uuid.UUID, ctx: SuperAdminCtx) -> S.CompanyStats:
    svc.get_tenant_or_404(ctx.db, tenant_id)
    return svc.company_stats(ctx.db, tenant_id)


@router.post("/{tenant_id}/suspend", response_model=S.LifecycleResult)
def suspend_company(
    tenant_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.LifecycleResult:
    return svc.change_company_status(
        ctx.db, admin=ctx.admin, request=request, tenant_id=tenant_id,
        action="suspend", reason=body.reason,
    )


@router.post("/{tenant_id}/reactivate", response_model=S.LifecycleResult)
def reactivate_company(
    tenant_id: uuid.UUID,
    ctx: SuperAdminCtx,
    request: Request,
    body: S.OptionalReasonRequest | None = None,
) -> S.LifecycleResult:
    return svc.change_company_status(
        ctx.db, admin=ctx.admin, request=request, tenant_id=tenant_id,
        action="reactivate", reason=body.reason if body else None,
    )


@router.post("/{tenant_id}/soft-delete", response_model=S.LifecycleResult)
def soft_delete_company(
    tenant_id: uuid.UUID, body: S.LifecycleRequest, ctx: SuperAdminCtx, request: Request
) -> S.LifecycleResult:
    return svc.change_company_status(
        ctx.db, admin=ctx.admin, request=request, tenant_id=tenant_id,
        action="soft_delete", reason=body.reason,
    )


@router.post("/{tenant_id}/restore", response_model=S.LifecycleResult)
def restore_company(
    tenant_id: uuid.UUID,
    ctx: SuperAdminCtx,
    request: Request,
    body: S.OptionalReasonRequest | None = None,
) -> S.LifecycleResult:
    return svc.change_company_status(
        ctx.db, admin=ctx.admin, request=request, tenant_id=tenant_id,
        action="restore", reason=body.reason if body else None,
    )


@router.post("/{tenant_id}/permanent-delete", response_model=S.PurgeResult)
def permanent_delete_company(
    tenant_id: uuid.UUID, body: S.PurgeRequest, ctx: SuperAdminCtx, request: Request
) -> S.PurgeResult:
    with get_platform_session_factory()() as pdb, pdb.begin():
        result, storage_paths = svc.purge_company(
            pdb, admin=ctx.admin, request=request, tenant_id=tenant_id, body=body
        )
    deleted, failed = svc.delete_storage_objects(storage_paths, tenant_id=tenant_id)
    if failed == 0:
        with get_platform_session_factory()() as pdb, pdb.begin():
            finish_storage_cleanup(pdb, tenant_id=tenant_id)
    result.storage_objects_deleted = deleted
    result.storage_objects_failed = failed
    ip, ua = extract_request_meta(request)
    record_platform_security_event(
        None,
        action="superadmin.company_purge_storage_cleanup",
        outcome="succeeded" if failed == 0 else "partial",
        actor_admin_id=ctx.admin.id,
        actor_email=ctx.admin.email,
        target_type="company",
        target_id=str(tenant_id),
        ip_address=ip,
        user_agent=ua,
        details={"objects_deleted": deleted, "objects_failed": failed},
    )
    return result
