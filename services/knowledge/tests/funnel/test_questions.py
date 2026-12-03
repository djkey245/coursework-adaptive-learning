"""Тести генерації та верифікації питань воронки."""

from __future__ import annotations

from uuid import uuid4

from al.funnel.questions import (
    Question,
    _GeneratedQuestionOut,
    question_for,
    verify_question,
)
from al.graph import SphereInfo, UnitInfo
from al.llm.base import ProbSource, YesNo


def test_verify_question_thresholds() -> None:
    q = Question(
        sphere_id=uuid4(),
        unit_id=uuid4(),
        stem="Коли почалась Хмельниччина?",
        options=["1648", "1654", "1709", "1917"],
        correct_index=0,
        quote="У 1648 році почалася війна.",
    )

    class _GoodDec:
        def yes_no(self, context, questions, *, model, meta):
            return [YesNo(p_yes=0.9 if i == 0 else 0.1, source=ProbSource.native) for i in range(4)]

    assert verify_question(q, q.quote, _GoodDec(), "gemini-decision-1") is True  # type: ignore[arg-type]

    class _LeakyDistractorDec:
        def yes_no(self, context, questions, *, model, meta):
            return [
                YesNo(p_yes=0.9 if i == 0 else (0.5 if i == 2 else 0.1), source=ProbSource.native)
                for i in range(4)
            ]

    assert verify_question(q, q.quote, _LeakyDistractorDec(), "gemini-decision-1") is False  # type: ignore[arg-type]


def test_question_for_retries_different_units_and_exhausts() -> None:
    u_ids = [uuid4(), uuid4(), uuid4()]
    units = [
        UnitInfo(
            id=uid,
            type="fact",
            text=f"Твердження {i}",
            quote=f"Цитата {i}",
            page_start=1,
            page_end=1,
            chunk_id=None,
        )
        for i, uid in enumerate(u_ids)
    ]
    sphere = SphereInfo(
        id=uuid4(),
        name="Сфера",
        description="Опис",
        book_order=0,
        doc_node_id=None,
        unit_count=3,
        words=100,
        units=units,
    )

    gen_calls: list[str] = []

    class _SeqGen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            idx = len(gen_calls)
            uid = str(u_ids[idx])
            gen_calls.append(uid)
            return _GeneratedQuestionOut(
                unit_id=uid,
                stem=f"Питання {idx}",
                options=["A", "B", "C", "D"],
                correct_index=0,
            )

    verify_calls = 0

    class _ThirdOkDec:
        def yes_no(self, context, questions, *, model, meta):
            nonlocal verify_calls
            verify_calls += 1
            if verify_calls < 3:
                return [YesNo(p_yes=0.5, source=ProbSource.native) for _ in range(4)]
            return [YesNo(p_yes=0.9 if i == 0 else 0.1, source=ProbSource.native) for i in range(4)]

    q = question_for(
        sphere,
        {},
        _SeqGen(),  # type: ignore[arg-type]
        _ThirdOkDec(),  # type: ignore[arg-type]
        gen_model="gemini-3.5-flash-lite",
        dec_model="gemini-decision-1",
        max_regenerations=2,
    )
    assert q is not None
    assert len(gen_calls) == 3
    assert len(set(gen_calls)) == 3

    # Якщо всі перевірки провалені -> None
    gen_calls.clear()

    class _AlwaysFailDec:
        def yes_no(self, context, questions, *, model, meta):
            return [YesNo(p_yes=0.4, source=ProbSource.native) for _ in range(4)]

    q_none = question_for(
        sphere,
        {},
        _SeqGen(),  # type: ignore[arg-type]
        _AlwaysFailDec(),  # type: ignore[arg-type]
        gen_model="gemini-3.5-flash-lite",
        dec_model="gemini-decision-1",
        max_regenerations=2,
    )
    assert q_none is None
