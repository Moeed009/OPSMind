
from __future__ import annotations

import logging
import uuid
from functools import lru_cache
from typing import Any

from celery import shared_task
from sqlalchemy import select

from app.db.enums import (
    DepartmentStatus,
    RunStatus,
    TenantStatus,
    TriggerSource,
    WorkflowVersionStatus,
)
from app.db.models import Department, Run, Tenant, Workflow, WorkflowVersion
from app.db.rls import set_rls_context
from app.db.session import get_session_factory
from app.services.tenant_lifecycle import (
    cancel_run_for_inactive_tenant,
    tenant_is_active,
)
from app.workflows.dept_executor import (
    _run_coroutine_sync,
    execute_department_run,
    process_pending_department_events,
)

logger = logging.getLogger("opsmind.tasks")


@lru_cache(maxsize=1)
def _beat_engine():
    """One pooled owner-role engine reused by every beat tick (F1-08) instead of a new engine
    (and connection pool) per run. pool_pre_ping + pool_recycle survive pooler disconnects."""
    from sqlalchemy import create_engine

    from app.core.config import get_settings

    return create_engine(
        get_settings().database_url,
        pool_size=2,
        max_overflow=2,
        pool_pre_ping=True,
        pool_recycle=300,
    )


@shared_task(
    bind=True,
    name="opsmind.execute_workflow_run",
    max_retries=3,
    default_retry_delay=5,
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
)
def execute_workflow_run_task(
    self,
    tenant_id_str: str,
    workflow_id_str: str,
    input_data: dict[str, Any],
    event_id_str: str | None = None,
) -> dict[str, Any]:
    """Background Celery task that executes a workflow DAG run with automated retries."""
    tenant_id = uuid.UUID(tenant_id_str)
    workflow_id = uuid.UUID(workflow_id_str)
    event_id = uuid.UUID(event_id_str) if event_id_str else None

    logger.info("Executing workflow run via Celery worker: wf=%s tenant=%s", workflow_id, tenant_id)
    factory = get_session_factory()
    # The Celery task id is stable across retries, so it identifies "this" run: a retry reuses
    # the Run created by the first attempt and resumes it instead of creating a duplicate run.
    run_idem_key = f"celery:{self.request.id}" if getattr(self.request, "id", None) else None

    with factory() as db:
        set_rls_context(db, tenant_id=tenant_id)

        def _checkpoint() -> None:
            db.commit()
            set_rls_context(db, tenant_id=tenant_id)

        run_id: uuid.UUID | None = None
        try:
            if not tenant_is_active(db, tenant_id):
                raise ValueError(f"Company {tenant_id} is suspended or deleted; workflow run skipped.")
            existing = (
                db.scalar(select(Run).where(Run.tenant_id == tenant_id, Run.idempotency_key == run_idem_key))
                if run_idem_key
                else None
            )
            if existing is not None:
                run_id = existing.id
            else:
                wf = db.scalar(
                    select(Workflow).where(Workflow.tenant_id == tenant_id, Workflow.id == workflow_id)
                )
                if wf is None:
                    raise ValueError(f"Workflow {workflow_id} not found")
                if wf.department_id is None:
                    raise ValueError("Legacy workflows (department_id is null) are read-only and cannot be executed.")
                dept = db.scalar(
                    select(Department).where(
                        Department.tenant_id == tenant_id,
                        Department.id == wf.department_id,
                    )
                )
                if dept is None or dept.status != DepartmentStatus.ACTIVE:
                    raise ValueError(
                        f"Cannot execute workflow {workflow_id}: department is missing or not active."
                    )
                ver = db.scalar(
                    select(WorkflowVersion)
                    .where(
                        WorkflowVersion.tenant_id == tenant_id,
                        WorkflowVersion.workflow_id == wf.id,
                        WorkflowVersion.status == WorkflowVersionStatus.PUBLISHED,
                    )
                    .order_by(WorkflowVersion.version_number.desc())
                )
                if ver is None:
                    raise ValueError(f"Workflow {workflow_id} has no active published version")
                from app.services.billing import run_quota_available

                if not run_quota_available(db, tenant_id):
                    raise ValueError("Monthly workflow run quota reached for this plan.")
                new_run = Run(
                    tenant_id=tenant_id,
                    department_id=wf.department_id,
                    workflow_id=wf.id,
                    workflow_version_id=ver.id,
                    event_id=event_id,
                    trigger_source=TriggerSource.EVENT if event_id else TriggerSource.MANUAL,
                    status=RunStatus.QUEUED,
                    trace_id=uuid.uuid4().hex,
                    idempotency_key=run_idem_key,
                    input=input_data,
                )
                db.add(new_run)
                db.flush()
                run_id = new_run.id
                _checkpoint()  # persist the run before any side effect

            run = execute_department_run(db, run_id, checkpoint=_checkpoint)
            result = {
                "run_id": str(run.id),
                "status": run.status.value,
                "cost_usd": str(run.cost_usd),
                "tokens": run.total_tokens,
            }
            db.commit()
            return result
        except ValueError:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            logger.error("Celery workflow run failed (attempt %s/%s): %s", self.request.retries + 1, self.max_retries, exc)
            if self.request.retries < self.max_retries:
                raise self.retry(exc=exc) from exc
            if run_id is not None:
                _mark_run_failed(tenant_id, run_id, exc)
            raise


