from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

import jwt
from jwt import PyJWKClient

from app.core.config import get_settings

ASYMMETRIC_ALGORITHMS = frozenset({"ES256", "RS256", "EdDSA"})
RECOVERY_AMR_METHODS = frozenset({"recovery", "otp"})
DISALLOWED_RECOVERY_AMR_METHODS = frozenset({"password", "oauth", "sso"})
SESSION_START_ISSUER = "opsmind-auth"
SESSION_START_AUDIENCE = "opsmind-session-start"
SESSION_START_TTL_SECONDS = 60 * 60 * 24 * 30


class AuthError(Exception):
    """Token missing, invalid, expired or signed with an unsupported algorithm."""


class RecoveryTokenError(AuthError):
    """Token is a valid JWT but is not a fresh password-recovery session."""


@dataclass(frozen=True)
class AuthUser:
    id: uuid.UUID
    email: str | None
    issued_at: float | None = None
    auth_time: float | None = None


@lru_cache
def _jwks_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=3600, timeout=5)


def decode_token_claims(token: str) -> dict[str, Any]:
    """Verify a Supabase JWT (signature, expiry, audience, issuer) and return raw claims."""
    settings = get_settings()
    base_url = settings.supabase_url.rstrip("/")
    try:
        alg = jwt.get_unverified_header(token).get("alg")
        if alg == "HS256" and settings.supabase_jwt_secret:
            key: Any = settings.supabase_jwt_secret
        elif alg in ASYMMETRIC_ALGORITHMS and base_url:
            jwks_url = f"{base_url}/auth/v1/.well-known/jwks.json"
            key = _jwks_client(jwks_url).get_signing_key_from_jwt(token).key
        else:
            raise AuthError("unsupported token algorithm")

        claims = jwt.decode(
            token,
            key,
            algorithms=[alg],
            audience=settings.supabase_jwt_audience,
            issuer=f"{base_url}/auth/v1" if base_url else None,
            options={"require": ["exp", "sub", "aud"]},
            leeway=10,
        )
        uuid.UUID(str(claims["sub"]))
    except AuthError:
        raise
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise AuthError("invalid token") from exc

    return claims


def _extract_amr_auth_time(amr_claim: Any) -> float | None:
    if not isinstance(amr_claim, list):
        return None
    timestamps: list[float] = []
    for entry in amr_claim:
        if isinstance(entry, dict):
            ts = entry.get("timestamp")
            if not isinstance(ts, bool) and isinstance(ts, (int, float)):
                timestamps.append(float(ts))
    return min(timestamps) if timestamps else None


def _derive_session_start_key(secret: str) -> bytes:
    return hmac.new(
        secret.encode("utf-8"),
        b"opsmind:tenant_session_start:v1",
        hashlib.sha256,
    ).digest()


def encode_session_start_cookie(
    *,
    user_id: uuid.UUID | str,
    auth_time: float,
    secret: str,
) -> str:
    """Sign an HttpOnly cookie binding a tenant session to its original authentication timestamp."""
    key = _derive_session_start_key(secret)
    now = int(time.time())
    payload = {
        "iss": SESSION_START_ISSUER,
        "aud": SESSION_START_AUDIENCE,
        "sub": str(user_id),
        "auth_time": float(auth_time),
        "iat": now,
        "exp": now + SESSION_START_TTL_SECONDS,
    }
    return jwt.encode(payload, key, algorithm="HS256")


def decode_session_start_cookie(
    token: str | None,
    *,
    expected_user_id: uuid.UUID | str,
    secret: str,
) -> float | None:
    """Verify the signed session-start cookie and return its original auth_time, or None if invalid."""
    if not token or not secret:
        return None
    try:
        key = _derive_session_start_key(secret)
        claims = jwt.decode(
            token,
            key,
            algorithms=["HS256"],
            audience=SESSION_START_AUDIENCE,
            issuer=SESSION_START_ISSUER,
            options={"require": ["exp", "iat", "sub", "aud", "iss", "auth_time"]},
            leeway=5,
        )
        if str(claims.get("sub")) != str(expected_user_id):
            return None
        raw_ts = claims.get("auth_time")
        if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
            return None
        return float(raw_ts)
    except (jwt.PyJWTError, ValueError, TypeError):
        return None


def is_session_revoked(
    *,
    sessions_revoked_at: datetime | None,
    issued_at: float | None,
    auth_time: float | None = None,
) -> bool:
    """Return True if a session or token predates `users.sessions_revoked_at`."""
    if sessions_revoked_at is None:
        return False
    cutoff = sessions_revoked_at.timestamp()
    if auth_time is not None and auth_time < cutoff:
        return True
    if issued_at is not None and issued_at < cutoff:
        return True
    return False


def decode_token(token: str) -> AuthUser:
    """Verify a Supabase access token (signature, expiry, audience, issuer) and return its user."""
    claims = decode_token_claims(token)
    user_id = uuid.UUID(str(claims["sub"]))
    email = claims.get("email")
    iat_raw = claims.get("iat")
    issued_at = (
        float(iat_raw)
        if not isinstance(iat_raw, bool) and isinstance(iat_raw, (int, float))
        else None
    )
    auth_time = _extract_amr_auth_time(claims.get("amr"))
    return AuthUser(
        id=user_id,
        email=email.lower() if isinstance(email, str) else None,
        issued_at=issued_at,
        auth_time=auth_time,
    )


def _extract_amr_methods(amr_claim: Any) -> set[str]:
    if not isinstance(amr_claim, list):
        return set()
    methods: set[str] = set()
    for entry in amr_claim:
        if isinstance(entry, dict):
            method = entry.get("method")
            if isinstance(method, str) and method.strip():
                methods.add(method.strip().lower())
        elif isinstance(entry, str) and entry.strip():
            methods.add(entry.strip().lower())
    return methods


def decode_recovery_token(token: str, *, max_age_seconds: int = 900) -> AuthUser:
    """Verify that a JWT is a genuine, recently-issued Supabase recovery session token."""
    claims = decode_token_claims(token)
    methods = _extract_amr_methods(claims.get("amr"))
    if not (methods & RECOVERY_AMR_METHODS) or (methods & DISALLOWED_RECOVERY_AMR_METHODS):
        raise RecoveryTokenError("Token is not a password recovery session")

    iat = claims.get("iat")
    if isinstance(iat, bool) or not isinstance(iat, (int, float)):
        raise RecoveryTokenError("Recovery token is missing a valid issued-at claim")

    now = time.time()
    issued_at = float(iat)
    if issued_at > now + 15 or (now - issued_at) > max_age_seconds:
        raise RecoveryTokenError("Recovery token has exceeded the 15-minute validity window")

    user_id = uuid.UUID(str(claims["sub"]))
    email = claims.get("email")
    return AuthUser(id=user_id, email=email.lower() if isinstance(email, str) else None)
