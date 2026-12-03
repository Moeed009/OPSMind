"""Department-scoped workflow storage, versioning, connector readiness, lifecycle, and RBAC."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.enums import (
    ConnectionStatus,
    DepartmentStatus,
    Role,
    RunStatus,
    TriggerSource,
    WorkflowVersionStatus,
)
from app.db.models import Connection, Department, Run, RunStep, Workflow, WorkflowVersion
from app.schemas.department_workflow import (
    DeptWorkflowCreate,
    DeptWorkflowOut,
    DeptWorkflowReviewDecision,
    DeptWorkflowRunDetailOut,
    DeptWorkflowRunNowRequest,
    DeptWorkflowRunOut,
    DeptWorkflowRunStepOut,
    DeptWorkflowStatus,
    DeptWorkflowUpdate,
)
from app.services import department as department_service
from app.workflows.definition import WorkflowDefinition

_READ_ROLES = {Role.OWNER, Role.ADMIN, Role.BUILDER, Role.REVIEWER, Role.VIEWER}
_WRITE_ROLES = {Role.OWNER, Role.ADMIN, Role.BUILDER}
_REVIEW_ROLES = {Role.OWNER, Role.ADMIN, Role.REVIEWER}
_ADMIN_ROLES = {Role.OWNER, Role.ADMIN}



def _audited(action: str):
    """F2-13: write an AuditLog row after a workflow lifecycle mutation succeeds."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(db: Session, **kwargs):
            from app.db.models.audit_log import AuditLog

            result = fn(db, **kwargs)
            workflow_id = kwargs.get("workflow_id") or getattr(result, "id", None)
            details: dict[str, Any] = {"department_id": str(kwargs.get("department_id") or "")}
            payload = kwargs.get("payload")
            if payload is not None and hasattr(payload, "decision"):
                details["decision"] = payload.decision
                if getattr(payload, "comment", None):
                    details["comment"] = str(payload.comment)[:500]
            if kwargs.get("version_id") is not None:
                details["restored_version_id"] = str(kwargs["version_id"])
            if fn.__name__ == "run_department_workflow_now" and result is not None:
                details["run_id"] = str(getattr(result, "id", ""))
            db.add(
                AuditLog(
                    tenant_id=kwargs["tenant_id"],
                    actor_user_id=kwargs.get("user_id"),
                    action=action,
                    entity_type="workflow",
                    entity_id=str(workflow_id) if workflow_id else None,
                    details=details,
                )
            )
            db.flush()
            return result

        return wrapper

    return deco


def _to_lifecycle_status(ver_status: WorkflowVersionStatus) -> DeptWorkflowStatus:
    if ver_status == WorkflowVersionStatus.PUBLISHED:
        return "active"
    if ver_status == WorkflowVersionStatus.IN_REVIEW:
        return "in_review"
    if ver_status == WorkflowVersionStatus.PAUSED:
        return "paused"
    return "draft"


def _require_dept_role(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    allowed_roles: set[Role],
    require_active_dept: bool = False,
) -> tuple[Department, Role]:
    dept = db.scalar(
        select(Department).where(
            Department.tenant_id == tenant_id,
            Department.id == department_id,
        )
    )
    if dept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")

    eff_role = department_service.get_effective_department_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
    )
    if eff_role is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Access denied: you are not assigned to this department",
        )
    if not department_service.is_company_admin(tenant_role) and eff_role not in allowed_roles:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Your role does not allow this action in this department",
        )
    # F2-07: the archived/inactive lock applies to every role, company admins included.
    if require_active_dept and dept.status != DepartmentStatus.ACTIVE:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot modify resources in a {dept.status.value} department",
        )
    return dept, eff_role


