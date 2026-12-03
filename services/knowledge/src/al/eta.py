"""Прогноз часу обробки книги (ADR-0019, експеримент 18).

Модель має три частини:

1. **Апріорний план** (`plan_run`): для кожного кроку — «живі» секунди
   `base + per_mchar × мільйони символів` і кількість batch-задач Batch API, яких
   крок чекатиме (`batch_job_seconds` кожна: черга Google + інтервал опитування
   воркера). Час `ingest` береться з виміряного розбору файлу під час прийому.
2. **Критичний шлях** (`remaining_seconds`): кроки йдуть стадіями
   (`PIPELINE_STAGES`), гілки стадії — паралельно, тож решта часу — сума за
   стадіями найдовшої гілки, а не сума всіх кроків.
3. **Корекція наживо**: завершені кроки дають коефіцієнт швидкості живих кроків і
   оцінку тривалості batch-задачі (з притягуванням до апріорних значень, щоб один
   короткий крок не перекидав прогноз), поточний крок — частку виконаного.

Згладжування (`smooth`) обмежує зміну показаного ETA за одну подію, щоб число на
екрані не стрибало.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from al.config import RunConfig

# Етапи йдуть послідовно; гілки етапу — паралельно (кроки гілки — послідовно).
# Залежності даних, на яких тримається розклад:
# - chunk_embed пише лише Chunk.embedding; extract/normalize/ground ембединги
#   чанків не читають, їх читає лише bind (наступний етап);
# - ground відхиляє непідкріплені ОЗ, а bind, edges і validate читають ОЗ
#   зі `status != "rejected"`, тож ground — до них;
# - edges пише prerequisite і ваги encompasses одним запитом на ціль;
#   validate і associate читають і змінюють лише prerequisite;
# - entities читає лише невідхилені ОЗ (після ground) і пише власні таблиці
#   (entities, unit_links, entity_id згадок), які bind/edges/validate не читають.
PIPELINE_STAGES: tuple[tuple[tuple[str, ...], ...], ...] = (
    (("ingest",),),
    (("tree",),),
    (("chunk_index",),),
    (("chunk_embed",), ("extract", "normalize", "ground", "entities")),
    (("bind",), ("edges",)),
    (("validate", "associate"), ("skills",)),
)

# Розміри частин batch-задач (мають збігатися з `al.llm.journal`): ембединги чанків
# ріжуться на задачі по 350 тис. символів, генерація — по 2 млн.
EMBED_BATCH_CHARS = 350_000
GEN_BATCH_CHARS = 2_000_000
MIN_BATCH_JOB_SECONDS = 20.0


class StepPrior(BaseModel):
    """Живий час кроку: `base` секунд + `per_mchar` секунд на мільйон символів."""

    base: float = Field(default=1.0, ge=0.0)
    per_mchar: float = Field(default=0.0, ge=0.0)


def _default_priors() -> dict[str, StepPrior]:
    # Медіани холодних live-прогонів чинного конфігу (`concurrency: 16`), експеримент 18.
    return {
        "ingest": StepPrior(base=1.0, per_mchar=5.0),
        "tree": StepPrior(base=1.0, per_mchar=5.0),
        "chunk_index": StepPrior(base=0.3, per_mchar=1.2),
        "chunk_embed": StepPrior(base=1.0, per_mchar=8.0),
        "extract": StepPrior(base=3.0, per_mchar=35.0),
        "normalize": StepPrior(base=1.0, per_mchar=3.0),
        "ground": StepPrior(base=1.0, per_mchar=15.0),
        "entities": StepPrior(base=2.0, per_mchar=25.0),
        "bind": StepPrior(base=1.0, per_mchar=9.0),
        "edges": StepPrior(base=3.0, per_mchar=50.0),
        "validate": StepPrior(base=0.1, per_mchar=0.1),
        "associate": StepPrior(base=2.0, per_mchar=20.0),
        "skills": StepPrior(base=2.0, per_mchar=2.0),
    }


class EtaParams(BaseModel):
    steps: dict[str, StepPrior] = Field(default_factory=_default_priors)
    # Одна batch-задача: черга Google (≈2 хв ембединги, ≈3 хв генерація, експерименти
    # 02, 05, 18) плюс у середньому пів інтервалу опитування воркера.
    batch_job_seconds: float = Field(default=150.0, ge=0.0)
    # Частка живого часу, що лишається batch-кроку (підготовка запитів, розбір відповідей).
    batch_live_share: float = Field(default=0.2, ge=0.0, le=1.0)
    # Скільки «апріорних секунд» важить план проти виміряного (притягування коефіцієнта).
    shrink_seconds: float = Field(default=10.0, ge=0.0)
    factor_min: float = Field(default=0.1, gt=0.0)
    factor_max: float = Field(default=5.0, gt=0.0)
    # Крок, що вже перебрав оцінку, вважається майже готовим: стільки ще лишається.
    tail_seconds: float = Field(default=3.0, ge=0.0)
    tail_share: float = Field(default=0.1, ge=0.0, le=1.0)
    # Найбільша зміна показаного ETA за одну подію: частка + секунди.
    max_jump_share: float = Field(default=0.3, ge=0.0)
    max_jump_seconds: float = Field(default=5.0, ge=0.0)


@dataclass(frozen=True)
class StepPlan:
    live: float
    batch_jobs: int = 0
    # Апріорна тривалість однієї batch-задачі кроку.
    job_seconds: float = 0.0


@dataclass(frozen=True)
class Calibration:
    """Поправки до апріорних коефіцієнтів з недавніх завершених запусків.

    `step_factor` — у скільки разів живий крок був довшим за статичний план;
    `batch_job_seconds` — виміряна тривалість batch-задачі.
    """

    step_factor: Mapping[str, float] = field(default_factory=dict)
    batch_job_seconds: float | None = None


def _batch_jobs(step: str, cfg: RunConfig, chars: int) -> int:
    def section(name: str) -> tuple[str | None, dict[str, object]]:
        sc = cfg.steps.get(name)
        return (sc.mode, sc.params) if sc is not None else (None, {})

    if chars <= 0:
        return 0
    if step == "tree":
        mode, params = section("tree")
        return int(mode == "batch" and bool(params.get("summaries", False)))
    if step == "chunk_embed":
        mode, _ = section("chunk_index")
        # Текст чанка йде разом із префіксом шляху (≈+5%).
        return math.ceil(chars * 1.05 / EMBED_BATCH_CHARS) if mode == "batch" else 0
    if step == "extract":
        mode, _ = section("extract")
        return math.ceil(chars * 1.1 / GEN_BATCH_CHARS) if mode == "batch" else 0
    if step == "edges":
        mode, params = section("edges")
        return int(mode == "batch" and bool(params.get("candidate_generator", True)))
    if step == "entities":
        mode, params = section("entities")
        return int(mode == "batch" and bool(params.get("enabled", True)))
    return 0


def _enabled(cfg: RunConfig, step: str) -> bool:
    sc = cfg.steps.get(step)
    return sc is not None and bool(sc.params.get("enabled", True))


def plan_run(
    cfg: RunConfig,
    chars: int,
    *,
    parse_seconds: float | None = None,
    params: EtaParams | None = None,
    calibration: Calibration | None = None,
) -> dict[str, StepPlan]:
    """Апріорний план кроків запуску для книги з `chars` символів."""
    p = params or cfg.eta
    cal = calibration or Calibration()
    mchars = max(0, chars) / 1_000_000
    job_seconds = cal.batch_job_seconds or p.batch_job_seconds
    plan: dict[str, StepPlan] = {}
    for step, prior in p.steps.items():
        jobs = _batch_jobs(step, cfg, chars)
        share = p.batch_live_share if jobs else 1.0
        live = prior.base + prior.per_mchar * mchars * share
        if step == "ingest" and parse_seconds is not None:
            # Крок ingest читає той самий файл, що й прийом: беремо виміряне.
            live = prior.base + parse_seconds
        elif not jobs:
            live *= _clamp(cal.step_factor.get(step, 1.0), p.factor_min, p.factor_max)
        if step == "entities" and not _enabled(cfg, "entities"):
            live = 0.0  # вимкнений шар сутностей завершується одразу
        plan[step] = StepPlan(live=live, batch_jobs=jobs, job_seconds=job_seconds if jobs else 0.0)
    return plan


def observe(
    plan: Mapping[str, StepPlan],
    durations: Mapping[str, float],
    cached_share: Mapping[str, float],
    *,
    max_cached: float = 0.3,
) -> dict[str, object]:
    """Що завершений запуск каже про швидкість кроків (для `calibrate`).

    `plan` — статичний план без калібрування. Кроки, де більшість викликів узято з
    кешу, не показові (повтор тієї самої книги), тож пропускаються.
    """
    factors: dict[str, float] = {}
    job_total = 0.0
    jobs = 0
    for step, secs in durations.items():
        sp = plan.get(step)
        if sp is None or step == "ingest" or cached_share.get(step, 0.0) > max_cached:
            continue
        if sp.batch_jobs:
            job_total += max(0.0, secs - sp.live)
            jobs += sp.batch_jobs
        elif sp.live > 0:
            factors[step] = round(secs / sp.live, 4)
    out: dict[str, object] = {"step_factor": factors}
    # Справжня batch-задача не повертається швидше за ~20 с; швидше — це кеш-хіти,
    # які журнал не завжди позначає (повтор книги), і вони не про чергу Google.
    if jobs and job_total / jobs >= MIN_BATCH_JOB_SECONDS:
        out["batch_job_seconds"] = round(job_total / jobs, 1)
    return out


def calibrate(observations: Sequence[Mapping[str, object]], *, window: int = 5) -> Calibration:
    """Медіани останніх `window` спостережень кожного кроку (від найновіших)."""
    per_step: dict[str, list[float]] = {}
    jobs: list[float] = []
    for obs in observations:
        raw = obs.get("step_factor")
        if isinstance(raw, Mapping):
            for step, v in raw.items():
                vals = per_step.setdefault(str(step), [])
                if len(vals) < window and isinstance(v, int | float) and v > 0:
                    vals.append(float(v))
        bj = obs.get("batch_job_seconds")
        if isinstance(bj, int | float) and bj > 0 and len(jobs) < window:
            jobs.append(float(bj))
    return Calibration(
        step_factor={k: statistics.median(v) for k, v in per_step.items() if v},
        batch_job_seconds=statistics.median(jobs) if jobs else None,
    )


StepStatus = Literal["done", "running", "waiting", "pending"]


@dataclass(frozen=True)
class StepState:
    status: StepStatus = "pending"
    # Для done — фактична тривалість; для running/waiting — скільки минуло від старту.
    seconds: float = 0.0
    # Частка виконаного (done/total) для кроку, що звітує прогрес.
    fraction: float | None = None


def stages_for(names: Iterable[str], *, parallel: bool) -> list[list[list[str]]]:
    """Стадії для кроків `names`: розклад конвеєра або послідовно, якщо без паралелі."""
    wanted = list(names)
    if not parallel:
        return [[[n]] for n in wanted]
    known = {s for stage in PIPELINE_STAGES for branch in stage for s in branch}
    stages: list[list[list[str]]] = []
    for stage in PIPELINE_STAGES:
        branches = [[s for s in branch if s in wanted] for branch in stage]
        branches = [b for b in branches if b]
        if branches:
            stages.append(branches)
    stages.extend([[n]] for n in wanted if n not in known)
    return stages


@dataclass(frozen=True)
class Remaining:
    seconds: float
    observed: bool
    live_factor: float
    batch_job_ratio: float


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def remaining_seconds(
    plan: Mapping[str, StepPlan],
    states: Mapping[str, StepState],
    stages: Sequence[Sequence[Sequence[str]]],
    params: EtaParams,
) -> Remaining:
    """Скільки ще секунд до кінця запуску за критичним шляхом стадій."""
    # Коефіцієнт швидкості живих кроків: завершені кроки без batch-задач (без ingest —
    # його час уже виміряний), поточні кроки з відомою часткою і поточні кроки, що вже
    # перебрали план (вони щонайменше такі повільні). Коефіцієнт рахується в лог-просторі
    # і притягується до 1 вагою `shrink_seconds` апріорних секунд.
    act = prior = 0.0
    job_obs = 0.0
    jobs_seen = 0
    for step, st in states.items():
        sp = plan.get(step)
        if sp is None or step == "ingest" or sp.live <= 0:
            continue
        if sp.batch_jobs == 0:
            if st.status == "done":
                act += st.seconds
                prior += sp.live
            elif st.status == "running" and st.fraction and st.fraction >= 0.1:
                act += st.seconds
                prior += sp.live * st.fraction
            elif st.status == "running" and st.seconds > sp.live:
                act += st.seconds
                prior += sp.live
        elif st.status == "done":
            job_obs += st.seconds
            jobs_seen += sp.batch_jobs
    f = 1.0
    if prior > 0:
        w = prior / (prior + params.shrink_seconds)
        f = _clamp(
            math.exp(w * math.log(max(act, 0.1) / prior)), params.factor_min, params.factor_max
        )
    # Тривалість batch-задачі: виміряні batch-кроки за вирахуванням їхньої живої частини;
    # кожна виміряна задача важить удвічі більше за апріорну.
    job_ratio = 1.0
    if jobs_seen:
        done_batch = [
            sp
            for step, sp in plan.items()
            if sp.batch_jobs and states.get(step, StepState()).status == "done"
        ]
        prior_job = sum(sp.job_seconds * sp.batch_jobs for sp in done_batch) / jobs_seen
        batch_live = sum(sp.live * f for sp in done_batch)
        per_job = max(5.0, (job_obs - batch_live) / jobs_seen)
        if prior_job > 0:
            w = jobs_seen / (jobs_seen + 0.5)
            job_ratio = math.exp(w * math.log(per_job / prior_job))

    def step_left(step: str) -> float:
        sp = plan.get(step)
        st = states.get(step, StepState())
        if sp is None or st.status == "done":
            return 0.0
        live = sp.live * (1.0 if step == "ingest" else f)
        total = live + sp.batch_jobs * sp.job_seconds * job_ratio
        if st.status == "pending":
            return total
        floor = max(params.tail_seconds, params.tail_share * total)
        p = st.fraction
        if p is not None and 0 < p < 1 and sp.batch_jobs == 0:
            # Решта за виміряним темпом кроку і за планом; вага виміряного росте з часткою.
            by_rate = st.seconds * (1 - p) / p
            by_plan = (1 - p) * total
            w = min(1.0, 2 * p)
            return max(w * by_rate + (1 - w) * by_plan, floor)
        return max(total - st.seconds, floor)

    left = 0.0
    for stage in stages:
        left += max((sum(step_left(s) for s in branch) for branch in stage), default=0.0)
    observed = prior > 0 or jobs_seen > 0
    return Remaining(seconds=left, observed=observed, live_factor=f, batch_job_ratio=job_ratio)


def expected_seconds(
    cfg: RunConfig,
    chars: int,
    names: Iterable[str],
    *,
    parse_seconds: float | None = None,
    calibration: Calibration | None = None,
) -> float:
    """Очікувана тривалість запуску до старту (`pipeline_runs.expected_seconds`)."""
    plan = plan_run(cfg, chars, parse_seconds=parse_seconds, calibration=calibration)
    stages = stages_for(names, parallel=cfg.concurrency > 1)
    return remaining_seconds(plan, {}, stages, cfg.eta).seconds


def smooth(raw: float, prev: float | None, since_prev: float, params: EtaParams) -> float:
    """Обмежує зміну показаного ETA: від попереднього значення, зменшеного на час, що минув."""
    if prev is None:
        return raw
    decayed = max(0.0, prev - max(0.0, since_prev))
    lo = decayed * (1 - params.max_jump_share) - params.max_jump_seconds
    hi = decayed * (1 + params.max_jump_share) + params.max_jump_seconds
    return _clamp(raw, max(0.0, lo), hi)
