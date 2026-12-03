"""Позначка службового розділу дерева (передмова, зміст, покажчик…), яку ставить модель.

Revision ID: 0009_doc_node_service
Revises: 0008_eta_inputs
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_doc_node_service"
down_revision = "0008_eta_inputs"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"


def upgrade() -> None:
    op.add_column(
        "doc_nodes",
        sa.Column("is_service", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("doc_nodes", "is_service", schema=SCHEMA)