def _get_workflow_and_versions(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> tuple[Workflow, WorkflowVersion, WorkflowVersion | None]:
    wf = db.scalar(
        select(Workflow).where(
            Workflow.tenant_id == tenant_id,
            Workflow.department_id == department_id,
            Workflow.id == workflow_id,
            Workflow.archived_at.is_(None),
        )
    )
    if wf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found in this department")

    latest = db.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.tenant_id == tenant_id,
            WorkflowVersion.workflow_id == wf.id,
            WorkflowVersion.status != WorkflowVersionStatus.ARCHIVED,
        )
        .order_by(WorkflowVersion.version_number.desc())
    )
    if latest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow has no active or draft version")

    active_ver = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.tenant_id == tenant_id,
            WorkflowVersion.workflow_id == wf.id,
            WorkflowVersion.status == WorkflowVersionStatus.PUBLISHED,
        )
    )
    return wf, latest, active_ver


def _reject_if_platform_paused(wf: Workflow) -> None:
    if wf.platform_paused_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This workflow is paused by the platform administrator. Contact support to resume it.",
        )


def _to_out(wf: Workflow, latest: WorkflowVersion, active_ver: WorkflowVersion | None) -> DeptWorkflowOut:
    return DeptWorkflowOut(
        id=wf.id,
        tenant_id=wf.tenant_id,
        department_id=wf.department_id,  # type: ignore[arg-type]
        name=wf.name,
        description=wf.description,
        status=_to_lifecycle_status(latest.status),
        definition=latest.definition or {},
        version=latest.version_number,
        active_version=active_ver.version_number if active_ver else None,
        created_by=wf.created_by,
        template_key=wf.template_key,
        review_comment=wf.review_comment,
        pause_reason=latest.pause_reason,
        created_at=wf.created_at,
        updated_at=_concurrency_token(wf, latest),
    )


def _concurrency_token(wf: Workflow, latest: WorkflowVersion):
    """F4-03: changes whenever the workflow row or its latest version (definition) changes."""
    stamps = [s for s in (wf.updated_at, getattr(latest, "updated_at", None)) if s is not None]
    return max(stamps) if stamps else wf.updated_at


_PROVIDER_ALIASES: dict[str, str] = {
    "sheets": "google_sheets",
    "calendar": "google_calendar",
    "drive": "google_drive",
    "email": "gmail",
    "zoho": "zoho_books",
}


def extract_required_providers(definition: WorkflowDefinition) -> set[str]:
    from app.workflows.action_registry import ACTION_REGISTRY

    providers: set[str] = set()
    if definition.trigger.type == "event":
        raw_src = definition.trigger.source.split(".", 1)[0].lower()
        providers.add(_PROVIDER_ALIASES.get(raw_src, raw_src))
    for node in definition.nodes:
        if node.type == "action":
            spec = ACTION_REGISTRY.get(node.action)
            if spec is not None:
                providers.add(spec.provider.lower())
            else:
                raw = node.action.split(".", 1)[0].lower()
                providers.add(_PROVIDER_ALIASES.get(raw, raw))
    return providers


def validate_required_connectors(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    definition_dict: dict,
) -> WorkflowDefinition:
    from app.workflows.action_registry import ACTION_REGISTRY

    try:
        defn = WorkflowDefinition.model_validate(definition_dict)
    except Exception as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Invalid workflow definition: {exc}",
        ) from exc

    unknown_actions = sorted(
        {
            node.action
            for node in defn.nodes
            if node.type == "action" and node.action not in ACTION_REGISTRY
        }
    )
    if unknown_actions:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown workflow action(s): {', '.join(unknown_actions)}",
        )

    required = extract_required_providers(defn)
    if not required:
        return defn

    connected = set(
        db.scalars(
            select(Connection.provider).where(
                Connection.tenant_id == tenant_id,
                Connection.department_id == department_id,
                Connection.status == ConnectionStatus.HEALTHY,
            )
        ).all()
    )
    connected_lower = {p.lower() for p in connected}
    missing = sorted(p for p in required if p not in connected_lower)
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Cannot activate workflow: missing or disconnected department connector(s): {', '.join(missing)}",
        )
    return defn


