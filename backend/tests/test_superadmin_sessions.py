"""Super Admin Enhancement E1c: Sessions list + refresh-token rotation + replay detection TDD suite."""
from __future__ import annotations

import hashlib
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import ProgrammingError

from app.api.superadmin_deps import _open_context
from app.core.config import get_settings
from app.core.rate_limit import auth_rate_limiter
from app.core.superadmin_security import decode_superadmin_token
from app.db.models import PlatformSecurityLog
from app.db.platform_session import get_platform_session_factory
from app.main import create_app
from scripts.reset_superadmin_mfa import reset_superadmin_mfa


@pytest.fixture
def sess_env():
    auth_rate_limiter.reset_memory()
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    sa_id = uuid.uuid4()
    sa_uid = uuid.uuid4()
    sa_email = f"sa-sess-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(
            text(
                "INSERT INTO platform_admins (id, supabase_user_id, email, full_name, singleton_key) "
                "VALUES (:id, :uid, :email, 'Session Root', true)"
            ),
            {"id": sa_id, "uid": sa_uid, "email": sa_email},
        )
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    yield {
        "engine": eng,
        "sa_id": sa_id,
        "sa_uid": sa_uid,
        "sa_email": sa_email,
    }
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    eng.dispose()
    auth_rate_limiter.reset_memory()


def _mock_supa(mock_supa: MagicMock, *, sa_uid: uuid.UUID, sa_email: str) -> None:
    mock_supa.is_user_banned.return_value = False
    mock_supa.return_value.get_admin_user.return_value = {"id": str(sa_uid)}
    mock_supa.return_value.login.return_value = {
        "user": {"id": str(sa_uid), "email": sa_email},
        "access_token": "supa-at",
        "refresh_token": "supa-rt",
    }


def _login_client(sess_env: dict, *, user_agent: str = "OpsMindTestAgent/1.0") -> TestClient:
    client = TestClient(
        create_app(),
        headers={"X-Requested-With": "XMLHttpRequest", "User-Agent": user_agent},
    )
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa(mock_supa, sa_uid=sess_env["sa_uid"], sa_email=sess_env["sa_email"])
        r = client.post(
            "/superadmin/auth/login",
            json={"email": sess_env["sa_email"], "password": "StrongPassword!123"},
        )
    assert r.status_code == 200, r.text
    return client


def test_login_creates_session_row_embeds_sid_jti_hashes_only_and_enforces_owner_grants(sess_env) -> None:
    long_ua = "Mozilla/5.0 " + ("X" * 400)
    client = _login_client(sess_env, user_agent=long_ua)
    settings = get_settings()

    at = client.cookies.get(settings.superadmin_access_cookie_name)
    rt = client.cookies.get(settings.superadmin_refresh_cookie_name)
    assert at and rt

    at_claims = jwt.decode(at, options={"verify_signature": False})
    rt_claims = jwt.decode(rt, options={"verify_signature": False})
    assert at_claims["sid"] == rt_claims["sid"]
    sid = uuid.UUID(at_claims["sid"])
    rt_jti = rt_claims["jti"]
    expected_hash = hashlib.sha256(rt_jti.encode("utf-8")).hexdigest()

    with sess_env["engine"].connect() as conn:
        row = conn.execute(
            text(
                "SELECT sid, admin_id, current_jti_hash, previous_jti_hash, user_agent, "
                "mfa, expires_at, revoked_at FROM platform_admin_sessions WHERE sid = :sid"
            ),
            {"sid": sid},
        ).mappings().one()
    assert row["admin_id"] == sess_env["sa_id"]
    assert row["current_jti_hash"] == expected_hash
    assert rt_jti not in row["current_jti_hash"]
    assert row["previous_jti_hash"] is None
    assert len(row["user_agent"]) <= 256
    assert row["mfa"] is False
    assert row["revoked_at"] is None

    # Owner-only grants: opsmind_app cannot read platform_admin_sessions
    app_eng = create_engine(settings.app_database_url, pool_pre_ping=True)
    try:
        with pytest.raises(ProgrammingError), app_eng.connect() as conn:
            conn.execute(text("SELECT * FROM platform_admin_sessions"))
    finally:
        app_eng.dispose()

    with get_platform_session_factory()() as db:
        log = db.scalar(
            select(PlatformSecurityLog)
            .where(PlatformSecurityLog.action == "superadmin.session_created")
            .order_by(PlatformSecurityLog.created_at.desc())
        )
    assert log is not None
    assert log.target_id == str(sid)


