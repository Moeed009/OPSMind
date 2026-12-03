"""Super Admin E2b: platform AI provider mode and the storage cleanup outbox."""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.ai.exceptions import AIDisabledByPlatformError, AIError, AIRateLimitError
from app.ai.providers.dept_providers import ProviderResult
from app.ai.services.dept_ai_service import AiContext, DepartmentAiService
from app.core.config import get_settings
from app.db.enums import Plan, RunStatus
from app.db.models import (
    PlatformAiControl,
    Run,
    RunStep,
    StorageCleanupJob,
    Tenant,
    WorkflowVersion,
)
from app.db.platform_session import get_platform_engine, get_platform_session_factory
from app.db.rls import set_rls_context
from app.db.session import get_session_factory
from app.services.storage_cleanup import (
    MAX_ATTEMPTS,
    enqueue_storage_cleanup,
    process_storage_cleanup,
)
from app.services.supabase_storage import delete_storage_batch
from app.workflows.dept_executor import execute_department_run
from app.workflows.tasks import process_storage_cleanup_task
from tests.test_superadmin_ops import _get, _logs, _post
from tests.test_superadmin_phase2 import (  # noqa: F401
    _add_run,
    _client,
    _purge,
    _seed_company,
    _soft_delete,
    sa_env,
)

# ruff: noqa: F811

ONE_AGENT = {
    "trigger": {"type": "manual"},
    "nodes": [{"id": "a1", "type": "agent", "prompt": "x"}],
    "edges": [],
}
_AI_LOG = "superadmin.ai_control_changed"
_RETRY_LOG = "superadmin.storage_cleanup_retried"


class _Provider:
    def __init__(self, name: str, *, error: Exception | None = None, configured: bool = True) -> None:
        self.provider_name = name
        self.error = error
        self.configured = configured
        self.models: list[str | None] = []

    def is_configured(self) -> bool:
        return self.configured

    async def generate(self, *, model_override=None, **_k) -> ProviderResult:
        self.models.append(model_override)
        if self.error:
            raise self.error
        return ProviderResult(
            text='{"text": "ok", "confidence": 0.9}',
            json_data=None,
            input_tokens=1,
            output_tokens=1,
            model="m",
            latency_ms=1,
            provider=self.provider_name,
        )


class _NoLimit:
    def acquire(self, *_a) -> None: ...


@pytest.fixture
def co(sa_env) -> dict:
    return _seed_company(sa_env, name="AI Co", slug=f"ai-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)


@pytest.fixture(autouse=True)
def _reset(sa_env):
    def reset() -> None:
        with get_platform_session_factory()() as db, db.begin():
            db.execute(delete(StorageCleanupJob))
            db.execute(delete(PlatformAiControl))
            db.add(PlatformAiControl(mode="default"))

    reset()
    yield
    reset()


def _mode(value: str) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.scalar(select(PlatformAiControl)).mode = value


def _ask(co: dict, groq: _Provider, gemini: _Provider, *, provider: str = "auto", model: str | None = None):
    svc = DepartmentAiService(providers={"groq": groq, "gemini": gemini}, rate_limiter=_NoLimit())
    node = {"id": "n", "type": "ai", "task": "summarize", "provider": provider, "model": model}
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=co["tid"])
        ctx = AiContext(tenant_id=co["tid"], department_id=co["did"])
        res = asyncio.run(svc.run(db, ctx, "summarize", "hi", node))
        db.commit()
        return res


# ---------------------------------------------------------------- AI mode: routing


@pytest.mark.parametrize(
    ("mode", "node_provider", "used"),
    [
        ("default", "auto", "groq"),
        ("default", "gemini", "gemini"),
        ("groq_first", "auto", "groq"),
        ("gemini_first", "auto", "gemini"),
        ("gemini_first", "groq", "groq"),
        ("groq_only", "auto", "groq"),
        ("groq_only", "gemini", "groq"),
        ("gemini_only", "auto", "gemini"),
        ("gemini_only", "groq", "gemini"),
    ],
)
def test_mode_selects_the_provider(co, mode, node_provider, used) -> None:
    _mode(mode)
    providers = {"groq": _Provider("groq"), "gemini": _Provider("gemini")}
    res = _ask(co, providers["groq"], providers["gemini"], provider=node_provider)
    assert res.provider == used
    assert [n for n, p in providers.items() if p.models] == [used]


