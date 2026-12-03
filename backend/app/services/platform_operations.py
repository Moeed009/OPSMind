"""Super Admin emergency controls: runs, workflow holds, polls, AI provider mode, storage cleanup.

Metadata only: run input/output/error, workflow definitions and connection identities never leave here.
"""
from __future__ import annotations

import logging
import math
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import (
    ConnectionStatus,
    DepartmentStatus,
    RunStatus,
    TenantStatus,
    WorkflowVersionStatus,
)
from app.db.models import (
    Connection,
    Department,
    PlatformAdmin,
    PlatformAiControl,
    PlatformSecurityLog,
    Run,
    RunCancelRequest,
    StorageCleanupJob,
    Tenant,
    Workflow,
    WorkflowVersion,
)
from app.db.platform_session import get_platform_session_factory
from app.schemas import superadmin as S
from app.services.billing import enforce_plan_limit
from app.services.department_workflows import validate_required_connectors
from app.services.platform_security_log import extract_request_meta, record_platform_security_event
from app.services.run_cancellation import TERMINAL_RUN_STATUSES, mark_run_cancelled
from app.services.tenant_lifecycle import PAUSE_REASON_PLATFORM

logger = logging.getLogger("opsmind.platform.operations")

POLL_COOLDOWN_SECONDS = 60
_ACTION_CANCEL = "superadmin.run_cancel_requested"
_ACTION_PAUSE = "superadmin.workflow_paused"
_ACTION_RESUME = "superadmin.workflow_resumed"
_ACTION_POLL = "superadmin.connection_poll_requested"
_ACTION_AI = "superadmin.ai_control_changed"
_ACTION_STORAGE_RETRY = "superadmin.storage_cleanup_retried"

AI_OFF_PHRASE = "DISABLE AI"


class _Audit:
    """Writes the success row in the caller's transaction and failure rows in their own."""

    def __init__(
        self,
        admin: PlatformAdmin,
        request: Request | None,
        action: str,
        target_type: str,
        target_id: uuid.UUID | str,
        reason: str,
    ) -> None:
        ip, ua = extract_request_meta(request)
        self._reason = reason
        self._fields = {
            "action": action,
            "actor_admin_id": admin.id,
            "actor_email": admin.email,
            "target_type": target_type,
            "target_id": str(target_id),
            "ip_address": ip,
            "user_agent": ua,
        }

    def succeeded(self, db: Session, **details: object) -> None:
        record_platform_security_event(
            db, outcome="succeeded", details={"reason": self._reason, **details}, **self._fields
        )

    def reject(
        self, status_code: int, detail: str, *, headers: dict[str, str] | None = None
    ) -> HTTPException:
        record_platform_security_event(
            None,
            outcome="failed",
            details={"reason": self._reason, "error": detail, "http_status": status_code},
            **self._fields,
        )
        return HTTPException(status_code, detail, headers=headers)