def _mark_run_failed(tenant_id: uuid.UUID, run_id: uuid.UUID, exc: BaseException) -> None:
    """After the final retry, record the failure so the run does not stay RUNNING forever."""
    from datetime import UTC, datetime

    from app.db.enums import RunStepStatus
    from app.db.models import RunStep

    try:
        with get_session_factory()() as db, db.begin():
            set_rls_context(db, tenant_id=tenant_id)
            run = db.scalar(select(Run).where(Run.tenant_id == tenant_id, Run.id == run_id).with_for_update())
            if run is None or run.status not in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.RETRYING):
                return
            now = datetime.now(UTC)
            msg = f"{type(exc).__name__}: {exc}"[:500]
            for st in db.scalars(
                select(RunStep).where(RunStep.run_id == run_id, RunStep.status == RunStepStatus.RUNNING)
            ):
                st.status = RunStepStatus.FAILED
                st.error = msg
                st.finished_at = now
            run.status = RunStatus.FAILED
            run.error = msg
            run.finished_at = now
    except Exception as mark_exc:  # noqa: BLE001
        logger.error("Could not mark run %s failed: %s", run_id, mark_exc)


def _poll_composio_managed_connection(tenant_id: uuid.UUID, connection_id: uuid.UUID) -> dict[str, Any]:
    """Poll a Composio-managed connection; never touches its status, enqueues runs after commit."""
    from app.services import composio_service
    from app.services.composio_polling import poll_composio_connection

    if not composio_service.is_composio_configured():
        logger.warning(
            "Skipping Composio-managed connection %s: COMPOSIO_API_KEY is not configured", connection_id
        )
        return {"connection_id": str(connection_id), "skipped": "composio_not_configured"}

    factory = get_session_factory()
    with factory() as db, db.begin():
        set_rls_context(db, tenant_id=tenant_id)
        res = poll_composio_connection(db, tenant_id=tenant_id, connection_id=connection_id)
        run_refs = [(str(r.tenant_id), str(r.id)) for r in res.runs]

    for r_tenant_id, r_id in run_refs:
        try:
            run_department_workflow_task.delay(r_tenant_id, r_id)
        except Exception as dispatch_exc:  # noqa: BLE001
            logger.error(
                "Failed to enqueue department workflow run: tenant=%s run=%s err=%s",
                r_tenant_id,
                r_id,
                type(dispatch_exc).__name__,
            )
    return {
        "connection_id": str(connection_id),
        "managed_by": "composio",
        "inserted_events": res.inserted,
        "department_runs": len(run_refs),
    }


