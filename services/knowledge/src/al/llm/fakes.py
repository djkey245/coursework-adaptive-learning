"""Детерміновані фейки клієнтів моделей для тестів і --dry-run."""

from __future__ import annotations

import hashlib
import math
import re
import struct
from collections.abc import Callable
from typing import Literal, TypeVar

from pydantic import BaseModel

from al.llm.base import (
    CallMeta,
    Choice,
    ProbSource,
    RawClients,
    RawResult,
    Score,
    TooManyOptions,
    Usage,
    YesNo,
)

T = TypeVar("T", bound=BaseModel)


def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _fake_skills(prompt: str) -> BaseModel:
    """Валідний `SkillsOut` для dry_run: 5 навичок по 3 сусідні сфери з початку списку."""
    from al.steps.skills import MIN_SKILLS, MIN_SPHERES_PER_SKILL, SkillOut, SkillsOut

    count = len(re.findall(r"^\d+\. \[", prompt, flags=re.MULTILINE))
    span = max(count, MIN_SPHERES_PER_SKILL)
    skills = [
        SkillOut(
            name=f"Навичка {i + 1}",
            description=f"Фейкова навичка {i + 1}.",
            sphere_refs=[(i + j) % span + 1 for j in range(MIN_SPHERES_PER_SKILL)],
        )
        for i in range(MIN_SKILLS)
    ]
    return SkillsOut(skills=skills)


def _fake_tree_structure(prompt: str) -> BaseModel:
    """`TreeStructureOut` для dry_run: модель не знаходить заголовків, дерево лишається плоским."""
    from al.tree_llm import TreeStructureOut

    return TreeStructureOut(headings=[])


def _fake_contents_pages(prompt: str) -> BaseModel:
    """`ContentsPagesOut` для dry_run: друкованого змісту не знайдено."""
    from al.tree_llm import ContentsPagesOut

    return ContentsPagesOut(pages=[])


def _fake_service_nodes(prompt: str) -> BaseModel:
    """`ServiceNodesOut` для dry_run: службових розділів не позначено."""
    from al.tree_llm import ServiceNodesOut

    return ServiceNodesOut(ids=[])


def _default_handler(schema: type[BaseModel]) -> Callable[[str], BaseModel] | None:
    """Типова відповідь за назвою схеми; власні обробники ролей мають пріоритет."""
    from al.llm import fake_handlers as h

    return {
        "SkillsOut": _fake_skills,
        "TreeStructureOut": _fake_tree_structure,
        "ContentsPagesOut": _fake_contents_pages,
        "ServiceNodesOut": _fake_service_nodes,
        "ExtractOut": h.fake_extract,
        "MentionsOut": h.fake_mentions,
        "EdgeCandidatesOut": h.fake_edge_candidates,
        "BatchedEdgeCandidatesOut": h.fake_edge_candidates_batch,
        "_GeneratedQuestionOut": h.fake_funnel_question,
        "QuizSectionsOut": h.fake_quiz_sections,
        "QuizGenerateOut": h.fake_quiz_generate,
        "TopicQuizOut": h.fake_topic_quiz,
    }.get(schema.__name__)


class FakeGenerative:
    def __init__(
        self,
        responses: dict[str, Callable[[str], BaseModel]] | None = None,
    ) -> None:
        self._responses = responses or {}
        self.calls: list[tuple[str, str, str]] = []

    def generate(
        self,
        prompt: str,
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
    ) -> RawResult[T]:
        self.calls.append((meta.step, meta.role, prompt))
        handler = self._responses.get(meta.role)
        if handler is None:
            handler = _default_handler(schema)
        if handler is None:
            raise KeyError(f"FakeGenerative не має обробника для ролі {meta.role!r}")
        value = handler(prompt)
        if not isinstance(value, schema):
            value = schema.model_validate(value.model_dump())
        usage = Usage(
            input_tokens=_approx_tokens(prompt),
            output_tokens=_approx_tokens(value.model_dump_json()),
        )
        return RawResult(value=value, usage=usage)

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
    ) -> list[RawResult[T]]:
        return [
            self.generate(p, schema, model=model, meta=meta, thinking=thinking) for p in prompts
        ]


