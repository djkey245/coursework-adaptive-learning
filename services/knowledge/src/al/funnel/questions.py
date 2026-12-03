"""Генерація, верифікація й оцінювання закритих тестових питань воронки."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from pydantic import BaseModel, Field

from al.graph import SphereInfo
from al.llm.base import CallMeta, DecisionClient, GenerativeClient
from al.prompts.registry import render as render_prompt


class _GeneratedQuestionOut(BaseModel):
    unit_id: str
    stem: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)


class Question(BaseModel):
    sphere_id: UUID
    unit_id: UUID
    stem: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    quote: str
    chunk_id: UUID | None = None


def generate_question(
    sphere: SphereInfo,
    gen: GenerativeClient,
    model: str,
    exclude_units: set[UUID] | None = None,
    *,
    prompt_ref: str | None = "funnel_generate@v1",
    thinking: str | int | None = None,
) -> Question:
    """Генерує закрите питання на 4 варіанти за однією з доступних ОЗ сфери."""
    excluded = exclude_units or set()
    eligible = [u for u in sphere.units if u.id not in excluded]
    if not eligible:
        raise ValueError(f"У сфері {sphere.name} немає доступних ОЗ для питання")

    units_by_id = {u.id: u for u in eligible}
    units_text = "\n".join(
        f"- unit_id: {u.id} | [{u.type}] {u.text} | Цитата: «{u.quote}»" for u in eligible
    )
    prompt_text = render_prompt(
        prompt_ref or "funnel_generate@v1",
        sphere_name=sphere.name,
        units=units_text,
    )
    out = gen.generate(
        prompt_text,
        _GeneratedQuestionOut,
        model=model,
        meta=CallMeta(
            step="funnel_generate",
            role="funnel_question_writer",
            prompt=prompt_ref,
        ),
        thinking=thinking,
    )
    uid = UUID(str(out.unit_id))
    if uid not in units_by_id:
        raise ValueError(f"Модель повернула сторонній unit_id: {out.unit_id}")
    unit = units_by_id[uid]
    return Question(
        sphere_id=sphere.id,
        unit_id=uid,
        stem=out.stem.strip(),
        options=[o.strip() for o in out.options],
        correct_index=out.correct_index,
        quote=unit.quote,
        chunk_id=unit.chunk_id,
    )


def verify_question(
    q: Question,
    chunk_text: str,
    dec: DecisionClient,
    model: str,
    *,
    prompt_ref: str | None = "funnel_verify@v1",
) -> bool:
    """Перевіряє через yes/no, що правильний варіант підтверджений (p>=0.7), а дистрактори ні (p<=0.3)."""
    context = f"Цитата з книги: «{q.quote}»\n\nФрагмент тексту:\n{chunk_text}\n\nПитання: {q.stem}"
    questions = [
        f"Чи підтверджує наведений фрагмент, що відповідь «{opt}» є правильною?"
        for opt in q.options
    ]
    answers = dec.yes_no(
        context,
        questions,
        model=model,
        meta=CallMeta(step="funnel_verify", role="funnel_verifier", prompt=prompt_ref),
    )
    if len(answers) != 4:
        return False
    for idx, ans in enumerate(answers):
        if idx == q.correct_index:
            if ans.p_yes < 0.7:
                return False
        else:
            if ans.p_yes > 0.3:
                return False
    return True


def question_for(
    sphere: SphereInfo,
    chunk_texts: Mapping[UUID, str],
    gen: GenerativeClient,
    dec: DecisionClient,
    *,
    gen_model: str,
    dec_model: str,
    max_regenerations: int = 2,
    gen_prompt: str | None = "funnel_generate@v1",
    verify_prompt: str | None = "funnel_verify@v1",
    thinking: str | int | None = None,
) -> Question | None:
    """Пробує до max_regenerations + 1 разів згенерувати й перевірити питання по різних ОЗ."""
    excluded: set[UUID] = set()
    for _attempt in range(max_regenerations + 1):
        try:
            q = generate_question(
                sphere,
                gen,
                gen_model,
                exclude_units=excluded,
                prompt_ref=gen_prompt,
                thinking=thinking,
            )
        except ValueError:
            return None

        text_for_check = chunk_texts.get(q.chunk_id, q.quote) if q.chunk_id else q.quote
        if verify_question(q, text_for_check, dec, dec_model, prompt_ref=verify_prompt):
            return q
        excluded.add(q.unit_id)
    return None


def grade(q: Question, choice: int) -> bool:
    """Детерміновано оцінює відповідь учня (індекс 0..3)."""
    return choice == q.correct_index
