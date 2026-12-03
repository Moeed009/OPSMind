"""Phase 2 Super Admin backend API tests (companies, purge, users, monitoring, health, security logs).

Phase 2 review: requirement -> test map
---------------------------------------
Purge is blocked (and deletes nothing) when:
  * retention window not elapsed        test_purge_blocked_within_retention_window           -> 409
  * wrong confirm_slug                  test_purge_blocked_on_wrong_confirm_slug             -> 422 (*)
  * wrong confirmation_phrase           test_purge_blocked_on_wrong_confirmation_phrase      -> 422 (*)
  * tenant not soft-deleted             test_purge_blocked_when_company_is_not_soft_deleted  -> 409
  * active / trialing / past_due sub    test_purge_blocked_for_live_paid_subscription        -> 409
  (*) a wrong confirmation is a validation failure; the service answers 422, not 409.
Super Admin cannot be targeted / promoted via user management:
  * disable, enable, revoke-sessions, detail     test_superadmin_cannot_be_targeted_via_user_management
  * role changes / promotion                     test_superadmin_user_router_exposes_no_role_mutation_routes,
                                                 test_superadmin_role_change_requests_are_not_routable,
                                                 test_tenant_role_enums_cannot_express_superadmin
revoke-sessions then /auth/refresh fails:
  test_refresh_succeeds_before_sessions_are_revoked_control, test_revoke_sessions_marks_user_and_signs_out_in_supabase,
  test_refresh_fails_after_sessions_are_revoked, test_refresh_after_revoke_clears_session_cookies
Secret-leak scan on every Super Admin response:
  test_superadmin_success_responses_do_not_leak_secrets, test_superadmin_error_responses_do_not_leak_secrets,
  test_leak_sweep_covers_every_superadmin_route (fails if a route has no scenario),
  test_leak_scanner_detects_planted_secrets (the scanner itself must fire)
Purging tenant A leaves tenant B intact:
  test_purge_leaves_other_tenant_fully_intact (row counts + content checksums of every tenant table),
  test_purge_removes_every_tenant_scoped_row_of_target_tenant, test_purge_deletes_only_target_tenant_storage_objects
Tenant-status gates fail closed (missing / suspended / soft_deleted, each with an ACTIVE control):
  test_tenant_is_active_gate_fails_closed, test_poll_connector_task_*, test_run_worker_*, test_execute_workflow_task_*,
  test_poll_all_connectors_beat_*, test_knowledge_sync_task_*, test_scheduler_*, test_run_entry_point_*
"""
from __future__ import annotations

import base64
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text

from app.connectors.errors import ManagedByComposio
from app.core.config import get_settings
from app.core.rate_limit import auth_rate_limiter
from app.core.superadmin_security import encode_superadmin_access_token
from app.db.enums import (
    ConnectionStatus,
    DepartmentRole,
    DepartmentStatus,
    DepartmentType,
    DocumentSource,
    DocumentStatus,
    Plan,
    Region,
    Role,
    RunStatus,
    SubscriptionStatus,
    TenantStatus,
    TriggerSource,
    UsageMetric,
    WorkflowVersionStatus,
)
from app.db.models import (
    AIRun,
    Connection,
    Department,
    DepartmentMember,
    Document,
    Membership,
    PlatformAlert,
    Run,
    StorageCleanupJob,
    Subscription,
    Tenant,
    UsageRecord,
    User,
    Workflow,
    WorkflowVersion,
)
from app.db.platform_session import get_platform_session_factory
from app.db.rls import set_rls_context
from app.db.session import get_session_factory
from app.main import create_app
from app.services import billing as billing_svc
from app.services.platform_constants import ACTIVE_CONNECTOR_PROVIDERS
from app.services.tenant_lifecycle import tenant_is_active
from app.workflows import tasks as wf_tasks
from app.workflows.scheduler import enqueue_due_scheduled_runs, resume_due_timer_runs
from app.workflows.tasks import (
    execute_workflow_run_task,
    poll_all_connectors_task,
    poll_connector_task,
    run_department_workflow_task,
    sync_connector_knowledge_task,
)


def _make_tenant_jwt(*, user_id: uuid.UUID, email: str, secret: str) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": str(user_id), "email": email, "aud": "authenticated", "iat": now, "exp": now + 3600},
        secret,
        algorithm="HS256",
    )


def _assert_no_secrets(payload: object, *, path: str = "$") -> None:
    forbidden_keys = {
        "credentials_ciphertext",
        "credentials_key_id",
        "access_token",
        "refresh_token",
        "client_secret",
        "sync_cursor",
        "password",
        "api_key",
        "authorization",
        "private_key",
        "service_role_key",
        "id_token",
    }
    if isinstance(payload, dict):
        for k, v in payload.items():
            kl = str(k).lower()
            assert kl not in forbidden_keys, f"Forbidden secret key '{k}' leaked at {path}"
            _assert_no_secrets(v, path=f"{path}.{k}")
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            _assert_no_secrets(item, path=f"{path}[{idx}]")
    elif isinstance(payload, str):
        assert "secret-leak-sentinel" not in payload, f"Raw secret value leaked at {path}"
        assert "eyJhbGci" not in payload, f"Raw JWT leaked at {path}"
        assert "sk_live_SENTINEL" not in payload, f"Raw Stripe key leaked at {path}"