def test_every_request_validates_session_row_and_rejects_revoked_session(sess_env) -> None:
    client = _login_client(sess_env)
    settings = get_settings()
    at_claims = jwt.decode(
        client.cookies.get(settings.superadmin_access_cookie_name),
        options={"verify_signature": False},
    )
    sid = uuid.UUID(at_claims["sid"])

    assert client.get("/superadmin/overview").status_code == 200

    # Revoke the session directly -> access token must immediately fail with 401
    with sess_env["engine"].begin() as conn:
        conn.execute(
            text(
                "UPDATE platform_admin_sessions SET revoked_at = now(), "
                "revoked_reason = 'test_revoke' WHERE sid = :sid"
            ),
            {"sid": sid},
        )
    assert client.get("/superadmin/overview").status_code == 401


def test_refresh_rotates_jti_and_replay_outside_grace_revokes_whole_session(sess_env) -> None:
    client = _login_client(sess_env)
    settings = get_settings()
    rt_name = settings.superadmin_refresh_cookie_name
    rt_1 = client.cookies.get(rt_name)
    sid = uuid.UUID(jwt.decode(rt_1, options={"verify_signature": False})["sid"])

    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa(mock_supa, sa_uid=sess_env["sa_uid"], sa_email=sess_env["sa_email"])
        r_ref1 = client.post("/superadmin/auth/refresh")
    assert r_ref1.status_code == 200
    rt_2 = client.cookies.get(rt_name)
    assert rt_2 and rt_2 != rt_1

    # Move previous_rotated_at 10s into the past (outside the 5s grace window)
    with sess_env["engine"].begin() as conn:
        conn.execute(
            text(
                "UPDATE platform_admin_sessions "
                "SET previous_rotated_at = now() - interval '10 seconds' WHERE sid = :sid"
            ),
            {"sid": sid},
        )

    # Replay rt_1 -> 401, clears cookies, revokes whole session, logs refresh_reuse_detected
    client.cookies.set(rt_name, rt_1)
    r_replay = client.post("/superadmin/auth/refresh")
    assert r_replay.status_code == 401
    assert "set-cookie" in r_replay.headers

    with sess_env["engine"].connect() as conn:
        row = conn.execute(
            text("SELECT revoked_at, revoked_reason FROM platform_admin_sessions WHERE sid = :sid"),
            {"sid": sid},
        ).mappings().one()
    assert row["revoked_at"] is not None
    assert row["revoked_reason"] == "refresh_reuse_detected"

    with get_platform_session_factory()() as db:
        log = db.scalar(
            select(PlatformSecurityLog)
            .where(PlatformSecurityLog.action == "superadmin.refresh_reuse_detected")
            .order_by(PlatformSecurityLog.created_at.desc())
        )
    assert log is not None
    assert log.target_id == str(sid)

    # Even the legitimate rt_2 now fails because the entire session is revoked
    client.cookies.set(rt_name, rt_2)
    assert client.post("/superadmin/auth/refresh").status_code == 401


def test_refresh_replay_inside_grace_window_is_retryable_without_revoking(sess_env) -> None:
    client = _login_client(sess_env)
    settings = get_settings()
    rt_name = settings.superadmin_refresh_cookie_name
    at_name = settings.superadmin_access_cookie_name
    rt_1 = client.cookies.get(rt_name)
    sid = uuid.UUID(jwt.decode(rt_1, options={"verify_signature": False})["sid"])

    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa(mock_supa, sa_uid=sess_env["sa_uid"], sa_email=sess_env["sa_email"])
        r_ref1 = client.post("/superadmin/auth/refresh")
    assert r_ref1.status_code == 200
    rt_2 = client.cookies.get(rt_name)
    at_2 = client.cookies.get(at_name)

    # Immediately replay rt_1 (within 5s grace window) -> retryable 409, NO new cookies, NO revoke
    parallel = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    parallel.cookies.set(rt_name, rt_1)
    r_grace = parallel.post("/superadmin/auth/refresh")
    assert r_grace.status_code == 409
    assert "set-cookie" not in r_grace.headers
    assert r_grace.headers.get("retry-after") is not None

    with sess_env["engine"].connect() as conn:
        revoked = conn.execute(
            text("SELECT revoked_at FROM platform_admin_sessions WHERE sid = :sid"),
            {"sid": sid},
        ).scalar_one()
    assert revoked is None

    # Latest tokens still work cleanly
    client.cookies.set(at_name, at_2)
    client.cookies.set(rt_name, rt_2)
    assert client.get("/superadmin/overview").status_code == 200


