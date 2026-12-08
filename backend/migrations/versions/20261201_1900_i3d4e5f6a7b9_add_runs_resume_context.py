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
