"""Super Admin Enhancement E1 (A1-A7) TDD test suite."""
from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import ProgrammingError

from app.core.config import Settings, get_settings
from app.core.rate_limit import FixedWindowRateLimiter, auth_rate_limiter
from app.core.superadmin_security import encode_superadmin_access_token, encode_superadmin_refresh_token
from app.db.enums import (
    DepartmentStatus,
    DepartmentType,
    DocumentSource,
    DocumentStatus,
    Plan,
    Region,
    RunStatus,
    TenantStatus,
    TriggerSource,
    WorkflowVersionStatus,
)
from app.db.models import (
    Department,
    DocChunk,
    Document,
    PlatformSecurityLog,
    Run,
    Tenant,
    User,
    Workflow,
    WorkflowVersion,
)
from app.db.platform_session import get_platform_session_factory
from app.main import create_app
from app.services.supabase_auth import SupabaseAuthError
from app.workflows.dept_executor import WorkflowEngine, execute_department_run
from app.workflows.tasks import reembed_missing_chunks_task
from scripts.provision_superadmin import provision_superadmin


@pytest.fixture
def e1_env():
    auth_rate_limiter.reset_memory()
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    sa_id = uuid.uuid4()
    sa_uid = uuid.uuid4()
    sa_email = f"sa-e1-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    sa_sid = uuid.uuid4()
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(
            text(
                "INSERT INTO platform_admins (id, supabase_user_id, email, full_name, singleton_key) "
                "VALUES (:id, :uid, :email, 'E1 Root', true)"
            ),
            {"id": sa_id, "uid": sa_uid, "email": sa_email},
        )
        conn.execute(
            text(
                "INSERT INTO platform_admin_sessions (sid, admin_id, current_jti_hash, mfa, expires_at) "
                "VALUES (:sid, :aid, :jh, false, now() + interval '12 hours')"
            ),
            {"sid": sa_sid, "aid": sa_id, "jh": "0" * 64},
        )
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    sa_tok, _ = encode_superadmin_access_token(
        admin_id=sa_id, supabase_user_id=sa_uid, email=sa_email, sid=sa_sid, settings=get_settings()
    )
    created_tenants: list[uuid.UUID] = []
    created_users: list[uuid.UUID] = []
    yield {
        "engine": eng,
        "sa_id": sa_id,
        "sa_uid": sa_uid,
        "sa_email": sa_email,
        "headers": {"Authorization": f"Bearer {sa_tok}", "X-Requested-With": "XMLHttpRequest"},
        "tenants": created_tenants,
        "users": created_users,
    }
    with eng.begin() as conn:
        if created_tenants:
            conn.execute(text("DELETE FROM tenants WHERE id = ANY(:ids)"), {"ids": created_tenants})
        if created_users:
            conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": created_users})
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    eng.dispose()
    auth_rate_limiter.reset_memory()


# ---------------------------------------------------------------------------
# A1: platform_admins blocks email UPDATE and TRUNCATE at DB level
# ---------------------------------------------------------------------------


def test_a1_platform_admins_blocks_email_update_and_truncate(e1_env) -> None:
    eng = e1_env["engine"]
    with pytest.raises(ProgrammingError):
        with eng.begin() as conn:
            conn.execute(
                text("UPDATE platform_admins SET email = 'hijacked@evil.io' WHERE id = :id"),
                {"id": e1_env["sa_id"]},
            )
    with pytest.raises(ProgrammingError):
        with eng.begin() as conn:
            conn.execute(text("TRUNCATE TABLE platform_admins CASCADE"))


# ---------------------------------------------------------------------------
# A2: /superadmin/auth/refresh rejections & 503 + provision_superadmin failures logged
# ---------------------------------------------------------------------------


