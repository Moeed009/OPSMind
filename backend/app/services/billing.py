from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

import stripe
from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import Plan, Role, SocialVideoStatus, SubscriptionStatus, UsageMetric, WorkflowVersionStatus
from app.db.models import (
    AuditLog,
    BillingInvoice,
    Invitation,
    Membership,
    Run,
    SocialVideo,
    StripeWebhookEvent,
    Subscription,
    Tenant,
    TenantLimitOverride,
    UsageRecord,
    Workflow,
    WorkflowVersion,
)
from app.db.rls import set_rls_context

logger = logging.getLogger("opsmind.services.billing")

QuotaResource = Literal["members", "active_workflows", "monthly_runs", "social_videos"]
StripeMode = Literal["test", "live", "unconfigured"]


@dataclass(frozen=True)
class PlanLimits:
    plan: Plan
    display_name: str
    monthly_price_usd: int
    monthly_ai_cost_cap_usd: Decimal
    max_active_workflows: int | None
    max_members: int | None
    max_monthly_runs: int | None
    max_social_videos: int | None = None


PLAN_LIMITS: dict[Plan, PlanLimits] = {
    Plan.FREE: PlanLimits(
        plan=Plan.FREE,
        display_name="Free",
        monthly_price_usd=0,
        monthly_ai_cost_cap_usd=Decimal("5.0000"),
        max_active_workflows=3,
        max_members=3,
        max_monthly_runs=100,
        max_social_videos=5,
    ),
    Plan.STARTER: PlanLimits(
        plan=Plan.STARTER,
        display_name="Pro",
        monthly_price_usd=29,
        monthly_ai_cost_cap_usd=Decimal("50.0000"),
        max_active_workflows=15,
        max_members=15,
        max_monthly_runs=2500,
        max_social_videos=50,
    ),
    Plan.PRO: PlanLimits(
        plan=Plan.PRO,
        display_name="Advance",
        monthly_price_usd=99,
        monthly_ai_cost_cap_usd=Decimal("250.0000"),
        max_active_workflows=None,
        max_members=None,
        max_monthly_runs=None,
        max_social_videos=None,
    ),
}

STRIPE_STATUS_MAP: dict[str, SubscriptionStatus] = {
    "active": SubscriptionStatus.ACTIVE,
    "trialing": SubscriptionStatus.TRIALING,
    "past_due": SubscriptionStatus.PAST_DUE,
    "unpaid": SubscriptionStatus.INCOMPLETE,
    "paused": SubscriptionStatus.INCOMPLETE,
    "incomplete": SubscriptionStatus.INCOMPLETE,
    "incomplete_expired": SubscriptionStatus.CANCELED,
    "canceled": SubscriptionStatus.CANCELED,
}

STRIPE_ENTITLED_STATUSES: frozenset[str] = frozenset({"active", "trialing"})


def map_stripe_status(raw_status: str | None) -> SubscriptionStatus:
    return STRIPE_STATUS_MAP.get(str(raw_status or ""), SubscriptionStatus.INCOMPLETE)


def get_plan_limits(plan: Plan) -> PlanLimits:
    return PLAN_LIMITS.get(plan, PLAN_LIMITS[Plan.FREE])


def get_stripe_mode() -> StripeMode:
    settings = get_settings()
    key = settings.stripe_secret_key.strip()
    if not key:
        get_settings.cache_clear()
        settings = get_settings()
        key = settings.stripe_secret_key.strip()
    if key.startswith("sk_test_"):
        return "test"
    if key.startswith("sk_live_"):
        return "live"
    return "unconfigured"


def require_stripe_test_mode() -> str:
    settings = get_settings()
    secret = settings.stripe_secret_key.strip()
    if not secret:
        get_settings.cache_clear()
        settings = get_settings()
        secret = settings.stripe_secret_key.strip()
    if not secret:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Stripe billing is not configured on this server (missing STRIPE_SECRET_KEY).",
        )
    if secret.startswith("sk_live_") or not secret.startswith("sk_test_"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Stripe billing is restricted to TEST MODE ONLY (STRIPE_SECRET_KEY must start with sk_test_).",
        )
    return secret