def test_sessions_list_revoke_single_and_revoke_all(sess_env) -> None:
    c1 = _login_client(sess_env, user_agent="Browser-One/1.0")
    c2 = _login_client(sess_env, user_agent="Browser-Two/2.0")
    settings = get_settings()
    sid1 = jwt.decode(
        c1.cookies.get(settings.superadmin_access_cookie_name), options={"verify_signature": False}
    )["sid"]
    sid2 = jwt.decode(
        c2.cookies.get(settings.superadmin_access_cookie_name), options={"verify_signature": False}
    )["sid"]

    r_list = c2.get("/superadmin/auth/sessions?page=1&page_size=25")
    assert r_list.status_code == 200
    data = r_list.json()
    assert data["total"] == 2
    by_sid = {item["sid"]: item for item in data["items"]}
    assert by_sid[sid2]["is_current"] is True
    assert by_sid[sid1]["is_current"] is False
    assert "current_jti_hash" not in by_sid[sid1]
    assert "previous_jti_hash" not in by_sid[sid1]

    # Reason required (min 3 chars)
    assert c2.post(f"/superadmin/auth/sessions/{sid1}/revoke", json={"reason": "x"}).status_code == 422

    # Revoke c1 from c2
    r_rev = c2.post(
        f"/superadmin/auth/sessions/{sid1}/revoke",
        json={"reason": "Revoking unrecognized laptop"},
    )
    assert r_rev.status_code == 200
    assert r_rev.json()["revoked_at"] is not None
    assert c1.get("/superadmin/overview").status_code == 401
    assert c2.get("/superadmin/overview").status_code == 200

    # Create c3, then revoke-all keeping current (c2)
    c3 = _login_client(sess_env, user_agent="Browser-Three/3.0")
    r_all = c2.post(
        "/superadmin/auth/sessions/revoke-all",
        json={"reason": "Cleanup other sessions", "keep_current": True},
    )
    assert r_all.status_code == 200
    assert r_all.json()["revoked_count"] == 1
    assert c3.get("/superadmin/overview").status_code == 401
    assert c2.get("/superadmin/overview").status_code == 200

    # Revoke-all including current (keep_current=False)
    r_all2 = c2.post(
        "/superadmin/auth/sessions/revoke-all",
        json={"reason": "Emergency lock", "keep_current": False},
    )
    assert r_all2.status_code == 200
    assert r_all2.json()["revoked_count"] == 1
    assert c2.get("/superadmin/overview").status_code == 401


def test_logout_revokes_current_session_row_and_keeps_sessions_revoked_at(sess_env) -> None:
    client = _login_client(sess_env)
    settings = get_settings()
    sid = uuid.UUID(
        jwt.decode(
            client.cookies.get(settings.superadmin_access_cookie_name),
            options={"verify_signature": False},
        )["sid"]
    )
    assert client.post("/superadmin/auth/logout").status_code == 204
    with sess_env["engine"].connect() as conn:
        srow = conn.execute(
            text("SELECT revoked_at, revoked_reason FROM platform_admin_sessions WHERE sid = :sid"),
            {"sid": sid},
        ).mappings().one()
        revoked_at = conn.execute(
            text("SELECT sessions_revoked_at FROM platform_admins WHERE id = :id"),
            {"id": sess_env["sa_id"]},
        ).scalar_one()
    assert srow["revoked_at"] is not None
    assert srow["revoked_reason"] == "logout"
    assert revoked_at is not None


