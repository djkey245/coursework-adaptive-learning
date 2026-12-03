"""Протоколи клієнтів моделей, структури результатів і помилки."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class ProbSource(StrEnum):
    native = "native"
    logprobs = "logprobs"
    self_reported = "self_reported"


class YesNo(BaseModel):
    p_yes: float
    source: ProbSource


class Choice(BaseModel):
    index: int | None
    probs: list[float]
    source: ProbSource


class Score(BaseModel):
    value: float
    source: ProbSource


class CallMeta(BaseModel):
    step: str
    role: str
    prompt: str | None = None


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class RawResult[R]:
    value: R
    usage: Usage


class LlmError(Exception):
    """Базова помилка виклику LLM/Decisions/Embedding."""


class ContextTooLarge(LlmError):
    """Вхідний контекст перевищує ліміт моделі."""


class TooManyOptions(LlmError):
    """Кількість варіантів у choice перевищує ліміт API (255)."""


class BatchPendingError(LlmError):
    """Асинхронна задача Batch API ще виконується на боці провайдера."""

    def __init__(self, job_name: str, state: str, *, phase: str | None = None) -> None:
        self.job_name = job_name
        self.state = state
        self.phase = phase
        super().__init__(f"Batch-задача {job_name} у стані {state}")


class GenerativeClient(Protocol):
    def generate(
        self,
        prompt: str,
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
    ) -> T: ...

    def generate_batch(
        self,
        prompts: list[str],
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
        job_name: str | None = None,
        wait: bool = True,
    ) -> list[T]: ...


class DecisionClient(Protocol):
    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> list[YesNo]: ...

    def choice(
        self,
        context: str,
        question: str,
        options: list[str],
        *,
        model: str,
        meta: CallMeta,
        allow_none: bool = True,
    ) -> Choice: ...

    def score(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> list[Score]: ...


class EmbeddingClient(Protocol):
    def embed(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
    ) -> list[list[float]]: ...

    def embed_batch(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
        job_name: str | None = None,
        wait: bool = True,
    ) -> list[list[float]]: ...


class RawGenerativeClient(Protocol):
    def generate(
        self,
        prompt: str,
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
    ) -> RawResult[T]: ...

    def generate_batch(
        self,
        prompts: list[str],
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
        job_name: str | None = None,
        wait: bool = True,
    ) -> list[RawResult[T]]: ...


class RawDecisionClient(Protocol):
    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[YesNo]]: ...

    def choice(
        self,
        context: str,
        question: str,
        options: list[str],
        *,
        model: str,
        meta: CallMeta,
        allow_none: bool = True,
    ) -> RawResult[Choice]: ...

    def score(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[Score]]: ...


class RawEmbeddingClient(Protocol):
    def embed(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
    ) -> RawResult[list[list[float]]]: ...

    def embed_batch(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
        job_name: str | None = None,
        wait: bool = True,
    ) -> list[RawResult[list[float]]]: ...


def is_decision_model(model: str) -> bool:
    """Чи це модель Decisions API (нативні ймовірності), а не генеративна."""
    return model.startswith("gemini-decision")


@dataclass
class Clients:
    gen: GenerativeClient
    dec: DecisionClient
    emb: EmbeddingClient

    def decision_for(self, model: str, thinking: str | int | None = None) -> DecisionClient:
        """Перевіряч для кроку: decision-модель — `dec`, генеративна — її ймовірності.

        Так крок перемикається на light/soft лише зміною `model` у конфігу
        (експеримент 10: ground на soft знімає ≈третину TPM decision-моделі).
        """
        if is_decision_model(model):
            return self.dec
        from al.llm.fallback import SelfReportedDecision

        return SelfReportedDecision(self.gen, thinking=thinking)


@dataclass
class RawClients:
    gen: RawGenerativeClient
    dec: RawDecisionClient
    emb: RawEmbeddingClient
