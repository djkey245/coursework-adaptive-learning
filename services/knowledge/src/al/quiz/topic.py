"""Короткий квіз за однією темою (сферою) готового графа: перевірити себе й побачити висновок.

На відміну від тесту рівня, тут не обирають розділи: контекст — сторінки книги, на яких лежать
ідеї теми (для старих запусків без сторінок — фрагменти `chunks` і цитати ідей). Модель часто дає
менше валідних питань, ніж просили, тож їх добирають до потрібної кількості. Квіз нічого не змінює
в роадмапі; рішення («я це вже знаю») ухвалює учень.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig
from al.db.models import Chunk, Page
from al.graph import SphereInfo, load_graph
from al.llm.base import CallMeta, GenerativeClient
from al.prompts.registry import render as render_prompt
from al.quiz.batch import QuizUnavailable, _contains, _distinct_options, retry_note
from al.quiz.sources import step_config

MAX_ATTEMPTS = 3
# Контекст теми — сторінки книги, на яких лежать її ідеї: 3–6 сторінок, у межах ліміту символів.
MAX_PAGES = 6
MAX_FRAGMENT_CHARS = 16000


class TopicQuizItem(BaseModel):
    stem: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    quote: str


class TopicQuizOut(BaseModel):
    items: list[TopicQuizItem]


class TopicQuestion(BaseModel):
    id: str
    stem: str
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    quote: str
    page_start: int
    page_end: int


@dataclass(frozen=True)
class _Fragment:
    key: str
    text: str
    page_start: int
    page_end: int


class SphereNotFound(Exception):
    """Сфери немає в живому графі запуску."""


def _page_fragments(session: Session, run_id: UUID, sphere: SphereInfo) -> list[_Fragment]:
    """Сторінки книги, на яких лежать ідеї теми: найщільніші до `MAX_PAGES`, за порядком книги."""
    weight: dict[int, int] = {}
    for u in sphere.units:
        # Сторінки ідеї без фрагмента книги — заглушка (`1`), а не місце в книзі.
        if u.chunk_id is None or u.page_start < 1 or u.page_end < u.page_start:
            continue
        for n in range(u.page_start, u.page_end + 1):
            weight[n] = weight.get(n, 0) + 1
    if not weight:
        return []
    picked = sorted(sorted(weight, key=lambda n: (-weight[n], n))[:MAX_PAGES])
    texts = dict(
        session.execute(
            select(Page.page_no, Page.text).where(Page.run_id == run_id, Page.page_no.in_(picked))
        ).all()
    )
    out: list[_Fragment] = []
    total = 0
    for n in picked:
        text = (texts.get(n) or "").strip()[: max(0, MAX_FRAGMENT_CHARS - total)]
        if not text:
            continue
        out.append(_Fragment(f"f{len(out) + 1}", text, n, n))
        total += len(text)
    return out


def _unit_fragments(session: Session, sphere: SphereInfo) -> list[_Fragment]:
    """Запасне джерело без сторінок: фрагменти книги (`chunks`) ідей і їхні цитати."""
    chunk_ids = list(dict.fromkeys(u.chunk_id for u in sphere.units if u.chunk_id is not None))
    chunks = {c.id: c for c in session.scalars(select(Chunk).where(Chunk.id.in_(chunk_ids))).all()}
    out: list[_Fragment] = []
    total = 0
    for cid in chunk_ids:
        c = chunks.get(cid)
        if c is None or not c.text.strip():
            continue
        text = c.text[: max(0, MAX_FRAGMENT_CHARS - total)]
        if not text.strip():
            break
        out.append(_Fragment(f"f{len(out) + 1}", text, c.page_start, c.page_end))
        total += len(text)
    for u in sphere.units:
        if u.chunk_id is None and u.quote.strip():
            out.append(_Fragment(f"f{len(out) + 1}", u.quote, u.page_start, u.page_end))
    return out


def _fragments(session: Session, run_id: UUID, sphere: SphereInfo) -> list[_Fragment]:
    return _page_fragments(session, run_id, sphere) or _unit_fragments(session, sphere)


def _have_note(stems: list[str], rejected: list[str]) -> str:
    """Що вже було: складені питання модель не повторює, а відкинуті (цитата не знайшлась у
    тексті) не пропонує знову. Промпт стає іншим — кеш викликів не поверне ту саму відповідь."""
    note = ""
    if stems:
        note += "\n\nУже є питання (не повторюй їх, склади інші):\n" + "\n".join(
            f"- {x}" for x in stems
        )
    if rejected:
        note += (
            "\n\nЦі питання відкинуто: їхньої цитати немає у фрагментах дослівно. Не пропонуй"
            " їх знову; цитуй одним шматком без пропусків і «...»:\n"
            + "\n".join(f"- {x}" for x in rejected)
        )
    return note


@dataclass
class _Outcome:
    accepted: list[TopicQuestion]
    rejected: list[str]


def _attempt(
    sphere: SphereInfo,
    fragments: list[_Fragment],
    size: int,
    language: str,
    gen: GenerativeClient,
    cfg: RunConfig,
    attempt: int = 0,
    have: list[str] | None = None,
    rejected: list[str] | None = None,
) -> _Outcome:
    step = step_config(cfg, "topic_quiz")
    prompt = render_prompt(
        step.prompt or "topic_quiz@v1",
        topic=sphere.name,
        description=sphere.description or "—",
        language=language,
        size=size,
        ideas="\n".join(f"- {u.text}" for u in sphere.units) or "—",
        fragments="\n\n".join(
            f"=== фрагмент {f.key} | с. {f.page_start} ===\n{f.text}\n=== кінець фрагмента ==="
            for f in fragments
        ),
    ) + (_have_note(have or [], rejected or []) or retry_note(attempt))
    out = gen.generate(
        prompt,
        TopicQuizOut,
        model=step.model,
        meta=CallMeta(step="topic_quiz", role="topic_quiz_writer", prompt=step.prompt),
        thinking=step.thinking,
    )
    result: list[TopicQuestion] = []
    dropped: list[str] = []
    stems: set[str] = set()
    for item in out.items:
        stem = " ".join(item.stem.split())
        if not stem or stem.casefold() in stems or not _distinct_options(item.options):
            continue
        source = next((f for f in fragments if _contains(f.text, item.quote)), None)
        if source is None:
            dropped.append(stem)
            continue
        stems.add(stem.casefold())
        result.append(
            TopicQuestion(
                id=str(uuid.uuid4()),
                stem=stem,
                options=[o.strip() for o in item.options],
                correct_index=item.correct_index,
                quote=item.quote.strip(),
                page_start=source.page_start,
                page_end=source.page_end,
            )
        )
    return _Outcome(result[:size], dropped)


def make_topic_quiz(
    session: Session,
    run_id: UUID,
    sphere_id: UUID,
    size: int,
    gen: GenerativeClient,
    cfg: RunConfig,
    *,
    language: str = "uk",
) -> list[TopicQuestion]:
    """До `size` питань за темою; `SphereNotFound` або `QuizUnavailable`, якщо скласти не вдалося."""
    sphere = load_graph(session, run_id).spheres.get(sphere_id)
    if sphere is None:
        raise SphereNotFound(str(sphere_id))
    fragments = _fragments(session, run_id, sphere)
    if not fragments:
        raise QuizUnavailable("Тема не має фрагментів книги для питань.")
    # Модель часто дає менше валідних питань, ніж просили: добираємо до `size` новими спробами.
    best: list[TopicQuestion] = []
    rejected: list[str] = []
    for attempt in range(MAX_ATTEMPTS):
        stems = [q.stem for q in best]
        out = _attempt(
            sphere,
            fragments,
            size - len(best),
            language,
            gen,
            cfg,
            attempt,
            have=stems,
            rejected=rejected,
        )
        seen = {x.casefold() for x in stems}
        for q in out.accepted:
            if q.stem.casefold() not in seen and len(best) < size:
                seen.add(q.stem.casefold())
                best.append(q)
        rejected += [x for x in out.rejected if x not in rejected]
        if len(best) >= size:
            break
    if not best:
        raise QuizUnavailable("Не вдалося скласти питання за темою.")
    return best
