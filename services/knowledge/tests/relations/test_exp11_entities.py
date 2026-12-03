import importlib.util
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from al.llm.base import ProbSource, YesNo
from al.prompts.registry import render
from al.relations.entities import Entity, Mention, MentionsOut, UnitMentions
from al.relations.units import UnitRec

_DIR = Path(__file__).resolve().parents[4] / "research/experiments/11-zviazky-oz"
sys.path.insert(0, str(_DIR))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ent = _load("exp11_entities", _DIR / "entities.py")

# Шапка злиття до коміту f296e4a — з нею зроблено out/entities-history11.json (18:27).
OLD_HEADER = "Відповідай лише за тим, що прямо сказано в наведених текстах."


def _u(order: int, text: str) -> UnitRec:
    return UnitRec(
        id=uuid.UUID(int=order + 1),
        text=text,
        quote="q",
        type="fact",
        sphere_id=uuid.UUID(int=999),
        order=order,
        window=0,
        chapter=None,
    )


# ── версії промпту: текст запиту = ключ кешу журналу ───────────────────────


def test_extraction_prompt_renders_selected_version() -> None:
    win = [_u(0, "Київ — столиця.")]
    v1 = ent.extraction_prompt(win, "uk", "entities@v1")
    assert v1 == render("entities@v1", language="uk", units="1. Київ — столиця. — q")
    assert ent.extraction_prompt(win, "uk") == render(
        "entities@v2", language="uk", units="1. Київ — столиця. — q"
    )
    assert v1 != ent.extraction_prompt(win, "uk", "entities@v2")


def test_merge_context_v1_is_old_text_exactly() -> None:
    a_u, b_u = _u(0, "Текст А."), _u(1, "Текст Б.")
    a = Entity(id=0, name="СРСР", kind="org", unit_ids={a_u.id}, kinds={"org": 1})
    b = Entity(id=1, name="Радянський Союз", kind="place", unit_ids={b_u.id}, kinds={"place": 1})
    by_id = {a_u.id: a_u, b_u.id: b_u}
    got = ent.merge_context(a, b, by_id, "entities@v1")
    assert got == (
        f"{OLD_HEADER}\nПорівнюються сутності «СРСР» і «Радянський Союз».\n\n"
        "Згадки «СРСР» (org 1):\n- Текст А.\n\n"
        "Згадки «Радянський Союз» (place 1):\n- Текст Б."
    )
    v2 = ent.merge_context(a, b, by_id)
    assert v2.startswith(ent.MERGE_HEADER_V2) and v2 != got


def test_out_tokens_per_unit_from_measured_run() -> None:
    # history11: ≈108k вихідних токенів на 1055 ОЗ.
    assert 95 <= ent.OUT_TOKENS_PER_UNIT <= 110


# ── гейт: без --yes жодного виклику API ─────────────────────────────────────


@pytest.fixture
def calls(monkeypatch):
    seen: dict[str, list] = {"estimate": [], "run": []}
    monkeypatch.setattr(ent, "estimate", lambda book, prompt: seen["estimate"].append(prompt))
    monkeypatch.setattr(
        ent, "run", lambda book, prompt, replay=False: seen["run"].append((prompt, replay))
    )

    def no_clients(*_a, **_k):
        raise AssertionError("клієнти API створено без --yes")

    monkeypatch.setattr(ent, "clients", no_clients)
    return seen


