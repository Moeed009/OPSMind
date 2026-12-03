"""Super Admin Enhancement E1b (MFA - B1 option b) TDD test suite."""
from __future__ import annotations

import time
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.core.rate_limit import FixedWindowRateLimiter, auth_rate_limiter
from app.core.superadmin_security import (
    encode_superadmin_access_token,
    encode_superadmin_refresh_token,
)
from app.core.totp import (
    build_otpauth_uri,
    compute_totp,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_totp_secret,
    verify_totp,
)
from app.db.models import PlatformSecurityLog
from app.db.platform_session import get_platform_session_factory
from app.main import create_app
from scripts.reset_superadmin_mfa import reset_superadmin_mfa


@pytest.fixture
def mfa_env():
    auth_rate_limiter.reset_memory()
    eng = create_engine(get_settings().database_url, pool_pre_ping=True)
    sa_id = uuid.uuid4()
    sa_uid = uuid.uuid4()
    sa_email = f"sa-mfa-{uuid.uuid4().hex[:8]}@opsmind-platform.io"
    sa_sid = uuid.uuid4()
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(
            text(
                "INSERT INTO platform_admins (id, supabase_user_id, email, full_name, singleton_key) "
                "VALUES (:id, :uid, :email, 'MFA Root', true)"
            ),
            {"id": sa_id, "uid": sa_uid, "email": sa_email},
        )
        conn.execute(
            text(
                "INSERT INTO platform_admin_sessions (sid, admin_id, current_jti_hash, mfa, expires_at) "
                "VALUES (:sid, :aid, :jh, false, now() + interval '12 hours')"
            ),
            {"sid": sa_sid, "aid": sa_id, "jh": "0" * 64},
        )
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    sa_tok, _ = encode_superadmin_access_token(
        admin_id=sa_id, supabase_user_id=sa_uid, email=sa_email, sid=sa_sid, settings=get_settings()
    )
    yield {
        "engine": eng,
        "sa_id": sa_id,
        "sa_uid": sa_uid,
        "sa_email": sa_email,
        "headers": {"Authorization": f"Bearer {sa_tok}", "X-Requested-With": "XMLHttpRequest"},
    }
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin"))
        conn.execute(text("DELETE FROM platform_admins"))
        conn.execute(text("ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin"))
    eng.dispose()
    auth_rate_limiter.reset_memory()


def _mock_supa_login(mock_supa: MagicMock, *, sa_uid: uuid.UUID, sa_email: str) -> None:
    mock_supa.is_user_banned.return_value = False
    mock_supa.return_value.get_admin_user.return_value = {"id": str(sa_uid)}
    mock_supa.return_value.login.return_value = {
        "user": {"id": str(sa_uid), "email": sa_email},
        "access_token": "supa-at",
        "refresh_token": "supa-rt",
    }


