"""Тести нарізки чанків у межах листів дерева."""

from __future__ import annotations

from al.chunking import chunk_leaf


def test_chunk_leaf_respects_paragraphs_1000_words() -> None:
    para = " ".join(["слово"] * 100)
    text = "\n\n".join([para] * 10)
    spans = chunk_leaf(text, target_words=350)
    assert len(spans) == 4 or len(spans) == 3  # 10 абзаців по 100 слів: 300+300+300+100 або 3 чанки
    # Перевіряємо точність: жоден чанк не розриває абзац
    for sp in spans:
        chunk_str = text[sp.char_start : sp.char_end]
        assert len(chunk_str.split()) % 100 == 0


def test_chunk_leaf_splits_exact_3_chunks_when_target_350_and_1000_words() -> None:
    # 9 абзаців по 110 слів + 1 абзац 10 слів (~1000 слів): 330 + 330 + 340 = 3 чанки
    p110 = " ".join(["слово"] * 110)
    p10 = " ".join(["слово"] * 10)
    text = "\n\n".join([p110] * 9 + [p10])
    spans = chunk_leaf(text, target_words=350)
    assert len(spans) == 3
    for sp in spans:
        part = text[sp.char_start : sp.char_end]
        assert "\n\n" in part or len(part.split()) <= 350


def test_chunk_leaf_splits_900_word_paragraph_by_sentences() -> None:
    sentence = " ".join(["слово"] * 45) + "."
    text = " ".join([sentence] * 20)  # 1 абзац, 900 слів
    spans = chunk_leaf(text, target_words=350)
    assert len(spans) >= 2
    for sp in spans:
        chunk_text = text[sp.char_start : sp.char_end]
        assert len(chunk_text.split()) <= 700