def test_a2_refresh_rejections_and_503_write_platform_security_logs(e1_env) -> None:
    settings = get_settings()
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})

    # 1. Missing refresh cookie -> 401 + logged
    r_missing = client.post("/superadmin/auth/refresh")
    assert r_missing.status_code == 401

    # 2. Invalid refresh cookie -> 401 + logged
    client.cookies.set(settings.superadmin_refresh_cookie_name, "not-a-valid-jwt")
    r_bad = client.post("/superadmin/auth/refresh")
    assert r_bad.status_code == 401

    # 3. Valid refresh cookie but Supabase 503 outage -> 503 + logged
    from app.core.superadmin_security import hash_jti

    rt_sid = uuid.uuid4()
    rt_jti = uuid.uuid4().hex
    with e1_env["engine"].begin() as conn:
        conn.execute(
            text(
                "INSERT INTO platform_admin_sessions (sid, admin_id, current_jti_hash, mfa, expires_at) "
                "VALUES (:sid, :aid, :jh, false, now() + interval '12 hours')"
            ),
            {"sid": rt_sid, "aid": e1_env["sa_id"], "jh": hash_jti(rt_jti)},
        )
    rt, _ = encode_superadmin_refresh_token(
        admin_id=e1_env["sa_id"],
        supabase_user_id=e1_env["sa_uid"],
        email=e1_env["sa_email"],
        sid=rt_sid,
        jti=rt_jti,
        settings=settings,
    )
    client.cookies.set(settings.superadmin_refresh_cookie_name, rt)
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        mock_supa.return_value.get_admin_user.side_effect = SupabaseAuthError(503, "Down")
        r_503 = client.post("/superadmin/auth/refresh")
    assert r_503.status_code == 503

    with get_platform_session_factory()() as db:
        rows = db.scalars(
            select(PlatformSecurityLog)
            .where(PlatformSecurityLog.action == "superadmin.refresh_rejected")
            .order_by(PlatformSecurityLog.created_at.desc())
            .limit(10)
        ).all()
        reasons = {str((row.details or {}).get("reason")) for row in rows}
    assert "missing_refresh_cookie" in reasons
    assert "invalid_or_expired_token" in reasons
    assert "auth_provider_unavailable_503" in reasons


def test_a2_provision_superadmin_logs_tenant_conflict_without_secrets(e1_env) -> None:
    eng = e1_env["engine"]
    # Clear existing platform_admin so we hit the tenant-users conflict branch
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))

    conflict_email = f"tenant-conflict-{uuid.uuid4().hex[:6]}@acme.io"
    uid = uuid.uuid4()
    secret_pw = "SuperSecretProvisionPass!999"
    with get_platform_session_factory()() as db, db.begin():
        db.add(User(id=uid, email=conflict_email, full_name="Tenant User", is_active=True))
    e1_env["users"].append(uid)

    cfg = Settings(
        database_url=get_settings().database_url,
        app_database_url=get_settings().app_database_url,
        superadmin_email=conflict_email,
        superadmin_password=secret_pw,
        superadmin_jwt_secret=get_settings().superadmin_jwt_secret,
    )
    with pytest.raises(RuntimeError, match="already exists in tenant"):
        provision_superadmin(settings=cfg, auth_service=MagicMock())

    with get_platform_session_factory()() as db:
        log = db.scalar(
            select(PlatformSecurityLog)
            .where(
                PlatformSecurityLog.action == "superadmin.provision_failed",
                PlatformSecurityLog.actor_email == conflict_email,
            )
            .order_by(PlatformSecurityLog.created_at.desc())
        )
    assert log is not None
    assert log.outcome == "failed"
    assert (log.details or {}).get("reason") == "email_exists_in_tenant_users"
    assert secret_pw not in str(log.details)


# ---------------------------------------------------------------------------
# A3: Rate-limit /superadmin/auth/refresh
# ---------------------------------------------------------------------------