def _page(db: Session, stmt: Select, order_by: tuple, page: int, page_size: int):
    total = int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    rows = db.execute(
        stmt.order_by(*order_by).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return total, rows


# ---------------------------------------------------------------- lists


def list_runs(
    db: Session,
    *,
    tenant_id: uuid.UUID | None,
    run_status: RunStatus | None,
    page: int,
    page_size: int,
) -> S.Paginated[S.OpsRunOut]:
    stmt = (
        select(
            Run.id.label("run_id"),
            Run.tenant_id,
            Tenant.name.label("tenant_name"),
            Run.department_id,
            Run.workflow_id,
            Workflow.name.label("workflow_name"),
            Run.status,
            Run.trigger_source,
            Run.created_at,
            Run.started_at,
            Run.finished_at,
            RunCancelRequest.requested_at.label("cancel_requested_at"),
        )
        .join(Tenant, Tenant.id == Run.tenant_id)
        .outerjoin(Workflow, Workflow.id == Run.workflow_id)
        .outerjoin(RunCancelRequest, RunCancelRequest.run_id == Run.id)
    )
    if tenant_id is not None:
        stmt = stmt.where(Run.tenant_id == tenant_id)
    if run_status is not None:
        stmt = stmt.where(Run.status == run_status)
    else:
        stmt = stmt.where(Run.status.not_in(TERMINAL_RUN_STATUSES))
    total, rows = _page(db, stmt, (Run.created_at.desc(), Run.id), page, page_size)
    items = [
        S.OpsRunOut(
            **{
                **r._mapping,
                "status": r.status.value,
                "trigger_source": r.trigger_source.value,
            }
        )
        for r in rows
    ]
    return S.Paginated[S.OpsRunOut](items=items, total=total, page=page, page_size=page_size)


def _workflow_state(statuses: set[WorkflowVersionStatus]) -> str:
    if WorkflowVersionStatus.PUBLISHED in statuses:
        return "active"
    if WorkflowVersionStatus.PAUSED in statuses:
        return "paused"
    return "draft"


def _version_statuses(
    db: Session, workflow_ids: list[uuid.UUID]
) -> dict[uuid.UUID, set[WorkflowVersionStatus]]:
    out: dict[uuid.UUID, set[WorkflowVersionStatus]] = {}
    for wid, st in db.execute(
        select(WorkflowVersion.workflow_id, WorkflowVersion.status)
        .where(WorkflowVersion.workflow_id.in_(workflow_ids))
        .distinct()
    ):
        out.setdefault(wid, set()).add(st)
    return out


def list_workflows(
    db: Session, *, tenant_id: uuid.UUID | None, page: int, page_size: int
) -> S.Paginated[S.OpsWorkflowOut]:
    stmt = (
        select(
            Workflow.id.label("workflow_id"),
            Workflow.name.label("workflow_name"),
            Workflow.tenant_id,
            Tenant.name.label("tenant_name"),
            Workflow.department_id,
            Workflow.platform_paused_at,
        )
        .join(Tenant, Tenant.id == Workflow.tenant_id)
        .where(Workflow.archived_at.is_(None))
    )
    if tenant_id is not None:
        stmt = stmt.where(Workflow.tenant_id == tenant_id)
    total, rows = _page(
        db,
        stmt,
        (Workflow.platform_paused_at.desc().nulls_last(), Tenant.name, Workflow.name, Workflow.id),
        page,
        page_size,
    )
    states = _version_statuses(db, [r.workflow_id for r in rows])
    items = [
        S.OpsWorkflowOut(**r._mapping, state=_workflow_state(states.get(r.workflow_id, set())))
        for r in rows
    ]
    return S.Paginated[S.OpsWorkflowOut](items=items, total=total, page=page, page_size=page_size)


def list_connections(
    db: Session, *, tenant_id: uuid.UUID | None, page: int, page_size: int
) -> S.Paginated[S.OpsConnectionOut]:
    stmt = select(
        Connection.id.label("connection_id"),
        Connection.tenant_id,
        Tenant.name.label("tenant_name"),
        Connection.department_id,
        Connection.provider,
        Connection.status,
        Connection.last_health_check_at,
    ).join(Tenant, Tenant.id == Connection.tenant_id)
    if tenant_id is not None:
        stmt = stmt.where(Connection.tenant_id == tenant_id)
    total, rows = _page(
        db, stmt, (Tenant.name, Connection.provider, Connection.id), page, page_size
    )
    items = [S.OpsConnectionOut(**{**r._mapping, "status": r.status.value}) for r in rows]
    return S.Paginated[S.OpsConnectionOut](items=items, total=total, page=page, page_size=page_size)


# ---------------------------------------------------------------- cancel


def request_run_cancel(
    db: Session, *, admin: PlatformAdmin, request: Request | None, run_id: uuid.UUID, reason: str
) -> S.RunCancelOut:
    audit = _Audit(admin, request, _ACTION_CANCEL, "run", run_id, reason)
    row = db.execute(select(Run.tenant_id, Run.status).where(Run.id == run_id)).one_or_none()
    if row is None:
        raise audit.reject(status.HTTP_404_NOT_FOUND, "Run not found")
    if row.status in TERMINAL_RUN_STATUSES:
        raise audit.reject(
            status.HTTP_409_CONFLICT, f"Run has already finished ({row.status.value})"
        )
    created = db.scalar(
        pg_insert(RunCancelRequest)
        .values(run_id=run_id, tenant_id=row.tenant_id, requested_by=admin.id, reason=reason)
        .on_conflict_do_nothing(index_elements=["run_id"])
        .returning(RunCancelRequest.run_id)
    )
    if created is None:
        raise audit.reject(status.HTTP_409_CONFLICT, "Cancellation was already requested")

    # Nobody is executing a run we can lock unless it is RUNNING (the lock is released at each
    # checkpoint); a RUNNING or locked run is stopped by its own executor before the next node.
    state = "cancelling"
    run = db.scalar(select(Run).where(Run.id == run_id).with_for_update(skip_locked=True))
    if run is not None:
        if run.status in TERMINAL_RUN_STATUSES:
            raise audit.reject(
                status.HTTP_409_CONFLICT, f"Run has already finished ({run.status.value})"
            )
        if run.status != RunStatus.RUNNING:
            mark_run_cancelled(db, run)
            state = "cancelled"
    audit.succeeded(
        db, tenant_id=str(row.tenant_id), previous_status=row.status.value, state=state
    )
    return S.RunCancelOut(run_id=run_id, state=state)


# ---------------------------------------------------------------- pause / resume


def _locked_workflow(db: Session, workflow_id: uuid.UUID) -> Workflow | None:
    return db.scalar(
        select(Workflow)
        .where(Workflow.id == workflow_id, Workflow.archived_at.is_(None))
        .with_for_update()
    )


def _version_in(
    db: Session, workflow_id: uuid.UUID, version_status: WorkflowVersionStatus, *extra
) -> WorkflowVersion | None:
    return db.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.workflow_id == workflow_id,
            WorkflowVersion.status == version_status,
            *extra,
        )
        .order_by(WorkflowVersion.version_number.desc())
        .limit(1)
        .with_for_update()
    )


