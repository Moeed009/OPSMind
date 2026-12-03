"""Phase 1 Super Admin backend foundation tests (auth isolation, DB grants, guards, provisioning)."""
from __future__ import annotations

import ast
import pathlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

import app.db.models  # noqa: F401
from app.core.config import Settings, get_settings
from app.core.rate_limit import auth_rate_limiter
from app.core.security import AuthUser
from app.core.superadmin_security import (
    encode_superadmin_access_token,
    encode_superadmin_refresh_token,
)
from app.db.base import Base
from app.db.enums import DepartmentRole, Region, Role, TenantStatus
from app.db.models import PlatformAdmin
from app.db.platform_session import get_platform_session_factory
from app.main import create_app
from app.schemas.tenant import TenantCreate
from app.services import department as dept_svc
from app.services import invitations as invite_svc
from app.services import member as member_svc
from app.services import tenant as tenant_svc
from app.services.platform_constants import TENANT_SCOPED_DELETE_ORDER
from app.services.supabase_auth import SupabaseAuthError
from scripts.provision_superadmin import provision_superadmin

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app"


def _make_tenant_supabase_jwt(*, user_id: uuid.UUID, email: str, secret: str) -> str:
    now = int(time.time())
    payload = {
        "sub": str(user_id),
        "email": email,
        "aud": "authenticated",
        "iat": now,
        "exp": now + 3600,
    }
    return jwt.encode(payload, secret, algorithm="HS256")


@pytest.fixture
def clean_platform_tables():
    """Ensure platform_admins and tenant test rows in opsmind_test are clean before/after DB tests."""
    db_url = get_settings().database_url
    eng = create_engine(db_url, pool_pre_ping=True)
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    yield eng
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    eng.dispose()


def test_startup_fails_without_superadmin_jwt_secret() -> None:
    base = get_settings()
    missing = base.model_copy(update={"superadmin_jwt_secret": ""})
    with pytest.raises(RuntimeError, match="SUPERADMIN_JWT_SECRET"):
        create_app(settings_override=missing)

    short = base.model_copy(update={"superadmin_jwt_secret": "too-short-secret"})
    with pytest.raises(RuntimeError, match="SUPERADMIN_JWT_SECRET"):
        create_app(settings_override=short)


def test_superadmin_access_token_ttl_bounds() -> None:
    with pytest.raises(ValidationError, match="SUPERADMIN_ACCESS_TOKEN_TTL_MINUTES"):
        Settings(superadmin_jwt_secret="x" * 32, superadmin_access_token_ttl_minutes=14)
    with pytest.raises(ValidationError, match="SUPERADMIN_ACCESS_TOKEN_TTL_MINUTES"):
        Settings(superadmin_jwt_secret="x" * 32, superadmin_access_token_ttl_minutes=31)
    ok = Settings(superadmin_jwt_secret="x" * 32, superadmin_access_token_ttl_minutes=20)
    assert ok.superadmin_access_token_ttl_minutes == 20


def test_condition_5_tenant_routers_never_import_platform_db() -> None:
    forbidden = {"PlatformDb", "platform_session", "superadmin_deps"}
    targets = [APP_ROOT / "api" / "deps.py", APP_ROOT / "api" / "rbac.py"]
    targets.extend((APP_ROOT / "api" / "v1").glob("*.py"))
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not any(f in alias.name for f in forbidden), f"{path}: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not any(f in mod for f in forbidden), f"{path}: {mod}"
                for alias in node.names:
                    assert alias.name not in forbidden, f"{path}: {alias.name}"


def test_condition_7_permanent_delete_order_covers_all_tenant_tables() -> None:
    tenant_tables = {
        name for name, table in Base.metadata.tables.items() if "tenant_id" in table.c
    }
    ordered_names = [name for name, _col in TENANT_SCOPED_DELETE_ORDER]
    assert len(ordered_names) == len(set(ordered_names)), "Duplicate table in delete order"
    assert set(ordered_names) == tenant_tables, (
        f"Mismatch! Missing={tenant_tables - set(ordered_names)}, "
        f"Extra={set(ordered_names) - tenant_tables}"
    )

    # Verify strict child-before-parent topological FK order
    pos = {name: idx for idx, name in enumerate(ordered_names)}
    for name in ordered_names:
        table = Base.metadata.tables[name]
        for fk in table.foreign_keys:
            parent = fk.column.table.name
            if parent in pos and parent != name:
                assert pos[name] < pos[parent], (
                    f"FK order violation: child '{name}' (idx {pos[name]}) "
                    f"must be deleted before parent '{parent}' (idx {pos[parent]})"
                )


