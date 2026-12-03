from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.db.enums import Plan, SubscriptionStatus
from app.services import billing as billing_svc


def test_stripe_mode_detection(monkeypatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_12345")
    billing_svc.get_settings.cache_clear()
    assert billing_svc.get_stripe_mode() == "test"

    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_99999")
    billing_svc.get_settings.cache_clear()
    assert billing_svc.get_stripe_mode() == "live"

    monkeypatch.setenv("STRIPE_SECRET_KEY", "")
    billing_svc.get_settings.cache_clear()
    assert billing_svc.get_stripe_mode() == "unconfigured"
    billing_svc.get_settings.cache_clear()


def test_plan_limits_matrix():
    free = billing_svc.get_plan_limits(Plan.FREE)
    assert (free.display_name, free.max_active_workflows, free.max_members, free.max_monthly_runs) == (
        "Free",
        3,
        3,
        100,
    )
    assert free.monthly_ai_cost_cap_usd == Decimal("5.0000")

    pro = billing_svc.get_plan_limits(Plan.STARTER)
    assert (pro.display_name, pro.max_active_workflows, pro.max_members, pro.max_monthly_runs) == (
        "Pro",
        15,
        15,
        2500,
    )

    adv = billing_svc.get_plan_limits(Plan.PRO)
    assert (adv.display_name, adv.max_active_workflows, adv.max_members, adv.max_monthly_runs) == (
        "Advance",
        None,
        None,
        None,
    )
    assert adv.monthly_ai_cost_cap_usd == Decimal("250.0000")


def test_enforce_plan_limit_blocks_free_and_allows_advance():
    tid = uuid.uuid4()
    db = MagicMock()
    tenant = MagicMock(plan=Plan.FREE)
    db.get.return_value = tenant

    with patch.object(
        billing_svc,
        "get_usage_summary",
        return_value={
            "active_workflows": 3,
            "members": 3,
            "active_members": 2,
            "pending_invitations": 1,
            "monthly_runs": 100,
            "monthly_ai_spend_usd": 1.0,
        },
    ):
        for resource in ("members", "active_workflows", "monthly_runs"):
            with pytest.raises(HTTPException) as exc:
                billing_svc.enforce_plan_limit(db, tid, resource)
            assert exc.value.status_code == 402

        # Advance (Plan.PRO) has unlimited quotas -> must not raise
        tenant.plan = Plan.PRO
        for resource in ("members", "active_workflows", "monthly_runs"):
            billing_svc.enforce_plan_limit(db, tid, resource)


def test_deleted_stripe_customer_auto_heals():
    db = MagicMock()
    existing_sub = MagicMock(stripe_customer_id="cus_deleted_old")
    db.scalar.return_value = existing_sub
    tenant = MagicMock(id=uuid.uuid4(), name="Acme", slug="acme")

    deleted_obj = MagicMock()
    deleted_obj.to_dict.return_value = {"id": "cus_deleted_old", "deleted": True}
    created_obj = MagicMock(id="cus_fresh_new")

    with (
        patch.object(billing_svc.stripe.Customer, "retrieve", return_value=deleted_obj),
        patch.object(billing_svc.stripe.Customer, "create", return_value=created_obj) as mock_create,
    ):
        cid = billing_svc.get_or_create_stripe_customer(db, tenant=tenant, email="owner@acme.io")
        assert cid == "cus_fresh_new"
        assert existing_sub.stripe_customer_id == "cus_fresh_new"
        mock_create.assert_called_once()


def test_webhook_idempotency_and_customer_deleted():
    tid = uuid.uuid4()
    db = MagicMock()
    # First call: ON CONFLICT DO NOTHING RETURNING returns None -> duplicate -> short-circuit
    db.scalar.return_value = None
    with patch.object(billing_svc, "set_rls_context"):
        res = billing_svc.process_stripe_webhook_event(
            db,
            {
                "id": "evt_dup_123",
                "type": "checkout.session.completed",
                "data": {"object": {"metadata": {"tenant_id": str(tid), "plan": "starter"}}},
            },
        )
        assert res["already_processed"] is True
        assert res["duplicate"] is True

    # customer.deleted event resets tenant to Free & clears Stripe IDs
    db.scalar.side_effect = ["evt_cust_del_1", None]
    with (
        patch.object(billing_svc, "set_rls_context"),
        patch.object(billing_svc, "sync_subscription_to_db") as mock_sync,
    ):
        res2 = billing_svc.process_stripe_webhook_event(
            db,
            {
                "id": "evt_cust_del_1",
                "type": "customer.deleted",
                "data": {"object": {"id": "cus_old", "object": "customer", "metadata": {"tenant_id": str(tid)}}},
            },
        )
        assert res2["event_type"] == "customer.deleted"
        mock_sync.assert_called_once()
        kwargs = mock_sync.call_args.kwargs
        assert kwargs["plan"] == Plan.FREE
        assert kwargs["sub_status"] == SubscriptionStatus.CANCELED
        assert kwargs["clear_stripe_ids"] is True


def _make_billing_ctx(*, tenant_id: uuid.UUID | None = None) -> MagicMock:
    ctx = MagicMock()
    ctx.tenant_id = tenant_id or uuid.uuid4()
    ctx.user = MagicMock(id=uuid.uuid4(), email="owner@acme.io")
    ctx.db = MagicMock()
    ctx.db.get.return_value = MagicMock(id=ctx.tenant_id, name="Acme", slug="acme", plan=Plan.FREE)
    return ctx


def test_create_checkout_session_new_subscription():
    from app.api.v1 import billing as billing_api

    ctx = _make_billing_ctx()
    ctx.db.scalar.return_value = None
    session_obj = MagicMock(url="https://checkout.stripe.com/pay/cs_test_1", id="cs_test_1")

    with (
        patch.object(
            billing_svc,
            "require_stripe_configured",
            return_value=("sk_test_123", {Plan.STARTER: "price_starter", Plan.PRO: "price_pro"}),
        ),
        patch.object(billing_svc, "get_or_create_stripe_customer", return_value="cus_123"),
        patch.object(billing_api.stripe.checkout.Session, "create", return_value=session_obj) as mock_create,
    ):
        res = billing_api.create_checkout_session(
            billing_api.CheckoutSessionRequest(plan="pro"), ctx
        )

    assert res["checkout_url"] == "https://checkout.stripe.com/pay/cs_test_1"
    assert res["session_id"] == "cs_test_1"
    mock_create.assert_called_once()


def test_create_checkout_session_upgrades_existing_active_subscription():
    from app.api.v1 import billing as billing_api

    ctx = _make_billing_ctx()
    ctx.db.scalar.return_value = MagicMock(stripe_subscription_id="sub_active_1")

    retrieved_sub = MagicMock()
    retrieved_sub.to_dict.return_value = {
        "id": "sub_active_1",
        "status": "active",
        "items": {"data": [{"id": "si_123"}]},
    }
    modified_sub = MagicMock()
    modified_sub.to_dict.return_value = {
        "id": "sub_active_1",
        "status": "trialing",
        "cancel_at_period_end": False,
        "current_period_start": 1700000000,
        "current_period_end": 1702592000,
    }

    with (
        patch.object(
            billing_svc,
            "require_stripe_configured",
            return_value=("sk_test_123", {Plan.STARTER: "price_starter", Plan.PRO: "price_pro"}),
        ),
        patch.object(billing_svc, "get_or_create_stripe_customer", return_value="cus_123"),
        patch.object(billing_api.stripe.Subscription, "retrieve", return_value=retrieved_sub),
        patch.object(billing_api.stripe.Subscription, "modify", return_value=modified_sub) as mock_modify,
        patch.object(billing_svc, "sync_subscription_to_db") as mock_sync,
    ):
        res = billing_api.create_checkout_session(
            billing_api.CheckoutSessionRequest(plan="advance"), ctx
        )

    assert res["mode"] == "updated"
    assert res["session_id"] == "sub_active_1"
    mock_modify.assert_called_once()
    mock_sync.assert_called_once()
    assert mock_sync.call_args.kwargs["sub_status"] == SubscriptionStatus.ACTIVE


def test_create_checkout_session_falls_back_when_existing_sub_missing_or_canceled():
    import stripe as stripe_sdk

    from app.api.v1 import billing as billing_api

    ctx = _make_billing_ctx()
    ctx.db.scalar.return_value = MagicMock(stripe_subscription_id="sub_stale_1")
    session_obj = MagicMock(url="https://checkout.stripe.com/pay/cs_test_2", id="cs_test_2")

    with (
        patch.object(
            billing_svc,
            "require_stripe_configured",
            return_value=("sk_test_123", {Plan.STARTER: "price_starter", Plan.PRO: "price_pro"}),
        ),
        patch.object(billing_svc, "get_or_create_stripe_customer", return_value="cus_123"),
        patch.object(
            billing_api.stripe.Subscription,
            "retrieve",
            side_effect=stripe_sdk.InvalidRequestError("No such subscription", "id"),
        ),
        patch.object(billing_api.stripe.checkout.Session, "create", return_value=session_obj) as mock_create,
    ):
        res = billing_api.create_checkout_session(
            billing_api.CheckoutSessionRequest(plan="starter"), ctx
        )

    assert res["session_id"] == "cs_test_2"
    mock_create.assert_called_once()

    # Also falls back if remote subscription status is canceled
    canceled_sub = MagicMock()
    canceled_sub.to_dict.return_value = {
        "id": "sub_stale_1",
        "status": "canceled",
        "items": {"data": [{"id": "si_123"}]},
    }
    with (
        patch.object(
            billing_svc,
            "require_stripe_configured",
            return_value=("sk_test_123", {Plan.STARTER: "price_starter", Plan.PRO: "price_pro"}),
        ),
        patch.object(billing_svc, "get_or_create_stripe_customer", return_value="cus_123"),
        patch.object(billing_api.stripe.Subscription, "retrieve", return_value=canceled_sub),
        patch.object(billing_api.stripe.checkout.Session, "create", return_value=session_obj) as mock_create_2,
    ):
        res2 = billing_api.create_checkout_session(
            billing_api.CheckoutSessionRequest(plan="pro"), ctx
        )

    assert res2["session_id"] == "cs_test_2"
    mock_create_2.assert_called_once()
