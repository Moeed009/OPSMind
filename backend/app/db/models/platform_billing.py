import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TenantScopedMixin, UUIDPrimaryKeyMixin


class TenantLimitOverride(TenantScopedMixin, Base):

    __tablename__ = "tenant_limit_overrides"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint(
            "coalesce(max_members, 0) >= 0 AND coalesce(max_active_workflows, 0) >= 0 "
            "AND coalesce(max_monthly_runs, 0) >= 0 AND coalesce(monthly_ai_cost_cap_usd, 0) >= 0 "
            "AND coalesce(max_social_videos, 0) >= 0",
            name="non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    max_members: Mapped[int | None] = mapped_column(Integer)
    max_active_workflows: Mapped[int | None] = mapped_column(Integer)
    max_monthly_runs: Mapped[int | None] = mapped_column(Integer)
    max_social_videos: Mapped[int | None] = mapped_column(Integer)
    monthly_ai_cost_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BillingInvoice(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):

    __tablename__ = "billing_invoices"
    __table_args__ = (
        CheckConstraint("amount_due >= 0 AND amount_paid >= 0 AND amount_refunded >= 0", name="amounts"),
        Index("ix_billing_invoices_tenant_id_invoiced_at", "tenant_id", "invoiced_at"),
    )

    stripe_invoice_id: Mapped[str] = mapped_column(String(255), unique=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), index=True)
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(String(255), index=True)
    number: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    currency: Mapped[str] = mapped_column(String(3))
    amount_due: Mapped[int] = mapped_column(BigInteger)
    amount_paid: Mapped[int] = mapped_column(BigInteger)
    amount_refunded: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invoiced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hosted_invoice_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_pdf: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BillingRefund(TenantScopedMixin, Base):

    __tablename__ = "billing_refunds"
    __table_args__ = (CheckConstraint("amount > 0", name="amount_positive"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("billing_invoices.id", ondelete="CASCADE"), index=True
    )
    amount: Mapped[int] = mapped_column(BigInteger)
    stripe_refund_id: Mapped[str] = mapped_column(String(255), unique=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
