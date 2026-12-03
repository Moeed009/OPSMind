"""Cryptographic token helpers for the isolated platform Super Admin session."""
from __future__ import annotations

import hashlib
import time
import uuid
from typing import Any, Literal

import jwt

from app.core.config import Settings, get_settings, validate_superadmin_startup_settings
from app.core.security import AuthError

SUPERADMIN_ISSUER = "opsmind-platform"
SUPERADMIN_ACCESS_AUDIENCE = "opsmind-superadmin"
SUPERADMIN_REFRESH_AUDIENCE = "opsmind-superadmin-refresh"
SUPERADMIN_MFA_CHALLENGE_AUDIENCE = "opsmind-superadmin-mfa"
SUPERADMIN_SCOPE = "superadmin"
SUPERADMIN_MFA_ENROLL_SCOPE = "superadmin_mfa_enroll"
SUPERADMIN_MFA_CHALLENGE_SCOPE = "superadmin_mfa_challenge"


class SuperAdminAuthError(AuthError):
    """Raised when a platform Super Admin token is missing, invalid, expired, or wrong-scope."""


def hash_jti(jti: str) -> str:
    """Return a SHA-256 hex digest of a JWT ID (only hashes are persisted in DB)."""
    return hashlib.sha256(jti.encode("utf-8")).hexdigest()


def _require_signing_secret(settings: Settings) -> str:
    validate_superadmin_startup_settings(settings)
    return settings.superadmin_jwt_secret.strip()


def superadmin_session_seconds_left(
    session_start: int, *, settings: Settings, now: int | None = None
) -> int:
    """Seconds until the absolute session limit; refreshing never extends it."""
    current = int(time.time()) if now is None else now
    return session_start + int(settings.superadmin_refresh_token_ttl_hours) * 3600 - current