@shared_task(
    name="opsmind.poll_connector",
    bind=True,
    max_retries=2,
    default_retry_delay=10,
)
def poll_connector_task(self, tenant_id_str: str, connection_id_str: str) -> dict[str, Any]:
    """Background task to poll an authenticated connector for new inbound events."""
    from app.api.v1.connectors import _build_service
    from app.connectors.service import CONNECTIONS_MANAGE, CONNECTIONS_READ, Actor

    tenant_id = uuid.UUID(str(tenant_id_str))
    connection_id = uuid.UUID(str(connection_id_str))
    actor = Actor(
        tenant_id=str(tenant_id),
        user_id=None,
        permissions=frozenset({CONNECTIONS_READ, CONNECTIONS_MANAGE}),
    )
    from app.connectors.errors import ManagedByComposio

    with get_session_factory()() as _gate_db, _gate_db.begin():
        set_rls_context(_gate_db, tenant_id=tenant_id)
        # Fail closed: a missing tenant is skipped exactly like a suspended/soft-deleted one.
        if not tenant_is_active(_gate_db, tenant_id):
            return {"connection_id": str(connection_id), "skipped": "tenant_not_active"}

    try:
        svc = _build_service()
        try:
            res = _run_coroutine_sync(svc.poll(actor, str(connection_id)))
        except ManagedByComposio:
            return _poll_composio_managed_connection(tenant_id, connection_id)
        from app.connectors.base import ConnectionStatus as ConnectorConnectionStatus
        from app.services import department as department_service

        if res.status in (
            ConnectorConnectionStatus.NEEDS_REAUTH,
            ConnectorConnectionStatus.ERROR,
            ConnectorConnectionStatus.REVOKED,
        ):
            factory = get_session_factory()
            with factory() as db, db.begin():
                set_rls_context(db, tenant_id=tenant_id)
                department_service.pause_workflows_for_connection(
                    db,
                    tenant_id=tenant_id,
                    connection_id=connection_id,
                    reason=f"connection {res.status.value.lower()}",
                )
        triggered_runs = 0
        dept_runs_created = 0
        dept_run_refs: list[tuple[str, str]] = []
        if res.inserted > 0:
            from datetime import UTC, datetime

            from app.db.enums import EventStatus
            from app.db.models.event import Event

            factory = get_session_factory()
            with factory() as db, db.begin():
                set_rls_context(db, tenant_id=tenant_id)
                dept_runs, matched_event_ids = process_pending_department_events(
                    db, tenant_id=tenant_id, connection_id=connection_id
                )
                dept_runs_created = len(dept_runs)
                triggered_runs = dept_runs_created
                dept_run_refs = [(str(r.tenant_id), str(r.id)) for r in dept_runs]

                if matched_event_ids:
                    now = datetime.now(UTC)
                    matched_events = db.scalars(
                        select(Event).where(
                            Event.tenant_id == tenant_id,
                            Event.id.in_(matched_event_ids),
                        )
                    ).all()
                    for ev in matched_events:
                        if ev.status != EventStatus.PROCESSED:
                            ev.status = EventStatus.PROCESSED
                            ev.processed_at = ev.processed_at or now
                    db.flush()

            for r_tenant_id, r_id in dept_run_refs:
                try:
                    run_department_workflow_task.delay(r_tenant_id, r_id)
                except Exception as dispatch_exc:
                    logger.error(
                        "Failed to enqueue department workflow run: tenant=%s run=%s err=%s",
                        r_tenant_id,
                        r_id,
                        type(dispatch_exc).__name__,
                    )

        logger.info(
            "Connector poll complete: tenant=%s connection=%s status=%s inserted=%d dept_runs=%d legacy_runs=%d",
            tenant_id,
            connection_id,
            res.status.value,
            res.inserted,
            dept_runs_created,
            triggered_runs,
        )
        return {
            "connection_id": str(connection_id),
            "inserted_events": res.inserted,
            "triggered_runs": triggered_runs,
            "department_runs": dept_runs_created,
        }
    except Exception as exc:
        logger.error(
            "Failed to poll connector: tenant=%s connection=%s err=%s",
            tenant_id_str,
            connection_id_str,
            type(exc).__name__,
        )
        raise self.retry(exc=exc) from exc


