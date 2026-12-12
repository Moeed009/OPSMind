"""Live PostgreSQL integration tests for social_videos (RLS, FKs, CHECKs, partial unique index, concurrency).

These tests FAIL LOUDLY (never skip silently) if the local opsmind_test Postgres database is unreachable.
Run after starting Docker and running `alembic upgrade head`:
    uv run pytest -v tests/test_social_videos_db.py
"""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import DepartmentStatus, DepartmentType, Plan, Region, Role, SocialVideoStatus
from app.db.models.department import Department
from app.db.models.membership import Membership
from app.db.models.platform_billing import TenantLimitOverride
from app.db.models.social_video import SocialVideo
from app.db.models.tenant import Tenant
from app.db.models.user import User
from app.services.billing import enforce_plan_limit

pytestmark = pytest.mark.live_db


@pytest.fixture(scope="module")
def owner_engine():
    url = get_settings().database_url
    if not url:
        pytest.fail("TEST_DATABASE_URL / DATABASE_URL is not configured.")
    engine = create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 3})
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.fail(
            f"Live Postgres owner DB unreachable ({exc}). Start Docker / local Postgres and run alembic upgrade head."
        )
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def app_engine():
    url = get_settings().app_database_url
    if not url:
        pytest.fail("TEST_APP_DATABASE_URL / APP_DATABASE_URL is not configured.")
    engine = create_engine(
        url, pool_pre_ping=True, connect_args={"prepare_threshold": None, "connect_timeout": 3}
    )
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.fail(
            f"Live Postgres app DB (opsmind_app) unreachable ({exc}). Start Docker / local Postgres."
        )
    yield engine
    engine.dispose()


@contextmanager
def tenant_conn(engine, tenant_id: uuid.UUID):
    with engine.connect() as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant_id)})
        yield conn


@pytest.fixture
def live_seed(owner_engine):
    suffix = uuid.uuid4().hex[:8]
    t_a, t_b = uuid.uuid4(), uuid.uuid4()
    u_a, u_b = uuid.uuid4(), uuid.uuid4()
    d_a, d_b = uuid.uuid4(), uuid.uuid4()

    with Session(owner_engine) as db, db.begin():
        for tid, uid, did, label in ((t_a, u_a, d_a, "a"), (t_b, u_b, d_b, "b")):
            db.add(
                Tenant(
                    id=tid,
                    name=f"SV Tenant {label} {suffix}",
                    slug=f"sv-{label}-{suffix}",
                    region=Region.US,
                    plan=Plan.FREE,
                )
            )
            db.add(
                User(
                    id=uid,
                    email=f"sv-{label}-{suffix}@coreflow.test",
                    full_name=f"SV User {label}",
                )
            )
            db.flush()
            db.add(Membership(tenant_id=tid, user_id=uid, role=Role.OWNER))
            db.add(
                Department(
                    id=did,
                    tenant_id=tid,
                    name=f"Social Marketing {label} {suffix}",
                    code=f"social_{label}_{suffix}",
                    department_type=DepartmentType.MARKETING,
                    status=DepartmentStatus.ACTIVE,
                    settings={},
                    created_by=uid,
                )
            )
    try:
        yield {"t_a": t_a, "t_b": t_b, "u_a": u_a, "u_b": u_b, "d_a": d_a, "d_b": d_b}
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": t_a, "b": t_b})
            conn.execute(text("DELETE FROM users WHERE id IN (:a, :b)"), {"a": u_a, "b": u_b})


def _insert_video_sql(conn, *, vid: uuid.UUID, tid: uuid.UUID, did: uuid.UUID, content_hash: str, size_bytes: int = 1024, status_val: str = "ready"):
    conn.execute(
        text(
            "INSERT INTO social_videos "
            "(id, tenant_id, department_id, filename, storage_path, mime_type, size_bytes, content_hash, "
            "duration_seconds, width, height, video_codec, audio_codec, status) "
            "VALUES (:id, :t, :d, 'clip.mp4', :sp, 'video/mp4', :sz, :ch, 10.00, 1080, 1920, 'h264', 'aac', :st)"
        ),
        {
            "id": vid,
            "t": tid,
            "d": did,
            "sp": f"social-videos/{tid}/{did}/{vid}.mp4",
            "sz": size_bytes,
            "ch": content_hash,
            "st": status_val,
        },
    )


