import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import ConnectionStatus
from app.db.fk import tenant_fk
from app.db.mixins import TenantScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import enum_column


class Connection(UUIDPrimaryKeyMixin, TimestampMixin, TenantScopedMixin, Base):
    __tablename__ = "connections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint(
            "tenant_id",
            "department_id",
            "provider",
            "external_account_id",
            name="uq_connections_tenant_dept_provider_account",
        ),
        tenant_fk("department_id", "departments", ondelete="SET NULL"),
        CheckConstraint(
            "provider IN ('gmail', 'google_drive', 'google_calendar', 'google_sheets', 'slack', 'hubspot', 'zoho_books') "
            "OR (status = 'revoked' AND credentials_ciphertext IS NULL)",
            name="provider",
        ),
        Index("ix_connections_tenant_id_department_id", "tenant_id", "department_id"),
        # F1-11: NULL department_id is "distinct" in the unique key above, so enforce one live
        # company-wide connection per account with a partial unique index.
        Index(
            "uq_connections_company_wide_account",
            "tenant_id",
            "provider",
            "external_account_id",
            unique=True,
            postgresql_where=text("department_id IS NULL AND status <> 'revoked'"),
        ),
    )

    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    provider: Mapped[str] = mapped_column(String(50))
    display_name: Mapped[str] = mapped_column(String(200))
    external_account_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[ConnectionStatus] = mapped_column(
        enum_column(ConnectionStatus, "connection_status"),
        default=ConnectionStatus.PENDING,
        server_default=ConnectionStatus.PENDING.value,
    )
    credentials_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    credentials_key_id: Mapped[str | None] = mapped_column(String(64))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    webhook_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_cursor: Mapped[str | None] = mapped_column(String(255))
    history_imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_health_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )