"""Entities, unit entity mentions and code-derived unit links (ADR-0010).

Revision ID: 0005_entities_and_unit_links
Revises: 0004_unit_type_definition
Create Date: 2026-11-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_entities_and_unit_links"
down_revision = "0004_unit_type_definition"
branch_labels = None
depends_on = None

SCHEMA = "knowledge"
ENTITY_KINDS = ("person", "org", "place", "event", "document", "period", "concept", "code")


def _run_id_column() -> sa.Column:
    return sa.Column(
        "run_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )


def _unit_fk_column(name: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey(f"{SCHEMA}.units.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    kinds_sql = ", ".join(f"'{k}'" for k in ENTITY_KINDS)
    op.create_table(
        "entities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _run_id_column(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("kinds", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("generic", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("n_units", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint(f"kind IN ({kinds_sql})", name="ck_entities_entity_kind"),
        schema=SCHEMA,
    )
    op.create_index("ix_entities_run", "entities", ["run_id"], schema=SCHEMA)

    op.create_table(
        "unit_entities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _run_id_column(),
        _unit_fk_column("unit_id"),
        sa.Column(
            "entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.entities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("surface", sa.Text(), nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_unit_entities_run_unit", "unit_entities", ["run_id", "unit_id"], schema=SCHEMA
    )
    op.create_index("ix_unit_entities_entity", "unit_entities", ["entity_id"], schema=SCHEMA)

    op.create_table(
        "unit_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _run_id_column(),
        _unit_fk_column("src_unit_id"),
        _unit_fk_column("dst_unit_id"),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.CheckConstraint("type IN ('precedes')", name="ck_unit_links_unit_link_type"),
        sa.CheckConstraint("source IN ('dates')", name="ck_unit_links_unit_link_source"),
        sa.UniqueConstraint(
            "run_id", "src_unit_id", "dst_unit_id", "type", name="uq_unit_links_run_pair_type"
        ),
        schema=SCHEMA,
    )
    op.create_index("ix_unit_links_dst", "unit_links", ["dst_unit_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("unit_links", schema=SCHEMA)
    op.drop_table("unit_entities", schema=SCHEMA)
    op.drop_table("entities", schema=SCHEMA)