def test_first_mode_falls_back_and_only_mode_does_not(co) -> None:
    _mode("gemini_first")
    assert _ask(co, _Provider("groq"), _Provider("gemini", error=AIRateLimitError("busy"))).provider == "groq"
    _mode("gemini_only")
    groq = _Provider("groq")
    with pytest.raises(AIRateLimitError):
        _ask(co, groq, _Provider("gemini", error=AIRateLimitError("busy")))
    assert groq.models == []


def test_only_mode_with_unconfigured_provider_fails_without_using_the_other(co) -> None:
    _mode("gemini_only")
    groq = _Provider("groq")
    with pytest.raises(AIError, match="gemini"):
        _ask(co, groq, _Provider("gemini", configured=False), provider="groq")
    assert groq.models == []


def test_only_mode_ignores_a_model_of_the_other_provider_but_keeps_its_own(co) -> None:
    s = get_settings()
    _mode("gemini_only")
    gemini = _Provider("gemini")
    _ask(co, _Provider("groq"), gemini, provider="groq", model=s.groq_fast_model)
    _ask(co, _Provider("groq"), gemini, provider="gemini", model=s.ai_fast_model)
    assert gemini.models == [None, s.ai_fast_model]


def test_a_mode_change_applies_without_a_restart(co) -> None:
    svc = DepartmentAiService(
        providers={"groq": _Provider("groq"), "gemini": _Provider("gemini")}, rate_limiter=_NoLimit()
    )
    node = {"id": "n", "type": "ai", "task": "summarize"}
    used = []
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=co["tid"])
        for mode in ("groq_only", "gemini_only"):
            _mode(mode)  # committed elsewhere while this transaction stays open
            ctx = AiContext(tenant_id=co["tid"], department_id=co["did"])
            used.append(asyncio.run(svc.run(db, ctx, "summarize", "hi", node)).provider)
    assert used == ["groq", "gemini"]


def _run_one_agent(co: dict) -> tuple[Run, RunStep, _Provider]:
    with get_platform_session_factory()() as db, db.begin():
        db.get(WorkflowVersion, co["ver_id"]).definition = ONE_AGENT
    run_id = _add_run(co, status=RunStatus.QUEUED)
    groq = _Provider("groq")
    svc = DepartmentAiService(providers={"groq": groq}, rate_limiter=_NoLimit())
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=co["tid"])
        execute_department_run(db, run_id, ai_service=svc)
        db.commit()
    with get_platform_session_factory()() as db:
        step = db.scalar(select(RunStep).where(RunStep.run_id == run_id, RunStep.node_id == "a1"))
        return db.get(Run, run_id), step, groq


def test_all_off_fails_the_run_with_a_clear_error_and_calls_no_provider(co) -> None:
    _mode("all_off")
    run, step, groq = _run_one_agent(co)
    assert run.status == RunStatus.FAILED
    assert "turned off by the platform administrator" in run.error
    assert step.error and groq.models == []


def test_missing_control_row_fails_the_run(co) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.execute(delete(PlatformAiControl))
    run, _step, groq = _run_one_agent(co)
    assert run.status == RunStatus.FAILED and "could not be read" in run.error
    assert groq.models == []


def test_failed_control_read_still_records_the_failed_step(co) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.execute(text("REVOKE SELECT (mode) ON platform_ai_control FROM opsmind_app"))
    try:
        run, step, groq = _run_one_agent(co)
    finally:
        with get_platform_session_factory()() as db, db.begin():
            db.execute(text("GRANT SELECT (mode) ON platform_ai_control TO opsmind_app"))
    assert run.status == RunStatus.FAILED and "could not be read" in run.error
    assert step.error and groq.models == []


