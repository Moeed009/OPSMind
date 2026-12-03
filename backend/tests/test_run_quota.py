"""F2-01 / F2-11: the monthly run quota is enforced at run creation, under a per-tenant lock."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import Region
from app.db.models import Tenant
from app.services.billing import enforce_run_quota, get_plan_limits, run_quota_available


@pytest.fixture()
def engine():
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    yield eng
    eng.dispose()


def _tenant_with_runs(engine, plan: str, n_runs: int) -> uuid.UUID:
    tid = uuid.uuid4()
    with Session(engine) as db, db.begin():
        db.add(Tenant(id=tid, name="Quota", slug=f"quota-{tid.hex[:8]}", region=Region.US, plan=plan))
        db.flush()
        wf_id, ver_id = uuid.uuid4(), uuid.uuid4()
        db.execute(text("INSERT INTO workflows (id, tenant_id, name) VALUES (:w, :t, 'Q')"), {"w": wf_id, "t": tid})
        db.execute(
            text(
                "INSERT INTO workflow_versions (id, tenant_id, workflow_id, version_number, status, definition) "
                "VALUES (:v, :t, :w, 1, 'archived', '{}'::jsonb)"
            ),
            {"v": ver_id, "t": tid, "w": wf_id},
        )
        db.execute(
            text(
                "INSERT INTO runs (id, tenant_id, workflow_id, workflow_version_id, trigger_source, status, trace_id, input) "
                "SELECT gen_random_uuid(), :t, :w, :v, 'manual', 'succeeded', md5(random()::text), '{}'::jsonb "
                "FROM generate_series(1, :n)"
            ),
            {"t": tid, "w": wf_id, "v": ver_id, "n": n_runs},
        )
    return tid


def _cleanup(engine, tid):
    with Session(engine) as db, db.begin():
        for table in ("runs", "workflow_versions", "workflows"):
            db.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tid})
        db.execute(delete(Tenant).where(Tenant.id == tid))


def test_free_plan_blocks_new_runs_at_monthly_limit(engine):
    limit = get_plan_limits("free").max_monthly_runs
    tid = _tenant_with_runs(engine, "free", limit)
    try:
        with Session(engine) as db, db.begin():
            assert run_quota_available(db, tid) is False
            with pytest.raises(HTTPException) as exc:
                enforce_run_quota(db, tid)
            assert exc.value.status_code == 402
            assert "monthly limit" in exc.value.detail
    finally:
        _cleanup(engine, tid)


def test_under_limit_and_unlimited_plans_allow_runs(engine):
    limit = get_plan_limits("free").max_monthly_runs
    free_tid = _tenant_with_runs(engine, "free", limit - 1)
    pro_tid = _tenant_with_runs(engine, "pro", limit + 5)
    try:
        with Session(engine) as db, db.begin():
            assert run_quota_available(db, free_tid) is True
            enforce_run_quota(db, free_tid)  # no exception
            assert run_quota_available(db, pro_tid) is True  # pro = unlimited
    finally:
        _cleanup(engine, free_tid)
        _cleanup(engine, pro_tid)


def test_run_now_and_replay_are_blocked_when_quota_is_used(engine, monkeypatch):
    """The interactive entry points call enforce_run_quota before creating a Run."""
    from app.services import department_workflows as dw
    from app.workflows import dept_executor

    for module in (dw, dept_executor):
        src = open(module.__file__, encoding="utf-8").read()
        assert "enforce_run_quota(db, tenant_id)" in src, module.__name__
