
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.enums import ConnectionStatus, EventStatus
from app.db.models.connection import Connection
from app.db.models.event import Event
from app.db.models.run import Run

COMPOSIO_POLLABLE_PROVIDERS: frozenset[str] = frozenset({"gmail", "google_drive", "google_calendar"})


class ComposioConnectionNotFound(LookupError):
    """The connection does not exist for this tenant."""


@dataclass
class ComposioPollResult:
    fetched: int = 0
    inserted: int = 0
    runs: list[Run] = field(default_factory=list)


def composio_scope_user_id(tenant_id: uuid.UUID | str, department_id: uuid.UUID | str | None) -> str:
    return f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)


def poll_composio_connection(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> ComposioPollResult:
    
    from app.services import composio_service
    from app.workflows.dept_executor import process_pending_department_events

    conn = db.scalar(
        select(Connection).where(Connection.tenant_id == tenant_id, Connection.id == connection_id)
    )
    if conn is None:
        raise ComposioConnectionNotFound(str(connection_id))
    if conn.status == ConnectionStatus.REVOKED or conn.provider not in COMPOSIO_POLLABLE_PROVIDERS:
        return ComposioPollResult()

    raw_events = composio_service.fetch_provider_events(
        composio_scope_user_id(tenant_id, conn.department_id), conn.provider
    )

    inserted = 0
    for ev in raw_events:
        new_id = db.scalar(
            pg_insert(Event)
            .values(
                tenant_id=tenant_id,
                connection_id=connection_id,
                department_id=conn.department_id,
                dedup_key=str(ev["external_id"])[:255],
                event_type=str(ev["event_type"])[:100],
                payload=ev.get("payload") or {},
                status=EventStatus.RECEIVED,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "connection_id", "dedup_key"])
            .returning(Event.id)
        )
        if new_id is not None:
            inserted += 1

    now = datetime.now(UTC)
    conn.last_health_check_at = now
    db.flush()

    runs, matched_ids = process_pending_department_events(
        db, tenant_id=tenant_id, connection_id=connection_id
    )
    if matched_ids:
        for ev_row in db.scalars(
            select(Event).where(Event.tenant_id == tenant_id, Event.id.in_(matched_ids))
        ):
            if ev_row.status != EventStatus.PROCESSED:
                ev_row.status = EventStatus.PROCESSED
                ev_row.processed_at = ev_row.processed_at or now
        db.flush()

    return ComposioPollResult(fetched=len(raw_events), inserted=inserted, runs=list(runs))
