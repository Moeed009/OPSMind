from __future__ import annotations

import email.utils
import html
import ipaddress
import logging
import re
import smtplib
import socket
import uuid
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors import crypto
from app.connectors.errors import CryptoError
from app.core.config import get_settings
from app.db.models.email_setting import EmailSetting

logger = logging.getLogger("opsmind.email")

ALLOWED_SMTP_PORTS: frozenset[int] = frozenset({25, 465, 587, 2525})
_DISALLOWED_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)
_CRLF_RE = re.compile(r"[\r\n]+")


class SmtpTargetValidationError(ValueError):
    pass


class SmtpSecretError(CryptoError, ValueError):
    pass


@dataclass
class EmailConfig:
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    from_email: str = "noreply@opsmind.internal"
    from_name: str = "Coreflow"
    use_tls: bool = True
    use_ssl: bool = False
    is_active: bool = True
    resend_api_key: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(
            (self.smtp_host and self.smtp_host.strip())
            or (self.resend_api_key and self.resend_api_key.strip())
        )


_SMTP_SECRET_PREFIX = "enc:v1:"
_SMTP_SECRET_CONTEXT = "email_settings"


def _sanitize_header_value(value: str) -> str:
    return _CRLF_RE.sub(" ", value or "").strip()


def _assert_public_ip(raw_ip: str) -> None:
    cleaned = raw_ip.split("%", 1)[0].strip()
    try:
        parsed = ipaddress.ip_address(cleaned)
    except ValueError as exc:
        raise SmtpTargetValidationError("Invalid IP address for SMTP host") from exc

    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [parsed]
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        candidates.append(parsed.ipv4_mapped)

    for addr in candidates:
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
            or not addr.is_global
        ):
            raise SmtpTargetValidationError(
                "SMTP host resolves to a non-public or restricted IP address"
            )


