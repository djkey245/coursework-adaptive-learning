"""Тести конфігурації запуску та реєстру промптів."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from al.config import (
    ALL_STEP_NAMES,
    OPTIONAL_STEPS,
    RunConfig,
    config_hash,
    default_config_path,
    load_config,
)
from al.prompts.registry import render


def test_default_config_loads_and_has_all_steps() -> None:
    cfg = load_config()
    required = set(ALL_STEP_NAMES) - OPTIONAL_STEPS
    assert required <= set(cfg.steps.keys()) <= set(ALL_STEP_NAMES)
    assert len(required) == 15
    for name in cfg.steps:
        assert cfg.steps[name].model


def test_config_hash_stable_and_sensitive(tmp_path: Path) -> None:
    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    reversed_raw = dict(reversed(list(raw.items())))
    p1 = tmp_path / "a.yaml"
    p2 = tmp_path / "b.yaml"
    p1.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    p2.write_text(yaml.safe_dump(reversed_raw, sort_keys=True), encoding="utf-8")

    c1 = load_config(p1)
    c2 = load_config(p2)
    assert config_hash(c1) == config_hash(c2)

    raw_modified = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw_modified["steps"]["edges"]["params"]["p_threshold"] = 0.75
    c3 = RunConfig.model_validate(raw_modified)
    assert config_hash(c1) != config_hash(c3)


def test_unknown_model_in_prices_raises_validation_error() -> None:
    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw["steps"]["extract"]["model"] = "unknown-model-x"
    with pytest.raises(ValidationError):
        RunConfig.model_validate(raw)


def test_prompt_render_and_unknown_ref() -> None:
    rendered = render("extract@v1", language="uk", node_path="Книга > Розділ 1", chunks="[]")
    assert "Книга > Розділ 1" in rendered
    with pytest.raises(KeyError):
        render("does_not_exist@v1")
    with pytest.raises(KeyError):
        render("invalid_format")


def test_concurrency_not_in_config_hash() -> None:
    from al.config import config_hash, load_config

    a = load_config()
    b = load_config()
    b.concurrency = 16
    assert config_hash(a) == config_hash(b)


def test_price_batch_and_mode_defaults() -> None:
    cfg = load_config()
    assert cfg.steps["tree"].mode == "batch"
    assert cfg.steps["chunk_index"].mode == "batch"
    assert cfg.steps["extract"].mode == "batch"
    assert cfg.steps["edges"].mode == "batch"
    assert cfg.steps["bind"].mode == "standard"

    flash31 = cfg.prices["gemini-3.1-flash-lite"]
    assert flash31.effective_input(batch=False) == pytest.approx(0.25)
    assert flash31.effective_output(batch=False) == pytest.approx(1.50)
    assert flash31.effective_input(batch=True) == pytest.approx(0.125)
    assert flash31.effective_output(batch=True) == pytest.approx(0.75)


def test_al_llm_mode_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    from al.estimate import estimate
    from al.ingest.model import PageText, RawDocument

    for live_val in ("live", "standard", "LIVE"):
        monkeypatch.setenv("AL_LLM_MODE", live_val)
        cfg = load_config()
        assert all(step_cfg.mode == "standard" for step_cfg in cfg.steps.values())

    monkeypatch.setenv("AL_LLM_MODE", "batch")
    batch_cfg = load_config()
    assert batch_cfg.steps["tree"].mode == "batch"
    assert batch_cfg.steps["chunk_index"].mode == "batch"
    assert batch_cfg.steps["extract"].mode == "batch"
    assert batch_cfg.steps["edges"].mode == "batch"
    assert batch_cfg.steps["bind"].mode == "standard"

    pages = [PageText(page_no=i + 1, text="а" * 2000, lines=[]) for i in range(50)]
    doc = RawDocument(format="pdf", title="Тест", pages=pages, toc=[], language="uk")
    est_batch = estimate(doc, batch_cfg)
    monkeypatch.setenv("AL_LLM_MODE", "live")
    est_live = estimate(doc, load_config())
    assert est_live.usd_by_step["extract"] == pytest.approx(
        est_batch.usd_by_step["extract"] * 2,
        rel=1e-4,
        abs=2e-6,  # округлення usd до 1e-6
    )
    assert est_live.usd_by_step["chunk_embed"] == pytest.approx(
        est_batch.usd_by_step["chunk_embed"] * 2,
        rel=1e-4,
        abs=2e-6,  # округлення usd до 1e-6
    )

    monkeypatch.setenv("AL_LLM_MODE", "invalid-mode")
    with pytest.raises(ValueError, match="AL_LLM_MODE"):
        load_config()


def test_model_tiers_resolve_to_concrete_names() -> None:
    from al.config import load_config

    cfg = load_config()
    assert cfg.steps["extract"].model == cfg.models["light"]
    assert cfg.steps["tree"].model == cfg.models["light"]
    assert cfg.steps["funnel_generate"].model == cfg.models["light"]
    assert cfg.steps["roadmap_render"].model == cfg.models["soft"]
    assert cfg.steps["edit_parse"].model == cfg.models["soft"]
    # Спецмоделі задані назвою.
    assert cfg.steps["chunk_index"].model == "gemini-embedding-2"
    assert cfg.steps["edges"].model == "gemini-decision-1"


def test_unknown_tier_is_rejected() -> None:
    import pytest

    from al.config import RunConfig, load_config

    raw = load_config().model_dump(mode="json")
    raw["models"] = {}
    raw["steps"]["extract"]["model"] = "high"
    with pytest.raises(ValueError, match="рівень 'high'"):
        RunConfig.model_validate(raw)


def _raw_default() -> dict:
    return yaml.safe_load(default_config_path().read_text(encoding="utf-8"))


def test_default_config_core_without_entity_layer() -> None:
    cfg = load_config()
    assert cfg.steps["extract"].prompt == "extract@v8"
    assert "entities" not in cfg.steps["extract"].params
    assert cfg.steps["entities"].params["enabled"] is False


def test_legacy_extract_entities_flag_is_ignored() -> None:
    raw = _raw_default()
    raw["steps"]["extract"]["params"]["entities"] = True
    raw["steps"]["entities"]["params"]["enabled"] = False
    RunConfig.model_validate(raw)


def test_config_without_entities_section_is_valid() -> None:
    raw = _raw_default()
    raw["steps"].pop("entities")
    assert "entities" not in RunConfig.model_validate(raw).steps


def test_humanities_profile_differs_only_by_entities_flag_and_ordering() -> None:
    """humanities.yaml відрізняється від default.yaml шаром сутностей (ADR-0011) і порядком (ADR-0026)."""
    configs = default_config_path().parent
    default_raw = yaml.safe_load((configs / "default.yaml").read_text(encoding="utf-8"))
    humanities_raw = yaml.safe_load((configs / "humanities.yaml").read_text(encoding="utf-8"))

    assert humanities_raw["steps"]["entities"]["params"]["enabled"] is True
    humanities_raw["steps"]["entities"]["params"]["enabled"] = False
    assert default_raw["roadmap"]["ordering"] == "prerequisites"
    assert humanities_raw["roadmap"]["ordering"] == "book"
    humanities_raw["roadmap"]["ordering"] = "prerequisites"
    assert humanities_raw == default_raw


def test_quiz_params_defaults() -> None:
    from al.config import MasteryParams, QuizParams

    q = QuizParams()
    assert (q.batch_size, q.prefetch_after, q.seconds_per_question) == (4, 3, 10)
    assert (q.min_questions, q.max_questions) == (5, 12)
    assert (q.max_section_chars, q.min_section_chars) == (4000, 400)
    m = MasteryParams()
    assert (m.known_min_correct, m.review_factor, m.focus_factor) == (2, 0.3, 1.5)
    cfg = load_config()
    assert cfg.quiz == q
    assert cfg.roadmap.mastery == m
    assert {"quiz_sections", "quiz_generate"} <= OPTIONAL_STEPS


def test_old_run_config_without_quiz_steps_is_valid() -> None:
    from al.quiz.sources import step_config

    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw.pop("quiz", None)
    for name in ("quiz_sections", "quiz_generate"):
        raw["steps"].pop(name, None)
    old = RunConfig.model_validate(raw)
    assert "quiz_generate" not in old.steps
    assert step_config(old, "quiz_generate").prompt == "quiz_generate@v1"
    assert step_config(old, "quiz_sections").prompt == "quiz_sections@v1"