def test_without_yes_only_estimate_no_calls(calls, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AL_LLM_MODE", "live")
    ent.main(["history11"])
    assert calls == {"estimate": ["entities@v2"], "run": []}
    assert "потрібен --yes" in capsys.readouterr().out


def test_yes_requires_live_mode(calls, monkeypatch) -> None:
    monkeypatch.delenv("AL_LLM_MODE", raising=False)
    with pytest.raises(SystemExit, match="AL_LLM_MODE=live"):
        ent.main(["history11", "--yes"])
    assert calls["run"] == []


def test_yes_and_replay_pass_prompt(calls, monkeypatch) -> None:
    monkeypatch.setenv("AL_LLM_MODE", "live")
    ent.main(["history11", "--yes", "--prompt", "entities@v1"])
    monkeypatch.delenv("AL_LLM_MODE")
    ent.main(["history11", "--replay", "--prompt", "entities@v1"])
    assert calls["run"] == [("entities@v1", False), ("entities@v1", True)]
    with pytest.raises(SystemExit, match="несумісні"):
        ent.main(["history11", "--yes", "--replay"])


def test_replay_uses_cache_only_clients(monkeypatch) -> None:
    import build_eval

    monkeypatch.setattr(build_eval, "replay_clients", lambda cfg: ("replay", cfg))
    monkeypatch.setattr(ent, "clients", lambda cfg: ("live", cfg))
    assert ent.run_clients("cfg", replay=True) == ("replay", "cfg")
    assert ent.run_clients("cfg", replay=False) == ("live", "cfg")


# ── повний прогін на фейках: запити v1 і звірка зі збереженим файлом ────────


class _FakeGen:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate(self, prompt, schema, *, model, meta, thinking=None):
        self.prompts.append(prompt)
        return MentionsOut(
            units=[
                UnitMentions(unit=1, mentions=[Mention(surface="СРСР", name="СРСР", kind="org")]),
                UnitMentions(unit=2, mentions=[Mention(surface="СРСР", name="СРСР", kind="place")]),
            ]
        )


class _FakeDec:
    def __init__(self) -> None:
        self.contexts: list[str] = []

    def yes_no(self, context, questions, *, model, meta):
        self.contexts.append(context)
        return [YesNo(p_yes=0.9, source=ProbSource.native) for _ in questions]


def _fake_run(monkeypatch, tmp_path):
    units = [_u(0, "СРСР утворено."), _u(1, "СРСР розпався.")]
    gen, dec = _FakeGen(), _FakeDec()
    cl = SimpleNamespace(
        gen=gen,
        emb=SimpleNamespace(embed=lambda names, **_k: [[1.0, 0.0] for _ in names]),
        decision_for=lambda model: dec,
    )
    cfg = SimpleNamespace(
        concurrency=1,
        steps={"ground": SimpleNamespace(model="dec-model")},
        prices={"dec-model": SimpleNamespace(input=0.1)},
    )
    monkeypatch.setattr(ent, "open_run", lambda book: (None, None, cfg, units))
    monkeypatch.setattr(ent, "book_language", lambda s, r: "uk")
    monkeypatch.setattr(ent, "run_clients", lambda cfg, replay: cl)
    monkeypatch.setattr(ent, "OUT", tmp_path)
    return units, gen, dec


def test_run_v1_sends_v1_requests_and_records_prompt(monkeypatch, tmp_path) -> None:
    units, gen, dec = _fake_run(monkeypatch, tmp_path)
    path = ent.run("history11", "entities@v1")
    assert path == tmp_path / "entities-history11.json"
    assert gen.prompts == [
        render(
            "entities@v1",
            language="uk",
            units="1. СРСР утворено. — q\n2. СРСР розпався. — q",
        )
    ]
    assert dec.contexts and all(c.startswith(OLD_HEADER + "\n") for c in dec.contexts)
    data = json.loads(path.read_text("utf-8"))
    assert data["prompt"] == "entities@v1" and data["merged"] is True
    assert len(data["entities"]) == 1  # org і place злито


def test_replay_writes_separate_file_and_checks_saved(monkeypatch, tmp_path) -> None:
    units, *_ = _fake_run(monkeypatch, tmp_path)
    saved = tmp_path / "entities-history11.json"
    ids = sorted(str(u.id) for u in units)
    saved.write_text(json.dumps({"entities": [{"unit_ids": ids}], "merged": True}), "utf-8")
    path = ent.run("history11", "entities@v1", replay=True)
    assert path == tmp_path / "entities-history11.replay.json"
    assert json.loads(saved.read_text("utf-8")) == {"entities": [{"unit_ids": ids}], "merged": True}

    saved.write_text(json.dumps({"entities": [{"unit_ids": ids[:1]}]}), "utf-8")
    with pytest.raises(SystemExit, match="не збігається"):
        ent.run("history11", "entities@v1", replay=True)
