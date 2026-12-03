"""API endpoints for cross-department pending WorkflowApprovals."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import TenantContext
from app.api.rbac import require_permission
from app.core.permissions import Permission, has_permission
from app.db.enums import WorkflowApprovalStatus
from app.db.models.department import Department
from app.db.models.run import Run
from app.db.models.workflow import Workflow
from app.db.models.workflow_approval import WorkflowApproval
from app.services import department as department_service

router = APIRouter(prefix="/reviews", tags=["reviews"])


class PendingApprovalItemOut(BaseModel):
    id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    run_id: uuid.UUID
    workflow_id: uuid.UUID | None = None
    workflow_name: str
    node_id: str
    title: str
    summary: str | None = None
    required_role: str
    created_at: datetime
    expires_at: datetime | None = None


class PendingApprovalListOut(BaseModel):
    items: list[PendingApprovalItemOut]
    total: int


@router.get("", response_model=PendingApprovalListOut)
def list_pending_approvals(
    tc: Annotated[TenantContext, Depends(require_permission(Permission.TENANT_READ))],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PendingApprovalListOut:
    """Lists pending WorkflowApprovals across all departments the caller can review."""
    is_admin = department_service.is_company_admin(tc.role)

    depts = list(
        tc.db.scalars(select(Department).where(Department.tenant_id == tc.tenant_id)).all()
    )
    dept_map: dict[uuid.UUID, Department] = {d.id: d for d in depts}

    allowed_dept_ids: list[uuid.UUID] = []
    if is_admin:
        allowed_dept_ids = list(dept_map.keys())
    else:
        assigned = department_service.get_assigned_department_ids(
            tc.db, tc.tenant_id, tc.user.id
        )
        for did in assigned:
            eff_role = department_service.get_effective_department_role(
                tc.db,
                tenant_id=tc.tenant_id,
                user_id=tc.user.id,
                tenant_role=tc.role,
                department_id=did,
            )
            if eff_role is not None and has_permission(eff_role, Permission.REVIEWS_DECIDE):
                allowed_dept_ids.append(did)

    if not allowed_dept_ids:
        return PendingApprovalListOut(items=[], total=0)

    approvals = list(
        tc.db.scalars(
            select(WorkflowApproval)
            .where(
                WorkflowApproval.tenant_id == tc.tenant_id,
                WorkflowApproval.department_id.in_(allowed_dept_ids),
                WorkflowApproval.status == WorkflowApprovalStatus.PENDING,
            )
            .order_by(WorkflowApproval.created_at.desc())
        ).all()
    )

    total = len(approvals)
    page = approvals[offset : offset + limit]

    run_ids = list({a.run_id for a in page})
    runs = (
        list(tc.db.scalars(select(Run).where(Run.id.in_(run_ids))).all())
        if run_ids
        else []
    )
    run_map = {r.id: r for r in runs}

    wf_ids = list({r.workflow_id for r in runs if r.workflow_id is not None})
    wfs = (
        list(tc.db.scalars(select(Workflow).where(Workflow.id.in_(wf_ids))).all())
        if wf_ids
        else []
    )
    wf_map = {w.id: w for w in wfs}

    items: list[PendingApprovalItemOut] = []
    for a in page:
        dept = dept_map.get(a.department_id)
        run = run_map.get(a.run_id)
        wf = wf_map.get(run.workflow_id) if (run and run.workflow_id) else None
        wf_name = wf.name if wf else "Automated Workflow"
        # WorkflowApproval has no title/summary columns; derive them from the payload or workflow.
        payload = a.payload if isinstance(a.payload, dict) else {}
        raw_title = payload.get("title")
        raw_summary = payload.get("summary")
        title = raw_title if isinstance(raw_title, str) and raw_title.strip() else f"{wf_name}: {a.node_id}"
        summary = raw_summary[:500] if isinstance(raw_summary, str) and raw_summary.strip() else None
        items.append(
            PendingApprovalItemOut(
                id=a.id,
                department_id=a.department_id,
                department_name=dept.name if dept else "Department",
                run_id=a.run_id,
                workflow_id=run.workflow_id if run else None,
                workflow_name=wf_name,
                node_id=a.node_id,
                title=title,
                summary=summary,
                required_role=a.required_role.value
                if hasattr(a.required_role, "value")
                else str(a.required_role),
                created_at=a.created_at,
                expires_at=a.expires_at,
            )
        )

    return PendingApprovalListOut(items=items, total=total)
