"""Конфігурація запуску конвеєра, ціни моделей і стабільне хешування."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal, get_args

import yaml
from pydantic import BaseModel, Field, model_validator

from al.eta import EtaParams

StepName = Literal[
    "ingest",
    "tree",
    "chunk_index",
    "extract",
    "normalize",
    "bind",
    "edges",
    "validate",
    "ground",
    "entities",
    "associate",
    "skills",
    "roadmap_targets",
    "roadmap_render",
    "funnel_generate",
    "funnel_verify",
    "edit_parse",
    "quiz_sections",
    "quiz_generate",
    "topic_quiz",
]

PIPELINE_STEPS: tuple[str, ...] = (
    "ingest",
    "tree",
    "chunk_index",
    "chunk_embed",
    "extract",
    "normalize",
    "ground",
    "entities",
    "bind",
    "edges",
    "validate",
    "associate",
    "skills",
)

# Кроки конвеєра без власного розділу в конфігу: беруть налаштування «батьківського».
# Так конфіги старих запусків (збережені в БД) лишаються валідними.
STEP_CONFIG_OF: dict[str, StepName] = {
    "chunk_embed": "chunk_index",
}


def config_step(step: str) -> StepName:
    """Назва розділу конфігу, з якого крок конвеєра бере модель і параметри."""
    return STEP_CONFIG_OF.get(step, step)  # type: ignore[return-value]


ALL_STEP_NAMES: tuple[StepName, ...] = get_args(StepName)
# Кроки, розділ яких у конфігу необов'язковий: без нього крок пропускається, тож
# конфіги старих запусків (збережені в БД) лишаються валідними (ADR-0010).
OPTIONAL_STEPS: frozenset[StepName] = frozenset(
    {"entities", "skills", "quiz_sections", "quiz_generate", "topic_quiz"}
)
BATCH_CAPABLE_STEPS: frozenset[StepName] = frozenset(
    {"tree", "chunk_index", "extract", "edges", "entities"}
)


class Price(BaseModel):
    input: float = Field(ge=0.0)
    output: float = Field(default=0.0, ge=0.0)
    batch_input: float | None = Field(default=None, ge=0.0)
    batch_output: float | None = Field(default=None, ge=0.0)

    def effective_input(self, *, batch: bool = False) -> float:
        if batch:
            return self.batch_input if self.batch_input is not None else self.input * 0.5
        return self.input

    def effective_output(self, *, batch: bool = False) -> float:
        if batch:
            return self.batch_output if self.batch_output is not None else self.output * 0.5
        return self.output


class StepConfig(BaseModel):
    model: str = Field(min_length=1)
    mode: Literal["standard", "batch"] = "standard"
    prompt: str | None = None
    thinking: str | int | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class Limits(BaseModel):
    # Ліміт розміру книги: одна книга займає TPM decision-моделі ≈20 с на 100 стор.
    # (експеримент 05). Сторінки EPUB — це розділи, тому є ще ліміт символів
    # (≈400 стор. × 2500 симв.).
    max_pages: int = Field(default=400, gt=0)
    max_chars: int = Field(default=1_000_000, gt=0)
    max_cost_usd: float = Field(default=20.0, gt=0.0)


class MasteryParams(BaseModel):
    # Скільки правильних відповідей на розділ, щоб вважати його відомим (тест рівня).
    known_min_correct: int = Field(default=2, ge=1)
    # Множник часу для відомого матеріалу (повторення) й для слабких місць.
    review_factor: float = Field(default=0.3, gt=0.0)
    focus_factor: float = Field(default=1.5, gt=0.0)
    # Рівень тем, яких тест не зачепив (ADR-0026): `review`, якщо частка правильних
    # не менша за prior_review_accuracy (від prior_min_answers відповідей), або якщо учень
    # назвав себе впевненим і частка правильних не менша за confident_min_accuracy.
    prior_review_accuracy: float = Field(default=0.8, ge=0.0, le=1.0)
    prior_min_answers: int = Field(default=5, ge=1)
    confident_min_accuracy: float = Field(default=0.5, ge=0.0, le=1.0)


class QuizParams(BaseModel):
    # Тест рівня за змістом книги, поки вона обробляється.
    batch_size: int = Field(default=4, ge=1)
    prefetch_after: int = Field(default=3, ge=1)
    seconds_per_question: int = Field(default=10, ge=1)
    # Обов'язкові питання; додаткові (до max_questions разом) — лише поки книга обробляється.
    min_questions: int = Field(default=5, ge=1)
    max_questions: int = Field(default=12, ge=1)
    # Скільки символів тексту розділу йде в промпт; коротші розділи не беруться.
    max_section_chars: int = Field(default=4000, ge=1)
    min_section_chars: int = Field(default=400, ge=0)


class RoadmapParams(BaseModel):
    # Звідки брати «що вчити перед ціллю» (експеримент 13):
    # - prerequisites — ребра prerequisite графа (технічні книги, точність ≈75 %);
    # - book — попередні сфери тієї самої секції дерева, порядок книги (історія:
    #   правильних передумов ≈10 %, решта — «частина — ціле» або просто зв'язок).
    ordering: Literal["prerequisites", "book"] = "prerequisites"
    target_threshold: float = 0.5
    max_stage_size: int = 6
    # Етап не перетинає межу розділу книги й отримує назву розділу (ADR-0014).
    group_by_chapter: bool = True
    words_per_minute: int = 180
    study_factor: float = 1.5
    minutes_per_unit: int = 2
    mastery: MasteryParams = Field(default_factory=MasteryParams)


class FunnelParams(BaseModel):
    max_questions: int = 10
    max_regenerations: int = 2


# Рівні генеративних моделей: кроки посилаються на рівень, а не на назву моделі,
# тож модель рівня міняється в одному місці. Embedding і decision — спецмоделі,
# їх кроки задають назвою.
ModelTier = Literal["light", "soft", "middle", "high", "weight"]


class RunConfig(BaseModel):
    models: dict[ModelTier, str] = Field(default_factory=dict)
    steps: dict[StepName, StepConfig]
    prices: dict[str, Price]
    limits: Limits = Field(default_factory=Limits)
    cache: bool = True
    decision_backend: Literal["native", "self_reported"] = "native"
    # Скільки викликів моделей одночасно всередині кроку (1 — послідовно).
    concurrency: int = Field(default=8, ge=1, le=32)
    # Ліміт вхідних токенів за хвилину на модель для всього проєкту Gemini (тір акаунта).
    # Спільний для всіх процесів і черг через Postgres (`al.ratelimit`).
    tpm_limits: dict[str, int] = Field(default_factory=dict)
    roadmap: RoadmapParams = Field(default_factory=RoadmapParams)
    funnel: FunnelParams = Field(default_factory=FunnelParams)
    quiz: QuizParams = Field(default_factory=QuizParams)
    # Оцінка часу обробки (відлік у прогресі); старі запуски без блоку беруть типові.
    eta: EtaParams = Field(default_factory=EtaParams)

    @model_validator(mode="after")
    def _resolve_model_tiers(self) -> RunConfig:
        """Підставляє назви моделей замість рівнів (`model: light` → `gemini-2.5-flash-lite`).

        Після підстановки в конфігу (і в збереженому `run.config`, хеші, журналі)
        лише конкретні назви, тож запуск відтворюваний і при зміні рівнів.
        """
        tiers: dict[str, str] = dict(self.models)
        for step_name, step_cfg in self.steps.items():
            if step_cfg.model in ModelTier.__args__:  # type: ignore[attr-defined]
                if step_cfg.model not in tiers:
                    raise ValueError(
                        f"Крок '{step_name}': рівень '{step_cfg.model}' не задано в models"
                    )
                step_cfg.model = tiers[step_cfg.model]
            cand = step_cfg.params.get("candidate_model")
            if isinstance(cand, str) and cand in tiers:
                step_cfg.params["candidate_model"] = tiers[cand]
        return self

    @model_validator(mode="after")
    def _validate_steps_and_prices(self) -> RunConfig:
        missing = [
            name for name in ALL_STEP_NAMES if name not in self.steps and name not in OPTIONAL_STEPS
        ]
        if missing:
            raise ValueError(f"Відсутні кроки в конфігу: {missing}")
        for step_name, step_cfg in self.steps.items():
            if step_cfg.model not in self.prices:
                raise ValueError(
                    f"Модель '{step_cfg.model}' для кроку '{step_name}' відсутня в prices"
                )
        return self


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "configs" / "default.yaml"


def _apply_env_overrides(cfg: RunConfig) -> RunConfig:
    """Перемикає режим викликів через змінну оточення `AL_LLM_MODE` (`batch` / `live`)."""
    raw_mode = os.environ.get("AL_LLM_MODE", "").strip().lower()
    if not raw_mode:
        return cfg
    if raw_mode in ("standard", "live"):
        for step_cfg in cfg.steps.values():
            step_cfg.mode = "standard"
        return cfg
    if raw_mode == "batch":
        for step_name, step_cfg in cfg.steps.items():
            step_cfg.mode = "batch" if step_name in BATCH_CAPABLE_STEPS else "standard"
        return cfg
    raise ValueError(
        f"Невідоме значення AL_LLM_MODE={raw_mode!r}; очікується 'batch', 'standard' або 'live'"
    )


def load_config(path: Path | str | None = None) -> RunConfig:
    """Завантажує YAML-конфіг запуску та валідує його через RunConfig."""
    target = Path(path) if path is not None else default_config_path()
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    cfg = RunConfig.model_validate(raw)
    return _apply_env_overrides(cfg)


def config_hash(cfg: RunConfig) -> str:
    """Обчислює стабільний SHA-256 хеш канонічного JSON конфігу.

    `concurrency` і `tpm_limits` не входять у хеш: вони змінюють швидкість, а не результат.
    """
    canonical = json.dumps(
        cfg.model_dump(mode="json", exclude={"concurrency", "tpm_limits"}),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def required_steps(cfg: RunConfig) -> list[str]:
    """Кроки, потрібні для статусу `done`: необов'язковий — лише з розділом у конфігу."""
    return [n for n in PIPELINE_STEPS if n not in OPTIONAL_STEPS or n in cfg.steps]
