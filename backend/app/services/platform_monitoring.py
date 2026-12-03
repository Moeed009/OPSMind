"""Platform Super Admin monitoring, AI usage, integration health, system probes, and security logs."""
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.db.enums import (
    ConnectionStatus,
    RunStatus,
    TenantStatus,
    UsageMetric,
    WorkflowVersionStatus,
)
from app.db.models import (
    AIRun,
    Connection,
    Department,
    Document,
    PlatformSecurityLog,
    Run,
    Tenant,
    UsageRecord,
    User,
    Workflow,
    WorkflowVersion,
)
from app.schemas import superadmin as S
from app.services.platform_constants import ACTIVE_CONNECTOR_PROVIDERS
from app.services.platform_sanitize import sanitize_text

SUCCESS_RUN_STATUSES = (RunStatus.COMPLETED, RunStatus.SUCCEEDED)
FAILING_CONN_STATUSES = (ConnectionStatus.DEGRADED, ConnectionStatus.ERROR)


def _month_start_utc() -> datetime:
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def get_overview(db: Session) -> S.OverviewOut:
    now = datetime.now(UTC)
    since_30 = now - timedelta(days=30)
    m_start = _month_start_utc()

    company_counts = {
        st: int(n)
        for st, n in db.execute(select(Tenant.status, func.count()).group_by(Tenant.status)).all()
    }
    users_total = int(db.scalar(select(func.count(User.id))) or 0)
    users_active = int(db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0)
    departments_total = int(db.scalar(select(func.count(Department.id))) or 0)
    workflows_total = int(
        db.scalar(select(func.count(Workflow.id)).where(Workflow.archived_at.is_(None))) or 0
    )
    workflows_published = int(
        db.scalar(
            select(func.count(func.distinct(WorkflowVersion.workflow_id))).where(
                WorkflowVersion.status == WorkflowVersionStatus.PUBLISHED
            )
        )
        or 0
    )

    runs_succeeded = int(
        db.scalar(select(func.count(Run.id)).where(Run.status.in_(SUCCESS_RUN_STATUSES))) or 0
    )
    runs_failed = int(
        db.scalar(select(func.count(Run.id)).where(Run.status == RunStatus.FAILED)) or 0
    )
    runs_succeeded_30d = int(
        db.scalar(
            select(func.count(Run.id)).where(
                Run.created_at >= since_30, Run.status.in_(SUCCESS_RUN_STATUSES)
            )
        )
        or 0
    )
    runs_failed_30d = int(
        db.scalar(
            select(func.count(Run.id)).where(
                Run.created_at >= since_30, Run.status == RunStatus.FAILED
            )
        )
        or 0
    )

    ai_tokens_month, ai_cost_month = db.execute(
        select(
            func.coalesce(func.sum(UsageRecord.total_tokens), 0),
            func.coalesce(func.sum(UsageRecord.cost_usd), 0),
        ).where(UsageRecord.metric == UsageMetric.AI_TOKENS, UsageRecord.occurred_at >= m_start)
    ).one()
    storage_bytes = int(
        db.scalar(select(func.coalesce(func.sum(Document.size_bytes), 0))) or 0
    )

    return S.OverviewOut(
        companies_total=sum(company_counts.values()),
        companies_active=company_counts.get(TenantStatus.ACTIVE, 0),
        companies_suspended=company_counts.get(TenantStatus.SUSPENDED, 0),
        companies_soft_deleted=company_counts.get(TenantStatus.SOFT_DELETED, 0),
        users_total=users_total,
        users_active=users_active,
        departments_total=departments_total,
        workflows_total=workflows_total,
        workflows_published=workflows_published,
        runs_succeeded=runs_succeeded,
        runs_failed=runs_failed,
        runs_succeeded_30d=runs_succeeded_30d,
        runs_failed_30d=runs_failed_30d,
        ai_tokens_month=int(ai_tokens_month or 0),
        ai_cost_usd_month=float(ai_cost_month or 0),
        storage_bytes=storage_bytes,
    )


