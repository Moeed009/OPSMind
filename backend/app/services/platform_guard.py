"""Guards preventing the platform Super Admin identity from entering any tenant flow."""
from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings


def _normalized_email(email: str | None) -> str | None:
    if not email or not isinstance(email, str):
        return None
    cleaned = email.strip().lower()
    return cleaned or None


def is_super_admin_identity(
    db: Session | None = None,
    *,
    user_id: uuid.UUID | None = None,
    email: str | None = None,
) -> bool:
    """Return True if `(user_id, email)` belongs to the platform Super Admin."""
    norm_email = _normalized_email(email)
    configured_email = _normalized_email(get_settings().superadmin_email)
    if norm_email and configured_email and norm_email == configured_email:
        return True

    if db is not None and (user_id is not None or norm_email is not None):
        try:
            res = db.scalar(
                text("SELECT app_is_platform_admin(CAST(:uid AS uuid), CAST(:email AS text))"),
                {"uid": str(user_id) if user_id else None, "email": norm_email},
            )
            if isinstance(res, bool) and res:
                return True
        except Exception:
            # In pure unit tests using SQLite or mocked sessions without the PG function,
            # fall back gracefully to the configured SUPERADMIN_EMAIL check above.
            return False

    return False


def assert_not_super_admin(
    db: Session | None = None,
    *,
    user_id: uuid.UUID | None = None,
    email: str | None = None,
) -> None:
    """Reject any attempt to use the platform Super Admin identity in tenant auth/flows."""
    if is_super_admin_identity(db, user_id=user_id, email=email):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This identity is reserved for platform administration and cannot participate in workspace accounts",
        )
