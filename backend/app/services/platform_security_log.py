"""Append-only platform security logger (persists to platform_security_logs)."""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.db.models.platform_security_log import PlatformSecurityLog
from app.db.platform_session import get_platform_session_factory

logger = logging.getLogger("opsmind.platform.security_log")


def extract_request_meta(request: Request | None) -> tuple[str | None, str | None]:
    if request is None:
        return None, None
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        ip = fwd.split(",", 1)[0].strip()[:64] or None
    else:
        ip = request.client.host[:64] if request.client and request.client.host else None
    ua = (request.headers.get("user-agent") or "").strip()[:512] or None
    return ip, ua


def record_platform_security_event(
    db: Session | None = None,
    *,
    action: str,
    outcome: str = "succeeded",
    actor_admin_id: uuid.UUID | None = None,
    actor_email: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Write an append-only row to `platform_security_logs`.

    When `db` is None, commits in its own short transaction so failed auth attempts
    are persisted even when the caller raises an HTTPException.
    """
    entry = PlatformSecurityLog(
        actor_admin_id=actor_admin_id,
        actor_email=actor_email.strip().lower()[:320] if actor_email else None,
        action=action[:100],
        target_type=target_type[:64] if target_type else None,
        target_id=target_id[:128] if target_id else None,
        outcome=outcome[:32],
        ip_address=ip_address[:64] if ip_address else None,
        user_agent=user_agent[:512] if user_agent else None,
        details=dict(details or {}),
    )
    if db is not None:
        db.add(entry)
        db.flush()
        return

    try:
        factory = get_platform_session_factory()
        with factory() as session, session.begin():
            session.add(entry)
    except Exception as exc:
        logger.warning("Failed to persist platform security log (%s): %s", action, exc)