def require_stripe_configured() -> tuple[str, dict[Plan, str]]:
    secret = require_stripe_test_mode()
    settings = get_settings()
    stripe.api_key = secret
    price_map = {
        Plan.STARTER: settings.stripe_price_starter.strip(),
        Plan.PRO: settings.stripe_price_pro.strip(),
    }
    return secret, price_map


def price_id_to_plan(price_id: str | None) -> Plan | None:
    if not price_id:
        return None
    settings = get_settings()
    if price_id == settings.stripe_price_starter.strip():
        return Plan.STARTER
    if price_id == settings.stripe_price_pro.strip():
        return Plan.PRO
    return None


def _month_start_utc() -> datetime:
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def get_usage_summary(db: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    now = datetime.now(UTC)
    month_start = _month_start_utc()

    active_workflows = int(
        db.scalar(
            select(func.count(func.distinct(WorkflowVersion.workflow_id)))
            .join(Workflow, Workflow.id == WorkflowVersion.workflow_id)
            .where(
                WorkflowVersion.tenant_id == tenant_id,
                WorkflowVersion.status == WorkflowVersionStatus.PUBLISHED,
                Workflow.archived_at.is_(None),
            )
        )
        or 0
    )
    active_members = int(
        db.scalar(
            select(func.count(Membership.id)).where(Membership.tenant_id == tenant_id)
        )
        or 0
    )
    pending_invites = int(
        db.scalar(
            select(func.count(Invitation.id)).where(
                Invitation.tenant_id == tenant_id,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.expires_at > now,
            )
        )
        or 0
    )
    monthly_runs = int(
        db.scalar(
            select(func.count(Run.id)).where(
                Run.tenant_id == tenant_id,
                Run.created_at >= month_start,
            )
        )
        or 0
    )
    monthly_ai_spend = float(
        db.scalar(
            select(func.coalesce(func.sum(UsageRecord.cost_usd), 0)).where(
                UsageRecord.tenant_id == tenant_id,
                UsageRecord.metric == UsageMetric.AI_TOKENS,
                UsageRecord.occurred_at >= month_start,
            )
        )
        or 0.0
    )

    return {
        "active_workflows": active_workflows,
        "members": active_members + pending_invites,
        "active_members": active_members,
        "pending_invitations": pending_invites,
        "monthly_runs": monthly_runs,
        "monthly_ai_spend_usd": round(monthly_ai_spend, 4),
    }


def enforce_plan_limit(
    db: Session,
    tenant_id: uuid.UUID,
    resource: QuotaResource,
) -> None:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        return
    limits = get_plan_limits(tenant.plan)
    usage = get_usage_summary(db, tenant_id)

    if resource == "members" and limits.max_members is not None:
        if usage["members"] >= limits.max_members:
            raise HTTPException(
                status.HTTP_402_PAYMENT_REQUIRED,
                f"Your {limits.display_name} plan allows up to {limits.max_members} team members "
                f"(including pending invitations). Upgrade your plan in Settings to invite more members.",
            )
    elif resource == "active_workflows" and limits.max_active_workflows is not None:
        if usage["active_workflows"] >= limits.max_active_workflows:
            raise HTTPException(
                status.HTTP_402_PAYMENT_REQUIRED,
                f"Your {limits.display_name} plan allows up to {limits.max_active_workflows} active workflows. "
                f"Pause an existing workflow or upgrade your plan in Settings.",
            )
    elif resource == "monthly_runs" and limits.max_monthly_runs is not None:
        if usage["monthly_runs"] >= limits.max_monthly_runs:
            raise HTTPException(
                status.HTTP_402_PAYMENT_REQUIRED,
                f"Your {limits.display_name} plan monthly limit of {limits.max_monthly_runs} workflow runs "
                f"has been reached. Upgrade your plan in Settings to continue running workflows.",
            )
    elif resource == "social_videos":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"social_video_quota:{tenant_id}"},
        )
        override = db.scalar(
            select(TenantLimitOverride).where(TenantLimitOverride.tenant_id == tenant_id)
        )
        effective_max = (
            override.max_social_videos
            if override is not None and override.max_social_videos is not None
            else limits.max_social_videos
        )
        if effective_max is not None:
            active_videos = int(
                db.scalar(
                    select(func.count(SocialVideo.id)).where(
                        SocialVideo.tenant_id == tenant_id,
                        SocialVideo.status != SocialVideoStatus.DELETED,
                    )
                )
                or 0
            )
            if active_videos >= effective_max:
                raise HTTPException(
                    status.HTTP_402_PAYMENT_REQUIRED,
                    f"Your {limits.display_name} plan allows up to {effective_max} uploaded social videos. "
                    f"Delete an existing video or upgrade your plan in Settings.",
                )


