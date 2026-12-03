"""F2-03: paused (and published) versions are immutable; edits become a new DRAFT, and resume
re-publishes only the reviewed definition."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.enums import DepartmentStatus, DepartmentType, Region, Role, WorkflowVersionStatus
from app.db.models import Tenant, User, Workflow, WorkflowVersion
from app.db.models.department import Department
from app.db.rls import set_rls_context
from app.db.session import get_engine
from app.schemas.department_workflow import DeptWorkflowUpdate
from app.services.department_workflows import resume_department_workflow, update_department_workflow
from app.workflows.definition import WorkflowDefinition

APPROVED = {
    "trigger": {"type": "manual"},
    "nodes": [{"id": "ret_1", "type": "retrieve", "mode": "aggregate_ops"}],
    "edges": [],
}
EDITED = {
    "trigger": {"type": "manual"},
    "nodes": [
        {"id": "ret_1", "type": "retrieve", "mode": "aggregate_ops"},
        {"id": "wait_1", "type": "wait", "wait_seconds": 60},
    ],
    "edges": [{"source": "ret_1", "target": "wait_1"}],
}


@pytest.fixture()
def db():
    conn = get_engine().connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


def test_editing_paused_version_creates_draft_and_resume_keeps_reviewed_definition(db: Session):
    owner = User(id=uuid.uuid4(), email=f"own-{uuid.uuid4().hex[:8]}@opsmind.dev", full_name="Owner")
    set_rls_context(db, user_id=owner.id)
    db.add(owner)
    db.flush()
    tenant = Tenant(id=uuid.uuid4(), name="Immut", slug=f"immut-{uuid.uuid4().hex[:8]}", region=Region.US)
    set_rls_context(db, tenant_id=tenant.id, user_id=owner.id)
    db.add(tenant)
    db.flush()
    dept = Department(
        id=uuid.uuid4(), tenant_id=tenant.id, name="Ops", code="ops",
        department_type=DepartmentType.OPERATIONS, status=DepartmentStatus.ACTIVE,
    )
    db.add(dept)
    db.flush()
    wf = Workflow(tenant_id=tenant.id, department_id=dept.id, name="Ops report")
    db.add(wf)
    db.flush()
    paused = WorkflowVersion(
        tenant_id=tenant.id, workflow_id=wf.id, version_number=1,
        status=WorkflowVersionStatus.PAUSED, definition=APPROVED,
    )
    db.add(paused)
    db.flush()

    kw = dict(tenant_id=tenant.id, user_id=owner.id, tenant_role=Role.OWNER, department_id=dept.id, workflow_id=wf.id)
    update_department_workflow(db, payload=DeptWorkflowUpdate(definition=WorkflowDefinition.model_validate(EDITED)), **kw)

    versions = db.scalars(
        select(WorkflowVersion).where(WorkflowVersion.workflow_id == wf.id).order_by(WorkflowVersion.version_number)
    ).all()
    assert [(v.version_number, v.status) for v in versions] == [
        (1, WorkflowVersionStatus.PAUSED),
        (2, WorkflowVersionStatus.DRAFT),
    ]
    db.refresh(paused)
    assert [n["id"] for n in paused.definition["nodes"]] == ["ret_1"]  # reviewed definition untouched

    out = resume_department_workflow(db, **kw)
    db.refresh(paused)
    assert paused.status == WorkflowVersionStatus.PUBLISHED
    assert [n["id"] for n in paused.definition["nodes"]] == ["ret_1"]  # the unreviewed edit was NOT published
    assert out is not None


def test_stale_expected_updated_at_is_rejected_with_409(db: Session):  # F4-03
    from datetime import timedelta

    from fastapi import HTTPException

    from app.services.department_workflows import get_department_workflow

    owner = User(id=uuid.uuid4(), email=f"own-{uuid.uuid4().hex[:8]}@opsmind.dev", full_name="Owner")
    set_rls_context(db, user_id=owner.id)
    db.add(owner)
    db.flush()
    tenant = Tenant(id=uuid.uuid4(), name="Occ", slug=f"occ-{uuid.uuid4().hex[:8]}", region=Region.US)
    set_rls_context(db, tenant_id=tenant.id, user_id=owner.id)
    db.add(tenant)
    db.flush()
    dept = Department(
        id=uuid.uuid4(), tenant_id=tenant.id, name="Ops", code="ops",
        department_type=DepartmentType.OPERATIONS, status=DepartmentStatus.ACTIVE,
    )
    db.add(dept)
    db.flush()
    wf = Workflow(tenant_id=tenant.id, department_id=dept.id, name="Draft wf")
    db.add(wf)
    db.flush()
    db.add(WorkflowVersion(tenant_id=tenant.id, workflow_id=wf.id, version_number=1,
                           status=WorkflowVersionStatus.DRAFT, definition=APPROVED))
    db.flush()
    kw = dict(tenant_id=tenant.id, user_id=owner.id, tenant_role=Role.OWNER, department_id=dept.id, workflow_id=wf.id)
    loaded = get_department_workflow(db, **kw)
    edited = WorkflowDefinition.model_validate(EDITED)

    with pytest.raises(HTTPException) as exc:
        update_department_workflow(
            db, payload=DeptWorkflowUpdate(definition=edited, expected_updated_at=loaded.updated_at - timedelta(seconds=5)), **kw
        )
    assert exc.value.status_code == 409

    out = update_department_workflow(
        db, payload=DeptWorkflowUpdate(definition=edited, expected_updated_at=loaded.updated_at), **kw
    )
    assert [n["id"] for n in out.definition["nodes"]] == ["ret_1", "wait_1"]
