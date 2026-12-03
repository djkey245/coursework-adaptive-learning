"""Вікна екстракції за деревом книги (експеримент 09, частина Б).

Розділ іде в модель цілком, якщо займає не більше `max_pages` сторінок. Більший
розділ розкладається на підрозділи (рекурсивно), а вступний текст розділу до першого
підрозділу стає окремим вікном. Сусідні малі вікна одного батька об'єднуються, поки
разом не перевищують `max_pages`, щоб пункти на пів сторінки не йшли окремими викликами.
Межі вікон — логічні, а не «кожні N символів».
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol


class NodeLike(Protocol):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    level: int
    page_start: int
    page_end: int


class ChunkLike(Protocol):
    ordinal: int
    page_start: int
    page_end: int


@dataclass
class Window:
    # Вузол, до якого прив'язуються сфери вікна: сам розділ або спільний батько
    # об'єднаних підрозділів.
    anchor: NodeLike
    chunks: list[ChunkLike] = field(default_factory=list)
    # Вікно покриває цілий вузол (або вступ батька). Шматки розкладеного підрозділу
    # не змішуються з сусідніми підрозділами — межа параграфа зберігається.
    whole: bool = True

    @property
    def pages(self) -> int:
        if not self.chunks:
            return 0
        return max(c.page_end for c in self.chunks) - min(c.page_start for c in self.chunks) + 1


def _pages(node: NodeLike) -> int:
    return node.page_end - node.page_start + 1


def plan_windows(
    roots: list[NodeLike],
    children_by_parent: dict[uuid.UUID | None, list[NodeLike]],
    chunks_by_node: dict[uuid.UUID, list[ChunkLike]],
    *,
    max_pages: int,
    merge: bool = True,
) -> list[Window]:
    """Вікна для вузлів `roots` у порядку книги; кожен чанк потрапляє рівно в одне вікно."""

    def subtree_chunks(node: NodeLike) -> list[ChunkLike]:
        out = list(chunks_by_node.get(node.id, []))
        for ch in children_by_parent.get(node.id, []):
            out.extend(subtree_chunks(ch))
        return out

    def visit(node: NodeLike) -> list[Window]:
        kids = children_by_parent.get(node.id, [])
        if _pages(node) <= max_pages or not kids:
            chunks = subtree_chunks(node)
            return [Window(node, sorted(chunks, key=lambda c: c.ordinal))] if chunks else []
        windows: list[Window] = []
        own = chunks_by_node.get(node.id, [])
        if own:
            windows.append(Window(node, sorted(own, key=lambda c: c.ordinal)))
        for kid in kids:
            kid_windows = visit(kid)
            if len(kid_windows) > 1:
                for w in kid_windows:
                    w.whole = False
            windows.extend(kid_windows)
        if merge:
            windows = _merge(windows, node, max_pages)
        for w in windows:
            w.whole = False  # для рівня вище це шматки розкладеного вузла
        return windows

    result: list[Window] = []
    for root in roots:
        result.extend(visit(root))
    return result


def _merge(windows: list[Window], parent: NodeLike, max_pages: int) -> list[Window]:
    """Жадібно об'єднує сусідні цілі вікна, поки разом вони вміщаються в `max_pages`."""
    out: list[Window] = []
    for w in windows:
        if out and out[-1].whole and w.whole:
            last = out[-1]
            joined = Window(parent, last.chunks + w.chunks)
            if joined.pages <= max_pages:
                out[-1] = joined
                continue
        out.append(w)
    return out
