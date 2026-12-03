"""Shared token buckets for per-model TPM limits across processes.

Revision ID: 0003_rate_buckets
Revises: 0002_pipeline_run_waiting_status
Create Date: 2026-11-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_rate_buckets"
down_revision = "0002_pipeline_run_waiting_status"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"


def upgrade() -> None:
    op.create_table(
        "rate_buckets",
        sa.Column("model", sa.Text(), primary_key=True),
        sa.Column("tokens", sa.Float(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("rate_buckets", schema=SCHEMA)
