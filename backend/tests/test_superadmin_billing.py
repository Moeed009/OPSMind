from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.core.rate_limit import auth_rate_limiter
from app.core.superadmin_security import encode_superadmin_access_token
from app.db.enums import (
    ConnectionStatus,
    Plan,
    Region,
    Role,
    SubscriptionStatus,
    TenantStatus,
)
from app.db.models import (
    BillingInvoice,
    Connection,
    Membership,
    Subscription,
    Tenant,
    User,
)
from app.db.platform_session import get_platform_session_factory
from app.main import create_app
from app.services import billing as billing_svc


@pytest.fixture
def sa_billing_env():
    auth_rate_limiter.reset_memory()
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    sa_id = uuid.uuid4()
    sa_uid = uuid.uuid4()
    sa_sid = uuid.uuid4()
    sa_email = f"sa-bill-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(
            text(
                "INSERT INTO platform_admins (id, supabase_user_id, email, full_name, singleton_key) "
                "VALUES (:id, :uid, :email, 'Billing Root', true)"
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
    auth_rate_limiter.reset_memory()


def _seed_tenant(
    env: dict,
    *,
    name: str,
    slug: str,
    plan: Plan = Plan.FREE,
    owner_name: str = "Alice Owner",
) -> dict[str, uuid.UUID | str]:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    email = f"owner-{slug}@acme.io"
    with get_platform_session_factory()() as db, db.begin():
        db.add(Tenant(id=tid, name=name, slug=slug, region=Region.US, plan=plan, status=TenantStatus.ACTIVE))
        db.add(User(id=uid, email=email, full_name=owner_name, is_active=True))
        db.flush()
        db.add(Membership(tenant_id=tid, user_id=uid, role=Role.OWNER))
    env["tenants"].append(tid)
    env["users"].append(uid)
    return {"tid": tid, "uid": uid, "email": email, "slug": slug, "name": name}


def test_superadmin_workflows_endpoint_removed_while_overview_remains(sa_billing_env) -> None:
    client = TestClient(create_app())
    assert client.get("/superadmin/workflows", headers=sa_billing_env["headers"]).status_code == 404
    assert client.get("/superadmin/overview", headers=sa_billing_env["headers"]).status_code == 200


def test_company_list_detail_owner_and_connections_endpoint(sa_billing_env) -> None:
    c = _seed_tenant(sa_billing_env, name="Omega Corp", slug=f"omega-{uuid.uuid4().hex[:6]}", owner_name="Omar CEO")
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            Connection(
                tenant_id=c["tid"],
                provider="slack",
                display_name="Ops Slack",
                external_account_id="T12345",
                status=ConnectionStatus.HEALTHY,
                credentials_ciphertext=b"secret-token-never-expose",
                credentials_key_id="k1",
                last_error="Bearer secret-leak-sentinel failed",
            )
        )
    client = TestClient(create_app())
    r_list = client.get(f"/superadmin/companies?q={c['slug']}", headers=sa_billing_env["headers"])
    assert r_list.status_code == 200
    item = r_list.json()["items"][0]
    assert item["owner_name"] == "Omar CEO"
    assert item["owner_email"] == c["email"]

    r_conns = client.get(f"/superadmin/companies/{c['tid']}/connections", headers=sa_billing_env["headers"])
    assert r_conns.status_code == 200
    conn_item = r_conns.json()["items"][0]
    assert conn_item["provider"] == "slack"
    assert conn_item["display_name"] == "Ops Slack"
    assert "secret-leak-sentinel" not in (conn_item["last_error"] or "")
    assert "credentials_ciphertext" not in conn_item


