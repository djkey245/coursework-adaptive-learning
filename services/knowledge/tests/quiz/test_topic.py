"""Квіз за темою добирає питання до потрібної кількості."""

from __future__ import annotations

import re

from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.config import load_config
from al.quiz.topic import TopicQuizItem, TopicQuizOut, make_topic_quiz
from api.test_book import make_mini

from .test_batch import _Gen

FRAGMENT = re.compile(r"=== фрагмент (\S+) \| [^\n]*===\n(.*?)\n=== кінець фрагмента ===", re.S)


def test_tops_up_to_size_without_repeats(clean_db: Engine) -> None:
    """Модель щоразу дає 2 валідні питання: квіз добирає до 5 і не повторює вже складені."""
    m = make_mini(clean_db)
    prompts: list[str] = []

    def write(prompt: str) -> BaseModel:
        prompts.append(prompt)
        quote = FRAGMENT.findall(prompt)[0][1][:20]
        base = len(prompts) * 10
        return TopicQuizOut(
            items=[
                TopicQuizItem(
                    stem=f"Питання {base + i}?",
                    options=["а", "б", "в", "г"],
                    correct_index=0,
                    quote=quote,
                )
                for i in range(2)
            ]
        )

    gen = _Gen({"topic_quiz_writer": write})
    with Session(clean_db) as s:
        qs = make_topic_quiz(s, m.run_id, m.a, 5, gen, load_config())  # type: ignore[arg-type]
    assert [q.stem for q in qs] == [
        "Питання 10?",
        "Питання 11?",
        "Питання 20?",
        "Питання 21?",
        "Питання 30?",
    ]
    assert len(prompts) == 3
    assert "Уже є питання" not in prompts[0]
    assert "- Питання 10?" in prompts[1] and "- Питання 21?" in prompts[2]


def test_rejected_questions_are_named_in_retry_prompt(clean_db: Engine) -> None:
    """Питання з цитатою, якої немає в тексті, модель не повинна пропонувати знову."""
    m = make_mini(clean_db)
    prompts: list[str] = []

    def write(prompt: str) -> BaseModel:
        prompts.append(prompt)
        quote = FRAGMENT.findall(prompt)[0][1][:20]
        return TopicQuizOut(
            items=[
                TopicQuizItem(
                    stem="Погане питання?",
                    options=["а", "б", "в", "г"],
                    correct_index=0,
                    quote="цієї цитати немає в жодному фрагменті книги",
                ),
                TopicQuizItem(
                    stem=f"Добре питання {len(prompts)}?",
                    options=["а", "б", "в", "г"],
                    correct_index=0,
                    quote=quote,
                ),
            ]
        )

    gen = _Gen({"topic_quiz_writer": write})
    with Session(clean_db) as s:
        qs = make_topic_quiz(s, m.run_id, m.a, 3, gen, load_config())  # type: ignore[arg-type]
    assert [q.stem for q in qs] == ["Добре питання 1?", "Добре питання 2?", "Добре питання 3?"]
    assert "відкинуто" not in prompts[0]
    assert "Ці питання відкинуто" in prompts[1] and "- Погане питання?" in prompts[1]
    # Відкинуте не дублюється в переліку, хоч модель повторила його.
    assert prompts[2].count("- Погане питання?") == 1
