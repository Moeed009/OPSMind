"""F1-04 / F2-04 / F2-06 regressions for run execution integrity.

DB-backed with committed data and separate sessions (like a real Celery worker), because the
original bugs only appear when a transaction is rolled back and the task is retried.
"""
from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import DepartmentStatus, DepartmentType, Region, RunStatus, TriggerSource, WorkflowVersionStatus
from app.db.models import Run, RunStep, Tenant, Workflow, WorkflowVersion
from app.db.models.department import Department
from app.db.rls import set_rls_context
from app.workflows.actions import ActionResult
from app.workflows.dept_executor import execute_department_run

TWO_ACTIONS = {
    "trigger": {"type": "manual"},
    "nodes": [
        {"id": "act_1", "type": "action", "action": "slack.post_message", "params": {"text": "one"}},
        {"id": "act_2", "type": "action", "action": "hubspot.create_ticket", "params": {"subject": "two"}},
    ],
    "edges": [{"source": "act_1", "target": "act_2"}],
}


@pytest.fixture()
def engine():
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    yield eng
    eng.dispose()


def _seed(engine, *, dept_status=DepartmentStatus.ACTIVE, run_status=RunStatus.QUEUED):
    with Session(engine) as db, db.begin():
        t = Tenant(id=uuid.uuid4(), name="Retry", slug=f"retry-{uuid.uuid4().hex[:8]}", region=Region.US)
        set_rls_context(db, tenant_id=t.id)
        db.add(t)
        db.flush()
        d = Department(
            id=uuid.uuid4(), tenant_id=t.id, name="Ops", code="ops",
            department_type=DepartmentType.OPERATIONS, status=dept_status,
        )
        db.add(d)
        db.flush()
        wf = Workflow(tenant_id=t.id, department_id=d.id, name="Two actions")
        db.add(wf)
        db.flush()
        v = WorkflowVersion(
            tenant_id=t.id, workflow_id=wf.id, version_number=1,
            status=WorkflowVersionStatus.PUBLISHED, definition=TWO_ACTIONS,
        )
        db.add(v)
        db.flush()
        r = Run(
            tenant_id=t.id, department_id=d.id, workflow_id=wf.id, workflow_version_id=v.id,
            status=run_status, trigger_source=TriggerSource.MANUAL, trace_id=uuid.uuid4().hex, input={},
        )
        db.add(r)
        db.flush()
        return t.id, r.id


def _cleanup(engine, tenant_id):
    with Session(engine) as db, db.begin():
        run_ids = select(Run.id).where(Run.tenant_id == tenant_id)
        db.execute(delete(RunStep).where(RunStep.run_id.in_(run_ids)))
        db.execute(delete(Run).where(Run.tenant_id == tenant_id))
        db.execute(delete(WorkflowVersion).where(WorkflowVersion.tenant_id == tenant_id))
        db.execute(delete(Workflow).where(Workflow.tenant_id == tenant_id))
        db.execute(delete(Department).where(Department.tenant_id == tenant_id))
        db.execute(delete(Tenant).where(Tenant.id == tenant_id))


def _worker_attempt(engine, tenant_id, run_id):
    """One Celery attempt: checkpoint commits per step; an exception rolls back the rest."""
    with Session(engine, expire_on_commit=False) as db:
        set_rls_context(db, tenant_id=tenant_id)

        def _checkpoint():
            db.commit()
            set_rls_context(db, tenant_id=tenant_id)

        try:
            run = execute_department_run(db, run_id, checkpoint=_checkpoint)
            db.commit()
            return run.status
        except Exception:
            db.rollback()
            raise


def test_celery_retry_resumes_after_committed_steps_without_repeating_actions(engine):
    tenant_id, run_id = _seed(engine)
    calls: list[str] = []
    fail_once = {"act_2": True}

    def fake_action(db, *, action_key, node_id=None, **kwargs):
        calls.append(node_id)
        if fail_once.get(node_id):
            fail_once[node_id] = False
            raise ConnectionError("provider timeout")
        return ActionResult(success=True, action_type=action_key, external_ref=f"ref-{node_id}")

    try:
        with patch("app.workflows.dept_executor.execute_registered_action", side_effect=fake_action):
            with pytest.raises(ConnectionError):
                _worker_attempt(engine, tenant_id, run_id)
            # act_1 was committed by the checkpoint; the run is still claimable.
            with Session(engine) as db:
                assert db.get(Run, run_id).status == RunStatus.RUNNING
                assert [s.node_id for s in db.scalars(select(RunStep).where(RunStep.run_id == run_id))] == ["act_1"]

            assert _worker_attempt(engine, tenant_id, run_id) == RunStatus.SUCCEEDED

        assert calls == ["act_1", "act_2", "act_2"], calls  # act_1 executed exactly once
        with Session(engine) as db:
            steps = db.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.step_index)).all()
            assert [(s.step_index, s.node_id) for s in steps] == [(0, "act_1"), (1, "act_2")]
    finally:
        _cleanup(engine, tenant_id)


@pytest.mark.parametrize("status", [RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.NEEDS_REVIEW])
def test_redelivered_task_for_non_claimable_run_is_a_noop(engine, status):
    tenant_id, run_id = _seed(engine, run_status=status)
    try:
        with patch("app.workflows.dept_executor.execute_registered_action") as act:
            assert _worker_attempt(engine, tenant_id, run_id) == status
        act.assert_not_called()
    finally:
        _cleanup(engine, tenant_id)


def test_run_in_archived_department_is_cancelled_not_executed(engine):
    tenant_id, run_id = _seed(engine, dept_status=DepartmentStatus.ARCHIVED)
    try:
        with patch("app.workflows.dept_executor.execute_registered_action") as act:
            assert _worker_attempt(engine, tenant_id, run_id) == RunStatus.CANCELLED
        act.assert_not_called()
    finally:
        _cleanup(engine, tenant_id)


def test_inline_execution_error_marks_run_failed_instead_of_rolling_back(engine):
    """F2-06: inline (HTTP) callers get a FAILED run, so completed actions keep their state and a
    client retry cannot re-send them."""
    tenant_id, run_id = _seed(engine)

    def fake_action(db, *, action_key, node_id=None, **kwargs):
        if node_id == "act_2":
            raise RuntimeError("unexpected provider crash")
        return ActionResult(success=True, action_type=action_key)

    try:
        with Session(engine) as db, db.begin():
            set_rls_context(db, tenant_id=tenant_id)
            with patch("app.workflows.dept_executor.execute_registered_action", side_effect=fake_action):
                run = execute_department_run(db, run_id)  # no checkpoint = inline path
            assert run.status == RunStatus.FAILED
            assert "unexpected provider crash" in (run.error or "")
        with Session(engine) as db:  # committed, not rolled back
            steps = {s.node_id: s.status.value for s in db.scalars(select(RunStep).where(RunStep.run_id == run_id))}
            assert steps == {"act_1": "completed", "act_2": "failed"}
    finally:
        _cleanup(engine, tenant_id)
