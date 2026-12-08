from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.superadmin.common import Pagination
from app.api.superadmin_deps import SuperAdminCtx
from app.db.enums import Plan
from app.schemas import superadmin as S
from app.services import platform_billing as svc

router = APIRouter(prefix="/billing", tags=["superadmin-billing"], include_in_schema=False)


@router.get("/overview", response_model=S.BillingOverviewOut)
def get_billing_overview(ctx: SuperAdminCtx) -> S.BillingOverviewOut:
    return svc.get_billing_overview(ctx.db)


@router.get("/subscriptions", response_model=S.Paginated[S.CompanyBillingRowOut])
def list_billing_subscriptions(
    ctx: SuperAdminCtx,
    pg: Pagination,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status: Annotated[str | None, Query(max_length=32)] = None,
    plan: Annotated[Plan | None, Query()] = None,
) -> S.Paginated[S.CompanyBillingRowOut]:
    return svc.list_company_subscriptions(
        ctx.db,
        q=q,
        status_filter=status,
        plan=plan,
        page=pg.page,
        page_size=pg.page_size,
    )


@router.get("/companies/{tenant_id}", response_model=S.CompanyBillingDetailOut)
def get_company_billing_detail(
    tenant_id: uuid.UUID, ctx: SuperAdminCtx
) -> S.CompanyBillingDetailOut:
    return svc.get_company_billing_detail(ctx.db, tenant_id)


@router.post("/companies/{tenant_id}/sync", response_model=S.BillingSyncResultOut)
def sync_company_billing(
    tenant_id: uuid.UUID, ctx: SuperAdminCtx, request: Request
) -> S.BillingSyncResultOut:
    return svc.sync_company_billing_from_stripe(
        ctx.db, admin=ctx.admin, request=request, tenant_id=tenant_id
    )
