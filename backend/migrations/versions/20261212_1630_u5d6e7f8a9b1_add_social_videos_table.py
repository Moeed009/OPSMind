"""add social_videos table with RLS for Social Marketing uploaded MP4 videos

Revision ID: u5d6e7f8a9b1
Revises: t4c5d6e7f8a0
Create Date: 2026-12-12 16:30:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "u5d6e7f8a9b1"
down_revision: str | Sequence[str] | None = "t4c5d6e7f8a0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "social_videos",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column("mime_type", sa.String(length=64), nullable=False, server_default="video/mp4"),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("duration_seconds", sa.Numeric(8, 2), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("video_codec", sa.String(length=32), nullable=False),
        sa.Column("audio_codec", sa.String(length=32), nullable=True),
        sa.Column("aspect_ratio_warning", sa.String(length=255), nullable=True),
        sa.Column(
            "platform_warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "platform_validation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ready"),
        sa.Column(
            "published_platforms",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("last_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_social_videos_tenant_id_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_social_videos_tenant_dept",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_social_videos_size_positive"),
        sa.CheckConstraint("duration_seconds > 0", name="ck_social_videos_duration_positive"),
        sa.CheckConstraint("width > 0 AND height > 0", name="ck_social_videos_dimensions_positive"),
        sa.CheckConstraint(
            "status IN ('ready', 'failed', 'deleted')",
            name="ck_social_videos_social_video_status",
        ),
    )
    op.create_index("ix_social_videos_tenant_id", "social_videos", ["tenant_id"])
    op.create_index(
        "ix_social_videos_tenant_dept_created",
        "social_videos",
        ["tenant_id", "department_id", "created_at"],
    )
    op.create_index(
        "ix_social_videos_tenant_dept_status",
        "social_videos",
        ["tenant_id", "department_id", "status"],
    )
    op.create_index("ix_social_videos_last_published_at", "social_videos", ["last_published_at"])
    op.create_index(
        "uq_social_videos_active_hash",
        "social_videos",
        ["tenant_id", "department_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("status <> 'deleted'"),
    )

    op.execute("ALTER TABLE social_videos ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE social_videos FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON social_videos "
        "USING (tenant_id = (SELECT app_tenant_id())) "
        "WITH CHECK (tenant_id = (SELECT app_tenant_id()))"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON social_videos TO opsmind_app")

    op.add_column("tenant_limit_overrides", sa.Column("max_social_videos", sa.Integer(), nullable=True))
    op.execute("ALTER TABLE tenant_limit_overrides DROP CONSTRAINT IF EXISTS ck_tenant_limit_overrides_non_negative")
    op.create_check_constraint(
        "ck_tenant_limit_overrides_non_negative",
        "tenant_limit_overrides",
        "coalesce(max_members, 0) >= 0 AND coalesce(max_active_workflows, 0) >= 0 "
        "AND coalesce(max_monthly_runs, 0) >= 0 AND coalesce(monthly_ai_cost_cap_usd, 0) >= 0 "
        "AND coalesce(max_social_videos, 0) >= 0",
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tenant_limit_overrides DROP CONSTRAINT IF EXISTS ck_tenant_limit_overrides_non_negative")
    op.drop_column("tenant_limit_overrides", "max_social_videos")
    op.create_check_constraint(
        "ck_tenant_limit_overrides_non_negative",
        "tenant_limit_overrides",
        "coalesce(max_members, 0) >= 0 AND coalesce(max_active_workflows, 0) >= 0 "
        "AND coalesce(max_monthly_runs, 0) >= 0 AND coalesce(monthly_ai_cost_cap_usd, 0) >= 0",
    )
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON social_videos")
    op.drop_index("uq_social_videos_active_hash", table_name="social_videos")
    op.drop_index("ix_social_videos_last_published_at", table_name="social_videos")
    op.drop_index("ix_social_videos_tenant_dept_status", table_name="social_videos")
    op.drop_index("ix_social_videos_tenant_dept_created", table_name="social_videos")
    op.drop_index("ix_social_videos_tenant_id", table_name="social_videos")
    op.drop_table("social_videos")
