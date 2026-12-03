"""Fallback DecisionClient через structured output генеративної моделі."""

from __future__ import annotations

from pydantic import BaseModel, Field

from al.llm.base import (
    CallMeta,
    Choice,
    GenerativeClient,
    ProbSource,
    Score,
    TooManyOptions,
    YesNo,
)

MAX_CHOICE_OPTIONS = 255


class _YesNoBatchOut(BaseModel):
    probs: list[float] = Field(
        description="Ймовірності відповіді 'так' (від 0.0 до 1.0) у порядку запитань"
    )


class _ChoiceOut(BaseModel):
    probs: list[float] = Field(description="Ймовірності кожного варіанта")
    chosen_index: int | None = Field(
        default=None, description="Індекс обраного варіанта або null, якщо жоден не підходить"
    )


class _ScoreBatchOut(BaseModel):
    scores: list[float] = Field(description="Оцінки від 0.0 до 1.0 у порядку запитань")


class SelfReportedDecision:
    """Fallback-реалізація DecisionClient поверх GenerativeClient (source=self_reported)."""

    def __init__(
        self,
        gen: GenerativeClient,
        default_model: str | None = None,
        thinking: str | int | None = None,
    ) -> None:
        self._gen = gen
        self._default_model = default_model
        # Рівень міркування генеративної моделі; None — типовий для моделі (у Gemini 3
        # це динамічне міркування, тобто зайві вихідні токени для простих так/ні).
        self._thinking = thinking

    def _model(self, model: str) -> str:
        return self._default_model or model

    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> list[YesNo]:
        if not questions:
            return []
        numbered = "\n".join(f"{i}. {q}" for i, q in enumerate(questions))
        prompt = (
            "На основі наведеного контексту оціни ймовірність відповіді 'так' (0.0..1.0) "
            "для кожного запитання у строгому порядку.\n\n"
            f"Контекст:\n{context}\n\nЗапитання:\n{numbered}"
        )
        out = self._gen.generate(
            prompt, _YesNoBatchOut, model=self._model(model), meta=meta, thinking=self._thinking
        )
        probs = out.probs[: len(questions)]
        if len(probs) < len(questions):
            probs.extend([0.5] * (len(questions) - len(probs)))
        return [
            YesNo(
                p_yes=min(1.0, max(0.0, float(p))),
                source=ProbSource.self_reported,
            )
            for p in probs
        ]

    def choice(
        self,
        context: str,
        question: str,
        options: list[str],
        *,
        model: str,
        meta: CallMeta,
        allow_none: bool = True,
    ) -> Choice:
        if len(options) + (1 if allow_none else 0) > MAX_CHOICE_OPTIONS:
            raise TooManyOptions("Кількість варіантів перевищує ліміт 255")
        opts_text = "\n".join(f"{i}: {opt}" for i, opt in enumerate(options))
        none_hint = " Якщо жоден не підходить, поверни chosen_index = null." if allow_none else ""
        prompt = (
            f"Питання: {question}{none_hint}\n"
            "Оціни ймовірність кожного варіанта (список probs тієї самої довжини).\n\n"
            f"Контекст:\n{context}\n\nВаріанти:\n{opts_text}"
        )
        out = self._gen.generate(
            prompt, _ChoiceOut, model=self._model(model), meta=meta, thinking=self._thinking
        )
        probs = [max(0.0, float(p)) for p in out.probs[: len(options)]]
        if len(probs) < len(options):
            probs.extend([0.0] * (len(options) - len(probs)))
        total = sum(probs)
        if total > 0:
            probs = [p / total for p in probs]
        idx = out.chosen_index
        if idx is not None and (idx < 0 or idx >= len(options)):
            idx = None
        return Choice(index=idx, probs=probs, source=ProbSource.self_reported)

    def score(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> list[Score]:
        if not questions:
            return []
        numbered = "\n".join(f"{i}. {q}" for i, q in enumerate(questions))
        prompt = (
            "На основі контексту оціни кожне запитання за шкалою від 0.0 до 1.0 "
            "у строгому порядку.\n\n"
            f"Контекст:\n{context}\n\nЗапитання:\n{numbered}"
        )
        out = self._gen.generate(
            prompt, _ScoreBatchOut, model=self._model(model), meta=meta, thinking=self._thinking
        )
        scores = out.scores[: len(questions)]
        if len(scores) < len(questions):
            scores.extend([0.0] * (len(questions) - len(scores)))
        return [
            Score(
                value=min(1.0, max(0.0, float(s))),
                source=ProbSource.self_reported,
            )
            for s in scores
        ]
