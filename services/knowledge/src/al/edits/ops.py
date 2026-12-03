"""Типізовані операції правок роадмапу поверх графа книги."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class MarkKnown(BaseModel):
    op: Literal["mark_known"] = "mark_known"
    sphere_id: UUID


class UnmarkKnown(BaseModel):
    op: Literal["unmark_known"] = "unmark_known"
    sphere_id: UUID


class ExcludeSphere(BaseModel):
    op: Literal["exclude"] = "exclude"
    sphere_id: UUID


class IncludeSphere(BaseModel):
    op: Literal["include"] = "include"
    sphere_id: UUID


class AddPrerequisite(BaseModel):
    op: Literal["add_prerequisite"] = "add_prerequisite"
    src_id: UUID
    dst_id: UUID


class RemovePrerequisite(BaseModel):
    op: Literal["remove_prerequisite"] = "remove_prerequisite"
    src_id: UUID
    dst_id: UUID


class SetTimeBudget(BaseModel):
    op: Literal["set_time_budget"] = "set_time_budget"
    hours_per_week: float = Field(gt=0.0)


class SetDeadline(BaseModel):
    op: Literal["set_deadline"] = "set_deadline"
    deadline: date | None


class ChangeGoal(BaseModel):
    op: Literal["change_goal"] = "change_goal"
    text: str = Field(min_length=1)


Op = Annotated[
    MarkKnown
    | UnmarkKnown
    | ExcludeSphere
    | IncludeSphere
    | AddPrerequisite
    | RemovePrerequisite
    | SetTimeBudget
    | SetDeadline
    | ChangeGoal,
    Field(discriminator="op"),
]


class OpsResult(BaseModel):
    kind: Literal["ops"] = "ops"
    ops: list[Op]
    explanation: str


class ClarifyResult(BaseModel):
    kind: Literal["clarify"] = "clarify"
    question: str


ParseResult = OpsResult | ClarifyResult


class EditRejected(Exception):
    """Правку відхилено (наприклад, утворює цикл)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)
