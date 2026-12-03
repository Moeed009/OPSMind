from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

logger = logging.getLogger("opsmind.auth.crypto")

_KEY_FILE = Path(__file__).resolve().parent.parent.parent / ".auth_rsa_key.pem"
_MAX_PAST_SECONDS = 300.0
_MAX_FUTURE_SECONDS = 60.0


def _parse_pem_private_key(raw_key: str) -> rsa.RSAPrivateKey:
    normalized = raw_key.strip().replace("\\n", "\n")
    if not normalized.startswith("-----BEGIN"):
        decoded = base64.b64decode(normalized).decode("utf-8").strip().replace("\\n", "\n")
        normalized = decoded
    key = serialization.load_pem_private_key(normalized.encode("utf-8"), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("Configured AUTH_PAYLOAD_RSA_PRIVATE_KEY is not an RSA private key")
    return key


def _validate_client_timestamp(ts_value: Any) -> None:
    if isinstance(ts_value, bool) or not isinstance(ts_value, (int, float)):
        raise ValueError("Invalid client_timestamp in encrypted payload")
    ts_float = float(ts_value)
    # Frontend Date.now() sends milliseconds; also support epoch seconds.
    ts_seconds = ts_float / 1000.0 if ts_float >= 1e11 else ts_float
    age = time.time() - ts_seconds
    if age > _MAX_PAST_SECONDS:
        raise ValueError("Encrypted authentication payload has expired")
    if age < -_MAX_FUTURE_SECONDS:
        raise ValueError("Encrypted authentication payload timestamp is too far in the future")


class PayloadCryptoService:
    """Manages asymmetric RSA-OAEP + AES-256-GCM hybrid encryption for client payloads."""

    def __init__(
        self,
        *,
        private_key_pem: str | None = None,
        environment: str | None = None,
        key_file: Path | None = None,
    ) -> None:
        self._key_file = key_file or _KEY_FILE
        self._private_key: rsa.RSAPrivateKey = self._load_or_generate_key(
            private_key_pem=private_key_pem,
            environment=environment,
        )
        self._public_pem: str = (
            self._private_key.public_key()
            .public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("utf-8")
        )

    def _load_or_generate_key(
        self,
        *,
        private_key_pem: str | None = None,
        environment: str | None = None,
    ) -> rsa.RSAPrivateKey:
        settings = get_settings()
        env_name = (environment if environment is not None else settings.environment).lower()
        configured_key = (
            private_key_pem
            if private_key_pem is not None
            else (
                os.environ.get("AUTH_PAYLOAD_RSA_PRIVATE_KEY")
                or settings.auth_payload_rsa_private_key
            )
        )

        if configured_key and configured_key.strip():
            return _parse_pem_private_key(configured_key)

        if env_name == "production":
            logger.warning(
                "AUTH_PAYLOAD_RSA_PRIVATE_KEY is not set in production; falling back to local "
                "%s, which is unsafe for multi-replica deployments.",
                self._key_file.name,
            )

        if self._key_file.exists():
            try:
                pem_data = self._key_file.read_bytes()
                key = serialization.load_pem_private_key(pem_data, password=None)
                if isinstance(key, rsa.RSAPrivateKey):
                    return key
            except Exception as exc:
                logger.warning("Failed to load existing auth RSA key: %s, regenerating", exc)

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        try:
            pem_bytes = key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
            self._key_file.write_bytes(pem_bytes)
        except Exception as exc:
            logger.warning("Could not persist auth RSA key to disk: %s", exc)
        return key

    @property
    def public_key_pem(self) -> str:
        return self._public_pem

    def decrypt(self, encrypted_packet_b64: str) -> dict[str, Any]:
        """Decrypts a client-encrypted hybrid packet and validates client_timestamp if present."""
        try:
            raw_json = base64.b64decode(encrypted_packet_b64).decode("utf-8")
            packet = json.loads(raw_json)
            if not isinstance(packet, dict):
                raise ValueError("Encrypted packet must be a JSON object")

            encrypted_aes_key = base64.b64decode(packet["k"])
            iv = base64.b64decode(packet["iv"])
            ciphertext = base64.b64decode(packet["d"])

            aes_key = self._private_key.decrypt(
                encrypted_aes_key,
                padding.OAEP(
                    mgf=padding.MGF1(algorithm=hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=None,
                ),
            )

            decrypted_bytes = AESGCM(aes_key).decrypt(iv, ciphertext, None)
            payload = json.loads(decrypted_bytes.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Decrypted payload must be a JSON object")

            if "client_timestamp" in payload and payload["client_timestamp"] is not None:
                _validate_client_timestamp(payload["client_timestamp"])

            return payload
        except ValueError:
            raise
        except Exception as exc:
            logger.error("Payload decryption failed: %s", exc)
            raise ValueError("Malformed or invalid encrypted authentication payload") from exc


payload_crypto = PayloadCryptoService()
