"""Platform alerts: periodic checks that open, refresh and resolve `platform_alerts` rows.

Alert details hold counts and ids only: no run content, error text, or connection identity.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import ColumnElement, Engine, case, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.celery_app import celery_app
from app.db.enums import ConnectionStatus, RunStatus, TenantStatus
from app.db.models import (
    Connection,
    PlatformAdmin,
    PlatformAiControl,
    PlatformAlert,
    PlatformHeartbeat,
    PlatformSecurityLog,
    Run,
    RunStep,
    StorageCleanupJob,
    Tenant,
)
from app.schemas import superadmin as S
from app.services.platform_security_log import extract_request_meta, record_platform_security_event

logger = logging.getLogger("opsmind.platform.alerts")

HEARTBEAT = "beat"
HEARTBEAT_STALE_AFTER = timedelta(minutes=5)
QUEUE_BACKLOG_OVER = 200
QUEUED_STUCK_AFTER = timedelta(minutes=15)
# Celery's hard limit is 10 minutes, so a run silent for longer has no live worker.
RUNNING_STUCK_AFTER = timedelta(minutes=20)
CONNECTOR_FAILING_AFTER = timedelta(hours=1)
SPIKE_WINDOW = timedelta(hours=1)
SPIKE_MIN_RUNS = 20
SPIKE_MIN_RATE = 0.5
AI_OVERRIDE_AFTER = timedelta(hours=24)
LOGIN_ATTACK_WINDOW = timedelta(minutes=15)
LOGIN_ATTACK_MIN = 10
REFRESH_REUSE_WINDOW = timedelta(hours=24)
RESOLVED_RETENTION = timedelta(days=90)
_MAX_IDS = 5

_ACTION_ACK = "superadmin.alert_acknowledged"


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str
    tenant_id: uuid.UUID | None = None
    details: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.tenant_id}" if self.tenant_id else self.kind


# What a check could determine: kinds it could not judge are neither opened nor resolved.
CheckResult = tuple[set[str], list[Finding]]


# ---------------------------------------------------------------- infrastructure


def record_heartbeat(db: Session) -> None:
    now = datetime.now(UTC)
    db.execute(
        pg_insert(PlatformHeartbeat)
        .values(name=HEARTBEAT, beat_at=now)
        .on_conflict_do_update(index_elements=["name"], set_={"beat_at": now})
    )


def last_heartbeat(db: Session) -> datetime | None:
    return db.scalar(select(PlatformHeartbeat.beat_at).where(PlatformHeartbeat.name == HEARTBEAT))


def queue_depth() -> int:
    """Tasks waiting in Redis; tasks a worker already holds are not counted."""
    from app.api.health import get_redis_client

    return int(get_redis_client().llen(celery_app.conf.task_default_queue))


def _check_infra(db: Session, now: datetime) -> CheckResult:
    try:
        depth = queue_depth()
    except Exception as exc:  # noqa: BLE001 - client errors can carry the Redis URL
        logger.warning("Alert check cannot reach Redis: %s", type(exc).__name__)
        # Nothing else can be told apart while the broker is down.
        return {"redis_down"}, [Finding("redis_down", "critical")]
    findings = []
    if depth > QUEUE_BACKLOG_OVER:
        findings.append(Finding("queue_backlog", "warning", details={"depth": depth}))
    beat_at = last_heartbeat(db)
    if beat_at is None or beat_at < now - HEARTBEAT_STALE_AFTER:
        # The heartbeat task is queued by Beat and run by a worker: a waiting queue means no worker.
        kind = "worker_down" if depth > 0 else "beat_down"
        last = {"last_heartbeat_at": beat_at.isoformat()} if beat_at else {}
        findings.append(Finding(kind, "critical", details=last))
    return {"redis_down", "queue_backlog", "worker_down", "beat_down"}, findings


# ---------------------------------------------------------------- runs


def _runs_by_tenant(db: Session, kind: str, *where: ColumnElement[bool]) -> list[Finding]:
    rows = db.execute(
        select(
            Run.tenant_id,
            func.count().label("count"),
            func.array_agg(Run.id).label("ids"),
        )
        .join(Tenant, Tenant.id == Run.tenant_id)
        .where(Tenant.status == TenantStatus.ACTIVE, *where)
        .group_by(Run.tenant_id)
    )
    return [
        Finding(
            kind,
            "warning",
            tenant_id=r.tenant_id,
            details={"count": r.count, "run_ids": sorted(map(str, r.ids))[:_MAX_IDS]},
        )
        for r in rows
    ]


def _check_stuck_runs(db: Session, now: datetime) -> CheckResult:
    active_step = (
        select(RunStep.id)
        .where(RunStep.run_id == Run.id, RunStep.updated_at >= now - RUNNING_STUCK_AFTER)
        .exists()
    )
    findings = _runs_by_tenant(
        db,
        "run_queued_stuck",
        Run.status == RunStatus.QUEUED,
        Run.updated_at < now - QUEUED_STUCK_AFTER,
    ) + _runs_by_tenant(
        db,
        "run_running_stuck",
        Run.status.in_([RunStatus.RUNNING, RunStatus.RETRYING]),
        Run.updated_at < now - RUNNING_STUCK_AFTER,
        ~active_step,
    )
    return {"run_queued_stuck", "run_running_stuck"}, findings


def _check_failure_spike(db: Session, now: datetime) -> CheckResult:
    finished = (RunStatus.FAILED, RunStatus.SUCCEEDED, RunStatus.COMPLETED)
    row = db.execute(
        select(
            func.count().label("total"),
            func.count(case((Run.status == RunStatus.FAILED, 1))).label("failed"),
        ).where(Run.finished_at >= now - SPIKE_WINDOW, Run.status.in_(finished))
    ).one()
    findings = []
    if row.total >= SPIKE_MIN_RUNS and row.failed / row.total >= SPIKE_MIN_RATE:
        findings.append(
            Finding("failure_spike", "warning", details={"failed": row.failed, "total": row.total})
        )
    return {"failure_spike"}, findings


# ---------------------------------------------------------------- everything else


def _check_connectors(db: Session, now: datetime) -> CheckResult:
    rows = db.execute(
        select(
            Connection.tenant_id,
            func.count().label("count"),
            func.array_agg(Connection.id).label("ids"),
        )
        .join(Tenant, Tenant.id == Connection.tenant_id)
        .where(
            Tenant.status == TenantStatus.ACTIVE,
            Connection.status.in_([ConnectionStatus.ERROR, ConnectionStatus.DEGRADED]),
            Connection.updated_at < now - CONNECTOR_FAILING_AFTER,
        )
        .group_by(Connection.tenant_id)
    )
    return {"connector_failing"}, [
        Finding(
            "connector_failing",
            "warning",
            tenant_id=r.tenant_id,
            details={"count": r.count, "connection_ids": sorted(map(str, r.ids))[:_MAX_IDS]},
        )
        for r in rows
    ]


def _check_storage_cleanup(db: Session, now: datetime) -> CheckResult:
    dead = db.scalar(
        select(func.count()).select_from(StorageCleanupJob).where(StorageCleanupJob.status == "dead")
    )
    findings = [Finding("storage_cleanup_dead", "warning", details={"count": dead})] if dead else []
    return {"storage_cleanup_dead"}, findings


def _check_ai_override(db: Session, now: datetime) -> CheckResult:
    mode = db.scalar(
        select(PlatformAiControl.mode).where(
            PlatformAiControl.mode != "default",
            PlatformAiControl.updated_at < now - AI_OVERRIDE_AFTER,
        )
    )
    findings = [Finding("ai_override_active", "warning", details={"mode": mode})] if mode else []
    return {"ai_override_active"}, findings


def _count_logs(db: Session, since: datetime, *actions: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(PlatformSecurityLog)
            .where(PlatformSecurityLog.action.in_(actions), PlatformSecurityLog.created_at >= since)
        )
        or 0
    )


def _check_sign_ins(db: Session, now: datetime) -> CheckResult:
    findings = []
    failed = _count_logs(
        db, now - LOGIN_ATTACK_WINDOW, "superadmin.login_failed", "superadmin.mfa_verify_failed"
    )
    if failed >= LOGIN_ATTACK_MIN:
        findings.append(Finding("login_attack", "critical", details={"count": failed}))
    reused = _count_logs(db, now - REFRESH_REUSE_WINDOW, "superadmin.refresh_reuse_detected")
    if reused:
        findings.append(Finding("refresh_reuse", "critical", details={"count": reused}))
    return {"login_attack", "refresh_reuse"}, findings


CHECKS: tuple[Callable[[Session, datetime], CheckResult], ...] = (
    _check_infra,
    _check_stuck_runs,
    _check_failure_spike,
    _check_connectors,
    _check_storage_cleanup,
    _check_ai_override,
    _check_sign_ins,
)


# ---------------------------------------------------------------- engine


def _reconcile(db: Session, kinds: set[str], findings: list[Finding], now: datetime) -> None:
    existing = {
        a.dedupe_key: a
        for a in db.scalars(
            select(PlatformAlert)
            .where(PlatformAlert.kind.in_(kinds), PlatformAlert.status != "resolved")
            .with_for_update()
        )
    }
    for f in findings:
        alert = existing.pop(f.key, None)
        if alert is None:
            db.add(
                PlatformAlert(
                    kind=f.kind,
                    dedupe_key=f.key,
                    severity=f.severity,
                    subject_tenant_id=f.tenant_id,
                    details=f.details,
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
        else:
            alert.severity = f.severity
            alert.details = f.details
            alert.last_seen_at = now
    for alert in existing.values():
        alert.status = "resolved"
        alert.resolved_at = now
    db.flush()


def _run_check(db: Session, check: Callable[[Session, datetime], CheckResult]) -> None:
    db.execute(text("SET LOCAL statement_timeout = '20s'"))
    # One evaluation at a time, so two workers never open the same alert twice.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext("platform-alerts"))))
    now = datetime.now(UTC)
    kinds, findings = check(db, now)
    _reconcile(db, kinds, findings, now)


def evaluate_alerts(engine: Engine) -> dict[str, int]:
    """Run every check, each in its own transaction so that one failure cannot hide the others."""
    errors = 0
    for check in CHECKS:
        try:
            with Session(engine) as db, db.begin():
                _run_check(db, check)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.error("Alert check %s failed: %s", check.__name__, type(exc).__name__)
    with Session(engine) as db, db.begin():
        db.execute(
            delete(PlatformAlert).where(
                PlatformAlert.status == "resolved",
                PlatformAlert.resolved_at < datetime.now(UTC) - RESOLVED_RETENTION,
            )
        )
    return {"checks": len(CHECKS), "errors": errors}


def evaluate_infra(engine: Engine) -> None:
    """The checks that must also work when Celery itself is down: called by the API."""
    with Session(engine) as db, db.begin():
        _run_check(db, _check_infra)


# ---------------------------------------------------------------- API


def _out(alert: PlatformAlert, tenant_name: str | None) -> S.AlertOut:
    return S.AlertOut(
        id=alert.id,
        kind=alert.kind,
        severity=alert.severity,
        status=alert.status,
        tenant_id=alert.subject_tenant_id,
        tenant_name=tenant_name,
        details=alert.details,
        first_seen_at=alert.first_seen_at,
        last_seen_at=alert.last_seen_at,
        resolved_at=alert.resolved_at,
        acknowledged_at=alert.acknowledged_at,
    )


def list_alerts(
    db: Session,
    *,
    alert_status: str | None,
    severity: str | None,
    kind: str | None,
    page: int,
    page_size: int,
) -> S.Paginated[S.AlertOut]:
    """Unresolved alerts, or those in one status."""
    where = [
        PlatformAlert.status == alert_status
        if alert_status is not None
        else PlatformAlert.status != "resolved"
    ]
    if severity is not None:
        where.append(PlatformAlert.severity == severity)
    if kind is not None:
        where.append(PlatformAlert.kind == kind)
    total = int(db.scalar(select(func.count()).select_from(PlatformAlert).where(*where)) or 0)
    rows = db.execute(
        select(PlatformAlert, Tenant.name)
        .outerjoin(Tenant, Tenant.id == PlatformAlert.subject_tenant_id)
        .where(*where)
        # 'open' first, then critical, then newest
        .order_by(
            PlatformAlert.status != "open",
            PlatformAlert.severity,
            PlatformAlert.first_seen_at.desc(),
            PlatformAlert.id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return S.Paginated[S.AlertOut](
        items=[_out(a, name) for a, name in rows], total=total, page=page, page_size=page_size
    )


def get_summary(db: Session, *, engine: Engine) -> S.AlertSummaryOut:
    infra_checked = True
    try:
        evaluate_infra(engine)
    except Exception as exc:  # noqa: BLE001 - the stored alerts are still worth showing
        logger.error("Live infrastructure check failed: %s", type(exc).__name__)
        infra_checked = False
    counts = {"critical": 0, "warning": 0, "acknowledged": 0}
    critical_kinds = set()
    for st, severity, kind, n in db.execute(
        select(PlatformAlert.status, PlatformAlert.severity, PlatformAlert.kind, func.count())
        .where(PlatformAlert.status != "resolved")
        .group_by(PlatformAlert.status, PlatformAlert.severity, PlatformAlert.kind)
    ):
        counts["acknowledged" if st == "acknowledged" else severity] += n
        if st == "open" and severity == "critical":
            critical_kinds.add(kind)
    return S.AlertSummaryOut(
        **counts, critical_kinds=sorted(critical_kinds), infra_checked=infra_checked
    )


def acknowledge_alert(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    alert_id: uuid.UUID,
    reason: str,
) -> S.AlertOut:
    ip, ua = extract_request_meta(request)
    fields = {
        "action": _ACTION_ACK,
        "actor_admin_id": admin.id,
        "actor_email": admin.email,
        "target_type": "platform_alert",
        "target_id": str(alert_id),
        "ip_address": ip,
        "user_agent": ua,
    }

    def reject(code: int, detail: str) -> HTTPException:
        record_platform_security_event(
            None, outcome="failed", details={"reason": reason, "error": detail, "http_status": code}, **fields
        )
        return HTTPException(code, detail)

    alert = db.scalar(select(PlatformAlert).where(PlatformAlert.id == alert_id).with_for_update())
    if alert is None:
        raise reject(status.HTTP_404_NOT_FOUND, "Alert not found")
    if alert.status != "open":
        raise reject(status.HTTP_409_CONFLICT, f"Alert is already {alert.status}")
    alert.status = "acknowledged"
    alert.acknowledged_by = admin.id
    alert.acknowledged_at = datetime.now(UTC)
    record_platform_security_event(
        db, outcome="succeeded", details={"reason": reason, "kind": alert.kind}, **fields
    )
    db.flush()
    name = db.scalar(select(Tenant.name).where(Tenant.id == alert.subject_tenant_id))
    return _out(alert, name)