def test_platform_off_error_is_not_retryable() -> None:
    assert AIDisabledByPlatformError("x").retryable is False


# ---------------------------------------------------------------- AI mode: API


def _set(sa_env, mode: str, **extra):
    return _post(sa_env, "/ai-control", {"mode": mode, "reason": "Provider incident", **extra})


def _settings(**kw):
    return patch.multiple(get_settings(), **kw)


def test_set_mode_is_persisted_and_audited(sa_env) -> None:
    r = _set(sa_env, "gemini_first")
    assert r.status_code == 200, r.text
    got = _get(sa_env, "/ai-control").json()
    assert (got["mode"], got["reason"]) == ("gemini_first", "Provider incident")
    log = _logs(_AI_LOG, "gemini_first")[-1]
    assert log.outcome == "succeeded"
    assert log.details["previous_mode"] == "default" and log.details["reason"] == "Provider incident"


def test_same_mode_is_409_and_logged(sa_env) -> None:
    assert _set(sa_env, "default").status_code == 409
    assert _logs(_AI_LOG, "default")[-1].outcome == "failed"


@pytest.mark.parametrize("phrase", [None, "", "disable ai", "DISABLE"])
def test_all_off_needs_the_exact_phrase(sa_env, phrase) -> None:
    assert _set(sa_env, "all_off", confirmation_phrase=phrase).status_code == 422
    assert _get(sa_env, "/ai-control").json()["mode"] == "default"
    assert _logs(_AI_LOG, "all_off")[-1].outcome == "failed"


def test_all_off_and_back(sa_env) -> None:
    assert _set(sa_env, "all_off", confirmation_phrase="DISABLE AI").status_code == 200
    assert _set(sa_env, "default").status_code == 200


def test_only_mode_needs_a_configured_key(sa_env) -> None:
    with _settings(groq_api_key="", gemini_api_key="k"):
        assert _set(sa_env, "groq_only").status_code == 409
        assert _set(sa_env, "gemini_only").status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "openai_only", "reason": "abc"},
        {"mode": "groq_first"},
        {"mode": "groq_first", "reason": "  "},
        {"mode": "groq_first", "reason": "abc", "extra": 1},
    ],
)
def test_invalid_ai_control_bodies_are_422(sa_env, body) -> None:
    assert _post(sa_env, "/ai-control", body).status_code == 422


def test_set_mode_repairs_a_missing_row(sa_env) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.execute(delete(PlatformAiControl))
    assert _get(sa_env, "/ai-control").status_code == 503
    assert _set(sa_env, "default").status_code == 200
    assert _get(sa_env, "/ai-control").status_code == 200


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT reason FROM platform_ai_control",
        "UPDATE platform_ai_control SET mode = 'all_off'",
        "DELETE FROM platform_ai_control",
        "SELECT id FROM storage_cleanup_jobs",
        "INSERT INTO storage_cleanup_jobs DEFAULT VALUES",
    ],
)
def test_app_role_may_only_read_the_mode(co, sql) -> None:
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=co["tid"])
        assert db.scalar(select(PlatformAiControl.mode)) == "default"
        with pytest.raises(ProgrammingError):
            db.execute(text(sql))


# ---------------------------------------------------------------- storage outbox

_BATCH = "app.services.storage_cleanup.delete_storage_batch"
_IMMEDIATE = "app.services.platform_companies.delete_storage_batch"
_NOTHING = {"deleted": 0, "failed": 0, "dead": 0}


def _jobs() -> list[StorageCleanupJob]:
    with get_platform_session_factory()() as db:
        return list(db.scalars(select(StorageCleanupJob).order_by(StorageCleanupJob.path)))


def _job(n: int = 1, **kw) -> uuid.UUID:
    tid = uuid.uuid4()
    with get_platform_session_factory()() as db, db.begin():
        for i in range(n):
            fields = {"next_attempt_at": datetime.now(UTC) - timedelta(seconds=1), **kw}
            db.add(StorageCleanupJob(former_tenant_id=tid, path=f"{tid}/f{i}", **fields))
    return tid