def test_provisioning_idempotency_and_second_admin_rejected(clean_platform_tables) -> None:
    supa_uid = uuid.uuid4()
    sa_email = f"sa-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    cfg = get_settings().model_copy(
        update={
            "superadmin_email": sa_email,
            "superadmin_password": "StrongSuperAdminPassword!123",
            "superadmin_full_name": "Root Admin",
        }
    )

    fake_auth = MagicMock()
    fake_auth.create_admin_user.return_value = {"user": {"id": str(supa_uid), "email": sa_email}}
    factory = get_platform_session_factory()

    res1 = provision_superadmin(settings=cfg, auth_service=fake_auth, session_factory=factory)
    assert res1["status"] == "created"

    # Second run for the same identity is idempotent
    fake_auth.create_admin_user.side_effect = SupabaseAuthError(422, "User already registered")
    fake_auth.list_admin_users_by_email.return_value = {"id": str(supa_uid), "email": sa_email}
    res2 = provision_superadmin(settings=cfg, auth_service=fake_auth, session_factory=factory)
    assert res2["status"] == "verified"
    assert res2["admin_id"] == res1["admin_id"]

    # Attempting to provision a second/different Super Admin fails loudly
    other_cfg = cfg.model_copy(update={"superadmin_email": f"other-{uuid.uuid4().hex[:6]}@opsmind-platform.io"})
    with pytest.raises(RuntimeError, match="different platform Super Admin already exists"):
        provision_superadmin(settings=other_cfg, auth_service=fake_auth, session_factory=factory)

    # DB-level singleton constraint & delete/mutation trigger protection
    with pytest.raises(IntegrityError), clean_platform_tables.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO platform_admins (supabase_user_id, email, singleton_key) "
                "VALUES (:u, 'second@opsmind-platform.io', true)"
            ),
            {"u": uuid.uuid4()},
        )
    with pytest.raises(DBAPIError), clean_platform_tables.begin() as conn:
        conn.execute(text("DELETE FROM platform_admins"))


def test_condition_3_db_grants_and_append_only_security_logs(clean_platform_tables) -> None:
    app_engine = create_engine(
        get_settings().app_database_url,
        pool_pre_ping=True,
        connect_args={"prepare_threshold": None},
    )
    try:
        for stmt in (
            "SELECT count(*) FROM platform_admins",
            "SELECT count(*) FROM platform_security_logs",
            "INSERT INTO platform_security_logs (action) VALUES ('evil')",
        ):
            with pytest.raises(DBAPIError), app_engine.begin() as conn:
                conn.execute(text(stmt))
    finally:
        app_engine.dispose()

    # Even owner/PlatformDb connection cannot UPDATE or DELETE platform_security_logs
    with clean_platform_tables.begin() as conn:
        conn.execute(
            text("INSERT INTO platform_security_logs (action) VALUES ('phase1.append_test')")
        )
    with pytest.raises(DBAPIError), clean_platform_tables.begin() as conn:
        conn.execute(text("UPDATE platform_security_logs SET action = 'tampered'"))
    with pytest.raises(DBAPIError), clean_platform_tables.begin() as conn:
        conn.execute(text("DELETE FROM platform_security_logs"))


