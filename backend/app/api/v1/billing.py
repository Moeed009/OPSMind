from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any, Literal

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.deps import DbSession, TenantContext
from app.api.rbac import require_permission
from app.core.config import get_settings
from app.core.permissions import Permission
from app.db.enums import Plan, SubscriptionStatus
from app.db.models import Subscription, Tenant
from app.services import billing as billing_svc

logger = logging.getLogger("opsmind.api.billing")

router = APIRouter(prefix="/billing", tags=["billing"])
webhook_alias_router = APIRouter(
    prefix="/api/v1/billing", tags=["billing"], include_in_schema=False
)

ReadTenantCtx = Annotated[TenantContext, Depends(require_permission(Permission.USAGE_READ))]
BillingManageCtx = Annotated[TenantContext, Depends(require_permission(Permission.BILLING_MANAGE))]


class CheckoutSessionRequest(BaseModel):
    plan: Literal["starter", "pro", "advance"]


class VerifySessionRequest(BaseModel):
    session_id: str


class PlanQuotaOut(BaseModel):
    max_active_workflows: int | None
    max_members: int | None
    max_monthly_runs: int | None
    monthly_ai_cost_cap_usd: float


class UsageSummaryOut(BaseModel):
    active_workflows: int
    members: int
    active_members: int
    pending_invitations: int
    monthly_runs: int
    monthly_ai_spend_usd: float


class BillingStatusOut(BaseModel):
    plan: str
    plan_display_name: str
    status: str
    stripe_mode: Literal["test", "live", "unconfigured"]
    stripe_configured: bool
    has_stripe_customer: bool
    current_period_end: datetime | None = None
    cancel_at_period_end: bool = False
    monthly_ai_cost_cap_usd: float
    limits: PlanQuotaOut
    usage: UsageSummaryOut


@router.get("/status", response_model=BillingStatusOut)
def get_billing_status(ctx: ReadTenantCtx) -> BillingStatusOut:
    settings = get_settings()
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")

    sub = ctx.db.scalar(
        select(Subscription)
        .where(Subscription.tenant_id == ctx.tenant_id)
        .order_by(Subscription.created_at.desc())
    )
    limits = billing_svc.get_plan_limits(tenant.plan)
    usage = billing_svc.get_usage_summary(ctx.db, ctx.tenant_id)
    mode = billing_svc.get_stripe_mode()

    return BillingStatusOut(
        plan=tenant.plan.value,
        plan_display_name=limits.display_name,
        status=sub.status.value if sub else SubscriptionStatus.ACTIVE.value,
        stripe_mode=mode,
        stripe_configured=bool(
            mode != "unconfigured"
            and settings.stripe_price_starter.strip()
            and settings.stripe_price_pro.strip()
        ),
        has_stripe_customer=bool(sub and sub.stripe_customer_id),
        current_period_end=sub.current_period_end if sub else None,
        cancel_at_period_end=bool(sub.cancel_at_period_end) if sub else False,
        monthly_ai_cost_cap_usd=float(tenant.monthly_ai_cost_cap_usd or limits.monthly_ai_cost_cap_usd),
        limits=PlanQuotaOut(
            max_active_workflows=limits.max_active_workflows,
            max_members=limits.max_members,
            max_monthly_runs=limits.max_monthly_runs,
            monthly_ai_cost_cap_usd=float(limits.monthly_ai_cost_cap_usd),
        ),
        usage=UsageSummaryOut(**usage),
    )


