from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException, Request, status
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import (
    ConnectionStatus,
    Plan,
    Role,
    RunStatus,
    SubscriptionStatus,
    TenantStatus,
    UsageMetric,
    WorkflowVersionStatus,
)
from app.db.models import (
    Connection,
    Department,
    DepartmentMember,
    Document,
    Membership,
    PlatformAdmin,
    Run,
    Subscription,
    Tenant,
    UsageRecord,
    User,
    Workflow,
    WorkflowVersion,
)
from app.schemas import superadmin as S
from app.services.platform_constants import TENANT_SCOPED_DELETE_ORDER
from app.services.platform_sanitize import escape_like, sanitize_text
from app.services.platform_security_log import extract_request_meta, record_platform_security_event
from app.services.storage_cleanup import enqueue_storage_cleanup, safe_storage_paths
from app.services.supabase_storage import delete_storage_batch
from app.services.tenant_lifecycle import PAUSE_REASON_COMPANY_SUSPENDED

logger = logging.getLogger("opsmind.platform.companies")

SUCCESS_RUN_STATUSES = (RunStatus.COMPLETED, RunStatus.SUCCEEDED)

_TRANSITIONS: dict[str, tuple[frozenset[TenantStatus], TenantStatus, str]] = {
    "suspend": (
        frozenset({TenantStatus.ACTIVE}),
        TenantStatus.SUSPENDED,
        "superadmin.company_suspended",
    ),
    "reactivate": (
        frozenset({TenantStatus.SUSPENDED}),
        TenantStatus.ACTIVE,
        "superadmin.company_reactivated",
    ),
    "soft_delete": (
        frozenset({TenantStatus.ACTIVE, TenantStatus.SUSPENDED}),
        TenantStatus.SOFT_DELETED,
        "superadmin.company_soft_deleted",
    ),
    "restore": (
        frozenset({TenantStatus.SOFT_DELETED}),
        TenantStatus.ACTIVE,
        "superadmin.company_restored",
    ),
}


def month_start_utc() -> datetime:
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _reject(
    *,
    admin: PlatformAdmin,
    request: Request | None,
    action: str,
    tenant_id: uuid.UUID,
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
        target_type="company",
        target_id=str(tenant_id),
        ip_address=ip,
        user_agent=ua,
        details={"reason": reason, "error": detail, "http_status": status_code},
    )
    return HTTPException(status_code, detail)


def get_tenant_or_404(db: Session, tenant_id: uuid.UUID, *, for_update: bool = False) -> Tenant:
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    if for_update:
        stmt = stmt.with_for_update()
    tenant = db.scalar(stmt)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    return tenant


def _grouped_counts(db: Session, stmt: Any) -> dict[uuid.UUID, int]:
    return {row[0]: int(row[1] or 0) for row in db.execute(stmt).all()}


def build_subscription_summary(sub: Subscription) -> S.SubscriptionSummary:
    next_billing_at = (
        sub.current_period_end
        if sub.status
        in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING, SubscriptionStatus.PAST_DUE)
        and not sub.cancel_at_period_end
        else None
    )
    return S.SubscriptionSummary(
        plan=sub.plan.value,
        status=sub.status.value,
        amount_minor=sub.amount_minor,
        currency=sub.currency,
        billing_interval=sub.billing_interval,
        started_at=sub.started_at,
        current_period_start=sub.current_period_start,
        current_period_end=sub.current_period_end,
        next_billing_at=next_billing_at,
        ended_at=sub.ended_at,
        trial_start=sub.trial_start,
        trial_end=sub.trial_end,
        cancel_at_period_end=bool(sub.cancel_at_period_end),
        stripe_customer_id=sub.stripe_customer_id,
        stripe_subscription_id=sub.stripe_subscription_id,
        has_stripe_subscription=bool(sub.stripe_subscription_id),
    )


def _owners_by_tenant(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[str | None, str | None]]:
    if not ids:
        return {}
    rows = db.execute(
        select(Membership.tenant_id, User.full_name, User.email)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id.in_(ids), Membership.role == Role.OWNER)
        .order_by(Membership.created_at.asc())
    ).all()
    out: dict[uuid.UUID, tuple[str | None, str | None]] = {}
    for tid, full_name, email in rows:
        if tid not in out:
            out[tid] = (full_name, email)
    return out


