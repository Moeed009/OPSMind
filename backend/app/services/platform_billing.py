from __future__ import annotations

import logging
import uuid
from typing import Literal

import stripe
from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.enums import Plan, SubscriptionStatus
from app.db.models import BillingInvoice, PlatformAdmin, Subscription, Tenant
from app.schemas import superadmin as S
from app.services import billing as billing_svc
from app.services.platform_companies import (
    _owners_by_tenant,
    build_subscription_summary,
    get_tenant_or_404,
)
from app.services.platform_sanitize import escape_like
from app.services.platform_security_log import extract_request_meta, record_platform_security_event

logger = logging.getLogger("opsmind.platform.billing")


def _platform_stripe_mode() -> Literal["test", "unconfigured", "live_blocked"]:
    mode = billing_svc.get_stripe_mode()
    if mode == "live":
        return "live_blocked"
    return mode


def _latest_subscriptions_by_tenant(
    db: Session, tenant_ids: list[uuid.UUID] | None = None
) -> dict[uuid.UUID, Subscription]:
    stmt = select(Subscription).order_by(Subscription.created_at.desc(), Subscription.id)
    if tenant_ids is not None:
        if not tenant_ids:
            return {}
        stmt = stmt.where(Subscription.tenant_id.in_(tenant_ids))
    out: dict[uuid.UUID, Subscription] = {}
    for sub in db.scalars(stmt).all():
        if sub.tenant_id not in out:
            out[sub.tenant_id] = sub
    return out


def get_billing_overview(db: Session) -> S.BillingOverviewOut:
    total_companies = int(db.scalar(select(func.count(Tenant.id))) or 0)
    latest_by_tenant = _latest_subscriptions_by_tenant(db)

    active = 0
    trialing = 0
    past_due = 0
    canceled = 0
    total_value_minor = 0
    currency = "usd"

    for sub in latest_by_tenant.values():
        if sub.status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING):
            if sub.status == SubscriptionStatus.ACTIVE:
                active += 1
            else:
                trialing += 1
            if sub.amount_minor:
                total_value_minor += int(sub.amount_minor)
                if sub.currency:
                    currency = sub.currency
        elif sub.status == SubscriptionStatus.PAST_DUE:
            past_due += 1
        elif sub.status == SubscriptionStatus.CANCELED:
            canceled += 1

    no_sub = max(0, total_companies - len(latest_by_tenant))
    return S.BillingOverviewOut(
        stripe_mode=_platform_stripe_mode(),
        test_mode_enforced=True,
        total_companies=total_companies,
        active_subscriptions=active,
        trialing_subscriptions=trialing,
        past_due_subscriptions=past_due,
        canceled_subscriptions=canceled,
        no_subscription_companies=no_sub,
        total_subscription_value_minor=total_value_minor,
        currency=currency,
    )


def list_company_subscriptions(
    db: Session,
    *,
    q: str | None = None,
    status_filter: str | None = None,
    plan: Plan | None = None,
    page: int = 1,
    page_size: int = 25,
) -> S.Paginated[S.CompanyBillingRowOut]:
    stmt = select(Tenant).order_by(Tenant.created_at.desc(), Tenant.id)
    if q and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        stmt = stmt.where(
            Tenant.name.ilike(pattern, escape="\\") | Tenant.slug.ilike(pattern, escape="\\")
        )
    tenants = list(db.scalars(stmt).all())
    ids = [t.id for t in tenants]
    latest_by_tenant = _latest_subscriptions_by_tenant(db, ids)
    owners = _owners_by_tenant(db, ids)

    filtered: list[S.CompanyBillingRowOut] = []
    norm_status = (status_filter or "").strip().lower()
    for t in tenants:
        sub = latest_by_tenant.get(t.id)
        if norm_status:
            if norm_status == "none":
                if sub is not None:
                    continue
            else:
                if sub is None or sub.status.value != norm_status:
                    continue
        if plan is not None:
            if sub is None or sub.plan != plan:
                continue
        filtered.append(
            S.CompanyBillingRowOut(
                tenant_id=t.id,
                company_name=t.name,
                company_slug=t.slug,
                company_status=t.status.value,
                owner_email=owners.get(t.id, (None, None))[1],
                subscription=build_subscription_summary(sub) if sub is not None else None,
            )
        )

    total = len(filtered)
    start = (page - 1) * page_size
    items = filtered[start : start + page_size]
    return S.Paginated[S.CompanyBillingRowOut](
        items=items, total=total, page=page, page_size=page_size
    )


def _to_invoice_out(inv: BillingInvoice) -> S.BillingInvoiceOut:
    return S.BillingInvoiceOut(
        id=inv.id,
        stripe_invoice_id=inv.stripe_invoice_id,
        stripe_subscription_id=inv.stripe_subscription_id,
        number=inv.number,
        status=inv.status,
        currency=inv.currency,
        amount_due=int(inv.amount_due),
        amount_paid=int(inv.amount_paid),
        amount_refunded=int(inv.amount_refunded or 0),
        period_start=inv.period_start,
        period_end=inv.period_end,
        invoiced_at=inv.invoiced_at,
        paid_at=inv.paid_at,
        hosted_invoice_url=inv.hosted_invoice_url,
    )


