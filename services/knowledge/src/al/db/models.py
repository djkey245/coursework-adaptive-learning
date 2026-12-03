"""SQLAlchemy-моделі схеми knowledge."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column, relationship

KNOWLEDGE_SCHEMA = "knowledge"

convention = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=KNOWLEDGE_SCHEMA, naming_convention=convention)


class ProvenanceMixin:
    """Спільні поля походження та статусу для педагогічного й асоціативного шарів."""

    @declared_attr
    def run_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(
            UUID(as_uuid=True),
            ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
        )

    origin: Mapped[str] = mapped_column(Text, nullable=False, default="llm")
    p: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="proposed")
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_chunk_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)),
        nullable=False,
        default=list,
        server_default="{}",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class Book(Base):
    __tablename__ = "books"
    __table_args__ = (CheckConstraint("format IN ('pdf', 'epub')", name="book_format"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_sha256: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    format: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(Text, nullable=False, default="und")
    active_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id",
            use_alter=True,
            name="fk_books_active_run_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    runs: Mapped[list[PipelineRun]] = relationship(
        back_populates="book",
        foreign_keys="PipelineRun.book_id",
    )


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'waiting', 'done', 'failed')",
            name="pipeline_run_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    book_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.books.id", ondelete="CASCADE"),
        nullable=False,
    )
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    config_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    steps: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    gold_of_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    claimed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    progress_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    progress: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    profile: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    expected_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Прогноз часу (ADR-0019): `chars`, `pages`, `parse_seconds` — з прийому файлу;
    # `observed` — фактична швидкість кроків після завершення (для калібрування).
    eta_inputs: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    book: Mapped[Book] = relationship(
        back_populates="runs",
        foreign_keys=[book_id],
    )


class WorkerHeartbeat(Base):
    """Серце воркера: коли востаннє подав сигнал і над яким запуском працює."""

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(Text, primary_key=True)
    beat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    current_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="SET NULL"),
        nullable=True,
    )


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("run_id", "page_no", name="uq_pages_run_page"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)


class DocNode(Base):
    __tablename__ = "doc_nodes"
    __table_args__ = (Index("ix_doc_nodes_run_level", "run_id", "level"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.doc_nodes.id", ondelete="CASCADE"),
        nullable=True,
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Службовий розділ (передмова, зміст, покажчик…): не навчальний матеріал. Ставить модель
    # у кроці tree; позначка вузла переходить на всі його підрозділи.
    is_service: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_run_ordinal", "run_id", "ordinal"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv_gin", "tsv", postgresql_using="gin"),
        Index(
            "ix_chunks_text_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    doc_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.doc_nodes.id", ondelete="CASCADE"),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    prefix: Mapped[str] = mapped_column(Text, nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)
    tsv: Mapped[Any | None] = mapped_column(TSVECTOR, nullable=True)


class Sphere(ProvenanceMixin, Base):
    __tablename__ = "spheres"
    __table_args__ = (
        CheckConstraint("origin IN ('llm', 'author')", name="sphere_origin"),
        CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name="sphere_status"),
        Index("ix_spheres_run_order", "run_id", "book_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(Text, nullable=False)
    doc_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.doc_nodes.id", ondelete="SET NULL"),
        nullable=True,
    )
    book_order: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)
    merged_into: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="SET NULL"),
        nullable=True,
    )


class Unit(ProvenanceMixin, Base):
    __tablename__ = "units"
    __table_args__ = (
        CheckConstraint("origin IN ('llm', 'author')", name="unit_origin"),
        CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name="unit_status"),
        CheckConstraint(
            "type IN ('fact', 'definition', 'principle', 'procedure')", name="unit_type"
        ),
        Index("ix_units_run_sphere", "run_id", "sphere_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sphere_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(Text, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)


class SphereChunk(ProvenanceMixin, Base):
    __tablename__ = "sphere_chunks"
    __table_args__ = (
        CheckConstraint("origin IN ('llm', 'author')", name="sphere_chunk_origin"),
        CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected')",
            name="sphere_chunk_status",
        ),
        UniqueConstraint("sphere_id", "chunk_id", name="uq_sphere_chunks_pair"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sphere_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.chunks.id", ondelete="CASCADE"),
        nullable=False,
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)


class SphereEdge(ProvenanceMixin, Base):
    __tablename__ = "sphere_edges"
    __table_args__ = (
        CheckConstraint("origin IN ('llm', 'author')", name="sphere_edge_origin"),
        CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected')", name="sphere_edge_status"
        ),
        CheckConstraint("type IN ('prerequisite', 'encompasses')", name="sphere_edge_type"),
        Index("ix_sphere_edges_run_type", "run_id", "type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    src_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        nullable=False,
    )
    dst_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    candidate_source: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )


class AssocEdge(ProvenanceMixin, Base):
    __tablename__ = "assoc_edges"
    __table_args__ = (
        CheckConstraint("origin IN ('llm', 'author')", name="assoc_edge_origin"),
        CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name="assoc_edge_status"),
        CheckConstraint(
            "type IN ('contrasts_with', 'analogous_to', 'causes', 'related_to')",
            name="assoc_edge_type",
        ),
        Index("ix_assoc_edges_run", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    src_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        nullable=False,
    )
    dst_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)


ENTITY_KINDS = ("person", "org", "place", "event", "document", "period", "concept", "code")
_ENTITY_KINDS_SQL = ", ".join(f"'{k}'" for k in ENTITY_KINDS)


class BookEntity(Base):
    """Сутність книги (ADR-0010): злиті згадки з ОЗ одного прогону.

    Назва `BookEntity`, бо `Entity` вже зайнято dataclass-ом `al.relations.entities.Entity`.
    """

    __tablename__ = "entities"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_ENTITY_KINDS_SQL})", name="entity_kind"),
        Index("ix_entities_run", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    # Скільки згадок дали кожен тип; `kind` — переважний із них.
    kinds: Mapped[dict[str, int]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    # Загальна сутність (у > 5 % ОЗ) — не дає зв'язків між ОЗ.
    generic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    n_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class UnitEntity(Base):
    """Згадка сутності в ОЗ: як її назвала модель і де вона в тексті ОЗ."""

    __tablename__ = "unit_entities"
    __table_args__ = (
        Index("ix_unit_entities_run_unit", "run_id", "unit_id"),
        Index("ix_unit_entities_entity", "entity_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.units.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.entities.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)


class UnitLink(Base):
    """Зв'язок між ОЗ, виведений кодом (ADR-0010); поки лише `precedes` за датами."""

    __tablename__ = "unit_links"
    __table_args__ = (
        CheckConstraint("type IN ('precedes')", name="unit_link_type"),
        CheckConstraint("source IN ('dates')", name="unit_link_source"),
        UniqueConstraint(
            "run_id", "src_unit_id", "dst_unit_id", "type", name="uq_unit_links_run_pair_type"
        ),
        Index("ix_unit_links_dst", "dst_unit_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    src_unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.units.id", ondelete="CASCADE"),
        nullable=False,
    )
    dst_unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.units.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )


class Skill(Base):
    """Навичка прогону: група сфер із власним промптом для генерації завдань."""

    __tablename__ = "skills"
    __table_args__ = (Index("uq_skills_run_ordinal", "run_id", "ordinal", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SkillSphere(Base):
    """Належність сфери до навички (багато до багатьох)."""

    __tablename__ = "skill_spheres"

    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.skills.id", ondelete="CASCADE"),
        primary_key=True,
    )
    sphere_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.spheres.id", ondelete="CASCADE"),
        primary_key=True,
    )


class ValidationEvent(Base):
    __tablename__ = "validation_events"
    __table_args__ = (Index("ix_validation_events_run_step", "run_id", "step"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    step: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LlmCall(Base):
    __tablename__ = "llm_calls"
    __table_args__ = (
        CheckConstraint("kind IN ('generate', 'decision', 'embed')", name="llm_call_kind"),
        Index(
            "ix_llm_calls_cache_key",
            "kind",
            "model",
            "prompt",
            "input_hash",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(f"{KNOWLEDGE_SCHEMA}.pipeline_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    step: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    response: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RateBucket(Base):
    """Стан спільного обмежувача TPM на модель (див. `al.ratelimit`)."""

    __tablename__ = "rate_buckets"

    model: Mapped[str] = mapped_column(Text, primary_key=True)
    tokens: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
