"""Retention cleanup and storage-delete retry for uploaded Social Marketing videos."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import SocialVideoStatus
from app.db.models.social_video import SocialVideo
from app.services.supabase_storage import delete_social_video_object

logger = logging.getLogger("opsmind.social_video_cleanup")


def _cleanup_in_session(
    db: Session,
    *,
    retention_days: int,
    now: datetime,
    batch_size: int = 100,
) -> dict[str, int]:
    cutoff = now - timedelta(days=max(1, int(retention_days)))

    # Pass 1: expire videos published to >=1 platform older than retention_days since last_published_at.
    # Unpublished queued videos (last_published_at IS NULL) are NEVER auto-deleted.
    expired_rows = db.scalars(
        select(SocialVideo)
        .where(
            SocialVideo.status != SocialVideoStatus.DELETED,
            SocialVideo.last_published_at.is_not(None),
            SocialVideo.last_published_at <= cutoff,
        )
        .order_by(SocialVideo.last_published_at.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    ).all()

    expired_marked = 0
    expired_targets: list[tuple[SocialVideo, str]] = []
    for vid in expired_rows:
        vid.status = SocialVideoStatus.DELETED
        expired_targets.append((vid, vid.storage_path))
        expired_marked += 1

    if expired_marked:
        db.flush()
        db.commit()

    storage_deleted = 0
    storage_failed = 0
    for vid, storage_path in expired_targets:
        try:
            ok = delete_social_video_object(storage_path)
        except Exception:
            ok = False
        if ok:
            vid.storage_deleted_at = now
            storage_deleted += 1
        else:
            storage_failed += 1
            logger.warning(
                "Retention cleanup storage delete failed for video_id=%s path=%s",
                vid.id,
                storage_path,
            )

    if storage_deleted:
        db.flush()
        db.commit()

    # Pass 2: retry storage deletion for already-deleted rows whose object was not yet removed.
    pending_rows = db.scalars(
        select(SocialVideo)
        .where(
            SocialVideo.status == SocialVideoStatus.DELETED,
            SocialVideo.storage_deleted_at.is_(None),
        )
        .order_by(SocialVideo.updated_at.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    ).all()

    retried_deleted = 0
    retried_failed = 0
    for vid in pending_rows:
        try:
            ok = delete_social_video_object(vid.storage_path)
        except Exception:
            ok = False
        if ok:
            vid.storage_deleted_at = now
            retried_deleted += 1
        else:
            retried_failed += 1
            logger.warning(
                "Retry storage delete failed for deleted video_id=%s path=%s",
                vid.id,
                vid.storage_path,
            )

    if retried_deleted:
        db.flush()
        db.commit()

    return {
        "expired_marked": expired_marked,
        "storage_deleted": storage_deleted,
        "storage_failed": storage_failed,
        "retried_deleted": retried_deleted,
        "retried_failed": retried_failed,
    }


def cleanup_expired_social_videos(
    engine_or_db: Engine | Session,
    *,
    retention_days: int | None = None,
    now_utc: datetime | None = None,
    batch_size: int = 100,
) -> dict[str, int]:
    days = (
        int(retention_days)
        if retention_days is not None
        else int(get_settings().social_video_retention_days)
    )
    now = now_utc or datetime.now(UTC)
    if isinstance(engine_or_db, Session):
        return _cleanup_in_session(engine_or_db, retention_days=days, now=now, batch_size=batch_size)
    with Session(engine_or_db) as db:
        return _cleanup_in_session(db, retention_days=days, now=now, batch_size=batch_size)