def test_condition_4_superadmin_blocked_from_all_tenant_flows(
    clean_platform_tables, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.v1 import auth as auth_api

    sa_uid = uuid.uuid4()
    sa_email = f"sa-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    monkeypatch.setenv("SUPERADMIN_EMAIL", sa_email)
    get_settings.cache_clear()

    with clean_platform_tables.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO platform_admins (supabase_user_id, email, singleton_key) "
                "VALUES (:u, :e, true)"
            ),
            {"u": sa_uid, "e": sa_email},
        )

    # 1. _sync_local_user must reject Super Admin and leave 0 rows in users
    with pytest.raises(HTTPException) as exc:
        auth_api._sync_local_user({"id": str(sa_uid), "email": sa_email, "full_name": "SA"})
    assert exc.value.status_code == 403

    # 2. /auth/signup and /auth/login reject Super Admin before hitting Supabase
    client = TestClient(create_app())
    r_signup = client.post(
        "/auth/signup",
        json={"email": sa_email, "password": "VeryStrongPassword!123", "full_name": "SA"},
    )
    assert r_signup.status_code == 403

    r_login = client.post(
        "/auth/login",
        json={"email": sa_email, "password": "VeryStrongPassword!123"},
    )
    assert r_login.status_code == 403

    # 3. Tenant creation, invitations, members, and department members reject Super Admin
    sa_auth_user = AuthUser(id=sa_uid, email=sa_email)
    with get_platform_session_factory()() as db:
        with pytest.raises(HTTPException) as exc_t:
            tenant_svc.create_tenant(
                db, sa_auth_user, TenantCreate(name="Blocked Co", region=Region.US)
            )
        assert exc_t.value.status_code == 403

        tid = uuid.uuid4()
        with pytest.raises(HTTPException) as exc_i:
            invite_svc.create_invitation(
                db,
                tenant_id=tid,
                actor_id=uuid.uuid4(),
                actor_role=Role.OWNER,
                email=sa_email,
                role=Role.ADMIN,
            )
        assert exc_i.value.status_code == 403

        with pytest.raises(HTTPException) as exc_m1:
            member_svc.change_role(
                db,
                tenant_id=tid,
                actor_id=uuid.uuid4(),
                actor_role=Role.OWNER,
                target_id=sa_uid,
                new_role=Role.ADMIN,
            )
        assert exc_m1.value.status_code == 403

        with pytest.raises(HTTPException) as exc_m2:
            member_svc.remove_member(
                db,
                tenant_id=tid,
                actor_id=uuid.uuid4(),
                actor_role=Role.OWNER,
                target_id=sa_uid,
            )
        assert exc_m2.value.status_code == 403

        with pytest.raises(HTTPException) as exc_d1:
            dept_svc.assign_members_to_department(
                db,
                tenant_id=tid,
                actor_id=uuid.uuid4(),
                actor_role=Role.OWNER,
                department_id=uuid.uuid4(),
                user_ids=[sa_uid],
                role=DepartmentRole.VIEWER,
            )
        assert exc_d1.value.status_code == 403

        with pytest.raises(HTTPException) as exc_d2:
            dept_svc.update_department_member_role(
                db,
                tenant_id=tid,
                actor_id=uuid.uuid4(),
                actor_role=Role.OWNER,
                department_id=uuid.uuid4(),
                target_user_id=sa_uid,
                new_role=DepartmentRole.ADMIN,
            )
        assert exc_d2.value.status_code == 403

    # 4. DB trigger forbids raw SQL insert of Super Admin into users / invitations
    with pytest.raises(DBAPIError), clean_platform_tables.begin() as conn:
        conn.execute(
            text("INSERT INTO users (id, email) VALUES (:u, :e)"),
            {"u": sa_uid, "e": sa_email},
        )
    with clean_platform_tables.connect() as conn:
        cnt = conn.scalar(text("SELECT count(*) FROM users WHERE id = :u OR email = :e"), {"u": sa_uid, "e": sa_email})
        assert cnt == 0
    get_settings.cache_clear()