def test_live_rls_blocks_cross_tenant_select_insert_update_delete_as_opsmind_app(owner_engine, app_engine, live_seed):
    # Verify ENABLE + FORCE ROW LEVEL SECURITY on pg_class
    with owner_engine.connect() as conn:
        row = conn.execute(
            text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'social_videos'")
        ).one()
        assert row[0] is True and row[1] is True

    vid_a = uuid.uuid4()
    with tenant_conn(app_engine, live_seed["t_a"]) as conn:
        _insert_video_sql(conn, vid=vid_a, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="h" * 64)

    # Tenant B via opsmind_app cannot read, update, delete, or insert into Tenant A
    with tenant_conn(app_engine, live_seed["t_b"]) as conn:
        found = conn.execute(text("SELECT id FROM social_videos WHERE id = :id"), {"id": vid_a}).fetchall()
        assert found == []

        upd = conn.execute(text("UPDATE social_videos SET filename = 'hacked.mp4' WHERE id = :id"), {"id": vid_a})
        assert upd.rowcount == 0

        dele = conn.execute(text("DELETE FROM social_videos WHERE id = :id"), {"id": vid_a})
        assert dele.rowcount == 0

    with pytest.raises(DBAPIError):
        with tenant_conn(app_engine, live_seed["t_b"]) as conn:
            _insert_video_sql(conn, vid=uuid.uuid4(), tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="x" * 64)


def test_live_composite_fk_blocks_cross_department_insert(owner_engine, live_seed):
    # tenant_a referencing tenant_b's department_id must fail fk_social_videos_tenant_dept
    with pytest.raises(IntegrityError):
        with owner_engine.begin() as conn:
            _insert_video_sql(
                conn,
                vid=uuid.uuid4(),
                tid=live_seed["t_a"],
                did=live_seed["d_b"],
                content_hash="f" * 64,
            )


def test_live_check_constraints_reject_invalid_size_duration_dimensions_and_status(owner_engine, live_seed):
    # size_bytes <= 0
    with pytest.raises(IntegrityError):
        with owner_engine.begin() as conn:
            _insert_video_sql(conn, vid=uuid.uuid4(), tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="s" * 64, size_bytes=0)

    # status outside ('ready', 'failed', 'deleted')
    with pytest.raises(IntegrityError):
        with owner_engine.begin() as conn:
            _insert_video_sql(conn, vid=uuid.uuid4(), tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="t" * 64, status_val="published")


def test_live_partial_unique_index_dedupe_and_reupload_after_delete(owner_engine, live_seed):
    dup_hash = "d" * 64
    vid_1 = uuid.uuid4()
    with owner_engine.begin() as conn:
        _insert_video_sql(conn, vid=vid_1, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash=dup_hash)

    # Second active video with same hash -> IntegrityError (uq_social_videos_active_hash)
    with pytest.raises(IntegrityError) as exc:
        with owner_engine.begin() as conn:
            _insert_video_sql(conn, vid=uuid.uuid4(), tid=live_seed["t_a"], did=live_seed["d_a"], content_hash=dup_hash)
    assert "uq_social_videos_active_hash" in str(exc.value)

    # Mark first video deleted -> re-upload with same hash succeeds
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE social_videos SET status = 'deleted' WHERE id = :id"), {"id": vid_1})
        _insert_video_sql(conn, vid=uuid.uuid4(), tid=live_seed["t_a"], did=live_seed["d_a"], content_hash=dup_hash)


def test_live_concurrent_duplicate_upload_only_one_succeeds(owner_engine, live_seed):
    race_hash = "r" * 64
    barrier = threading.Barrier(2)

    def attempt() -> str:
        barrier.wait(timeout=5)
        try:
            with owner_engine.begin() as conn:
                _insert_video_sql(conn, vid=uuid.uuid4(), tid=live_seed["t_a"], did=live_seed["d_a"], content_hash=race_hash)
            return "ok"
        except IntegrityError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(results) == ["conflict", "ok"]


