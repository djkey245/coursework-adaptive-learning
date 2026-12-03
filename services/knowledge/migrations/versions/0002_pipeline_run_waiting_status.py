"""Allow 'waiting' status on pipeline_runs for async Batch API jobs.

Revision ID: 0002_pipeline_run_waiting_status
Revises: 0001_knowledge_schema
Create Date: 2026-11-27
"""

from __future__ import annotations

from alembic import op

revision = "0002_pipeline_run_waiting_status"
down_revision = "0001_knowledge_schema"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"


def upgrade() -> None:
    op.drop_constraint(
        "ck_pipeline_runs_pipeline_run_status",
        "pipeline_runs",
        schema=SCHEMA,
        type_="check",
    )
    op.create_check_constraint(
        "ck_pipeline_runs_pipeline_run_status",
        "pipeline_runs",
        "status IN ('pending', 'running', 'waiting', 'done', 'failed')",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_pipeline_runs_pipeline_run_status",
        "pipeline_runs",
        schema=SCHEMA,
        type_="check",
    )
    op.create_check_constraint(
        "ck_pipeline_runs_pipeline_run_status",
        "pipeline_runs",
        "status IN ('pending', 'running', 'done', 'failed')",
        schema=SCHEMA,
    )
