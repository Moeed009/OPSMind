"""Add runs.resume_context so Wait-node timers survive across processes.

Revision ID: i3d4e5f6a7b9
Revises: h2c3d4e5f6a8
Create Date: 2026-12-01 19:00:00.000000

The executor wrote `run.resume_context` for WAITING_TIMER runs, but the column did not exist,
so the value was never persisted and the beat scheduler could not resume the run.
Runs already stuck in `waiting_timer` have no stored resume point; they are failed with a clear
error so they stop appearing as active.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "i3d4e5f6a7b9"
down_revision: str | None = "h2c3d4e5f6a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("resume_context", postgresql.JSONB(), nullable=True))
    op.execute(
        """
        UPDATE runs
        SET status = 'failed',
            error = 'Wait-node resume point was not persisted (fixed in i3d4e5f6a7b9); re-run the workflow.',
            finished_at = now()
        WHERE status = 'waiting_timer' AND resume_context IS NULL
        """
    )


def downgrade() -> None:
    op.drop_column("runs", "resume_context")
