"""Чанкінг тексту в межах листів дерева документа."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ChunkSpan:
    char_start: int
    char_end: int


def _split_long_paragraph(
    para_text: str, base_offset: int, max_words: int
) -> list[tuple[int, int, int]]:
    """Ріже занадто довгий абзац по реченнях (або по словах, якщо речення довше за max_words)."""
    sentences = list(re.finditer(r"[^.!?]+(?:[.!?]+|\Z)\s*", para_text))
    if not sentences:
        return [(base_offset, base_offset + len(para_text), len(para_text.split()))]

    pieces: list[tuple[int, int, int]] = []
    for m in sentences:
        s_text = m.group(0)
        s_words = len(s_text.split())
        if s_words == 0:
            continue
        if s_words <= max_words:
            pieces.append((base_offset + m.start(), base_offset + m.end(), s_words))
        else:
            # Аварійне розбиття наддовгого речення без розділових знаків по межах слів
            word_matches = list(re.finditer(r"\S+\s*", s_text))
            for i in range(0, len(word_matches), max_words):
                grp = word_matches[i : i + max_words]
                pieces.append(
                    (
                        base_offset + m.start() + grp[0].start(),
                        base_offset + m.start() + grp[-1].end(),
                        len(grp),
                    )
                )
    return pieces


def chunk_leaf(text: str, *, target_words: int = 350) -> list[ChunkSpan]:
    """Нарізає текст листа на чанки без розриву абзаців, доки абзац <= 2 * target_words."""
    if not text or not text.strip():
        return []

    max_para_words = 2 * target_words
    para_matches = list(re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", text))
    units: list[tuple[int, int, int]] = []

    for m in para_matches:
        para_str = m.group(0)
        w_count = len(para_str.split())
        if w_count <= max_para_words:
            units.append((m.start(), m.end(), w_count))
        else:
            units.extend(_split_long_paragraph(para_str, m.start(), max_para_words))

    if not units:
        return []

    chunks: list[ChunkSpan] = []
    cur_start = units[0][0]
    cur_end = units[0][1]
    cur_words = 0

    for u_start, u_end, u_words in units:
        if cur_words > 0 and cur_words + u_words > target_words:
            # Якщо це в межах одного абзацу / нормальних абзаців — закриваємо попередній чанк.
            chunks.append(ChunkSpan(char_start=cur_start, char_end=cur_end))
            cur_start = u_start
            cur_end = u_end
            cur_words = u_words
        else:
            if cur_words == 0:
                cur_start = u_start
            cur_end = u_end
            cur_words += u_words

    if cur_words > 0:
        chunks.append(ChunkSpan(char_start=cur_start, char_end=cur_end))

    return chunks