def run_quota_available(db: Session, tenant_id: uuid.UUID) -> bool:
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"run_quota:{tenant_id}"},
    )
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        return True
    limit = get_plan_limits(tenant.plan).max_monthly_runs
    if limit is None:
        return True
    return int(get_usage_summary(db, tenant_id)["monthly_runs"]) < limit


def enforce_run_quota(db: Session, tenant_id: uuid.UUID) -> None:
    if not run_quota_available(db, tenant_id):
        enforce_plan_limit(db, tenant_id, "monthly_runs")


def _audit_billing(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    action: str,
    entity_id: str,
    details: dict[str, Any],
    actor_user_id: uuid.UUID | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type="subscription",
            entity_id=entity_id,
            details=details,
        )
    )


def _ts_to_dt(ts: Any) -> datetime | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=UTC)
    except (TypeError, ValueError):
        return None


def extract_period_bounds(stripe_sub: Any) -> tuple[datetime | None, datetime | None]:
    if not isinstance(stripe_sub, dict):
        return None, None
    start = stripe_sub.get("current_period_start")
    end = stripe_sub.get("current_period_end")
    if start is None or end is None:
        items = stripe_sub.get("items") or {}
        data_list = items.get("data") or []
        if data_list and isinstance(data_list[0], dict):
            start = start or data_list[0].get("current_period_start")
            end = end or data_list[0].get("current_period_end")
    return _ts_to_dt(start), _ts_to_dt(end)


def get_or_create_stripe_customer(
    db: Session,
    *,
    tenant: Tenant,
    email: str,
) -> str:
    existing_sub = db.scalar(
        select(Subscription)
        .where(
            Subscription.tenant_id == tenant.id,
            Subscription.stripe_customer_id.is_not(None),
        )
        .order_by(Subscription.created_at.desc())
    )
    customer_id = existing_sub.stripe_customer_id if existing_sub else None

    if customer_id:
        try:
            cust = stripe.Customer.retrieve(customer_id).to_dict()
            if not cust.get("deleted"):
                return customer_id
            logger.warning("Stored Stripe customer %s was deleted; recreating for tenant %s", customer_id, tenant.id)
        except stripe.InvalidRequestError:
            logger.warning("Stored Stripe customer %s not found on Stripe; recreating for tenant %s", customer_id, tenant.id)

    customer = stripe.Customer.create(
        name=tenant.name,
        email=email,
        metadata={"tenant_id": str(tenant.id), "tenant_slug": tenant.slug},
        idempotency_key=f"opsmind-customer-{tenant.id}-{customer_id or 'initial'}",
    )
    new_customer_id = str(customer.id)
    if existing_sub is not None:
        existing_sub.stripe_customer_id = new_customer_id
        db.flush()
    return new_customer_id


