"""Multi-tenant In-App Notification Service (fail-safe persistence)."""
from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.enums import Role
from app.db.models import DepartmentMember, Membership, Notification

logger = logging.getLogger("opsmind.services.notifications")

NotificationSeverity = Literal["info", "success", "warning", "error"]

PREFERENCE_KEYS = ("approvals", "run_failures", "connector_alerts", "billing", "team")

_TYPE_TO_CATEGORY: dict[str, str] = {
    "waiting_approval": "approvals",
    "approval_required": "approvals",
    "needs_review": "approvals",
    "approval_decided": "approvals",
    "run_failed": "run_failures",
    "connector_reauth": "connector_alerts",
    "connector_error": "connector_alerts",
    "billing_alert": "billing",
    "member_invited": "team",
    "workflow_review": "team",
}


def _category_for_type(notif_type: str) -> str | None:
    return _TYPE_TO_CATEGORY.get(notif_type)


def _is_enabled_for_membership(membership: Membership | None, notif_type: str) -> bool:
    category = _category_for_type(notif_type)
    if category is None or membership is None:
        return True
    prefs = getattr(membership, "notification_preferences", None)
    if not isinstance(prefs, dict):
        return True
    return bool(prefs.get(category, True))


def get_notification_preferences(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict[str, bool]:
    membership = db.scalar(
        select(Membership).where(
            Membership.tenant_id == tenant_id,
            Membership.user_id == user_id,
        )
    )
    raw = getattr(membership, "notification_preferences", None) if membership else None
    prefs = raw if isinstance(raw, dict) else {}
    return {k: bool(prefs.get(k, True)) for k in PREFERENCE_KEYS}


def update_notification_preferences(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    updates: dict[str, bool],
) -> dict[str, bool]:
    membership = db.scalar(
        select(Membership).where(
            Membership.tenant_id == tenant_id,
            Membership.user_id == user_id,
        )
    )
    if membership is None:
        return {k: bool(updates.get(k, True)) for k in PREFERENCE_KEYS}
    existing = getattr(membership, "notification_preferences", None)
    merged = dict(existing) if isinstance(existing, dict) else {}
    for k in PREFERENCE_KEYS:
        if k in updates:
            merged[k] = bool(updates[k])
    membership.notification_preferences = merged
    db.flush()
    return {k: bool(merged.get(k, True)) for k in PREFERENCE_KEYS}


def notify_user(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    type: str,
    title: str,
    body: str = "",
    link_url: str | None = None,
    severity: NotificationSeverity = "info",
    department_id: uuid.UUID | None = None,
) -> Notification | None:
    """Create a single in-app notification for a user. Never raises into caller transactions."""
    try:
        if _category_for_type(type) is not None:
            membership = db.scalar(
                select(Membership).where(
                    Membership.tenant_id == tenant_id,
                    Membership.user_id == user_id,
                )
            )
            if not _is_enabled_for_membership(membership, type):
                return None

        item = Notification(
            tenant_id=tenant_id,
            user_id=user_id,
            department_id=department_id,
            type=type[:50],
            severity=severity,
            title=title[:200],
            body=body[:2000],
            link_url=link_url[:500] if link_url else None,
            is_read=False,
        )
        db.add(item)
        db.flush()
        return item
    except Exception as exc:
        logger.warning("Failed to create notification for user %s: %s", user_id, exc)
        return None


def notify_roles(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    roles: Iterable[Role],
    type: str,
    title: str,
    body: str = "",
    link_url: str | None = None,
    severity: NotificationSeverity = "info",
    department_id: uuid.UUID | None = None,
    exclude_user_id: uuid.UUID | None = None,
) -> list[Notification]:
    """Create in-app notifications for matching roles (department-scoped when department_id is set). Never raises."""
    role_list = list(roles)
    if not role_list:
        return []
    role_set = set(role_list)
    try:
        memberships = list(
            db.scalars(
                select(Membership).where(Membership.tenant_id == tenant_id)
            ).all()
        )
        membership_by_uid: dict[uuid.UUID, Membership] = {
            m.user_id: m for m in memberships if not isinstance(m, uuid.UUID)
        }

        target_uids: list[uuid.UUID] = []
        if department_id is None:
            for m in memberships:
                if isinstance(m, uuid.UUID):
                    target_uids.append(m)
                elif m.role in role_set:
                    target_uids.append(m.user_id)
        else:
            seen: set[uuid.UUID] = set()
            for m in memberships:
                if m.role in (Role.OWNER, Role.ADMIN) and m.role in role_set:
                    target_uids.append(m.user_id)
                    seen.add(m.user_id)
            dept_rows = list(
                db.scalars(
                    select(DepartmentMember).where(
                        DepartmentMember.tenant_id == tenant_id,
                        DepartmentMember.department_id == department_id,
                    )
                ).all()
            )
            for dm in dept_rows:
                if dm.user_id in seen:
                    continue
                m = membership_by_uid.get(dm.user_id)
                if m is None:
                    continue
                eff_role = Role(dm.role.value) if dm.role is not None else m.role
                if eff_role in role_set:
                    target_uids.append(dm.user_id)
                    seen.add(dm.user_id)

        created: list[Notification] = []
        for uid in dict.fromkeys(target_uids):
            if exclude_user_id is not None and uid == exclude_user_id:
                continue
            if not _is_enabled_for_membership(membership_by_uid.get(uid), type):
                continue
            item = Notification(
                tenant_id=tenant_id,
                user_id=uid,
                department_id=department_id,
                type=type[:50],
                severity=severity,
                title=title[:200],
                body=body[:2000],
                link_url=link_url[:500] if link_url else None,
                is_read=False,
            )
            db.add(item)
            created.append(item)
        if created:
            db.flush()
        return created
    except Exception as exc:
        logger.warning("Failed to create role notifications for tenant %s: %s", tenant_id, exc)
        return []


def notify_connector_problem(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    connection_id: uuid.UUID | str,
    provider: str,
    status: str,
) -> list[Notification]:
    """Notify owner/admin/dept-admins when a connector requires re-auth or enters error."""
    is_reauth = "reauth" in str(status).lower()
    notif_type = "connector_reauth" if is_reauth else "connector_error"
    title = (
        f"{provider.replace('_', ' ').title()} needs re-authorization"
        if is_reauth
        else f"{provider.replace('_', ' ').title()} connection error"
    )
    body = f"Connection {connection_id} entered '{status}' status. Please reconnect it to resume workflows."
    link_url = f"/departments/{department_id}" if department_id else "/connectors"
    return notify_roles(
        db,
        tenant_id=tenant_id,
        roles=[Role.OWNER, Role.ADMIN],
        type=notif_type,
        severity="warning" if is_reauth else "error",
        title=title,
        body=body,
        link_url=link_url,
        department_id=department_id,
    )


def get_unread_count(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> int:
    return int(
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.tenant_id == tenant_id,
                Notification.user_id == user_id,
                Notification.is_read.is_(False),
            )
        )
        or 0
    )


