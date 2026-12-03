"""Типові відповіді фейкового генератора для dry-run: мінімальні, але валідні й «заземлені».

Цитати й поверхні — дослівні підрядки тексту, що є в промпті, тож кроки перевірки
(`find_quote`, `collect_mentions`) приймають відповіді. Обраний за схемою обробник діє лише
тоді, коли для ролі не передано власний (тести завжди мають пріоритет).
"""

from __future__ import annotations

import re

from pydantic import BaseModel

# Фрагмент у промпті extract: «[c3 | стор. 4-5]\nтекст».
_CHUNK = re.compile(r"\[(c\d+) \| стор\. ([^\]]*)\]\n(.*?)(?=\n\n\[c\d+ \| стор\.|\Z)", re.S)
_WORD = re.compile(r"\S+")
_LETTERS = re.compile(r"[^\W\d_]{5,}")
CHUNKS_PER_SPHERE = 1
QUOTE_WORDS = 6


def _head(text: str, words: int = QUOTE_WORDS) -> str:
    """Перші слова тексту дослівно (з оригінальними пробілами між ними)."""
    found = list(_WORD.finditer(text))[:words]
    return text[found[0].start() : found[-1].end()] if found else ""


def fake_extract(prompt: str) -> BaseModel:
    """По одному ОЗ на фрагмент; кожні `CHUNKS_PER_SPHERE` фрагментів — одна сфера."""
    from al.steps.extract import ExtractOut, SphereOut, UnitOut

    blocks = [(label, pages, _head(text)) for label, pages, text in _CHUNK.findall(prompt)]
    blocks = [b for b in blocks if len(b[2].split()) >= 3]
    spheres = []
    for i in range(0, len(blocks), CHUNKS_PER_SPHERE):
        group = blocks[i : i + CHUNKS_PER_SPHERE]
        # Сторінки в назві: однакові назви normalize зливає без моделі.
        spheres.append(
            SphereOut(
                name=f"Тема: {_head(group[0][2], 3)} (стор. {group[0][1]})",
                description=f"Фейкова сфера для фрагментів {group[0][0]}–{group[-1][0]}.",
                units=[
                    UnitOut(type="fact", text=quote, ev=[label], quote_start=quote)
                    for label, _pages, quote in group
                ],
            )
        )
    return ExtractOut(spheres=spheres)


def fake_mentions(prompt: str) -> BaseModel:
    """Одна згадка на ОЗ — перше слово з 5+ літер із тексту ОЗ (частина перед « — »)."""
    from al.relations.entities import Mention, MentionsOut, UnitMentions

    units = []
    for n, line in enumerate(re.findall(r"^\d+\. (.*)$", prompt, flags=re.M), start=1):
        word = _LETTERS.search(line.split(" — ")[0])
        mentions = (
            [Mention(surface=word.group(), name=word.group(), kind="concept")] if word else []
        )
        units.append(UnitMentions(unit=n, mentions=mentions))
    return MentionsOut(units=units)


def fake_edge_candidates(prompt: str) -> BaseModel:
    """Без LLM-кандидатів: ребра дають детерміновані джерела (ембединги, попередні в розділі)."""
    from al.steps.edges import EdgeCandidatesOut

    return EdgeCandidatesOut(items=[])


def fake_edge_candidates_batch(prompt: str) -> BaseModel:
    from al.steps.edges import BatchedEdgeCandidatesOut

    return BatchedEdgeCandidatesOut(targets=[])


_UNIT_ID = re.compile(r"unit_id: ([0-9a-f-]{36})")


def fake_funnel_question(prompt: str) -> BaseModel:
    """Питання за першою ОЗ зі списку; правильна відповідь — завжди варіант 0."""
    from al.funnel.questions import _GeneratedQuestionOut

    match = _UNIT_ID.search(prompt)
    if match is None:
        raise ValueError("У промпті питання немає unit_id")
    return _GeneratedQuestionOut(
        unit_id=match.group(1),
        stem="Яке твердження підтверджує фрагмент книги?",
        options=[
            "Підтверджене фрагментом",
            "Хибний варіант А",
            "Хибний варіант Б",
            "Хибний варіант В",
        ],
        correct_index=0,
    )


_QUIZ_CANDIDATE = re.compile(r"^\d+\. (\S+) \| ", re.M)
_QUIZ_SIZE = re.compile(r"Поверни рівно (\d+) якор")
_QUIZ_FRAGMENT = re.compile(
    r"=== фрагмент (\S+) \| [^\n]*===\n(.*?)\n=== кінець фрагмента ===", re.S
)


def fake_quiz_sections(prompt: str) -> BaseModel:
    """Перші `size` якорів із переліку кандидатів у промпті."""
    from al.quiz.batch import QuizSectionsOut

    size = _QUIZ_SIZE.search(prompt)
    anchors = _QUIZ_CANDIDATE.findall(prompt)
    return QuizSectionsOut(anchors=anchors[: int(size.group(1)) if size else len(anchors)])


def fake_quiz_generate(prompt: str) -> BaseModel:
    """Питання на кожен фрагмент: цитата — перші слова фрагмента, правильний варіант — 0."""
    from al.quiz.batch import QuizGenerateOut, QuizItemOut

    items = [
        QuizItemOut(
            anchor=anchor,
            stem="Яке твердження підтверджує фрагмент книги?",
            options=[
                "Підтверджене фрагментом",
                "Хибний варіант А",
                "Хибний варіант Б",
                "Хибний варіант В",
            ],
            correct_index=0,
            quote=_head(text),
        )
        for anchor, text in _QUIZ_FRAGMENT.findall(prompt)
    ]
    return QuizGenerateOut(items=items)


_TOPIC_SIZE = re.compile(r"Склади рівно (\d+) закрит")


def fake_topic_quiz(prompt: str) -> BaseModel:
    """`size` питань за фрагментами по колу: цитата — перші слова фрагмента, правильний — 0."""
    from al.quiz.topic import TopicQuizItem, TopicQuizOut

    size = _TOPIC_SIZE.search(prompt)
    fragments = _QUIZ_FRAGMENT.findall(prompt)
    n = int(size.group(1)) if size else 5
    items = [
        TopicQuizItem(
            stem=f"Питання {i + 1}: що підтверджує фрагмент книги?",
            options=[
                "Підтверджене фрагментом",
                "Хибний варіант А",
                "Хибний варіант Б",
                "Хибний варіант В",
            ],
            correct_index=0,
            quote=_head(fragments[i % len(fragments)][1]),
        )
        for i in range(n if fragments else 0)
    ]
    return TopicQuizOut(items=items)