@shared_task(name="opsmind.poll_all_connectors")
def poll_all_connectors_task() -> dict[str, Any]:
    """Periodic beat task that enqueues polling for all healthy tenant connections."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.db.enums import ConnectionStatus
    from app.db.models.connection import Connection

    engine = _beat_engine()
    dispatched = 0
    with Session(engine) as db:
        conns = db.scalars(
            select(Connection)
            .join(Tenant, Tenant.id == Connection.tenant_id)
            .where(
                Connection.status == ConnectionStatus.HEALTHY,
                Connection.provider != "generic",
                Tenant.status == TenantStatus.ACTIVE,
            )
        ).all()
        for c in conns:
            poll_connector_task.delay(str(c.tenant_id), str(c.id))
            dispatched += 1
    return {"dispatched_polls": dispatched}


@shared_task(
    bind=True,
    name="opsmind.run_department_workflow",
    max_retries=3,
    default_retry_delay=10,
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
)
def run_department_workflow_task(self, tenant_id_str: str, run_id_str: str) -> dict[str, Any]:
    """Execute a queued department workflow Run by ID."""
    from app.ai.exceptions import AIRateLimitError, AITimeoutError
    from app.workflows.dept_executor import execute_department_run

    tenant_id = uuid.UUID(tenant_id_str)
    run_id = uuid.UUID(run_id_str)
    factory = get_session_factory()
    with factory() as db:
        set_rls_context(db, tenant_id=tenant_id)

        def _checkpoint() -> None:
            db.commit()
            set_rls_context(db, tenant_id=tenant_id)

        try:
            if not tenant_is_active(db, tenant_id):
                cancel_run_for_inactive_tenant(db, tenant_id, run_id)
                db.commit()
                return {"run_id": str(run_id), "skipped": "tenant_not_active"}
            run = execute_department_run(db, run_id, checkpoint=_checkpoint)
            result = {"run_id": str(run.id), "status": run.status.value}
            db.commit()
            return result
        except (AIRateLimitError, AITimeoutError, ConnectionError, TimeoutError) as exc:
            # Committed steps (and their ActionLogs) survive; the retry resumes after them.
            db.rollback()
            if self.request.retries < self.max_retries:
                raise self.retry(exc=exc) from exc
            _mark_run_failed(tenant_id, run_id, exc)
            raise
        except Exception as exc:
            db.rollback()
            _mark_run_failed(tenant_id, run_id, exc)
            raise


@shared_task(name="opsmind.schedule_department_workflows")
def schedule_department_workflows_task() -> dict[str, Any]:
    """Every-minute Celery Beat task: expire timed-out approvals, resume timers, and enqueue due scheduled runs."""
    from sqlalchemy.orm import Session

    from app.services.run_cancellation import settle_cancel_requests
    from app.workflows.dept_executor import expire_pending_approvals
    from app.workflows.scheduler import enqueue_due_scheduled_runs, resume_due_timer_runs

    engine = _beat_engine()
    to_dispatch: list[tuple[str, str]] = []
    expired_count = 0
    with Session(engine) as db, db.begin():
        settle_cancel_requests(db)  # first, so a cancelled timer is not resumed below
        expired_count = expire_pending_approvals(db)
        runs = enqueue_due_scheduled_runs(db)
        due_timers = resume_due_timer_runs(db)
        for r in runs:
            to_dispatch.append((str(r.tenant_id), str(r.id)))
        for tid, rid in due_timers:
            to_dispatch.append((str(tid), str(rid)))
    for tid_str, rid_str in to_dispatch:
        run_department_workflow_task.delay(tid_str, rid_str)
    return {"enqueued_runs": len(to_dispatch), "expired_approvals": expired_count}


@shared_task(name="opsmind.sync_connector_knowledge")
def sync_connector_knowledge_task(tenant_id_str: str, connection_id_str: str) -> dict[str, Any]:
    """Sync CRM/Invoicing/Drive records from a connection into the Knowledge Hub."""
    from app.services.knowledge_sync import sync_connector_to_knowledge_hub

    tenant_id = uuid.UUID(str(tenant_id_str))
    connection_id = uuid.UUID(str(connection_id_str))
    factory = get_session_factory()
    with factory() as db, db.begin():
        set_rls_context(db, tenant_id=tenant_id)
        if not tenant_is_active(db, tenant_id):
            return {"connection_id": str(connection_id), "skipped": "tenant_not_active"}
        return sync_connector_to_knowledge_hub(
            db, tenant_id=tenant_id, connection_id=connection_id
        )


@shared_task(name="opsmind.platform_monitor")
def platform_monitor_task() -> dict[str, int]:
    """Beat: prove that Beat and a worker are alive, then refresh the platform alerts."""
    from sqlalchemy.orm import Session

    from app.services import platform_alerts

    engine = _beat_engine()
    with Session(engine) as db, db.begin():
        platform_alerts.record_heartbeat(db)
    return platform_alerts.evaluate_alerts(engine)


@shared_task(name="opsmind.process_storage_cleanup")
def process_storage_cleanup_task() -> dict[str, int]:
    """Beat: retry deleting stored files of permanently deleted companies."""
    from app.services.storage_cleanup import process_storage_cleanup

    return process_storage_cleanup(_beat_engine())


@shared_task(name="opsmind.reembed_missing_chunks")
def reembed_missing_chunks_task(batch_size: int = 100) -> dict[str, Any]:
    """F3-10: periodically embed doc_chunks whose embedding is NULL (e.g. after an embedding
    outage at upload time), so such chunks don't stay invisible to vector search forever."""
    from sqlalchemy.orm import Session

    from app.db.models.doc_chunk import DocChunk
    from app.db.models.document import Document
    from app.services.embeddings import GeminiEmbeddingService

    svc = GeminiEmbeddingService()
    if not svc.is_configured():
        return {"skipped": "embeddings_not_configured"}
    updated = failed = 0
    with Session(_beat_engine()) as db, db.begin():
        rows = db.execute(
            select(DocChunk, Document.title)
            .join(Document, Document.id == DocChunk.document_id)
            .join(Tenant, Tenant.id == Document.tenant_id)
            .where(DocChunk.embedding.is_(None), Tenant.status == TenantStatus.ACTIVE)
            .order_by(DocChunk.created_at.asc())
            .limit(max(1, min(int(batch_size), 500)))
            .with_for_update(of=DocChunk, skip_locked=True)
        ).all()
        if not rows:
            return {"updated": 0, "failed": 0}
        texts = [chunk.content for chunk, _title in rows]  # same input as upload-time embedding
        vectors = svc.embed_batch(texts, task_type="RETRIEVAL_DOCUMENT")
        for (chunk, _title), vec in zip(rows, vectors, strict=False):
            if vec:
                chunk.embedding = vec
                chunk.embedding_model = svc.model
                updated += 1
            else:
                failed += 1
    return {"updated": updated, "failed": failed}