def extract_subscription_details(stripe_sub: Any) -> dict[str, Any]:
    if not isinstance(stripe_sub, dict):
        return {}
    period_start, period_end = extract_period_bounds(stripe_sub)
    items_data = ((stripe_sub.get("items") or {}).get("data") or [])
    first_item = items_data[0] if items_data and isinstance(items_data[0], dict) else {}
    price = first_item.get("price") if isinstance(first_item.get("price"), dict) else {}
    plan_obj = first_item.get("plan") if isinstance(first_item.get("plan"), dict) else {}
    recurring = price.get("recurring") if isinstance(price.get("recurring"), dict) else {}

    raw_amount = price.get("unit_amount")
    if raw_amount is None:
        raw_amount = plan_obj.get("amount")
    quantity = int(first_item.get("quantity") or 1)
    amount_minor = int(raw_amount) * quantity if raw_amount is not None else None

    raw_currency = price.get("currency") or plan_obj.get("currency") or stripe_sub.get("currency")
    currency = str(raw_currency).lower()[:3] if raw_currency else None

    raw_interval = recurring.get("interval") or plan_obj.get("interval")
    billing_interval = str(raw_interval).lower()[:20] if raw_interval else None

    started_at = _ts_to_dt(stripe_sub.get("start_date") or stripe_sub.get("created"))
    ended_at = _ts_to_dt(stripe_sub.get("ended_at") or stripe_sub.get("canceled_at"))
    trial_start = _ts_to_dt(stripe_sub.get("trial_start"))
    trial_end = _ts_to_dt(stripe_sub.get("trial_end"))

    return {
        "amount_minor": amount_minor,
        "currency": currency,
        "billing_interval": billing_interval,
        "started_at": started_at,
        "current_period_start": period_start,
        "current_period_end": period_end,
        "ended_at": ended_at,
        "trial_start": trial_start,
        "trial_end": trial_end,
        "cancel_at_period_end": bool(stripe_sub.get("cancel_at_period_end")),
    }


def upsert_invoice_to_db(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    invoice_obj: dict[str, Any],
    event_created_at: datetime | None = None,
) -> BillingInvoice | None:
    stripe_invoice_id = str(invoice_obj.get("id") or "").strip()
    if not stripe_invoice_id:
        return None
    now_dt = event_created_at or datetime.now(UTC)
    existing = db.scalar(
        select(BillingInvoice).where(BillingInvoice.stripe_invoice_id == stripe_invoice_id)
    )
    if existing is not None and existing.last_event_at and event_created_at and event_created_at < existing.last_event_at:
        return existing

    sub_id = str(invoice_obj.get("subscription") or "") or None
    if sub_id is None:
        parent = invoice_obj.get("parent") if isinstance(invoice_obj.get("parent"), dict) else {}
        sub_details = parent.get("subscription_details") if isinstance(parent.get("subscription_details"), dict) else {}
        sub_id = str(sub_details.get("subscription") or "") or None

    pi_raw = invoice_obj.get("payment_intent")
    payment_intent_id = str(pi_raw.get("id") if isinstance(pi_raw, dict) else (pi_raw or "")) or None
    currency = str(invoice_obj.get("currency") or "usd").lower()[:3]
    amount_due = max(0, int(invoice_obj.get("amount_due") or 0))
    amount_paid = max(0, int(invoice_obj.get("amount_paid") or 0))
    inv_status = str(invoice_obj.get("status") or "open").lower()[:20]
    invoiced_at = _ts_to_dt(invoice_obj.get("created")) or now_dt
    status_transitions = invoice_obj.get("status_transitions") if isinstance(invoice_obj.get("status_transitions"), dict) else {}
    paid_at = _ts_to_dt(status_transitions.get("paid_at"))
    period_start = _ts_to_dt(invoice_obj.get("period_start"))
    period_end = _ts_to_dt(invoice_obj.get("period_end"))
    lines = ((invoice_obj.get("lines") or {}).get("data") or [])
    if (period_start is None or period_end is None) and lines and isinstance(lines[0], dict):
        line_period = lines[0].get("period") if isinstance(lines[0].get("period"), dict) else {}
        period_start = period_start or _ts_to_dt(line_period.get("start"))
        period_end = period_end or _ts_to_dt(line_period.get("end"))

    hosted_url = str(invoice_obj.get("hosted_invoice_url") or "") or None
    invoice_pdf = str(invoice_obj.get("invoice_pdf") or "") or None
    number = str(invoice_obj.get("number") or "")[:100] or None

    if existing is None:
        existing = BillingInvoice(
            tenant_id=tenant_id,
            stripe_invoice_id=stripe_invoice_id,
            stripe_subscription_id=sub_id,
            stripe_payment_intent_id=payment_intent_id,
            number=number,
            status=inv_status,
            currency=currency,
            amount_due=amount_due,
            amount_paid=amount_paid,
            period_start=period_start,
            period_end=period_end,
            invoiced_at=invoiced_at,
            paid_at=paid_at,
            hosted_invoice_url=hosted_url,
            invoice_pdf=invoice_pdf,
            last_event_at=now_dt,
        )
        db.add(existing)
    else:
        existing.stripe_subscription_id = sub_id or existing.stripe_subscription_id
        existing.stripe_payment_intent_id = payment_intent_id or existing.stripe_payment_intent_id
        existing.number = number or existing.number
        existing.status = inv_status
        existing.currency = currency
        existing.amount_due = amount_due
        existing.amount_paid = amount_paid
        if period_start is not None:
            existing.period_start = period_start
        if period_end is not None:
            existing.period_end = period_end
        if paid_at is not None:
            existing.paid_at = paid_at
        if hosted_url is not None:
            existing.hosted_invoice_url = hosted_url
        if invoice_pdf is not None:
            existing.invoice_pdf = invoice_pdf
        existing.last_event_at = now_dt
    db.flush()
    return existing