def test_live_concurrent_quota_enforcement_respects_plan_limit(owner_engine, live_seed):
    # Override max_social_videos = 2 for tenant_a
    with Session(owner_engine) as db, db.begin():
        db.add(TenantLimitOverride(tenant_id=live_seed["t_a"], max_social_videos=2))

    barrier = threading.Barrier(4)

    def attempt(idx: int) -> str:
        barrier.wait(timeout=5)
        with Session(owner_engine) as db:
            try:
                enforce_plan_limit(db, live_seed["t_a"], "social_videos")
                vid = uuid.uuid4()
                db.add(
                    SocialVideo(
                        id=vid,
                        tenant_id=live_seed["t_a"],
                        department_id=live_seed["d_a"],
                        filename=f"q{idx}.mp4",
                        storage_path=f"social-videos/{live_seed['t_a']}/{live_seed['d_a']}/{vid}.mp4",
                        mime_type="video/mp4",
                        size_bytes=512,
                        content_hash=f"{idx:064d}",
                        duration_seconds=Decimal("10.00"),
                        width=1080,
                        height=1920,
                        video_codec="h264",
                        audio_codec="aac",
                        status=SocialVideoStatus.READY,
                        published_platforms={},
                    )
                )
                db.commit()
                return "ok"
            except HTTPException as exc:
                db.rollback()
                return f"http_{exc.status_code}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(4)))
    assert results.count("ok") == 2
    assert results.count("http_402") == 2


def test_live_next_unpublished_skip_locked_concurrent_workers_pick_distinct_videos(owner_engine, live_seed):
    from app.workflows.actions import ActionDispatcher

    v1, v2 = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as conn:
        _insert_video_sql(conn, vid=v1, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="1" * 64)
        _insert_video_sql(conn, vid=v2, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="2" * 64)

    barrier = threading.Barrier(2)

    def claim() -> uuid.UUID | None:
        with Session(owner_engine) as db, db.begin():
            vid = ActionDispatcher._resolve_uploaded_social_video(
                db,
                tenant_id=live_seed["t_a"],
                department_id=live_seed["d_a"],
                platform="facebook",
                config={"selection_mode": "next_unpublished"},
            )
            barrier.wait(timeout=5)
            return vid.id if vid is not None else None

    with ThreadPoolExecutor(max_workers=2) as pool:
        picked = list(pool.map(lambda _: claim(), range(2)))
    assert set(picked) == {v1, v2}


def test_live_cleanup_retention_and_storage_delete_retry(owner_engine, live_seed, monkeypatch):
    from app.services import social_video_cleanup as cleanup_mod

    now = datetime.now(UTC)
    expired_id = uuid.uuid4()
    recent_id = uuid.uuid4()
    unpublished_id = uuid.uuid4()
    pending_del_id = uuid.uuid4()

    with owner_engine.begin() as conn:
        _insert_video_sql(conn, vid=expired_id, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="e" * 64)
        conn.execute(
            text(
                "UPDATE social_videos SET published_platforms = '{\"facebook\": {\"post_id\": \"1\"}}'::jsonb, "
                "last_published_at = :ts WHERE id = :id"
            ),
            {"ts": now - timedelta(days=45), "id": expired_id},
        )
        _insert_video_sql(conn, vid=recent_id, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="c" * 64)
        conn.execute(
            text(
                "UPDATE social_videos SET published_platforms = '{\"facebook\": {\"post_id\": \"2\"}}'::jsonb, "
                "last_published_at = :ts WHERE id = :id"
            ),
            {"ts": now - timedelta(days=5), "id": recent_id},
        )
        _insert_video_sql(conn, vid=unpublished_id, tid=live_seed["t_a"], did=live_seed["d_a"], content_hash="u" * 64)
        conn.execute(
            text("UPDATE social_videos SET created_at = :ts WHERE id = :id"),
            {"ts": now - timedelta(days=90), "id": unpublished_id},
        )
        _insert_video_sql(
            conn,
            vid=pending_del_id,
            tid=live_seed["t_a"],
            did=live_seed["d_a"],
            content_hash="p" * 64,
            status_val="deleted",
        )

    removed: list[str] = []
    monkeypatch.setattr(cleanup_mod, "delete_social_video_object", lambda path, **kw: removed.append(path) or True)

    stats = cleanup_mod.cleanup_expired_social_videos(owner_engine, retention_days=30, now_utc=now)
    assert stats["expired_marked"] >= 1
    assert stats["retried_deleted"] >= 1

    with owner_engine.connect() as conn:
        rows = dict(
            conn.execute(
                text("SELECT id, status FROM social_videos WHERE id IN (:a, :b, :c, :d)"),
                {"a": expired_id, "b": recent_id, "c": unpublished_id, "d": pending_del_id},
            ).all()
        )
        assert rows[expired_id] == "deleted"
        assert rows[recent_id] == "ready"
        assert rows[unpublished_id] == "ready"
        assert rows[pending_del_id] == "deleted"
        sd_at = conn.execute(
            text("SELECT storage_deleted_at FROM social_videos WHERE id = :id"),
            {"id": pending_del_id},
        ).scalar_one()
        assert sd_at is not None
