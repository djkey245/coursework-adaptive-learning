"""Ендпоінти учня: цілі, роадмап, правки."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.app import create_app
from al.config import load_config
from al.db.models import PipelineRun
from al.edits.parse import _EditParseOut
from al.llm.base import RawClients
from al.llm.fakes import make_fake_raw_clients
from al.pipeline import make_clients
from al.profile import PROFILES

from .test_book import Mini, make_mini

TOKEN = "learner-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@dataclass
class Env:
    client: TestClient
    engine: Engine
    raw: RawClients
    mini: Mini
    edit_out: list[_EditParseOut]


def _dec_rule(ctx: str, q: str) -> float:
    if "Чи потрібна сфера" in q:
        return 0.9 if "«C»" in q else 0.1
    if "BAD" in ctx:
        return 0.1
    return 0.9 if "«правильна»" in q else 0.1


@pytest.fixture()
def env(clean_db: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    mini = make_mini(clean_db)
    cfg = load_config(PROFILES["default"]).model_dump(mode="json")
    # Міні-граф перевіряє механіку передумов (шари, цикли, правки ребер): режим фіксуємо явно.
    cfg["roadmap"]["ordering"] = "prerequisites"
    with Session(clean_db) as s:
        run = s.get(PipelineRun, mini.run_id)
        assert run is not None
        run.config = cfg
        s.commit()
    edit_out: list[_EditParseOut] = []

    raw = make_fake_raw_clients(
        dec_rule=_dec_rule,
        responses={"edit_parser": lambda _p: edit_out[0]},
    )

    def factory(run_id: UUID, c):  # type: ignore[no-untyped-def]
        return make_clients(clean_db, run_id, c, raw_clients=raw)

    app = create_app(clean_db, clients_factory=factory)
    with TestClient(app, headers=HEADERS) as client:
        yield Env(client, clean_db, raw, mini, edit_out)


def _url(env: Env, tail: str) -> str:
    return f"/v1/runs/{env.mini.run_id}{tail}"


def _overrides(**kw) -> dict:  # type: ignore[no-untyped-def]
    return {k: [str(x) for x in v] for k, v in kw.items()}


def _rm_body(env: Env, **kw) -> dict:  # type: ignore[no-untyped-def]
    body = {
        "targets": [str(env.mini.c)],
        "goal": "Вивчити C",
        "purpose": "exam",
        "overrides": {},
        "hours_per_week": 5.0,
        "deadline": None,
    }
    body.update(kw)
    return body


def _stage_ids(rm: dict) -> list[list[str]]:
    return [st["sphere_ids"] for st in rm["stages"]]


def test_targets_returns_selection(env: Env) -> None:
    r = env.client.post(_url(env, "/targets"), json={"goal": "Вивчити C"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["targets"] == [str(env.mini.c)]
    assert set(body["probs"]) == {str(env.mini.a), str(env.mini.b), str(env.mini.c)}
    assert body["probs"][str(env.mini.c)] > 0.5
    assert isinstance(body["needs_clarification"], bool)


def test_run_not_ready_409(env: Env) -> None:
    other = make_mini(env.engine, status="running")
    r = env.client.post(f"/v1/runs/{other.run_id}/targets", json={"goal": "x"})
    assert r.status_code == 409
    assert r.json()["code"] == "run_not_ready"
    r = env.client.post(f"/v1/runs/{uuid.uuid4()}/targets", json={"goal": "x"})
    assert r.status_code == 404
    assert r.json()["code"] == "run_not_found"


def test_funnel_routes_removed(env: Env) -> None:
    for tail in ("/funnel/next", "/funnel/answer"):
        assert env.client.post(_url(env, tail), json={}).status_code == 404


def test_roadmap_deterministic_without_render(env: Env) -> None:
    r1 = env.client.post(_url(env, "/roadmap"), json=_rm_body(env))
    r2 = env.client.post(_url(env, "/roadmap"), json=_rm_body(env))
    assert r1.status_code == 200, r1.text
    assert r1.json() == r2.json()
    rm = r1.json()
    assert rm["run_id"] == str(env.mini.run_id)
    # a, b — розділ 1, c — розділ 2: етапи за розділами (ADR-0014).
    assert _stage_ids(rm) == [[str(env.mini.a), str(env.mini.b)], [str(env.mini.c)]]
    assert env.raw.gen.calls == []  # type: ignore[attr-defined]
    assert env.raw.dec.calls == []  # type: ignore[attr-defined]


def test_roadmap_known_stays_in_stage_marked(env: Env) -> None:
    """Відмічена тема лишається у своєму етапі з позначкою й не рахується в часі."""
    plain = env.client.post(_url(env, "/roadmap"), json=_rm_body(env)).json()
    body = _rm_body(env, overrides=_overrides(known=[env.mini.a]))
    rm = env.client.post(_url(env, "/roadmap"), json=body).json()
    assert _stage_ids(rm) == _stage_ids(plain)
    assert rm["stages"][0]["marks"]["known"] == [str(env.mini.a)]
    assert rm["total_minutes"] < plain["total_minutes"]


def test_roadmap_render_calls_generative(env: Env) -> None:
    from al.roadmap.render import RoadmapRenderOut, StageRenderOut

    env.raw.gen._responses["roadmap_writer"] = lambda _p: RoadmapRenderOut(  # type: ignore[attr-defined]
        stages=[StageRenderOut(index=0, title="Початок", objective="o", why="w")]
    )
    r = env.client.post(_url(env, "/roadmap"), json=_rm_body(env, render=True))
    assert r.status_code == 200, r.text
    assert r.json()["stages"][0]["title"] == "Початок"
    assert len(env.raw.gen.calls) == 1  # type: ignore[attr-defined]


def test_roadmap_book_ordering_from_run_config(env: Env) -> None:
    """Профіль humanities.yaml будує шлях за порядком книги (ADR-0012)."""
    with Session(env.engine) as s:
        run = s.get(PipelineRun, env.mini.run_id)
        assert run is not None
        run.config = load_config(PROFILES["humanities"]).model_dump(mode="json")
        assert run.config["roadmap"]["ordering"] == "book"
        s.commit()
    rm = env.client.post(_url(env, "/roadmap"), json=_rm_body(env)).json()
    # За книгою C — в іншому розділі, тож жодних передумов; за ребрами було б A, B, C.
    assert _stage_ids(rm) == [[str(env.mini.c)]]


def test_roadmap_cycle_422(env: Env) -> None:
    body = _rm_body(
        env,
        overrides={"extra_edges": [[str(env.mini.c), str(env.mini.a)]]},
    )
    r = env.client.post(_url(env, "/roadmap"), json=body)
    assert r.status_code == 422
    err = r.json()
    assert err["code"] == "cycle"
    assert err["message"] == "Правка створює цикл у плані."
    assert len(err["details"]["cycle"]) >= 2


def _edit_body(env: Env, **kw) -> dict:  # type: ignore[no-untyped-def]
    body = _rm_body(env, message="Я знаю B")
    body.update(kw)
    return body


def test_edits_preview_ops_returns_overrides_after(env: Env) -> None:
    from al.edits.ops import MarkKnown

    env.edit_out.append(
        _EditParseOut(ops=[MarkKnown(sphere_id=env.mini.b)], explanation="Позначимо B")
    )
    body = _edit_body(env, overrides=_overrides(known=[env.mini.a]))
    r = env.client.post(_url(env, "/edits/preview"), json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["kind"] == "ops"
    assert out["ops"][0]["op"] == "mark_known"
    assert out["explanation"] == "Позначимо B"
    assert set(out["overrides_after"]["known"]) == {str(env.mini.a), str(env.mini.b)}
    assert out["diff"]["removed"] == [str(env.mini.b)]
    after = out["roadmap_after"]
    assert _stage_ids(after) == [[str(env.mini.a), str(env.mini.b)], [str(env.mini.c)]]
    assert after["stages"][0]["marks"]["known"] == [str(env.mini.a), str(env.mini.b)]
    assert out["targets_after"] == [str(env.mini.c)]


def test_edits_preview_change_goal_targets_after(env: Env) -> None:
    from al.edits.ops import ChangeGoal

    env.edit_out.append(_EditParseOut(ops=[ChangeGoal(text="Вивчити C ще раз")], explanation="e"))
    r = env.client.post(
        _url(env, "/edits/preview"), json=_edit_body(env, targets=[str(env.mini.b)])
    )
    out = r.json()
    assert out["kind"] == "ops"
    assert out["targets_after"] == [str(env.mini.c)]
    assert out["overrides_after"]["goal"] == "Вивчити C ще раз"


def test_edits_preview_uses_override_hours(env: Env) -> None:
    """Кількість тижнів у roadmap_after рахується з годин із overrides, а не з тіла запиту."""
    from al.edits.ops import MarkKnown

    def weeks(overrides: dict) -> int:
        env.edit_out.clear()
        env.edit_out.append(_EditParseOut(ops=[MarkKnown(sphere_id=env.mini.a)], explanation="e"))
        body = _edit_body(env, hours_per_week=1 / 60, overrides=overrides)
        r = env.client.post(_url(env, "/edits/preview"), json=body)
        assert r.status_code == 200, r.text
        return len(r.json()["roadmap_after"]["weeks"])

    base = weeks({})
    fast = weeks({"hours_per_week": 100.0})
    assert base > 1
    assert fast < base


def test_edits_preview_uses_override_goal(env: Env) -> None:
    from al.edits.ops import MarkKnown

    env.edit_out.append(_EditParseOut(ops=[MarkKnown(sphere_id=env.mini.a)], explanation="e"))
    body = _edit_body(env, overrides={"goal": "Інша ціль"})
    r = env.client.post(_url(env, "/edits/preview"), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["roadmap_after"]["goal"] == "Інша ціль"


def test_edits_preview_clarify(env: Env) -> None:
    env.edit_out.append(_EditParseOut(ops=[], clarify_question="Що саме змінити?"))
    r = env.client.post(_url(env, "/edits/preview"), json=_edit_body(env))
    assert r.status_code == 200
    assert r.json() == {"kind": "clarify", "question": "Що саме змінити?"}


def test_edits_preview_rejected_cycle(env: Env) -> None:
    from al.edits.ops import AddPrerequisite

    env.edit_out.append(
        _EditParseOut(ops=[AddPrerequisite(src_id=env.mini.c, dst_id=env.mini.a)], explanation="e")
    )
    r = env.client.post(_url(env, "/edits/preview"), json=_edit_body(env))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["kind"] == "rejected"
    assert "цикл" in out["reason"]


def test_unknown_sphere_422(env: Env) -> None:
    other = make_mini(env.engine)
    foreign = str(other.a)
    cases = [
        ("/targets", None),
        ("/roadmap", _rm_body(env, targets=[foreign])),
        ("/roadmap", _rm_body(env, overrides=_overrides(known=[other.a]))),
        (
            "/roadmap",
            _rm_body(env, overrides={"removed_edges": [[str(env.mini.a), foreign]]}),
        ),
        ("/edits/preview", _edit_body(env, overrides=_overrides(excluded=[other.a]))),
    ]
    for tail, body in cases:
        if body is None:
            continue
        before = len(env.raw.gen.calls) + len(env.raw.dec.calls)  # type: ignore[attr-defined]
        r = env.client.post(_url(env, tail), json=body)
        assert r.status_code == 422, (tail, r.text)
        err = r.json()
        assert err["code"] == "unknown_sphere"
        assert err["message"] == "Деякі теми не належать до цієї книги."
        assert err["details"]["ids"]
        assert len(env.raw.gen.calls) + len(env.raw.dec.calls) == before  # type: ignore[attr-defined]


def test_unknown_sphere_collects_all_ids(env: Env) -> None:
    x, y = str(uuid.uuid4()), str(uuid.uuid4())
    r = env.client.post(
        _url(env, "/roadmap"),
        json=_rm_body(env, targets=[x, str(env.mini.c)], overrides=_overrides(known=[UUID(y)])),
    )
    assert sorted(r.json()["details"]["ids"]) == sorted([x, y])


def test_roadmap_includes_skills(env: Env) -> None:
    from .test_book import add_skills

    ids = add_skills(env.engine, env.mini)
    body = _rm_body(env, overrides=_overrides(known=[env.mini.a]))
    r1 = env.client.post(_url(env, "/roadmap"), json=body)
    r2 = env.client.post(_url(env, "/roadmap"), json=body)
    assert r1.status_code == 200, r1.text
    assert r1.json() == r2.json()
    skills = r1.json()["skills"]
    # план: B (розділ 1) і C (розділ 2); A відома
    assert [s["skill_id"] for s in skills] == [str(i) for i in ids]
    assert skills[0] == {"skill_id": str(ids[0]), "now": 0.5, "after": 1.0}
    assert skills[1] == {"skill_id": str(ids[1]), "now": 0.0, "after": 1.0}


def test_roadmap_skills_empty_for_old_run(env: Env) -> None:
    rm = env.client.post(_url(env, "/roadmap"), json=_rm_body(env)).json()
    assert rm["skills"] == []


def _quiz(*pairs: tuple[UUID, bool]) -> list[dict]:
    return [{"anchor": f"node:{node}", "correct": ok} for node, ok in pairs]


def test_roadmap_with_quiz_three_scenarios(env: Env) -> None:
    m = env.mini

    def total(quiz: list[dict] | None) -> int:
        body = _rm_body(env) if quiz is None else _rm_body(env, quiz=quiz)
        r = env.client.post(_url(env, "/roadmap"), json=body)
        assert r.status_code == 200, r.text
        return r.json()["total_minutes"]

    right = total(_quiz((m.ch1, True), (m.ch2, True)))
    none = total(None)
    wrong = total(_quiz((m.ch1, False), (m.ch2, False)))
    assert right < none < wrong


def test_roadmap_mastery_summary(env: Env) -> None:
    m = env.mini
    plain = env.client.post(_url(env, "/roadmap"), json=_rm_body(env)).json()
    assert plain["mastery"] is None

    quiz = [
        *_quiz((m.ch1, True), (m.ch2, False)),
        {"anchor": "toc:v1:99:deadbeef", "correct": True},
    ]
    rm = env.client.post(_url(env, "/roadmap"), json=_rm_body(env, quiz=quiz)).json()
    # Одна правильна відповідь на ch1 (A, B) — лише review; ch2 неправильно → C focus.
    assert rm["mastery"] == {
        "known": [],
        "review": [str(m.a), str(m.b)],
        "focus": [str(m.c)],
        "answered": 3,
        "unresolved": 1,
    }
    assert _stage_ids(rm) == [[str(m.a), str(m.b)], [str(m.c)]]
    marks = [st["marks"] for st in rm["stages"]]
    assert marks == [
        {"review": [str(m.a), str(m.b)], "focus": [], "known": []},
        {"review": [], "focus": [str(m.c)], "known": []},
    ]


def test_edits_preview_uses_quiz_levels(env: Env) -> None:
    from al.edits.ops import ChangeGoal

    env.edit_out.append(_EditParseOut(ops=[ChangeGoal(text="Інша")], explanation="e"))
    body = _edit_body(env, quiz=_quiz((env.mini.ch1, True), (env.mini.ch2, False)))
    out = env.client.post(_url(env, "/edits/preview"), json=body).json()
    assert _stage_ids(out["roadmap_after"]) == [
        [str(env.mini.a), str(env.mini.b)],
        [str(env.mini.c)],
    ]
    assert out["roadmap_after"]["mastery"]["focus"] == [str(env.mini.c)]
    assert out["diff"]["minutes_delta"] == 0


def test_roadmap_skills_count_test_known(env: Env) -> None:
    from .test_book import add_skills

    ids = add_skills(env.engine, env.mini)
    # Дві різні правильні відповіді на ch1 → A і B known за тестом.
    quiz = _quiz((env.mini.ch1, True), (env.mini.ch1, True))
    rm = env.client.post(_url(env, "/roadmap"), json=_rm_body(env, quiz=quiz)).json()
    assert rm["mastery"]["known"] == [str(env.mini.a), str(env.mini.b)]
    assert _stage_ids(rm) == [[str(env.mini.c)]]
    # Навичка {B, C}: B відома за тестом → now 0.5.
    assert rm["skills"] == [{"skill_id": str(ids[1]), "now": 0.5, "after": 1.0}]


def test_roadmap_self_level_confident_shortens_path(env: Env) -> None:
    """Самооцінка без тесту: неперевірені теми — повторення, шлях коротший (ADR-0026)."""
    plain = env.client.post(_url(env, "/roadmap"), json=_rm_body(env)).json()
    confident = env.client.post(
        _url(env, "/roadmap"), json=_rm_body(env, self_level="confident")
    ).json()
    assert confident["total_minutes"] < plain["total_minutes"]
    assert set(confident["mastery"]["review"]) >= {str(env.mini.a), str(env.mini.b)}
    assert confident["mastery"]["answered"] == 0


def test_roadmap_known_sections_unresolved_anchor_ignored(env: Env) -> None:
    body = _rm_body(env, known_sections=["toc:v1:999:nothing"])
    rm = env.client.post(_url(env, "/roadmap"), json=body).json()
    plain = env.client.post(_url(env, "/roadmap"), json=_rm_body(env)).json()
    assert rm["total_minutes"] == plain["total_minutes"]
    assert rm["mastery"] is None