@pytest.fixture
def sa_env():
    """Provision an isolated Super Admin row + clean test data before/after each test."""
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    sa_id = uuid.uuid4()
    sa_uid = uuid.uuid4()
    sa_email = f"sa-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    sa_sid = uuid.uuid4()
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(
            text(
                "INSERT INTO platform_admins (id, supabase_user_id, email, full_name, singleton_key) "
                "VALUES (:id, :uid, :email, 'Platform Root', true)"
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
        admin_id=sa_id,
        supabase_user_id=sa_uid,
        email=sa_email,
        sid=sa_sid,
        settings=get_settings(),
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


def _seed_company(
    sa_env: dict,
    *,
    name: str,
    slug: str,
    plan: Plan = Plan.FREE,
    status_val: TenantStatus = TenantStatus.ACTIVE,
    with_paid_sub: bool = False,
    sub_status: SubscriptionStatus | None = None,
) -> dict[str, uuid.UUID | str]:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    did = uuid.uuid4()
    wf_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    run_ok_id = uuid.uuid4()
    run_fail_id = uuid.uuid4()
    conn_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    user_email = f"owner-{slug}-{uuid.uuid4().hex[:5]}@acme-corp.io"

    with get_platform_session_factory()() as db, db.begin():
        db.add(Tenant(id=tid, name=name, slug=slug, region=Region.US, plan=plan, status=status_val))
        db.add(User(id=uid, email=user_email, full_name=f"Owner {name}", is_active=True))
        db.flush()
        db.add(Membership(tenant_id=tid, user_id=uid, role=Role.OWNER))
        db.add(
            Department(
                id=did,
                tenant_id=tid,
                name=f"Support {slug}",
                code=f"sup-{uuid.uuid4().hex[:6]}",
                department_type=DepartmentType.SUPPORT,
                status=DepartmentStatus.ACTIVE,
            )
        )
        db.flush()
        db.add(DepartmentMember(tenant_id=tid, department_id=did, user_id=uid, role=DepartmentRole.ADMIN))
        db.add(
            Connection(
                id=conn_id,
                tenant_id=tid,
                department_id=did,
                provider="gmail",
                display_name="Support Gmail",
                external_account_id=f"{slug}@gmail.com",
                status=ConnectionStatus.ERROR,
                credentials_ciphertext=b"secret-leak-sentinel-ciphertext",
                credentials_key_id="k1",
                last_error="Bearer secret-leak-sentinel sk_live_SENTINEL123456 failed",
            )
        )
        db.add(Workflow(id=wf_id, tenant_id=tid, department_id=did, name=f"WF {slug}", created_by=uid))
        db.flush()
        db.add(
            WorkflowVersion(
                id=ver_id,
                tenant_id=tid,
                workflow_id=wf_id,
                version_number=1,
                status=WorkflowVersionStatus.PUBLISHED,
                definition={
                    "trigger": {"type": "schedule", "mode": "interval", "every_minutes": 5},
                    "nodes": [{"id": "n1", "type": "trigger"}],
                    "edges": [],
                },
            )
        )
        db.flush()
        db.add(
            Run(
                id=run_ok_id,
                tenant_id=tid,
                department_id=did,
                workflow_id=wf_id,
                workflow_version_id=ver_id,
                trigger_source=TriggerSource.MANUAL,
                status=RunStatus.SUCCEEDED,
                trace_id=uuid.uuid4().hex,
                finished_at=datetime.now(UTC),
            )
        )
        db.add(
            Run(
                id=run_fail_id,
                tenant_id=tid,
                department_id=did,
                workflow_id=wf_id,
                workflow_version_id=ver_id,
                trigger_source=TriggerSource.MANUAL,
                status=RunStatus.FAILED,
                trace_id=uuid.uuid4().hex,
                error="API call failed api_key=secret-leak-sentinel",
                finished_at=datetime.now(UTC),
            )
        )
        db.flush()
        db.add(
            Document(
                id=doc_id,
                tenant_id=tid,
                department_id=did,
                source=DocumentSource.UPLOAD,
                title="Policy",
                size_bytes=4096,
                storage_path=f"{tid}/policy.pdf",
                status=DocumentStatus.READY,
            )
        )
        db.add(
            AIRun(
                tenant_id=tid,
                department_id=did,
                workflow_run_id=run_ok_id,
                provider="gemini",
                model="gemini-2.5-flash",
                task="classify",
                status="success",
                latency_ms=120,
                input_tokens=100,
                output_tokens=50,
            )
        )
        db.add(
            AIRun(
                tenant_id=tid,
                department_id=did,
                workflow_run_id=run_fail_id,
                provider="groq",
                model="openai/gpt-oss-20b",
                task="classify",
                status="failed",
                latency_ms=80,
                input_tokens=40,
                output_tokens=0,
                error_code="AIRateLimitError",
            )
        )
        db.add(
            UsageRecord(
                tenant_id=tid,
                department_id=did,
                workflow_id=wf_id,
                run_id=run_ok_id,
                metric=UsageMetric.AI_TOKENS,
                quantity=Decimal("150"),
                cost_usd=Decimal("0.001250"),
                source_key=f"p2:{uuid.uuid4().hex}",
                provider="gemini",
                model="gemini-2.5-flash",
                prompt_tokens=100,
                completion_tokens=50,
                total_tokens=150,
            )
        )
        effective_sub_status = sub_status or (SubscriptionStatus.ACTIVE if with_paid_sub else None)
        if effective_sub_status is not None:
            db.add(
                Subscription(
                    tenant_id=tid,
                    plan=Plan.PRO,
                    status=effective_sub_status,
                    stripe_customer_id=f"cus_{uuid.uuid4().hex[:8]}",
                    stripe_subscription_id=f"sub_{uuid.uuid4().hex[:8]}",
                )
            )
    sa_env["tenants"].append(tid)
    sa_env["users"].append(uid)
    return {
        "tid": tid,
        "uid": uid,
        "did": did,
        "wf_id": wf_id,
        "ver_id": ver_id,
        "run_ok_id": run_ok_id,
        "run_fail_id": run_fail_id,
        "conn_id": conn_id,
        "email": user_email,
        "slug": slug,
    }

# ---------------------------------------------------------------------------
# Shared helpers: tenant JWT, route table, run/snapshot/purge helpers
# ---------------------------------------------------------------------------

TENANT_JWT_SECRET = "tenant-test-jwt-secret-min-32-bytes!"
BLOCKED_STATUSES = (TenantStatus.SUSPENDED, TenantStatus.SOFT_DELETED)
GATE_SCENARIOS = ("missing", "suspended", "soft_deleted")
_STATUS_BY_SCENARIO = {
    "active": TenantStatus.ACTIVE,
    "suspended": TenantStatus.SUSPENDED,
    "soft_deleted": TenantStatus.SOFT_DELETED,
}


def _status_id(value: TenantStatus) -> str:
    return value.value


@pytest.fixture
def tenant_jwt_secret():
    """Make the app accept HS256 tenant JWTs signed with TENANT_JWT_SECRET (restored afterwards)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SUPABASE_JWT_SECRET", TENANT_JWT_SECRET)
        get_settings.cache_clear()
        yield TENANT_JWT_SECRET
    get_settings.cache_clear()


def _client() -> TestClient:
    return TestClient(create_app())


def _flat_routes(router, prefix: str = ""):
    """Flatten FastAPI's lazily nested routers into (full_path, methods)."""
    for route in router.routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route.methods - {"HEAD", "OPTIONS"}
        elif hasattr(route, "original_router"):
            sub_prefix = getattr(route.include_context, "prefix", "") or ""
            yield from _flat_routes(route.original_router, prefix + sub_prefix)


def _superadmin_routes() -> frozenset[tuple[str, str]]:
    from app.api.superadmin.router import router as sa_router

    return frozenset((m, p) for p, methods in _flat_routes(sa_router) for m in methods)


def _concrete(path_template: str) -> str:
    return re.sub(r"\{[^}]+\}", lambda _m: str(uuid.uuid4()), path_template)


def _tenant_for_scenario(sa_env: dict, scenario: str) -> uuid.UUID:
    """Return a tenant id for 'missing' (random, never inserted) or a seeded tenant in that status."""
    if scenario == "missing":
        return uuid.uuid4()
    return _seed_company(
        sa_env,
        name=f"Gate {scenario}",
        slug=f"gate-{scenario.replace('_', '-')}-{uuid.uuid4().hex[:6]}",
        status_val=_STATUS_BY_SCENARIO[scenario],
    )["tid"]


def _add_run(c: dict, status: RunStatus, **extra) -> uuid.UUID:
    run_id = uuid.uuid4()
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            Run(
                id=run_id,
                tenant_id=c["tid"],
                department_id=c["did"],
                workflow_id=c["wf_id"],
                workflow_version_id=c["ver_id"],
                trigger_source=TriggerSource.MANUAL,
                status=status,
                trace_id=uuid.uuid4().hex,
                **extra,
            )
        )
    return run_id


def _due_timer_context() -> dict:
    return {
        "waiting_node_id": "w1",
        "resume_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
    }


def _run_state(run_id: uuid.UUID) -> tuple[RunStatus, str | None]:
    with get_platform_session_factory()() as db:
        run = db.get(Run, run_id)
        return run.status, run.error


def _run_count(tenant_id: uuid.UUID) -> int:
    with get_platform_session_factory()() as db:
        return int(db.scalar(select(func.count()).select_from(Run).where(Run.tenant_id == tenant_id)) or 0)


def _tenant_table_names(engine) -> list[str]:
    with engine.connect() as conn:
        return [
            row[0]
            for row in conn.execute(
                text(
                    "SELECT c.table_name FROM information_schema.columns c "
                    "JOIN information_schema.tables t "
                    "  ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                    "WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id' "
                    "  AND t.table_type = 'BASE TABLE' ORDER BY c.table_name"
                )
            )
        ]


def _tenant_snapshot(engine, tenant_id: uuid.UUID) -> dict[str, tuple[int, str]]:
    """{table: (row_count, content_checksum)} for every tenant-scoped table plus the tenants row.

    The checksum covers full row contents, so it detects modified rows as well as deleted ones.
    """
    snapshot: dict[str, tuple[int, str]] = {}
    with engine.connect() as conn:
        for table in _tenant_table_names(engine):
            row = conn.execute(
                text(
                    f"SELECT count(*), md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) "  # noqa: S608
                    f"FROM {table} x WHERE x.tenant_id = :t"
                ),
                {"t": tenant_id},
            ).one()
            snapshot[table] = (int(row[0]), str(row[1]))
        row = conn.execute(
            text(
                "SELECT count(*), md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) "
                "FROM tenants x WHERE x.id = :t"
            ),
            {"t": tenant_id},
        ).one()
        snapshot["tenants"] = (int(row[0]), str(row[1]))
    return snapshot


def _user_row(engine, user_id: uuid.UUID) -> tuple | None:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id, email, is_active, sessions_revoked_at FROM users WHERE id = :u"),
            {"u": user_id},
        ).one_or_none()
    return tuple(row) if row is not None else None


def _soft_delete(client: TestClient, sa_env: dict, c: dict, *, aged_hours: float | None = 48) -> None:
    """Soft-delete a company through the API; optionally back-date deleted_at past the retention window."""
    r = client.post(
        f"/superadmin/companies/{c['tid']}/soft-delete",
        json={"reason": "Closing"},
        headers=sa_env["headers"],
    )
    assert r.status_code == 200, f"precondition failed: soft-delete -> {r.status_code} {r.text}"
    if aged_hours is not None:
        with sa_env["engine"].begin() as conn:
            conn.execute(
                text(
                    "UPDATE tenants SET deleted_at = now() - (CAST(:h AS double precision) * interval '1 hour') "
                    "WHERE id = :id"
                ),
                {"h": aged_hours, "id": c["tid"]},
            )


def _purge(
    client: TestClient,
    sa_env: dict,
    c: dict,
    *,
    confirm_slug: str | None = None,
    confirmation_phrase: str | None = None,
):
    return client.post(
        f"/superadmin/companies/{c['tid']}/permanent-delete",
        json={
            "confirm_slug": c["slug"] if confirm_slug is None else confirm_slug,
            "confirmation_phrase": f"DELETE {c['slug']}" if confirmation_phrase is None else confirmation_phrase,
            "reason": "Phase 2 purge test",
        },
        headers=sa_env["headers"],
    )


# ---------------------------------------------------------------------------
# Super Admin access control
# ---------------------------------------------------------------------------

_SA_PUBLIC_AUTH_ROUTES = frozenset(
    {
        ("POST", "/superadmin/auth/login"),
        ("POST", "/superadmin/auth/refresh"),
        ("POST", "/superadmin/auth/mfa/verify"),
    }
)
_SA_PROTECTED_ROUTES = sorted(_superadmin_routes() - _SA_PUBLIC_AUTH_ROUTES)


def _route_id(route: tuple[str, str]) -> str:
    return f"{route[0]} {route[1]}"


def test_superadmin_endpoints_hidden_from_openapi(sa_env) -> None:
    client = _client()
    schema = client.get("/openapi.json").json()
    assert not any(p.startswith("/superadmin") for p in schema["paths"])


