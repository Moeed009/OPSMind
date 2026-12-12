from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.enums import RunStatus, TenantStatus
from app.db.models import Run, Tenant

logger = logging.getLogger("opsmind.tenant_lifecycle")

PAUSE_REASON_COMPANY_SUSPENDED = "company suspended"
PAUSE_REASON_PLATFORM = "platform: paused by the Coreflow administrator"


def tenant_is_active(db: Session, tenant_id: uuid.UUID) -> bool:
    status = db.scalar(select(Tenant.status).where(Tenant.id == tenant_id))
    return status == TenantStatus.ACTIVE


def cancel_run_for_inactive_tenant(db: Session, tenant_id: uuid.UUID, run_id: uuid.UUID) -> None:
    run = db.scalar(select(Run).where(Run.tenant_id == tenant_id, Run.id == run_id))
    if run is None or run.status in (
        RunStatus.COMPLETED,
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
    ):
        return
    run.status = RunStatus.CANCELLED
    run.error = "Skipped: company is suspended or deleted"
    run.finished_at = datetime.now(UTC)
    db.flush()
    logger.info("Cancelled run %s because tenant %s is not active", run_id, tenant_id)
