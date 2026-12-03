"""Outbox for deleting a purged company's stored files.

Jobs are written in the purge transaction, so a crash or a storage outage cannot lose the paths.
Paths may contain file names: they are never logged or returned by the API.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from app.db.models import StorageCleanupJob
from app.services.supabase_storage import delete_storage_batch

logger = logging.getLogger("opsmind.storage_cleanup")

BATCH_LIMIT = 100
# Stay well inside the Celery soft limit (300 s).
TIME_BUDGET_SECONDS = 200
# Wait after the n-th failed attempt; the 8th failure marks the job dead.
BACKOFF = tuple(
    timedelta(minutes=m) for m in (1, 5, 15, 30, 60, 120, 360, 360)
)
MAX_ATTEMPTS = len(BACKOFF)
# From this attempt on, delete one by one so a single bad path cannot sink its whole batch.
_SINGLE_FROM_ATTEMPT = 4


def safe_storage_paths(paths: list[str], tenant_id: uuid.UUID) -> list[str]:
    """Distinct paths strictly inside `<tenant_id>/`."""
    prefix = f"{tenant_id}/"
    cleaned = (p.lstrip("/") for p in paths if p)
    return list(
        dict.fromkeys(p for p in cleaned if p.startswith(prefix) and ".." not in p.split("/"))
    )


def enqueue_storage_cleanup(db: Session, *, tenant_id: uuid.UUID, paths: list[str]) -> int:
    """Record every file in the caller's (purge) transaction. Returns how many were recorded."""
    safe = safe_storage_paths(paths, tenant_id)
    if len(safe) < len(set(paths)):
        logger.error("Purge of %s skipped %d unsafe storage path(s)", tenant_id, len(set(paths)) - len(safe))
    # The purge request tries first; Beat takes over if it fails or never gets there.
    first_attempt = datetime.now(UTC) + timedelta(minutes=2)
    db.add_all(
        StorageCleanupJob(former_tenant_id=tenant_id, path=p, next_attempt_at=first_attempt)
        for p in safe
    )
    db.flush()
    return len(safe)


def finish_storage_cleanup(db: Session, *, tenant_id: uuid.UUID) -> None:
    """Every file of the purged company is gone."""
    db.execute(
        delete(StorageCleanupJob).where(StorageCleanupJob.former_tenant_id == tenant_id)
    )


def process_storage_cleanup(engine: Engine) -> dict[str, int]:
    """Beat: try the due deletions once. Safe to run concurrently."""
    started = time.monotonic()
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        jobs = db.scalars(
            select(StorageCleanupJob)
            .where(StorageCleanupJob.status == "pending", StorageCleanupJob.next_attempt_at <= now)
            .order_by(StorageCleanupJob.next_attempt_at)
            .limit(BATCH_LIMIT)
            .with_for_update(skip_locked=True)
        ).all()
        groups: dict[tuple, list[tuple[uuid.UUID, str, int]]] = {}
        for job in jobs:
            # Also the lease: if this worker dies, the job becomes due again after the backoff.
            job.next_attempt_at = now + BACKOFF[min(job.attempts, MAX_ATTEMPTS - 1)]
            attempt = job.attempts + 1
            key = (job.former_tenant_id, job.id if attempt >= _SINGLE_FROM_ATTEMPT else None)
            groups.setdefault(key, []).append((job.id, job.path, attempt))

    result = {"deleted": 0, "failed": 0, "dead": 0}
    for group in groups.values():
        if time.monotonic() - started > TIME_BUDGET_SECONDS:
            break  # not attempted, so not counted as an attempt
        error = delete_storage_batch([path for _, path, _ in group])
        ids = [job_id for job_id, _, _ in group]
        with Session(engine) as db, db.begin():
            if error is None:
                db.execute(delete(StorageCleanupJob).where(StorageCleanupJob.id.in_(ids)))
                result["deleted"] += len(ids)
                continue
            attempts = {job_id: attempt for job_id, _, attempt in group}
            for job in db.scalars(
                select(StorageCleanupJob)
                .where(StorageCleanupJob.id.in_(ids), StorageCleanupJob.status == "pending")
                .with_for_update()
            ):
                job.attempts = attempts[job.id]
                job.last_error = error
                result["failed"] += 1
                if job.attempts >= MAX_ATTEMPTS:
                    job.status = "dead"
                    result["dead"] += 1
    if result["dead"]:
        logger.error("%d storage cleanup job(s) gave up", result["dead"])
    return result
