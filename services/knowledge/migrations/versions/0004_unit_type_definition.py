"""Unit type 'definition' (what a term means), split from 'fact'.

Revision ID: 0004_unit_type_definition
Revises: 0003_rate_buckets
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0004_unit_type_definition"
down_revision = "0003_rate_buckets"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"
NAME = "ck_units_unit_type"


def upgrade() -> None:
    op.drop_constraint(NAME, "units", schema=SCHEMA, type_="check")
    op.create_check_constraint(
        NAME, "units", "type IN ('fact', 'definition', 'principle', 'procedure')", schema=SCHEMA
    )


def downgrade() -> None:
    op.execute(f"UPDATE {SCHEMA}.units SET type = 'fact' WHERE type = 'definition'")
    op.drop_constraint(NAME, "units", schema=SCHEMA, type_="check")
    op.create_check_constraint(
        NAME, "units", "type IN ('fact', 'principle', 'procedure')", schema=SCHEMA
    )