def list_department_workflows(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
) -> list[DeptWorkflowOut]:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    wfs = db.scalars(
        select(Workflow)
        .where(
            Workflow.tenant_id == tenant_id,
            Workflow.department_id == department_id,
            Workflow.archived_at.is_(None),
        )
        .order_by(Workflow.updated_at.desc())
    ).all()

    results: list[DeptWorkflowOut] = []
    for wf in wfs:
        _, latest, active_ver = _get_workflow_and_versions(
            db, tenant_id=tenant_id, department_id=department_id, workflow_id=wf.id
        )
        results.append(_to_out(wf, latest, active_ver))
    return results


def list_all_department_workflows(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
) -> list[DeptWorkflowOut]:
    depts = department_service.list_departments(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        role=tenant_role,
        include_archived=False,
    )
    allowed_dept_ids = [d.id for d in depts]
    if not allowed_dept_ids:
        return []
    wfs = db.scalars(
        select(Workflow)
        .where(
            Workflow.tenant_id == tenant_id,
            Workflow.department_id.in_(allowed_dept_ids),
            Workflow.archived_at.is_(None),
        )
        .order_by(Workflow.updated_at.desc())
    ).all()

    results: list[DeptWorkflowOut] = []
    for wf in wfs:
        if wf.department_id is None:
            continue
        _, latest, active_ver = _get_workflow_and_versions(
            db, tenant_id=tenant_id, department_id=wf.department_id, workflow_id=wf.id
        )
        results.append(_to_out(wf, latest, active_ver))
    return results


def get_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    return _to_out(wf, latest, active_ver)


@_audited("workflow.created")
def create_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    payload: DeptWorkflowCreate,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    wf = Workflow(
        tenant_id=tenant_id,
        department_id=department_id,
        name=payload.name,
        description=payload.description,
        template_key=payload.template_key,
        created_by=user_id,
    )
    db.add(wf)
    try:
        with db.begin_nested():  # F2-16: only undo this insert/update, not the request transaction
            db.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A workflow named '{payload.name}' already exists in this company.",
        ) from exc

    ver = WorkflowVersion(
        tenant_id=tenant_id,
        workflow_id=wf.id,
        version_number=1,
        definition=payload.definition.model_dump(mode="json"),
        status=WorkflowVersionStatus.DRAFT,
        created_by=user_id,
    )
    db.add(ver)
    db.flush()
    from app.workflows.template_seed import ensure_builtin_eval_set_for_workflow

    ensure_builtin_eval_set_for_workflow(
        db,
        tenant_id=tenant_id,
        workflow_id=wf.id,
        template_key=payload.template_key,
    )
    return _to_out(wf, ver, None)


@_audited("workflow.updated")
def update_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
    payload: DeptWorkflowUpdate,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )

    if latest.status == WorkflowVersionStatus.IN_REVIEW:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Cannot edit workflow while it is in review.",
        )
    if payload.expected_updated_at is not None:
        current = _concurrency_token(wf, latest)
        expected = payload.expected_updated_at
        if expected.tzinfo is None:
            expected = expected.replace(tzinfo=UTC)
        if current is not None and current > expected:
            # F4-03: someone else saved since this editor loaded the workflow; don't overwrite.
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This workflow was changed by someone else. Reload to see the latest version before saving.",
            )

    if payload.name is not None:
        wf.name = payload.name
    if payload.description is not None:
        wf.description = payload.description

    try:
        with db.begin_nested():  # F2-16: only undo this insert/update, not the request transaction
            db.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A workflow named '{payload.name}' already exists in this company.",
        ) from exc

    if payload.definition is not None:
        def_dict = payload.definition.model_dump(mode="json")
        # Published and paused versions are immutable (F2-03): an edit always becomes a new DRAFT
        # that must pass review and the eval gate. Resume can only re-publish the reviewed version.
        if latest.status in (WorkflowVersionStatus.PUBLISHED, WorkflowVersionStatus.PAUSED):
            new_ver = WorkflowVersion(
                tenant_id=tenant_id,
                workflow_id=wf.id,
                version_number=latest.version_number + 1,
                definition=def_dict,
                status=WorkflowVersionStatus.DRAFT,
                created_by=user_id,
            )
            db.add(new_ver)
            db.flush()
            latest = new_ver
        elif latest.status == WorkflowVersionStatus.DRAFT:
            latest.definition = def_dict
            db.flush()
        else:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Cannot edit workflow in status '{latest.status.value}'.",
            )

    return _to_out(wf, latest, active_ver)