def sync_subscription_to_db(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    plan: Plan,
    sub_status: SubscriptionStatus,
    stripe_customer_id: str | None = None,
    stripe_subscription_id: str | None = None,
    amount_minor: int | None = None,
    currency: str | None = None,
    billing_interval: str | None = None,
    started_at: datetime | None = None,
    current_period_start: datetime | None = None,
    current_period_end: datetime | None = None,
    ended_at: datetime | None = None,
    trial_start: datetime | None = None,
    trial_end: datetime | None = None,
    event_created_at: datetime | None = None,
    cancel_at_period_end: bool = False,
    clear_stripe_ids: bool = False,
    audit_action: str | None = None,
    actor_user_id: uuid.UUID | None = None,
    audit_details: dict[str, Any] | None = None,
) -> Subscription:
    sub: Subscription | None = None
    if stripe_subscription_id:
        sub = db.scalar(
            select(Subscription).where(
                Subscription.tenant_id == tenant_id,
                Subscription.stripe_subscription_id == stripe_subscription_id,
            )
        )
    if sub is None:
        sub = db.scalar(
            select(Subscription)
            .where(
                Subscription.tenant_id == tenant_id,
                Subscription.status.in_(
                    [
                        SubscriptionStatus.INCOMPLETE,
                        SubscriptionStatus.TRIALING,
                        SubscriptionStatus.ACTIVE,
                        SubscriptionStatus.PAST_DUE,
                    ]
                ),
            )
            .order_by(Subscription.created_at.desc())
        )

    if sub is not None and event_created_at is not None and sub.last_event_at is not None:
        if event_created_at < sub.last_event_at:
            return sub

    if sub is None:
        sub = Subscription(
            tenant_id=tenant_id,
            plan=plan,
            status=sub_status,
            stripe_customer_id=None if clear_stripe_ids else stripe_customer_id,
            stripe_subscription_id=None if clear_stripe_ids else stripe_subscription_id,
            amount_minor=amount_minor,
            currency=currency,
            billing_interval=billing_interval,
            started_at=started_at,
            current_period_start=current_period_start,
            current_period_end=current_period_end,
            ended_at=ended_at,
            trial_start=trial_start,
            trial_end=trial_end,
            last_event_at=event_created_at,
            cancel_at_period_end=cancel_at_period_end,
        )
        db.add(sub)
    else:
        sub.plan = plan
        sub.status = sub_status
        if clear_stripe_ids:
            sub.stripe_customer_id = None
            sub.stripe_subscription_id = None
        else:
            if stripe_customer_id:
                sub.stripe_customer_id = stripe_customer_id
            if stripe_subscription_id:
                sub.stripe_subscription_id = stripe_subscription_id
        if amount_minor is not None:
            sub.amount_minor = amount_minor
        if currency is not None:
            sub.currency = currency
        if billing_interval is not None:
            sub.billing_interval = billing_interval
        if started_at is not None:
            sub.started_at = started_at
        if current_period_start is not None:
            sub.current_period_start = current_period_start
        if current_period_end is not None:
            sub.current_period_end = current_period_end
        if ended_at is not None:
            sub.ended_at = ended_at
        if trial_start is not None:
            sub.trial_start = trial_start
        if trial_end is not None:
            sub.trial_end = trial_end
        if event_created_at is not None:
            sub.last_event_at = event_created_at
        sub.cancel_at_period_end = bool(cancel_at_period_end)

    tenant = db.get(Tenant, tenant_id)
    effective_plan = (
        plan
        if sub_status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING, SubscriptionStatus.PAST_DUE)
        else Plan.FREE
    )
    if tenant is not None:
        tenant.plan = effective_plan
        tenant.monthly_ai_cost_cap_usd = get_plan_limits(effective_plan).monthly_ai_cost_cap_usd

    db.flush()

    if audit_action:
        _audit_billing(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            action=audit_action,
            entity_id=str(sub.id),
            details={
                "plan": effective_plan.value,
                "status": sub_status.value,
                "cancel_at_period_end": bool(cancel_at_period_end),
                **(audit_details or {}),
            },
        )
        db.flush()

    return sub


