"""Моделі даних роадмапу, відповідей воронки та оверрайдів."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class FunnelAnswers(BaseModel):
    goal: str
    purpose: Literal["exam", "work", "interest", "other"] | None = None
    hours_per_week: float = Field(gt=0.0)
    deadline: date | None = None
    known: list[UUID] = Field(default_factory=list)
    unknown: list[UUID] = Field(default_factory=list)


class Overrides(BaseModel):
    known: set[UUID] = Field(default_factory=set)
    unknown: set[UUID] = Field(default_factory=set)
    excluded: set[UUID] = Field(default_factory=set)
    included: set[UUID] = Field(default_factory=set)
    extra_edges: set[tuple[UUID, UUID]] = Field(default_factory=set)
    removed_edges: set[tuple[UUID, UUID]] = Field(default_factory=set)
    hours_per_week: float | None = None
    deadline: date | None = None
    goal: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)


class QuizAnswer(BaseModel):
    """Відповідь учня на питання тесту рівня: розділ книги (якір) і чи вірно."""

    anchor: str
    correct: bool


class Marks(BaseModel):
    """Позначки сфер етапу: повторення й слабкі місця за тестом, «вже знаю» від учня."""

    review: list[UUID] = Field(default_factory=list)
    focus: list[UUID] = Field(default_factory=list)
    known: list[UUID] = Field(default_factory=list)


class Stage(BaseModel):
    index: int
    sphere_ids: list[UUID]
    minutes: int
    marks: Marks = Field(default_factory=Marks)
    title: str = ""
    objective: str = ""
    why: str = ""

    def todo_ids(self) -> list[UUID]:
        """Сфери етапу, які ще треба вивчити (без позначених «вже знаю»)."""
        done = set(self.marks.known)
        return [sid for sid in self.sphere_ids if sid not in done]


class Week(BaseModel):
    index: int
    stage_indices: list[int]
    minutes: int


class SkillProgress(BaseModel):
    """Частка складу навички, засвоєна зараз і після виконання плану (0..1)."""

    skill_id: UUID
    now: float
    after: float


class Mastery(BaseModel):
    """Підсумок тесту для SPA: рівні сфер, кількість відповідей і неприв'язаних якорів.

    `answered` — усі відповіді запиту, разом з `unresolved`.
    """

    known: list[UUID] = Field(default_factory=list)
    review: list[UUID] = Field(default_factory=list)
    focus: list[UUID] = Field(default_factory=list)
    answered: int = 0
    unresolved: int = 0


class Roadmap(BaseModel):
    run_id: UUID
    goal: str
    targets: list[UUID]
    stages: list[Stage]
    weeks: list[Week] = Field(default_factory=list)
    total_minutes: int = 0
    fits_deadline: bool | None = None
    warnings: list[str] = Field(default_factory=list)
    skills: list[SkillProgress] = Field(default_factory=list)
    mastery: Mastery | None = None


class TargetResult(BaseModel):
    spheres: list[UUID]
    needs_clarification: bool
    probs: dict[UUID, float] = Field(default_factory=dict)


class CycleError(Exception):
    """Накладені правки утворюють цикл у плані навчання."""

    def __init__(self, cycle: list[UUID]) -> None:
        self.cycle = cycle
        super().__init__(f"Виявлено цикл у графі роадмапу: {cycle}")
