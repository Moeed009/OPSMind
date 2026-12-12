"""add storage_deleted_at to social_videos for cleanup retry tracking

Revision ID: v6e7f8a9b0c2
Revises: u5d6e7f8a9b1
Create Date: 2026-12-12 17:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v6e7f8a9b0c2"
down_revision: str | Sequence[str] | None = "u5d6e7f8a9b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "social_videos",
        sa.Column("storage_deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_social_videos_pending_storage_delete",
        "social_videos",
        ["status", "storage_deleted_at"],
        postgresql_where=sa.text("status = 'deleted' AND storage_deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_social_videos_pending_storage_delete", table_name="social_videos")
    op.drop_column("social_videos", "storage_deleted_at")
