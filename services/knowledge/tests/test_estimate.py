"""Тести оцінки вартості запуску."""

from __future__ import annotations

from pathlib import Path

from al.config import PIPELINE_STEPS, load_config
from al.estimate import estimate
from al.ingest.model import PageText, RawDocument


def test_estimate_100_pages() -> None:
    cfg = load_config()
    pages = [PageText(page_no=i + 1, text="а" * 2000, lines=[]) for i in range(100)]
    doc = RawDocument(format="pdf", title="Тест", pages=pages, toc=[], language="uk")
    est = estimate(doc, cfg)

    assert est.pages == 100
    assert est.total_usd > 0.0
    assert set(est.tokens_by_step.keys()) == set(PIPELINE_STEPS)
    assert set(est.usd_by_step.keys()) == set(PIPELINE_STEPS)


def test_estimate_batch_discount_and_edges_generator_toggle() -> None:
    pages = [PageText(page_no=i + 1, text="а" * 2000, lines=[]) for i in range(100)]
    doc = RawDocument(format="pdf", title="Тест", pages=pages, toc=[], language="uk")

    batch_cfg = load_config()
    std_cfg = load_config()
    for step_name in ("tree", "chunk_index", "extract", "edges"):
        std_cfg.steps[step_name].mode = "standard"

    est_batch = estimate(doc, batch_cfg)
    est_std = estimate(doc, std_cfg)
    assert est_batch.usd_by_step["extract"] == est_std.usd_by_step["extract"] * 0.5 or (
        abs(est_batch.usd_by_step["extract"] - est_std.usd_by_step["extract"] * 0.5) < 1e-6
    )
    assert est_batch.usd_by_step["chunk_embed"] < est_std.usd_by_step["chunk_embed"]

    with_gen_cfg = load_config()
    with_gen_cfg.steps["edges"].params["candidate_generator"] = True
    est_with_gen = estimate(doc, with_gen_cfg)
    assert est_with_gen.usd_by_step["edges"] > est_batch.usd_by_step["edges"]


def _doc_100_pages() -> RawDocument:
    pages = [PageText(page_no=i + 1, text="а" * 2000, lines=[]) for i in range(100)]
    return RawDocument(format="pdf", title="Тест", pages=pages, toc=[], language="uk")


def test_default_config_entities_layer_params() -> None:
    cfg = load_config()
    assert cfg.steps["extract"].prompt == "extract@v8"
    assert "entities" not in cfg.steps["extract"].params
    ent = cfg.steps["entities"]
    assert ent.model == "gemini-3.1-flash-lite"
    assert ent.mode == "batch"
    assert ent.thinking == "minimal"
    assert ent.prompt == "entities@v2"
    assert ent.params == {
        "merge_model": "gemini-decision-1",
        "enabled": False,
        "max_share": 0.05,
        "embed_model": "gemini-embedding-2",
        "min_cos": 0.85,
        "top": 3,
        "p_threshold": 0.6,
        "context_units": 3,
    }


def test_estimate_entities_cost() -> None:
    """Крок entities: витяг (light, batch) + ембединг назв + питання злиття (merge_model)."""
    import pytest

    from al.estimate import (
        ENTITIES_PER_UNIT,
        ENTITY_EXTRACT_IN_TOKENS_PER_UNIT,
        ENTITY_EXTRACT_OUT_TOKENS_PER_UNIT,
        ENTITY_NAME_TOKENS,
        MERGE_PAIRS_PER_ENTITY,
        MERGE_QUESTION_TOKENS,
        estimated_units,
    )
    from al.tokens import estimate_tokens

    assert (ENTITIES_PER_UNIT, ENTITY_NAME_TOKENS) == (1.5, 8)
    assert MERGE_PAIRS_PER_ENTITY == 0.6
    assert (ENTITY_EXTRACT_IN_TOKENS_PER_UNIT, ENTITY_EXTRACT_OUT_TOKENS_PER_UNIT) == (163, 102)

    doc = _doc_100_pages()
    base = sum(estimate_tokens(p.text) for p in doc.pages)
    units = estimated_units(base)
    assert units > 0

    on = load_config()
    on.steps["entities"].params["enabled"] = True
    off = load_config()
    del off.steps["entities"]  # type: ignore[attr-defined]

    est_on = estimate(doc, on)
    est_off = estimate(doc, off)

    # Витяг: light-модель у batch (за ціною step_cfg.model).
    light = on.prices[on.steps["entities"].model]
    extract_usd = units * 163 / 1_000_000 * light.effective_input(
        batch=True
    ) + units * 102 / 1_000_000 * light.effective_output(batch=True)
    entities = units * 1.5
    emb_tok = entities * 8
    merge_tok = entities * 0.6 * MERGE_QUESTION_TOKENS
    emb_price = on.prices["gemini-embedding-2"].effective_input(batch=False)
    merge_price = on.prices["gemini-decision-1"].effective_input(batch=False)
    expected = extract_usd + emb_tok / 1_000_000 * emb_price + merge_tok / 1_000_000 * merge_price
    assert est_on.usd_by_step["entities"] == pytest.approx(expected, abs=2e-6)
    assert est_on.tokens_by_step["entities"] == (
        int(units * 163 + emb_tok + merge_tok),
        int(units * 102),
    )
    assert est_off.usd_by_step["entities"] == 0.0
    assert est_on.total_usd > est_off.total_usd
    # extract від шару не залежить.
    assert est_on.usd_by_step["extract"] == est_off.usd_by_step["extract"]

    from al.estimate import ENTITY_LAYER_BUDGET_USD

    assert ENTITY_LAYER_BUDGET_USD == 0.15
    assert est_on.total_usd == pytest.approx(sum(est_on.usd_by_step.values()), abs=1e-6)


def test_estimate_entity_layer_separate_call() -> None:
    """humanities.yaml: шар = крок entities, extract такий самий, як у default."""
    import pytest

    humanities = load_config(Path(__file__).parent.parent / "configs" / "humanities.yaml")
    est = estimate(_doc_100_pages(), humanities)
    est_default = estimate(_doc_100_pages(), load_config())
    assert est.entity_layer_usd > 0
    assert est.entity_layer_usd == pytest.approx(est.usd_by_step["entities"], abs=1e-6)
    assert est.usd_by_step["extract"] == est_default.usd_by_step["extract"]


def test_estimate_core_without_entity_layer() -> None:
    est = estimate(_doc_100_pages(), load_config())
    assert est.entity_layer_usd == 0.0


def test_estimate_entities_disabled_is_free() -> None:
    cfg = load_config()
    cfg.steps["entities"].params["enabled"] = False
    est = estimate(_doc_100_pages(), cfg)
    assert est.usd_by_step["entities"] == 0.0
    assert est.tokens_by_step["entities"] == (0, 0)
