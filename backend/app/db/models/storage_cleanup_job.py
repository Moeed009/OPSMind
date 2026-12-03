import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import UUIDPrimaryKeyMixin


class StorageCleanupJob(UUIDPrimaryKeyMixin, Base):
    """A stored file of a purged company that still has to be deleted. The row goes when the file does.

    `former_tenant_id` is deliberately neither a FK nor named `tenant_id`: the job outlives the tenant.
    """

    __tablename__ = "storage_cleanup_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('pending','dead')", name="status"),
        CheckConstraint("starts_with(path, former_tenant_id::text || '/')", name="path_in_tenant"),
        Index("ix_storage_cleanup_jobs_due", "status", "next_attempt_at"),
    )

    former_tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    path: Mapped[str] = mapped_column(Text, unique=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