def validate_smtp_target(smtp_host: str, smtp_port: int) -> list[str]:
    if isinstance(smtp_port, bool) or smtp_port not in ALLOWED_SMTP_PORTS:
        raise SmtpTargetValidationError("SMTP port must be one of 25, 465, 587, or 2525")

    host = (smtp_host or "").strip()
    if not host or len(host) > 253:
        raise SmtpTargetValidationError("SMTP host is required")
    if any(ch.isspace() or ord(ch) < 32 for ch in host) or any(
        sep in host for sep in ("/", "\\", "@", "?")
    ):
        raise SmtpTargetValidationError("Invalid SMTP hostname format")

    unbracketed = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    lowered = unbracketed.lower().rstrip(".")
    if lowered == "localhost" or lowered.endswith(_DISALLOWED_HOST_SUFFIXES):
        raise SmtpTargetValidationError("Local or internal SMTP hostnames are not permitted")

    try:
        literal_ip = ipaddress.ip_address(unbracketed)
    except ValueError:
        if ":" in unbracketed:
            raise SmtpTargetValidationError("SMTP host must not include a port") from None
    else:
        _assert_public_ip(str(literal_ip))
        return [str(literal_ip)]

    try:
        addrinfo = socket.getaddrinfo(unbracketed, smtp_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SmtpTargetValidationError("Unable to resolve SMTP hostname") from exc

    if not addrinfo:
        raise SmtpTargetValidationError("Unable to resolve SMTP hostname")

    resolved_ips: list[str] = []
    for entry in addrinfo:
        sockaddr = entry[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        _assert_public_ip(ip_str)
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise SmtpTargetValidationError("Unable to resolve SMTP hostname")
    return resolved_ips


def _keyring() -> crypto.KeyRing:
    settings = get_settings()
    return crypto.KeyRing.from_env(
        {
            "CONNECTOR_ENCRYPTION_KEYS": settings.connector_encryption_keys,
            "CONNECTOR_ENCRYPTION_CURRENT_KEY_ID": settings.connector_encryption_current_key_id,
        }
    )


def encrypt_smtp_password(plain: str, tenant_id: uuid.UUID) -> str:
    ciphertext, key_id = crypto.encrypt(
        plain, tenant_id=tenant_id, connection_id=_SMTP_SECRET_CONTEXT, keyring=_keyring()
    )
    return f"{_SMTP_SECRET_PREFIX}{key_id}:{ciphertext}"


def decrypt_smtp_password(stored: str | None, tenant_id: uuid.UUID) -> str:
    if not stored:
        return ""
    if not stored.startswith(_SMTP_SECRET_PREFIX):
        if get_settings().environment.lower() == "production":
            raise SmtpSecretError("Unencrypted SMTP password is not permitted in production")
        logger.warning(
            "SMTP password for tenant %s is stored without %s encryption prefix",
            tenant_id,
            _SMTP_SECRET_PREFIX,
        )
        return stored
    key_id, _, ciphertext = stored[len(_SMTP_SECRET_PREFIX) :].partition(":")
    if not key_id or not ciphertext:
        raise SmtpSecretError("Malformed encrypted SMTP password")
    return crypto.decrypt_bytes(
        ciphertext,
        key_id,
        tenant_id=tenant_id,
        connection_id=_SMTP_SECRET_CONTEXT,
        keyring=_keyring(),
    ).decode()


def _system_email_config() -> EmailConfig:
    settings = get_settings()
    use_resend = bool(settings.resend_api_key.strip() and not settings.smtp_host.strip())
    from_email = settings.resend_from_email if use_resend else settings.smtp_from_email
    return EmailConfig(
        smtp_host=settings.smtp_host,
        smtp_port=settings.smtp_port,
        smtp_username=settings.smtp_username,
        smtp_password=settings.smtp_password,
        from_email=from_email,
        from_name=settings.smtp_from_name,
        use_tls=settings.smtp_use_tls,
        use_ssl=settings.smtp_use_ssl,
        is_active=True,
        resend_api_key=settings.resend_api_key,
    )


def get_effective_email_config(
    db: Session | None = None, tenant_id: uuid.UUID | None = None
) -> EmailConfig:
    if db is None or tenant_id is None:
        return _system_email_config()
    try:
        setting = db.scalar(
            select(EmailSetting)
            .where(EmailSetting.is_active.is_(True), EmailSetting.tenant_id == tenant_id)
            .order_by(EmailSetting.updated_at.desc())
        )
        if setting and setting.smtp_host:
            return EmailConfig(
                smtp_host=setting.smtp_host,
                smtp_port=setting.smtp_port,
                smtp_username=setting.smtp_username or "",
                smtp_password=decrypt_smtp_password(setting.smtp_password, tenant_id),
                from_email=setting.from_email or "noreply@opsmind.internal",
                from_name=setting.from_name or "Coreflow",
                use_tls=setting.use_tls,
                use_ssl=setting.use_ssl,
                is_active=setting.is_active,
            )
    except CryptoError:
        logger.error("Failed to decrypt SMTP password for tenant %s", tenant_id)
        return EmailConfig(is_active=False)
    except Exception as exc:
        logger.warning("Failed to read tenant email settings, using system SMTP: %s", exc)
    return _system_email_config()


class _PinnedSMTP(smtplib.SMTP):

    def __init__(self, pinned_ip: str, tls_hostname: str, **kwargs: Any) -> None:
        self._pinned_ip = pinned_ip
        super().__init__(**kwargs)
        self._host = tls_hostname

    def _get_socket(self, host, port, timeout):  # noqa: ANN001
        return super()._get_socket(self._pinned_ip, port, timeout)


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):  # noqa: N801

    def __init__(self, pinned_ip: str, tls_hostname: str, **kwargs: Any) -> None:
        self._pinned_ip = pinned_ip
        super().__init__(**kwargs)
        self._host = tls_hostname

    def _get_socket(self, host, port, timeout):  # noqa: ANN001
        raw = smtplib.SMTP._get_socket(self, self._pinned_ip, port, timeout)
        return self.context.wrap_socket(raw, server_hostname=self._host)


def _send_via_resend(
    *,
    api_key: str,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_content: str,
    text_content: str | None = None,
) -> tuple[bool, str]:
    safe_subject = _sanitize_header_value(subject)
    safe_from_name = _sanitize_header_value(from_name) or "Coreflow"
    safe_from_email = _sanitize_header_value(from_email) or "onboarding@resend.dev"
    safe_to_email = _sanitize_header_value(to_email)
    payload: dict[str, Any] = {
        "from": f"{safe_from_name} <{safe_from_email}>",
        "to": [safe_to_email],
        "subject": safe_subject,
        "html": html_content,
    }
    if text_content:
        payload["text"] = text_content
    try:
        resp = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=12.0,
        )
        if 200 <= resp.status_code < 300:
            logger.info("Email sent via Resend to %s: '%s'", safe_to_email, safe_subject)
            return True, "Email sent successfully."
        detail = ""
        try:
            body = resp.json()
            if isinstance(body, dict):
                detail = str(body.get("message") or body.get("error") or "")
        except ValueError:
            detail = resp.text[:200]
        logger.error("Resend API error (%s): %s", resp.status_code, detail)
        return False, detail or f"Resend email delivery failed (HTTP {resp.status_code})."
    except httpx.HTTPError as exc:
        logger.error("Resend HTTP error: %s", exc)
        return False, "Could not reach Resend email API."