def get_workflows_monitoring(db: Session, *, days: int) -> S.WorkflowsMonitoringOut:
    since = datetime.now(UTC) - timedelta(days=days)
    executions_by_status = {
        st.value: int(n)
        for st, n in db.execute(
            select(Run.status, func.count()).where(Run.created_at >= since).group_by(Run.status)
        ).all()
    }

    day_col = func.date_trunc("day", Run.created_at).label("day")
    trend_rows = db.execute(
        select(
            day_col,
            func.sum(case((Run.status.in_(SUCCESS_RUN_STATUSES), 1), else_=0)).label("succeeded"),
            func.sum(case((Run.status == RunStatus.FAILED, 1), else_=0)).label("failed"),
            func.sum(
                case(
                    (
                        ~Run.status.in_([*SUCCESS_RUN_STATUSES, RunStatus.FAILED]),
                        1,
                    ),
                    else_=0,
                )
            ).label("other"),
        )
        .where(Run.created_at >= since)
        .group_by(day_col)
        .order_by(day_col.asc())
    ).all()
    trend = [
        S.RunTrendPoint(
            day=r.day.date().isoformat(),
            succeeded=int(r.succeeded or 0),
            failed=int(r.failed or 0),
            other=int(r.other or 0),
        )
        for r in trend_rows
    ]

    failed_rows = db.execute(
        select(
            Run.id,
            Run.tenant_id,
            Tenant.name.label("tenant_name"),
            Run.workflow_id,
            Run.status,
            Run.error,
            Run.finished_at,
            Run.created_at,
        )
        .join(Tenant, Tenant.id == Run.tenant_id)
        .where(Run.created_at >= since, Run.status == RunStatus.FAILED)
        .order_by(Run.created_at.desc())
        .limit(25)
    ).all()
    recent_failed = [
        S.FailedRunOut(
            run_id=r.id,
            tenant_id=r.tenant_id,
            tenant_name=r.tenant_name,
            workflow_id=r.workflow_id,
            status=r.status.value,
            error=sanitize_text(r.error, max_len=240),
            finished_at=r.finished_at,
            created_at=r.created_at,
        )
        for r in failed_rows
    ]

    comp_rows = db.execute(
        select(
            Run.tenant_id,
            Tenant.name.label("tenant_name"),
            func.count(Run.id).label("total"),
            func.sum(case((Run.status.in_(SUCCESS_RUN_STATUSES), 1), else_=0)).label("succeeded"),
            func.sum(case((Run.status == RunStatus.FAILED, 1), else_=0)).label("failed"),
        )
        .join(Tenant, Tenant.id == Run.tenant_id)
        .where(Run.created_at >= since)
        .group_by(Run.tenant_id, Tenant.name)
        .order_by(func.count(Run.id).desc())
        .limit(25)
    ).all()
    by_company = [
        S.CompanyRunBreakdown(
            tenant_id=r.tenant_id,
            tenant_name=r.tenant_name,
            total=int(r.total or 0),
            succeeded=int(r.succeeded or 0),
            failed=int(r.failed or 0),
        )
        for r in comp_rows
    ]

    return S.WorkflowsMonitoringOut(
        days=days,
        executions_by_status=executions_by_status,
        trend=trend,
        recent_failed=recent_failed,
        by_company=by_company,
    )


