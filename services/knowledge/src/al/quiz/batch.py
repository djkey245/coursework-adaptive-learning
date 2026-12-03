"""Пакет питань тесту рівня за змістом книги: вибір розділів і генерація питань."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence

from pydantic import BaseModel, Field

from al.config import RunConfig
from al.llm.base import CallMeta, GenerativeClient
from al.prompts.registry import render as render_prompt
from al.quiz.sources import Section, step_config
from al.quotes import clean_text

# Менше за стільки валідних питань у спробі — повторюємо генерацію один раз.
MIN_VALID = 2
MAX_ATTEMPTS = 2
NO_HISTORY = "(ще немає)"


class QuizUnavailable(Exception):
    """Не вдалося скласти жодного придатного пакета питань."""


class HistoryItem(BaseModel):
    anchor: str
    stem: str
    correct: bool


class QuizQuestion(BaseModel):
    id: str
    anchor: str
    section: str
    stem: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    quote: str


class QuizSectionsOut(BaseModel):
    anchors: list[str]


class QuizItemOut(BaseModel):
    anchor: str
    stem: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    quote: str


class QuizGenerateOut(BaseModel):
    items: list[QuizItemOut]


def _parents(sections: Sequence[Section]) -> dict[str, Section | None]:
    """Батько кожного розділу: найближчий попередній розділ із меншим рівнем."""
    result: dict[str, Section | None] = {}
    stack: list[Section] = []
    for sec in sections:
        while stack and stack[-1].level >= sec.level:
            stack.pop()
        result[sec.anchor] = stack[-1] if stack else None
        stack.append(sec)
    return result


def _candidates(
    sections: Sequence[Section], used: set[str], min_chars: int
) -> list[tuple[Section, str]]:
    """Розділи-кандидати з текстом: листки, а коротку статтю замінює її батько."""
    parents = _parents(sections)
    texts: dict[str, str] = {}

    def text_of(sec: Section) -> str:
        if sec.anchor not in texts:
            texts[sec.anchor] = sec.text()
        return texts[sec.anchor]

    picked: list[tuple[Section, str]] = []
    seen: set[str] = set()
    for sec in sections:
        if not sec.is_leaf:
            continue
        chosen, body = sec, text_of(sec)
        if len(body.strip()) < min_chars:
            parent = parents.get(sec.anchor)
            if parent is None:
                continue
            chosen, body = parent, text_of(parent)
        if chosen.anchor in seen or not body.strip() or len(body.strip()) < min_chars:
            continue
        seen.add(chosen.anchor)
        picked.append((chosen, body))
    fresh = [c for c in picked if c[0].anchor not in used]
    # Усе вже було в тесті — краще повторити розділ, ніж зупинитися.
    return fresh or picked


def _history_text(history: Sequence[HistoryItem], paths: dict[str, str]) -> str:
    if not history:
        return NO_HISTORY
    return "\n".join(
        f"- {paths.get(h.anchor, h.stem)} — {'правильно' if h.correct else 'неправильно'}"
        for h in history
    )


def _pick_sections(
    cands: list[tuple[Section, str]],
    goal: str,
    purpose: str | None,
    history: Sequence[HistoryItem],
    size: int,
    paths: dict[str, str],
    gen: GenerativeClient,
    cfg: RunConfig,
) -> list[tuple[Section, str]]:
    step = step_config(cfg, "quiz_sections")
    prompt = render_prompt(
        step.prompt or "quiz_sections@v1",
        goal=goal,
        purpose=purpose or "не вказано",
        candidates="\n".join(f"{i}. {s.anchor} | {s.path}" for i, (s, _) in enumerate(cands, 1)),
        history=_history_text(history, paths),
        size=size,
    )
    out = gen.generate(
        prompt,
        QuizSectionsOut,
        model=step.model,
        meta=CallMeta(step="quiz_sections", role="quiz_section_picker", prompt=step.prompt),
        thinking=step.thinking,
    )
    by_anchor = {s.anchor: (s, t) for s, t in cands}
    # Модель іноді обрізає префікс `node:` і повертає голий UUID вузла.
    by_bare = {s.anchor.removeprefix("node:"): (s, t) for s, t in cands if s.anchor.startswith("node:")}
    chosen: list[tuple[Section, str]] = []
    for anchor in out.anchors:
        key = anchor.strip()
        item = by_anchor.get(key) or by_bare.get(key)
        if item is not None and item not in chosen:
            chosen.append(item)
    # Модель повернула менше, ніж треба, чи вигадала якорі — добираємо з решти за порядком книги.
    for item in cands:
        if len(chosen) >= size:
            break
        if item not in chosen:
            chosen.append(item)
    return chosen[:size]


def retry_note(attempt: int) -> str:
    """Позначка повторної спроби в промпті: інший промпт — інший ключ кешу викликів,
    інакше повтор отримав би з кешу ту саму відповідь, що й перша спроба."""
    return (
        f"\n\n(Спроба {attempt + 1}: попередні питання не пройшли перевірку цитат.)"
        if attempt
        else ""
    )


def _distinct_options(options: Sequence[str]) -> bool:
    """Чотири непорожні варіанти, різні після нормалізації (регістр, пробіли)."""
    keys = {" ".join(o.split()).casefold() for o in options}
    return len(options) == 4 and "" not in keys and len(keys) == 4


_ELLIPSIS = re.compile(r"\.{3}|…")
# Коротша частина цитати з пропуском («...») — кілька слів, що знайдуться будь-де, а не доказ.
MIN_PART_CHARS = 12


def _letters(text: str) -> str:
    """Лише літери й цифри без регістру: текст PDF має переноси, маркери списку (`\x81`),
    нерозривні пробіли й тире, яких модель у цитаті не відтворює."""
    return "".join(ch for ch in clean_text(text).casefold() if ch.isalnum())


def _contains(text: str, quote: str) -> bool:
    """Цитата є в тексті. Модель іноді скорочує цитату через «...» — тоді кожна змістовна
    частина має бути в тексті, у тому самому порядку."""
    parts = [_letters(p) for p in _ELLIPSIS.split(quote)]
    parts = [p for p in parts if p]
    if not parts or (len(parts) > 1 and any(len(p) < MIN_PART_CHARS for p in parts)):
        return False
    hay = _letters(text)
    pos = 0
    for part in parts:
        found = hay.find(part, pos)
        if found < 0:
            return False
        pos = found + len(part)
    return True


def _generate(
    chosen: list[tuple[Section, str]],
    goal: str,
    purpose: str | None,
    language: str,
    gen: GenerativeClient,
    cfg: RunConfig,
    attempt: int = 0,
) -> list[QuizQuestion]:
    """Одна спроба генерації; повертає лише питання з коректними якорем і цитатою."""
    step = step_config(cfg, "quiz_generate")
    limit = cfg.quiz.max_section_chars
    fragments = {s.anchor: (s, t[:limit]) for s, t in chosen}
    prompt = render_prompt(
        step.prompt or "quiz_generate@v1",
        goal=goal,
        purpose=purpose or "не вказано",
        language=language,
        fragments="\n\n".join(
            f"=== фрагмент {s.anchor} | {s.path} ===\n{t}\n=== кінець фрагмента ==="
            for s, t in fragments.values()
        ),
    ) + retry_note(attempt)
    out = gen.generate(
        prompt,
        QuizGenerateOut,
        model=step.model,
        meta=CallMeta(step="quiz_generate", role="quiz_question_writer", prompt=step.prompt),
        thinking=step.thinking,
    )
    # Модель часто повторює в `anchor` шлях розділу із заголовка фрагмента або обрізає `node:`.
    by_path = {" ".join(s.path.split()): s.anchor for s, _ in fragments.values()}
    by_bare = {
        s.anchor.removeprefix("node:"): s.anchor
        for s, _ in fragments.values()
        if s.anchor.startswith("node:")
    }
    result: list[QuizQuestion] = []
    seen: set[str] = set()
    for item in out.items:
        anchor = item.anchor.strip()
        if anchor not in fragments:
            anchor = by_bare.get(anchor) or by_path.get(" ".join(anchor.split()), anchor)
        frag = fragments.get(anchor)
        if frag is None or anchor in seen or not item.stem.strip():
            continue
        if not _contains(frag[1], item.quote):
            continue
        if not _distinct_options(item.options):
            continue
        seen.add(anchor)
        result.append(
            QuizQuestion(
                id=str(uuid.uuid4()),
                anchor=anchor,
                section=frag[0].path,
                stem=item.stem.strip(),
                options=[o.strip() for o in item.options],
                correct_index=item.correct_index,
                quote=item.quote.strip(),
            )
        )
    return result


def make_batch(
    sections: Sequence[Section],
    goal: str,
    purpose: str | None,
    history: Sequence[HistoryItem],
    size: int,
    gen: GenerativeClient,
    cfg: RunConfig,
    *,
    language: str = "uk",
) -> list[QuizQuestion]:
    """Пакет із до `size` питань; `QuizUnavailable`, якщо розділів чи валідних питань замало.

    Текст розділів читається тут (`Section.text()`), тож сесія БД джерела має бути відкрита.
    `history` уже нормалізована (`toc:` → `node:`, якщо дерево готове).
    """
    used = {h.anchor for h in history}
    cands = _candidates(sections, used, cfg.quiz.min_section_chars)
    if not cands:
        raise QuizUnavailable("У змісті книги немає розділів із достатнім текстом.")
    paths = {s.anchor: s.path for s in sections}
    chosen = _pick_sections(cands, goal, purpose, history, size, paths, gen, cfg)
    need = min(MIN_VALID, len(chosen))
    for attempt in range(MAX_ATTEMPTS):
        questions = _generate(chosen, goal, purpose, language, gen, cfg, attempt)
        if len(questions) >= need:
            return questions
    raise QuizUnavailable("Не вдалося скласти питання за розділами книги.")
