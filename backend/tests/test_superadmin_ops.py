"""Super Admin E2a: run cancellation, platform workflow pause/resume, and forced connector polls."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event as ThreadEvent
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from app.ai.services.dept_ai_service import AiRunResult
from app.db.enums import (
    ConnectionStatus,
    DepartmentStatus,
    Plan,
    Role,
    RunStatus,
    TenantStatus,
    WorkflowApprovalStatus,
    WorkflowVersionStatus,
)
from app.db.models import (
    Connection,
    Department,
    PlatformSecurityLog,
    Run,
    RunCancelRequest,
    RunStep,
    Tenant,
    Workflow,
    WorkflowApproval,
    WorkflowVersion,
)
from app.db.platform_session import get_platform_session_factory
from app.db.rls import set_rls_context
from app.db.session import get_session_factory
from app.services import department_workflows as dept_wf
from app.workflows.dept_executor import (
    decide_workflow_approval,
    execute_department_run,
    replay_department_run,
)
from app.workflows.tasks import schedule_department_workflows_task
from tests.test_superadmin_phase2 import _add_run, _client, _seed_company, sa_env  # noqa: F401

# ruff: noqa: F811  (the imported `sa_env` fixture is requested by name)

REASON = {"reason": "Runaway workflow"}


def _agent(node_id: str) -> dict:
    return {"id": node_id, "type": "agent", "prompt": "x"}


THREE_AGENTS = {
    "trigger": {"type": "manual"},
    "nodes": [_agent("a1"), _agent("a2"), _agent("a3")],
    "edges": [{"source": "a1", "target": "a2"}, {"source": "a2", "target": "a3"}],
}
APPROVAL_THEN_AGENT = {
    "trigger": {"type": "manual"},
    "nodes": [{"id": "ap", "type": "approval"}, _agent("a1")],
    "edges": [{"source": "ap", "target": "a1"}],
}


class _FakeAi:
    """Records executed nodes and optionally runs a hook while a node is executing."""

    def __init__(self, hooks: dict | None = None) -> None:
        self.nodes: list[str] = []
        self.hooks = hooks or {}

    async def run(self, db, ctx, task, input_data, node):
        self.nodes.append(node.id)
        hook = self.hooks.get(node.id)
        if hook is not None:
            hook()
        return AiRunResult(
            status="success",
            output={"text": "ok"},
            confidence=1.0,
            provider="fake",
            model="fake",
            latency_ms=1,
            input_tokens=1,
            output_tokens=1,
        )


@pytest.fixture
def co(sa_env) -> dict:
    return _seed_company(sa_env, name="Ops Co", slug=f"ops-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)


def _define(co: dict, definition: dict) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.get(WorkflowVersion, co["ver_id"]).definition = definition


def _run(run_id: uuid.UUID) -> Run:
    with get_platform_session_factory()() as db:
        return db.get(Run, run_id)


def _steps(run_id: uuid.UUID) -> list[str]:
    with get_platform_session_factory()() as db:
        return list(
            db.scalars(
                select(RunStep.node_id).where(RunStep.run_id == run_id).order_by(RunStep.step_index)
            )
        )


def _execute(co: dict, run_id: uuid.UUID, ai: _FakeAi, *, checkpointed: bool = True) -> RunStatus:
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=co["tid"])

        def _checkpoint() -> None:
            db.commit()
            set_rls_context(db, tenant_id=co["tid"])

        run = execute_department_run(
            db, run_id, ai_service=ai, checkpoint=_checkpoint if checkpointed else None
        )
        status = run.status
        db.commit()
        return status


def _post(sa_env: dict, path: str, body: dict | None = None):
    return _client().post(
        f"/superadmin/ops{path}", json=REASON if body is None else body, headers=sa_env["headers"]
    )


def _get(sa_env: dict, path: str):
    return _client().get(f"/superadmin/ops{path}", headers=sa_env["headers"])


def _logs(action: str, target: object) -> list[PlatformSecurityLog]:
    with get_platform_session_factory()() as db:
        return list(
            db.scalars(
                select(PlatformSecurityLog)
                .where(
                    PlatformSecurityLog.action == action,
                    PlatformSecurityLog.target_id == str(target),
                )
                .order_by(PlatformSecurityLog.created_at)
            )
        )


def _outcomes(action: str, target: object) -> list[str]:
    return [x.outcome for x in _logs(action, target)]


def _cancel(sa_env: dict, run_id: uuid.UUID):
    return _post(sa_env, f"/runs/{run_id}/cancel")


def _request_only(co: dict, run_id: uuid.UUID, *, age: timedelta = timedelta()) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            RunCancelRequest(
                run_id=run_id,
                tenant_id=co["tid"],
                reason="late",
                requested_at=datetime.now(UTC) - age,
            )
        )


# ---------------------------------------------------------------- cancel


@pytest.mark.parametrize("checkpointed", [True, False], ids=["celery", "inline"])
def test_cancel_stops_a_running_run_before_its_next_node(sa_env, co, checkpointed) -> None:
    _define(co, THREE_AGENTS)
    run_id = _add_run(co, RunStatus.QUEUED)
    in_a1, responded = ThreadEvent(), ThreadEvent()

    def hold_a1() -> None:
        in_a1.set()
        responded.wait(timeout=15)

    ai = _FakeAi({"a1": hold_a1})
    with ThreadPoolExecutor(2) as pool:
        worker = pool.submit(_execute, co, run_id, ai, checkpointed=checkpointed)
        assert in_a1.wait(timeout=15)
        try:
            # The executor holds the run row lock here; the API call must not wait for it.
            r = pool.submit(_cancel, sa_env, run_id).result(timeout=10)
        finally:
            responded.set()
        status = worker.result(timeout=15)

    assert r.status_code == 200, r.text
    assert r.json()["state"] == "cancelling"
    assert status == RunStatus.CANCELLED
    assert ai.nodes == ["a1"]
    assert _steps(run_id) == ["a1"]
    run = _run(run_id)
    assert run.status == RunStatus.CANCELLED
    assert run.finished_at is not None
    assert "platform" in run.error.lower()


def test_cancel_after_a_checkpoint_is_not_overwritten_by_success(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    run_id = _add_run(co, RunStatus.QUEUED)
    in_a2, responded = ThreadEvent(), ThreadEvent()

    def hold_a2() -> None:
        in_a2.set()
        responded.wait(timeout=15)

    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(_execute, co, run_id, _FakeAi({"a2": hold_a2}))
        assert in_a2.wait(timeout=15)
        r = _cancel(sa_env, run_id)
        responded.set()
        assert r.status_code == 200
        assert worker.result(timeout=15) == RunStatus.CANCELLED
    assert _run(run_id).status == RunStatus.CANCELLED


def test_cancel_during_the_last_node_does_not_rewrite_a_finished_run(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    run_id = _add_run(co, RunStatus.QUEUED)
    ai = _FakeAi({"a3": lambda: _request_only(co, run_id)})
    assert _execute(co, run_id, ai) == RunStatus.SUCCEEDED


@pytest.mark.parametrize("status", [RunStatus.QUEUED, RunStatus.RETRYING, RunStatus.WAITING_TIMER])
def test_cancel_takes_effect_at_once_when_nobody_is_executing(sa_env, co, status) -> None:
    run_id = _add_run(co, status)
    r = _cancel(sa_env, run_id)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "cancelled"
    assert _run(run_id).status == RunStatus.CANCELLED
    ai = _FakeAi()
    assert _execute(co, run_id, ai) == RunStatus.CANCELLED  # redelivered task is a no-op
    assert ai.nodes == []


def _parked_for_approval(co: dict) -> tuple[uuid.UUID, uuid.UUID]:
    _define(co, APPROVAL_THEN_AGENT)
    run_id = _add_run(co, RunStatus.QUEUED)
    assert _execute(co, run_id, _FakeAi()) == RunStatus.WAITING_APPROVAL
    with get_platform_session_factory()() as db:
        approval_id = db.scalar(select(WorkflowApproval.id).where(WorkflowApproval.run_id == run_id))
    return run_id, approval_id


def _approval_status(approval_id: uuid.UUID) -> WorkflowApprovalStatus:
    with get_platform_session_factory()() as db:
        return db.get(WorkflowApproval, approval_id).status


def _approve(co: dict, approval_id: uuid.UUID, ai: _FakeAi) -> None:
    with get_session_factory()() as db, db.begin():
        set_rls_context(db, tenant_id=co["tid"])
        decide_workflow_approval(
            db,
            tenant_id=co["tid"],
            user_id=co["uid"],
            tenant_role=Role.OWNER,
            department_id=co["did"],
            approval_id=approval_id,
            decision="approve",
            ai_service=ai,
        )


def test_approve_resumes_the_run_control(co) -> None:
    run_id, approval_id = _parked_for_approval(co)
    ai = _FakeAi()
    _approve(co, approval_id, ai)
    assert ai.nodes == ["a1"]
    assert _run(run_id).status == RunStatus.SUCCEEDED


def test_cancel_expires_the_pending_approval_and_approve_cannot_restart_it(sa_env, co) -> None:
    run_id, approval_id = _parked_for_approval(co)
    assert _cancel(sa_env, run_id).json()["state"] == "cancelled"
    assert _approval_status(approval_id) == WorkflowApprovalStatus.EXPIRED
    ai = _FakeAi()
    with pytest.raises(HTTPException) as exc:
        _approve(co, approval_id, ai)
    assert exc.value.status_code == 409
    assert ai.nodes == []
    assert _run(run_id).status == RunStatus.CANCELLED


def test_a_request_recorded_just_before_the_run_parked_blocks_approval(co) -> None:
    run_id, approval_id = _parked_for_approval(co)
    _request_only(co, run_id)
    ai = _FakeAi()
    with pytest.raises(HTTPException) as exc:
        _approve(co, approval_id, ai)
    assert exc.value.status_code == 409
    assert ai.nodes == []


def test_claim_honours_a_pending_cancel_request(co) -> None:
    _define(co, THREE_AGENTS)
    run_id = _add_run(co, RunStatus.QUEUED)
    _request_only(co, run_id)
    ai = _FakeAi()
    assert _execute(co, run_id, ai) == RunStatus.CANCELLED
    assert ai.nodes == []


def test_beat_settles_parked_runs_and_only_stale_running_runs(co) -> None:
    parked, approval_id = _parked_for_approval(co)
    fresh = _add_run(co, RunStatus.RUNNING)
    stale = _add_run(co, RunStatus.RUNNING)
    untouched = _add_run(co, RunStatus.RUNNING)
    _request_only(co, parked)
    _request_only(co, fresh)
    _request_only(co, stale, age=timedelta(minutes=20))

    with patch("app.workflows.tasks.run_department_workflow_task.delay"):
        schedule_department_workflows_task.run()

    assert _run(parked).status == RunStatus.CANCELLED
    assert _approval_status(approval_id) == WorkflowApprovalStatus.EXPIRED
    assert _run(fresh).status == RunStatus.RUNNING  # a live worker will stop it itself
    assert _run(stale).status == RunStatus.CANCELLED  # longer than any task may live
    assert _run(untouched).status == RunStatus.RUNNING


@pytest.mark.parametrize(
    "status", [RunStatus.SUCCEEDED, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED]
)
def test_cancel_finished_run_is_409_and_audited(sa_env, co, status) -> None:
    run_id = _add_run(co, status)
    assert _cancel(sa_env, run_id).status_code == 409
    assert _outcomes("superadmin.run_cancel_requested", run_id) == ["failed"]
    with get_platform_session_factory()() as db:
        assert db.get(RunCancelRequest, run_id) is None


def test_cancel_unknown_run_is_404_and_audited(sa_env) -> None:
    run_id = uuid.uuid4()
    assert _cancel(sa_env, run_id).status_code == 404
    assert _outcomes("superadmin.run_cancel_requested", run_id) == ["failed"]


def test_cancel_twice_is_409_and_the_first_is_audited_with_its_reason(sa_env, co) -> None:
    run_id = _add_run(co, RunStatus.RUNNING)
    assert _cancel(sa_env, run_id).json()["state"] == "cancelling"
    assert _cancel(sa_env, run_id).status_code == 409
    logs = _logs("superadmin.run_cancel_requested", run_id)
    assert [x.outcome for x in logs] == ["succeeded", "failed"]
    assert logs[0].details["reason"] == REASON["reason"]


@pytest.mark.parametrize("body", [{}, {"reason": " x "}, {"reason": "valid", "extra": 1}])
@pytest.mark.parametrize(
    "path",
    ["/runs/{i}/cancel", "/workflows/{i}/pause", "/workflows/{i}/resume", "/connections/{i}/poll"],
)
def test_every_action_requires_a_reason_and_rejects_extra_fields(sa_env, path, body) -> None:
    assert _post(sa_env, path.format(i=uuid.uuid4()), body).status_code == 422


def test_tenant_role_sees_only_its_own_requests_and_never_the_reason(sa_env, co) -> None:
    other = _seed_company(sa_env, name="Other", slug=f"oth-{uuid.uuid4().hex[:6]}")
    _request_only(co, _add_run(co, RunStatus.RUNNING))
    theirs = _add_run(other, RunStatus.RUNNING)
    _request_only(other, theirs)
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=other["tid"])
        assert list(db.scalars(select(RunCancelRequest.run_id))) == [theirs]
    for statement in (
        "SELECT reason FROM run_cancel_requests",
        "DELETE FROM run_cancel_requests",
        "UPDATE run_cancel_requests SET run_id = run_id",
    ):
        with get_session_factory()() as db, pytest.raises(ProgrammingError):
            set_rls_context(db, tenant_id=other["tid"])
            db.execute(text(statement))


# ---------------------------------------------------------------- pause / resume


def _version(co: dict) -> WorkflowVersion:
    with get_platform_session_factory()() as db:
        return db.get(WorkflowVersion, co["ver_id"])


def _hold(co: dict) -> datetime | None:
    with get_platform_session_factory()() as db:
        return db.get(Workflow, co["wf_id"]).platform_paused_at


def _pause(sa_env: dict, co: dict):
    r = _post(sa_env, f"/workflows/{co['wf_id']}/pause")
    assert r.status_code == 200, r.text
    return r


def _resume(sa_env: dict, co: dict):
    return _post(sa_env, f"/workflows/{co['wf_id']}/resume")


def _tenant_call(co: dict, fn):
    with get_session_factory()() as db, db.begin():
        set_rls_context(db, tenant_id=co["tid"])
        return fn(
            db,
            tenant_id=co["tid"],
            user_id=co["uid"],
            tenant_role=Role.OWNER,
            department_id=co["did"],
            workflow_id=co["wf_id"],
        )


def test_platform_pause_holds_the_workflow_and_the_company_cannot_resume_it(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    assert _version(co).status == WorkflowVersionStatus.PAUSED
    # The admin's own words stay in the platform log; the company sees a generic reason.
    assert REASON["reason"] not in (_version(co).pause_reason or "")
    with pytest.raises(HTTPException) as exc:
        _tenant_call(co, dept_wf.resume_department_workflow)
    assert exc.value.status_code == 409
    assert "platform" in str(exc.value.detail).lower()
    assert _version(co).status == WorkflowVersionStatus.PAUSED
    assert _outcomes("superadmin.workflow_paused", co["wf_id"]) == ["succeeded"]


def test_company_cannot_bypass_the_hold_by_activating_a_version(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    with get_platform_session_factory()() as db, db.begin():
        db.get(WorkflowVersion, co["ver_id"]).status = WorkflowVersionStatus.IN_REVIEW
    with pytest.raises(HTTPException) as exc:
        _tenant_call(co, dept_wf.activate_department_workflow)
    assert exc.value.status_code == 409
    assert "platform" in str(exc.value.detail).lower()


def test_held_workflow_cancels_unstarted_runs_but_lets_started_runs_continue(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    queued = _add_run(co, RunStatus.QUEUED)
    started = _add_run(co, RunStatus.QUEUED, started_at=datetime.now(UTC))
    _pause(sa_env, co)
    ai = _FakeAi()
    assert _execute(co, queued, ai) == RunStatus.CANCELLED
    assert ai.nodes == []
    assert _execute(co, started, _FakeAi()) == RunStatus.SUCCEEDED


def test_replay_of_a_held_workflow_does_not_execute(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    ai = _FakeAi()
    with get_session_factory()() as db, db.begin():
        set_rls_context(db, tenant_id=co["tid"])
        run = replay_department_run(
            db,
            tenant_id=co["tid"],
            department_id=co["did"],
            run_id=co["run_ok_id"],
            user_id=co["uid"],
            tenant_role=Role.OWNER,
            ai_service=ai,
        )
        assert run.status == RunStatus.CANCELLED
    assert ai.nodes == []


def test_resume_republishes_the_version_the_platform_paused(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    r = _resume(sa_env, co)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "active"
    assert _version(co).status == WorkflowVersionStatus.PUBLISHED
    assert _version(co).pause_reason is None
    assert _hold(co) is None
    assert _outcomes("superadmin.workflow_resumed", co["wf_id"]) == ["succeeded"]


def test_resume_clears_the_hold_but_keeps_a_pause_made_for_another_reason(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    with get_platform_session_factory()() as db, db.begin():
        db.get(WorkflowVersion, co["ver_id"]).pause_reason = "department deactivated or archived"
    r = _resume(sa_env, co)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "paused"
    assert _hold(co) is None


def test_resume_never_creates_a_second_published_version(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            WorkflowVersion(
                tenant_id=co["tid"],
                workflow_id=co["wf_id"],
                version_number=2,
                status=WorkflowVersionStatus.PUBLISHED,
                definition=THREE_AGENTS,
            )
        )
    r = _resume(sa_env, co)
    assert r.status_code == 200, r.text
    assert _version(co).status == WorkflowVersionStatus.PAUSED
    assert _hold(co) is None


@pytest.mark.parametrize("blocker", ["company", "department", "connector", "definition", "plan"])
def test_resume_is_refused_while_the_workflow_could_not_run(sa_env, co, blocker) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    with get_platform_session_factory()() as db, db.begin():
        if blocker == "company":
            db.get(Tenant, co["tid"]).status = TenantStatus.SUSPENDED
        elif blocker == "department":
            db.get(Department, co["did"]).status = DepartmentStatus.INACTIVE
        elif blocker == "connector":
            db.get(WorkflowVersion, co["ver_id"]).definition = {
                "trigger": {"type": "manual"},
                "nodes": [{"id": "s", "type": "action", "action": "slack.post_message"}],
            }
        elif blocker == "definition":
            db.get(WorkflowVersion, co["ver_id"]).definition = {"nodes": "secret-leak-sentinel"}
    with patch(
        "app.services.platform_operations.enforce_plan_limit",
        side_effect=HTTPException(402, "limit") if blocker == "plan" else None,
    ):
        r = _resume(sa_env, co)
    assert r.status_code == 409, r.text
    assert "secret-leak-sentinel" not in r.text
    assert _hold(co) is not None
    assert _version(co).status == WorkflowVersionStatus.PAUSED
    logs = _logs("superadmin.workflow_resumed", co["wf_id"])
    assert [x.outcome for x in logs] == ["failed"]
    assert "secret-leak-sentinel" not in str(logs[0].details)


def test_pause_and_resume_reject_the_wrong_state(sa_env, co) -> None:
    assert _resume(sa_env, co).status_code == 409
    _pause(sa_env, co)
    assert _post(sa_env, f"/workflows/{co['wf_id']}/pause").status_code == 409
    missing = uuid.uuid4()
    assert _post(sa_env, f"/workflows/{missing}/pause").status_code == 404
    assert _post(sa_env, f"/workflows/{missing}/resume").status_code == 404
    assert _outcomes("superadmin.workflow_paused", missing) == ["failed"]
    assert _outcomes("superadmin.workflow_resumed", missing) == ["failed"]


def test_pause_rejects_a_workflow_that_is_not_active(sa_env, co) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.get(WorkflowVersion, co["ver_id"]).status = WorkflowVersionStatus.DRAFT
    assert _post(sa_env, f"/workflows/{co['wf_id']}/pause").status_code == 409
    assert _hold(co) is None


# ---------------------------------------------------------------- force poll


def _connection(co: dict, **fields) -> None:
    with get_platform_session_factory()() as db, db.begin():
        conn = db.get(Connection, co["conn_id"])
        conn.status = ConnectionStatus.HEALTHY
        for k, v in fields.items():
            setattr(conn, k, v)


def test_tasks_enqueued_from_an_api_thread_use_the_configured_celery_app() -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.core.celery_app import celery_app
    from app.workflows.tasks import poll_connector_task

    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(lambda: poll_connector_task.app is celery_app).result()


_ENQUEUE = "app.workflows.tasks.poll_connector_task.apply_async"
_POLL = "superadmin.connection_poll_requested"


def _poll(sa_env: dict, connection_id: uuid.UUID):
    return _post(sa_env, f"/connections/{connection_id}/poll")


def test_force_poll_enqueues_after_audit_and_enforces_the_cooldown(sa_env, co) -> None:
    _connection(co)
    committed_logs = []

    def enqueue(*_a, **_k):
        committed_logs.append(_outcomes(_POLL, co["conn_id"]))

    with patch(_ENQUEUE, side_effect=enqueue) as task:
        r = _poll(sa_env, co["conn_id"])
        assert r.status_code == 202, r.text
        assert task.call_args.kwargs["args"] == (str(co["tid"]), str(co["conn_id"]))
        second = _poll(sa_env, co["conn_id"])
    assert committed_logs == [["succeeded"]]
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    task.assert_called_once()
    # A refused attempt must not extend the cooldown or let the next one through early.
    with patch(_ENQUEUE) as task:
        assert _poll(sa_env, co["conn_id"]).status_code == 429
    task.assert_not_called()


def test_force_poll_is_allowed_again_after_the_cooldown(sa_env, co) -> None:
    _connection(co)
    with patch(_ENQUEUE), patch("app.services.platform_operations.POLL_COOLDOWN_SECONDS", 0):
        assert _poll(sa_env, co["conn_id"]).status_code == 202
        assert _poll(sa_env, co["conn_id"]).status_code == 202


def test_force_poll_broker_down_is_503_audited_and_not_rate_limited(sa_env, co) -> None:
    _connection(co)
    with patch(_ENQUEUE, side_effect=ConnectionError("redis://user:secret-leak-sentinel@h")):
        r = _poll(sa_env, co["conn_id"])
    assert r.status_code == 503
    assert "secret-leak-sentinel" not in r.text
    logs = _logs(_POLL, co["conn_id"])
    assert [x.outcome for x in logs] == ["succeeded", "failed"]
    assert "secret-leak-sentinel" not in str(logs[1].details)
    with patch(_ENQUEUE):
        assert _poll(sa_env, co["conn_id"]).status_code == 202


@pytest.mark.parametrize("case", ["missing", "unhealthy", "suspended"])
def test_force_poll_refuses_connections_that_must_not_be_polled(sa_env, co, case) -> None:
    cid, expected = co["conn_id"], 409
    _connection(co)
    if case == "missing":
        cid, expected = uuid.uuid4(), 404
    elif case == "unhealthy":
        _connection(co, status=ConnectionStatus.REVOKED)
    else:
        with get_platform_session_factory()() as db, db.begin():
            db.get(Tenant, co["tid"]).status = TenantStatus.SUSPENDED
    with patch(_ENQUEUE) as task:
        assert _poll(sa_env, cid).status_code == expected
    task.assert_not_called()
    assert _outcomes(_POLL, cid) == ["failed"]


# ---------------------------------------------------------------- lists


def test_run_list_defaults_to_active_runs_and_filters(sa_env, co) -> None:
    other = _seed_company(sa_env, name="Other", slug=f"oth-{uuid.uuid4().hex[:6]}")
    _add_run(other, RunStatus.RUNNING)
    active = _add_run(co, RunStatus.RUNNING, input={"body": "customer private text"})
    _cancel(sa_env, active)
    data = _get(sa_env, f"/runs?tenant_id={co['tid']}").json()
    assert [i["run_id"] for i in data["items"]] == [str(active)]
    assert data["items"][0]["cancel_requested_at"] is not None
    assert "customer private text" not in str(data)
    assert not {"input", "output", "error", "definition"} & set(data["items"][0])
    failed = _get(sa_env, f"/runs?tenant_id={co['tid']}&status=failed").json()
    assert [i["run_id"] for i in failed["items"]] == [str(co["run_fail_id"])]


def test_workflow_and_connection_lists_are_scoped_and_metadata_only(sa_env, co) -> None:
    _define(co, THREE_AGENTS)
    _pause(sa_env, co)
    wfs = _get(sa_env, f"/workflows?tenant_id={co['tid']}").json()
    assert [(i["workflow_id"], i["state"]) for i in wfs["items"]] == [(str(co["wf_id"]), "paused")]
    assert wfs["items"][0]["platform_paused_at"] is not None
    assert "definition" not in wfs["items"][0]
    conns = _get(sa_env, f"/connections?tenant_id={co['tid']}").json()
    assert [i["connection_id"] for i in conns["items"]] == [str(co["conn_id"])]
    assert not {"display_name", "external_account_id", "last_error"} & set(conns["items"][0])


@pytest.mark.parametrize("path", ["/runs", "/workflows", "/connections"])
def test_lists_enforce_page_limits(sa_env, path) -> None:
    assert _get(sa_env, f"{path}?page_size=101").status_code == 422
    assert _get(sa_env, f"{path}?page_size=1").json()["page_size"] == 1