@pytest.mark.parametrize("route", _SA_PROTECTED_ROUTES, ids=_route_id)
def test_superadmin_route_rejects_anonymous_with_401(sa_env, route: tuple[str, str]) -> None:
    method, template = route
    r = _client().request(method, _concrete(template), headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 401, f"{method} {template} -> {r.status_code}"


@pytest.mark.parametrize("route", _SA_PROTECTED_ROUTES, ids=_route_id)
def test_superadmin_route_rejects_every_tenant_role_with_403(
    sa_env, tenant_jwt_secret, route: tuple[str, str]
) -> None:
    method, template = route
    client = _client()
    failures: list[str] = []
    for role in (Role.OWNER, Role.ADMIN, Role.BUILDER, Role.REVIEWER, Role.VIEWER):
        tok = _make_tenant_jwt(user_id=uuid.uuid4(), email=f"{role.value}@acme-corp.io", secret=tenant_jwt_secret)
        r = client.request(
            method,
            _concrete(template),
            headers={"Authorization": f"Bearer {tok}", "X-Requested-With": "XMLHttpRequest"},
        )
        if r.status_code != 403:
            failures.append(f"{role.value} -> {r.status_code}")
    assert not failures, f"{method} {template}: expected 403 for all tenant roles, got {failures}"


# ---------------------------------------------------------------------------
# Companies: listing, scoping, lifecycle
# ---------------------------------------------------------------------------


def test_companies_search_escapes_ilike_wildcards(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Alpha_100% Corp", slug=f"alpha-{uuid.uuid4().hex[:6]}")
    _seed_company(sa_env, name="Beta Labs", slug=f"beta-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)

    r = _client().get("/superadmin/companies?q=100%25", headers=sa_env["headers"])

    assert r.status_code == 200
    assert [item["slug"] for item in r.json()["items"]] == [c1["slug"]]


def test_company_detail_returns_requested_company(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Alpha Corp", slug=f"alpha-{uuid.uuid4().hex[:6]}")
    _seed_company(sa_env, name="Beta Labs", slug=f"beta-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)

    r = _client().get(f"/superadmin/companies/{c1['tid']}", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["slug"] == c1["slug"]


def test_company_members_are_scoped_to_that_company(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Alpha Corp", slug=f"alpha-{uuid.uuid4().hex[:6]}")
    c2 = _seed_company(sa_env, name="Beta Labs", slug=f"beta-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)

    r = _client().get(f"/superadmin/companies/{c1['tid']}/members", headers=sa_env["headers"])

    assert r.status_code == 200
    assert [m["email"] for m in r.json()["items"]] == [c1["email"]]
    assert c2["email"] not in r.text


def test_company_departments_are_scoped_to_that_company(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Alpha Corp", slug=f"alpha-{uuid.uuid4().hex[:6]}")
    c2 = _seed_company(sa_env, name="Beta Labs", slug=f"beta-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)

    r = _client().get(f"/superadmin/companies/{c1['tid']}/departments", headers=sa_env["headers"])

    assert r.status_code == 200
    assert len(r.json()["items"]) == 1
    assert c2["slug"] not in r.text


def test_company_stats_count_only_that_company(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Alpha Corp", slug=f"alpha-{uuid.uuid4().hex[:6]}")
    _seed_company(sa_env, name="Beta Labs", slug=f"beta-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)

    r = _client().get(f"/superadmin/companies/{c1['tid']}/stats", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["workflows_total"] == 1
    assert r.json()["members"] == 1


@pytest.mark.parametrize("action", ["reactivate", "restore"])
def test_company_transition_not_allowed_from_active_returns_409(sa_env, action: str) -> None:
    c1 = _seed_company(sa_env, name="Active Co", slug=f"act-{uuid.uuid4().hex[:6]}")

    r = _client().post(f"/superadmin/companies/{c1['tid']}/{action}", headers=sa_env["headers"])

    assert r.status_code == 409


def _suspend(client: TestClient, sa_env: dict, c: dict):
    return client.post(
        f"/superadmin/companies/{c['tid']}/suspend",
        json={"reason": "Non-payment review"},
        headers=sa_env["headers"],
    )


def test_company_suspend_sets_suspended_status_and_counts_paused_versions(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Suspend Co", slug=f"susp-{uuid.uuid4().hex[:6]}")

    r = _suspend(_client(), sa_env, c1)

    assert r.status_code == 200
    assert r.json()["status"] == "suspended"
    assert r.json()["paused_workflow_versions"] == 1


def test_company_suspend_pauses_published_workflow_versions(sa_env) -> None:
    c1 = _seed_company(sa_env, name="Suspend Co", slug=f"susp-{uuid.uuid4().hex[:6]}")

    assert _suspend(_client(), sa_env, c1).status_code == 200

    with get_platform_session_factory()() as db:
        ver = db.scalar(select(WorkflowVersion).where(WorkflowVersion.id == c1["ver_id"]))
        assert ver.status == WorkflowVersionStatus.PAUSED
        assert ver.pause_reason == "company suspended"


def test_company_reactivate_returns_suspended_company_to_active(sa_env) -> None:
    client = _client()
    c1 = _seed_company(sa_env, name="Suspend Co", slug=f"susp-{uuid.uuid4().hex[:6]}")
    assert _suspend(client, sa_env, c1).status_code == 200

    r = client.post(
        f"/superadmin/companies/{c1['tid']}/reactivate",
        json={"reason": "Invoice cleared"},
        headers=sa_env["headers"],
    )

    assert r.status_code == 200
    assert r.json()["status"] == "active"


def test_company_reactivate_keeps_workflow_versions_paused(sa_env) -> None:
    client = _client()
    c1 = _seed_company(sa_env, name="Suspend Co", slug=f"susp-{uuid.uuid4().hex[:6]}")
    assert _suspend(client, sa_env, c1).status_code == 200

    client.post(f"/superadmin/companies/{c1['tid']}/reactivate", headers=sa_env["headers"])

    with get_platform_session_factory()() as db:
        ver = db.scalar(select(WorkflowVersion).where(WorkflowVersion.id == c1["ver_id"]))
        assert ver.status == WorkflowVersionStatus.PAUSED


def test_company_soft_delete_sets_soft_deleted_status(sa_env) -> None:
    c1 = _seed_company(sa_env, name="SoftDel Co", slug=f"sd-{uuid.uuid4().hex[:6]}")

    r = _client().post(
        f"/superadmin/companies/{c1['tid']}/soft-delete",
        json={"reason": "Customer requested closure"},
        headers=sa_env["headers"],
    )

    assert r.status_code == 200
    assert r.json()["status"] == "soft_deleted"


def test_company_restore_returns_soft_deleted_company_to_active(sa_env) -> None:
    client = _client()
    c1 = _seed_company(sa_env, name="SoftDel Co", slug=f"sd-{uuid.uuid4().hex[:6]}")
    _soft_delete(client, sa_env, c1, aged_hours=None)

    r = client.post(f"/superadmin/companies/{c1['tid']}/restore", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["status"] == "active"
    with sa_env["engine"].connect() as conn:
        assert conn.scalar(text("SELECT deleted_at FROM tenants WHERE id = :i"), {"i": c1["tid"]}) is None


# ---------------------------------------------------------------------------
# Tenant-status gates (item 1 and 3 of the Phase 2 review)
#
# Every gate is tested for: blocked (suspended, soft_deleted), MISSING tenant (fail closed), and an
# ACTIVE control, so a gate that is always-closed (or always-open) cannot pass.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "expected_active"),
    [("active", True), ("suspended", False), ("soft_deleted", False), ("missing", False)],
)
def test_tenant_is_active_gate_fails_closed(sa_env, scenario: str, expected_active: bool) -> None:
    tid = _tenant_for_scenario(sa_env, scenario)
    with get_session_factory()() as db, db.begin():  # the app/worker role, under RLS
        set_rls_context(db, tenant_id=tid)
        visible_status = db.scalar(select(Tenant.status).where(Tenant.id == tid))
        # The row must be visible to the worker role; otherwise "False" would just mean "hidden by RLS".
        assert (visible_status is None) == (scenario == "missing")
        assert tenant_is_active(db, tid) is expected_active


def _count_scheduled_runs_enqueued_for(c: dict) -> int:
    with get_platform_session_factory()() as db:
        enqueued = enqueue_due_scheduled_runs(db, now_utc=datetime.now(UTC))
        return sum(1 for run in enqueued if run.tenant_id == c["tid"])


def test_scheduler_enqueues_due_schedule_for_active_tenant_control(sa_env) -> None:
    c = _seed_company(sa_env, name="Sched Active", slug=f"sa-{uuid.uuid4().hex[:6]}")
    assert _count_scheduled_runs_enqueued_for(c) >= 1


@pytest.mark.parametrize("status_val", BLOCKED_STATUSES, ids=_status_id)
def test_scheduler_does_not_enqueue_scheduled_runs_for_blocked_tenant(sa_env, status_val: TenantStatus) -> None:
    c = _seed_company(sa_env, name="Sched Blocked", slug=f"sb-{uuid.uuid4().hex[:6]}", status_val=status_val)
    assert _count_scheduled_runs_enqueued_for(c) == 0


def test_scheduler_resumes_due_timer_run_for_active_tenant_control(sa_env) -> None:
    c = _seed_company(sa_env, name="Timer Active", slug=f"ta-{uuid.uuid4().hex[:6]}")
    run_id = _add_run(c, RunStatus.WAITING_TIMER, resume_context=_due_timer_context())
    with get_platform_session_factory()() as db:
        due = resume_due_timer_runs(db)
        assert (c["tid"], run_id) in due
        assert db.get(Run, run_id).status == RunStatus.QUEUED


@pytest.mark.parametrize("status_val", BLOCKED_STATUSES, ids=_status_id)
def test_scheduler_does_not_resume_timer_runs_of_blocked_tenant(sa_env, status_val: TenantStatus) -> None:
    c = _seed_company(sa_env, name="Timer Blocked", slug=f"tb-{uuid.uuid4().hex[:6]}", status_val=status_val)
    run_id = _add_run(c, RunStatus.WAITING_TIMER, resume_context=_due_timer_context())
    with get_platform_session_factory()() as db:
        due = resume_due_timer_runs(db)
        assert (c["tid"], run_id) not in due
        assert db.get(Run, run_id).status == RunStatus.WAITING_TIMER


def test_run_worker_executes_queued_run_for_active_tenant_control(sa_env) -> None:
    c = _seed_company(sa_env, name="Worker Active", slug=f"wa-{uuid.uuid4().hex[:6]}")
    run_id = _add_run(c, RunStatus.QUEUED)
    fake_run = SimpleNamespace(id=run_id, status=RunStatus.SUCCEEDED)

    with patch("app.workflows.dept_executor.execute_department_run", return_value=fake_run) as execute:
        res = run_department_workflow_task.run(str(c["tid"]), str(run_id))

    assert res == {"run_id": str(run_id), "status": "succeeded"}
    execute.assert_called_once()


@pytest.mark.parametrize("status_val", BLOCKED_STATUSES, ids=_status_id)
def test_run_worker_cancels_queued_run_of_blocked_tenant_without_executing(
    sa_env, status_val: TenantStatus
) -> None:
    c = _seed_company(sa_env, name="Worker Blocked", slug=f"wb-{uuid.uuid4().hex[:6]}", status_val=status_val)
    run_id = _add_run(c, RunStatus.QUEUED)

    with patch("app.workflows.dept_executor.execute_department_run", side_effect=AssertionError("must not execute")):
        res = run_department_workflow_task.run(str(c["tid"]), str(run_id))

    assert res == {"run_id": str(run_id), "skipped": "tenant_not_active"}
    status_after, error_after = _run_state(run_id)
    assert status_after == RunStatus.CANCELLED
    assert "suspended or deleted" in (error_after or "")


def test_run_worker_skips_missing_tenant_without_executing(sa_env) -> None:
    with patch("app.workflows.dept_executor.execute_department_run", side_effect=AssertionError("must not execute")):
        res = run_department_workflow_task.run(str(uuid.uuid4()), str(uuid.uuid4()))
    assert res["skipped"] == "tenant_not_active"


def _run_execute_workflow_task(tenant_id: uuid.UUID, workflow_id: uuid.UUID):
    return execute_workflow_run_task.run(str(tenant_id), str(workflow_id), {})


def test_execute_workflow_task_runs_for_active_tenant_control(sa_env) -> None:
    c = _seed_company(sa_env, name="Exec Active", slug=f"ea-{uuid.uuid4().hex[:6]}")
    before = _run_count(c["tid"])
    fake_run = SimpleNamespace(id=uuid.uuid4(), status=RunStatus.SUCCEEDED, cost_usd=0, total_tokens=0)

    with patch.object(wf_tasks, "execute_department_run", return_value=fake_run) as execute:
        res = _run_execute_workflow_task(c["tid"], c["wf_id"])

    assert res["status"] == "succeeded"
    execute.assert_called_once()
    assert _run_count(c["tid"]) == before + 1


@pytest.mark.parametrize("scenario", GATE_SCENARIOS)
def test_execute_workflow_task_refuses_blocked_or_missing_tenant(sa_env, scenario: str) -> None:
    if scenario == "missing":
        tid, wf_id = uuid.uuid4(), uuid.uuid4()
    else:
        c = _seed_company(
            sa_env,
            name=f"Exec {scenario}",
            slug=f"ex-{scenario.replace('_', '-')}-{uuid.uuid4().hex[:5]}",
            status_val=_STATUS_BY_SCENARIO[scenario],
        )
        tid, wf_id = c["tid"], c["wf_id"]
    before = _run_count(tid)

    with patch.object(wf_tasks, "execute_department_run", side_effect=AssertionError("must not execute")):
        with pytest.raises(ValueError, match="suspended or deleted"):
            _run_execute_workflow_task(tid, wf_id)

    assert _run_count(tid) == before  # no Run row was created either


def _mark_connections_healthy(sa_env: dict, tenant_id: uuid.UUID) -> None:
    with sa_env["engine"].begin() as conn:
        conn.execute(text("UPDATE connections SET status = 'healthy' WHERE tenant_id = :t"), {"t": tenant_id})


@pytest.mark.parametrize(
    ("status_val", "expect_dispatch"),
    [(TenantStatus.ACTIVE, True), (TenantStatus.SUSPENDED, False), (TenantStatus.SOFT_DELETED, False)],
    ids=["active", "suspended", "soft_deleted"],
)
def test_poll_all_connectors_beat_dispatches_only_for_active_tenants(
    sa_env, status_val: TenantStatus, expect_dispatch: bool
) -> None:
    c = _seed_company(sa_env, name="Beat Poll", slug=f"bp-{uuid.uuid4().hex[:6]}", status_val=status_val)
    _mark_connections_healthy(sa_env, c["tid"])

    with patch.object(poll_connector_task, "delay") as delay:
        poll_all_connectors_task.run()

    dispatched_tenants = {call.args[0] for call in delay.call_args_list}
    assert (str(c["tid"]) in dispatched_tenants) is expect_dispatch


def test_poll_connector_task_polls_active_tenant_control(sa_env) -> None:
    tid = _tenant_for_scenario(sa_env, "active")
    conn_id = uuid.uuid4()
    with (
        patch("app.api.v1.connectors._build_service", return_value=MagicMock()),
        patch.object(wf_tasks, "_run_coroutine_sync", side_effect=ManagedByComposio("managed")),
        patch.object(wf_tasks, "_poll_composio_managed_connection", return_value={"managed_by": "composio"}) as poll,
    ):
        res = poll_connector_task.run(str(tid), str(conn_id))

    assert res == {"managed_by": "composio"}
    poll.assert_called_once_with(tid, conn_id)


@pytest.mark.parametrize("scenario", GATE_SCENARIOS)
def test_poll_connector_task_skips_missing_suspended_and_soft_deleted_tenant(sa_env, scenario: str) -> None:
    tid = _tenant_for_scenario(sa_env, scenario)
    conn_id = uuid.uuid4()

    with patch("app.api.v1.connectors._build_service", side_effect=AssertionError("must not poll")):
        res = poll_connector_task.run(str(tid), str(conn_id))

    assert res == {"connection_id": str(conn_id), "skipped": "tenant_not_active"}


def test_knowledge_sync_task_syncs_active_tenant_control(sa_env) -> None:
    tid = _tenant_for_scenario(sa_env, "active")
    with patch(
        "app.services.knowledge_sync.sync_connector_to_knowledge_hub", return_value={"synced": 3}
    ) as sync:
        res = sync_connector_knowledge_task.run(str(tid), str(uuid.uuid4()))
    assert res == {"synced": 3}
    sync.assert_called_once()


@pytest.mark.parametrize("scenario", GATE_SCENARIOS)
def test_knowledge_sync_task_skips_missing_suspended_and_soft_deleted_tenant(sa_env, scenario: str) -> None:
    tid = _tenant_for_scenario(sa_env, scenario)
    conn_id = uuid.uuid4()

    with patch(
        "app.services.knowledge_sync.sync_connector_to_knowledge_hub", side_effect=AssertionError("must not sync")
    ):
        res = sync_connector_knowledge_task.run(str(tid), str(conn_id))

    assert res == {"connection_id": str(conn_id), "skipped": "tenant_not_active"}


# Every API endpoint that can start or resume a run, or execute an external action. All of them must
# sit behind get_tenant_context (which rejects non-active tenants). Webhooks are not listed: the only
# inbound webhook is Stripe billing, which never starts a run.
RUN_ENTRY_POINTS = [
    pytest.param("/departments/{did}/workflows/{wf}/run-now", {}, id="dept-run-now"),
    pytest.param("/departments/{did}/approvals/{aid}/decide", {"decision": "approve"}, id="dept-approval-decide"),
    pytest.param("/departments/{did}/runs/{rid}/replay", None, id="dept-run-replay"),
    pytest.param("/runs/workflows/{wf}/execute", {"input_data": {}}, id="legacy-workflow-execute"),
    pytest.param("/runs/{rid}/replay", None, id="legacy-run-replay"),
    pytest.param("/connections/{cid}/poll", None, id="connection-poll-now"),
    pytest.param(
        "/connections/composio/execute",
        {"tool_slug": "SLACK_SEND_MESSAGE", "arguments": {}},
        id="composio-execute",
    ),
]


def _call_entry_point(secret: str, c: dict, path_template: str, body, *, real_ids: bool):
    """Call one run entry point as the company's owner.

    real_ids=True points at the company's real workflow/department, so ONLY the tenant gate can stop
    the request (blocked cases). real_ids=False uses unknown ids so an allowed request ends in a clean
    404/400 instead of executing the seeded (deliberately minimal) workflow (control cases).
    """
    token = _make_tenant_jwt(user_id=c["uid"], email=str(c["email"]), secret=secret)
    path = path_template.format(
        did=c["did"],
        wf=c["wf_id"] if real_ids else uuid.uuid4(),
        aid=uuid.uuid4(),
        rid=uuid.uuid4(),
        cid=uuid.uuid4(),
    )
    return _client().post(
        path,
        json=body,
        headers={
            "Authorization": f"Bearer {token}",
            "X-Tenant-ID": str(c["tid"]),
            "X-Requested-With": "XMLHttpRequest",
        },
    )


@pytest.mark.parametrize(("path_template", "body"), RUN_ENTRY_POINTS)
def test_run_entry_point_passes_tenant_gate_for_active_tenant_control(
    sa_env, tenant_jwt_secret, path_template: str, body
) -> None:
    c = _seed_company(sa_env, name="Entry Active", slug=f"en-{uuid.uuid4().hex[:6]}")

    r = _call_entry_point(tenant_jwt_secret, c, path_template, body, real_ids=False)

    # Not the tenant gate, and not an auth failure (a 401 would make this control vacuous). The request
    # may still end in 404/400/403/503 further down (unknown entity, unconfigured connector, ...).
    assert "Workspace access is blocked" not in r.text, r.text
    assert r.status_code != 401, r.text


@pytest.mark.parametrize(("path_template", "body"), RUN_ENTRY_POINTS)
@pytest.mark.parametrize("status_val", BLOCKED_STATUSES, ids=_status_id)
def test_run_entry_point_is_blocked_for_non_active_tenant(
    sa_env, tenant_jwt_secret, status_val: TenantStatus, path_template: str, body
) -> None:
    c = _seed_company(sa_env, name="Entry Blocked", slug=f"eb-{uuid.uuid4().hex[:6]}", status_val=status_val)

    r = _call_entry_point(tenant_jwt_secret, c, path_template, body, real_ids=True)

    assert r.status_code == 403, r.text
    assert "Workspace access is blocked" in r.json()["detail"]
    assert status_val.value in r.json()["detail"]


# ---------------------------------------------------------------------------
# Permanent delete: every gate blocks, and a blocked purge deletes nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status_val", [TenantStatus.ACTIVE, TenantStatus.SUSPENDED], ids=_status_id)
def test_purge_blocked_when_company_is_not_soft_deleted(sa_env, status_val: TenantStatus) -> None:
    c = _seed_company(sa_env, name="Not SD", slug=f"nsd-{uuid.uuid4().hex[:6]}", status_val=status_val)
    before = _tenant_snapshot(sa_env["engine"], c["tid"])

    r = _purge(_client(), sa_env, c)

    assert r.status_code == 409
    assert "soft-deleted" in r.json()["detail"].lower()
    assert _tenant_snapshot(sa_env["engine"], c["tid"]) == before


@pytest.mark.parametrize("hours_early", [None, 1], ids=["just-deleted", "one-hour-before-expiry"])
def test_purge_blocked_within_retention_window(sa_env, hours_early: int | None) -> None:
    client = _client()
    c = _seed_company(sa_env, name="Retention", slug=f"ret-{uuid.uuid4().hex[:6]}")
    retention = get_settings().superadmin_purge_retention_hours
    _soft_delete(client, sa_env, c, aged_hours=None if hours_early is None else retention - hours_early)
    before = _tenant_snapshot(sa_env["engine"], c["tid"])

    r = _purge(client, sa_env, c)

    assert r.status_code == 409
    assert "retention" in r.json()["detail"].lower()
    assert _tenant_snapshot(sa_env["engine"], c["tid"]) == before


# NOTE: a wrong confirmation is a request-validation failure and the service answers 422 (not 409).
# State conflicts (not soft-deleted, retention, live subscription) answer 409.
@pytest.mark.parametrize("wrong", ["wrong-slug", "UPPERCASE-OF-REAL"], ids=["different-slug", "case-mismatch"])
def test_purge_blocked_on_wrong_confirm_slug(sa_env, wrong: str) -> None:
    client = _client()
    c = _seed_company(sa_env, name="Slug", slug=f"slug-{uuid.uuid4().hex[:6]}")
    _soft_delete(client, sa_env, c)
    before = _tenant_snapshot(sa_env["engine"], c["tid"])
    bad_slug = c["slug"].upper() if wrong == "UPPERCASE-OF-REAL" else wrong

    r = _purge(client, sa_env, c, confirm_slug=bad_slug)

    assert r.status_code == 422
    assert "confirmation" in r.json()["detail"].lower()
    assert _tenant_snapshot(sa_env["engine"], c["tid"]) == before


@pytest.mark.parametrize("phrase_kind", ["wrong-text", "lowercase-verb", "slug-without-verb"])
def test_purge_blocked_on_wrong_confirmation_phrase(sa_env, phrase_kind: str) -> None:
    client = _client()
    c = _seed_company(sa_env, name="Phrase", slug=f"phr-{uuid.uuid4().hex[:6]}")
    _soft_delete(client, sa_env, c)
    before = _tenant_snapshot(sa_env["engine"], c["tid"])
    phrase = {
        "wrong-text": "DELETE wrong",
        "lowercase-verb": f"delete {c['slug']}",
        "slug-without-verb": c["slug"],
    }[phrase_kind]

    r = _purge(client, sa_env, c, confirmation_phrase=phrase)

    assert r.status_code == 422
    assert "confirmation" in r.json()["detail"].lower()
    assert _tenant_snapshot(sa_env["engine"], c["tid"]) == before


@pytest.mark.parametrize("stripe_status", ["active", "trialing", "past_due"])
def test_purge_blocked_for_live_paid_subscription(sa_env, stripe_status: str) -> None:
    client = _client()
    # Seed through the same Stripe-status mapping the webhook uses ("trialing" is stored as ACTIVE).
    stored = billing_svc.map_stripe_status(stripe_status)
    c = _seed_company(
        sa_env,
        name=f"Sub {stripe_status}",
        slug=f"sub-{stripe_status.replace('_', '-')}-{uuid.uuid4().hex[:5]}",
        sub_status=stored,
    )
    _soft_delete(client, sa_env, c)
    before = _tenant_snapshot(sa_env["engine"], c["tid"])

    r = _purge(client, sa_env, c)

    assert r.status_code == 409, f"stripe '{stripe_status}' (stored as {stored.value}) did not block purge"
    assert "subscription" in r.json()["detail"].lower()
    assert _tenant_snapshot(sa_env["engine"], c["tid"]) == before


def test_purge_not_blocked_by_canceled_subscription_control(sa_env) -> None:
    client = _client()
    c = _seed_company(
        sa_env, name="Canceled", slug=f"cx-{uuid.uuid4().hex[:6]}", sub_status=SubscriptionStatus.CANCELED
    )
    _soft_delete(client, sa_env, c)

    with patch("app.services.platform_companies.delete_storage_objects", return_value=(1, 0)):
        r = _purge(client, sa_env, c)

    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Permanent delete: success, and tenant isolation (tenant A purged, tenant B untouched)
# ---------------------------------------------------------------------------


def _purge_two_companies(sa_env: dict) -> tuple[dict, dict, TestClient, MagicMock, object]:
    """Seed target A and survivor B, soft-delete+age A, snapshot B, then purge A (storage mocked)."""
    client = _client()
    a = _seed_company(sa_env, name="Purge Me", slug=f"purge-{uuid.uuid4().hex[:6]}")
    b = _seed_company(sa_env, name="Keep Me", slug=f"keep-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)
    _soft_delete(client, sa_env, a)
    with patch("app.services.platform_companies.delete_storage_objects", return_value=(1, 0)) as storage:
        response = _purge(client, sa_env, a)
    return a, b, client, storage, response


def test_purge_succeeds_and_reports_deleted_row_counts(sa_env) -> None:
    _a, _b, _client_, _storage, r = _purge_two_companies(sa_env)

    assert r.status_code == 200, r.text
    rows = r.json()["rows_deleted"]
    assert rows["tenants"] == 1
    assert rows["runs"] == 2
    assert rows["workflows"] == 1
    assert rows["connections"] == 1
    assert rows["documents"] == 1
    assert rows["memberships"] == 1
    assert r.json()["storage_objects_deleted"] == 1


def test_purge_removes_every_tenant_scoped_row_of_target_tenant(sa_env) -> None:
    a, _b, _client_, _storage, r = _purge_two_companies(sa_env)
    assert r.status_code == 200, r.text

    after = _tenant_snapshot(sa_env["engine"], a["tid"])

    assert len(after) >= 25, "snapshot did not discover the tenant-scoped tables"
    leftovers = {table: count for table, (count, _sum) in after.items() if count != 0}
    assert leftovers == {}


def test_purge_deletes_only_target_tenant_storage_objects(sa_env) -> None:
    a, b, _client_, storage, r = _purge_two_companies(sa_env)
    assert r.status_code == 200, r.text

    storage.assert_called_once()
    assert storage.call_args.kwargs["tenant_id"] == a["tid"]
    assert storage.call_args.args[0] == [f"{a['tid']}/policy.pdf"]
    assert str(b["tid"]) not in str(storage.call_args)


def test_purge_leaves_other_tenant_fully_intact(sa_env) -> None:
    client = _client()
    a = _seed_company(sa_env, name="Purge Me", slug=f"purge-{uuid.uuid4().hex[:6]}")
    b = _seed_company(sa_env, name="Keep Me", slug=f"keep-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)
    _soft_delete(client, sa_env, a)
    b_before = _tenant_snapshot(sa_env["engine"], b["tid"])
    b_user_before = _user_row(sa_env["engine"], b["uid"])
    assert b_before["tenants"][0] == 1 and sum(count for count, _ in b_before.values()) > 10  # B has real data

    with patch("app.services.platform_companies.delete_storage_objects", return_value=(1, 0)):
        r = _purge(client, sa_env, a)
    assert r.status_code == 200, r.text

    assert _tenant_snapshot(sa_env["engine"], b["tid"]) == b_before  # every table: same rows, same contents
    assert _user_row(sa_env["engine"], b["uid"]) == b_user_before


def test_purged_company_is_gone_from_superadmin_api(sa_env) -> None:
    a, b, client, _storage, r = _purge_two_companies(sa_env)
    assert r.status_code == 200, r.text

    assert client.get(f"/superadmin/companies/{a['tid']}", headers=sa_env["headers"]).status_code == 404
    listed = client.get("/superadmin/companies?page_size=100", headers=sa_env["headers"]).json()["items"]
    assert a["slug"] not in {item["slug"] for item in listed}
    assert b["slug"] in {item["slug"] for item in listed}


# ---------------------------------------------------------------------------
# User management: the Super Admin cannot be targeted or promoted
# ---------------------------------------------------------------------------

_SA_TARGET_ACTIONS = [
    pytest.param("GET", "", id="detail"),
    pytest.param("POST", "/disable", id="disable"),
    pytest.param("POST", "/enable", id="enable"),
    pytest.param("POST", "/revoke-sessions", id="revoke-sessions"),
]


def _sa_target_id(sa_env: dict, target: str) -> uuid.UUID:
    return sa_env["sa_id"] if target == "admin_id" else sa_env["sa_uid"]


@pytest.mark.parametrize("target", ["admin_id", "supabase_user_id"])
@pytest.mark.parametrize(("method", "suffix"), _SA_TARGET_ACTIONS)
def test_superadmin_cannot_be_targeted_via_user_management(sa_env, method: str, suffix: str, target: str) -> None:
    with patch("app.services.platform_users.SupabaseAuthService") as supabase:
        r = _client().request(
            method,
            f"/superadmin/users/{_sa_target_id(sa_env, target)}{suffix}",
            headers=sa_env["headers"],
        )

    assert r.status_code == 403, r.text
    supabase.assert_not_called()  # the guard fires before any Supabase side effect (ban / sign-out)


def test_superadmin_user_router_exposes_no_role_mutation_routes() -> None:
    user_routes = {route for route in _superadmin_routes() if route[1].startswith("/superadmin/users")}
    assert user_routes == {
        ("GET", "/superadmin/users"),
        ("GET", "/superadmin/users/{user_id}"),
        ("POST", "/superadmin/users/{user_id}/disable"),
        ("POST", "/superadmin/users/{user_id}/enable"),
        ("POST", "/superadmin/users/{user_id}/revoke-sessions"),
    }


@pytest.mark.parametrize("target", ["admin_id", "supabase_user_id"])
@pytest.mark.parametrize(
    ("method", "suffix", "expected"),
    [
        pytest.param("PATCH", "", 405, id="patch-user"),
        pytest.param("PUT", "", 405, id="put-user"),
        pytest.param("DELETE", "", 405, id="delete-user"),
        pytest.param("POST", "/role", 404, id="post-role"),
        pytest.param("PATCH", "/role", 404, id="patch-role"),
        pytest.param("POST", "/promote", 404, id="post-promote"),
    ],
)
def test_superadmin_role_change_requests_are_not_routable(
    sa_env, method: str, suffix: str, expected: int, target: str
) -> None:
    r = _client().request(
        method,
        f"/superadmin/users/{_sa_target_id(sa_env, target)}{suffix}",
        json={"role": "superadmin"},
        headers=sa_env["headers"],
    )
    assert r.status_code == expected


def test_tenant_role_enums_cannot_express_superadmin() -> None:
    reserved = {"superadmin", "super_admin", "platform_admin"}
    assert {r.value for r in Role}.isdisjoint(reserved)
    assert {r.value for r in DepartmentRole}.isdisjoint(reserved)


# ---------------------------------------------------------------------------
# User management: listing, disable/enable
# ---------------------------------------------------------------------------


def test_users_list_filters_by_company_role_and_active(sa_env) -> None:
    c = _seed_company(sa_env, name="Users Co", slug=f"users-{uuid.uuid4().hex[:6]}")

    r = _client().get(
        f"/superadmin/users?company_id={c['tid']}&role=owner&is_active=true",
        headers=sa_env["headers"],
    )

    assert r.status_code == 200
    assert [u["id"] for u in r.json()["items"]] == [str(c["uid"])]


def test_user_detail_returns_requested_user(sa_env) -> None:
    c = _seed_company(sa_env, name="Users Co", slug=f"users-{uuid.uuid4().hex[:6]}")

    r = _client().get(f"/superadmin/users/{c['uid']}", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["id"] == str(c["uid"])


def test_user_disable_bans_in_supabase_and_marks_inactive(sa_env) -> None:
    c = _seed_company(sa_env, name="Ban Co", slug=f"ban-{uuid.uuid4().hex[:6]}")

    with patch("app.services.platform_users.SupabaseAuthService") as supabase:
        r = _client().post(
            f"/superadmin/users/{c['uid']}/disable",
            json={"reason": "Compromised account"},
            headers=sa_env["headers"],
        )

    assert r.status_code == 200
    assert r.json()["is_active"] is False
    supabase.return_value.admin_set_ban.assert_called_once_with(c["uid"], banned=True)
    row = _user_row(sa_env["engine"], c["uid"])
    assert row[2] is False and row[3] is not None  # is_active False, sessions_revoked_at set


def test_user_enable_unbans_in_supabase_and_marks_active(sa_env) -> None:
    c = _seed_company(sa_env, name="Unban Co", slug=f"unban-{uuid.uuid4().hex[:6]}")
    with sa_env["engine"].begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": c["uid"]})

    with patch("app.services.platform_users.SupabaseAuthService") as supabase:
        r = _client().post(
            f"/superadmin/users/{c['uid']}/enable",
            json={"reason": "Cleared"},
            headers=sa_env["headers"],
        )

    assert r.status_code == 200
    assert r.json()["is_active"] is True
    supabase.return_value.admin_set_ban.assert_called_once_with(c["uid"], banned=False)
    assert _user_row(sa_env["engine"], c["uid"])[2] is True


# ---------------------------------------------------------------------------
# revoke-sessions -> /auth/refresh
# ---------------------------------------------------------------------------


@pytest.fixture
def tenant_login(sa_env, tenant_jwt_secret):
    """A tenant user logged in through the real /auth/login (Supabase mocked); cookies held by the client."""
    auth_rate_limiter.reset_memory()
    c = _seed_company(sa_env, name="Revoke Co", slug=f"rev-{uuid.uuid4().hex[:6]}")
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    user = {"id": str(c["uid"]), "email": str(c["email"])}
    login_jwt = _make_tenant_jwt(user_id=c["uid"], email=str(c["email"]), secret=tenant_jwt_secret)
    refreshed_jwt = jwt.encode(
        {
            "sub": str(c["uid"]),
            "email": str(c["email"]),
            "aud": "authenticated",
            "iat": int(time.time()) + 10,
            "exp": int(time.time()) + 3610,
        },
        tenant_jwt_secret,
        algorithm="HS256",
    )
    with patch("app.api.v1.auth.SupabaseAuthService") as mock_auth:
        mock_auth.return_value.login.return_value = {
            "user": user,
            "access_token": login_jwt,
            "refresh_token": "rt-1",
            "expires_in": 3600,
        }
        mock_auth.return_value.refresh.return_value = {
            "user": user,
            "access_token": refreshed_jwt,
            "refresh_token": "rt-2",
            "expires_in": 3600,
        }
        r = client.post("/auth/login", json={"email": user["email"], "password": "StrongTenantPassword!123"})
        assert r.status_code == 200, f"precondition failed: tenant login -> {r.status_code} {r.text}"
        yield SimpleNamespace(company=c, client=client, auth=mock_auth)


def _revoke_sessions(sa_env: dict, uid: uuid.UUID):
    with patch("app.services.platform_users.SupabaseAuthService") as supabase:
        response = _client().post(
            f"/superadmin/users/{uid}/revoke-sessions",
            json={"reason": "Force sign-out"},
            headers=sa_env["headers"],
        )
    return response, supabase


def test_refresh_succeeds_before_sessions_are_revoked_control(tenant_login) -> None:
    """Control: proves the refresh cookie is really sent, so the post-revoke 401 cannot be a missing cookie."""
    r = tenant_login.client.post("/auth/refresh")
    assert r.status_code == 200, r.text


def test_revoke_sessions_marks_user_and_signs_out_in_supabase(sa_env, tenant_login) -> None:
    uid = tenant_login.company["uid"]
    assert _user_row(sa_env["engine"], uid)[3] is None

    r, supabase = _revoke_sessions(sa_env, uid)

    assert r.status_code == 200, r.text
    assert r.json()["sessions_revoked_at"] is not None
    assert _user_row(sa_env["engine"], uid)[3] is not None
    supabase.return_value.admin_logout_user.assert_called_once_with(uid)


def test_refresh_fails_after_sessions_are_revoked(sa_env, tenant_login) -> None:
    r_rev, _supabase = _revoke_sessions(sa_env, tenant_login.company["uid"])
    assert r_rev.status_code == 200, f"precondition failed: revoke-sessions -> {r_rev.status_code}"

    r = tenant_login.client.post("/auth/refresh")

    assert r.status_code == 401
    # The revocation branch, not "no refresh cookie" and not an upstream failure:
    assert r.json()["detail"] == "Session has been revoked. Please log in again."


def test_refresh_after_revoke_clears_session_cookies(sa_env, tenant_login) -> None:
    _revoke_sessions(sa_env, tenant_login.company["uid"])

    r = tenant_login.client.post("/auth/refresh")

    cleared = " ".join(r.headers.get_list("set-cookie")).lower()
    settings = get_settings()
    for cookie_name in (settings.auth_access_cookie_name, settings.auth_refresh_cookie_name):
        assert cookie_name.lower() in cleared
    assert "max-age=0" in cleared or "expires=" in cleared


# ---------------------------------------------------------------------------
# Monitoring, system health, security logs (functional behaviour; leak scans are below)
# ---------------------------------------------------------------------------


def test_monitoring_overview_counts_companies_and_storage(sa_env) -> None:
    _seed_company(sa_env, name="Overview Co", slug=f"ov-{uuid.uuid4().hex[:6]}")

    r = _client().get("/superadmin/overview", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["companies_total"] >= 1
    assert r.json()["storage_bytes"] >= 4096


def test_monitoring_workflows_lists_failed_run_with_redacted_error(sa_env) -> None:
    _seed_company(sa_env, name="WF Monitor Co", slug=f"wfm-{uuid.uuid4().hex[:6]}")

    r = _client().get("/superadmin/workflows?days=30", headers=sa_env["headers"])

    assert r.status_code == 200
    failed = r.json()["recent_failed"]
    assert failed
    assert "[redacted]" in (failed[0]["error"] or "")
    assert "secret-leak-sentinel" not in (failed[0]["error"] or "")


def test_monitoring_ai_usage_aggregates_tokens_providers_and_errors(sa_env) -> None:
    _seed_company(sa_env, name="AI Monitor Co", slug=f"aim-{uuid.uuid4().hex[:6]}")

    r = _client().get("/superadmin/ai-usage?days=30", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["total_tokens"] >= 150
    assert "gemini" in {p["key"] for p in r.json()["by_provider"]}
    assert any(e["error_code"] == "AIRateLimitError" for e in r.json()["errors_by_code"])


def test_monitoring_integrations_lists_only_active_providers_without_stripe(sa_env) -> None:
    _seed_company(sa_env, name="Int Monitor Co", slug=f"intm-{uuid.uuid4().hex[:6]}")

    r = _client().get("/superadmin/integrations", headers=sa_env["headers"])

    assert r.status_code == 200
    providers = [p["provider"] for p in r.json()["providers"]]
    assert providers == list(ACTIVE_CONNECTOR_PROVIDERS)
    assert "stripe" not in providers


def test_monitoring_integrations_reports_failing_connection_with_redacted_error(sa_env) -> None:
    _seed_company(sa_env, name="Int Fail Co", slug=f"intf-{uuid.uuid4().hex[:6]}")

    r = _client().get("/superadmin/integrations", headers=sa_env["headers"])

    assert r.status_code == 200
    assert r.json()["failing_connections"]
    assert "secret-leak-sentinel" not in r.text
    assert "sk_live_SENTINEL" not in r.text


def test_monitoring_system_health_reports_all_probes_in_order(sa_env) -> None:
    with (
        patch("app.services.platform_monitoring.celery_app.control.ping", return_value=[]),
        patch("app.api.health.get_redis_client", return_value=MagicMock(ping=MagicMock(return_value=True))),
    ):
        r = _client().get("/superadmin/system-health", headers=sa_env["headers"])

    assert r.status_code == 200
    assert [p["name"] for p in r.json()["probes"]] == [
        "fastapi",
        "supabase_db",
        "supabase_storage",
        "redis",
        "celery",
        "task_queue",
        "scheduler",
    ]


def test_monitoring_security_logs_are_paginated(sa_env) -> None:
    r = _client().get("/superadmin/security-logs?page=1&page_size=25", headers=sa_env["headers"])

    assert r.status_code == 200
    assert "items" in r.json()


# ---------------------------------------------------------------------------
# Secret-leak scan: EVERY Super Admin response (success and error), enforced by a route-coverage check
#
# _seed_company plants sentinels in data the API reads: connection ciphertext + last_error, a failed
# run's error text. If any route echoes them (in a body, a non-cookie header, or hex/base64 form),
# its scenario below fails. test_leak_sweep_covers_every_superadmin_route fails if a route is added
# without a scenario.
# ---------------------------------------------------------------------------

_LEAK_SENTINEL = b"secret-leak-sentinel"


def _leak_needles() -> tuple[str, ...]:
    needles = [_LEAK_SENTINEL.decode(), _LEAK_SENTINEL.hex(), "sk_live_SENTINEL", "eyJhbGci"]
    for pad, start in ((0, 0), (1, 2), (2, 3)):  # base64 of the sentinel at each 3-byte alignment
        needles.append(base64.b64encode(b"\x00" * pad + _LEAK_SENTINEL).decode()[start:-4])
    return tuple(needles)


def _assert_response_has_no_secrets(resp, *, where: str) -> None:
    needles = _leak_needles()
    for needle in needles:
        assert needle not in resp.text, f"{where}: body leaked a secret marker ({needle[:14]}...)"
    for name, value in resp.headers.items():
        if name.lower() == "set-cookie":  # session cookies legitimately carry tokens
            continue
        for needle in needles:
            assert needle not in value, f"{where}: header '{name}' leaked a secret marker ({needle[:14]}...)"
    try:
        payload = resp.json()
    except ValueError:
        return
    _assert_no_secrets(payload, path=where)


@pytest.mark.parametrize(
    "planted",
    [
        pytest.param({"credentials_ciphertext": "x"}, id="forbidden-key"),
        pytest.param({"items": [{"nested": {"refresh_token": "x"}}]}, id="forbidden-key-nested-in-list"),
        pytest.param({"error": "Bearer secret-leak-sentinel"}, id="sentinel-plain"),
        pytest.param({"note": "sk_live_SENTINEL123456"}, id="stripe-live-key"),
        pytest.param({"jwt": "eyJhbGciOiJIUzI1NiJ9.e30.sig"}, id="raw-jwt"),
        pytest.param({"blob": _LEAK_SENTINEL.hex()}, id="sentinel-hex"),
        pytest.param({"blob": base64.b64encode(b"x" + _LEAK_SENTINEL + b"y").decode()}, id="sentinel-base64-offset-1"),
        pytest.param({"blob": base64.b64encode(b"xy" + _LEAK_SENTINEL).decode()}, id="sentinel-base64-offset-2"),
    ],
)
def test_leak_scanner_detects_planted_secrets(planted: dict) -> None:
    """The scanner must fire; otherwise every 'no leak' result below would be meaningless."""
    with pytest.raises(AssertionError):
        _assert_response_has_no_secrets(httpx.Response(200, json=planted), where="planted")


def test_leak_scanner_ignores_set_cookie_and_clean_payloads() -> None:
    clean = httpx.Response(
        200,
        json={"admin": {"email": "a@b.io"}, "expires_in": 900},
        headers={"set-cookie": "opsmind_sa_access=eyJhbGciOi.payload.sig; HttpOnly"},
    )
    _assert_response_has_no_secrets(clean, where="clean")  # must not raise


@dataclass(frozen=True)
class _Sweep:
    sa_env: dict
    client: TestClient
    c: dict


@dataclass(frozen=True)
class _LeakScenario:
    id: str
    covers: tuple[tuple[str, str], ...]
    run: Callable[[_Sweep], list[tuple[str, httpx.Response, int]]]


def _get(template: str, query: str = "", expected: int = 200) -> Callable[[_Sweep], list]:
    def run(s: _Sweep):
        path = template.format(tenant_id=s.c["tid"], user_id=s.c["uid"]) + query
        return [(path, s.client.get(path, headers=s.sa_env["headers"]), expected)]

    return run


def _post_steps(*steps: tuple[str, dict | None, int]) -> Callable[[_Sweep], list]:
    """Run several company-scoped POSTs in order; each step is (suffix, json, expected_status)."""

    def run(s: _Sweep):
        out = []
        for suffix, body, expected in steps:
            path = f"/superadmin/companies/{s.c['tid']}/{suffix}"
            out.append((suffix, s.client.post(path, json=body, headers=s.sa_env["headers"]), expected))
        return out

    return run


def _run_permanent_delete(s: _Sweep):
    soft = s.client.post(
        f"/superadmin/companies/{s.c['tid']}/soft-delete", json={"reason": "Leak sweep"}, headers=s.sa_env["headers"]
    )
    with s.sa_env["engine"].begin() as conn:
        conn.execute(text("UPDATE tenants SET deleted_at = now() - interval '48 hours' WHERE id = :i"), {"i": s.c["tid"]})
    with patch("app.services.platform_companies.delete_storage_objects", return_value=(1, 0)):
        purge = _purge(s.client, s.sa_env, s.c)
    return [("soft-delete", soft, 200), ("permanent-delete", purge, 200)]


def _run_user_actions(s: _Sweep):
    out = []
    with patch("app.services.platform_users.SupabaseAuthService"):
        for suffix in ("disable", "enable", "revoke-sessions"):
            r = s.client.post(
                f"/superadmin/users/{s.c['uid']}/{suffix}", json={"reason": "Leak sweep"}, headers=s.sa_env["headers"]
            )
            out.append((suffix, r, 200))
    return out


def _run_system_health(s: _Sweep):
    with (
        patch("app.services.platform_monitoring.celery_app.control.ping", return_value=[]),
        patch("app.api.health.get_redis_client", return_value=MagicMock(ping=MagicMock(return_value=True))),
    ):
        return [("system-health", s.client.get("/superadmin/system-health", headers=s.sa_env["headers"]), 200)]


def _run_auth_me_and_logout(s: _Sweep):
    me = s.client.get("/superadmin/auth/me", headers=s.sa_env["headers"])
    out = s.client.post("/superadmin/auth/logout", headers=s.sa_env["headers"])
    return [("me", me, 200), ("logout", out, 204)]


def _run_auth_login_and_refresh(s: _Sweep):
    auth_rate_limiter.reset_memory()
    sa_uid, sa_email = s.sa_env["sa_uid"], s.sa_env["sa_email"]
    with patch("app.api.superadmin.auth.SupabaseAuthService") as svc:
        svc.is_user_banned.return_value = False
        svc.return_value.get_admin_user.return_value = {"id": str(sa_uid)}
        svc.return_value.login.return_value = {
            "user": {"id": str(sa_uid), "email": sa_email},
            "access_token": "supa-at",
            "refresh_token": "supa-rt",
        }
        login = s.client.post(
            "/superadmin/auth/login", json={"email": sa_email, "password": "StrongSuperAdminPassword!123"}
        )
        refresh = s.client.post("/superadmin/auth/refresh", headers={"X-Requested-With": "XMLHttpRequest"})
    return [("login", login, 200), ("refresh", refresh, 200)]


def _run_auth_mfa_flow(s: _Sweep):
    from app.core.totp import compute_totp

    auth_rate_limiter.reset_memory()
    setup = s.client.post("/superadmin/auth/mfa/setup", headers=s.sa_env["headers"])
    secret = setup.json()["manual_key"]
    step = int(time.time() // 30)
    confirm = s.client.post(
        "/superadmin/auth/mfa/confirm",
        json={"code": compute_totp(secret, step)},
        headers=s.sa_env["headers"],
    )
    sa_uid, sa_email = s.sa_env["sa_uid"], s.sa_env["sa_email"]
    with patch("app.api.superadmin.auth.SupabaseAuthService") as svc:
        svc.is_user_banned.return_value = False
        svc.return_value.get_admin_user.return_value = {"id": str(sa_uid)}
        svc.return_value.login.return_value = {
            "user": {"id": str(sa_uid), "email": sa_email},
            "access_token": "supa-at",
            "refresh_token": "supa-rt",
        }
        s.client.post(
            "/superadmin/auth/login",
            json={"email": sa_email, "password": "StrongSuperAdminPassword!123"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    verify = s.client.post(
        "/superadmin/auth/mfa/verify",
        json={"code": compute_totp(secret, step + 1)},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    # Use a recovery code for verify? No, step + 1 succeeded; bump last_totp_step back by 1 to test regen
    with s.sa_env["engine"].begin() as conn:
        conn.execute(
            text("UPDATE platform_admins SET mfa_last_totp_step = :st WHERE id = :id"),
            {"st": step, "id": s.sa_env["sa_id"]},
        )
    regen = s.client.post(
        "/superadmin/auth/mfa/recovery-codes/regenerate",
        json={"code": compute_totp(secret, step + 1)},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    return [
        ("mfa-setup", setup, 200),
        ("mfa-confirm", confirm, 200),
        ("mfa-verify", verify, 200),
        ("mfa-regen", regen, 200),
    ]


def _run_auth_sessions_flow(s: _Sweep):
    extra_sid = uuid.uuid4()
    with s.sa_env["engine"].begin() as conn:
        conn.execute(
            text(
                "INSERT INTO platform_admin_sessions (sid, admin_id, current_jti_hash, mfa, expires_at) "
                "VALUES (:sid, :aid, :jh, false, now() + interval '12 hours')"
            ),
            {"sid": extra_sid, "aid": s.sa_env["sa_id"], "jh": "a" * 64},
        )
    listed = s.client.get("/superadmin/auth/sessions", headers=s.sa_env["headers"])
    revoked = s.client.post(
        f"/superadmin/auth/sessions/{extra_sid}/revoke",
        json={"reason": "Leak sweep revoke"},
        headers=s.sa_env["headers"],
    )
    revoked_all = s.client.post(
        "/superadmin/auth/sessions/revoke-all",
        json={"reason": "Leak sweep revoke all", "keep_current": True},
        headers=s.sa_env["headers"],
    )
    return [
        ("sessions-list", listed, 200),
        ("session-revoke", revoked, 200),
        ("sessions-revoke-all", revoked_all, 200),
    ]


def _run_ops_lists(s: _Sweep):
    q = f"?tenant_id={s.c['tid']}"
    out = []
    for path in (f"runs{q}&status=failed", f"workflows{q}", f"connections{q}"):
        resp = s.client.get(f"/superadmin/ops/{path}", headers=s.sa_env["headers"])
        assert resp.json()["total"] >= 1, path
        out.append((path, resp, 200))
    return out


def _run_ops_actions(s: _Sweep):
    with get_platform_session_factory()() as db, db.begin():
        db.get(Run, s.c["run_ok_id"]).status = RunStatus.QUEUED
        db.get(Connection, s.c["conn_id"]).status = ConnectionStatus.HEALTHY
        db.get(WorkflowVersion, s.c["ver_id"]).status = WorkflowVersionStatus.PUBLISHED

    def post(path: str):
        return s.client.post(
            f"/superadmin/ops/{path}", json={"reason": "Leak sweep"}, headers=s.sa_env["headers"]
        )

    with patch("app.workflows.tasks.poll_connector_task.apply_async"):
        out = [
            ("cancel", post(f"runs/{s.c['run_ok_id']}/cancel"), 200),
            ("cancel-again", post(f"runs/{s.c['run_ok_id']}/cancel"), 409),
            ("pause", post(f"workflows/{s.c['wf_id']}/pause"), 200),
            ("pause-again", post(f"workflows/{s.c['wf_id']}/pause"), 409),
            # The seeded definition is invalid; the refusal must not quote it.
            ("resume-refused", post(f"workflows/{s.c['wf_id']}/resume"), 409),
            ("poll", post(f"connections/{s.c['conn_id']}/poll"), 202),
            ("poll-again", post(f"connections/{s.c['conn_id']}/poll"), 429),
        ]
    with get_platform_session_factory()() as db, db.begin():
        db.get(WorkflowVersion, s.c["ver_id"]).pause_reason = "paused by company"
    return [*out, ("resume", post(f"workflows/{s.c['wf_id']}/resume"), 200)]


def _run_ops_ai(s: _Sweep):
    url, headers = "/superadmin/ops/ai-control", s.sa_env["headers"]
    body = {"mode": "groq_first", "reason": "Leak sweep"}
    try:
        return [
            ("get", s.client.get(url, headers=headers), 200),
            ("set", s.client.post(url, json=body, headers=headers), 200),
            ("same", s.client.post(url, json=body, headers=headers), 409),
        ]
    finally:
        s.client.post(url, json={"mode": "default", "reason": "Reset"}, headers=headers)


def _run_ops_storage(s: _Sweep):
    job_id = uuid.uuid4()
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            StorageCleanupJob(
                id=job_id, former_tenant_id=s.c["tid"], path=f"{s.c['tid']}/secret-file-name.pdf",
                status="dead", next_attempt_at=datetime.now(UTC),
            )
        )
    url, headers = "/superadmin/ops/storage-cleanup", s.sa_env["headers"]
    try:
        out = [
            ("list", s.client.get(f"{url}?status=dead", headers=headers), 200),
            ("retry", s.client.post(f"{url}/{job_id}/retry", json={"reason": "Leak sweep"}, headers=headers), 200),
        ]
        assert all(str(job_id) in r.text and "secret-file-name" not in r.text for _, r, _ in out)
        return out
    finally:
        with get_platform_session_factory()() as db, db.begin():
            db.delete(db.get(StorageCleanupJob, job_id))


def _run_alerts(s: _Sweep):
    alert_id = uuid.uuid4()
    now = datetime.now(UTC)
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            PlatformAlert(
                id=alert_id, kind="run_queued_stuck", dedupe_key=f"run_queued_stuck:{s.c['tid']}", severity="warning",
                subject_tenant_id=s.c["tid"], details={"count": 1, "run_ids": [str(s.c["run_ok_id"])]},
                first_seen_at=now, last_seen_at=now,
            )
        )
    url, headers = "/superadmin/alerts", s.sa_env["headers"]
    redis = MagicMock(llen=MagicMock(return_value=0))
    with patch("app.api.health.get_redis_client", return_value=redis):
        summary = s.client.get(f"{url}/summary", headers=headers)
    try:
        return [
            ("list", s.client.get(f"{url}?kind=run_queued_stuck", headers=headers), 200),
            ("summary", summary, 200),
            ("ack", s.client.post(f"{url}/{alert_id}/acknowledge", json={"reason": "Leak sweep"}, headers=headers), 200),
        ]
    finally:
        with get_platform_session_factory()() as db, db.begin():
            db.delete(db.get(PlatformAlert, alert_id))


_LEAK_SCENARIOS = [
    _LeakScenario(
        "alerts",
        (
            ("GET", "/superadmin/alerts"),
            ("GET", "/superadmin/alerts/summary"),
            ("POST", "/superadmin/alerts/{alert_id}/acknowledge"),
        ),
        _run_alerts,
    ),
    _LeakScenario(
        "ops-ai-control",
        (("GET", "/superadmin/ops/ai-control"), ("POST", "/superadmin/ops/ai-control")),
        _run_ops_ai,
    ),
    _LeakScenario(
        "ops-storage",
        (
            ("GET", "/superadmin/ops/storage-cleanup"),
            ("POST", "/superadmin/ops/storage-cleanup/{job_id}/retry"),
        ),
        _run_ops_storage,
    ),
    _LeakScenario(
        "ops-lists",
        (("GET", "/superadmin/ops/runs"), ("GET", "/superadmin/ops/workflows"), ("GET", "/superadmin/ops/connections")),
        _run_ops_lists,
    ),
    _LeakScenario(
        "ops-actions",
        (
            ("POST", "/superadmin/ops/runs/{run_id}/cancel"),
            ("POST", "/superadmin/ops/workflows/{workflow_id}/pause"),
            ("POST", "/superadmin/ops/workflows/{workflow_id}/resume"),
            ("POST", "/superadmin/ops/connections/{connection_id}/poll"),
        ),
        _run_ops_actions,
    ),
    _LeakScenario("auth-login-refresh", (("POST", "/superadmin/auth/login"), ("POST", "/superadmin/auth/refresh")),
                  _run_auth_login_and_refresh),
    _LeakScenario(
        "auth-sessions",
        (
            ("GET", "/superadmin/auth/sessions"),
            ("POST", "/superadmin/auth/sessions/{sid}/revoke"),
            ("POST", "/superadmin/auth/sessions/revoke-all"),
        ),
        _run_auth_sessions_flow,
    ),
    _LeakScenario(
        "auth-mfa-flow",
        (
            ("POST", "/superadmin/auth/mfa/setup"),
            ("POST", "/superadmin/auth/mfa/confirm"),
            ("POST", "/superadmin/auth/mfa/verify"),
            ("POST", "/superadmin/auth/mfa/recovery-codes/regenerate"),
        ),
        _run_auth_mfa_flow,
    ),
    _LeakScenario("auth-me-logout", (("GET", "/superadmin/auth/me"), ("POST", "/superadmin/auth/logout")),
                  _run_auth_me_and_logout),
    _LeakScenario("companies-list", (("GET", "/superadmin/companies"),), _get("/superadmin/companies")),
    _LeakScenario("company-detail", (("GET", "/superadmin/companies/{tenant_id}"),),
                  _get("/superadmin/companies/{tenant_id}")),
    _LeakScenario("company-members", (("GET", "/superadmin/companies/{tenant_id}/members"),),
                  _get("/superadmin/companies/{tenant_id}/members")),
    _LeakScenario("company-departments", (("GET", "/superadmin/companies/{tenant_id}/departments"),),
                  _get("/superadmin/companies/{tenant_id}/departments")),
    _LeakScenario("company-stats", (("GET", "/superadmin/companies/{tenant_id}/stats"),),
                  _get("/superadmin/companies/{tenant_id}/stats")),
    _LeakScenario(
        "company-suspend-reactivate",
        (("POST", "/superadmin/companies/{tenant_id}/suspend"), ("POST", "/superadmin/companies/{tenant_id}/reactivate")),
        _post_steps(("suspend", {"reason": "Leak sweep"}, 200), ("reactivate", {"reason": "Leak sweep"}, 200)),
    ),
    _LeakScenario(
        "company-soft-delete-restore",
        (("POST", "/superadmin/companies/{tenant_id}/soft-delete"), ("POST", "/superadmin/companies/{tenant_id}/restore")),
        _post_steps(("soft-delete", {"reason": "Leak sweep"}, 200), ("restore", None, 200)),
    ),
    _LeakScenario(
        "company-permanent-delete",
        (("POST", "/superadmin/companies/{tenant_id}/permanent-delete"),),
        _run_permanent_delete,
    ),
    _LeakScenario("users-list", (("GET", "/superadmin/users"),), _get("/superadmin/users")),
    _LeakScenario("user-detail", (("GET", "/superadmin/users/{user_id}"),), _get("/superadmin/users/{user_id}")),
    _LeakScenario(
        "user-disable-enable-revoke",
        (
            ("POST", "/superadmin/users/{user_id}/disable"),
            ("POST", "/superadmin/users/{user_id}/enable"),
            ("POST", "/superadmin/users/{user_id}/revoke-sessions"),
        ),
        _run_user_actions,
    ),
    _LeakScenario("overview", (("GET", "/superadmin/overview"),), _get("/superadmin/overview")),
    _LeakScenario("workflows", (("GET", "/superadmin/workflows"),), _get("/superadmin/workflows", "?days=30")),
    _LeakScenario("ai-usage", (("GET", "/superadmin/ai-usage"),), _get("/superadmin/ai-usage", "?days=30")),
    _LeakScenario("integrations", (("GET", "/superadmin/integrations"),), _get("/superadmin/integrations")),
    _LeakScenario("system-health", (("GET", "/superadmin/system-health"),), _run_system_health),
    _LeakScenario("security-logs", (("GET", "/superadmin/security-logs"),),
                  _get("/superadmin/security-logs", "?page=1&page_size=25")),
]


@pytest.mark.parametrize("scenario", _LEAK_SCENARIOS, ids=lambda s: s.id)
def test_superadmin_success_responses_do_not_leak_secrets(sa_env, scenario: _LeakScenario) -> None:
    sweep = _Sweep(sa_env, _client(), _seed_company(sa_env, name="Leak Co", slug=f"leak-{uuid.uuid4().hex[:6]}"))

    results = scenario.run(sweep)

    assert results, "scenario produced no responses"
    for label, resp, expected_status in results:
        where = f"{scenario.id}/{label}"
        assert resp.status_code == expected_status, f"{where}: {resp.status_code} {resp.text[:200]}"
        _assert_response_has_no_secrets(resp, where=where)


def test_leak_sweep_covers_every_superadmin_route() -> None:
    covered = {route for scenario in _LEAK_SCENARIOS for route in scenario.covers}
    actual = _superadmin_routes()
    assert actual - covered == set(), f"Super Admin routes with no leak-scan scenario: {sorted(actual - covered)}"
    assert covered - actual == set(), f"Scenarios reference routes that do not exist: {sorted(covered - actual)}"


@dataclass(frozen=True)
class _ErrorCase:
    id: str
    expected: int
    run: Callable[[_Sweep, str], httpx.Response]


def _hdr(s: _Sweep) -> dict:
    return s.sa_env["headers"]


def _purge_wrong_slug(s: _Sweep, _secret: str):
    _soft_delete(s.client, s.sa_env, s.c)
    return _purge(s.client, s.sa_env, s.c, confirm_slug="wrong-slug")


_ERROR_CASES = [
    _ErrorCase("anonymous-401", 401,
               lambda s, _t: s.client.get("/superadmin/companies", headers={"X-Requested-With": "XMLHttpRequest"})),
    _ErrorCase("tenant-token-403", 403,
               lambda s, t: s.client.get("/superadmin/companies", headers={
                   "Authorization": "Bearer " + _make_tenant_jwt(user_id=s.c["uid"], email=str(s.c["email"]), secret=t),
                   "X-Requested-With": "XMLHttpRequest"})),
    _ErrorCase("unknown-company-404", 404,
               lambda s, _t: s.client.get(f"/superadmin/companies/{uuid.uuid4()}", headers=_hdr(s))),
    _ErrorCase("unknown-user-404", 404,
               lambda s, _t: s.client.get(f"/superadmin/users/{uuid.uuid4()}", headers=_hdr(s))),
    _ErrorCase("reactivate-active-409", 409,
               lambda s, _t: s.client.post(f"/superadmin/companies/{s.c['tid']}/reactivate", headers=_hdr(s))),
    _ErrorCase("purge-active-company-409", 409, lambda s, _t: _purge(s.client, s.sa_env, s.c)),
    _ErrorCase("purge-wrong-slug-422", 422, _purge_wrong_slug),
    _ErrorCase("purge-empty-body-422", 422,
               lambda s, _t: s.client.post(f"/superadmin/companies/{s.c['tid']}/permanent-delete", json={},
                                           headers=_hdr(s))),
    _ErrorCase("target-superadmin-403", 403,
               lambda s, _t: s.client.post(f"/superadmin/users/{s.sa_env['sa_uid']}/disable", headers=_hdr(s))),
    _ErrorCase("role-change-405", 405,
               lambda s, _t: s.client.patch(f"/superadmin/users/{s.c['uid']}", json={"role": "x"}, headers=_hdr(s))),
]


@pytest.mark.parametrize("case", _ERROR_CASES, ids=lambda c: c.id)
def test_superadmin_error_responses_do_not_leak_secrets(sa_env, tenant_jwt_secret, case: _ErrorCase) -> None:
    sweep = _Sweep(sa_env, _client(), _seed_company(sa_env, name="Err Co", slug=f"err-{uuid.uuid4().hex[:6]}"))

    resp = case.run(sweep, tenant_jwt_secret)

    assert resp.status_code == case.expected, f"{case.id}: {resp.status_code} {resp.text[:200]}"
    _assert_response_has_no_secrets(resp, where=case.id)
