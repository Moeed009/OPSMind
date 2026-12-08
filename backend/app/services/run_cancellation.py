from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.enums import RunStatus, WorkflowApprovalStatus
from app.db.models import Run, RunCancelRequest, WorkflowApproval

CANCELLED_BY_PLATFORM = "Cancelled by the platform administrator"
TERMINAL_RUN_STATUSES = frozenset(
    {RunStatus.COMPLETED, RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED}
)
STALE_RUNNING_AFTER = timedelta(minutes=15)


def cancel_requested(db: Session, run_id: uuid.UUID) -> bool:
    return (
        db.scalar(select(RunCancelRequest.run_id).where(RunCancelRequest.run_id == run_id))
        is not None
    )


def mark_run_cancelled(db: Session, run: Run) -> None:
    now = datetime.now(UTC)
    run.status = RunStatus.CANCELLED
    run.error = CANCELLED_BY_PLATFORM
    run.finished_at = now
    for approval in db.scalars(
        select(WorkflowApproval)
        .where(
            WorkflowApproval.run_id == run.id,
            WorkflowApproval.status == WorkflowApprovalStatus.PENDING,
        )
        .with_for_update(skip_locked=True)
    ):
        approval.status = WorkflowApprovalStatus.EXPIRED
        approval.decided_at = now
        approval.comment = approval.comment or CANCELLED_BY_PLATFORM
    db.flush()


def settle_cancel_requests(db: Session) -> int:
    stale_before = datetime.now(UTC) - STALE_RUNNING_AFTER
    runs = db.scalars(
        select(Run)
        .join(RunCancelRequest, RunCancelRequest.run_id == Run.id)
        .where(
            Run.status.not_in(TERMINAL_RUN_STATUSES),
            or_(Run.status != RunStatus.RUNNING, RunCancelRequest.requested_at < stale_before),
        )
        .with_for_update(of=Run, skip_locked=True)
    ).all()
    for run in runs:
        mark_run_cancelled(db, run)
    return len(runs)
