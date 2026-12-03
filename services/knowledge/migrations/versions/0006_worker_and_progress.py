"""Оренда запуску, знімок прогресу і серце воркера (B2).

Revision ID: 0006_worker_and_progress
Revises: 0005_entities_and_unit_links
Create Date: 2026-11-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006_worker_and_progress"
down_revision = "0005_entities_and_unit_links"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"


def upgrade() -> None:
    op.add_column("pipeline_runs", sa.Column("claimed_by", sa.Text(), nullable=True), schema=SCHEMA)
    op.add_column(
        "pipeline_runs",
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("progress_seq", sa.Integer(), nullable=False, server_default="0"),
        schema=SCHEMA,
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("progress", postgresql.JSONB(), nullable=False, server_default="{}"),
        schema=SCHEMA,
    )
    op.add_column(
        "pipeline_runs",
        sa.Column("profile", postgresql.JSONB(), nullable=False, server_default="{}"),
        schema=SCHEMA,
    )
    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.Text(), primary_key=True),
        sa.Column(
            "beat_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "current_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.pipeline_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("worker_heartbeats", schema=SCHEMA)
    for col in ("profile", "progress", "progress_seq", "lease_until", "claimed_by"):
        op.drop_column("pipeline_runs", col, schema=SCHEMA)
