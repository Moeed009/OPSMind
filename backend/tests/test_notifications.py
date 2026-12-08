from __future__ import annotations

import uuid
from unittest.mock import MagicMock

from app.db.enums import Role
from app.services import notifications as notif_svc


def test_notify_user_creates_notification():
    db = MagicMock()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    item = notif_svc.notify_user(
        db,
        tenant_id=tid,
        user_id=uid,
        type="approval_required",
        severity="warning",
        title="Approval Needed",
        body="Please review this run.",
        link_url="/review-inbox",
    )
    assert item is not None
    assert item.tenant_id == tid
    assert item.user_id == uid
    assert item.is_read is False
    assert item.link_url == "/review-inbox"
    db.add.assert_called_once()
    db.flush.assert_called_once()


def test_notify_user_is_failsafe_on_db_error():
    db = MagicMock()
    db.flush.side_effect = RuntimeError("DB down")
    item = notif_svc.notify_user(
        db,
        tenant_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        type="run_failed",
        title="Run Failed",
    )
    assert item is None


def test_notify_roles_excludes_actor_and_deduplicates():
    db = MagicMock()
    tid = uuid.uuid4()
    actor = uuid.uuid4()
    reviewer = uuid.uuid4()
    scalars_res = MagicMock()
    scalars_res.all.return_value = [actor, reviewer, reviewer]
    db.scalars.return_value = scalars_res

    created = notif_svc.notify_roles(
        db,
        tenant_id=tid,
        roles=[Role.OWNER, Role.ADMIN, Role.REVIEWER],
        type="workflow_review",
        title="Workflow Submitted",
        exclude_user_id=actor,
    )
    assert len(created) == 1
    assert created[0].user_id == reviewer
    db.flush.assert_called_once()


def test_mark_notification_read_and_all():
    db = MagicMock()
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    nid = uuid.uuid4()

    notif = MagicMock(is_read=False, read_at=None)
    db.scalar.return_value = notif
    updated = notif_svc.mark_notification_read(db, tenant_id=tid, user_id=uid, notification_id=nid)
    assert updated is notif
    assert notif.is_read is True
    assert notif.read_at is not None

    exec_res = MagicMock(rowcount=3)
    db.execute.return_value = exec_res
    count = notif_svc.mark_all_notifications_read(db, tenant_id=tid, user_id=uid)
    assert count == 3