def _resolve_tenant_id_for_webhook(db: Session, obj: dict[str, Any]) -> uuid.UUID | None:
    meta = obj.get("metadata") or {}
    sub_meta = ((obj.get("subscription_details") or {}).get("metadata") or {})
    raw_tid = meta.get("tenant_id") or sub_meta.get("tenant_id")
    if raw_tid:
        try:
            return uuid.UUID(str(raw_tid))
        except ValueError:
            pass

    cust_id = str(obj.get("customer") or (obj.get("id") if obj.get("object") == "customer" else "") or "").strip()
    sub_id = str(obj.get("subscription") or (obj.get("id") if obj.get("object") == "subscription" else "") or "").strip()

    if sub_id or cust_id:
        try:
            found_fn = db.scalar(
                text("SELECT app_find_tenant_by_stripe_ids(:sub_id, :cust_id)"),
                {"sub_id": sub_id or None, "cust_id": cust_id or None},
            )
            if found_fn:
                return uuid.UUID(str(found_fn))
        except Exception:
            pass

    if sub_id:
        found = db.scalar(select(Subscription.tenant_id).where(Subscription.stripe_subscription_id == sub_id))
        if found:
            return found
    if cust_id:
        found = db.scalar(select(Subscription.tenant_id).where(Subscription.stripe_customer_id == cust_id))
        if found:
            return found
    return None