@_audited("workflow.deleted")
def delete_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> None:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_ADMIN_ROLES,
    )
    wf, _, _ = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    versions = db.scalars(
        select(WorkflowVersion).where(WorkflowVersion.workflow_id == wf.id)
    ).all()
    for v in versions:
        if v.status in (WorkflowVersionStatus.PUBLISHED, WorkflowVersionStatus.PAUSED):
            v.status = WorkflowVersionStatus.ARCHIVED
            v.pause_reason = "Workflow deleted"
    wf.archived_at = datetime.now(UTC)
    db.flush()


@_audited("workflow.submitted_for_review")
def submit_workflow_for_review(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    if latest.status not in (WorkflowVersionStatus.DRAFT, WorkflowVersionStatus.PAUSED):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Only draft or paused workflows can be submitted for review (current: {_to_lifecycle_status(latest.status)}).",
        )
    latest.status = WorkflowVersionStatus.IN_REVIEW
    wf.review_comment = None
    db.flush()
    return _to_out(wf, latest, active_ver)


@_audited("workflow.reviewed")
def review_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
    payload: DeptWorkflowReviewDecision,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_REVIEW_ROLES,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    if latest.status != WorkflowVersionStatus.IN_REVIEW:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Workflow must be in_review to record a review decision.",
        )

    wf.review_comment = payload.comment
    if payload.decision == "send_back":
        latest.status = WorkflowVersionStatus.DRAFT
        latest.reviewed_by = None
        latest.reviewed_at = None
    else:
        latest.change_note = "approved_by_reviewer"
        latest.reviewed_by = user_id
        latest.reviewed_at = datetime.now(UTC)
    db.flush()
    return _to_out(wf, latest, active_ver)


@_audited("workflow.activated")
def activate_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_ADMIN_ROLES,
        require_active_dept=True,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    if latest.status != WorkflowVersionStatus.IN_REVIEW:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Workflow must be in_review before activation (current: {_to_lifecycle_status(latest.status)}).",
        )
    _reject_if_platform_paused(wf)

    validate_required_connectors(
        db,
        tenant_id=tenant_id,
        department_id=department_id,
        definition_dict=latest.definition or {},
    )

    from app.db.models.eval_result import EvalResult

    latest_eval = db.scalar(
        select(EvalResult)
        .where(
            EvalResult.tenant_id == tenant_id,
            EvalResult.workflow_version_id == latest.id,
        )
        .order_by(EvalResult.created_at.desc())
    )
    if latest_eval is None or not latest_eval.passed:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Strict evaluation gate: run workflow evaluation and pass before activating/publishing.",
        )

    if active_ver and active_ver.id != latest.id:
        active_ver.status = WorkflowVersionStatus.ARCHIVED
        db.flush()

    latest.status = WorkflowVersionStatus.PUBLISHED
    latest.published_by = user_id
    latest.published_at = datetime.now(UTC)
    latest.pause_reason = None
    db.flush()
    return _to_out(wf, latest, latest)


