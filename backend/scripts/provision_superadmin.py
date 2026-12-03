"""Idempotent CLI/library to provision the single platform Super Admin from environment variables.

Reads SUPERADMIN_EMAIL, SUPERADMIN_PASSWORD, and optional SUPERADMIN_FULL_NAME via Settings.
Never prints, logs, or echoes passwords or secrets.
"""
from __future__ import annotations

import pathlib
import re
import sys
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import Settings, get_settings  # noqa: E402
from app.db.models.platform_admin import PlatformAdmin  # noqa: E402
from app.db.platform_session import get_platform_session_factory  # noqa: E402
from app.services.platform_security_log import record_platform_security_event  # noqa: E402
from app.services.supabase_auth import SupabaseAuthError, SupabaseAuthService  # noqa: E402

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_credentials(email: str, password: str) -> str:
    norm_email = (email or "").strip().lower()
    if not norm_email or not _EMAIL_RE.match(norm_email):
        raise ValueError("SUPERADMIN_EMAIL must be a valid email address.")
    if not password or len(password) < 12 or password != password.strip():
        raise ValueError(
            "SUPERADMIN_PASSWORD must be at least 12 characters with no leading/trailing spaces."
        )
    if password.lower() == norm_email:
        raise ValueError("SUPERADMIN_PASSWORD must not equal SUPERADMIN_EMAIL.")
    return norm_email


def _resolve_or_create_supabase_admin(
    auth_service: Any,
    *,
    email: str,
    password: str,
    full_name: str | None,
) -> uuid.UUID:
    try:
        created = auth_service.create_admin_user(
            email=email,
            password=password,
            full_name=full_name,
        )
        user_obj = created.get("user") if isinstance(created.get("user"), dict) else created
        uid_raw = user_obj.get("id")
        if uid_raw:
            return uuid.UUID(str(uid_raw))
    except SupabaseAuthError as exc:
        msg = exc.message.lower()
        if exc.status_code not in (400, 409, 422) and "already" not in msg and "exists" not in msg:
            raise RuntimeError(
                f"Failed to provision Super Admin in Supabase Auth (status={exc.status_code})."
            ) from exc

    existing = auth_service.list_admin_users_by_email(email)
    if not existing or not existing.get("id"):
        raise RuntimeError(
            "Super Admin email already exists in Supabase Auth or could not be located via Admin API."
        )
    return uuid.UUID(str(existing["id"]))


def provision_superadmin(
    *,
    settings: Settings | None = None,
    auth_service: Any | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> dict[str, Any]:
    """Create or verify the sole platform Super Admin row idempotently."""
    cfg = settings or get_settings()
    norm_email = _validate_credentials(cfg.superadmin_email, cfg.superadmin_password)
    full_name = (cfg.superadmin_full_name or "").strip() or None
    svc = auth_service or SupabaseAuthService()
    factory = session_factory or get_platform_session_factory()

    with factory() as db, db.begin():
        existing_admin = db.scalar(
            select(PlatformAdmin).where(PlatformAdmin.singleton_key.is_(True))
        )
        if existing_admin is not None and existing_admin.email != norm_email:
            record_platform_security_event(
                action="superadmin.provision_rejected",
                outcome="failed",
                actor_email=norm_email,
                target_type="platform_admin",
                target_id=str(existing_admin.id),
                details={"reason": "different_superadmin_already_exists"},
            )
            raise RuntimeError(
                "A different platform Super Admin already exists. "
                "Only one Super Admin is permitted on this platform."
            )

        tenant_user_row = db.execute(
            text("SELECT id FROM users WHERE lower(email) = :e LIMIT 1"),
            {"e": norm_email},
        ).one_or_none()
        if tenant_user_row is not None:
            record_platform_security_event(
                action="superadmin.provision_failed",
                outcome="failed",
                actor_email=norm_email,
                target_type="platform_admin",
                details={"reason": "email_exists_in_tenant_users"},
            )
            raise RuntimeError(
                "Refusing to provision Super Admin: email already exists in tenant `users` table."
            )

        tenant_invite_row = db.execute(
            text(
                "SELECT id FROM invitations WHERE lower(email) = :e "
                "AND accepted_at IS NULL AND revoked_at IS NULL LIMIT 1"
            ),
            {"e": norm_email},
        ).one_or_none()
        if tenant_invite_row is not None:
            record_platform_security_event(
                action="superadmin.provision_failed",
                outcome="failed",
                actor_email=norm_email,
                target_type="platform_admin",
                details={"reason": "active_tenant_invitation_exists"},
            )
            raise RuntimeError(
                "Refusing to provision Super Admin: email has an active tenant invitation."
            )

        try:
            supa_uid = _resolve_or_create_supabase_admin(
                svc,
                email=norm_email,
                password=cfg.superadmin_password,
                full_name=full_name,
            )
        except Exception:
            record_platform_security_event(
                action="superadmin.provision_failed",
                outcome="failed",
                actor_email=norm_email,
                target_type="platform_admin",
                details={"reason": "supabase_auth_provision_failed"},
            )
            raise

        if existing_admin is not None:
            if existing_admin.supabase_user_id != supa_uid:
                record_platform_security_event(
                    action="superadmin.provision_rejected",
                    outcome="failed",
                    actor_email=norm_email,
                    target_type="platform_admin",
                    target_id=str(existing_admin.id),
                    details={"reason": "supabase_uid_mismatch"},
                )
                raise RuntimeError(
                    "Existing platform Super Admin is bound to a different Supabase Auth user ID."
                )
            if full_name and existing_admin.full_name != full_name:
                existing_admin.full_name = full_name
            record_platform_security_event(
                db,
                action="superadmin.provision_verified",
                outcome="succeeded",
                actor_admin_id=existing_admin.id,
                actor_email=existing_admin.email,
                target_type="platform_admin",
                target_id=str(existing_admin.id),
                details={"idempotent": True},
            )
            return {"status": "verified", "admin_id": str(existing_admin.id)}

        admin = PlatformAdmin(
            supabase_user_id=supa_uid,
            email=norm_email,
            full_name=full_name,
            singleton_key=True,
        )
        db.add(admin)
        db.flush()
        record_platform_security_event(
            db,
            action="superadmin.provisioned",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            details={"idempotent": False},
        )
        return {"status": "created", "admin_id": str(admin.id)}


def main() -> int:
    try:
        res = provision_superadmin()
        print(f"Super Admin provisioning {res['status']} (admin_id={res['admin_id']}).")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
