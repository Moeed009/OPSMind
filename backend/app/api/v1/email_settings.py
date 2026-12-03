import html
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import TenantContext
from app.api.rbac import require_permission
from app.core.permissions import Permission
from app.db.models.email_setting import EmailSetting
from app.schemas.email_setting import (
    EmailSettingOut,
    EmailSettingUpdate,
    TestEmailRequest,
    TestEmailResponse,
)
from app.services import email as email_service
from app.services.email import SmtpTargetValidationError, validate_smtp_target

router = APIRouter(prefix="/settings/email", tags=["Email Settings"])

AdminContext = Annotated[
    TenantContext, Depends(require_permission(Permission.CONNECTIONS_MANAGE))
]


class EmailSettingResponse(EmailSettingOut):
    configured: bool = False
    using_system_default: bool = False


def _serialize_tenant_setting(setting: EmailSetting, *, sys_configured: bool) -> EmailSettingResponse:
    has_custom_host = bool(setting.smtp_host and setting.smtp_host.strip())
    using_sys = bool(not (has_custom_host and setting.is_active) and sys_configured)
    return EmailSettingResponse(
        id=setting.id,
        tenant_id=setting.tenant_id,
        provider=setting.provider,
        smtp_host=setting.smtp_host or None,
        smtp_port=setting.smtp_port,
        smtp_username=setting.smtp_username or None,
        has_password=bool(setting.smtp_password),
        from_email=setting.from_email,
        from_name=setting.from_name,
        use_tls=setting.use_tls,
        use_ssl=setting.use_ssl,
        is_active=setting.is_active,
        configured=has_custom_host,
        using_system_default=using_sys,
    )


@router.get("", response_model=EmailSettingResponse)
def get_email_settings(tc: AdminContext) -> EmailSettingResponse:
    db = tc.db
    setting = db.scalar(select(EmailSetting).where(EmailSetting.tenant_id == tc.tenant_id))
    sys_configured = email_service.get_effective_email_config().is_configured

    if not setting:
        # Never expose platform/system SMTP host, port, username, or password to tenants.
        return EmailSettingResponse(
            id=uuid.UUID(int=0),
            tenant_id=tc.tenant_id,
            provider="smtp",
            smtp_host=None,
            smtp_port=587,
            smtp_username=None,
            has_password=False,
            from_email="",
            from_name="",
            use_tls=True,
            use_ssl=False,
            is_active=False,
            configured=False,
            using_system_default=bool(sys_configured),
        )

    return _serialize_tenant_setting(setting, sys_configured=sys_configured)


def _encrypted_password(plain: str | None, tenant_id: uuid.UUID) -> str | None:
    if not plain:
        return None
    try:
        return email_service.encrypt_smtp_password(plain, tenant_id)
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Credential encryption is not configured on the server",
        ) from exc


def _validate_update_payload(payload: EmailSettingUpdate) -> None:
    if isinstance(payload.smtp_port, bool) or payload.smtp_port not in email_service.ALLOWED_SMTP_PORTS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "SMTP port must be one of 25, 465, 587, or 2525",
        )
    if payload.smtp_host and payload.smtp_host.strip():
        try:
            validate_smtp_target(payload.smtp_host, payload.smtp_port)
        except SmtpTargetValidationError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Invalid or disallowed SMTP host or port configuration",
            ) from None


@router.put("", response_model=EmailSettingResponse)
def update_email_settings(payload: EmailSettingUpdate, tc: AdminContext) -> EmailSettingResponse:
    _validate_update_payload(payload)
    db = tc.db
    setting = db.scalar(select(EmailSetting).where(EmailSetting.tenant_id == tc.tenant_id))
    encrypted_password = _encrypted_password(payload.smtp_password, tc.tenant_id)
    normalized_host = payload.smtp_host.strip() if payload.smtp_host else None

    if not setting:
        setting = EmailSetting(
            tenant_id=tc.tenant_id,
            provider=payload.provider,
            smtp_host=normalized_host,
            smtp_port=payload.smtp_port,
            smtp_username=payload.smtp_username,
            smtp_password=encrypted_password,
            from_email=payload.from_email,
            from_name=payload.from_name,
            use_tls=payload.use_tls,
            use_ssl=payload.use_ssl,
            is_active=payload.is_active,
        )
        db.add(setting)
    else:
        setting.provider = payload.provider
        setting.smtp_host = normalized_host
        setting.smtp_port = payload.smtp_port
        setting.smtp_username = payload.smtp_username
        if encrypted_password:
            setting.smtp_password = encrypted_password
        setting.from_email = payload.from_email
        setting.from_name = payload.from_name
        setting.use_tls = payload.use_tls
        setting.use_ssl = payload.use_ssl
        setting.is_active = payload.is_active

    db.flush()

    sys_configured = email_service.get_effective_email_config().is_configured
    return _serialize_tenant_setting(setting, sys_configured=sys_configured)


@router.post("/test", response_model=TestEmailResponse)
def send_test_email(payload: TestEmailRequest, tc: AdminContext) -> TestEmailResponse:
    tenant_setting = tc.db.scalar(
        select(EmailSetting).where(
            EmailSetting.tenant_id == tc.tenant_id,
            EmailSetting.is_active.is_(True),
        )
    )
    has_custom_smtp = bool(tenant_setting and tenant_setting.smtp_host and tenant_setting.smtp_host.strip())

    config = email_service.get_effective_email_config(tc.db, tc.tenant_id)
    if config.is_configured:
        try:
            validate_smtp_target(config.smtp_host, config.smtp_port)
        except SmtpTargetValidationError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Invalid or disallowed SMTP host or port configuration.",
            ) from None

    display_host = html.escape(config.smtp_host, quote=True) if has_custom_smtp else "System Default"
    display_port = str(config.smtp_port) if has_custom_smtp else "Default"
    safe_from_name = html.escape(config.from_name or "OpsMind", quote=True)
    safe_from_email = (
        html.escape(config.from_email or "", quote=True) if has_custom_smtp else "system-default"
    )
    safe_tls = html.escape(str(bool(config.use_tls)), quote=True)

    subject = "OpsMind SMTP Email Test"
    html_content = f"""
    <!DOCTYPE html>
    <html>
      <body style="font-family: sans-serif; padding: 24px; color: #1e293b;">
        <div style="max-width: 500px; margin: 0 auto; border: 1px solid #e2e8f0; border-radius: 12px; padding: 24px;">
          <h2 style="color: #4f46e5; margin-top: 0;">OpsMind SMTP Connection Verified!</h2>
          <p style="font-size: 14px; color: #475569;">
            This is a test email sent from your OpsMind workspace to verify that your outgoing SMTP email configuration is active and working properly.
          </p>
          <div style="background: #f1f5f9; padding: 12px; border-radius: 8px; font-size: 12px; color: #334155;">
            <strong>SMTP Host:</strong> {display_host}<br>
            <strong>SMTP Port:</strong> {display_port}<br>
            <strong>From:</strong> {safe_from_name} &lt;{safe_from_email}&gt;<br>
            <strong>TLS Enabled:</strong> {safe_tls}
          </div>
          <p style="font-size: 11px; color: #94a3b8; margin-top: 20px;">
            Sent automatically by OpsMind Operations Engine.
          </p>
        </div>
      </body>
    </html>
    """
    text_content = "OpsMind SMTP Email Test - Outgoing email connection verified successfully!"

    success, message = email_service.send_email(
        to_email=payload.recipient_email,
        subject=subject,
        html_content=html_content,
        text_content=text_content,
        config=config,
    )

    if not success:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, message)

    return TestEmailResponse(success=True, message=message)