def test_a3_superadmin_refresh_is_rate_limited_and_logged(e1_env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPERADMIN_REFRESH_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
        assert client.post("/superadmin/auth/refresh").status_code == 401
        assert client.post("/superadmin/auth/refresh").status_code == 401
        r3 = client.post("/superadmin/auth/refresh")
        assert r3.status_code == 429

        with get_platform_session_factory()() as db:
            rl = db.scalar(
                select(PlatformSecurityLog)
                .where(
                    PlatformSecurityLog.action == "superadmin.refresh_rejected",
                    PlatformSecurityLog.outcome == "rate_limited",
                )
                .order_by(PlatformSecurityLog.created_at.desc())
            )
        assert rl is not None
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# A4: Anti-lockout login rate limiting (IP+email composite + separate per-IP)
# ---------------------------------------------------------------------------


def test_a4_attacker_ip_cannot_lock_out_real_admin_ip(e1_env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPERADMIN_LOGIN_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        attacker_ip = "203.0.113.10"
        admin_ip = "198.51.100.20"

        with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
            mock_supa.return_value.login.side_effect = SupabaseAuthError(400, "Invalid login")
            with (
                patch("app.core.rate_limit.get_client_ip", return_value=attacker_ip),
                patch("app.api.superadmin.auth.get_client_ip", return_value=attacker_ip),
            ):
                assert client.post("/superadmin/auth/login", json={"email": e1_env["sa_email"], "password": "bad"}).status_code == 401
                assert client.post("/superadmin/auth/login", json={"email": e1_env["sa_email"], "password": "bad"}).status_code == 401
                # 3rd attempt from attacker IP for sa_email is rate-limited
                assert client.post("/superadmin/auth/login", json={"email": e1_env["sa_email"], "password": "bad"}).status_code == 429

            # Real admin from a different IP with the SAME email is NOT locked out!
            mock_supa.return_value.login.side_effect = None
            mock_supa.is_user_banned.return_value = False
            mock_supa.return_value.login.return_value = {
                "user": {"id": str(e1_env["sa_uid"]), "email": e1_env["sa_email"]},
                "access_token": "at",
                "refresh_token": "rt",
            }
            with (
                patch("app.core.rate_limit.get_client_ip", return_value=admin_ip),
                patch("app.api.superadmin.auth.get_client_ip", return_value=admin_ip),
            ):
                r_admin = client.post(
                    "/superadmin/auth/login",
                    json={"email": e1_env["sa_email"], "password": "correct-password"},
                )
            assert r_admin.status_code == 200
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# A5: Security Logs target_id filter & partial outcome
# ---------------------------------------------------------------------------


def test_a5_security_logs_filters_by_target_id_and_partial_outcome(e1_env) -> None:
    target_a = str(uuid.uuid4())
    target_b = str(uuid.uuid4())
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            PlatformSecurityLog(
                action="superadmin.company_purge_storage_cleanup",
                outcome="partial",
                actor_admin_id=e1_env["sa_id"],
                actor_email=e1_env["sa_email"],
                target_type="company",
                target_id=target_a,
                details={"objects_deleted": 2, "objects_failed": 1},
            )
        )
        db.add(
            PlatformSecurityLog(
                action="superadmin.company_purge_storage_cleanup",
                outcome="partial",
                actor_admin_id=e1_env["sa_id"],
                actor_email=e1_env["sa_email"],
                target_type="company",
                target_id=target_b,
                details={"objects_deleted": 1, "objects_failed": 1},
            )
        )

    client = TestClient(create_app())
    r_partial = client.get(
        f"/superadmin/security-logs?outcome=partial&target_id={target_a}",
        headers=e1_env["headers"],
    )
    assert r_partial.status_code == 200
    items = r_partial.json()["items"]
    assert len(items) == 1
    assert items[0]["target_id"] == target_a
    assert items[0]["outcome"] == "partial"


# ---------------------------------------------------------------------------
# A6: Fail-closed tenant gate in reembed_missing_chunks_task, execute_department_run, WorkflowEngine.start_run
# ---------------------------------------------------------------------------


def test_a6_reembed_missing_chunks_skips_inactive_tenants(e1_env) -> None:
    tid_active = uuid.uuid4()
    tid_susp = uuid.uuid4()
    e1_env["tenants"].extend([tid_active, tid_susp])
    with get_platform_session_factory()() as db, db.begin():
        db.add(Tenant(id=tid_active, name="Active Embed", slug=f"ae-{tid_active.hex[:6]}", region=Region.US, plan=Plan.FREE, status=TenantStatus.ACTIVE))
        db.add(Tenant(id=tid_susp, name="Susp Embed", slug=f"se-{tid_susp.hex[:6]}", region=Region.US, plan=Plan.FREE, status=TenantStatus.SUSPENDED))
        db.flush()
        d1 = Document(id=uuid.uuid4(), tenant_id=tid_active, source=DocumentSource.UPLOAD, title="ActiveDoc", size_bytes=10, status=DocumentStatus.READY)
        d2 = Document(id=uuid.uuid4(), tenant_id=tid_susp, source=DocumentSource.UPLOAD, title="SuspDoc", size_bytes=10, status=DocumentStatus.READY)
        db.add_all([d1, d2])
        db.flush()
        c1 = DocChunk(id=uuid.uuid4(), tenant_id=tid_active, document_id=d1.id, chunk_index=0, content="active-chunk-text", token_count=3, embedding=None)
        c2 = DocChunk(id=uuid.uuid4(), tenant_id=tid_susp, document_id=d2.id, chunk_index=0, content="suspended-chunk-text", token_count=3, embedding=None)
        db.add_all([c1, c2])
        c1_id, c2_id = c1.id, c2.id

    fake_vec = [0.1] * 384
    with patch("app.services.embeddings.GeminiEmbeddingService") as mock_emb_cls:
        mock_emb = mock_emb_cls.return_value
        mock_emb.is_configured.return_value = True
        mock_emb.model = "gemini-embedding-001"
        mock_emb.embed_batch.side_effect = lambda texts, **_: [fake_vec for _ in texts]
        reembed_missing_chunks_task.run(batch_size=100)

    with get_platform_session_factory()() as db:
        r1 = db.get(DocChunk, c1_id)
        r2 = db.get(DocChunk, c2_id)
        assert r1.embedding is not None
        assert r2.embedding is None


def test_a6_inline_executors_fail_closed_for_inactive_tenant(e1_env) -> None:
    tid = uuid.uuid4()
    did = uuid.uuid4()
    wf_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    run_id = uuid.uuid4()
    e1_env["tenants"].append(tid)

    with get_platform_session_factory()() as db, db.begin():
        db.add(Tenant(id=tid, name="Susp Exec", slug=f"sx-{tid.hex[:6]}", region=Region.US, plan=Plan.FREE, status=TenantStatus.SUSPENDED))
        db.flush()
        db.add(Department(id=did, tenant_id=tid, name="Support", code=f"sup-{tid.hex[:5]}", department_type=DepartmentType.SUPPORT, status=DepartmentStatus.ACTIVE))
        db.flush()
        db.add(Workflow(id=wf_id, tenant_id=tid, department_id=did, name="WF Susp"))
        db.flush()
        db.add(
            WorkflowVersion(
                id=ver_id,
                tenant_id=tid,
                workflow_id=wf_id,
                version_number=1,
                status=WorkflowVersionStatus.PUBLISHED,
                definition={"trigger": {"type": "manual"}, "nodes": [{"id": "n1", "type": "trigger"}], "edges": []},
            )
        )
        db.flush()
        db.add(
            Run(
                id=run_id,
                tenant_id=tid,
                department_id=did,
                workflow_id=wf_id,
                workflow_version_id=ver_id,
                trigger_source=TriggerSource.MANUAL,
                status=RunStatus.QUEUED,
                trace_id=uuid.uuid4().hex,
                input={},
            )
        )

    with get_platform_session_factory()() as db, db.begin():
        out_run = execute_department_run(db, run_id)
        assert out_run.status == RunStatus.CANCELLED

    with get_platform_session_factory()() as db, db.begin():
        with pytest.raises(ValueError, match="not active"):
            WorkflowEngine.start_run(db, tid, wf_id, {})


# ---------------------------------------------------------------------------
# A7: Production fail-closed rate limiter (503) when Redis unavailable
# ---------------------------------------------------------------------------


def test_a7_superadmin_auth_fails_closed_503_in_production_when_redis_down(
    e1_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken_redis = MagicMock()
    broken_redis.incr.side_effect = ConnectionError("Redis unreachable")
    prod_limiter = FixedWindowRateLimiter(redis_client=broken_redis)

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("OAUTH_STATE_SECRET", "prod-oauth-state-secret-32-bytes!!")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("CORS_ORIGINS", "https://app.opsmind.io")
    monkeypatch.setenv("FRONTEND_URL", "https://app.opsmind.io")
    get_settings.cache_clear()
    try:
        with patch("app.core.rate_limit.auth_rate_limiter", prod_limiter):
            client = TestClient(create_app())
            r_login = client.post("/superadmin/auth/login", json={"email": e1_env["sa_email"], "password": "x"})
            r_refresh = client.post("/superadmin/auth/refresh", headers={"X-Requested-With": "XMLHttpRequest"})
        assert r_login.status_code == 503
        assert r_refresh.status_code == 503
    finally:
        get_settings.cache_clear()
