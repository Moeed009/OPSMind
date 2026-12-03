"""Break-glass CLI to reset the singleton platform Super Admin's MFA state.

Requires DB owner credentials via DATABASE_URL and an explicit confirmation flag
(--confirm-reset-mfa). Clears TOTP state and recovery codes, revokes all active
Super Admin sessions, and records a platform_security_logs audit entry.
"""
from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select

# Allow running directly as `python scripts/reset_superadmin_mfa.py` from backend/
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import Settings, get_settings  # noqa: E402
from app.db.models.platform_admin import (  # noqa: E402
    PlatformAdmin,
    PlatformAdminMfaChallenge,
    PlatformAdminRecoveryCode,
    PlatformAdminSession,
)
from app.db.platform_session import get_platform_session_factory  # noqa: E402
from app.services.platform_security_log import record_platform_security_event  # noqa: E402


def reset_superadmin_mfa(
    *,
    confirm: bool = False,
    reason: str = "break-glass MFA reset",
    settings: Settings | None = None,
) -> dict[str, object]:
    """Clear Super Admin MFA + recovery codes, revoke all sessions, and log the action."""
    if not confirm:
        raise RuntimeError(
            "Refusing to reset Super Admin MFA without explicit confirmation "
            "(pass --confirm-reset-mfa)."
        )
    cfg = settings or get_settings()
    if not (cfg.database_url or "").strip():
        raise RuntimeError("DATABASE_URL (DB owner credentials) is required.")

    clean_reason = (reason or "").strip() or "break-glass MFA reset"
    now_dt = datetime.now(UTC)

    with get_platform_session_factory()() as db, db.begin():
        admin = db.scalar(
            select(PlatformAdmin).where(PlatformAdmin.singleton_key.is_(True))
        )
        if admin is None:
            raise RuntimeError("No platform_admins singleton row found.")

        rc_deleted = (
            db.execute(
                delete(PlatformAdminRecoveryCode).where(
                    PlatformAdminRecoveryCode.admin_id == admin.id
                )
            ).rowcount
            or 0
        )
        challenges_deleted = (
            db.execute(
                delete(PlatformAdminMfaChallenge).where(
                    PlatformAdminMfaChallenge.admin_id == admin.id
                )
            ).rowcount
            or 0
        )

        admin.mfa_enabled = False
        admin.mfa_secret_ciphertext = None
        admin.mfa_secret_key_id = None
        admin.mfa_last_totp_step = None
        admin.mfa_enrolled_at = None
        admin.sessions_revoked_at = now_dt

        active_sessions = db.scalars(
            select(PlatformAdminSession).where(
                PlatformAdminSession.admin_id == admin.id,
                PlatformAdminSession.revoked_at.is_(None),
            )
        ).all()
        for sess in active_sessions:
            sess.revoked_at = now_dt
            sess.revoked_reason = "mfa_breakglass_reset"

        record_platform_security_event(
            db,
            action="superadmin.mfa_breakglass_reset",
            outcome="succeeded",
            actor_admin_id=admin.id,
            actor_email=admin.email,
            target_type="platform_admin",
            target_id=str(admin.id),
            details={
                "reason": clean_reason,
                "recovery_codes_deleted": int(rc_deleted),
                "challenges_deleted": int(challenges_deleted),
                "sessions_revoked": True,
            },
        )
        return {
            "admin_id": str(admin.id),
            "email": admin.email,
            "mfa_cleared": True,
            "recovery_codes_deleted": int(rc_deleted),
            "challenges_deleted": int(challenges_deleted),
            "sessions_revoked_at": now_dt.isoformat(),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Break-glass reset of OpsMind platform Super Admin MFA."
    )
    parser.add_argument(
        "--confirm-reset-mfa",
        action="store_true",
        help="Required explicit confirmation flag to clear Super Admin MFA and revoke all sessions.",
    )
    parser.add_argument(
        "--reason",
        default="break-glass MFA reset",
        help="Audit reason recorded in platform_security_logs.",
    )
    args = parser.parse_args(argv)
    result = reset_superadmin_mfa(confirm=args.confirm_reset_mfa, reason=args.reason)
    print(
        f"Super Admin MFA reset complete for {result['email']}: "
        f"recovery_codes_deleted={result['recovery_codes_deleted']}, "
        f"sessions_revoked_at={result['sessions_revoked_at']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