def _process() -> dict:
    return process_storage_cleanup(get_platform_engine())


def _due() -> None:
    with get_platform_session_factory()() as db, db.begin():
        for j in db.scalars(select(StorageCleanupJob)):
            j.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)


@pytest.fixture
def doomed(sa_env) -> dict:
    c = _seed_company(sa_env, name="Doomed", slug=f"doom-{uuid.uuid4().hex[:6]}")
    _soft_delete(_client(), sa_env, c)
    return c


def test_purge_leaves_no_job_when_the_immediate_delete_works(sa_env, doomed) -> None:
    with patch(_IMMEDIATE, return_value=None):
        r = _purge(_client(), sa_env, doomed)
    assert r.status_code == 200 and r.json()["storage_objects_deleted"] == 1
    assert _jobs() == []


def test_purge_keeps_the_job_when_storage_is_down_and_beat_finishes_it(sa_env, doomed) -> None:
    with patch(_IMMEDIATE, return_value="timeout"):
        r = _purge(_client(), sa_env, doomed)
    assert r.status_code == 200 and r.json()["storage_objects_failed"] == 1
    (job,) = _jobs()
    assert job.path == f"{doomed['tid']}/policy.pdf"
    with patch(_BATCH) as batch:
        assert _process() == _NOTHING  # not due yet
    batch.assert_not_called()
    _due()
    with patch(_BATCH, return_value=None) as batch:
        assert process_storage_cleanup_task.run()["deleted"] == 1
    batch.assert_called_once_with([job.path])
    assert _jobs() == []


def test_a_crash_right_after_the_purge_commit_does_not_lose_the_paths(sa_env, doomed) -> None:
    with patch("app.services.platform_companies.delete_storage_objects", side_effect=RuntimeError("crash")):
        try:
            _purge(_client(), sa_env, doomed)
        except RuntimeError:
            pass
    with get_platform_session_factory()() as db:
        assert db.get(Tenant, doomed["tid"]) is None
    assert [j.path for j in _jobs()] == [f"{doomed['tid']}/policy.pdf"]


def test_a_rolled_back_purge_leaves_no_job(sa_env, doomed) -> None:
    bad_order = (("no_such_table", "tenant_id"),)
    with patch("app.services.platform_companies.TENANT_SCOPED_DELETE_ORDER", bad_order):
        try:
            assert _purge(_client(), sa_env, doomed).status_code >= 500
        except ProgrammingError:
            pass
    assert _jobs() == []
    with get_platform_session_factory()() as db:
        assert db.get(Tenant, doomed["tid"]) is not None


def test_only_distinct_paths_inside_the_tenant_are_recorded() -> None:
    tid, other = uuid.uuid4(), uuid.uuid4()
    paths = [f"{tid}/a", f"/{tid}/a", f"{other}/b", f"{tid}/../{other}/c", f"{tid}x/d", ""]
    with get_platform_session_factory()() as db, db.begin():
        assert enqueue_storage_cleanup(db, tenant_id=tid, paths=paths) == 1
    assert [j.path for j in _jobs()] == [f"{tid}/a"]


def test_the_database_rejects_a_path_outside_the_tenant() -> None:
    with get_platform_session_factory()() as db, pytest.raises(IntegrityError):
        db.add(
            StorageCleanupJob(
                former_tenant_id=uuid.uuid4(),
                path=f"{uuid.uuid4()}/x",
                next_attempt_at=datetime.now(UTC),
            )
        )
        db.flush()