def get_ai_usage(db: Session, *, days: int) -> S.AiUsageOut:
    since = datetime.now(UTC) - timedelta(days=days)
    base_filter = (
        UsageRecord.metric == UsageMetric.AI_TOKENS,
        UsageRecord.occurred_at >= since,
    )

    total_tokens, total_cost = db.execute(
        select(
            func.coalesce(func.sum(UsageRecord.total_tokens), 0),
            func.coalesce(func.sum(UsageRecord.cost_usd), 0),
        ).where(*base_filter)
    ).one()

    comp_rows = db.execute(
        select(
            UsageRecord.tenant_id,
            Tenant.name.label("tenant_name"),
            func.count(UsageRecord.id).label("calls"),
            func.coalesce(func.sum(UsageRecord.total_tokens), 0).label("tokens"),
            func.coalesce(func.sum(UsageRecord.cost_usd), 0).label("cost_usd"),
        )
        .join(Tenant, Tenant.id == UsageRecord.tenant_id)
        .where(*base_filter)
        .group_by(UsageRecord.tenant_id, Tenant.name)
        .order_by(func.coalesce(func.sum(UsageRecord.cost_usd), 0).desc())
        .limit(50)
    ).all()
    by_company = [
        S.AiUsageRow(
            key=str(r.tenant_id),
            label=r.tenant_name,
            calls=int(r.calls or 0),
            tokens=int(r.tokens or 0),
            cost_usd=float(r.cost_usd or 0),
        )
        for r in comp_rows
    ]

    prov_col = func.coalesce(UsageRecord.provider, "unknown").label("provider")
    prov_rows = db.execute(
        select(
            prov_col,
            func.count(UsageRecord.id).label("calls"),
            func.coalesce(func.sum(UsageRecord.total_tokens), 0).label("tokens"),
            func.coalesce(func.sum(UsageRecord.cost_usd), 0).label("cost_usd"),
        )
        .where(*base_filter)
        .group_by(prov_col)
        .order_by(func.coalesce(func.sum(UsageRecord.cost_usd), 0).desc())
    ).all()
    by_provider = [
        S.AiUsageRow(
            key=str(r.provider),
            label=str(r.provider),
            calls=int(r.calls or 0),
            tokens=int(r.tokens or 0),
            cost_usd=float(r.cost_usd or 0),
        )
        for r in prov_rows
    ]

    m_prov_col = func.coalesce(UsageRecord.provider, "unknown").label("provider")
    m_model_col = func.coalesce(UsageRecord.model, "unknown").label("model")
    model_rows = db.execute(
        select(
            m_prov_col,
            m_model_col,
            func.count(UsageRecord.id).label("calls"),
            func.coalesce(func.sum(UsageRecord.total_tokens), 0).label("tokens"),
            func.coalesce(func.sum(UsageRecord.cost_usd), 0).label("cost_usd"),
        )
        .where(*base_filter)
        .group_by(m_prov_col, m_model_col)
        .order_by(func.coalesce(func.sum(UsageRecord.cost_usd), 0).desc())
        .limit(50)
    ).all()
    by_model = [
        S.AiModelRow(
            provider=str(r.provider),
            model=str(r.model),
            calls=int(r.calls or 0),
            tokens=int(r.tokens or 0),
            cost_usd=float(r.cost_usd or 0),
        )
        for r in model_rows
    ]

    err_rows = db.execute(
        select(
            AIRun.provider,
            func.coalesce(AIRun.error_code, "unknown").label("error_code"),
            func.count(AIRun.id).label("cnt"),
        )
        .where(AIRun.created_at >= since, AIRun.status == "failed")
        .group_by(AIRun.provider, AIRun.error_code)
        .order_by(func.count(AIRun.id).desc())
        .limit(50)
    ).all()
    errors_by_code = [
        S.AiErrorRow(
            provider=str(r.provider),
            error_code=str(r.error_code),
            count=int(r.cnt or 0),
        )
        for r in err_rows
    ]

    rate_rows = db.execute(
        select(
            AIRun.provider,
            func.count(AIRun.id).label("total_runs"),
            func.sum(case((AIRun.status == "failed", 1), else_=0)).label("failed_runs"),
        )
        .where(AIRun.created_at >= since)
        .group_by(AIRun.provider)
        .order_by(AIRun.provider.asc())
    ).all()
    error_rates = [
        S.AiProviderErrorRate(
            provider=str(r.provider),
            total_runs=int(r.total_runs or 0),
            failed_runs=int(r.failed_runs or 0),
            error_rate=(
                round(float(r.failed_runs or 0) / float(r.total_runs), 4)
                if r.total_runs
                else 0.0
            ),
        )
        for r in rate_rows
    ]

    return S.AiUsageOut(
        days=days,
        total_tokens=int(total_tokens or 0),
        total_cost_usd=float(total_cost or 0),
        by_company=by_company,
        by_provider=by_provider,
        by_model=by_model,
        errors_by_code=errors_by_code,
        error_rates=error_rates,
    )