def _summaries(db: Session, tenants: list[Tenant]) -> list[S.CompanySummary]:
    ids = [t.id for t in tenants]
    if not ids:
        return []
    owners = _owners_by_tenant(db, ids)
    members = _grouped_counts(
        db,
        select(Membership.tenant_id, func.count())
        .where(Membership.tenant_id.in_(ids))
        .group_by(Membership.tenant_id),
    )
    depts = _grouped_counts(
        db,
        select(Department.tenant_id, func.count())
        .where(Department.tenant_id.in_(ids))
        .group_by(Department.tenant_id),
    )
    wfs = _grouped_counts(
        db,
        select(Workflow.tenant_id, func.count())
        .where(Workflow.tenant_id.in_(ids), Workflow.archived_at.is_(None))
        .group_by(Workflow.tenant_id),
    )
    return [
        S.CompanySummary(
            id=t.id,
            name=t.name,
            slug=t.slug,
            owner_name=owners.get(t.id, (None, None))[0],
            owner_email=owners.get(t.id, (None, None))[1],
            region=t.region.value,
            plan=t.plan.value,
            status=t.status.value,
            created_at=t.created_at,
            suspended_at=t.suspended_at,
            deleted_at=t.deleted_at,
            member_count=members.get(t.id, 0),
            department_count=depts.get(t.id, 0),
            workflow_count=wfs.get(t.id, 0),
        )
        for t in tenants
    ]


