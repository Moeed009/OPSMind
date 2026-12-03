import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PlatformAiControl(Base):
    """Single row holding the platform-wide AI provider mode. `opsmind_app` may read only `mode`."""

    __tablename__ = "platform_ai_control"
    __table_args__ = (
        CheckConstraint("singleton_key IS TRUE", name="singleton_key_true"),
        CheckConstraint(
            "mode IN ('default','groq_first','gemini_first','groq_only','gemini_only','all_off')",
            name="mode",
        ),
    )

    singleton_key: Mapped[bool] = mapped_column(
        Boolean, primary_key=True, default=True, server_default=true()
    )
    mode: Mapped[str] = mapped_column(String(20), server_default="default")
    reason: Mapped[str | None] = mapped_column(String(500))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