def run_workflow_evaluation(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> dict[str, Any]:
    """Run the structural readiness gate (deterministic, 0 tokens) against the latest version and persist EvalResult."""
    from decimal import Decimal

    from app.db.models.eval_result import EvalResult
    from app.db.models.eval_set import EvalSet
    from app.workflows.template_seed import ensure_builtin_eval_set_for_workflow

    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
    )
    wf, latest, _active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    eval_set = db.scalar(
        select(EvalSet).where(EvalSet.tenant_id == tenant_id, EvalSet.workflow_id == wf.id)
    )
    if eval_set is None and wf.template_key:
        eval_set = ensure_builtin_eval_set_for_workflow(
            db, tenant_id=tenant_id, workflow_id=wf.id, template_key=wf.template_key
        )
    if eval_set is None:
        default_cases = [
            {"name": "schema_smoke", "input": {"subject": "Smoke test", "body": "Verify workflow DAG"}},
            {"name": "edge_connectivity", "input": {"subject": "Edge test", "body": "Verify transitions"}},
            {"name": "connector_check", "input": {"subject": "Connector test", "body": "Verify scoping"}},
        ]
        eval_set = EvalSet(
            tenant_id=tenant_id,
            workflow_id=wf.id,
            name=f"custom:{wf.id.hex[:8]}",
            job_type=wf.template_key or "custom",
            cases=default_cases,
            case_count=len(default_cases),
            pass_threshold=Decimal("0.7000"),
        )
        db.add(eval_set)
        db.flush()

    defn = WorkflowDefinition.model_validate(latest.definition or {})
    missing_connectors: list[str] = []
    try:
        validate_required_connectors(
            db,
            tenant_id=tenant_id,
            department_id=department_id,
            definition_dict=defn.model_dump(),
        )
    except HTTPException as exc:
        missing_connectors.append(str(exc.detail))

    from app.workflows.action_registry import ACTION_REGISTRY
    from app.workflows.expression import UnsafeExpressionError, validate_expression

    checks: list[dict[str, Any]] = []
    checks.append(
        {
            "name": "trigger_valid",
            "passed": defn.trigger.type in ("manual", "schedule", "event"),
            "detail": f"Trigger type: {defn.trigger.type}",
        }
    )
    checks.append(
        {
            "name": "nodes_present",
            "passed": len(defn.nodes) > 0,
            "detail": f"{len(defn.nodes)} node(s) configured",
        }
    )
    unknown_actions = [
        n.action for n in defn.nodes if n.type == "action" and n.action not in ACTION_REGISTRY
    ]
    checks.append(
        {
            "name": "actions_registered",
            "passed": not unknown_actions,
            "detail": "All actions registered"
            if not unknown_actions
            else f"Unknown actions: {', '.join(unknown_actions)}",
        }
    )
    checks.append(
        {
            "name": "connectors_healthy",
            "passed": not missing_connectors,
            "detail": "All required connectors connected"
            if not missing_connectors
            else missing_connectors[0],
        }
    )
    expr_errors: list[str] = []
    for n in defn.nodes:
        if n.type == "condition":
            try:
                validate_expression(n.expression)
            except UnsafeExpressionError as exc:
                expr_errors.append(f"{n.id}: {exc}")
        elif n.type == "wait" and n.until_expression:
            try:
                validate_expression(n.until_expression)
            except UnsafeExpressionError as exc:
                expr_errors.append(f"{n.id}: {exc}")
    checks.append(
        {
            "name": "expressions_valid",
            "passed": not expr_errors,
            "detail": "All expressions valid" if not expr_errors else "; ".join(expr_errors),
        }
    )

    has_approval = any(n.type == "approval" for n in defn.nodes)
    has_money_action = any(
        n.type == "action"
        and (
            n.action == "zoho_books.create_bill"
            or getattr(ACTION_REGISTRY.get(n.action), "requires_approval", False)
        )
        for n in defn.nodes
    )
    checks.append(
        {
            "name": "money_moving_approval_gate",
            "passed": (not has_money_action) or has_approval,
            "detail": "Approval gate present for money-moving actions"
            if (not has_money_action) or has_approval
            else "Money-moving action requires an Approval node in the workflow",
        }
    )

    blocking_failed = any(not c["passed"] for c in checks)

    case_results: list[dict[str, Any]] = []
    passed_count = 0
    cases = list(eval_set.cases or [])
    for case in cases:
        case_ok = not blocking_failed
        if case_ok:
            passed_count += 1
        case_results.append(
            {
                "name": case.get("name", "case"),
                "passed": case_ok,
                "error": next((c["detail"] for c in checks if not c["passed"]), None),
            }
        )

    score = round(sum(1 for c in checks if c["passed"]) / max(len(checks), 1), 4)
    passed = (not blocking_failed) and (score >= float(eval_set.pass_threshold))
    ev_res = EvalResult(
        tenant_id=tenant_id,
        eval_set_id=eval_set.id,
        workflow_version_id=latest.id,
        score=Decimal(str(score)),
        passed=passed,
        model="deterministic-preflight",
        cost_usd=Decimal("0"),
        case_results=case_results,
    )
    db.add(ev_res)
    db.flush()
    return {
        "eval_result_id": str(ev_res.id),
        "eval_set_id": str(eval_set.id),
        "workflow_version_id": str(latest.id),
        "score": float(score),
        "pass_threshold": float(eval_set.pass_threshold),
        "passed": passed,
        "checks": checks,
        "case_results": case_results,
    }


