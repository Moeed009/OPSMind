"""F2-02 regression: Wait nodes park a run and the beat scheduler resumes it in a later process.

Uses committed data and separate sessions (executor / beat / worker), because the original bug
only showed up across processes: the resume point was never persisted and resume restarted at
step 0, colliding with uq_run_steps_run_id_step_index_attempt.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import DepartmentStatus, DepartmentType, Region, RunStatus, TriggerSource, WorkflowVersionStatus
from app.db.models import Run, RunStep, Tenant, Workflow, WorkflowVersion
from app.db.models.department import Department
from app.db.rls import set_rls_context
from app.workflows.dept_executor import execute_department_run
from app.workflows.scheduler import resume_due_timer_runs


def _seed(engine, nodes: list[dict], edges: list[dict]) -> tuple[uuid.UUID, uuid.UUID]:
    with Session(engine) as db, db.begin():
        t = Tenant(id=uuid.uuid4(), name="Wait F2-02", slug=f"wait-{uuid.uuid4().hex[:8]}", region=Region.US)
        set_rls_context(db, tenant_id=t.id)
        db.add(t)
        db.flush()
        d = Department(
            id=uuid.uuid4(),
            tenant_id=t.id,
            name="Ops",
            code="ops",
            department_type=DepartmentType.OPERATIONS,
            status=DepartmentStatus.ACTIVE,
        )
        db.add(d)
        db.flush()
        wf = Workflow(tenant_id=t.id, department_id=d.id, name="Wait WF")
        db.add(wf)
        db.flush()
        v = WorkflowVersion(
            tenant_id=t.id,
            workflow_id=wf.id,
            version_number=1,
            status=WorkflowVersionStatus.PUBLISHED,
            definition={"trigger": {"type": "manual"}, "nodes": nodes, "edges": edges},
        )
        db.add(v)
        db.flush()
        r = Run(
            tenant_id=t.id,
            department_id=d.id,
            workflow_id=wf.id,
            workflow_version_id=v.id,
            status=RunStatus.QUEUED,
            trigger_source=TriggerSource.MANUAL,
            trace_id=uuid.uuid4().hex,
            input={},
        )
        db.add(r)
        db.flush()
        return t.id, r.id


def _cleanup(engine, tenant_id: uuid.UUID) -> None:
    with Session(engine) as db, db.begin():
        run_ids = select(Run.id).where(Run.tenant_id == tenant_id)
        db.execute(delete(RunStep).where(RunStep.run_id.in_(run_ids)))
        db.execute(delete(Run).where(Run.tenant_id == tenant_id))
        db.execute(delete(WorkflowVersion).where(WorkflowVersion.tenant_id == tenant_id))
        db.execute(delete(Workflow).where(Workflow.tenant_id == tenant_id))
        db.execute(delete(Department).where(Department.tenant_id == tenant_id))
        db.execute(delete(Tenant).where(Tenant.id == tenant_id))


def _execute(engine, tenant_id, run_id) -> tuple[RunStatus, dict | None]:
    with Session(engine) as db, db.begin():
        set_rls_context(db, tenant_id=tenant_id)
        run = execute_department_run(db, run_id)
        return run.status, run.resume_context


def _beat(engine, now: datetime) -> list[uuid.UUID]:
    with Session(engine) as db, db.begin():
        return [rid for _tid, rid in resume_due_timer_runs(db, now_utc=now)]


def test_wait_node_parks_then_resumes_across_sessions() -> None:
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    tenant_id, run_id = _seed(
        engine,
        nodes=[
            {"id": "wait_1", "type": "wait", "wait_seconds": 600},
            {"id": "ret_1", "type": "retrieve", "mode": "aggregate_ops"},
        ],
        edges=[{"source": "wait_1", "target": "ret_1"}],
    )
    try:
        status, ctx = _execute(engine, tenant_id, run_id)
        assert status == RunStatus.WAITING_TIMER
        assert ctx is not None and ctx["waiting_node_id"] == "wait_1"

        # Timer not due yet: the beat must leave the run alone.
        assert run_id not in _beat(engine, datetime.now(UTC))

        # Timer due: beat re-queues, worker resumes from after the Wait node.
        assert run_id in _beat(engine, datetime.now(UTC) + timedelta(seconds=601))
        status, ctx = _execute(engine, tenant_id, run_id)
        assert status == RunStatus.SUCCEEDED
        assert ctx is None

        with Session(engine) as db:
            steps = db.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.step_index)).all()
            assert [(s.step_index, s.node_id) for s in steps] == [(0, "wait_1"), (1, "ret_1")]
            run = db.get(Run, run_id)
            assert run.output["wait_1"]["waited"] is True
            assert run.output["ret_1"]["mode"] == "aggregate_ops"
    finally:
        _cleanup(engine, tenant_id)
        engine.dispose()


def test_two_wait_nodes_in_sequence_resume_twice() -> None:
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    tenant_id, run_id = _seed(
        engine,
        nodes=[
            {"id": "wait_1", "type": "wait", "wait_seconds": 60},
            {"id": "wait_2", "type": "wait", "wait_seconds": 60},
            {"id": "ret_1", "type": "retrieve", "mode": "aggregate_ops"},
        ],
        edges=[{"source": "wait_1", "target": "wait_2"}, {"source": "wait_2", "target": "ret_1"}],
    )
    try:
        later = datetime.now(UTC) + timedelta(hours=1)
        assert _execute(engine, tenant_id, run_id)[0] == RunStatus.WAITING_TIMER
        assert run_id in _beat(engine, later)
        status, ctx = _execute(engine, tenant_id, run_id)
        assert status == RunStatus.WAITING_TIMER
        assert ctx["waiting_node_id"] == "wait_2"
        assert run_id in _beat(engine, later + timedelta(hours=1))
        assert _execute(engine, tenant_id, run_id)[0] == RunStatus.SUCCEEDED

        with Session(engine) as db:
            steps = db.scalars(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.step_index)).all()
            assert [s.node_id for s in steps] == ["wait_1", "wait_2", "ret_1"]
            assert [s.step_index for s in steps] == [0, 1, 2]
    finally:
        _cleanup(engine, tenant_id)
        engine.dispose()
