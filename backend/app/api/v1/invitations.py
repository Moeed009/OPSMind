import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.api.deps import CurrentUser, DbSession, TenantContext, UserDb
from app.api.rbac import require_permission
from app.api.v1.auth import _extract_user, _provider_error, _set_session_cookies, _sync_local_user
from app.core.config import get_settings
from app.core.payload_crypto import payload_crypto
from app.core.permissions import Permission
from app.core.rate_limit import enforce_rate_limit
from app.core.security import AuthUser
from app.db.enums import Role
from app.db.models.tenant import Tenant
from app.db.rls import set_rls_context
from app.schemas.member import (
    InvitationAccept,
    InvitationCreate,
    InvitationCreated,
    InvitationInfoOut,
    InvitationOut,
)
from app.schemas.tenant import TenantOut
from app.services import email as email_service
from app.services import invitations as invitation_service
from app.services.platform_guard import assert_not_super_admin
from app.services.supabase_auth import SupabaseAuthError, SupabaseAuthService

router = APIRouter(prefix="/invitations", tags=["invitations"])

ManageMembers = Annotated[
    TenantContext, Depends(require_permission(Permission.MEMBERS_MANAGE))
]


class InvitationCompletePayload(BaseModel):
    token: str | None = Field(default=None, max_length=256)
    password: str | None = Field(default=None, max_length=128)
    encrypted: str | None = None
    encrypted_key: str | None = None
    iv: str | None = None
    ciphertext: str | None = None


@router.get("/info", response_model=InvitationInfoOut)
def get_invitation_info(token: str, request: Request, db: DbSession) -> InvitationInfoOut:
    settings = get_settings()
    enforce_rate_limit(
        request,
        scope="invitations:info:ip",
        limit=settings.invitation_info_rate_limit_per_minute,
        settings=settings,
    )
    return invitation_service.get_invitation_info(db, token)


@router.post("", response_model=InvitationCreated, status_code=status.HTTP_201_CREATED)
def create_invitation(payload: InvitationCreate, tc: ManageMembers) -> InvitationCreated:
    out, token = invitation_service.create_invitation(
        tc.db,
        tenant_id=tc.tenant_id,
        actor_id=tc.user.id,
        actor_role=tc.role,
        email=payload.email,
        role=Role(payload.role),
    )

    tenant = tc.db.get(Tenant, tc.tenant_id)
    tenant_name = tenant.name if tenant else "Your Organization"
    email_sent, email_msg = email_service.send_invitation_email(
        to_email=payload.email,
        tenant_name=tenant_name,
        role=payload.role,
        token=token,
        db=tc.db,
        tenant_id=tc.tenant_id,
    )

    return InvitationCreated(
        **out.model_dump(),
        token=token,
        email_sent=email_sent,
        email_status=email_msg,
    )


@router.get("", response_model=list[InvitationOut])
def list_invitations(tc: ManageMembers) -> list[InvitationOut]:
    return invitation_service.list_pending(tc.db, tc.tenant_id)


@router.post("/accept", response_model=TenantOut)
def accept_invitation(payload: InvitationAccept, user: CurrentUser, db: UserDb) -> TenantOut:
    return invitation_service.accept_invitation(db, user, payload.token)


@router.post("/complete", response_model=TenantOut)
def complete_invitation(
    payload: InvitationCompletePayload,
    request: Request,
    response: Response,
    db: DbSession,
) -> TenantOut:
    settings = get_settings()
    enforce_rate_limit(
        request,
        scope="invitations:complete:ip",
        limit=settings.auth_signup_rate_limit_per_minute,
        settings=settings,
    )

    if payload.encrypted:
        try:
            decrypted = payload_crypto.decrypt(payload.encrypted)
        except Exception:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Could not decrypt invitation credentials."
            ) from None
        raw_token = str(decrypted.get("token") or "").strip()
        password = str(decrypted.get("password") or "")
    elif settings.environment.lower() == "production":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Encrypted invitation credentials are required."
        )
    else:
        raw_token = str(payload.token or "").strip()
        password = str(payload.password or "")

    if not raw_token:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invitation token is required.")
    if len(password) < 12:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Password must be at least 12 characters.",
        )

    found = db.execute(
        text(
            "select id, tenant_id, email, role, expires_at, accepted_at, revoked_at "
            "from app_find_invitation(:h)"
        ),
        {"h": invitation_service.hash_token(raw_token)},
    ).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found.")
    if found.revoked_at or found.accepted_at or found.expires_at <= datetime.now(UTC):
        raise HTTPException(status.HTTP_410_GONE, "This invitation is no longer valid.")

    invited_email = str(found.email or "").strip().lower()
    assert_not_super_admin(db, email=invited_email)

    auth_svc = SupabaseAuthService()
    try:
        auth_svc.create_confirmed_user(invited_email, password)
    except SupabaseAuthError as exc:
        msg = exc.message.lower()
        if not ("already" in msg or "registered" in msg or "exists" in msg):
            raise _provider_error(exc, operation="signup") from None
    except RuntimeError:
        try:
            auth_svc.signup(invited_email, password, None)
        except SupabaseAuthError as exc:
            msg = exc.message.lower()
            if not ("already" in msg or "registered" in msg or "exists" in msg):
                raise _provider_error(exc, operation="signup") from None

    try:
        session_data = auth_svc.login(invited_email, password)
    except SupabaseAuthError as exc:
        session_data = None
        try:
            existing_user = auth_svc.list_admin_users_by_email(invited_email)
            if (
                existing_user
                and existing_user.get("invited_at")
                and not existing_user.get("last_sign_in_at")
            ):
                auth_svc.admin_set_password(existing_user["id"], password)
                session_data = auth_svc.login(invited_email, password)
        except Exception:
            session_data = None
        if session_data is None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "An account with this email already exists. Please enter your existing password.",
            ) from exc

    user_data = _extract_user(session_data)
    _sync_local_user(user_data)

    auth_user = AuthUser(
        id=uuid.UUID(user_data["id"]),
        email=user_data["email"],
    )
    set_rls_context(db, user_id=auth_user.id)
    tenant_out = invitation_service.accept_invitation(db, auth_user, raw_token)
    _set_session_cookies(response, session_data, user_id=user_data["id"])
    return tenant_out


@router.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: uuid.UUID, tc: ManageMembers) -> Response:
    invitation_service.revoke_invitation(
        tc.db,
        tenant_id=tc.tenant_id,
        actor_id=tc.user.id,
        actor_role=tc.role,
        invitation_id=invitation_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