def get_company_billing_detail(
    db: Session, tenant_id: uuid.UUID
) -> S.CompanyBillingDetailOut:
    tenant = get_tenant_or_404(db, tenant_id)
    owners = _owners_by_tenant(db, [tenant_id])
    owner_name, owner_email = owners.get(tenant_id, (None, None))

    subs = list(
        db.scalars(
            select(Subscription)
            .where(Subscription.tenant_id == tenant_id)
            .order_by(Subscription.created_at.desc(), Subscription.id)
        ).all()
    )
    invoices = list(
        db.scalars(
            select(BillingInvoice)
            .where(BillingInvoice.tenant_id == tenant_id)
            .order_by(BillingInvoice.invoiced_at.desc(), BillingInvoice.id)
            .limit(100)
        ).all()
    )
    summaries = [build_subscription_summary(s) for s in subs]
    return S.CompanyBillingDetailOut(
        stripe_mode=_platform_stripe_mode(),
        test_mode_enforced=True,
        tenant_id=tenant.id,
        company_name=tenant.name,
        company_slug=tenant.slug,
        company_status=tenant.status.value,
        owner_name=owner_name,
        owner_email=owner_email,
        current_subscription=summaries[0] if summaries else None,
        subscription_history=summaries,
        invoices=[_to_invoice_out(inv) for inv in invoices],
    )


def _stripe_list_items(resp: object) -> list[dict]:
    raw_items = resp.get("data", []) if isinstance(resp, dict) else getattr(resp, "data", [])
    return [item.to_dict() if hasattr(item, "to_dict") else dict(item) for item in raw_items]


def sync_company_billing_from_stripe(
    db: Session,
    *,
    admin: PlatformAdmin,
    request: Request | None,
    tenant_id: uuid.UUID,
) -> S.BillingSyncResultOut:
    tenant = get_tenant_or_404(db, tenant_id)
    ip, ua = extract_request_meta(request)

    secret = billing_svc.require_stripe_test_mode()
    stripe.api_key = secret

    sub_with_cust = db.scalar(
        select(Subscription)
        .where(
            Subscription.tenant_id == tenant_id,
            Subscription.stripe_customer_id.is_not(None),
        )
        .order_by(Subscription.created_at.desc())
    )
    customer_id = sub_with_cust.stripe_customer_id if sub_with_cust else None

    if not customer_id:
        record_platform_security_event(
            db,
            action="superadmin.billing_synced",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="company",
            target_id=str(tenant_id),
            ip_address=ip,
            user_agent=ua,
            details={"stripe_customer_id": None, "subscriptions_synced": 0, "invoices_synced": 0},
        )
        return S.BillingSyncResultOut(
            tenant_id=tenant.id,
            subscriptions_synced=0,
            invoices_synced=0,
            stripe_customer_id=None,
        )

    subs_synced = 0
    invs_synced = 0
    try:
        for sub_dict in _stripe_list_items(
            stripe.Subscription.list(customer=customer_id, status="all", limit=25)
        ):
            items_data = (sub_dict.get("items") or {}).get("data") or []
            price_id = (items_data[0].get("price") or {}).get("id") if items_data else None
            detected_plan = billing_svc.price_id_to_plan(price_id)
            if detected_plan is None:
                meta_plan = str((sub_dict.get("metadata") or {}).get("plan") or "free").lower()
                detected_plan = Plan(meta_plan) if meta_plan in ("free", "starter", "pro") else Plan.FREE
            mapped_status = billing_svc.map_stripe_status(sub_dict.get("status"))
            details = billing_svc.extract_subscription_details(sub_dict)
            billing_svc.sync_subscription_to_db(
                db,
                tenant_id=tenant_id,
                plan=Plan.FREE if mapped_status == SubscriptionStatus.CANCELED else detected_plan,
                sub_status=mapped_status,
                stripe_customer_id=customer_id,
                stripe_subscription_id=str(sub_dict.get("id") or "") or None,
                **details,
            )
            subs_synced += 1

        for inv_dict in _stripe_list_items(stripe.Invoice.list(customer=customer_id, limit=50)):
            if billing_svc.upsert_invoice_to_db(db, tenant_id=tenant_id, invoice_obj=inv_dict):
                invs_synced += 1
    except stripe.StripeError as exc:
        logger.warning("Stripe Test Mode sync failed for tenant %s: %s", tenant_id, type(exc).__name__)
        record_platform_security_event(
            None,
            action="superadmin.billing_synced",
            outcome="failed",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="company",
            target_id=str(tenant_id),
            ip_address=ip,
            user_agent=ua,
            details={"error": type(exc).__name__},
        )
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Could not synchronize billing records from Stripe Test Mode.",
        ) from None

    record_platform_security_event(
        db,
        action="superadmin.billing_synced",
        outcome="succeeded",
        actor_admin_id=admin.id,
        actor_email=admin.email,
        target_type="company",
        target_id=str(tenant_id),
        ip_address=ip,
        user_agent=ua,
        details={
            "stripe_customer_id": customer_id,
            "subscriptions_synced": subs_synced,
            "invoices_synced": invs_synced,
        },
    )
    return S.BillingSyncResultOut(
        tenant_id=tenant.id,
        subscriptions_synced=subs_synced,
        invoices_synced=invs_synced,
        stripe_customer_id=customer_id,
    )
