import base64
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from app.api import deps
from app.api.v1 import invitations as invitations_api
from app.core.security import AuthUser
from app.main import app
from app.schemas.tenant import TenantOut
from app.services.supabase_auth import SupabaseAuthError

client = TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"})


def _client_encrypt(public_pem: str, data: dict) -> str:
    public_key = serialization.load_pem_public_key(public_pem.encode("utf-8"))
    aes_key = AESGCM.generate_key(bit_length=256)
    iv = os.urandom(12)
    ciphertext = AESGCM(aes_key).encrypt(iv, json.dumps(data).encode("utf-8"), None)
    encrypted_key = public_key.encrypt(
        aes_key,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    packet = {
        "k": base64.b64encode(encrypted_key).decode("utf-8"),
        "iv": base64.b64encode(iv).decode("utf-8"),
        "d": base64.b64encode(ciphertext).decode("utf-8"),
    }
    return base64.b64encode(json.dumps(packet).encode("utf-8")).decode("utf-8")


class _FakeExecuteResult:
    def __init__(self, row):
        self._row = row

    def one_or_none(self):
        return self._row


class _FakeDb:
    def __init__(self, invite_row):
        self._invite_row = invite_row

    def execute(self, _stmt, _params=None):
        return _FakeExecuteResult(self._invite_row)


def _make_invite_row(
    *,
    email: str = "builder@novacart.test",
    role: str = "builder",
    expired: bool = False,
    revoked: bool = False,
    accepted: bool = False,
):
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        email=email,
        role=role,
        expires_at=now - timedelta(hours=1) if expired else now + timedelta(days=7),
        accepted_at=now if accepted else None,
        revoked_at=now if revoked else None,
    )


def test_complete_invitation_encrypted_new_user_gets_exact_role(monkeypatch):
    invite_row = _make_invite_row(email="new.builder@novacart.test", role="builder")
    created_user_id = str(uuid.uuid4())
    captured: dict = {}

    class FakeSupabase:
        def create_confirmed_user(self, email: str, password: str):
            captured["created_email"] = email
            captured["created_password"] = password
            return {"id": created_user_id, "email": email}

        def login(self, email: str, password: str):
            captured["login_email"] = email
            return {
                "user": {
                    "id": created_user_id,
                    "email": email,
                    "user_metadata": {},
                },
                "access_token": "invite-access-token",
                "refresh_token": "invite-refresh-token",
                "expires_in": 3600,
            }

    def fake_accept(db, user: AuthUser, raw_token: str) -> TenantOut:
        captured["accepted_user"] = user
        captured["accepted_token"] = raw_token
        return TenantOut(
            id=invite_row.tenant_id,
            name="NovaCart Logistics",
            slug="novacart-logistics",
            region="us",
            plan="starter",
            role="builder",
            created_at=datetime.now(UTC),
        )

    monkeypatch.setattr(invitations_api, "SupabaseAuthService", FakeSupabase)
    monkeypatch.setattr(invitations_api, "assert_not_super_admin", lambda db, email=None: None)
    monkeypatch.setattr(invitations_api, "_sync_local_user", lambda user_data: None)
    monkeypatch.setattr(invitations_api, "set_rls_context", lambda db, **kw: captured.update(kw))
    monkeypatch.setattr(invitations_api.invitation_service, "accept_invitation", fake_accept)
    monkeypatch.setattr(invitations_api, "enforce_rate_limit", lambda *a, **kw: None)

    app.dependency_overrides[deps.get_db] = lambda: _FakeDb(invite_row)
    try:
        key_res = client.get("/auth/public-key")
        assert key_res.status_code == 200
        encrypted = _client_encrypt(
            key_res.json()["public_key"],
            {"token": "raw-invite-token-123", "password": "StrongPassword!123"},
        )

        res = client.post("/invitations/complete", json={"encrypted": encrypted})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["id"] == str(invite_row.tenant_id)
        assert body["role"] == "builder"
        assert captured["created_email"] == "new.builder@novacart.test"
        assert captured["login_email"] == "new.builder@novacart.test"
        assert captured["accepted_token"] == "raw-invite-token-123"
        assert isinstance(captured["accepted_user"], AuthUser)
        assert captured["accepted_user"].id == uuid.UUID(created_user_id)
        assert captured["accepted_user"].email == "new.builder@novacart.test"
        assert "access_token=invite-access-token" in res.headers.get("set-cookie", "")
    finally:
        app.dependency_overrides.clear()


def test_complete_invitation_existing_user_falls_back_to_login(monkeypatch):
    invite_row = _make_invite_row(email="existing.admin@novacart.test", role="admin")
    existing_user_id = str(uuid.uuid4())

    class FakeSupabaseExisting:
        def create_confirmed_user(self, email: str, password: str):
            raise SupabaseAuthError(422, "A user with this email address has already been registered")

        def login(self, email: str, password: str):
            return {
                "user": {
                    "id": existing_user_id,
                    "email": email,
                    "user_metadata": {},
                },
                "access_token": "existing-access-token",
                "refresh_token": "existing-refresh-token",
                "expires_in": 3600,
            }

    monkeypatch.setattr(invitations_api, "SupabaseAuthService", FakeSupabaseExisting)
    monkeypatch.setattr(invitations_api, "assert_not_super_admin", lambda db, email=None: None)
    monkeypatch.setattr(invitations_api, "_sync_local_user", lambda user_data: None)
    monkeypatch.setattr(invitations_api, "set_rls_context", lambda db, **kw: None)
    monkeypatch.setattr(
        invitations_api.invitation_service,
        "accept_invitation",
        lambda db, user, token: TenantOut(
            id=invite_row.tenant_id,
            name="NovaCart Logistics",
            slug="novacart-logistics",
            region="us",
            plan="starter",
            role="admin",
            created_at=datetime.now(UTC),
        ),
    )
    monkeypatch.setattr(invitations_api, "enforce_rate_limit", lambda *a, **kw: None)

    app.dependency_overrides[deps.get_db] = lambda: _FakeDb(invite_row)
    try:
        res = client.post(
            "/invitations/complete",
            json={"token": "raw-invite-token-456", "password": "ExistingPassword!123"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["role"] == "admin"
    finally:
        app.dependency_overrides.clear()


def test_complete_invitation_rejects_short_password_and_expired_token(monkeypatch):
    monkeypatch.setattr(invitations_api, "enforce_rate_limit", lambda *a, **kw: None)

    app.dependency_overrides[deps.get_db] = lambda: _FakeDb(_make_invite_row(expired=True))
    try:
        short_res = client.post(
            "/invitations/complete",
            json={"token": "tok", "password": "short"},
        )
        assert short_res.status_code == 422

        expired_res = client.post(
            "/invitations/complete",
            json={"token": "tok", "password": "ValidLongPassword!123"},
        )
        assert expired_res.status_code == 410

        bad_enc_res = client.post(
            "/invitations/complete",
            json={"encrypted": "not-valid-base64-payload"},
        )
        assert bad_enc_res.status_code == 400
    finally:
        app.dependency_overrides.clear()
