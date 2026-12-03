"""Super Admin E3a: heartbeat, platform alerts engine and alerts API."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import ProgrammingError

from app.db.enums import ConnectionStatus, Plan, RunStatus, TenantStatus
from app.db.models import (
    Connection,
    PlatformAiControl,
    PlatformAlert,
    PlatformHeartbeat,
    PlatformSecurityLog,
    Run,
    RunStep,
    StorageCleanupJob,
    Tenant,
)
from app.db.platform_session import get_platform_engine, get_platform_session_factory
from app.db.rls import set_rls_context
from app.db.session import get_session_factory
from app.services import platform_alerts as alerts
from app.workflows.tasks import platform_monitor_task
from tests.test_superadmin_ops import _logs
from tests.test_superadmin_phase2 import _add_run, _client, _purge, _seed_company, _soft_delete, sa_env  # noqa: F401

# ruff: noqa: F811

_REDIS = "app.api.health.get_redis_client"
_ACK_LOG = "superadmin.alert_acknowledged"


def _ago(**kw) -> datetime:
    return datetime.now(UTC) - timedelta(**kw)


@contextmanager
def _redis(*, up: bool = True, depth: int = 0):
    client = MagicMock()
    client.llen.return_value = depth
    if not up:
        client.llen.side_effect = ConnectionError("redis://user:secret-leak-sentinel@h")
    with patch(_REDIS, return_value=client):
        yield


@pytest.fixture(autouse=True)
def _clean(sa_env):
    def reset() -> None:
        with get_platform_session_factory()() as db, db.begin():
            # The test DB is shared: neutralize what other tests left behind.
            db.execute(delete(PlatformAlert))
            db.execute(delete(PlatformHeartbeat))
            db.execute(delete(StorageCleanupJob))
            db.execute(
                update(Run)
                .where(Run.status.in_([RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.RETRYING]))
                .values(status=RunStatus.CANCELLED, finished_at=_ago(days=1))
            )
            db.execute(update(Run).where(Run.finished_at.is_not(None)).values(finished_at=_ago(days=1)))
            db.execute(
                update(Connection)
                .where(Connection.status.in_([ConnectionStatus.ERROR, ConnectionStatus.DEGRADED]))
                .values(updated_at=datetime.now(UTC))
            )
            db.execute(update(PlatformAiControl).values(mode="default"))

    reset()
    yield
    reset()


@pytest.fixture
def co(sa_env) -> dict:
    c = _seed_company(sa_env, name="Alert Co", slug=f"al-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)
    _set(Run, c["run_ok_id"], finished_at=_ago(days=1))
    _set(Run, c["run_fail_id"], finished_at=_ago(days=1))
    _set(Connection, c["conn_id"], status=ConnectionStatus.HEALTHY)
    return c


def _set(model, pk, **values) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.execute(update(model).where(model.id == pk).values(**values))


def _add(*rows) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.add_all(rows)


def _beat(at: datetime | None = None) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.merge(PlatformHeartbeat(name="beat", beat_at=at or datetime.now(UTC)))


def _evaluate() -> dict:
    with _redis():
        return alerts.evaluate_alerts(get_platform_engine())


def _rows(kind: str) -> list[PlatformAlert]:
    with get_platform_session_factory()() as db:
        return list(
            db.scalars(
                select(PlatformAlert).where(PlatformAlert.kind == kind).order_by(PlatformAlert.first_seen_at)
            )
        )


def _active(kind: str) -> list[PlatformAlert]:
    return [a for a in _rows(kind) if a.status != "resolved"]


def _one(kind: str) -> PlatformAlert:
    (a,) = _active(kind)
    return a


def _log(action: str, at: datetime | None = None, n: int = 1) -> None:
    _add(
        *[
            PlatformSecurityLog(
                action=action, outcome="failed", details={}, created_at=at or datetime.now(UTC)
            )
            for _ in range(n)
        ]
    )


def _clear_logs(*actions: str) -> None:
    # Append-only table: age the rows through a session that bypasses the guard, if there is one.
    with get_platform_session_factory()() as db, db.begin():
        db.execute(text("SET LOCAL session_replication_role = replica"))
        db.execute(delete(PlatformSecurityLog).where(PlatformSecurityLog.action.in_(actions)))


# ---------------------------------------------------------------- infrastructure


def test_monitor_task_writes_the_heartbeat_and_evaluates(sa_env) -> None:
    with _redis():
        platform_monitor_task.run()
    with get_platform_session_factory()() as db:
        assert db.get(PlatformHeartbeat, "beat").beat_at > _ago(seconds=60)
    assert _active("beat_down") == [] and _active("worker_down") == []


@pytest.mark.parametrize(
    ("depth", "kind", "other"), [(0, "beat_down", "worker_down"), (3, "worker_down", "beat_down")]
)
def test_stale_heartbeat_is_classified_by_the_queue(depth, kind, other) -> None:
    _beat(_ago(minutes=6))
    with _redis(depth=depth):
        alerts.evaluate_alerts(get_platform_engine())
    assert _one(kind).severity == "critical"
    assert _active(other) == []


def test_missing_heartbeat_counts_as_down_and_a_recent_one_resolves_it() -> None:
    _evaluate()
    assert _one("beat_down")
    _beat(_ago(minutes=4))
    _evaluate()
    assert _active("beat_down") == []
    assert _rows("beat_down")[0].resolved_at is not None


def test_redis_down_is_its_own_alert_and_leaves_unknown_ones_alone() -> None:
    _evaluate()
    beat_before = _one("beat_down").id
    with _redis(up=False):
        alerts.evaluate_alerts(get_platform_engine())
    redis_alert = _one("redis_down")
    assert redis_alert.severity == "critical"
    assert "secret-leak-sentinel" not in str(redis_alert.details)
    assert _one("beat_down").id == beat_before
    _evaluate()
    assert _active("redis_down") == []


@pytest.mark.parametrize(("depth", "expected"), [(200, 0), (201, 1)])
def test_queue_backlog_threshold(depth, expected) -> None:
    _beat()
    with _redis(depth=depth):
        alerts.evaluate_alerts(get_platform_engine())
    assert len(_active("queue_backlog")) == expected


# ---------------------------------------------------------------- runs


def _run_row(co: dict, status: RunStatus, minutes: int, **kw) -> uuid.UUID:
    run_id = _add_run(co, status=status, **kw)
    _set(Run, run_id, updated_at=_ago(minutes=minutes))
    return run_id


def test_stuck_queued_runs_make_one_alert_per_company(co) -> None:
    ids = {str(_run_row(co, RunStatus.QUEUED, 16)) for _ in range(2)}
    _run_row(co, RunStatus.QUEUED, 14)
    _evaluate()
    a = _one("run_queued_stuck")
    assert a.subject_tenant_id == co["tid"] and a.severity == "warning"
    assert a.details["count"] == 2 and set(a.details["run_ids"]) == ids


def test_run_ids_in_details_are_capped(co) -> None:
    for _ in range(7):
        _run_row(co, RunStatus.QUEUED, 30)
    _evaluate()
    a = _one("run_queued_stuck")
    assert a.details["count"] == 7 and len(a.details["run_ids"]) == 5


def test_waiting_runs_and_inactive_companies_are_not_stuck(co) -> None:
    for st in (RunStatus.WAITING_APPROVAL, RunStatus.WAITING_TIMER, RunStatus.WAITING_HUMAN, RunStatus.NEEDS_REVIEW):
        _run_row(co, st, 600)
    _evaluate()
    assert _active("run_queued_stuck") == [] and _active("run_running_stuck") == []
    _run_row(co, RunStatus.QUEUED, 600)
    _run_row(co, RunStatus.RUNNING, 600)
    _set(Tenant, co["tid"], status=TenantStatus.SUSPENDED)
    _evaluate()
    assert _active("run_queued_stuck") == [] and _active("run_running_stuck") == []


def test_running_run_is_stuck_only_without_recent_step_activity(co) -> None:
    run_id = _run_row(co, RunStatus.RUNNING, 60)
    step_id = uuid.uuid4()
    _add(RunStep(id=step_id, tenant_id=co["tid"], run_id=run_id, node_id="a1", step_index=1, step_type="agent"))
    _evaluate()
    assert _active("run_running_stuck") == []  # long, but working
    _set(RunStep, step_id, updated_at=_ago(minutes=21))
    _evaluate()
    assert _one("run_running_stuck").details["run_ids"] == [str(run_id)]
    _set(Run, run_id, status=RunStatus.CANCELLED)
    _evaluate()
    assert _active("run_running_stuck") == []


@pytest.mark.parametrize(
    ("failed", "ok", "expected"), [(10, 10, 1), (9, 10, 0), (9, 11, 0), (20, 0, 1)]
)
def test_failure_spike_needs_volume_and_rate(co, failed, ok, expected) -> None:
    for status, n in ((RunStatus.FAILED, failed), (RunStatus.SUCCEEDED, ok)):
        for _ in range(n):
            _add_run(co, status=status, finished_at=_ago(minutes=5))
    _evaluate()
    assert len(_active("failure_spike")) == expected


# ---------------------------------------------------------------- other conditions


def test_failing_connector_needs_an_hour(co) -> None:
    _set(Connection, co["conn_id"], status=ConnectionStatus.ERROR, last_error="secret-leak-sentinel", updated_at=_ago(minutes=59))
    _evaluate()
    assert [a for a in _active("connector_failing") if a.subject_tenant_id == co["tid"]] == []
    _set(Connection, co["conn_id"], updated_at=_ago(minutes=61))
    _evaluate()
    (a,) = [a for a in _active("connector_failing") if a.subject_tenant_id == co["tid"]]
    assert a.details["connection_ids"] == [str(co["conn_id"])]
    assert "secret-leak-sentinel" not in str(a.details)


def test_dead_storage_jobs_alert(sa_env) -> None:
    tid = uuid.uuid4()
    _add(
        StorageCleanupJob(former_tenant_id=tid, path=f"{tid}/secret-name", status="pending", next_attempt_at=_ago()),
    )
    _evaluate()
    assert _active("storage_cleanup_dead") == []
    with get_platform_session_factory()() as db, db.begin():
        db.execute(update(StorageCleanupJob).values(status="dead"))
    _evaluate()
    assert _one("storage_cleanup_dead").details == {"count": 1}


def test_ai_override_alerts_after_a_day(sa_env) -> None:
    with get_platform_session_factory()() as db, db.begin():
        db.execute(update(PlatformAiControl).values(mode="groq_only", updated_at=_ago(hours=23)))
    _evaluate()
    assert _active("ai_override_active") == []
    with get_platform_session_factory()() as db, db.begin():
        db.execute(update(PlatformAiControl).values(updated_at=_ago(hours=25)))
    _evaluate()
    assert _one("ai_override_active").details == {"mode": "groq_only"}


def test_login_attack_counts_failed_logins_and_mfa(sa_env) -> None:
    _clear_logs("superadmin.login_failed", "superadmin.mfa_verify_failed")
    _log("superadmin.login_failed", n=5)
    _log("superadmin.mfa_verify_failed", n=4)
    _log("superadmin.login_failed", _ago(minutes=16), n=5)
    _evaluate()
    assert _active("login_attack") == []
    _log("superadmin.login_failed")
    _evaluate()
    assert _one("login_attack").details == {"count": 10}
    _clear_logs("superadmin.login_failed", "superadmin.mfa_verify_failed")


def test_refresh_reuse_alert(sa_env) -> None:
    _clear_logs("superadmin.refresh_reuse_detected")
    _evaluate()
    assert _active("refresh_reuse") == []
    _log("superadmin.refresh_reuse_detected", _ago(hours=2))
    _evaluate()
    assert _one("refresh_reuse").severity == "critical"
    _clear_logs("superadmin.refresh_reuse_detected")


# ---------------------------------------------------------------- engine


def test_repeat_updates_one_row_and_reopening_makes_a_new_one(co) -> None:
    run_id = _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    first = _one("run_queued_stuck")
    _evaluate()
    again = _one("run_queued_stuck")
    assert again.id == first.id and again.last_seen_at > first.last_seen_at
    assert again.first_seen_at == first.first_seen_at
    _set(Run, run_id, status=RunStatus.SUCCEEDED, finished_at=_ago(days=1))
    _evaluate()
    assert _active("run_queued_stuck") == []
    _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    assert _one("run_queued_stuck").id != first.id


def test_concurrent_workers_create_one_alert(co) -> None:
    _run_row(co, RunStatus.QUEUED, 20)
    with _redis(), ThreadPoolExecutor(3) as pool:
        futures = [pool.submit(alerts.evaluate_alerts, get_platform_engine()) for _ in range(3)]
        for f in futures:
            f.result()
    assert len(_rows("run_queued_stuck")) == 1


def test_one_failing_check_neither_stops_nor_resolves_anything(co) -> None:
    run_id = _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    _set(Run, run_id, status=RunStatus.CANCELLED)

    def boom(_db, _now):
        raise RuntimeError("secret-leak-sentinel")

    checks = tuple(boom if c.__name__ == "_check_stuck_runs" else c for c in alerts.CHECKS)
    with patch.object(alerts, "CHECKS", checks):
        result = _evaluate()
    assert result["errors"] == 1
    assert _one("run_queued_stuck")  # unknown is not "fine"
    assert _one("beat_down")  # the other checks ran


def test_evaluation_failure_does_not_break_the_monitor_heartbeat(sa_env) -> None:
    with patch("app.services.platform_alerts.evaluate_alerts", side_effect=RuntimeError("x")):
        with pytest.raises(RuntimeError):
            platform_monitor_task.run()
    with get_platform_session_factory()() as db:
        assert db.get(PlatformHeartbeat, "beat") is not None


def test_old_resolved_alerts_are_deleted(sa_env) -> None:
    def row(status, resolved):
        return PlatformAlert(
            kind="queue_backlog", dedupe_key=uuid.uuid4().hex, severity="warning", status=status,
            first_seen_at=_ago(days=200), last_seen_at=_ago(days=200), resolved_at=resolved,
        )

    old, recent = row("resolved", _ago(days=91)), row("resolved", _ago(days=89))
    _add(old, recent)
    old_id, recent_id = old.id, recent.id
    _evaluate()
    ids = {a.id for a in _rows("queue_backlog")}
    assert old_id not in ids and recent_id in ids


def test_purging_a_company_deletes_its_alerts(sa_env, co) -> None:
    _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    assert _one("run_queued_stuck")
    _soft_delete(_client(), sa_env, co)
    with patch("app.services.platform_companies.delete_storage_batch", return_value=None):
        assert _purge(_client(), sa_env, co).status_code == 200
    assert _rows("run_queued_stuck") == []


@pytest.mark.parametrize("table", ["platform_alerts", "platform_heartbeats"])
def test_app_role_has_no_access(co, table) -> None:
    with get_session_factory()() as db:
        set_rls_context(db, tenant_id=co["tid"])
        with pytest.raises(ProgrammingError):
            db.execute(text(f"SELECT 1 FROM {table}"))


# ---------------------------------------------------------------- API


def _get(sa_env, path: str):
    return _client().get(f"/superadmin/alerts{path}", headers=sa_env["headers"])


def _ack(sa_env, alert_id, body=None):
    return _client().post(
        f"/superadmin/alerts/{alert_id}/acknowledge",
        json={"reason": "On it"} if body is None else body,
        headers=sa_env["headers"],
    )


def test_list_shows_active_by_default_with_filters_and_whitelisted_fields(sa_env, co) -> None:
    _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    r = _get(sa_env, "?kind=run_queued_stuck").json()
    assert r["total"] == 1
    assert set(r["items"][0]) == {
        "id", "kind", "severity", "status", "tenant_id", "tenant_name", "details",
        "first_seen_at", "last_seen_at", "resolved_at", "acknowledged_at",
    }
    assert r["items"][0]["tenant_name"] == "Alert Co"
    assert _get(sa_env, "?severity=critical&kind=run_queued_stuck").json()["total"] == 0
    with get_platform_session_factory()() as db, db.begin():
        db.execute(update(PlatformAlert).values(status="resolved", resolved_at=datetime.now(UTC)))
    assert _get(sa_env, "").json()["total"] == 0
    assert _get(sa_env, "?status=resolved&kind=run_queued_stuck").json()["total"] == 1
    assert _get(sa_env, "?status=bogus").status_code == 422
    assert _get(sa_env, "?page_size=101").status_code == 422


def test_acknowledge_is_audited_and_survives_re_evaluation(sa_env, co) -> None:
    _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    a = _one("run_queued_stuck")
    assert _ack(sa_env, a.id).status_code == 200
    _evaluate()
    again = _one("run_queued_stuck")
    assert again.id == a.id and again.status == "acknowledged" and again.acknowledged_at
    assert _ack(sa_env, a.id).status_code == 409
    assert _ack(sa_env, uuid.uuid4()).status_code == 404
    logs = _logs(_ACK_LOG, a.id)
    assert [x.outcome for x in logs] == ["succeeded", "failed"]
    assert logs[0].details["reason"] == "On it"


@pytest.mark.parametrize("body", [{}, {"reason": "ab"}, {"reason": "fine", "x": 1}])
def test_acknowledge_body_is_validated(sa_env, body) -> None:
    assert _ack(sa_env, uuid.uuid4(), body).status_code == 422


def test_summary_detects_a_dead_beat_without_celery(sa_env) -> None:
    _beat(_ago(minutes=10))
    with _redis(depth=0):
        body = _get(sa_env, "/summary").json()
    assert body["critical"] >= 1 and "beat_down" in body["critical_kinds"]
    assert body["infra_checked"] is True
    _beat()
    with _redis(depth=0):
        body = _get(sa_env, "/summary").json()
    assert "beat_down" not in body["critical_kinds"]


def test_summary_counts_only_open_alerts(sa_env, co) -> None:
    _beat()
    _run_row(co, RunStatus.QUEUED, 20)
    _evaluate()
    with _redis():
        before = _get(sa_env, "/summary").json()
    assert before["warning"] >= 1
    _ack(sa_env, _one("run_queued_stuck").id)
    with _redis():
        after = _get(sa_env, "/summary").json()
    assert after["warning"] == before["warning"] - 1
    assert after["acknowledged"] == before["acknowledged"] + 1


def test_summary_still_answers_when_the_live_check_fails(sa_env) -> None:
    with patch("app.services.platform_alerts.evaluate_infra", side_effect=RuntimeError("x")):
        r = _get(sa_env, "/summary")
    assert r.status_code == 200 and r.json()["infra_checked"] is False


@pytest.mark.parametrize(
    ("depth", "age", "queue", "scheduler"),
    [(0, 1, "healthy", "healthy"), (500, 1, "degraded", "healthy"), (0, 30, "healthy", "unhealthy")],
)
def test_system_health_reports_queue_and_scheduler(sa_env, depth, age, queue, scheduler) -> None:
    _beat(_ago(minutes=age))
    client = MagicMock(ping=MagicMock(return_value=True), llen=MagicMock(return_value=depth))
    with (
        patch(_REDIS, return_value=client),
        patch("app.services.platform_monitoring.celery_app.control.ping", return_value=[{}]),
    ):
        body = _client().get("/superadmin/system-health", headers=sa_env["headers"]).json()
    probes = {p["name"]: p for p in body["probes"]}
    assert probes["task_queue"]["status"] == queue and str(depth) in probes["task_queue"]["detail"]
    assert probes["scheduler"]["status"] == scheduler