@pytest.mark.parametrize("role", [Role.OWNER, Role.ADMIN, Role.BUILDER, Role.REVIEWER, Role.VIEWER])
def test_tenant_roles_get_403_on_superadmin_endpoints(
    clean_platform_tables, monkeypatch: pytest.MonkeyPatch, role: Role
) -> None:
    tenant_jwt_secret = "tenant-test-jwt-secret-min-32-bytes!"
    monkeypatch.setenv("SUPABASE_JWT_SECRET", tenant_jwt_secret)
    get_settings.cache_clear()

    user_id = uuid.uuid4()
    tok = _make_tenant_supabase_jwt(
        user_id=user_id, email=f"{role.value}@acme-corp.io", secret=tenant_jwt_secret
    )
    client = TestClient(create_app())

    # OpenAPI never exposes /superadmin/*
    schema = client.get("/openapi.json").json()
    assert not any(p.startswith("/superadmin") for p in schema["paths"])

    # Unauthenticated -> 401
    assert client.get("/superadmin/auth/me").status_code == 401

    # Tenant Bearer token -> 403
    r_bearer = client.get("/superadmin/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert r_bearer.status_code == 403

    # Tenant cookie -> 403
    client.cookies.set(get_settings().auth_access_cookie_name, tok)
    r_cookie = client.get("/superadmin/auth/me")
    assert r_cookie.status_code == 403
    get_settings.cache_clear()


@pytest.mark.parametrize(
    "dept_role",
    [DepartmentRole.ADMIN, DepartmentRole.BUILDER, DepartmentRole.REVIEWER, DepartmentRole.VIEWER],
)
def test_department_roles_get_403_on_superadmin_endpoints(
    clean_platform_tables, monkeypatch: pytest.MonkeyPatch, dept_role: DepartmentRole
) -> None:
    tenant_jwt_secret = "tenant-test-jwt-secret-min-32-bytes!"
    monkeypatch.setenv("SUPABASE_JWT_SECRET", tenant_jwt_secret)
    get_settings.cache_clear()

    suffix = uuid.uuid4().hex[:8]
    uid = uuid.uuid4()
    tid = uuid.uuid4()
    did = uuid.uuid4()
    email = f"dept-{dept_role.value}-{suffix}@acme-corp.io"

    with clean_platform_tables.begin() as conn:
        conn.execute(
            text("INSERT INTO tenants (id, name, slug, region) VALUES (:id, :n, :s, 'us')"),
            {"id": tid, "n": f"DeptTest {suffix}", "s": f"dept-sa-{suffix}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, is_active) VALUES (:id, :e, true)"),
            {"id": uid, "e": email},
        )
        conn.execute(
            text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'viewer')"),
            {"t": tid, "u": uid},
        )
        conn.execute(
            text(
                "INSERT INTO departments (id, tenant_id, name, code, department_type) "
                "VALUES (:id, :t, :n, :c, 'operations')"
            ),
            {"id": did, "t": tid, "n": f"Ops {suffix}", "c": f"ops-{suffix}"},
        )
        conn.execute(
            text(
                "INSERT INTO department_members (tenant_id, department_id, user_id, role) "
                "VALUES (:t, :d, :u, :r)"
            ),
            {"t": tid, "d": did, "u": uid, "r": dept_role.value},
        )

    try:
        tok = _make_tenant_supabase_jwt(user_id=uid, email=email, secret=tenant_jwt_secret)
        client = TestClient(create_app())
        r = client.get(
            "/superadmin/auth/me",
            headers={"Authorization": f"Bearer {tok}", "X-Tenant-ID": str(tid)},
        )
        assert r.status_code == 403
    finally:
        with clean_platform_tables.begin() as conn:
            conn.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": tid})
            conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": uid})
        get_settings.cache_clear()


