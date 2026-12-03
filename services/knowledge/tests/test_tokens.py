"""Тести оцінки кількості токенів."""

from __future__ import annotations

from al.tokens import estimate_tokens


def test_estimate_tokens_empty() -> None:
    assert estimate_tokens("") == 0


def test_estimate_tokens_cyrillic_denser_than_ascii() -> None:
    # Калібрування count_tokens: англійська ≈3.3 символу/токен, кирилиця ≈2.8.
    assert estimate_tokens("a" * 330) == 100
    assert estimate_tokens("а" * 280) == 100
    assert estimate_tokens("а" * 1000) > estimate_tokens("a" * 1000)


def test_estimate_tokens_above_naive_quarter() -> None:
    text = "Хмельницький підняв повстання 1648 року проти Речі Посполитої."
    assert estimate_tokens(text) > len(text) // 4