def encode_superadmin_access_token(
    *,
    admin_id: uuid.UUID,
    supabase_user_id: uuid.UUID,
    email: str,
    sid: uuid.UUID | None = None,
    jti: str | None = None,
    session_start: int | None = None,
    scope: str = SUPERADMIN_SCOPE,
    mfa: bool = False,
    settings: Settings | None = None,
) -> tuple[str, int]:
    """Sign a short-lived (15-30 min) Super Admin access JWT with aud='opsmind-superadmin'."""
    cfg = settings or get_settings()
    secret = _require_signing_secret(cfg)
    now = int(time.time())
    started = now if session_start is None else session_start
    # Never outlive the absolute session limit measured from the original login.
    ttl_seconds = min(
        int(cfg.superadmin_access_token_ttl_minutes) * 60,
        superadmin_session_seconds_left(started, settings=cfg, now=now),
    )
    session_id = sid or uuid.uuid4()
    token_jti = jti or uuid.uuid4().hex
    payload = {
        "iss": SUPERADMIN_ISSUER,
        "aud": SUPERADMIN_ACCESS_AUDIENCE,
        "sub": str(supabase_user_id),
        "admin_id": str(admin_id),
        "sid": str(session_id),
        "email": email.strip().lower(),
        "scope": scope,
        "mfa": bool(mfa),
        "token_type": "access",
        "iat": now,
        "session_start": started,
        "exp": now + ttl_seconds,
        "jti": token_jti,
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    return token, ttl_seconds


def encode_superadmin_refresh_token(
    *,
    admin_id: uuid.UUID,
    supabase_user_id: uuid.UUID,
    email: str,
    sid: uuid.UUID | None = None,
    jti: str | None = None,
    session_start: int | None = None,
    mfa: bool = False,
    settings: Settings | None = None,
) -> tuple[str, int]:
    """Sign a platform-scoped Super Admin refresh JWT with aud='opsmind-superadmin-refresh'."""
    cfg = settings or get_settings()
    secret = _require_signing_secret(cfg)
    now = int(time.time())
    started = now if session_start is None else session_start
    ttl_seconds = superadmin_session_seconds_left(started, settings=cfg, now=now)
    session_id = sid or uuid.uuid4()
    token_jti = jti or uuid.uuid4().hex
    payload = {
        "iss": SUPERADMIN_ISSUER,
        "aud": SUPERADMIN_REFRESH_AUDIENCE,
        "sub": str(supabase_user_id),
        "admin_id": str(admin_id),
        "sid": str(session_id),
        "email": email.strip().lower(),
        "scope": SUPERADMIN_SCOPE,
        "mfa": bool(mfa),
        "token_type": "refresh",
        "iat": now,
        "session_start": started,
        "exp": now + ttl_seconds,
        "jti": token_jti,
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    return token, ttl_seconds


def encode_superadmin_mfa_challenge_token(
    *,
    admin_id: uuid.UUID,
    supabase_user_id: uuid.UUID,
    email: str,
    challenge_id: uuid.UUID,
    settings: Settings | None = None,
) -> tuple[str, int]:
    """Sign a short-lived, single-use MFA challenge JWT bound to a DB challenge row."""
    cfg = settings or get_settings()
    secret = _require_signing_secret(cfg)
    now = int(time.time())
    ttl_seconds = max(60, int(cfg.superadmin_mfa_challenge_ttl_seconds))
    payload = {
        "iss": SUPERADMIN_ISSUER,
        "aud": SUPERADMIN_MFA_CHALLENGE_AUDIENCE,
        "sub": str(supabase_user_id),
        "admin_id": str(admin_id),
        "email": email.strip().lower(),
        "scope": SUPERADMIN_MFA_CHALLENGE_SCOPE,
        "token_type": "mfa_challenge",
        "challenge_id": str(challenge_id),
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    return token, ttl_seconds


def decode_superadmin_token(
    token: str,
    *,
    expected_type: Literal["access", "refresh", "mfa_challenge"] = "access",
    allowed_scopes: tuple[str, ...] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Verify a platform Super Admin JWT (HS256, issuer, audience, scope, token_type, expiry)."""
    cfg = settings or get_settings()
    secret = _require_signing_secret(cfg)
    if expected_type == "access":
        expected_aud = SUPERADMIN_ACCESS_AUDIENCE
        scopes = allowed_scopes or (SUPERADMIN_SCOPE,)
    elif expected_type == "refresh":
        expected_aud = SUPERADMIN_REFRESH_AUDIENCE
        scopes = allowed_scopes or (SUPERADMIN_SCOPE,)
    else:
        expected_aud = SUPERADMIN_MFA_CHALLENGE_AUDIENCE
        scopes = allowed_scopes or (SUPERADMIN_MFA_CHALLENGE_SCOPE,)

    required_claims = ["exp", "iat", "sub", "aud", "iss", "admin_id", "scope", "token_type", "jti"]
    if expected_type in ("access", "refresh"):
        required_claims.append("sid")

    try:
        alg = jwt.get_unverified_header(token).get("alg")
        if alg != "HS256":
            raise SuperAdminAuthError("Unsupported Super Admin token algorithm")

        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=expected_aud,
            issuer=SUPERADMIN_ISSUER,
            options={"require": required_claims},
            leeway=5,
        )
        if claims.get("scope") not in scopes:
            raise SuperAdminAuthError("Invalid Super Admin token scope")
        if claims.get("token_type") != expected_type:
            raise SuperAdminAuthError("Invalid Super Admin token type")
        uuid.UUID(str(claims["sub"]))
        uuid.UUID(str(claims["admin_id"]))
        if not str(claims.get("jti") or "").strip():
            raise SuperAdminAuthError("Missing Super Admin token jti")
        if expected_type == "mfa_challenge":
            uuid.UUID(str(claims.get("challenge_id")))
        else:
            uuid.UUID(str(claims["sid"]))
            # Tokens issued before this claim existed count their own issue time as the session start.
            claims["session_start"] = int(claims.get("session_start", claims["iat"]))
            claims["mfa"] = bool(claims.get("mfa", False))
    except SuperAdminAuthError:
        raise
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise SuperAdminAuthError("Invalid or expired Super Admin token") from exc

    return claims
