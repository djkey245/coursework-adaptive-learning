"""Навички прогону й очікувана тривалість запуску (B2, частина 2).

Revision ID: 0007_skills_and_eta
Revises: 0006_worker_and_progress
Create Date: 2026-11-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007_skills_and_eta"
down_revision = "0006_worker_and_progress"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("expected_seconds", sa.Float(), nullable=True),
        schema=SCHEMA,
    )
    op.create_table(
        "skills",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_skills_run_ordinal", "skills", ["run_id", "ordinal"], unique=True, schema=SCHEMA
    )
    op.create_table(
        "skill_spheres",
        sa.Column(
            "skill_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "sphere_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.spheres.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("skill_spheres", schema=SCHEMA)
    op.drop_table("skills", schema=SCHEMA)
    op.drop_column("pipeline_runs", "expected_seconds", schema=SCHEMA)