def _enroll_mfa(client: TestClient, headers: dict[str, str]) -> tuple[str, list[str]]:
    r_setup = client.post("/superadmin/auth/mfa/setup", headers=headers)
    assert r_setup.status_code == 200, r_setup.text
    body = r_setup.json()
    secret = body["manual_key"]
    assert body["otpauth_uri"].startswith("otpauth://totp/")
    assert secret in body["otpauth_uri"]

    step = int(time.time() // 30)
    code = compute_totp(secret, step)
    r_confirm = client.post("/superadmin/auth/mfa/confirm", json={"code": code}, headers=headers)
    assert r_confirm.status_code == 200, r_confirm.text
    codes = r_confirm.json()["recovery_codes"]
    assert len(codes) == 10
    return secret, codes


# ---------------------------------------------------------------------------
# Unit tests: RFC 6238 TOTP (constant-time, +/-1 step, replay protection)
# ---------------------------------------------------------------------------


def test_totp_rfc6238_window_and_replay_protection() -> None:
    secret = generate_totp_secret()
    uri = build_otpauth_uri(secret, "root@opsmind.io")
    assert uri.startswith("otpauth://totp/")
    assert f"secret={secret}" in uri

    base_ts = 1_700_000_010.0  # step = 56666667
    step = int(base_ts // 30)
    code_prev = compute_totp(secret, step - 1)
    code_curr = compute_totp(secret, step)
    code_next = compute_totp(secret, step + 1)
    code_old = compute_totp(secret, step - 2)

    assert verify_totp(secret, code_prev, now=base_ts) == step - 1
    assert verify_totp(secret, code_curr, now=base_ts) == step
    assert verify_totp(secret, code_next, now=base_ts) == step + 1
    assert verify_totp(secret, code_old, now=base_ts) is None
    assert verify_totp(secret, "000000" if code_curr != "000000" else "999999", now=base_ts) is None

    # Replay protection: step <= last_used_step is rejected
    assert verify_totp(secret, code_curr, last_used_step=step, now=base_ts) is None
    assert verify_totp(secret, code_prev, last_used_step=step, now=base_ts) is None
    assert verify_totp(secret, code_next, last_used_step=step, now=base_ts) == step + 1


def test_totp_secret_crypto_reads_keyring_from_settings_not_os_environ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: .env-loaded Settings must work even when os.environ lacks CONNECTOR_ENCRYPTION_KEYS."""
    from types import SimpleNamespace

    from app.connectors import crypto

    fake_settings = SimpleNamespace(
        connector_encryption_keys=f'{{"env-k1": "{crypto.generate_key()}"}}',
        connector_encryption_current_key_id="env-k1",
    )
    monkeypatch.delenv("CONNECTOR_ENCRYPTION_KEYS", raising=False)
    monkeypatch.delenv("CONNECTOR_ENCRYPTION_CURRENT_KEY_ID", raising=False)
    with patch("app.core.totp.get_settings", return_value=fake_settings):
        aid = uuid.uuid4()
        secret = generate_totp_secret()
        ct, kid = encrypt_totp_secret(secret, admin_id=aid)
        assert kid == "env-k1"
        assert decrypt_totp_secret(ct, kid, admin_id=aid) == secret


# ---------------------------------------------------------------------------
# Condition 1: SUPERADMIN_REQUIRE_MFA + limited-scope enrollment session
# ---------------------------------------------------------------------------


def test_require_mfa_default_true_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("OAUTH_STATE_SECRET", "prod-oauth-state-secret-32-bytes!!")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.delenv("SUPERADMIN_REQUIRE_MFA", raising=False)
    get_settings.cache_clear()
    try:
        assert get_settings().superadmin_mfa_required is True
    finally:
        get_settings.cache_clear()


def test_unenrolled_admin_gets_limited_enrollment_session_when_mfa_required(
    mfa_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPERADMIN_REQUIRE_MFA", "true")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
        with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
            _mock_supa_login(mock_supa, sa_uid=mfa_env["sa_uid"], sa_email=mfa_env["sa_email"])
            r_login = client.post(
                "/superadmin/auth/login",
                json={"email": mfa_env["sa_email"], "password": "StrongPassword!123"},
            )
        assert r_login.status_code == 200
        body = r_login.json()
        assert body["mfa_enrollment_required"] is True
        assert body["mfa_required"] is False
        assert not client.cookies.get(get_settings().superadmin_refresh_cookie_name)

        # Limited session CANNOT reach normal /superadmin/* routes
        assert client.get("/superadmin/overview").status_code == 403
        assert client.get("/superadmin/companies").status_code == 403

        # Limited session CAN reach /me and complete MFA setup + confirm
        r_me = client.get("/superadmin/auth/me")
        assert r_me.status_code == 200
        assert r_me.json()["mfa_enrollment_required"] is True

        secret, codes = _enroll_mfa(client, {"X-Requested-With": "XMLHttpRequest"})
        assert secret and len(codes) == 10

        # After confirming MFA, session is upgraded to full scope
        assert client.get("/superadmin/overview").status_code == 200
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Condition 2, 3, 4, 6: Encrypted secret, challenge cookie, single-use, 5-attempt lockout,
# identical 401 error text for wrong password vs wrong MFA code, replay blocked
# ---------------------------------------------------------------------------


def test_mfa_secret_encrypted_at_rest_and_never_logged(mfa_env) -> None:
    client = TestClient(create_app())
    secret, codes = _enroll_mfa(client, mfa_env["headers"])

    # Secret must not be stored in plaintext in DB
    with mfa_env["engine"].connect() as conn:
        row = conn.execute(
            text(
                "SELECT mfa_enabled, mfa_secret_ciphertext, mfa_secret_key_id "
                "FROM platform_admins WHERE id = :id"
            ),
            {"id": mfa_env["sa_id"]},
        ).mappings().one()
    assert row["mfa_enabled"] is True
    assert row["mfa_secret_ciphertext"] is not None
    assert secret not in row["mfa_secret_ciphertext"]
    assert row["mfa_secret_key_id"] == "test-v1"

    # Secret and recovery codes must never appear in platform_security_logs
    with get_platform_session_factory()() as db:
        logs = db.scalars(select(PlatformSecurityLog)).all()
    for log in logs:
        blob = str(log.details or {})
        assert secret not in blob
        for c in codes:
            assert c not in blob

    # Cannot call setup again once enrolled
    r_again = client.post("/superadmin/auth/mfa/setup", headers=mfa_env["headers"])
    assert r_again.status_code == 409


def test_mfa_login_verify_single_use_and_indistinguishable_errors(mfa_env) -> None:
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    secret, _ = _enroll_mfa(client, mfa_env["headers"])

    # Wrong password response
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        from app.services.supabase_auth import SupabaseAuthError

        mock_supa.return_value.login.side_effect = SupabaseAuthError(400, "Invalid login")
        r_wrong_pw = client.post(
            "/superadmin/auth/login",
            json={"email": mfa_env["sa_email"], "password": "wrong-password"},
        )
    assert r_wrong_pw.status_code == 401

    # Valid password -> MFA challenge cookie issued, cannot access /superadmin/overview yet
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa_login(mock_supa, sa_uid=mfa_env["sa_uid"], sa_email=mfa_env["sa_email"])
        r_login = client.post(
            "/superadmin/auth/login",
            json={"email": mfa_env["sa_email"], "password": "StrongPassword!123"},
        )
    assert r_login.status_code == 200
    assert r_login.json()["mfa_required"] is True
    mfa_cookie = client.cookies.get(get_settings().superadmin_mfa_cookie_name)
    assert mfa_cookie
    assert client.get("/superadmin/overview").status_code == 401

    # Wrong MFA code -> identical status and detail text as wrong password
    r_wrong_mfa = client.post("/superadmin/auth/mfa/verify", json={"code": "000000"})
    assert r_wrong_mfa.status_code == r_wrong_pw.status_code == 401
    assert r_wrong_mfa.json()["detail"] == r_wrong_pw.json()["detail"]

    # Valid TOTP code (next step to avoid colliding with enrollment step) succeeds
    next_step = int(time.time() // 30) + 1
    valid_code = compute_totp(secret, next_step)
    r_ok = client.post("/superadmin/auth/mfa/verify", json={"code": valid_code})
    assert r_ok.status_code == 200
    assert r_ok.json()["admin"]["mfa_enabled"] is True
    assert client.get("/superadmin/overview").status_code == 200

    # Challenge cookie is single-use: replaying the same cookie fails
    client.cookies.set(get_settings().superadmin_mfa_cookie_name, mfa_cookie)
    r_replay_cookie = client.post("/superadmin/auth/mfa/verify", json={"code": valid_code})
    assert r_replay_cookie.status_code == 401


def test_mfa_challenge_invalidated_after_five_wrong_codes(mfa_env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPERADMIN_MFA_VERIFY_RATE_LIMIT_PER_MINUTE", "20")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
        secret, _ = _enroll_mfa(client, mfa_env["headers"])

        with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
            _mock_supa_login(mock_supa, sa_uid=mfa_env["sa_uid"], sa_email=mfa_env["sa_email"])
            assert client.post(
                "/superadmin/auth/login",
                json={"email": mfa_env["sa_email"], "password": "StrongPassword!123"},
            ).status_code == 200
        saved_cookie = client.cookies.get(get_settings().superadmin_mfa_cookie_name)
        assert saved_cookie

        for _ in range(5):
            r = client.post("/superadmin/auth/mfa/verify", json={"code": "000000"})
            assert r.status_code == 401

        # Even if client re-attaches the old cookie and submits a valid TOTP code, challenge is dead
        client.cookies.set(get_settings().superadmin_mfa_cookie_name, saved_cookie)
        next_step = int(time.time() // 30) + 1
        r_after = client.post(
            "/superadmin/auth/mfa/verify",
            json={"code": compute_totp(secret, next_step)},
        )
        assert r_after.status_code == 401
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Condition 2 & 12: Separate rate limit + fail-closed 503 when Redis is down in prod
# ---------------------------------------------------------------------------


def test_mfa_verify_rate_limited_separately_and_fails_closed_when_redis_down(
    mfa_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPERADMIN_MFA_VERIFY_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
        assert client.post("/superadmin/auth/mfa/verify", json={"code": "123456"}).status_code == 401
        assert client.post("/superadmin/auth/mfa/verify", json={"code": "123456"}).status_code == 401
        assert client.post("/superadmin/auth/mfa/verify", json={"code": "123456"}).status_code == 429
    finally:
        get_settings.cache_clear()

    # Production + Redis down -> 503 fail-closed (Condition 12)
    broken_redis = MagicMock()
    broken_redis.incr.side_effect = ConnectionError("Redis unreachable")
    prod_limiter = FixedWindowRateLimiter(redis_client=broken_redis)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("OAUTH_STATE_SECRET", "prod-oauth-state-secret-32-bytes!!")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    get_settings.cache_clear()
    try:
        with patch("app.core.rate_limit.auth_rate_limiter", prod_limiter):
            client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
            r = client.post("/superadmin/auth/mfa/verify", json={"code": "123456"})
        assert r.status_code == 503
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Condition 5: Recovery codes single-use + regenerate requires valid MFA code
# ---------------------------------------------------------------------------


def test_recovery_code_single_use_and_regeneration(mfa_env) -> None:
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    secret, codes = _enroll_mfa(client, mfa_env["headers"])

    # Verify DB stores only salted hashes, never plaintext codes
    with mfa_env["engine"].connect() as conn:
        rows = conn.execute(
            text("SELECT code_salt, code_hash FROM platform_admin_recovery_codes WHERE admin_id = :id"),
            {"id": mfa_env["sa_id"]},
        ).all()
    assert len(rows) == 10
    for _salt, h in rows:
        for c in codes:
            assert c not in h and c.replace("-", "") not in h

    # Login and use recovery code #0
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa_login(mock_supa, sa_uid=mfa_env["sa_uid"], sa_email=mfa_env["sa_email"])
        assert client.post(
            "/superadmin/auth/login",
            json={"email": mfa_env["sa_email"], "password": "StrongPassword!123"},
        ).status_code == 200
    r_use = client.post("/superadmin/auth/mfa/verify", json={"code": codes[0]})
    assert r_use.status_code == 200
    assert r_use.json()["admin"]["recovery_codes_remaining"] == 9

    # Reusing recovery code #0 on a new login fails
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa_login(mock_supa, sa_uid=mfa_env["sa_uid"], sa_email=mfa_env["sa_email"])
        assert client.post(
            "/superadmin/auth/login",
            json={"email": mfa_env["sa_email"], "password": "StrongPassword!123"},
        ).status_code == 200
    assert client.post("/superadmin/auth/mfa/verify", json={"code": codes[0]}).status_code == 401

    # Complete login with code #1 so we have a full MFA session
    assert client.post("/superadmin/auth/mfa/verify", json={"code": codes[1]}).status_code == 200

    # Regenerate requires valid TOTP code
    assert client.post("/superadmin/auth/mfa/recovery-codes/regenerate", json={"code": "000000"}).status_code == 401
    next_step = int(time.time() // 30) + 1
    r_regen = client.post(
        "/superadmin/auth/mfa/recovery-codes/regenerate",
        json={"code": compute_totp(secret, next_step)},
    )
    assert r_regen.status_code == 200
    new_codes = r_regen.json()["recovery_codes"]
    assert len(new_codes) == 10
    assert r_regen.json()["recovery_codes_remaining"] == 10
    assert set(new_codes).isdisjoint(set(codes))


# ---------------------------------------------------------------------------
# Condition 7: Refresh carries mfa=True and rejects missing mfa claim when enrolled
# ---------------------------------------------------------------------------


def test_refresh_requires_mfa_claim_when_admin_has_mfa_enabled(mfa_env) -> None:
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    _enroll_mfa(client, mfa_env["headers"])

    # Refresh token WITHOUT mfa=True must be rejected with 401 + clear cookies
    rt_no_mfa, _ = encode_superadmin_refresh_token(
        admin_id=mfa_env["sa_id"],
        supabase_user_id=mfa_env["sa_uid"],
        email=mfa_env["sa_email"],
        mfa=False,
        settings=get_settings(),
    )
    client.cookies.set(get_settings().superadmin_refresh_cookie_name, rt_no_mfa)
    r_reject = client.post("/superadmin/auth/refresh")
    assert r_reject.status_code == 401
    assert "set-cookie" in r_reject.headers

    # Refresh token WITH mfa=True succeeds and preserves mfa=True
    from app.core.superadmin_security import hash_jti

    mfa_sid = uuid.uuid4()
    mfa_jti = uuid.uuid4().hex
    with mfa_env["engine"].begin() as conn:
        conn.execute(
            text(
                "INSERT INTO platform_admin_sessions (sid, admin_id, current_jti_hash, mfa, expires_at) "
                "VALUES (:sid, :aid, :jh, true, now() + interval '12 hours')"
            ),
            {"sid": mfa_sid, "aid": mfa_env["sa_id"], "jh": hash_jti(mfa_jti)},
        )
    rt_mfa, _ = encode_superadmin_refresh_token(
        admin_id=mfa_env["sa_id"],
        supabase_user_id=mfa_env["sa_uid"],
        email=mfa_env["sa_email"],
        sid=mfa_sid,
        jti=mfa_jti,
        mfa=True,
        settings=get_settings(),
    )
    client.cookies.set(get_settings().superadmin_refresh_cookie_name, rt_mfa)
    with patch("app.api.superadmin.auth.SupabaseAuthService") as mock_supa:
        _mock_supa_login(mock_supa, sa_uid=mfa_env["sa_uid"], sa_email=mfa_env["sa_email"])
        r_ok = client.post("/superadmin/auth/refresh")
    assert r_ok.status_code == 200
    assert r_ok.json()["admin"]["mfa_enabled"] is True


# ---------------------------------------------------------------------------
# Condition 8: Break-glass CLI reset_superadmin_mfa.py
# ---------------------------------------------------------------------------


def test_breakglass_cli_refuses_without_confirmation_and_resets_mfa_and_sessions(mfa_env) -> None:
    client = TestClient(create_app(), headers={"X-Requested-With": "XMLHttpRequest"})
    _enroll_mfa(client, mfa_env["headers"])

    with pytest.raises(RuntimeError, match="confirmation"):
        reset_superadmin_mfa(confirm=False, reason="lost device")

    res = reset_superadmin_mfa(confirm=True, reason="lost authenticator device")
    assert res["mfa_cleared"] is True
    assert res["recovery_codes_deleted"] == 10

    with mfa_env["engine"].connect() as conn:
        row = conn.execute(
            text(
                "SELECT mfa_enabled, mfa_secret_ciphertext, mfa_secret_key_id, "
                "mfa_last_totp_step, sessions_revoked_at FROM platform_admins WHERE id = :id"
            ),
            {"id": mfa_env["sa_id"]},
        ).mappings().one()
        rc_count = conn.execute(
            text("SELECT COUNT(*) FROM platform_admin_recovery_codes WHERE admin_id = :id"),
            {"id": mfa_env["sa_id"]},
        ).scalar_one()
    assert row["mfa_enabled"] is False
    assert row["mfa_secret_ciphertext"] is None
    assert row["mfa_secret_key_id"] is None
    assert row["mfa_last_totp_step"] is None
    assert row["sessions_revoked_at"] is not None
    assert rc_count == 0

    with get_platform_session_factory()() as db:
        log = db.scalar(
            select(PlatformSecurityLog)
            .where(PlatformSecurityLog.action == "superadmin.mfa_breakglass_reset")
            .order_by(PlatformSecurityLog.created_at.desc())
        )
    assert log is not None
    assert log.outcome == "succeeded"
