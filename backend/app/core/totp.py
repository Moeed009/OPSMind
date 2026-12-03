"""Stdlib-only RFC 6238 TOTP and salted recovery-code helpers for platform Super Admin MFA."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
import uuid
from urllib.parse import quote

from app.connectors import crypto
from app.core.config import get_settings

TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6
TOTP_WINDOW_STEPS = 1
TOTP_ISSUER = "OpsMind Platform"

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
RECOVERY_CODE_GROUPS = 4
RECOVERY_CODE_GROUP_LEN = 4
RECOVERY_PBKDF2_ITERATIONS = 100_000

_MFA_AAD_NAMESPACE = "platform-superadmin-mfa"


def generate_totp_secret() -> str:
    """Return a 160-bit base32 secret without '=' padding (RFC 6238)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _b32_decode(secret_b32: str) -> bytes:
    cleaned = secret_b32.strip().replace(" ", "").upper()
    pad_len = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad_len), casefold=True)


def build_otpauth_uri(secret_b32: str, email: str, *, issuer: str = TOTP_ISSUER) -> str:
    """Build a standard otpauth://totp/ URI for authenticator apps (no QR library required)."""
    label = f"{quote(issuer)}:{quote(email.strip().lower())}"
    return (
        f"otpauth://totp/{label}"
        f"?secret={secret_b32}"
        f"&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD_SECONDS}"
    )


def compute_totp(secret_b32: str, step: int) -> str:
    """Compute a 6-digit RFC 6238 / RFC 4226 TOTP value for the given 30-second time step."""
    key = _b32_decode(secret_b32)
    msg = struct.pack(">Q", step)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{binary % (10 ** TOTP_DIGITS):0{TOTP_DIGITS}d}"


def verify_totp(
    secret_b32: str,
    code: str,
    *,
    last_used_step: int | None = None,
    now: float | None = None,
    window: int = TOTP_WINDOW_STEPS,
) -> int | None:
    """Verify a 6-digit TOTP code in constant time within +/-window steps.

    Returns the matched integer time step on success, or None if invalid or replayed
    (matched step <= last_used_step).
    """
    cleaned = code.strip().replace(" ", "").replace("-", "")
    if len(cleaned) != TOTP_DIGITS or not cleaned.isdigit():
        return None
    current_step = int((time.time() if now is None else now) // TOTP_PERIOD_SECONDS)
    matched_step: int | None = None
    for delta in range(-window, window + 1):
        candidate_step = current_step + delta
        if candidate_step < 0:
            continue
        expected = compute_totp(secret_b32, candidate_step)
        if hmac.compare_digest(expected, cleaned):
            matched_step = candidate_step
            break
    if matched_step is None:
        return None
    if last_used_step is not None and matched_step <= last_used_step:
        return None
    return matched_step


def _mfa_keyring() -> crypto.KeyRing:
    settings = get_settings()
    return crypto.KeyRing.from_env(
        {
            "CONNECTOR_ENCRYPTION_KEYS": settings.connector_encryption_keys,
            "CONNECTOR_ENCRYPTION_CURRENT_KEY_ID": settings.connector_encryption_current_key_id,
        }
    )


def encrypt_totp_secret(secret_b32: str, *, admin_id: uuid.UUID) -> tuple[str, str]:
    """Encrypt a base32 TOTP secret with the existing AES-256-GCM connector keyring."""
    return crypto.encrypt(
        secret_b32,
        tenant_id=_MFA_AAD_NAMESPACE,
        connection_id=admin_id,
        keyring=_mfa_keyring(),
    )


def decrypt_totp_secret(ciphertext_b64: str, key_id: str, *, admin_id: uuid.UUID) -> str:
    """Decrypt a stored TOTP secret using the existing AES-256-GCM connector keyring."""
    return crypto.decrypt_bytes(
        ciphertext_b64,
        key_id,
        tenant_id=_MFA_AAD_NAMESPACE,
        connection_id=admin_id,
        keyring=_mfa_keyring(),
    ).decode("ascii")


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Generate `count` high-entropy single-use recovery codes (80 bits of entropy each)."""
    codes: list[str] = []
    for _ in range(count):
        groups = [
            "".join(secrets.choice(RECOVERY_CODE_ALPHABET) for _ in range(RECOVERY_CODE_GROUP_LEN))
            for _ in range(RECOVERY_CODE_GROUPS)
        ]
        codes.append("-".join(groups))
    return codes


def normalize_recovery_code(code: str) -> str:
    return code.strip().replace(" ", "").replace("-", "").upper()


def hash_recovery_code(code: str) -> tuple[str, str]:
    """Return (salt_hex, hash_hex) using PBKDF2-HMAC-SHA256 with a 16-byte random salt."""
    salt = secrets.token_bytes(16)
    norm = normalize_recovery_code(code).encode("utf-8")
    digest = hashlib.pbkdf2_hmac("sha256", norm, salt, RECOVERY_PBKDF2_ITERATIONS)
    return salt.hex(), digest.hex()


def verify_recovery_code(code: str, *, salt_hex: str, hash_hex: str) -> bool:
    """Verify a candidate recovery code against a stored (salt_hex, hash_hex) in constant time."""
    norm = normalize_recovery_code(code)
    if len(norm) < 8:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", norm.encode("utf-8"), salt, RECOVERY_PBKDF2_ITERATIONS)
    return hmac.compare_digest(digest.hex(), hash_hex)
