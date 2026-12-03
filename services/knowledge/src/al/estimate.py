"""Оцінка токенів і вартості запуску конвеєра до виклику API."""

from __future__ import annotations

from pydantic import BaseModel

from al.config import PIPELINE_STEPS, RunConfig, config_step
from al.ingest.model import RawDocument
from al.tokens import estimate_tokens

# Шар сутностей — крок entities (ADR-0011; виміри з експериментів 11 і 12). Кількість ОЗ оцінюється з токенів книги:
# сторінка ≈ 2500 символів ≈ 890 токенів кирилиці, логічні вікна дають 3.3–4.1 ОЗ на
# сторінку (експеримент 09) — тобто ≈240 базових токенів на ОЗ.
TOKENS_PER_UNIT = 240
# Витяг згадок кроком entities (ADR-0011): токени на ОЗ окремого виклику на вікно
# (експеримент 11: ≈172 тис. вхідних токенів на 1055 ОЗ).
ENTITY_EXTRACT_IN_TOKENS_PER_UNIT = 163
ENTITY_EXTRACT_OUT_TOKENS_PER_UNIT = 102
ENTITIES_PER_UNIT = 1.5
# Ембединг назви сутності.
ENTITY_NAME_TOKENS = 8
MERGE_PAIRS_PER_ENTITY = 0.6
# Вхід одного питання злиття: шапка + дві назви + до 3 ОЗ кожної сутності
# (експеримент 11: ≈224 тис. токенів на ≈520 питань).
MERGE_QUESTION_TOKENS = 400
# Ціль вартості шару сутностей (кроку entities) на книгу (ADR-0011).
# Перевищення — підстава вимкнути шар за замовчуванням. Стартово було
# $0.08; після приймального тесту (експеримент 12, $0.14) автор підняв ціль до $0.15.
ENTITY_LAYER_BUDGET_USD = 0.15


def estimated_units(base_tokens: int) -> float:
    """Наближена кількість ОЗ книги за її базовими токенами."""
    return base_tokens / TOKENS_PER_UNIT


class CostEstimate(BaseModel):
    pages: int
    chars: int
    tokens_by_step: dict[str, tuple[int, int]]
    usd_by_step: dict[str, float]
    total_usd: float
    # Шар сутностей (ADR-0011): вартість кроку entities; уже входить у total_usd.
    entity_layer_usd: float = 0.0


def estimate(doc: RawDocument, config: RunConfig) -> CostEstimate:
    """Оцінює вхідні/вихідні токени та вартість усіх кроків конвеєра."""
    chars = sum(len(p.text) for p in doc.pages)
    base_tokens = max(1, sum(estimate_tokens(p.text) for p in doc.pages)) if chars > 0 else 0

    summaries_on = bool(config.steps["tree"].params.get("summaries", False))
    multipliers: dict[str, tuple[float, float]] = {
        "ingest": (0.0, 0.0),
        "tree": (0.4, 0.1) if summaries_on else (0.0, 0.0),
        "chunk_index": (0.0, 0.0),
        "chunk_embed": (1.05, 0.0),
        # Грушевський (3.1 Flash-Lite, extract@v2): вхід 1.11, вихід 0.25 від базових токенів
        "extract": (1.1, 0.25),
        "normalize": (0.3, 0.0),
        "bind": (1.2, 0.0),
        "edges": (1.5, 0.15),
        # Грушевський: ≈270 тис. вхідних токенів score на ≈390 тис. базових
        "validate": (0.0, 0.0),
        "ground": (1.0, 0.0),
        # Шар сутностей рахується окремо нижче: від кількості ОЗ, а не токенів книги.
        "entities": (0.0, 0.0),
        "associate": (0.4, 0.0),
        "skills": (0.05, 0.02),
    }

    tokens_by_step: dict[str, tuple[int, int]] = {}
    usd_by_step: dict[str, float] = {}
    units = estimated_units(base_tokens)
    entity_layer_usd = 0.0

    for step in PIPELINE_STEPS:
        in_mul, out_mul = multipliers[step]
        in_tok = int(base_tokens * in_mul)
        out_tok = int(base_tokens * out_mul)
        tokens_by_step[step] = (in_tok, out_tok)

        if config_step(step) not in config.steps:
            # Необов'язковий крок без розділу в конфігу (старий конфіг) пропускається.
            tokens_by_step[step] = (0, 0)
            usd_by_step[step] = 0.0
            continue
        step_cfg = config.steps[config_step(step)]
        price = config.prices[step_cfg.model]
        use_batch = step_cfg.mode == "batch"
        if step == "entities":
            if not bool(step_cfg.params.get("enabled", True)):
                tokens_by_step[step] = (0, 0)
                usd_by_step[step] = 0.0
                continue
            entities = units * ENTITIES_PER_UNIT
            ext_in = units * ENTITY_EXTRACT_IN_TOKENS_PER_UNIT
            ext_out = units * ENTITY_EXTRACT_OUT_TOKENS_PER_UNIT
            emb_tok = entities * ENTITY_NAME_TOKENS
            merge_tok = entities * MERGE_PAIRS_PER_ENTITY * MERGE_QUESTION_TOKENS
            emb_model = str(step_cfg.params.get("embed_model", "gemini-embedding-2"))
            emb_price = config.prices.get(emb_model, price)
            merge_model = str(step_cfg.params.get("merge_model", "gemini-decision-1"))
            merge_price = config.prices.get(merge_model, price)
            tokens_by_step[step] = (int(ext_in + emb_tok + merge_tok), int(ext_out))
            # Витяг — за моделлю кроку (batch, якщо крок у batch); ембединги назв (embed_model)
            # і питання злиття (merge_model) — синхронні виклики за звичайною ціною.
            usd = (
                ext_in / 1_000_000 * price.effective_input(batch=use_batch)
                + ext_out / 1_000_000 * price.effective_output(batch=use_batch)
                + emb_tok / 1_000_000 * emb_price.effective_input(batch=False)
                + merge_tok / 1_000_000 * merge_price.effective_input(batch=False)
            )
            entity_layer_usd += usd
        elif step == "edges":
            use_generator = bool(step_cfg.params.get("candidate_generator", True))
            k_llm = int(step_cfg.params.get("k_llm", 8))
            verify_usd = in_tok * 0.7 / 1_000_000 * price.input
            if use_generator and k_llm > 0:
                cand_model = str(step_cfg.params.get("candidate_model", step_cfg.model))
                cand_price = config.prices.get(cand_model, price)
                cand_batch_size = max(1, int(step_cfg.params.get("candidate_batch_size", 1)))
                cand_in_tok = (in_tok * 0.3) / cand_batch_size
                cand_out_tok = out_tok
                cand_usd = cand_in_tok / 1_000_000 * cand_price.effective_input(
                    batch=use_batch
                ) + cand_out_tok / 1_000_000 * cand_price.effective_output(batch=use_batch)
                usd = verify_usd + cand_usd
            else:
                usd = verify_usd
        else:
            usd = in_tok / 1_000_000 * price.effective_input(
                batch=use_batch
            ) + out_tok / 1_000_000 * price.effective_output(batch=use_batch)
        usd_by_step[step] = round(usd, 6)

    total_usd = round(sum(usd_by_step.values()), 6)
    return CostEstimate(
        pages=len(doc.pages),
        chars=chars,
        tokens_by_step=tokens_by_step,
        usd_by_step=usd_by_step,
        total_usd=total_usd,
        entity_layer_usd=round(entity_layer_usd, 6),
    )