def list_user_notifications(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    limit: int = 25,
    unread_only: bool = False,
) -> tuple[list[Notification], int]:
    eff_limit = max(1, min(int(limit), 100))
    base_where = [
        Notification.tenant_id == tenant_id,
        Notification.user_id == user_id,
    ]
    unread_count = get_unread_count(db, tenant_id=tenant_id, user_id=user_id)
    query = select(Notification).where(*base_where)
    if unread_only:
        query = query.where(Notification.is_read.is_(False))
    items = list(
        db.scalars(query.order_by(Notification.created_at.desc()).limit(eff_limit)).all()
    )
    return items, unread_count


def mark_notification_read(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> Notification | None:
    item = db.scalar(
        select(Notification).where(
            Notification.tenant_id == tenant_id,
            Notification.user_id == user_id,
            Notification.id == notification_id,
        )
    )
    if item is None:
        return None
    if not item.is_read:
        item.is_read = True
        item.read_at = datetime.now(UTC)
        db.flush()
    return item


def mark_all_notifications_read(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> int:
    now = datetime.now(UTC)
    res = db.execute(
        update(Notification)
        .where(
            Notification.tenant_id == tenant_id,
            Notification.user_id == user_id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True, read_at=now)
    )
    db.flush()
    return int(res.rowcount or 0)


def delete_notification(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> bool:
    item = db.scalar(
        select(Notification).where(
            Notification.tenant_id == tenant_id,
            Notification.user_id == user_id,
            Notification.id == notification_id,
        )
    )
    if item is None:
        return False
    db.delete(item)
    db.flush()
    return True