def _control_out(db: Session, wf: Workflow) -> S.WorkflowControlOut:
    db.flush()
    return S.WorkflowControlOut(
        workflow_id=wf.id,
        state=_workflow_state(_version_statuses(db, [wf.id]).get(wf.id, set())),
        platform_paused_at=wf.platform_paused_at,
    )


def pause_workflow(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    workflow_id: uuid.UUID,
    reason: str,
) -> S.WorkflowControlOut:
    audit = _Audit(admin, request, _ACTION_PAUSE, "workflow", workflow_id, reason)
    wf = _locked_workflow(db, workflow_id)
    if wf is None:
        raise audit.reject(status.HTTP_404_NOT_FOUND, "Workflow not found")
    if wf.platform_paused_at is not None:
        raise audit.reject(status.HTTP_409_CONFLICT, "Workflow is already paused by the platform")
    version = _version_in(db, wf.id, WorkflowVersionStatus.PUBLISHED)
    if version is None:
        raise audit.reject(status.HTTP_409_CONFLICT, "Only an active workflow can be paused")
    wf.platform_paused_at = datetime.now(UTC)
    version.status = WorkflowVersionStatus.PAUSED
    version.pause_reason = PAUSE_REASON_PLATFORM
    audit.succeeded(db, tenant_id=str(wf.tenant_id), version_number=version.version_number)
    return _control_out(db, wf)


def _resume_blocker(db: Session, wf: Workflow, version: WorkflowVersion) -> str | None:
    """Why the version cannot be republished, in fixed wording (never tenant-authored text)."""
    if db.scalar(select(Tenant.status).where(Tenant.id == wf.tenant_id)) != TenantStatus.ACTIVE:
        return "Company is not active"
    dept_status = db.scalar(select(Department.status).where(Department.id == wf.department_id))
    if dept_status != DepartmentStatus.ACTIVE:
        return "Department is not active"
    try:
        enforce_plan_limit(db, wf.tenant_id, "active_workflows")
    except HTTPException:
        return "Company has reached its plan limit for active workflows"
    try:
        validate_required_connectors(
            db,
            tenant_id=wf.tenant_id,
            department_id=wf.department_id,
            definition_dict=version.definition or {},
        )
    except HTTPException:
        return "Workflow definition is invalid or a required connector is not healthy"
    return None