def test_stripe_live_key_is_blocked_test_mode_only(
    sa_billing_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _seed_tenant(sa_billing_env, name="Live Block Co", slug=f"liveblk-{uuid.uuid4().hex[:6]}")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_FAKE_KEY_MUST_BE_REJECTED")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        r_ov = client.get("/superadmin/billing/overview", headers=sa_billing_env["headers"])
        assert r_ov.status_code == 200
        assert r_ov.json()["stripe_mode"] == "live_blocked"
        assert r_ov.json()["test_mode_enforced"] is True

        r_sync = client.post(
            f"/superadmin/billing/companies/{c['tid']}/sync",
            headers=sa_billing_env["headers"],
        )
        assert r_sync.status_code == 400
        assert "TEST MODE ONLY" in r_sync.json()["detail"]
    finally:
        get_settings.cache_clear()


def test_stripe_webhooks_sync_subscription_lifecycle_and_invoices_idempotently(sa_billing_env) -> None:
    c = _seed_tenant(sa_billing_env, name="Webhook Co", slug=f"wh-{uuid.uuid4().hex[:6]}")
    now_ts = int(datetime.now(UTC).timestamp())
    sub_id = f"sub_test_{uuid.uuid4().hex[:8]}"
    cust_id = f"cus_test_{uuid.uuid4().hex[:8]}"
    inv_id = f"in_test_{uuid.uuid4().hex[:8]}"

    ev_created = {
        "id": f"evt_{uuid.uuid4().hex[:10]}",
        "type": "customer.subscription.created",
        "created": now_ts,
        "data": {
            "object": {
                "id": sub_id,
                "object": "subscription",
                "customer": cust_id,
                "status": "trialing",
                "start_date": now_ts - 3600,
                "current_period_start": now_ts - 3600,
                "current_period_end": now_ts + 14 * 86400,
                "trial_start": now_ts - 3600,
                "trial_end": now_ts + 14 * 86400,
                "cancel_at_period_end": False,
                "metadata": {"tenant_id": str(c["tid"]), "plan": "starter"},
                "items": {
                    "data": [
                        {
                            "quantity": 1,
                            "price": {
                                "id": "price_test_starter",
                                "unit_amount": 2900,
                                "currency": "usd",
                                "recurring": {"interval": "month"},
                            },
                        }
                    ]
                },
            }
        },
    }

    with get_platform_session_factory()() as db, db.begin():
        res1 = billing_svc.process_stripe_webhook_event(db, ev_created)
        assert res1["received"] is True
        res_dup = billing_svc.process_stripe_webhook_event(db, ev_created)
        assert res_dup.get("duplicate") is True

    ev_inv = {
        "id": f"evt_{uuid.uuid4().hex[:10]}",
        "type": "invoice.payment_succeeded",
        "created": now_ts + 60,
        "data": {
            "object": {
                "id": inv_id,
                "object": "invoice",
                "customer": cust_id,
                "subscription": sub_id,
                "number": "INV-TEST-001",
                "status": "paid",
                "currency": "usd",
                "amount_due": 2900,
                "amount_paid": 2900,
                "created": now_ts + 50,
                "period_start": now_ts - 3600,
                "period_end": now_ts + 30 * 86400,
                "status_transitions": {"paid_at": now_ts + 55},
                "hosted_invoice_url": "https://invoice.stripe.com/i/acct_test/test_inv_123",
                "metadata": {"tenant_id": str(c["tid"])},
            }
        },
    }
    with get_platform_session_factory()() as db, db.begin():
        billing_svc.process_stripe_webhook_event(db, ev_inv)

    client = TestClient(create_app())
    r_detail = client.get(f"/superadmin/billing/companies/{c['tid']}", headers=sa_billing_env["headers"])
    assert r_detail.status_code == 200
    body = r_detail.json()
    sub = body["current_subscription"]
    assert sub["status"] == "trialing"
    assert sub["amount_minor"] == 2900
    assert sub["currency"] == "usd"
    assert sub["billing_interval"] == "month"
    assert sub["stripe_customer_id"] == cust_id
    assert sub["stripe_subscription_id"] == sub_id
    assert sub["trial_start"] is not None
    assert sub["trial_end"] is not None
    assert len(body["invoices"]) == 1
    assert body["invoices"][0]["number"] == "INV-TEST-001"
    assert body["invoices"][0]["hosted_invoice_url"] == "https://invoice.stripe.com/i/acct_test/test_inv_123"


def test_billing_overview_subscriptions_list_no_subscription_and_stripe_sync(
    sa_billing_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    c_active = _seed_tenant(sa_billing_env, name="Active Sub Co", slug=f"act-{uuid.uuid4().hex[:6]}", plan=Plan.PRO)
    c_none = _seed_tenant(sa_billing_env, name="No Sub Co", slug=f"nosub-{uuid.uuid4().hex[:6]}", plan=Plan.FREE)

    now_dt = datetime.now(UTC)
    cust_id = f"cus_sync_{uuid.uuid4().hex[:8]}"
    sub_id = f"sub_sync_{uuid.uuid4().hex[:8]}"
    with get_platform_session_factory()() as db, db.begin():
        db.add(
            Subscription(
                tenant_id=c_active["tid"],
                plan=Plan.PRO,
                status=SubscriptionStatus.ACTIVE,
                stripe_customer_id=cust_id,
                stripe_subscription_id=sub_id,
                amount_minor=9900,
                currency="usd",
                billing_interval="month",
                started_at=now_dt - timedelta(days=30),
                current_period_start=now_dt - timedelta(days=5),
                current_period_end=now_dt + timedelta(days=25),
            )
        )

    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_mock_key_for_unit_tests")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        r_ov = client.get("/superadmin/billing/overview", headers=sa_billing_env["headers"])
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["stripe_mode"] == "test"
        assert ov["active_subscriptions"] >= 1
        assert ov["no_subscription_companies"] >= 1
        assert ov["total_subscription_value_minor"] >= 9900

        r_none = client.get(
            f"/superadmin/billing/subscriptions?status=none&q={c_none['slug']}",
            headers=sa_billing_env["headers"],
        )
        assert r_none.status_code == 200
        assert len(r_none.json()["items"]) == 1
        assert r_none.json()["items"][0]["subscription"] is None

        fake_subs = {
            "data": [
                {
                    "id": sub_id,
                    "customer": cust_id,
                    "status": "active",
                    "start_date": int((now_dt - timedelta(days=30)).timestamp()),
                    "current_period_start": int((now_dt - timedelta(days=5)).timestamp()),
                    "current_period_end": int((now_dt + timedelta(days=25)).timestamp()),
                    "cancel_at_period_end": False,
                    "metadata": {"plan": "pro"},
                    "items": {
                        "data": [
                            {
                                "quantity": 1,
                                "price": {
                                    "id": "price_pro_test",
                                    "unit_amount": 9900,
                                    "currency": "usd",
                                    "recurring": {"interval": "month"},
                                },
                            }
                        ]
                    },
                }
            ]
        }
        fake_invs = {
            "data": [
                {
                    "id": f"in_sync_{uuid.uuid4().hex[:8]}",
                    "customer": cust_id,
                    "subscription": sub_id,
                    "number": "INV-SYNC-99",
                    "status": "paid",
                    "currency": "usd",
                    "amount_due": 9900,
                    "amount_paid": 9900,
                    "created": int(now_dt.timestamp()),
                    "hosted_invoice_url": "https://invoice.stripe.com/i/acct_test/sync99",
                }
            ]
        }
        with (
            patch("app.services.platform_billing.stripe.Subscription.list", return_value=fake_subs),
            patch("app.services.platform_billing.stripe.Invoice.list", return_value=fake_invs),
        ):
            r_sync = client.post(
                f"/superadmin/billing/companies/{c_active['tid']}/sync",
                headers=sa_billing_env["headers"],
            )
        assert r_sync.status_code == 200
        assert r_sync.json()["subscriptions_synced"] == 1
        assert r_sync.json()["invoices_synced"] == 1

        with get_platform_session_factory()() as db:
            invs = db.scalars(
                select(BillingInvoice).where(BillingInvoice.tenant_id == c_active["tid"])
            ).all()
            assert len(invs) == 1
            assert invs[0].number == "INV-SYNC-99"
    finally:
        get_settings.cache_clear()