def test_failures_back_off_and_end_dead() -> None:
    _job()
    waits = []
    for n in range(1, MAX_ATTEMPTS + 1):
        before = datetime.now(UTC)
        with patch(_BATCH, return_value="http_500"):
            result = _process()
        (job,) = _jobs()
        assert (job.attempts, job.last_error) == (n, "http_500")
        assert job.status == ("dead" if n == MAX_ATTEMPTS else "pending")
        waits.append(job.next_attempt_at - before)
        _due()
    assert result["dead"] == 1
    assert waits[0] < timedelta(minutes=2) and waits[-1] > timedelta(hours=5)
    assert all(b > a - timedelta(seconds=30) for a, b in zip(waits, waits[1:], strict=False))
    with patch(_BATCH) as batch:
        _process()
    batch.assert_not_called()


def test_late_attempts_are_single_so_one_bad_path_cannot_sink_the_rest() -> None:
    tid = _job(3, attempts=3)
    with patch(_BATCH, side_effect=lambda p: "http_400" if f"{tid}/f1" in p else None):
        assert _process() == {"deleted": 2, "failed": 1, "dead": 0}
    assert [j.path for j in _jobs()] == [f"{tid}/f1"]


def test_tenants_are_never_mixed_in_one_call() -> None:
    a, b = _job(2), _job(2)
    with patch(_BATCH, return_value=None) as batch:
        _process()
    owners = sorted({p.split("/")[0] for p in c.args[0]} for c in batch.call_args_list)
    assert len(owners) == 2 and all(len(o) == 1 for o in owners)
    assert set().union(*owners) == {str(a), str(b)}


def test_a_second_worker_does_not_take_a_leased_job() -> None:
    _job()
    seen = []

    def slow(_paths):
        seen.append(_process())  # a second worker while the first is inside the HTTP call

    with patch(_BATCH, side_effect=slow):
        assert _process()["deleted"] == 1
    assert seen == [_NOTHING]


def test_a_worker_killed_mid_call_leaves_the_job_to_be_retried() -> None:
    _job()
    with patch(_BATCH, side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        _process()
    assert [j.status for j in _jobs()] == ["pending"]
    _due()
    with patch(_BATCH, return_value=None):
        assert _process()["deleted"] == 1


def test_error_categories_carry_no_response_text() -> None:
    def call(handler):
        with httpx.Client(transport=httpx.MockTransport(handler)) as c:
            return delete_storage_batch(["t/a"], http_client=c)

    def timeout(_req):
        raise httpx.ConnectTimeout("secret")

    with _settings(supabase_url="https://x.test", supabase_service_role_key="k"):
        assert call(lambda _r: httpx.Response(200)) is None
        assert call(lambda _r: httpx.Response(500, text="secret")) == "http_500"
        assert call(timeout) == "timeout"
    with _settings(supabase_url="", supabase_service_role_key=""):
        assert delete_storage_batch(["t/a"]) == "not_configured"


def test_list_filters_and_paginates_without_paths(sa_env) -> None:
    _job(3)
    _job(1, status="dead")
    r = _get(sa_env, "/storage-cleanup?status=pending&page_size=2").json()
    assert (r["total"], len(r["items"])) == (3, 2)
    assert set(r["items"][0]) == {
        "id",
        "former_tenant_id",
        "status",
        "attempts",
        "next_attempt_at",
        "last_error",
        "created_at",
    }
    assert _get(sa_env, "/storage-cleanup").json()["total"] == 4
    assert _get(sa_env, "/storage-cleanup?status=bogus").status_code == 422


def test_retry_revives_a_dead_job_only(sa_env) -> None:
    _job(status="dead", attempts=8, last_error="http_500")
    (job,) = _jobs()
    assert _post(sa_env, f"/storage-cleanup/{job.id}/retry").status_code == 200
    (job,) = _jobs()
    assert (job.status, job.attempts) == ("pending", 0)
    assert _post(sa_env, f"/storage-cleanup/{job.id}/retry").status_code == 409
    assert _post(sa_env, f"/storage-cleanup/{uuid.uuid4()}/retry").status_code == 404
    assert [x.outcome for x in _logs(_RETRY_LOG, job.id)] == ["succeeded", "failed"]
    with patch(_BATCH, return_value=None):
        assert _process()["deleted"] == 1