def list_companies(
    db: Session,
    *,
    q: str | None,
    status_filter: TenantStatus | None,
    plan: Plan | None,
    page: int,
    page_size: int,
) -> S.Paginated[S.CompanySummary]:
    stmt = select(Tenant)
    if q and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        stmt = stmt.where(
            Tenant.name.ilike(pattern, escape="\\") | Tenant.slug.ilike(pattern, escape="\\")
        )
    if status_filter is not None:
        stmt = stmt.where(Tenant.status == status_filter)
    if plan is not None:
        stmt = stmt.where(Tenant.plan == plan)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(Tenant.created_at.desc(), Tenant.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return S.Paginated[S.CompanySummary](
        items=_summaries(db, rows), total=total, page=page, page_size=page_size
    )


def company_stats(db: Session, tenant_id: uuid.UUID) -> S.CompanyStats:
    now = datetime.now(UTC)
    since = now - timedelta(days=30)
    m_start = month_start_utc()
    runs_by_status = {
        s.value: int(n)
        for s, n in db.execute(
            select(Run.status, func.count()).where(Run.tenant_id == tenant_id).group_by(Run.status)
        ).all()
    }
    row = db.execute(
        select(
            select(func.count())
            .where(Membership.tenant_id == tenant_id)
            .scalar_subquery()
            .label("members"),
            select(func.count())
            .where(Department.tenant_id == tenant_id)
            .scalar_subquery()
            .label("departments"),
            select(func.count())
            .where(Workflow.tenant_id == tenant_id, Workflow.archived_at.is_(None))
            .scalar_subquery()
            .label("workflows_total"),
            select(func.count(func.distinct(WorkflowVersion.workflow_id)))
            .where(
                WorkflowVersion.tenant_id == tenant_id,
                WorkflowVersion.status == WorkflowVersionStatus.PUBLISHED,
            )
            .scalar_subquery()
            .label("workflows_published"),
            select(func.count(func.distinct(WorkflowVersion.workflow_id)))
            .where(
                WorkflowVersion.tenant_id == tenant_id,
                WorkflowVersion.status == WorkflowVersionStatus.PAUSED,
            )
            .scalar_subquery()
            .label("workflows_paused"),
            select(func.count())
            .where(
                Connection.tenant_id == tenant_id,
                Connection.status != ConnectionStatus.REVOKED,
            )
            .scalar_subquery()
            .label("connections_total"),
            select(func.count())
            .where(
                Run.tenant_id == tenant_id,
                Run.created_at >= since,
                Run.status.in_(SUCCESS_RUN_STATUSES),
            )
            .scalar_subquery()
            .label("runs_30d_succeeded"),
            select(func.count())
            .where(
                Run.tenant_id == tenant_id,
                Run.created_at >= since,
                Run.status == RunStatus.FAILED,
            )
            .scalar_subquery()
            .label("runs_30d_failed"),
            select(func.coalesce(func.sum(UsageRecord.total_tokens), 0))
            .where(
                UsageRecord.tenant_id == tenant_id,
                UsageRecord.metric == UsageMetric.AI_TOKENS,
                UsageRecord.occurred_at >= m_start,
            )
            .scalar_subquery()
            .label("ai_tokens_month"),
            select(func.coalesce(func.sum(UsageRecord.cost_usd), 0))
            .where(
                UsageRecord.tenant_id == tenant_id,
                UsageRecord.metric == UsageMetric.AI_TOKENS,
                UsageRecord.occurred_at >= m_start,
            )
            .scalar_subquery()
            .label("ai_cost_usd_month"),
            select(func.coalesce(func.sum(Document.size_bytes), 0))
            .where(Document.tenant_id == tenant_id)
            .scalar_subquery()
            .label("storage_bytes"),
        )
    ).one()

    return S.CompanyStats(
        members=int(row.members or 0),
        departments=int(row.departments or 0),
        workflows_total=int(row.workflows_total or 0),
        workflows_published=int(row.workflows_published or 0),
        workflows_paused=int(row.workflows_paused or 0),
        connections_total=int(row.connections_total or 0),
        runs_by_status=runs_by_status,
        runs_30d_succeeded=int(row.runs_30d_succeeded or 0),
        runs_30d_failed=int(row.runs_30d_failed or 0),
        ai_tokens_month=int(row.ai_tokens_month or 0),
        ai_cost_usd_month=float(row.ai_cost_usd_month or 0),
        storage_bytes=int(row.storage_bytes or 0),
    )


def company_detail(db: Session, tenant_id: uuid.UUID) -> S.CompanyDetail:
    tenant = get_tenant_or_404(db, tenant_id)
    summary = _summaries(db, [tenant])[0]
    sub = db.scalar(
        select(Subscription)
        .where(Subscription.tenant_id == tenant_id)
        .order_by(Subscription.created_at.desc())
    )
    purge_at = None
    if tenant.status == TenantStatus.SOFT_DELETED and tenant.deleted_at is not None:
        purge_at = tenant.deleted_at + timedelta(
            hours=get_settings().superadmin_purge_retention_hours
        )
    return S.CompanyDetail(
        **summary.model_dump(),
        suspended_reason=tenant.suspended_reason,
        deleted_reason=tenant.deleted_reason,
        monthly_ai_cost_cap_usd=float(tenant.monthly_ai_cost_cap_usd or 0),
        subscription=build_subscription_summary(sub) if sub is not None else None,
        purge_eligible_at=purge_at,
        stats=company_stats(db, tenant_id),
    )


def list_company_connections(
    db: Session, tenant_id: uuid.UUID, *, page: int, page_size: int
) -> S.Paginated[S.CompanyConnectionOut]:
    get_tenant_or_404(db, tenant_id)
    total = int(
        db.scalar(select(func.count()).where(Connection.tenant_id == tenant_id)) or 0
    )
    rows = db.scalars(
        select(Connection)
        .where(Connection.tenant_id == tenant_id)
        .order_by(Connection.created_at.desc(), Connection.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return S.Paginated[S.CompanyConnectionOut](
        items=[
            S.CompanyConnectionOut(
                id=c.id,
                provider=c.provider,
                display_name=c.display_name,
                external_account_id=c.external_account_id,
                department_id=c.department_id,
                status=c.status.value,
                last_health_check_at=c.last_health_check_at,
                last_error=sanitize_text(c.last_error),
            )
            for c in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def list_company_members(
    db: Session, tenant_id: uuid.UUID, *, page: int, page_size: int
) -> S.Paginated[S.CompanyMemberOut]:
    get_tenant_or_404(db, tenant_id)
    total = int(db.scalar(select(func.count()).where(Membership.tenant_id == tenant_id)) or 0)
    rows = db.execute(
        select(
            Membership.user_id,
            User.email,
            User.full_name,
            Membership.role,
            User.is_active,
            Membership.created_at,
        )
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == tenant_id)
        .order_by(Membership.created_at, User.email)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        S.CompanyMemberOut(
            user_id=r.user_id,
            email=r.email,
            full_name=r.full_name,
            role=r.role.value,
            is_active=r.is_active,
            joined_at=r.created_at,
        )
        for r in rows
    ]
    return S.Paginated[S.CompanyMemberOut](items=items, total=total, page=page, page_size=page_size)


def list_company_departments(
    db: Session, tenant_id: uuid.UUID, *, page: int, page_size: int
) -> S.Paginated[S.CompanyDepartmentOut]:
    get_tenant_or_404(db, tenant_id)
    total = int(db.scalar(select(func.count()).where(Department.tenant_id == tenant_id)) or 0)
    depts = list(
        db.scalars(
            select(Department)
            .where(Department.tenant_id == tenant_id)
            .order_by(Department.name, Department.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    ids = [d.id for d in depts]
    members = (
        _grouped_counts(
            db,
            select(DepartmentMember.department_id, func.count())
            .where(DepartmentMember.tenant_id == tenant_id, DepartmentMember.department_id.in_(ids))
            .group_by(DepartmentMember.department_id),
        )
        if ids
        else {}
    )
    wfs = (
        _grouped_counts(
            db,
            select(Workflow.department_id, func.count())
            .where(
                Workflow.tenant_id == tenant_id,
                Workflow.department_id.in_(ids),
                Workflow.archived_at.is_(None),
            )
            .group_by(Workflow.department_id),
        )
        if ids
        else {}
    )
    items = [
        S.CompanyDepartmentOut(
            id=d.id,
            name=d.name,
            code=d.code,
            department_type=d.department_type.value,
            status=d.status.value,
            member_count=members.get(d.id, 0),
            workflow_count=wfs.get(d.id, 0),
        )
        for d in depts
    ]
    return S.Paginated[S.CompanyDepartmentOut](
        items=items, total=total, page=page, page_size=page_size
    )


def pause_published_versions(db: Session, tenant_id: uuid.UUID) -> int:
    result = db.execute(
        update(WorkflowVersion)
        .where(
            WorkflowVersion.tenant_id == tenant_id,
            WorkflowVersion.status == WorkflowVersionStatus.PUBLISHED,
        )
        .values(
            status=WorkflowVersionStatus.PAUSED,
            pause_reason=PAUSE_REASON_COMPANY_SUSPENDED,
        )
    )
    return int(result.rowcount or 0)


def change_company_status(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    tenant_id: uuid.UUID,
    action: str,
    reason: str | None,
) -> S.LifecycleResult:
    allowed_from, target, log_action = _TRANSITIONS[action]
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise _reject(
            admin=admin,
            request=request,
            action=log_action,
            tenant_id=tenant_id,
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company not found",
            reason=reason,
        )
    previous = tenant.status
    if previous not in allowed_from:
        raise _reject(
            admin=admin,
            request=request,
            action=log_action,
            tenant_id=tenant_id,
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot {action.replace('_', '-')} a company that is {previous.value}",
            reason=reason,
        )

    now = datetime.now(UTC)
    paused = 0
    tenant.status = target
    if target == TenantStatus.SUSPENDED:
        tenant.suspended_at = now
        tenant.suspended_reason = reason
    elif target == TenantStatus.SOFT_DELETED:
        tenant.deleted_at = now
        tenant.deleted_reason = reason
    elif action == "reactivate":
        tenant.suspended_at = None
        tenant.suspended_reason = None
    elif action == "restore":
        tenant.deleted_at = None
        tenant.deleted_reason = None
        tenant.suspended_at = None
        tenant.suspended_reason = None
    if target in (TenantStatus.SUSPENDED, TenantStatus.SOFT_DELETED):
        paused = pause_published_versions(db, tenant_id)

    ip, ua = extract_request_meta(request)
    record_platform_security_event(
        db,
        action=log_action,
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="company",
        target_id=str(tenant_id),
        ip_address=ip,
        user_agent=ua,
        details={
            "reason": reason,
            "from": previous.value,
            "to": target.value,
            "paused_workflow_versions": paused,
        },
    )
    db.flush()
    return S.LifecycleResult(
        id=tenant.id,
        slug=tenant.slug,
        previous_status=previous.value,
        status=target.value,
        paused_workflow_versions=paused,
    )


def delete_storage_objects(
    paths: list[str],
    *,
    tenant_id: uuid.UUID,
    http_client: httpx.Client | None = None,
) -> tuple[int, int]:
    safe = safe_storage_paths(paths, tenant_id)
    deleted = failed = 0
    for i in range(0, len(safe), 100):
        chunk = safe[i : i + 100]
        if delete_storage_batch(chunk, http_client=http_client) is None:
            deleted += len(chunk)
        else:
            failed += len(chunk)
    return deleted, failed


def purge_company(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    tenant_id: uuid.UUID,
    body: S.PurgeRequest,
) -> tuple[S.PurgeResult, list[str]]:
    action = "superadmin.company_purged"
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise _reject(
            admin=admin, request=request, action=action, tenant_id=tenant_id,
            status_code=status.HTTP_404_NOT_FOUND, detail="Company not found", reason=body.reason,
        )
    slug = tenant.slug
    if tenant.status != TenantStatus.SOFT_DELETED:
        raise _reject(
            admin=admin, request=request, action=action, tenant_id=tenant_id,
            status_code=status.HTTP_409_CONFLICT,
            detail="Company must be soft-deleted before it can be permanently deleted",
            reason=body.reason,
        )
    retention = timedelta(hours=get_settings().superadmin_purge_retention_hours)
    if tenant.deleted_at is None or datetime.now(UTC) < tenant.deleted_at + retention:
        raise _reject(
            admin=admin, request=request, action=action, tenant_id=tenant_id,
            status_code=status.HTTP_409_CONFLICT,
            detail="Retention window has not elapsed since the company was soft-deleted",
            reason=body.reason,
        )
    if body.confirm_slug != slug or body.confirmation_phrase != f"DELETE {slug}":
        raise _reject(
            admin=admin, request=request, action=action, tenant_id=tenant_id,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Confirmation does not match the company slug",
            reason=body.reason,
        )
    live_paid = db.scalar(
        select(func.count()).where(
            Subscription.tenant_id == tenant_id,
            Subscription.stripe_subscription_id.is_not(None),
            Subscription.status.in_(
                [
                    SubscriptionStatus.ACTIVE,
                    SubscriptionStatus.TRIALING,
                    SubscriptionStatus.PAST_DUE,
                ]
            ),
        )
    )
    if live_paid:
        raise _reject(
            admin=admin, request=request, action=action, tenant_id=tenant_id,
            status_code=status.HTTP_409_CONFLICT,
            detail="Company has an active, trialing or past-due paid subscription; cancel it first",
            reason=body.reason,
        )

    storage_paths = [
        p
        for p in db.scalars(
            select(Document.storage_path).where(
                Document.tenant_id == tenant_id, Document.storage_path.is_not(None)
            )
        ).all()
        if p
    ]
    enqueue_storage_cleanup(db, tenant_id=tenant_id, paths=storage_paths)
    db.execute(text("SET LOCAL statement_timeout = '120s'"))
    rows_deleted: dict[str, int] = {}
    for table, column in TENANT_SCOPED_DELETE_ORDER:
        res = db.execute(text(f"DELETE FROM {table} WHERE {column} = :t"), {"t": tenant_id})  # noqa: S608
        rows_deleted[table] = int(res.rowcount or 0)
    res = db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
    rows_deleted["tenants"] = int(res.rowcount or 0)

    ip, ua = extract_request_meta(request)
    record_platform_security_event(
        db,
        action=action,
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="company",
        target_id=str(tenant_id),
        ip_address=ip,
        user_agent=ua,
        details={
            "reason": body.reason,
            "slug": slug,
            "rows_deleted": rows_deleted,
            "storage_objects_pending": len(storage_paths),
        },
    )
    db.flush()
    return (
        S.PurgeResult(tenant_id=tenant_id, slug=slug, rows_deleted=rows_deleted),
        storage_paths,
    )