@_audited("workflow.paused")
def pause_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
    reason: str | None = None,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_ADMIN_ROLES,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    target = active_ver if active_ver is not None else latest
    if target.status != WorkflowVersionStatus.PUBLISHED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Only an active workflow can be paused.",
        )
    target.status = WorkflowVersionStatus.PAUSED
    target.pause_reason = reason or "Paused by administrator"
    db.flush()
    return _to_out(wf, target, None)


@_audited("workflow.resumed")
def resume_department_workflow(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> DeptWorkflowOut:
    from app.services.billing import enforce_plan_limit

    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_ADMIN_ROLES,
        require_active_dept=True,
    )
    wf, latest, _ = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    paused_ver = db.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.workflow_id == wf.id,
            WorkflowVersion.status == WorkflowVersionStatus.PAUSED,
        )
        .order_by(WorkflowVersion.version_number.desc())
    )
    target = paused_ver or latest
    if target.status != WorkflowVersionStatus.PAUSED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Only a paused workflow can be resumed.",
        )
    _reject_if_platform_paused(wf)

    enforce_plan_limit(db, tenant_id, "active_workflows")

    validate_required_connectors(
        db,
        tenant_id=tenant_id,
        department_id=department_id,
        definition_dict=target.definition or {},
    )
    target.status = WorkflowVersionStatus.PUBLISHED
    target.pause_reason = None
    db.flush()
    return _to_out(wf, target, target)


def list_workflow_versions(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> list[dict[str, Any]]:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    wf, _, _ = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    versions = list(
        db.scalars(
            select(WorkflowVersion)
            .where(WorkflowVersion.workflow_id == wf.id)
            .order_by(WorkflowVersion.version_number.desc())
        ).all()
    )
    return [
        {
            "id": str(v.id),
            "version_number": v.version_number,
            "status": _to_lifecycle_status(v.status),
            "change_note": v.change_note,
            "created_at": v.created_at.isoformat() if v.created_at else None,
            "created_by": str(v.created_by) if v.created_by else None,
            "published_by": str(v.published_by) if v.published_by else None,
            "reviewed_by": str(v.reviewed_by) if v.reviewed_by else None,
            "reviewed_at": v.reviewed_at.isoformat() if v.reviewed_at else None,
        }
        for v in versions
    ]


@_audited("workflow.version_restored")
def restore_workflow_version(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
    version_id: uuid.UUID,
) -> DeptWorkflowOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    wf, latest, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    source_ver = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.workflow_id == wf.id,
            WorkflowVersion.id == version_id,
        )
    )
    if source_ver is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow version not found.")

    if latest.status == WorkflowVersionStatus.DRAFT:
        latest.definition = dict(source_ver.definition or {})
        latest.change_note = f"Restored from v{source_ver.version_number}"
        latest.reviewed_by = None
        latest.reviewed_at = None
        db.flush()
        return _to_out(wf, latest, active_ver)

    new_ver = WorkflowVersion(
        tenant_id=tenant_id,
        workflow_id=wf.id,
        version_number=latest.version_number + 1,
        status=WorkflowVersionStatus.DRAFT,
        definition=dict(source_ver.definition or {}),
        change_note=f"Restored from v{source_ver.version_number}",
        created_by=user_id,
    )
    db.add(new_ver)
    db.flush()
    return _to_out(wf, new_ver, active_ver)


