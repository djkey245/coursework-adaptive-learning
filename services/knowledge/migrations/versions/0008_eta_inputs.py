"""Вхідні дані прогнозу часу запуску: обсяг книги, час розбору, спостереження (ADR-0019).

Revision ID: 0008_eta_inputs
Revises: 0007_skills_and_eta
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_eta_inputs"
down_revision = "0007_skills_and_eta"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("eta_inputs", postgresql.JSONB(), nullable=True),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("pipeline_runs", "eta_inputs", schema=SCHEMA)