def resume_workflow(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    workflow_id: uuid.UUID,
    reason: str,
) -> S.WorkflowControlOut:
    audit = _Audit(admin, request, _ACTION_RESUME, "workflow", workflow_id, reason)
    wf = _locked_workflow(db, workflow_id)
    if wf is None:
        raise audit.reject(status.HTTP_404_NOT_FOUND, "Workflow not found")
    if wf.platform_paused_at is None:
        raise audit.reject(status.HTTP_409_CONFLICT, "Workflow is not paused by the platform")

    # A version paused for any other reason since then stays paused; only the hold is lifted.
    version = _version_in(
        db,
        wf.id,
        WorkflowVersionStatus.PAUSED,
        WorkflowVersion.pause_reason == PAUSE_REASON_PLATFORM,
    )
    republish = (
        version is not None
        and _version_in(db, wf.id, WorkflowVersionStatus.PUBLISHED) is None
    )
    if republish:
        blocker = _resume_blocker(db, wf, version)
        if blocker is not None:
            raise audit.reject(status.HTTP_409_CONFLICT, blocker)
        version.status = WorkflowVersionStatus.PUBLISHED
        version.pause_reason = None
    wf.platform_paused_at = None
    audit.succeeded(db, tenant_id=str(wf.tenant_id), republished=republish)
    return _control_out(db, wf)


# ---------------------------------------------------------------- force poll


def _cooldown_left(db: Session, connection_id: uuid.UUID) -> int:
    """Seconds until another poll is allowed. A poll that could not be queued does not count."""
    last = db.execute(
        select(PlatformSecurityLog.created_at, PlatformSecurityLog.outcome)
        .where(
            PlatformSecurityLog.action == _ACTION_POLL,
            PlatformSecurityLog.target_id == str(connection_id),
            # Refusals (404/409/429) are failures too, but say nothing about the last poll.
            (PlatformSecurityLog.outcome == "succeeded")
            | (PlatformSecurityLog.details["http_status"].as_integer() == 503),
        )
        .order_by(PlatformSecurityLog.created_at.desc())
        .limit(1)
    ).one_or_none()
    if last is None or last.outcome != "succeeded":
        return 0
    left = last.created_at + timedelta(seconds=POLL_COOLDOWN_SECONDS) - datetime.now(UTC)
    return max(0, math.ceil(left.total_seconds()))


def force_poll(
    *, admin: PlatformAdmin, request: Request | None, connection_id: uuid.UUID, reason: str
) -> S.PollQueuedOut:
    from app.workflows.tasks import poll_connector_task

    audit = _Audit(admin, request, _ACTION_POLL, "connection", connection_id, reason)
    # Own transaction, so the audit row is committed before the task is enqueued.
    with get_platform_session_factory()() as db, db.begin():
        # Serializes concurrent requests for one connection without locking the row polls update.
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"sa-poll:{connection_id}"))))
        row = db.execute(
            select(
                Connection.tenant_id,
                Connection.provider,
                Connection.status,
                Tenant.status.label("tenant_status"),
            )
            .join(Tenant, Tenant.id == Connection.tenant_id)
            .where(Connection.id == connection_id)
        ).one_or_none()
        if row is None:
            raise audit.reject(status.HTTP_404_NOT_FOUND, "Connection not found")
        if row.tenant_status != TenantStatus.ACTIVE:
            raise audit.reject(status.HTTP_409_CONFLICT, "Company is not active")
        if row.status != ConnectionStatus.HEALTHY:
            raise audit.reject(status.HTTP_409_CONFLICT, "Only a healthy connection can be polled")
        left = _cooldown_left(db, connection_id)
        if left > 0:
            raise audit.reject(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "This connection was polled moments ago",
                headers={"Retry-After": str(left)},
            )
        audit.succeeded(db, tenant_id=str(row.tenant_id), provider=row.provider)

    try:
        poll_connector_task.apply_async(
            args=(str(row.tenant_id), str(connection_id)), retry=False, ignore_result=True
        )
    except Exception as exc:  # noqa: BLE001 - broker errors can carry the Redis URL
        logger.error("Could not enqueue forced poll: %s", type(exc).__name__)
        raise audit.reject(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The task queue is unavailable"
        ) from None
    return S.PollQueuedOut(connection_id=connection_id)