def process_stripe_webhook_event(db: Session, event: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    obj = (event.get("data") or {}).get("object") or {}
    if not isinstance(obj, dict):
        return {"received": True, "ignored": "invalid_object"}

    tenant_id = _resolve_tenant_id_for_webhook(db, obj)
    if tenant_id is None:
        return {"received": True, "ignored": "tenant_not_found", "event_type": event_type}

    set_rls_context(db, tenant_id=tenant_id)

    if event_id:
        try:
            inserted_id = db.scalar(
                pg_insert(StripeWebhookEvent)
                .values(
                    stripe_event_id=event_id,
                    event_type=event_type or "unknown",
                    tenant_id=tenant_id,
                )
                .on_conflict_do_nothing(index_elements=["stripe_event_id"])
                .returning(StripeWebhookEvent.stripe_event_id)
            )
            if inserted_id is None:
                return {"received": True, "duplicate": True, "already_processed": True, "event_id": event_id}
        except Exception:
            already = db.scalar(
                select(AuditLog.id).where(
                    AuditLog.tenant_id == tenant_id,
                    AuditLog.action == "billing.webhook_processed",
                    AuditLog.entity_id == event_id,
                )
            )
            if already is not None:
                return {"received": True, "duplicate": True, "already_processed": True, "event_id": event_id}

    from app.services.notifications import notify_roles

    event_created_at = _ts_to_dt(event.get("created"))
    meta = obj.get("metadata") or {}

    if event_type == "checkout.session.completed":
        plan_str = str(meta.get("plan") or "starter").lower()
        target_plan = Plan(plan_str) if plan_str in ("starter", "pro") else Plan.STARTER
        sub_id = str(obj.get("subscription") or "") or None
        replace_sub_id = str(meta.get("replace_subscription_id") or "").strip()
        if (
            replace_sub_id
            and replace_sub_id != sub_id
            and settings.stripe_secret_key.strip().startswith("sk_test_")
        ):
            try:
                stripe.api_key = settings.stripe_secret_key.strip()
                stripe.Subscription.cancel(replace_sub_id)
            except Exception as exc:
                logger.info("Previous Stripe subscription %s cancel skipped: %s", replace_sub_id, exc)
        sub_details: dict[str, Any] = {}
        mapped_status = SubscriptionStatus.ACTIVE
        if sub_id and settings.stripe_secret_key.strip().startswith("sk_test_"):
            try:
                stripe.api_key = settings.stripe_secret_key.strip()
                stripe_sub = stripe.Subscription.retrieve(sub_id).to_dict()
                sub_details = extract_subscription_details(stripe_sub)
                mapped_status = map_stripe_status(stripe_sub.get("status"))
            except Exception as exc:
                logger.warning("Could not fetch Stripe subscription %s: %s", sub_id, exc)
        sync_subscription_to_db(
            db,
            tenant_id=tenant_id,
            plan=target_plan,
            sub_status=mapped_status,
            stripe_customer_id=str(obj.get("customer") or "") or None,
            stripe_subscription_id=sub_id,
            event_created_at=event_created_at,
            audit_action="billing.subscription_activated",
            audit_details={"stripe_event_id": event_id},
            **sub_details,
        )
        notify_roles(
            db,
            tenant_id=tenant_id,
            roles=[Role.OWNER],
            type="billing_alert",
            severity="success",
            title=f"Subscription Upgraded to {get_plan_limits(target_plan).display_name}",
            body="Your workspace subscription is active and higher plan quotas are now unlocked.",
            link_url="/settings",
        )

    elif event_type in (
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    ):
        raw_status = (
            "canceled"
            if event_type == "customer.subscription.deleted"
            else str(obj.get("status") or "active")
        )
        mapped_status = map_stripe_status(raw_status)
        items_data = ((obj.get("items") or {}).get("data") or [])
        price_id = ((items_data[0].get("price") or {}).get("id")) if items_data else None
        detected_plan = price_id_to_plan(price_id)
        if detected_plan is None:
            plan_str = str(meta.get("plan") or "free").lower()
            detected_plan = Plan(plan_str) if plan_str in ("free", "starter", "pro") else Plan.FREE

        sub_details = extract_subscription_details(obj)
        sync_subscription_to_db(
            db,
            tenant_id=tenant_id,
            plan=Plan.FREE if mapped_status == SubscriptionStatus.CANCELED else detected_plan,
            sub_status=mapped_status,
            stripe_customer_id=str(obj.get("customer") or "") or None,
            stripe_subscription_id=str(obj.get("id") or "") or None,
            event_created_at=event_created_at,
            audit_action=(
                "billing.subscription_canceled"
                if mapped_status == SubscriptionStatus.CANCELED
                else (
                    "billing.subscription_created"
                    if event_type == "customer.subscription.created"
                    else "billing.subscription_updated"
                )
            ),
            audit_details={"stripe_event_id": event_id},
            **sub_details,
        )
        if mapped_status == SubscriptionStatus.CANCELED:
            notify_roles(
                db,
                tenant_id=tenant_id,
                roles=[Role.OWNER],
                type="billing_alert",
                severity="warning",
                title="Subscription Canceled",
                body="Your workspace has reverted to the Free plan.",
                link_url="/settings",
            )
        else:
            notify_roles(
                db,
                tenant_id=tenant_id,
                roles=[Role.OWNER],
                type="billing_alert",
                severity="info",
                title=f"Subscription Updated ({get_plan_limits(detected_plan).display_name})",
                body="Your workspace subscription details were updated.",
                link_url="/settings",
            )

    elif event_type == "invoice.payment_failed":
        upsert_invoice_to_db(
            db, tenant_id=tenant_id, invoice_obj=obj, event_created_at=event_created_at
        )
        existing = db.scalar(
            select(Subscription)
            .where(Subscription.tenant_id == tenant_id)
            .order_by(Subscription.created_at.desc())
        )
        if existing:
            existing.status = SubscriptionStatus.PAST_DUE
            db.flush()
            _audit_billing(
                db,
                tenant_id=tenant_id,
                action="billing.payment_failed",
                entity_id=str(existing.id),
                details={"stripe_event_id": event_id, "invoice_id": obj.get("id")},
            )
            notify_roles(
                db,
                tenant_id=tenant_id,
                roles=[Role.OWNER],
                type="billing_alert",
                severity="error",
                title="Subscription Payment Failed",
                body="Your latest Stripe invoice failed. Please update your payment method in Settings.",
                link_url="/settings",
            )

    elif event_type == "invoice.payment_succeeded":
        upsert_invoice_to_db(
            db, tenant_id=tenant_id, invoice_obj=obj, event_created_at=event_created_at
        )
        existing = db.scalar(
            select(Subscription)
            .where(
                Subscription.tenant_id == tenant_id,
                Subscription.status == SubscriptionStatus.PAST_DUE,
            )
            .order_by(Subscription.created_at.desc())
        )
        if existing:
            existing.status = SubscriptionStatus.ACTIVE
            db.flush()
            _audit_billing(
                db,
                tenant_id=tenant_id,
                action="billing.payment_recovered",
                entity_id=str(existing.id),
                details={"stripe_event_id": event_id, "invoice_id": obj.get("id")},
            )
            notify_roles(
                db,
                tenant_id=tenant_id,
                roles=[Role.OWNER],
                type="billing_alert",
                severity="success",
                title="Subscription Payment Recovered",
                body="Your Stripe payment succeeded and your subscription is active again.",
                link_url="/settings",
            )

    elif event_type == "customer.deleted":
        sync_subscription_to_db(
            db,
            tenant_id=tenant_id,
            plan=Plan.FREE,
            sub_status=SubscriptionStatus.CANCELED,
            clear_stripe_ids=True,
            cancel_at_period_end=False,
            audit_action="billing.customer_deleted",
            audit_details={"stripe_event_id": event_id, "deleted_customer_id": obj.get("id")},
        )

    if event_id:
        _audit_billing(
            db,
            tenant_id=tenant_id,
            action="billing.webhook_processed",
            entity_id=event_id,
            details={"event_type": event_type},
        )
        db.flush()

    return {"received": True, "event_type": event_type, "tenant_id": str(tenant_id)}