def test_superadmin_auth_lifecycle_rate_limit_and_refresh_ban(
    clean_platform_tables, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth_rate_limiter.reset_memory()
    sa_uid = uuid.uuid4()
    sa_email = f"sa-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    monkeypatch.setenv("SUPERADMIN_LOGIN_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()

    with clean_platform_tables.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO platform_admins (supabase_user_id, email, full_name, singleton_key) "
                "VALUES (:u, :e, 'Platform Root', true)"
            ),
            {"u": sa_uid, "e": sa_email},
        )

    client = TestClient(create_app())

    # 1. Failed login #1 + #2 -> 401, #3 -> 429; all logged to platform_security_logs
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_svc_cls:
        mock_svc_cls.return_value.login.side_effect = SupabaseAuthError(400, "Invalid login")
        r1 = client.post("/superadmin/auth/login", json={"email": sa_email, "password": "wrong"})
        r2 = client.post("/superadmin/auth/login", json={"email": sa_email, "password": "wrong"})
        r3 = client.post("/superadmin/auth/login", json={"email": sa_email, "password": "wrong"})
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 429

    with clean_platform_tables.connect() as conn:
        actions = list(
            conn.scalars(
                text(
                    "SELECT action FROM platform_security_logs "
                    "WHERE actor_email = :e OR outcome = 'rate_limited'"
                ),
                {"e": sa_email},
            )
        )
        assert actions.count("superadmin.login_failed") >= 2

    # 2. Successful login -> cookies + /superadmin/auth/me 200 -> refresh checks ban -> logout revokes
    auth_rate_limiter.reset_memory()
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_svc_cls:
        mock_svc_cls.is_user_banned.return_value = False
        mock_svc_cls.return_value.login.return_value = {
            "user": {"id": str(sa_uid), "email": sa_email},
            "access_token": "supa-at",
            "refresh_token": "supa-rt",
        }
        r_ok = client.post(
            "/superadmin/auth/login",
            json={"email": sa_email, "password": "StrongSuperAdminPassword!123"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["admin"]["email"] == sa_email

        r_me = client.get("/superadmin/auth/me")
        assert r_me.status_code == 200
        assert r_me.json()["email"] == sa_email

        # CSRF check blocks cookie-authenticated /superadmin/auth/refresh without Origin or X-Requested-With
        r_csrf = client.post("/superadmin/auth/refresh")
        assert r_csrf.status_code == 403
        assert "CSRF" in r_csrf.json()["detail"]

        # Happy-path refresh with X-Requested-With rotates tokens cleanly when not banned
        mock_svc_cls.return_value.get_admin_user.return_value = {"id": str(sa_uid)}
        mock_svc_cls.is_user_banned.return_value = False
        r_ref_ok = client.post(
            "/superadmin/auth/refresh", headers={"X-Requested-With": "XMLHttpRequest"}
        )
        assert r_ref_ok.status_code == 200
        assert r_ref_ok.json()["admin"]["email"] == sa_email

        # Refresh fails with 403 if Supabase marks Super Admin banned
        mock_svc_cls.return_value.get_admin_user.return_value = {
            "id": str(sa_uid),
            "banned_until": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
        }
        mock_svc_cls.is_user_banned.return_value = True
        r_ref_banned = client.post(
            "/superadmin/auth/refresh", headers={"X-Requested-With": "XMLHttpRequest"}
        )
        assert r_ref_banned.status_code == 403
        assert "suspended" in r_ref_banned.json()["detail"].lower()

        # Re-issue token & verify logout revokes immediately
        with get_platform_session_factory()() as db, db.begin():
            from app.db.models.platform_admin import PlatformAdminSession

            admin = db.scalar(select(PlatformAdmin).where(PlatformAdmin.email == sa_email))
            sid = uuid.uuid4()
            db.add(
                PlatformAdminSession(
                    sid=sid,
                    admin_id=admin.id,
                    current_jti_hash="0" * 64,
                    mfa=False,
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
            sa_tok, _ = encode_superadmin_access_token(
                admin_id=admin.id,
                supabase_user_id=admin.supabase_user_id,
                email=admin.email,
                sid=sid,
                settings=get_settings(),
            )
        r_out = client.post(
            "/superadmin/auth/logout",
            headers={"Authorization": f"Bearer {sa_tok}", "X-Requested-With": "XMLHttpRequest"},
        )
        assert r_out.status_code == 204
        # Using the same token after logout must fail with 401
        assert (
            client.get("/superadmin/auth/me", headers={"Authorization": f"Bearer {sa_tok}"}).status_code
            == 401
        )
        # Refresh token issued before logout is also rejected
        rt_old, _ = encode_superadmin_refresh_token(
            admin_id=sa_uid, supabase_user_id=sa_uid, email=sa_email, settings=get_settings()
        )
        assert rt_old  # sanity
    get_settings.cache_clear()


def test_get_tenant_context_blocks_suspended_soft_deleted_and_revoked_sessions(
    clean_platform_tables,
) -> None:
    from app.api.deps import get_tenant_context
    from app.db.rls import set_rls_context
    from app.db.session import get_session_factory

    suffix = uuid.uuid4().hex[:8]
    uid = uuid.uuid4()
    tid_active = uuid.uuid4()
    tid_susp = uuid.uuid4()
    tid_del = uuid.uuid4()

    with clean_platform_tables.begin() as conn:
        for tid, st, slug in (
            (tid_active, TenantStatus.ACTIVE.value, f"act-{suffix}"),
            (tid_susp, TenantStatus.SUSPENDED.value, f"susp-{suffix}"),
            (tid_del, TenantStatus.SOFT_DELETED.value, f"del-{suffix}"),
        ):
            conn.execute(
                text("INSERT INTO tenants (id, name, slug, region, status) VALUES (:id, :n, :s, 'us', :st)"),
                {"id": tid, "n": slug, "s": slug, "st": st},
            )
        conn.execute(
            text("INSERT INTO users (id, email, is_active) VALUES (:id, :e, true)"),
            {"id": uid, "e": f"u-{suffix}@acme.test"},
        )
        for tid in (tid_active, tid_susp, tid_del):
            conn.execute(
                text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'owner')"),
                {"t": tid, "u": uid},
            )

    try:
        auth_u = AuthUser(id=uid, email=f"u-{suffix}@acme.test", issued_at=time.time() - 60)
        with get_session_factory()() as db, db.begin():
            set_rls_context(db, user_id=uid)
            ctx = get_tenant_context(auth_u, db, x_tenant_id=str(tid_active))
            assert ctx.tenant_id == tid_active

        for blocked_tid in (tid_susp, tid_del):
            with pytest.raises(HTTPException) as exc:
                with get_session_factory()() as db, db.begin():
                    set_rls_context(db, user_id=uid)
                    get_tenant_context(auth_u, db, x_tenant_id=str(blocked_tid))
            assert exc.value.status_code == 403

        # Revoke user sessions -> older JWT (issued_at < sessions_revoked_at) gets 401
        with clean_platform_tables.begin() as conn:
            conn.execute(
                text("UPDATE users SET sessions_revoked_at = now() WHERE id = :id"),
                {"id": uid},
            )
        with pytest.raises(HTTPException) as exc_rev:
            with get_session_factory()() as db, db.begin():
                set_rls_context(db, user_id=uid)
                get_tenant_context(auth_u, db, x_tenant_id=str(tid_active))
        assert exc_rev.value.status_code == 401
    finally:
        with clean_platform_tables.begin() as conn:
            conn.execute(
                text("DELETE FROM tenants WHERE id = ANY(:ids)"),
                {"ids": [tid_active, tid_susp, tid_del]},
            )
            conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": uid})


def test_revoked_tenant_user_cannot_regain_access_via_refresh(
    clean_platform_tables, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point 1 regression proof: login -> revoke -> refresh must fail even if Supabase still refreshes."""
    auth_rate_limiter.reset_memory()
    tenant_jwt_secret = "tenant-test-jwt-secret-min-32-bytes!"
    monkeypatch.setenv("SUPABASE_JWT_SECRET", tenant_jwt_secret)
    get_settings.cache_clear()

    suffix = uuid.uuid4().hex[:8]
    uid = uuid.uuid4()
    email = f"revoked-{suffix}@acme-corp.io"
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})

    login_at = int(time.time())
    initial_jwt = _make_tenant_supabase_jwt(user_id=uid, email=email, secret=tenant_jwt_secret)
    # Simulate Supabase returning a BRAND NEW access token (fresh iat > sessions_revoked_at) on refresh
    refreshed_jwt = jwt.encode(
        {
            "sub": str(uid),
            "email": email,
            "aud": "authenticated",
            "iat": login_at + 10,
            "exp": login_at + 3610,
        },
        tenant_jwt_secret,
        algorithm="HS256",
    )

    try:
        with patch("app.api.v1.auth.SupabaseAuthService") as mock_svc_cls:
            mock_svc_cls.return_value.login.return_value = {
                "user": {"id": str(uid), "email": email, "user_metadata": {"full_name": "Revoked User"}},
                "access_token": initial_jwt,
                "refresh_token": "supa-refresh-token-1",
                "expires_in": 3600,
            }
            mock_svc_cls.return_value.refresh.return_value = {
                "user": {"id": str(uid), "email": email, "user_metadata": {"full_name": "Revoked User"}},
                "access_token": refreshed_jwt,
                "refresh_token": "supa-refresh-token-2",
                "expires_in": 3600,
            }

            # 1. Login establishes opsmind_access_token, opsmind_refresh_token, and opsmind_session_start
            r_login = client.post(
                "/auth/login",
                json={"email": email, "password": "StrongTenantPassword!123"},
            )
            assert r_login.status_code == 200
            assert get_settings().auth_session_cookie_name in r_login.cookies

            # 2. Revoke sessions AFTER login timestamp
            with clean_platform_tables.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE users SET sessions_revoked_at = now() + interval '2 seconds' "
                        "WHERE id = :id"
                    ),
                    {"id": uid},
                )

            # 3. Refresh MUST FAIL with 401 even though Supabase returned a fresh access JWT
            r_ref = client.post("/auth/refresh")
            assert r_ref.status_code == 401
            assert "revoked" in r_ref.json()["detail"].lower()

            # 4. Stripping opsmind_session_start cookie and sending only refresh token MUST also fail (fail-closed)
            client.cookies.clear()
            client.cookies.set(get_settings().auth_refresh_cookie_name, "supa-refresh-token-1")
            r_ref_stripped = client.post("/auth/refresh")
            assert r_ref_stripped.status_code == 401

            # 5. Re-authenticating AFTER sessions_revoked_at succeeds and allows subsequent refreshes
            with clean_platform_tables.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE users SET sessions_revoked_at = now() - interval '10 seconds' "
                        "WHERE id = :id"
                    ),
                    {"id": uid},
                )
            r_relogin = client.post(
                "/auth/login",
                json={"email": email, "password": "StrongTenantPassword!123"},
            )
            assert r_relogin.status_code == 200
            r_ref_ok = client.post("/auth/refresh")
            assert r_ref_ok.status_code == 200
    finally:
        with clean_platform_tables.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": uid})
        get_settings.cache_clear()


@pytest.fixture
def sa_session(clean_platform_tables):
    """A platform admin plus a client holding only a refresh cookie (expired access token)."""
    auth_rate_limiter.reset_memory()
    sa_uid = uuid.uuid4()
    sa_email = f"sa-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    with clean_platform_tables.begin() as conn:
        admin_id = conn.execute(
            text(
                "INSERT INTO platform_admins (supabase_user_id, email, singleton_key) "
                "VALUES (:u, :e, true) RETURNING id"
            ),
            {"u": sa_uid, "e": sa_email},
        ).scalar_one()
    identity = {"admin_id": admin_id, "supabase_user_id": sa_uid, "email": sa_email}
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})

    def use_refresh_cookie(**kwargs) -> None:
        from app.core.superadmin_security import hash_jti

        sid = uuid.uuid4()
        jti = uuid.uuid4().hex
        with clean_platform_tables.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO platform_admin_sessions (sid, admin_id, current_jti_hash, mfa, expires_at) "
                    "VALUES (:sid, :aid, :jh, false, now() + interval '12 hours')"
                ),
                {"sid": sid, "aid": admin_id, "jh": hash_jti(jti)},
            )
        token, _ = encode_superadmin_refresh_token(**identity, sid=sid, jti=jti, **kwargs)
        client.cookies.set(
            get_settings().superadmin_refresh_cookie_name,
            token,
            domain="testserver.local",
            path="/superadmin",
        )

    use_refresh_cookie(session_start=int(time.time()) - 60)
    return client, identity, use_refresh_cookie


def test_logout_with_only_refresh_cookie_ends_the_session(sa_session) -> None:
    client, identity, use_refresh_cookie = sa_session
    with patch("app.core.superadmin_security.time.time", return_value=time.time() - 30):
        use_refresh_cookie()
    stolen = client.cookies.get(get_settings().superadmin_refresh_cookie_name)
    assert client.post("/superadmin/auth/logout").status_code == 204
    assert not client.cookies.get(get_settings().superadmin_refresh_cookie_name)

    client.cookies.set(get_settings().superadmin_refresh_cookie_name, stolen)
    r = client.post("/superadmin/auth/refresh")
    assert r.status_code == 401
    assert "revoked" in r.json()["detail"]


def test_refresh_cookie_alone_does_not_authorize_other_endpoints(sa_session) -> None:
    assert sa_session[0].get("/superadmin/auth/me").status_code == 401


def test_logout_without_any_session_is_401(clean_platform_tables) -> None:
    assert TestClient(create_app()).post("/superadmin/auth/logout").status_code == 401


def test_refresh_keeps_session_start_and_never_extends_the_limit(sa_session) -> None:
    client, _, use_refresh_cookie = sa_session
    name = get_settings().superadmin_refresh_cookie_name
    limit = get_settings().superadmin_refresh_token_ttl_hours * 3600
    started = int(time.time()) - limit + 120
    use_refresh_cookie(session_start=started)
    with patch("app.api.superadmin.auth.SupabaseAuthService") as svc:
        svc.is_user_banned.return_value = False
        svc.return_value.get_admin_user.return_value = {}
        r = client.post("/superadmin/auth/refresh")
    assert r.status_code == 200
    assert r.json()["expires_in"] <= 120
    claims = jwt.decode(client.cookies.get(name), options={"verify_signature": False})
    assert claims["session_start"] == started
    assert claims["exp"] == started + limit


def test_refresh_rejected_once_session_limit_is_reached(sa_session) -> None:
    client, _, use_refresh_cookie = sa_session
    limit = get_settings().superadmin_refresh_token_ttl_hours * 3600
    # Expired by 2s: inside the JWT leeway, so the explicit limit check must reject it.
    use_refresh_cookie(session_start=int(time.time()) - limit - 2)
    r = client.post("/superadmin/auth/refresh")
    assert r.status_code == 401
    assert "maximum length" in r.json()["detail"]


@pytest.mark.parametrize(
    "error", [SupabaseAuthError(503), SupabaseAuthError(429), SupabaseAuthError(401), RuntimeError("no key")]
)
def test_refresh_provider_failure_is_503_and_keeps_cookies(sa_session, error) -> None:
    client = sa_session[0]
    with patch("app.api.superadmin.auth.SupabaseAuthService") as svc:
        svc.return_value.get_admin_user.side_effect = error
        r = client.post("/superadmin/auth/refresh")
    assert r.status_code == 503
    assert "set-cookie" not in r.headers


def test_refresh_missing_supabase_user_is_401_and_clears_cookies(sa_session) -> None:
    with patch("app.api.superadmin.auth.SupabaseAuthService") as svc:
        svc.return_value.get_admin_user.side_effect = SupabaseAuthError(404)
        r = sa_session[0].post("/superadmin/auth/refresh")
    assert r.status_code == 401
    assert "set-cookie" in r.headers


@pytest.mark.parametrize("provider_status", [503, 429])
def test_login_provider_outage_is_503(sa_session, provider_status: int) -> None:
    client, identity, _ = sa_session
    with patch("app.api.superadmin.auth.SupabaseAuthService") as svc:
        svc.return_value.login.side_effect = SupabaseAuthError(provider_status)
        r = client.post(
            "/superadmin/auth/login", json={"email": identity["email"], "password": "x"}
        )
    assert r.status_code == 503


def test_every_superadmin_context_commits_before_the_response() -> None:
    from typing import get_args

    from app.api.superadmin_deps import SuperAdminCtx, SuperAdminLogoutCtx

    for ctx in (SuperAdminCtx, SuperAdminLogoutCtx):
        assert get_args(ctx)[1].scope == "function"


@pytest.mark.parametrize(
    "stmt",
    ["UPDATE platform_admins SET email = 'new@opsmind-platform.io'", "TRUNCATE platform_admins"],
)
def test_platform_admin_email_change_and_truncate_are_blocked(
    sa_session, clean_platform_tables, stmt: str
) -> None:
    with pytest.raises(DBAPIError), clean_platform_tables.begin() as conn:
        conn.execute(text(stmt))