def get_integrations_health(db: Session) -> S.IntegrationsOut:
    # Explicitly select ONLY safe metadata columns — NEVER select credentials_ciphertext or sync_cursor.
    agg_rows = db.execute(
        select(
            Connection.provider,
            Connection.status,
            func.count(Connection.id).label("cnt"),
            func.max(Connection.last_health_check_at).label("last_check"),
        )
        .where(Connection.provider.in_(ACTIVE_CONNECTOR_PROVIDERS))
        .group_by(Connection.provider, Connection.status)
    ).all()

    by_provider: dict[str, dict[str, int]] = {p: {} for p in ACTIVE_CONNECTOR_PROVIDERS}
    last_check: dict[str, datetime | None] = {p: None for p in ACTIVE_CONNECTOR_PROVIDERS}
    for r in agg_rows:
        p = str(r.provider)
        st = r.status.value if hasattr(r.status, "value") else str(r.status)
        by_provider[p][st] = by_provider[p].get(st, 0) + int(r.cnt or 0)
        if r.last_check is not None:
            prev = last_check[p]
            if prev is None or r.last_check > prev:
                last_check[p] = r.last_check

    providers = []
    for p in ACTIVE_CONNECTOR_PROVIDERS:
        counts = by_provider[p]
        failing = sum(counts.get(s.value, 0) for s in FAILING_CONN_STATUSES)
        providers.append(
            S.ProviderHealthOut(
                provider=p,
                total=sum(counts.values()),
                status_counts=counts,
                failing=failing,
                last_health_check_at=last_check[p],
            )
        )

    fail_rows = db.execute(
        select(
            Connection.id,
            Connection.tenant_id,
            Tenant.name.label("tenant_name"),
            Connection.department_id,
            Connection.provider,
            Connection.status,
            Connection.last_error,
            Connection.last_health_check_at,
        )
        .join(Tenant, Tenant.id == Connection.tenant_id)
        .where(
            Connection.provider.in_(ACTIVE_CONNECTOR_PROVIDERS),
            Connection.status.in_(FAILING_CONN_STATUSES),
        )
        .order_by(Connection.updated_at.desc())
        .limit(50)
    ).all()

    failing_connections = [
        S.FailingConnectionOut(
            id=r.id,
            tenant_id=r.tenant_id,
            tenant_name=r.tenant_name,
            department_id=r.department_id,
            provider=str(r.provider),
            status=r.status.value,
            last_error=sanitize_text(r.last_error, max_len=240),
            last_health_check_at=r.last_health_check_at,
        )
        for r in fail_rows
    ]
    return S.IntegrationsOut(providers=providers, failing_connections=failing_connections)


def _probe_db(db: Session) -> S.ProbeOut:
    from sqlalchemy import text

    t0 = time.monotonic()
    try:
        db.execute(text("SELECT 1"))
        return S.ProbeOut(
            name="supabase_db",
            status="healthy",
            latency_ms=int((time.monotonic() - t0) * 1000),
            detail="SELECT 1 succeeded",
        )
    except SQLAlchemyError as exc:
        return S.ProbeOut(
            name="supabase_db",
            status="unhealthy",
            latency_ms=int((time.monotonic() - t0) * 1000),
            detail=f"Database error: {type(exc).__name__}",
        )


def _probe_storage() -> S.ProbeOut:
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()
    if not base_url or not key:
        return S.ProbeOut(
            name="supabase_storage",
            status="unconfigured",
            detail="SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY not configured",
        )
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=2.5) as client:
            resp = client.get(
                f"{base_url}/storage/v1/bucket/{bucket}",
                headers={"Authorization": f"Bearer {key}", "apikey": key},
            )
        ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code < 400:
            return S.ProbeOut(
                name="supabase_storage",
                status="healthy",
                latency_ms=ms,
                detail=f"Bucket '{bucket}' reachable (HTTP {resp.status_code})",
            )
        return S.ProbeOut(
            name="supabase_storage",
            status="degraded",
            latency_ms=ms,
            detail=f"Bucket check returned HTTP {resp.status_code}",
        )
    except httpx.HTTPError as exc:
        return S.ProbeOut(
            name="supabase_storage",
            status="unhealthy",
            latency_ms=int((time.monotonic() - t0) * 1000),
            detail=f"Storage transport error: {type(exc).__name__}",
        )


def _probe_redis() -> S.ProbeOut:
    from app.api.health import get_redis_client

    t0 = time.monotonic()
    try:
        ok = bool(get_redis_client().ping())
        ms = int((time.monotonic() - t0) * 1000)
        return S.ProbeOut(
            name="redis",
            status="healthy" if ok else "unhealthy",
            latency_ms=ms,
            detail="PING -> PONG" if ok else "PING returned false",
        )
    except Exception as exc:  # noqa: BLE001
        return S.ProbeOut(
            name="redis",
            status="unhealthy",
            latency_ms=int((time.monotonic() - t0) * 1000),
            detail=f"Redis error: {type(exc).__name__}",
        )