@router.post("/checkout-session")
def create_checkout_session(
    body: CheckoutSessionRequest,
    ctx: BillingManageCtx,
) -> dict[str, str]:
    _secret, price_map = billing_svc.require_stripe_configured()
   
    target_plan = Plan.PRO if body.plan in ("pro", "advance") else Plan.STARTER
    price_id = price_map.get(target_plan, "")
    if not price_id:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Stripe Price ID for '{target_plan.value}' plan is not configured.",
        )

    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")

    try:
        customer_id = billing_svc.get_or_create_stripe_customer(
            ctx.db, tenant=tenant, email=ctx.user.email
        )
        frontend_base = get_settings().frontend_url.rstrip("/")

        existing_sub = ctx.db.scalar(
            select(Subscription)
            .where(
                Subscription.tenant_id == ctx.tenant_id,
                Subscription.stripe_subscription_id.is_not(None),
                Subscription.status.in_(
                    [
                        SubscriptionStatus.ACTIVE,
                        SubscriptionStatus.PAST_DUE,
                    ]
                ),
            )
            .order_by(Subscription.created_at.desc())
        )
        if existing_sub and existing_sub.stripe_subscription_id:
            stripe_sub: dict[str, Any] | None = None
            try:
                stripe_sub_obj = stripe.Subscription.retrieve(existing_sub.stripe_subscription_id)
                stripe_sub = (
                    stripe_sub_obj.to_dict()
                    if hasattr(stripe_sub_obj, "to_dict")
                    else dict(stripe_sub_obj)
                )
            except stripe.InvalidRequestError as exc:
                logger.warning(
                    "Stored Stripe subscription %s not found on Stripe; creating fresh checkout: %s",
                    existing_sub.stripe_subscription_id,
                    exc,
                )

            remote_status = str((stripe_sub or {}).get("status") or "").lower()
            items = ((stripe_sub or {}).get("items") or {}).get("data") or []
            if (
                remote_status in ("active", "trialing", "past_due")
                and items
                and items[0].get("id")
            ):
                updated_obj = stripe.Subscription.modify(
                    existing_sub.stripe_subscription_id,
                    items=[{"id": items[0]["id"], "price": price_id}],
                    proration_behavior="create_prorations",
                    metadata={"tenant_id": str(ctx.tenant_id), "plan": target_plan.value},
                )
                updated_dict = (
                    updated_obj.to_dict() if hasattr(updated_obj, "to_dict") else dict(updated_obj)
                )
                period_start, period_end = billing_svc.extract_period_bounds(updated_dict)
                mapped_status = billing_svc.STRIPE_STATUS_MAP.get(
                    str(updated_dict.get("status") or "active").lower(),
                    SubscriptionStatus.ACTIVE,
                )
                billing_svc.sync_subscription_to_db(
                    ctx.db,
                    tenant_id=ctx.tenant_id,
                    plan=target_plan,
                    sub_status=mapped_status,
                    stripe_customer_id=customer_id,
                    stripe_subscription_id=existing_sub.stripe_subscription_id,
                    current_period_start=period_start,
                    current_period_end=period_end,
                    cancel_at_period_end=bool(updated_dict.get("cancel_at_period_end")),
                    audit_action="billing.subscription_upgraded",
                    actor_user_id=ctx.user.id,
                    audit_details={"plan": target_plan.value},
                )
                redirect_url = f"{frontend_base}/settings?tab=billing&upgraded=1"
                return {
                    "checkout_url": redirect_url,
                    "url": redirect_url,
                    "mode": "updated",
                    "session_id": str(existing_sub.stripe_subscription_id),
                }

        session = stripe.checkout.Session.create(
            mode="subscription",
            customer=customer_id,
            line_items=[{"price": price_id, "quantity": 1}],
            success_url=f"{frontend_base}/settings?billing=success&session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{frontend_base}/settings?billing=canceled",
            metadata={"tenant_id": str(ctx.tenant_id), "plan": target_plan.value},
            subscription_data={
                "metadata": {"tenant_id": str(ctx.tenant_id), "plan": target_plan.value}
            },
        )
    except stripe.StripeError as exc:
        logger.warning("Stripe checkout session error: %s", exc)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Stripe error: {exc.user_message or str(exc)}",
        ) from exc

    return {
        "checkout_url": str(session.url or ""),
        "url": str(session.url or ""),
        "session_id": str(session.id or ""),
    }


