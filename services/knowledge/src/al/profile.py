"""Автовизначення профілю конфігурації книги (один decision-виклик yes_no)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from al.config import default_config_path
from al.ingest.model import RawDocument
from al.llm.base import CallMeta, DecisionClient

_CONFIGS = default_config_path().parent

PROFILES: dict[str, Path] = {
    "default": _CONFIGS / "default.yaml",
    "humanities": _CONFIGS / "humanities.yaml",
}

# Не частина YAML-конфігу запуску (RunConfig.steps — закритий набір кроків конвеєра).
PROFILE_MODEL = "gemini-decision-1"
PROFILE_PROMPT = "profile_detect@v1"

QUESTION = (
    "Чи це наративна гуманітарна книга (історія чи подібне), де порядок тем задає "
    "хронологія або виклад автора, а не технічна чи навчальна книга з передумовами між темами?"
)

_MAX_HEADINGS = 60
_MAX_HEADING_LEN = 80
_HEADING_RE = re.compile(r"^(розділ|частина|глава|chapter|part)\b|^\d+(\.\d+)*[.)]?\s+\S", re.I)


class ProfileChoice(BaseModel):
    value: Literal["default", "humanities"]
    source: Literal["auto", "explicit"]
    p_humanities: float | None = None


def _heading_like_lines(doc: RawDocument) -> list[str]:
    found: list[str] = []
    for page in doc.pages:
        for raw in page.text.splitlines():
            line = raw.strip()
            if not line or len(line) > _MAX_HEADING_LEN:
                continue
            if _HEADING_RE.match(line) or (line.isupper() and len(line) > 3):
                found.append(line)
                if len(found) >= _MAX_HEADINGS:
                    return found
    return found


def profile_context(doc: RawDocument, max_words: int = 2000) -> str:
    """Назва, до 60 заголовків і перші `max_words` слів тексту книги."""
    headings = [e.title for e in doc.toc[:_MAX_HEADINGS]] or _heading_like_lines(doc)
    words: list[str] = []
    for page in doc.pages:
        words.extend(page.text.split())
        if len(words) >= max_words:
            break
    parts = [f"Назва: {doc.title}"]
    if headings:
        parts.append("Заголовки:\n" + "\n".join(f"- {h}" for h in headings))
    parts.append("Початок тексту:\n" + " ".join(words[:max_words]))
    return "\n\n".join(parts)


def detect_profile(
    doc: RawDocument,
    dec: DecisionClient,
    *,
    model: str,
    prompt_ref: str,
    threshold: float = 0.5,
) -> ProfileChoice:
    """Один виклик dec.yes_no: гуманітарна наративна книга чи ні."""
    meta = CallMeta(step="profile_detect", role="profile_detector", prompt=prompt_ref)
    answer = dec.yes_no(profile_context(doc), [QUESTION], model=model, meta=meta)[0]
    p = float(answer.p_yes)
    return ProfileChoice(
        value="humanities" if p >= threshold else "default",
        source="auto",
        p_humanities=p,
    )