def test_enrollment_only_session_has_row_cannot_reach_other_routes_and_can_be_revoked(
    sess_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPERADMIN_REQUIRE_MFA", "true")
    get_settings.cache_clear()
    try:
        client = _login_client(sess_env, user_agent="EnrollAgent/1.0")
        settings = get_settings()
        at = client.cookies.get(settings.superadmin_access_cookie_name)
        sid = uuid.UUID(jwt.decode(at, options={"verify_signature": False})["sid"])

        # Enrollment-only session has a DB row
        with sess_env["engine"].connect() as conn:
            row = conn.execute(
                text("SELECT mfa, current_jti_hash, revoked_at FROM platform_admin_sessions WHERE sid = :sid"),
                {"sid": sid},
            ).mappings().one()
        assert row["mfa"] is False
        assert row["current_jti_hash"] is None
        assert row["revoked_at"] is None

        # Cannot reach /sessions or /overview
        assert client.get("/superadmin/auth/sessions").status_code == 403
        assert client.get("/superadmin/overview").status_code == 403
        assert client.get("/superadmin/auth/me").status_code == 200

        # Revoking the session invalidates even /me
        with sess_env["engine"].begin() as conn:
            conn.execute(
                text(
                    "UPDATE platform_admin_sessions SET revoked_at = now(), "
                    "revoked_reason = 'revoked_before_enroll' WHERE sid = :sid"
                ),
                {"sid": sid},
            )
        assert client.get("/superadmin/auth/me").status_code == 401
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# E1c review fixes
# ---------------------------------------------------------------------------


def _sid_of(client: TestClient) -> uuid.UUID:
    token = client.cookies.get(get_settings().superadmin_access_cookie_name)
    return uuid.UUID(jwt.decode(token, options={"verify_signature": False})["sid"])


def _refresh_client(token: str) -> TestClient:
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    client.cookies.set(get_settings().superadmin_refresh_cookie_name, token)
    return client


def _session_rows(sess_env) -> dict[uuid.UUID, dict]:
    with sess_env["engine"].connect() as conn:
        rows = conn.execute(
            text(
                "SELECT sid, revoked_at, revoked_reason, last_seen_at "
                "FROM platform_admin_sessions WHERE admin_id = :aid"
            ),
            {"aid": sess_env["sa_id"]},
        ).mappings()
        return {r["sid"]: dict(r) for r in rows}


def _set_last_seen(sess_env, sid: uuid.UUID, sql_value: str) -> None:
    with sess_env["engine"].begin() as conn:
        conn.execute(
            text(f"UPDATE platform_admin_sessions SET last_seen_at = {sql_value} WHERE sid = :sid"),
            {"sid": sid},
        )


def test_grace_window_starts_when_rotation_completes_not_when_request_arrives(
    sess_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider call slower than the grace window must not turn a parallel refresh into a replay."""
    monkeypatch.setattr("app.api.superadmin.auth._REFRESH_GRACE_WINDOW_SECONDS", 1)
    client = _login_client(sess_env)
    rt_1 = client.cookies.get(get_settings().superadmin_refresh_cookie_name)
    sid = _sid_of(client)

    def slow_user(*_args, **_kwargs):
        time.sleep(1.5)
        return {"id": str(sess_env["sa_uid"])}

    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa(mock_supa, sa_uid=sess_env["sa_uid"], sa_email=sess_env["sa_email"])
        mock_supa.return_value.get_admin_user.side_effect = slow_user
        assert client.post("/superadmin/auth/refresh").status_code == 200

    assert _refresh_client(rt_1).post("/superadmin/auth/refresh").status_code == 409
    assert _session_rows(sess_env)[sid]["revoked_at"] is None


def test_concurrent_refreshes_rotate_exactly_once(sess_env) -> None:
    client = _login_client(sess_env)
    rt_1 = client.cookies.get(get_settings().superadmin_refresh_cookie_name)
    sid = _sid_of(client)
    clients = [_refresh_client(rt_1) for _ in range(2)]
    barrier = threading.Barrier(2)

    def slow_user(*_args, **_kwargs):
        time.sleep(0.5)
        return {"id": str(sess_env["sa_uid"])}

    def refresh(c: TestClient) -> int:
        barrier.wait(timeout=10)
        return c.post("/superadmin/auth/refresh").status_code

    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa(mock_supa, sa_uid=sess_env["sa_uid"], sa_email=sess_env["sa_email"])
        mock_supa.return_value.get_admin_user.side_effect = slow_user
        with ThreadPoolExecutor(2) as pool:
            statuses = sorted(pool.map(refresh, clients))

    assert statuses == [200, 409]
    assert _session_rows(sess_env)[sid]["revoked_at"] is None


def test_request_does_not_hold_session_row_lock_while_running(sess_env) -> None:
    client = _login_client(sess_env)
    sid = _sid_of(client)
    token = client.cookies.get(get_settings().superadmin_access_cookie_name)
    claims = decode_superadmin_token(token, expected_type="access", settings=get_settings())
    _set_last_seen(sess_env, sid, "NULL")

    with _open_context(claims) as ctx:
        ctx.db.scalar(select(func.count(PlatformSecurityLog.id)))
        with sess_env["engine"].begin() as conn:
            conn.execute(
                text("SELECT 1 FROM platform_admin_sessions WHERE sid = :sid FOR UPDATE NOWAIT"),
                {"sid": sid},
            )
    assert _session_rows(sess_env)[sid]["last_seen_at"] is not None


def test_last_seen_is_throttled_and_survives_a_failing_request(sess_env) -> None:
    client = _login_client(sess_env)
    sid = _sid_of(client)

    _set_last_seen(sess_env, sid, "now() - interval '30 seconds'")
    before = _session_rows(sess_env)[sid]["last_seen_at"]
    assert client.get("/superadmin/overview").status_code == 200
    assert _session_rows(sess_env)[sid]["last_seen_at"] == before

    _set_last_seen(sess_env, sid, "now() - interval '5 minutes'")
    stale = _session_rows(sess_env)[sid]["last_seen_at"]
    assert client.get(f"/superadmin/companies/{uuid.uuid4()}").status_code == 404
    assert _session_rows(sess_env)[sid]["last_seen_at"] > stale


def test_request_is_not_blocked_by_a_refresh_holding_the_session_row(sess_env) -> None:
    client = _login_client(sess_env)
    sid = _sid_of(client)
    _set_last_seen(sess_env, sid, "NULL")
    with ThreadPoolExecutor(1) as pool:
        with sess_env["engine"].begin() as conn:
            conn.execute(
                text("SELECT 1 FROM platform_admin_sessions WHERE sid = :sid FOR UPDATE"), {"sid": sid}
            )
            future = pool.submit(client.get, "/superadmin/auth/me")
            # Leaving the block on timeout releases the lock, so a regression fails instead of hanging.
            assert future.result(timeout=10).status_code == 200


def test_revoking_unknown_session_returns_404_and_persists_failed_audit_row(sess_env) -> None:
    client = _login_client(sess_env)
    unknown = uuid.uuid4()
    r = client.post(
        f"/superadmin/auth/sessions/{unknown}/revoke", json={"reason": "Not my session"}
    )
    assert r.status_code == 404
    with get_platform_session_factory()() as db:
        log = db.scalar(
            select(PlatformSecurityLog).where(
                PlatformSecurityLog.action == "superadmin.session_revoked",
                PlatformSecurityLog.target_id == str(unknown),
            )
        )
    assert log is not None
    assert log.outcome == "failed"


def test_logout_marks_every_session_row_revoked(sess_env) -> None:
    c1 = _login_client(sess_env, user_agent="One/1.0")
    c2 = _login_client(sess_env, user_agent="Two/1.0")
    sid1, sid2 = _sid_of(c1), _sid_of(c2)
    assert c2.post("/superadmin/auth/logout").status_code == 204
    rows = _session_rows(sess_env)
    assert rows[sid2]["revoked_reason"] == "logout"
    assert rows[sid1]["revoked_at"] is not None
    assert rows[sid1]["revoked_reason"] == "logout_other_session"


def test_expired_sessions_are_not_counted_or_bulk_revoked(sess_env) -> None:
    current = _login_client(sess_env)
    active = _sid_of(_login_client(sess_env))
    expired = _sid_of(_login_client(sess_env))
    with sess_env["engine"].begin() as conn:
        conn.execute(
            text(
                "UPDATE platform_admin_sessions SET expires_at = now() - interval '1 minute' "
                "WHERE sid = :sid"
            ),
            {"sid": expired},
        )
    data = current.get("/superadmin/auth/sessions?page=1&page_size=1").json()
    assert data["total"] == 3
    assert data["other_active_count"] == 1  # counted across pages, not just the visible one
    items = current.get("/superadmin/auth/sessions").json()["items"]
    assert {i["sid"]: i["is_expired"] for i in items}[str(expired)] is True
    assert items[-1]["sid"] == str(expired)

    r = current.post("/superadmin/auth/sessions/revoke-all", json={"reason": "Cleanup others"})
    assert r.json()["revoked_count"] == 1
    rows = _session_rows(sess_env)
    assert rows[active]["revoked_at"] is not None
    assert rows[expired]["revoked_at"] is None


def test_breakglass_reset_marks_active_session_rows_revoked(sess_env) -> None:
    sid = _sid_of(_login_client(sess_env))
    reset_superadmin_mfa(confirm=True, reason="lost authenticator device")
    row = _session_rows(sess_env)[sid]
    assert row["revoked_at"] is not None
    assert row["revoked_reason"] == "mfa_breakglass_reset"
