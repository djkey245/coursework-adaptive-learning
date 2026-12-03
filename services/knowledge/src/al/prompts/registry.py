"""Завантаження та рендеринг версіонованих промптів (<name>.v<N>.md)."""

from __future__ import annotations

import re
from pathlib import Path
from string import Template

PROMPTS_DIR = Path(__file__).resolve().parent
_REF_RE = re.compile(r"^(?P<name>[a-zA-Z0-9_]+)@v(?P<version>[0-9]+)$")


def resolve_prompt_path(ref: str) -> Path:
    """Розбирає посилання вигляду 'name@v1' у шлях до файлу промпту."""
    match = _REF_RE.match(ref)
    if not match:
        raise KeyError(f"Невідомий або некоректний формат промпту: {ref!r}")
    name = match.group("name")
    version = match.group("version")
    path = PROMPTS_DIR / f"{name}.v{version}.md"
    if not path.is_file():
        raise KeyError(f"Файл промпту не знайдено: {ref!r} ({path})")
    return path


def render(ref: str, **vars: object) -> str:
    """Рендерить версіонований промпт через string.Template."""
    path = resolve_prompt_path(ref)
    template_text = path.read_text(encoding="utf-8")
    return Template(template_text).substitute(**vars)
