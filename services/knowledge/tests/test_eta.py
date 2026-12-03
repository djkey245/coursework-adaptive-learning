"""Тести моделі прогнозу часу (ADR-0019)."""

from __future__ import annotations

import pytest

from al.config import PIPELINE_STEPS, RunConfig, load_config, required_steps
from al.eta import (
    PIPELINE_STAGES,
    Calibration,
    EtaParams,
    StepState,
    calibrate,
    expected_seconds,
    observe,
    plan_run,
    remaining_seconds,
    smooth,
    stages_for,
)


def _cfg(mode: str = "standard") -> RunConfig:
    cfg = load_config()
    raw = cfg.model_dump(mode="json")
    for name in ("chunk_index", "extract", "tree", "edges"):
        raw["steps"][name]["mode"] = mode
    return RunConfig.model_validate(raw)


def test_priors_and_stages_cover_all_steps() -> None:
    assert set(EtaParams().steps) == set(PIPELINE_STEPS)
    flat = {s for stage in PIPELINE_STAGES for branch in stage for s in branch}
    assert flat == set(PIPELINE_STEPS)


def test_plan_scales_with_volume_and_uses_parse_time() -> None:
    cfg = _cfg()
    small, big = plan_run(cfg, 100_000), plan_run(cfg, 1_000_000)
    assert big["extract"].live > small["extract"].live
    assert all(p.batch_jobs == 0 for p in big.values())
    measured = plan_run(cfg, 1_000_000, parse_seconds=78.0)
    assert measured["ingest"].live == pytest.approx(EtaParams().steps["ingest"].base + 78.0)


def test_batch_mode_adds_jobs() -> None:
    plan = plan_run(_cfg("batch"), 800_000)
    # 800 тис. × 1.05 / 350 тис. → 3 задачі ембедингів; генерація — одна.
    assert plan["chunk_embed"].batch_jobs == 3
    assert plan["extract"].batch_jobs == 1
    assert plan["extract"].job_seconds == 150.0
    assert plan["ingest"].batch_jobs == 0


def test_disabled_entities_plan_is_zero() -> None:
    plan = plan_run(load_config(), 500_000)
    assert load_config().steps["entities"].params.get("enabled") is False
    assert plan["entities"].live == 0.0


def test_critical_path_takes_longest_branch() -> None:
    cfg = _cfg()
    plan = plan_run(cfg, 1_000_000)
    names = required_steps(cfg)
    parallel = remaining_seconds(plan, {}, stages_for(names, parallel=True), cfg.eta).seconds
    serial = remaining_seconds(plan, {}, stages_for(names, parallel=False), cfg.eta).seconds
    assert parallel < serial
    assert sum(p.live for n, p in plan.items() if n in names) == pytest.approx(serial)
    assert expected_seconds(cfg, 1_000_000, names) == pytest.approx(parallel)


def test_slow_finished_steps_raise_remaining() -> None:
    cfg = _cfg()
    plan = plan_run(cfg, 1_000_000)
    stages = stages_for(required_steps(cfg), parallel=True)
    base = remaining_seconds(plan, {"ingest": StepState("done", 5)}, stages, cfg.eta)
    slow = {
        "ingest": StepState("done", 5),
        "tree": StepState("done", plan["tree"].live * 4),
        "chunk_index": StepState("done", plan["chunk_index"].live * 4),
    }
    got = remaining_seconds(plan, slow, stages, cfg.eta)
    assert got.observed and got.live_factor > 1.5
    assert got.seconds > base.seconds


def test_running_step_with_fraction_uses_its_pace() -> None:
    cfg = _cfg()
    plan = plan_run(cfg, 1_000_000)
    stages = [[["extract"]]]
    fast = remaining_seconds(plan, {"extract": StepState("running", 2.0, 0.5)}, stages, cfg.eta)
    slow = remaining_seconds(plan, {"extract": StepState("running", 200.0, 0.5)}, stages, cfg.eta)
    assert fast.seconds < plan["extract"].live / 2
    assert slow.seconds > plan["extract"].live


def test_overrun_step_keeps_positive_tail() -> None:
    cfg = _cfg()
    plan = plan_run(cfg, 100_000)
    left = remaining_seconds(plan, {"tree": StepState("running", 1000.0)}, [[["tree"]]], cfg.eta)
    assert left.seconds >= cfg.eta.tail_seconds


def test_observe_and_calibrate_round_trip() -> None:
    cfg = _cfg()
    plan = plan_run(cfg, 1_000_000)
    durations = {"ingest": 3.0, "extract": plan["extract"].live * 2, "edges": 1.0}
    obs = observe(plan, durations, {"edges": 0.9})
    assert obs["step_factor"] == {
        "extract": pytest.approx(2.0)
    }  # edges — з кешу, ingest — виміряний
    cal = calibrate([obs, {"step_factor": {"extract": 4.0}}, {"step_factor": {"extract": 1.0}}])
    assert cal.step_factor["extract"] == pytest.approx(2.0)
    calibrated = plan_run(cfg, 1_000_000, calibration=cal)
    assert calibrated["extract"].live == pytest.approx(plan["extract"].live * 2)


def test_calibrate_window_takes_newest() -> None:
    obs = [{"step_factor": {"bind": v}} for v in (1.0, 1.0, 9.0, 9.0, 9.0)]
    assert calibrate(obs, window=2).step_factor["bind"] == pytest.approx(1.0)
    batch = calibrate([{"step_factor": {}, "batch_job_seconds": 60.0}])
    assert batch == Calibration(step_factor={}, batch_job_seconds=60.0)
    assert plan_run(_cfg("batch"), 300_000, calibration=batch)["extract"].job_seconds == 60.0


def test_smooth_limits_jumps() -> None:
    p = EtaParams()
    assert smooth(100.0, None, 0.0, p) == 100.0
    # Було 100 с, минуло 10 с: показуємо не далі ніж ±30 % + 5 с від 90.
    assert smooth(500.0, 100.0, 10.0, p) == pytest.approx(90 * 1.3 + 5)
    assert smooth(0.0, 100.0, 10.0, p) == pytest.approx(90 * 0.7 - 5)
    assert smooth(80.0, 100.0, 10.0, p) == 80.0


def test_old_config_eta_block_is_ignored() -> None:
    raw = load_config().model_dump(mode="json")
    raw["eta"] = {"base_seconds": 6.0, "seconds_per_million_chars": 58.0, "step_shares": {}}
    assert RunConfig.model_validate(raw).eta == EtaParams()
    raw.pop("eta")
    assert RunConfig.model_validate(raw).eta == EtaParams()


def test_yaml_profiles_set_batch_job_seconds() -> None:
    for name in ("default", "humanities"):
        assert load_config(f"configs/{name}.yaml").eta.batch_job_seconds == 150.0


def test_openapi_run_counts_lists_fields() -> None:
    from al.api.app import create_app

    props = create_app().openapi()["components"]["schemas"]["RunCounts"]["properties"]
    assert set(props) == {
        "chunks",
        "spheres",
        "units",
        "prerequisites",
        "associations",
        "skills",
    }