def send_email(
    to_email: str,
    subject: str,
    html_content: str,
    text_content: str | None = None,
    config: EmailConfig | None = None,
) -> tuple[bool, str]:
    if config is None:
        config = get_effective_email_config()

    if not config.is_configured:
        if not config.is_active:
            return False, "Failed to send email: tenant SMTP credentials could not be loaded."
        logger.info(
            "[EMAIL SIMULATION] SMTP not configured. To: %s | Subject: '%s' | From: '%s <%s>'",
            to_email,
            subject,
            config.from_name,
            config.from_email,
        )
        return True, "Email delivery simulated (SMTP server not configured)."

    if config.resend_api_key and not config.smtp_host:
        return _send_via_resend(
            api_key=config.resend_api_key.strip(),
            from_name=config.from_name,
            from_email=config.from_email,
            to_email=to_email,
            subject=subject,
            html_content=html_content,
            text_content=text_content,
        )

    try:
        validated_ips = validate_smtp_target(config.smtp_host, config.smtp_port)
    except SmtpTargetValidationError as exc:
        logger.warning(
            "Blocked outbound SMTP connection to %s:%s (%s)",
            config.smtp_host,
            config.smtp_port,
            exc,
        )
        return False, "Invalid or disallowed SMTP host or port configuration."

    sender_email = _sanitize_header_value(config.from_email)
    if (
        "gmail" in config.smtp_host.lower()
        and config.smtp_username
        and "@" in config.smtp_username
    ):
        if (
            not sender_email
            or sender_email.endswith(".internal")
            or "@opsmind" in sender_email
        ):
            sender_email = _sanitize_header_value(config.smtp_username)

    safe_subject = _sanitize_header_value(subject)
    safe_from_name = _sanitize_header_value(config.from_name)
    safe_to_email = _sanitize_header_value(to_email)

    msg = MIMEMultipart("alternative")
    msg["Subject"] = safe_subject
    msg["From"] = email.utils.formataddr((safe_from_name, sender_email))
    msg["To"] = safe_to_email
    msg["Date"] = email.utils.formatdate(localtime=True)

    if text_content:
        msg.attach(MIMEText(text_content, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    try:
        pinned_ip = validated_ips[0]
        if config.use_ssl:
            server: smtplib.SMTP = _PinnedSMTP_SSL(pinned_ip, config.smtp_host, timeout=12)
        else:
            server = _PinnedSMTP(pinned_ip, config.smtp_host, timeout=12)
        server.connect(config.smtp_host, config.smtp_port)

        with server:
            if config.use_tls and not config.use_ssl:
                server.starttls()
            if config.smtp_username and config.smtp_password:
                server.login(config.smtp_username, config.smtp_password)
            server.sendmail(sender_email, [safe_to_email], msg.as_string())

        logger.info("Email sent successfully to %s: '%s'", safe_to_email, safe_subject)
        return True, "Email sent successfully."
    except smtplib.SMTPAuthenticationError as exc:
        logger.error("SMTP authentication failed for host %s: %s", config.smtp_host, exc)
        err = "SMTP authentication failed. Please verify your SMTP username and password."
        if "gmail" in config.smtp_host.lower():
            err += " For Gmail, use a 16-character Google App Password."
        return False, err
    except smtplib.SMTPServerDisconnected as exc:
        logger.error("SMTP server disconnected for host %s: %s", config.smtp_host, exc)
        return (
            False,
            "The SMTP server closed the connection unexpectedly. Please verify your "
            "credentials, port, and TLS/SSL settings.",
        )
    except (smtplib.SMTPConnectError, TimeoutError, OSError) as exc:
        logger.error("SMTP connection failed for host %s:%s: %s", config.smtp_host, config.smtp_port, exc)
        return (
            False,
            "Could not connect to the configured SMTP server. Please verify the host, port, "
            "and TLS/SSL settings.",
        )
    except Exception as exc:
        logger.error("Unexpected SMTP delivery error for host %s: %s", config.smtp_host, exc)
        return (
            False,
            "Failed to send email via the configured SMTP server. Please verify your email settings.",
        )


def send_invitation_email(
    to_email: str,
    tenant_name: str,
    role: str,
    token: str,
    db: Session | None = None,
    tenant_id: uuid.UUID | None = None,
) -> tuple[bool, str]:
    settings = get_settings()
    accept_url = f"{settings.frontend_url.rstrip('/')}/accept-invite?token={token}"
    config = get_effective_email_config(db, tenant_id)

    clean_tenant_name = _sanitize_header_value(tenant_name)
    safe_tenant_name = html.escape(clean_tenant_name, quote=True)
    safe_role = html.escape(role or "", quote=True)
    safe_accept_url = html.escape(accept_url, quote=True)

    subject = f"You have been invited to join {clean_tenant_name} on Coreflow"
    html_content = f"""
    <!DOCTYPE html>
    <html>
      <head>
        <meta charset="utf-8">
        <style>
          body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px; color: #1e293b; }}
          .card {{ max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.05); }}
          .header {{ background: #0f172a; padding: 28px 32px; text-align: center; color: #ffffff; }}
          .body {{ padding: 32px; }}
          .badge {{ display: inline-block; background: #e0e7ff; color: #4338ca; padding: 4px 12px; border-radius: 9999px; font-size: 12px; font-weight: 600; text-transform: uppercase; }}
          .btn {{ display: inline-block; background: #4f46e5; color: #ffffff !important; text-decoration: none; padding: 12px 28px; border-radius: 10px; font-weight: 600; font-size: 14px; margin: 20px 0; }}
          .footer {{ padding: 20px 32px; background: #f8fafc; border-top: 1px solid #e2e8f0; font-size: 11px; color: #64748b; text-align: center; }}
        </style>
      </head>
      <body>
        <div class="card">
          <div class="header">
            <h2 style="margin: 0; font-size: 20px;">Coreflow</h2>
            <p style="margin: 4px 0 0 0; font-size: 12px; color: #94a3b8;">AI-Native Operations Platform</p>
          </div>
          <div class="body">
            <h3 style="margin-top: 0; font-size: 18px; color: #0f172a;">You've been invited!</h3>
            <p style="font-size: 14px; line-height: 1.6; color: #475569;">
              You have been invited to join <strong>{safe_tenant_name}</strong> on Coreflow as an 
              <span class="badge">{safe_role}</span>.
            </p>
            <p style="font-size: 13px; color: #64748b;">
              Click the button below to accept your invitation and join the workspace:
            </p>
            <div style="text-align: center;">
              <a href="{safe_accept_url}" class="btn">Accept Invitation</a>
            </div>
            <p style="font-size: 11px; color: #94a3b8; word-break: break-all;">
              Or paste this URL in your browser: <br>
              <a href="{safe_accept_url}" style="color: #4f46e5;">{safe_accept_url}</a>
            </p>
          </div>
          <div class="footer">
            This invitation link is valid for 7 days. If you did not expect this invitation, you can ignore this email.
          </div>
        </div>
      </body>
    </html>
    """

    text_content = (
        f"You have been invited to join {clean_tenant_name} on Coreflow as {role}.\n"
        f"Accept your invite here: {accept_url}\nValid for 7 days."
    )
    sent, msg = send_email(to_email, subject, html_content, text_content, config)
    if (not sent or "simulated" in msg.lower()) and settings.supabase_url and settings.supabase_service_role_key:
        from app.services.supabase_auth import SupabaseAuthError, SupabaseAuthService

        try:
            supa = SupabaseAuthService()
            try:
                supa.invite_user_by_email(
                    to_email,
                    redirect_to=accept_url,
                    data={"tenant_name": clean_tenant_name, "role": role},
                )
            except SupabaseAuthError as exc:
                err_text = exc.message.lower()
                if "already" in err_text or "registered" in err_text or "exists" in err_text:
                    supa.send_magic_link(to_email, redirect_to=accept_url)
                else:
                    raise
            logger.info("Invitation email sent via Supabase to %s", to_email)
            return True, "Invitation email sent via Supabase."
        except Exception as exc:
            logger.warning("Supabase invitation email fallback failed for %s: %s", to_email, exc)
    return sent, msg


def send_password_reset_email(
    to_email: str,
    reset_url: str,
    db: Session | None = None,
    tenant_id: uuid.UUID | None = None,
) -> tuple[bool, str]:
    config = get_effective_email_config(db, tenant_id)
    subject = "Reset your Coreflow password"
    safe_to_email = html.escape(to_email or "", quote=True)
    safe_reset_url = html.escape(reset_url or "", quote=True)

    html_content = f"""
    <!DOCTYPE html>
    <html>
      <head>
        <meta charset="utf-8">
        <style>
          body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 24px; color: #1e293b; }}
          .card {{ max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.05); }}
          .header {{ background: #0f172a; padding: 28px 32px; text-align: center; color: #ffffff; }}
          .body {{ padding: 32px; }}
          .btn {{ display: inline-block; background: #4f46e5; color: #ffffff !important; text-decoration: none; padding: 12px 28px; border-radius: 10px; font-weight: 600; font-size: 14px; margin: 20px 0; }}
          .footer {{ padding: 20px 32px; background: #f8fafc; border-top: 1px solid #e2e8f0; font-size: 11px; color: #64748b; text-align: center; }}
        </style>
      </head>
      <body>
        <div class="card">
          <div class="header">
            <h2 style="margin: 0; font-size: 20px;">Coreflow</h2>
            <p style="margin: 4px 0 0 0; font-size: 12px; color: #94a3b8;">AI-Native Operations Platform</p>
          </div>
          <div class="body">
            <h3 style="margin-top: 0; font-size: 18px; color: #0f172a;">Password Reset Request</h3>
            <p style="font-size: 14px; line-height: 1.6; color: #475569;">
              We received a request to reset the password for your Coreflow account (<strong>{safe_to_email}</strong>).
            </p>
            <p style="font-size: 13px; color: #64748b;">
              Click the button below to choose a new password:
            </p>
            <div style="text-align: center;">
              <a href="{safe_reset_url}" class="btn">Reset Password</a>
            </div>
            <p style="font-size: 11px; color: #94a3b8; word-break: break-all;">
              Or copy and paste this URL into your browser: <br>
              <a href="{safe_reset_url}" style="color: #4f46e5;">{safe_reset_url}</a>
            </p>
          </div>
          <div class="footer">
            This password reset link is valid for 15 minutes. If you did not make this request, you can safely ignore this email.
          </div>
        </div>
      </body>
    </html>
    """

    text_content = (
        f"Coreflow Password Reset Request\n\n"
        f"Reset your password using the following link:\n{reset_url}\n\n"
        f"This link expires in 15 minutes. If you did not request this, you can ignore this email."
    )
    return send_email(to_email, subject, html_content, text_content, config)