@router.post("/verify-session", response_model=BillingStatusOut)
def verify_checkout_session(
    body: VerifySessionRequest,
    ctx: BillingManageCtx,
) -> BillingStatusOut:
    billing_svc.require_stripe_configured()
    try:
        session_obj = stripe.checkout.Session.retrieve(
            body.session_id.strip(),
            expand=["subscription"],
        )
    except stripe.StripeError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Could not verify Stripe session: {exc.user_message or str(exc)}",
        ) from exc

    session: dict[str, Any] = session_obj.to_dict()
    meta = session.get("metadata") or {}
    if meta.get("tenant_id") != str(ctx.tenant_id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Checkout session does not belong to this workspace.",
        )

    if session.get("payment_status") not in ("paid", "no_payment_required"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Checkout payment is not completed yet.")

    stripe_sub = session.get("subscription")
    if stripe_sub and not isinstance(stripe_sub, dict):
        try:
            stripe_sub = stripe.Subscription.retrieve(str(stripe_sub)).to_dict()
        except stripe.StripeError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                f"Could not load the Stripe subscription: {exc.user_message or str(exc)}",
            ) from exc
    if not isinstance(stripe_sub, dict) or not stripe_sub.get("id"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Checkout session has no subscription.")

   
    live_status = str(stripe_sub.get("status") or "")
    if live_status not in billing_svc.STRIPE_ENTITLED_STATUSES:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"The subscription for this checkout is not active (status: {live_status or 'unknown'}).",
        )

    items = (stripe_sub.get("items") or {}).get("data") or []
    price_id = ((items[0].get("price") or {}).get("id")) if items else None
    target_plan = billing_svc.price_id_to_plan(price_id)
    if target_plan is None:
        plan_str = str(meta.get("plan") or "starter").lower()
        target_plan = Plan(plan_str) if plan_str in ("starter", "pro") else Plan.STARTER
    sub_id = str(stripe_sub["id"])
    period_start, period_end = billing_svc.extract_period_bounds(stripe_sub)
    cancel_at_end = bool(stripe_sub.get("cancel_at_period_end"))

    billing_svc.sync_subscription_to_db(
        ctx.db,
        tenant_id=ctx.tenant_id,
        plan=target_plan,
        sub_status=billing_svc.STRIPE_STATUS_MAP[live_status],
        stripe_customer_id=str(session.get("customer") or ""),
        stripe_subscription_id=sub_id,
        current_period_start=period_start,
        current_period_end=period_end,
        cancel_at_period_end=cancel_at_end,
        audit_action="billing.subscription_verified",
        actor_user_id=ctx.user.id,
        audit_details={"session_id": body.session_id.strip()},
    )
    return get_billing_status(ctx)


@router.post("/portal-session")
def create_portal_session(ctx: BillingManageCtx) -> dict[str, str]:
    billing_svc.require_stripe_configured()
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tenant not found.")

    try:
        customer_id = billing_svc.get_or_create_stripe_customer(
            ctx.db, tenant=tenant, email=ctx.user.email
        )
        frontend_base = get_settings().frontend_url.rstrip("/")
        portal = stripe.billing_portal.Session.create(
            customer=customer_id,
            return_url=f"{frontend_base}/settings",
        )
    except stripe.StripeError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Stripe Customer Portal error: {exc.user_message or str(exc)}",
        ) from exc

    return {"portal_url": str(portal.url or "")}


async def _handle_stripe_webhook(request: Request, db: DbSession) -> dict[str, Any]:
    settings = get_settings()
    webhook_secret = settings.stripe_webhook_secret.strip()
    if not webhook_secret:
        get_settings.cache_clear()
        settings = get_settings()
        webhook_secret = settings.stripe_webhook_secret.strip()
    if not webhook_secret:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "STRIPE_WEBHOOK_SECRET is not configured.",
        )

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    try:
        event_obj = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid webhook payload.") from exc
    except stripe.SignatureVerificationError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Invalid Stripe webhook signature."
        ) from exc

    return await run_in_threadpool(billing_svc.process_stripe_webhook_event, db, event_obj.to_dict())


@router.post("/webhook")
async def stripe_webhook(request: Request, db: DbSession) -> dict[str, Any]:
    return await _handle_stripe_webhook(request, db)


@webhook_alias_router.post("/webhook")
async def stripe_webhook_v1_alias(request: Request, db: DbSession) -> dict[str, Any]:
    return await _handle_stripe_webhook(request, db)
