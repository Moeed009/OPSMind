import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Uuid,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import UUIDPrimaryKeyMixin


class PlatformSettings(Base):

    __tablename__ = "platform_settings"
    __table_args__ = (
        CheckConstraint("singleton_key IS TRUE", name="singleton_key_true"),
        CheckConstraint("default_plan IN ('free','starter','pro')", name="default_plan"),
    )

    singleton_key: Mapped[bool] = mapped_column(
        Boolean, primary_key=True, default=True, server_default=true()
    )
    signup_open: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    default_plan: Mapped[str] = mapped_column(String(20), default="free", server_default="free")
    maintenance_mode: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    maintenance_message: Mapped[str | None] = mapped_column(String(300))
    alert_thresholds: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlatformAnnouncement(UUIDPrimaryKeyMixin, Base):

    __tablename__ = "platform_announcements"
    __table_args__ = (
        CheckConstraint("severity IN ('info','warning','critical')", name="severity"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="schedule"),
    )

    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(2000))
    severity: Mapped[str] = mapped_column(String(20))
    audience_tenant_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlatformMetricSnapshot(Base):

    __tablename__ = "platform_metric_snapshots"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    companies_total: Mapped[int] = mapped_column(Integer)
    companies_active: Mapped[int] = mapped_column(Integer)
    mrr_minor: Mapped[int] = mapped_column(BigInteger)
    plan_counts: Mapped[dict] = mapped_column(JSONB)