@_audited("workflow.run_manually")
def run_department_workflow_now(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
    payload: DeptWorkflowRunNowRequest,
    execute_inline: bool = False,
) -> DeptWorkflowRunOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    wf, _, active_ver = _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    if active_ver is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Workflow must be active before it can be run manually.",
        )

    from app.services.billing import enforce_run_quota

    enforce_run_quota(db, tenant_id)
    run = Run(
        tenant_id=tenant_id,
        department_id=department_id,
        workflow_id=wf.id,
        workflow_version_id=active_ver.id,
        trigger_source=TriggerSource.MANUAL,
        status=RunStatus.QUEUED,
        trace_id=uuid.uuid4().hex,
        input=payload.input,
    )
    db.add(run)
    db.flush()

    if execute_inline:
        from app.workflows.dept_executor import execute_department_run

        run = execute_department_run(db, run.id)

    return DeptWorkflowRunOut(
        id=run.id,
        tenant_id=run.tenant_id,
        department_id=run.department_id,
        workflow_id=run.workflow_id,
        status=run.status.value,
        trigger_type=run.trigger_source.value,
        scheduled_for=run.scheduled_for,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error=run.error,
        created_at=run.created_at,
    )


def list_department_workflow_runs(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> list[DeptWorkflowRunOut]:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    _get_workflow_and_versions(
        db, tenant_id=tenant_id, department_id=department_id, workflow_id=workflow_id
    )
    runs = db.scalars(
        select(Run)
        .where(
            Run.tenant_id == tenant_id,
            Run.department_id == department_id,
            Run.workflow_id == workflow_id,
        )
        .order_by(Run.created_at.desc())
    ).all()
    return [
        DeptWorkflowRunOut(
            id=r.id,
            tenant_id=r.tenant_id,
            department_id=r.department_id,
            workflow_id=r.workflow_id,
            status=r.status.value,
            trigger_type=r.trigger_source.value,
            scheduled_for=r.scheduled_for,
            started_at=r.started_at,
            finished_at=r.finished_at,
            error=r.error,
            created_at=r.created_at,
        )
        for r in runs
    ]


def get_department_run_detail(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_role: Role,
    department_id: uuid.UUID,
    run_id: uuid.UUID,
) -> DeptWorkflowRunDetailOut:
    _require_dept_role(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        tenant_role=tenant_role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    run = db.scalar(
        select(Run).where(
            Run.tenant_id == tenant_id,
            Run.department_id == department_id,
            Run.id == run_id,
        )
    )
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found in this department")

    steps = db.scalars(
        select(RunStep)
        .where(RunStep.tenant_id == tenant_id, RunStep.run_id == run.id)
        .order_by(RunStep.step_index.asc())
    ).all()

    return DeptWorkflowRunDetailOut(
        id=run.id,
        tenant_id=run.tenant_id,
        department_id=run.department_id,
        workflow_id=run.workflow_id,
        status=run.status.value,
        trigger_type=run.trigger_source.value,
        scheduled_for=run.scheduled_for,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error=run.error,
        created_at=run.created_at,
        steps=[
            DeptWorkflowRunStepOut(
                id=s.id,
                run_id=s.run_id,
                node_id=s.node_id,
                node_type=s.step_type,
                status=s.status.value,
                input_preview=s.input or {},
                output=s.output,
                started_at=s.started_at,
                finished_at=s.finished_at,
                error=s.error,
            )
            for s in steps
        ],
    )
