"""Regression tests for the Sprint 0 audit fixes (P0/P1 items).

These use in-memory fakes and mocks, so they exercise the decision logic without network calls.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.ai.exceptions import AIProviderUnavailableError, AIUsageLimitExceededError
from app.connectors import crypto
from app.connectors.base import ConnectionStatus, TokenSet
from app.connectors.errors import ManagedByComposio
from app.connectors.ingestion import ConnectionState, is_composio_managed_token, poll_connection
from app.connectors.testing.fake import FakeConnector
from app.connectors.testing.memory_repo import InMemoryConnectionRepo
from app.db.enums import Plan, SubscriptionStatus
from app.services import billing as billing_svc
from app.workflows.actions import ActionDispatcher

# ---------------------------------------------------------------------------
# F3-14: Composio-managed connections must never go through the direct-OAuth poller
# ---------------------------------------------------------------------------


def _keyring() -> crypto.KeyRing:
    return crypto.KeyRing.from_dict({"k1": os.urandom(32)}, "k1")


def test_is_composio_managed_token() -> None:
    assert is_composio_managed_token("composio_managed:ca_123")
    assert not is_composio_managed_token("ya29.real-google-token")
    assert not is_composio_managed_token(None)
    assert not is_composio_managed_token("")


def test_poll_connection_refuses_composio_token_without_touching_status() -> None:
    keyring = _keyring()
    repo = InMemoryConnectionRepo()
    tenant_id, conn_id = str(uuid.uuid4()), str(uuid.uuid4())
    ct, kid = crypto.encrypt(
        TokenSet(access_token="composio_managed:ca_123").to_dict(),
        tenant_id=tenant_id,
        connection_id=conn_id,
        keyring=keyring,
    )
    repo.add(
        ConnectionState(
            id=conn_id,
            tenant_id=tenant_id,
            provider="gmail",
            status=ConnectionStatus.CONNECTED,
            credentials_ciphertext=ct,
            credentials_key_id=kid,
            sync_cursor=None,
        )
    )
    connector = FakeConnector()
    connector.reject_refresh = True  # the old path would end in NEEDS_REAUTH

    with pytest.raises(ManagedByComposio):
        asyncio.run(poll_connection(repo, connector, keyring, conn_id))

    assert repo.conns[conn_id].status == ConnectionStatus.CONNECTED
    assert repo.last_error.get(conn_id) is None
    assert repo.events == {}
    assert conn_id not in repo.locked  # lock released


def test_poll_connector_task_routes_composio_rows_to_composio_path() -> None:
    from sqlalchemy import create_engine, delete
    from sqlalchemy.orm import Session

    from app.core.config import get_settings
    from app.db.enums import Region, TenantStatus
    from app.db.models import Tenant
    from app.workflows import tasks

    tid, cid = uuid.uuid4(), uuid.uuid4()
    owner_engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    with Session(owner_engine) as s, s.begin():
        s.add(
            Tenant(
                id=tid,
                name="S0 Route Test",
                slug=f"s0-route-{tid.hex[:8]}",
                region=Region.US,
                status=TenantStatus.ACTIVE,
            )
        )
    svc = MagicMock()
    try:
        with (
            patch("app.api.v1.connectors._build_service", return_value=svc),
            patch.object(tasks, "_run_coroutine_sync", side_effect=ManagedByComposio("managed")),
            patch.object(tasks, "_poll_composio_managed_connection", return_value={"managed_by": "composio"}) as composio_path,
            patch("app.services.department.pause_workflows_for_connection") as pause,
        ):
            out = tasks.poll_connector_task.run(str(tid), str(cid))

        assert out == {"managed_by": "composio"}
        composio_path.assert_called_once_with(tid, cid)
        pause.assert_not_called()
    finally:
        with Session(owner_engine) as s, s.begin():
            s.execute(delete(Tenant).where(Tenant.id == tid))
        owner_engine.dispose()


# ---------------------------------------------------------------------------
# F3-15 resolved by removal: Stripe is no longer a connector (billing is unaffected)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "slug", ["STRIPE_CREATE_REFUND", "STRIPE_CREATE_PAYOUT", "STRIPE_LIST_CHARGES", "stripe_retrieve_customer"]
)
def test_composio_stripe_tools_are_not_allowlisted(slug: str) -> None:
    assert ActionDispatcher.is_composio_tool_allowed(slug) is False


def test_composio_execute_rejects_stripe_before_any_db_or_network_call() -> None:
    from app.workflows.actions import ActionError

    db = MagicMock()
    with (
        patch("app.services.composio_service.execute_tool") as execute_tool,
        pytest.raises(ActionError, match="allowlist"),
    ):
        ActionDispatcher.dispatch_composio(
            db,
            tenant_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            tool_slug="STRIPE_CREATE_REFUND",
            arguments={"charge": "ch_1"},
            run_id=uuid.uuid4(),
        )
    execute_tool.assert_not_called()
    db.add.assert_not_called()


def test_stripe_connector_and_actions_are_gone() -> None:
    import importlib.util

    from app.connectors.registry import list_providers
    from app.services.composio_service import PROVIDER_TO_TOOLKIT
    from app.workflows.action_registry import ACTION_REGISTRY, execute_registered_action

    assert importlib.util.find_spec("app.connectors.stripe") is None
    assert "stripe" not in list_providers()
    assert "stripe" not in PROVIDER_TO_TOOLKIT
    assert not [k for k in ACTION_REGISTRY if k.startswith("stripe.")]

    # A leftover stripe.* node in an old workflow version fails as not_available and never dispatches.
    with patch("app.workflows.actions.ActionDispatcher.dispatch") as dispatch:
        res = execute_registered_action(
            MagicMock(),
            tenant_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            idempotency_run_id=uuid.uuid4(),
            run_step_id=None,
            node_id="refund_1",
            action_key="stripe.create_refund",
            params={"charge": "ch_1"},
            context={},
        )
    dispatch.assert_not_called()
    assert res.success is False
    assert "not_available" in (res.error or "")


# ---------------------------------------------------------------------------
# F1-02: background execute must queue only (no synchronous fallback run)
# ---------------------------------------------------------------------------


def test_background_execute_returns_202_and_never_runs_inline() -> None:
    from app.api.v1 import runs as runs_api
    from app.schemas.run import RunTriggerRequest

    tc = MagicMock()
    tc.tenant_id = uuid.uuid4()
    wf = MagicMock(id=uuid.uuid4(), department_id=uuid.uuid4(), archived_at=None)
    ver = MagicMock(id=uuid.uuid4())
    tc.db.scalar.side_effect = [wf, ver]

    task = MagicMock()
    task.apply_async.return_value = MagicMock(id="task-123")
    with (
        patch.object(runs_api.department_service, "check_department_access"),
        patch("app.workflows.tasks.execute_workflow_run_task", task),
        patch.object(runs_api, "execute_department_run", side_effect=AssertionError("ran inline")),
    ):
        resp = runs_api.trigger_workflow_run(wf.id, RunTriggerRequest(input_data={"x": 1}), tc, background=True)

    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 202
    task.apply_async.assert_called_once()
    tc.db.add.assert_not_called()


def test_background_execute_broker_down_is_503_not_sync_run() -> None:
    from app.api.v1 import runs as runs_api
    from app.schemas.run import RunTriggerRequest

    tc = MagicMock()
    tc.db.scalar.side_effect = [MagicMock(department_id=uuid.uuid4(), archived_at=None), MagicMock()]
    task = MagicMock()
    task.apply_async.side_effect = ConnectionError("broker down")
    with (
        patch.object(runs_api.department_service, "check_department_access"),
        patch("app.workflows.tasks.execute_workflow_run_task", task),
        patch.object(runs_api, "execute_department_run", side_effect=AssertionError("ran inline")),
        pytest.raises(HTTPException) as exc_info,
    ):
        runs_api.trigger_workflow_run(uuid.uuid4(), RunTriggerRequest(), tc, background=True)
    assert exc_info.value.status_code == 503


# ---------------------------------------------------------------------------
# F3-03 / F3-08: billing must not grant a paid plan for inactive subscriptions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("active", SubscriptionStatus.ACTIVE),
        ("trialing", SubscriptionStatus.ACTIVE),
        ("past_due", SubscriptionStatus.PAST_DUE),
        ("unpaid", SubscriptionStatus.INCOMPLETE),
        ("paused", SubscriptionStatus.INCOMPLETE),
        ("some_future_status", SubscriptionStatus.INCOMPLETE),
        (None, SubscriptionStatus.INCOMPLETE),
        ("canceled", SubscriptionStatus.CANCELED),
    ],
)
def test_stripe_status_mapping_fails_closed(raw, expected) -> None:
    assert billing_svc.map_stripe_status(raw) is expected


def _verify_ctx(tenant_id: uuid.UUID) -> MagicMock:
    ctx = MagicMock()
    ctx.tenant_id = tenant_id
    ctx.user = MagicMock(id=uuid.uuid4())
    return ctx


def _session_obj(tenant_id: uuid.UUID, sub_status: str) -> MagicMock:
    obj = MagicMock()
    obj.to_dict.return_value = {
        "metadata": {"tenant_id": str(tenant_id), "plan": "pro"},
        "payment_status": "paid",
        "customer": "cus_1",
        "subscription": {"id": "sub_1", "status": sub_status, "items": {"data": []}},
    }
    return obj


def test_verify_session_replay_after_cancellation_is_rejected() -> None:
    from app.api.v1 import billing as billing_api

    tid = uuid.uuid4()
    with (
        patch.object(billing_api.billing_svc, "require_stripe_configured"),
        patch.object(billing_api.stripe.checkout.Session, "retrieve", return_value=_session_obj(tid, "canceled")),
        patch.object(billing_api.billing_svc, "sync_subscription_to_db") as sync,
        pytest.raises(HTTPException) as exc_info,
    ):
        billing_api.verify_checkout_session(billing_api.VerifySessionRequest(session_id="cs_old"), _verify_ctx(tid))
    assert exc_info.value.status_code == 409
    sync.assert_not_called()


def test_verify_session_active_subscription_syncs_plan() -> None:
    from app.api.v1 import billing as billing_api

    tid = uuid.uuid4()
    with (
        patch.object(billing_api.billing_svc, "require_stripe_configured"),
        patch.object(billing_api.stripe.checkout.Session, "retrieve", return_value=_session_obj(tid, "active")),
        patch.object(billing_api.billing_svc, "sync_subscription_to_db") as sync,
        patch.object(billing_api, "get_billing_status", return_value="status"),
    ):
        out = billing_api.verify_checkout_session(billing_api.VerifySessionRequest(session_id="cs_new"), _verify_ctx(tid))
    assert out == "status"
    kwargs = sync.call_args.kwargs
    assert kwargs["sub_status"] == SubscriptionStatus.ACTIVE
    assert kwargs["plan"] == Plan.PRO
    assert kwargs["stripe_subscription_id"] == "sub_1"


# ---------------------------------------------------------------------------
# F3-01 / F3-06: AI spend is metered and budget checks fail closed
# ---------------------------------------------------------------------------


def test_ai_free_tier_mode_defaults_off() -> None:
    from app.core.config import Settings

    assert Settings.model_fields["ai_free_tier_mode"].default is False


def test_usage_is_priced_when_free_tier_mode_off() -> None:
    from app.ai.usage.usage_tracker import UsageTracker

    with patch("app.ai.usage.usage_tracker.get_settings") as gs:
        gs.return_value = MagicMock(ai_free_tier_mode=False, ai_default_monthly_budget_usd=5.0)
        cost, _estimated, _rec = UsageTracker.record_usage(
            tenant_id=uuid.uuid4(),
            provider="gemini",
            model="gemini-2.5-flash",
            task_type="summarize",
            prompt_tokens=100_000,
            completion_tokens=100_000,
            latency_ms=10,
            db=None,
            enforce_limit=False,
        )
    assert cost > Decimal("0")


def _ai_service_and_node():
    from app.ai.services.dept_ai_service import AiContext, DepartmentAiService
    from app.workflows.definition import AINode

    return DepartmentAiService(providers={}), AiContext(tenant_id=uuid.uuid4()), AINode(id="n1", task="summarize")


def test_budget_check_error_fails_closed() -> None:
    svc, ctx, node = _ai_service_and_node()
    db = MagicMock()
    db.scalar.side_effect = ["default", 0, 0]  # AI mode, then token counts
    with (
        patch("app.ai.services.dept_ai_service.UsageTracker.check_budget", side_effect=RuntimeError("db down")),
        pytest.raises(AIProviderUnavailableError),
    ):
        asyncio.run(svc.run(db, ctx, "summarize", "hello", node))


def test_token_limit_raises_usage_limit_error() -> None:
    svc, ctx, node = _ai_service_and_node()
    db = MagicMock()
    db.scalar.side_effect = ["default", 10**12]  # AI mode, then the daily token count
    with pytest.raises(AIUsageLimitExceededError):
        asyncio.run(svc.run(db, ctx, "summarize", "hello", node))


# ---------------------------------------------------------------------------
# F3-14 runtime: 10 beat poll cycles against the real test DB leave a Composio-managed
# connection HEALTHY, dedupe its events, and never take the direct-OAuth path.
# ---------------------------------------------------------------------------


def test_ten_beat_poll_cycles_keep_composio_connection_healthy_on_real_db(monkeypatch) -> None:
    from sqlalchemy import create_engine, delete, func, select
    from sqlalchemy.orm import Session

    from app.api.v1 import connectors as connectors_api
    from app.core.config import get_settings
    from app.db.enums import ConnectionStatus as DbConnectionStatus
    from app.db.enums import Region
    from app.db.models import Connection, Event, Tenant
    from app.workflows import tasks as wf_tasks

    # The poll task builds the real ConnectionService, which needs an OAuth state secret.
    monkeypatch.setenv("OAUTH_STATE_SECRET", "sprint0-runtime-test-secret-32-bytes!!")
    get_settings.cache_clear()
    connectors_api._build_service.cache_clear()
    settings = get_settings()
    keyring = crypto.KeyRing.from_env(
        {
            "CONNECTOR_ENCRYPTION_KEYS": settings.connector_encryption_keys,
            "CONNECTOR_ENCRYPTION_CURRENT_KEY_ID": settings.connector_encryption_current_key_id,
        }
    )
    tenant_id, conn_id = uuid.uuid4(), uuid.uuid4()
    ct, kid = crypto.encrypt(
        TokenSet(access_token="composio_managed:ca_runtime").to_dict(),
        tenant_id=str(tenant_id),
        connection_id=str(conn_id),
        keyring=keyring,
    )
    owner_engine = create_engine(settings.database_url, pool_pre_ping=True)
    with Session(owner_engine) as s, s.begin():
        s.add(Tenant(id=tenant_id, name="S0 Composio", slug=f"s0-composio-{tenant_id.hex[:8]}", region=Region.US))
        s.flush()
        s.add(
            Connection(
                id=conn_id,
                tenant_id=tenant_id,
                provider="gmail",
                display_name="Composio Gmail",
                external_account_id="ca_runtime",
                status=DbConnectionStatus.HEALTHY,
                credentials_ciphertext=ct.encode("ascii"),
                credentials_key_id=kid,
            )
        )

    events = [
        {"external_id": "msg-1", "event_type": "gmail.message_received", "payload": {"subject": "a"}},
        {"external_id": "msg-2", "event_type": "gmail.message_received", "payload": {"subject": "b"}},
    ]
    try:
        with (
            patch("app.services.composio_service.is_composio_configured", return_value=True),
            patch("app.services.composio_service.fetch_provider_events", return_value=events) as fetch,
            patch.object(wf_tasks.run_department_workflow_task, "delay") as enqueue,
            patch("app.connectors.httpx_client.HttpxClient.request", side_effect=AssertionError("direct OAuth HTTP")),
        ):
            results = [wf_tasks.poll_connector_task.run(str(tenant_id), str(conn_id)) for _ in range(10)]

        assert fetch.call_count == 10
        assert all(r.get("managed_by") == "composio" for r in results)
        assert results[0]["inserted_events"] == 2
        assert all(r["inserted_events"] == 0 for r in results[1:])
        enqueue.assert_not_called()  # no active workflow subscribes to these events

        with Session(owner_engine) as s:
            conn = s.get(Connection, conn_id)
            assert conn.status == DbConnectionStatus.HEALTHY
            assert conn.last_error is None
            assert conn.last_health_check_at is not None
            n_events = s.scalar(select(func.count()).select_from(Event).where(Event.connection_id == conn_id))
            assert n_events == 2
    finally:
        with Session(owner_engine) as s, s.begin():
            s.execute(delete(Event).where(Event.tenant_id == tenant_id))
            s.execute(delete(Connection).where(Connection.tenant_id == tenant_id))
            s.execute(delete(Tenant).where(Tenant.id == tenant_id))
        owner_engine.dispose()
        monkeypatch.delenv("OAUTH_STATE_SECRET", raising=False)
        get_settings.cache_clear()
        connectors_api._build_service.cache_clear()


# ---------------------------------------------------------------------------
# F1-06 / F1-07 / F1-05: production configuration fails fast and hides API docs
# ---------------------------------------------------------------------------


def test_production_settings_require_core_secrets() -> None:
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError) as exc:
        Settings(
            _env_file=None,
            environment="production",
            auth_cookie_secure=True,
            database_url="postgresql+psycopg://u:p@db/x",
            app_database_url="",
            supabase_url="https://example.supabase.co",
            oauth_state_secret="",
            connector_encryption_keys="",
            connector_encryption_current_key_id="",
            auth_payload_rsa_private_key="",
        )
    msg = str(exc.value)
    for name in (
        "APP_DATABASE_URL",
        "OAUTH_STATE_SECRET",
        "CONNECTOR_ENCRYPTION_KEYS",
        "CONNECTOR_ENCRYPTION_CURRENT_KEY_ID",
        "AUTH_PAYLOAD_RSA_PRIVATE_KEY",
    ):
        assert name in msg


def test_production_app_does_not_expose_api_docs() -> None:
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app

    prod = get_settings().model_copy(update={"environment": "production"})
    client = TestClient(create_app(settings_override=prod))
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path