# ---------------------------------------------------------------- AI provider mode


def _ai_out(row: PlatformAiControl) -> S.AiControlOut:
    settings = get_settings()
    return S.AiControlOut(
        mode=row.mode,
        reason=row.reason,
        updated_at=row.updated_at,
        default_primary=settings.ai_primary_provider,
        default_fallback=settings.ai_fallback_provider,
        groq_configured=bool((settings.groq_api_key or "").strip()),
        gemini_configured=bool((settings.gemini_api_key or "").strip()),
    )


def get_ai_control(db: Session) -> S.AiControlOut:
    row = db.scalar(select(PlatformAiControl))
    if row is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "AI control row is missing; AI steps are failing"
        )
    return _ai_out(row)


def set_ai_control(
    db: Session, *, admin: PlatformAdmin, request: Request | None, body: S.AiControlRequest
) -> S.AiControlOut:
    audit = _Audit(admin, request, _ACTION_AI, "ai_control", body.mode, body.reason)
    if body.mode == "all_off" and body.confirmation_phrase != AI_OFF_PHRASE:
        raise audit.reject(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Type {AI_OFF_PHRASE} to turn AI off"
        )
    row = db.scalar(select(PlatformAiControl).with_for_update())
    previous = row.mode if row is not None else None
    if row is None:  # setting a mode also repairs a missing row
        row = PlatformAiControl(mode="default")
        db.add(row)
        db.flush()
    if previous == body.mode:
        raise audit.reject(status.HTTP_409_CONFLICT, "This AI mode is already active")
    if body.mode.endswith("_only"):
        provider = body.mode.removesuffix("_only")
        if not getattr(_ai_out(row), f"{provider}_configured"):
            raise audit.reject(
                status.HTTP_409_CONFLICT, f"{provider.capitalize()} has no API key configured"
            )
    row.mode = body.mode
    row.reason = body.reason
    row.updated_by = admin.id
    row.updated_at = datetime.now(UTC)
    audit.succeeded(db, previous_mode=previous, mode=body.mode)
    db.flush()
    return _ai_out(row)


# ---------------------------------------------------------------- storage cleanup


def list_storage_jobs(
    db: Session, *, job_status: str | None, page: int, page_size: int
) -> S.Paginated[S.StorageJobOut]:
    stmt = select(
        StorageCleanupJob.id,
        StorageCleanupJob.former_tenant_id,
        StorageCleanupJob.status,
        StorageCleanupJob.attempts,
        StorageCleanupJob.next_attempt_at,
        StorageCleanupJob.last_error,
        StorageCleanupJob.created_at,
    )
    if job_status is not None:
        stmt = stmt.where(StorageCleanupJob.status == job_status)
    total, rows = _page(
        db,
        stmt,
        (StorageCleanupJob.status, StorageCleanupJob.created_at, StorageCleanupJob.id),
        page,
        page_size,
    )
    items = [S.StorageJobOut(**r._mapping) for r in rows]
    return S.Paginated[S.StorageJobOut](items=items, total=total, page=page, page_size=page_size)


def retry_storage_job(
    db: Session, *, admin: PlatformAdmin, request: Request | None, job_id: uuid.UUID, reason: str
) -> S.StorageJobOut:
    audit = _Audit(admin, request, _ACTION_STORAGE_RETRY, "storage_cleanup_job", job_id, reason)
    job = db.scalar(select(StorageCleanupJob).where(StorageCleanupJob.id == job_id).with_for_update())
    if job is None:
        raise audit.reject(status.HTTP_404_NOT_FOUND, "Cleanup job not found")
    if job.status != "dead":
        raise audit.reject(status.HTTP_409_CONFLICT, "This job is still being retried automatically")
    job.status = "pending"
    job.attempts = 0
    job.next_attempt_at = datetime.now(UTC)
    audit.succeeded(db, former_tenant_id=str(job.former_tenant_id), last_error=job.last_error)
    db.flush()
    return S.StorageJobOut(
        id=job.id,
        former_tenant_id=job.former_tenant_id,
        status=job.status,
        attempts=job.attempts,
        next_attempt_at=job.next_attempt_at,
        last_error=job.last_error,
        created_at=job.created_at,
    )