class FakeDecision:
    def __init__(
        self,
        rule: Callable[[str, str], float] | None = None,
        choice_rule: Callable[[str, str, list[str]], tuple[int | None, list[float]]] | None = None,
    ) -> None:
        self._rule = rule or (lambda _ctx, _q: 0.5)
        self._choice_rule = choice_rule
        self.calls: list[tuple[str, str, int]] = []

    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[YesNo]]:
        self.calls.append(("yes_no", meta.role, len(questions)))
        answers = [
            YesNo(
                p_yes=min(0.99, max(0.01, float(self._rule(context, q)))),
                source=ProbSource.native,
            )
            for q in questions
        ]
        in_tok = _approx_tokens(context) + sum(_approx_tokens(q) for q in questions)
        return RawResult(value=answers, usage=Usage(input_tokens=in_tok, output_tokens=0))

    def choice(
        self,
        context: str,
        question: str,
        options: list[str],
        *,
        model: str,
        meta: CallMeta,
        allow_none: bool = True,
    ) -> RawResult[Choice]:
        if len(options) + (1 if allow_none else 0) > 255:
            raise TooManyOptions("Занадто багато варіантів")
        self.calls.append(("choice", meta.role, len(options)))
        if self._choice_rule is not None:
            idx, probs = self._choice_rule(context, question, options)
            if idx is not None and (idx < 0 or idx >= len(options)):
                raise ValueError(f"Некоректний індекс choice: {idx}")
        else:
            raw_scores = [max(0.0, float(self._rule(context, opt))) for opt in options]
            total = sum(raw_scores)
            if total > 0:
                probs = [s / total for s in raw_scores]
            elif options:
                probs = [1.0 / len(options)] * len(options)
            else:
                probs = []
            if not raw_scores or (allow_none and max(raw_scores) < 0.1):
                idx = None
            else:
                idx = max(range(len(raw_scores)), key=lambda i: raw_scores[i])
        in_tok = (
            _approx_tokens(context)
            + _approx_tokens(question)
            + sum(_approx_tokens(o) for o in options)
        )
        return RawResult(
            value=Choice(index=idx, probs=probs, source=ProbSource.native),
            usage=Usage(input_tokens=in_tok, output_tokens=0),
        )

    def score(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[Score]]:
        self.calls.append(("score", meta.role, len(questions)))
        answers = [
            Score(
                value=min(1.0, max(0.0, float(self._rule(context, q)))),
                source=ProbSource.native,
            )
            for q in questions
        ]
        in_tok = _approx_tokens(context) + sum(_approx_tokens(q) for q in questions)
        return RawResult(value=answers, usage=Usage(input_tokens=in_tok, output_tokens=0))


class DryRunDecision(FakeDecision):
    """Decision для dry-run: «підтверджує» усе, окрім відбору цілей роадмапу.

    Там підтверджується кожна п'ята сфера (перша — завжди), щоб роадмап dry-run був
    вужчим за всю книгу і ніколи не порожнім. Перевірка питань воронки приймає лише варіант 0.
    """

    CONFIRM = 0.7
    REJECT = 0.2

    def __init__(self) -> None:
        super().__init__(lambda _ctx, _q: self.CONFIRM)

    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[YesNo]]:
        res = super().yes_no(context, questions, model=model, meta=meta)
        if meta.role == "target_selector":
            for i, ans in enumerate(res.value):
                ans.p_yes = self.CONFIRM if i % 5 == 0 else self.REJECT
        elif meta.role == "funnel_verifier":
            # Питання фейкового генератора мають правильний варіант 0.
            for i, ans in enumerate(res.value):
                ans.p_yes = 0.9 if i == 0 else 0.1
        return res


class FakeEmbedding:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def embed(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
    ) -> RawResult[list[list[float]]]:
        self.calls.append((task, len(texts)))
        vectors = [self._embed_one(t, dim) for t in texts]
        in_tok = sum(_approx_tokens(t) for t in texts)
        return RawResult(value=vectors, usage=Usage(input_tokens=in_tok, output_tokens=0))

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
    ) -> list[RawResult[list[float]]]:
        self.calls.append((f"{task}_batch", len(texts)))
        return [
            RawResult(
                value=self._embed_one(t, dim),
                usage=Usage(input_tokens=_approx_tokens(t), output_tokens=0),
            )
            for t in texts
        ]

    @staticmethod
    def _embed_one(text: str, dim: int) -> list[float]:
        # Розширюємо SHA-256 блоками в детермінований нормований вектор.
        vals: list[float] = []
        counter = 0
        seed_bytes = text.encode("utf-8")
        while len(vals) < dim:
            digest = hashlib.sha256(seed_bytes + counter.to_bytes(4, "big")).digest()
            for offset in range(0, 32, 4):
                if len(vals) >= dim:
                    break
                (int_val,) = struct.unpack(">i", digest[offset : offset + 4])
                vals.append(int_val / 2147483648.0)
            counter += 1
        norm = math.sqrt(sum(v * v for v in vals)) or 1.0
        return [v / norm for v in vals]


def make_fake_raw_clients(
    *,
    responses: dict[str, Callable[[str], BaseModel]] | None = None,
    dec_rule: Callable[[str, str], float] | None = None,
    choice_rule: Callable[[str, str, list[str]], tuple[int | None, list[float]]] | None = None,
    dry_run_decision: bool = False,
) -> RawClients:
    return RawClients(
        gen=FakeGenerative(responses),
        dec=DryRunDecision() if dry_run_decision else FakeDecision(dec_rule, choice_rule),
        emb=FakeEmbedding(),
    )