def _probe_celery(redis_ok: bool) -> S.ProbeOut:
    if not redis_ok:
        return S.ProbeOut(
            name="celery",
            status="degraded",
            detail="Skipped worker ping because Redis broker is unavailable",
        )
    t0 = time.monotonic()
    try:
        replies = celery_app.control.ping(timeout=1.5)
        ms = int((time.monotonic() - t0) * 1000)
        if replies:
            return S.ProbeOut(
                name="celery",
                status="healthy",
                latency_ms=ms,
                detail=f"{len(replies)} worker(s) responded",
            )
        return S.ProbeOut(
            name="celery",
            status="degraded",
            latency_ms=ms,
            detail="No Celery workers responded to ping",
        )
    except Exception as exc:  # noqa: BLE001
        return S.ProbeOut(
            name="celery",
            status="unhealthy",
            latency_ms=int((time.monotonic() - t0) * 1000),
            detail=f"Celery inspect error: {type(exc).__name__}",
        )


def _probe_queue(redis_ok: bool) -> S.ProbeOut:
    from app.services.platform_alerts import QUEUE_BACKLOG_OVER, queue_depth

    if not redis_ok:
        return S.ProbeOut(name="task_queue", status="degraded", detail="Skipped because Redis is unavailable")
    try:
        depth = queue_depth()
    except Exception as exc:  # noqa: BLE001
        return S.ProbeOut(name="task_queue", status="unhealthy", detail=f"Redis error: {type(exc).__name__}")
    return S.ProbeOut(
        name="task_queue",
        status="degraded" if depth > QUEUE_BACKLOG_OVER else "healthy",
        detail=f"{depth} task(s) waiting",
    )


def _probe_scheduler(db: Session) -> S.ProbeOut:
    from app.services.platform_alerts import HEARTBEAT_STALE_AFTER, last_heartbeat

    beat_at = last_heartbeat(db)
    if beat_at is None:
        return S.ProbeOut(name="scheduler", status="unhealthy", detail="No heartbeat recorded yet")
    age = datetime.now(UTC) - beat_at
    return S.ProbeOut(
        name="scheduler",
        status="healthy" if age <= HEARTBEAT_STALE_AFTER else "unhealthy",
        detail=f"Last heartbeat {max(0, int(age.total_seconds()))} s ago",
    )


def get_system_health(db: Session) -> S.SystemHealthOut:
    api_probe = S.ProbeOut(name="fastapi", status="healthy", latency_ms=0, detail="Process serving")
    db_probe = _probe_db(db)
    storage_probe = _probe_storage()
    redis_probe = _probe_redis()
    celery_probe = _probe_celery(redis_probe.status == "healthy")
    queue_probe = _probe_queue(redis_probe.status == "healthy")
    scheduler_probe = _probe_scheduler(db)
    probes = [
        api_probe, db_probe, storage_probe, redis_probe, celery_probe, queue_probe, scheduler_probe,
    ]

    statuses = {p.status for p in probes}
    if "unhealthy" in statuses:
        overall = "unhealthy"
    elif "degraded" in statuses:
        overall = "degraded"
    else:
        overall = "healthy"
    return S.SystemHealthOut(status=overall, checked_at=datetime.now(UTC), probes=probes)


def list_security_logs(
    db: Session,
    *,
    action: str | None,
    outcome: str | None,
    target_id: str | None = None,
    since: datetime | None,
    until: datetime | None,
    page: int,
    page_size: int,
) -> S.Paginated[S.SecurityLogOut]:
    stmt = select(PlatformSecurityLog)
    if action and action.strip():
        stmt = stmt.where(PlatformSecurityLog.action == action.strip())
    if outcome and outcome.strip():
        stmt = stmt.where(PlatformSecurityLog.outcome == outcome.strip())
    if target_id and target_id.strip():
        stmt = stmt.where(PlatformSecurityLog.target_id == target_id.strip())
    if since is not None:
        stmt = stmt.where(PlatformSecurityLog.created_at >= since)
    if until is not None:
        stmt = stmt.where(PlatformSecurityLog.created_at <= until)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(PlatformSecurityLog.created_at.desc(), PlatformSecurityLog.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    items = [
        S.SecurityLogOut(
            id=r.id,
            created_at=r.created_at,
            action=r.action,
            outcome=r.outcome,
            actor_email=r.actor_email,
            target_type=r.target_type,
            target_id=r.target_id,
            ip_address=r.ip_address,
            details=r.details or {},
        )
        for r in rows
    ]
    return S.Paginated[S.SecurityLogOut](
        items=items, total=total, page=page, page_size=page_size
    )
