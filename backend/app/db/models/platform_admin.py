"""Singleton platform Super Admin model and MFA tables (isolated from tenant users)."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
    false,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import UUIDPrimaryKeyMixin


class PlatformAdmin(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "platform_admins"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("singleton_key IS TRUE", name="singleton_key_true"),
    )

    supabase_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    singleton_key: Mapped[bool] = mapped_column(
        Boolean, unique=True, nullable=False, default=True, server_default=true()
    )
    sessions_revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # RFC 6238 TOTP MFA state (AES-GCM encrypted via connector keyring; never exposed after setup).
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    mfa_secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    mfa_secret_key_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mfa_last_totp_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mfa_enrolled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PlatformAdminRecoveryCode(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "platform_admin_recovery_codes"

    admin_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_salt: Mapped[str] = mapped_column(String(64), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlatformAdminMfaChallenge(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "platform_admin_mfa_challenges"

    admin_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default="5")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
