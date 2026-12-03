"""Читання графа книги: звіт, граф, картка сфери."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.db.models import (
    AssocEdge,
    Book,
    BookEntity,
    Chunk,
    DocNode,
    LlmCall,
    PipelineRun,
    Sphere,
    SphereEdge,
    Unit,
    UnitEntity,
    UnitLink,
)
from al.report.build import build_report, compute_report_data


@dataclass
class Mini:
    run_id: UUID
    ch1: UUID
    ch2: UUID
    a: UUID
    b: UUID
    c: UUID
    merged: UUID
    rejected_sphere: UUID
    unit_ids: dict[str, UUID] = field(default_factory=dict)


def _unit(s: Session, run: UUID, sphere: UUID, type_: str, text: str, **kw) -> Unit:
    u = Unit(run_id=run, sphere_id=sphere, type=type_, text=text, language="uk", quote=text, **kw)
    s.add(u)
    s.flush()
    return u


def make_mini(engine: Engine, *, status: str = "done") -> Mini:
    """Два розділи; сфери A, B (розділ 1), C (розділ 2, без ОЗ); злита й відхилена сфери."""
    with Session(engine) as s:
        book = Book(
            title="Книга",
            source_path="/tmp/x.pdf",
            source_sha256=uuid.uuid4().hex,
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = PipelineRun(book_id=book.id, config={}, config_hash="h", status=status)
        s.add(run)
        s.flush()
        rid = run.id

        def node(parent, level, ordinal, title, ps, pe):
            n = DocNode(
                run_id=rid,
                parent_id=parent,
                level=level,
                ordinal=ordinal,
                title=title,
                page_start=ps,
                page_end=pe,
                char_start=0,
                char_end=10,
                path=title,
            )
            s.add(n)
            s.flush()
            return n.id

        root = node(None, 0, 0, "Книга", 1, 20)
        ch1 = node(root, 1, 1, "Розділ 1", 1, 10)
        ch2 = node(root, 1, 2, "Розділ 2", 11, 20)
        sec = node(ch1, 2, 3, "Підрозділ", 1, 5)

        chunk = Chunk(
            run_id=rid,
            doc_node_id=ch1,
            ordinal=0,
            text="слово " * 5,
            prefix="",
            page_start=3,
            page_end=4,
        )
        s.add(chunk)
        s.flush()

        def sphere(name, order, node_id, **kw):
            sp = Sphere(
                run_id=rid,
                name=name,
                description=f"Опис {name}",
                language="uk",
                book_order=order,
                doc_node_id=node_id,
                **kw,
            )
            s.add(sp)
            s.flush()
            return sp.id

        a = sphere("A", 0, sec)
        b = sphere("B", 1, ch1)
        c = sphere("C", 2, ch2)
        merged = sphere("M", 3, ch1, merged_into=a)
        rej = sphere("R", 4, ch1, status="rejected")

        ua = _unit(s, rid, a, "definition", "ua1", evidence_chunk_ids=[chunk.id])
        ub1 = _unit(s, rid, b, "fact", "ub1")
        ub2 = _unit(s, rid, b, "fact", "ub2")
        _unit(s, rid, b, "fact", "ub-rej", status="rejected")
        _unit(s, rid, rej, "fact", "ur", status="rejected")

        def edge(src, dst, type_="prerequisite", status="proposed", p=0.9):
            s.add(SphereEdge(run_id=rid, src_id=src, dst_id=dst, type=type_, status=status, p=p))

        edge(a, b)  # A — передумова B (всередині розділу 1)
        edge(b, c)  # між розділами
        edge(a, c, status="rejected")
        edge(a, rej)  # до відхиленої сфери
        edge(a, b, type_="encompasses", p=0.5)
        s.add(AssocEdge(run_id=rid, src_id=a, dst_id=c, type="related_to", p=0.7))
        s.add(AssocEdge(run_id=rid, src_id=a, dst_id=b, type="related_to", status="rejected"))

        ent = BookEntity(run_id=rid, name="Київ", kind="place", n_units=2)
        s.add(ent)
        s.flush()
        s.add(
            UnitEntity(
                run_id=rid,
                unit_id=ua.id,
                entity_id=ent.id,
                name="Київ",
                kind="place",
                surface="Києві",
            )
        )
        s.add(
            UnitEntity(
                run_id=rid,
                unit_id=ub1.id,
                entity_id=ent.id,
                name="Київ",
                kind="place",
                surface="Київ",
            )
        )
        s.add(
            UnitLink(
                run_id=rid, src_unit_id=ua.id, dst_unit_id=ub1.id, type="precedes", source="dates"
            )
        )
        s.add(
            LlmCall(
                run_id=rid,
                step="extract",
                role="work",
                kind="generate",
                model="m",
                input_hash="h",
                cost_usd=0.25,
            )
        )
        s.add(
            LlmCall(
                run_id=rid,
                step="edges",
                role="work",
                kind="generate",
                model="m",
                input_hash="h2",
                cost_usd=0.5,
            )
        )
        s.commit()
        return Mini(
            run_id=rid,
            ch1=ch1,
            ch2=ch2,
            a=a,
            b=b,
            c=c,
            merged=merged,
            rejected_sphere=rej,
            unit_ids={"ua": ua.id, "ub1": ub1.id, "ub2": ub2.id},
        )


def test_report_funnel_counts(clean_db: Engine) -> None:
    m = make_mini(clean_db)
    with Session(clean_db) as s:
        data = compute_report_data(s, m.run_id)
    assert data.funnel.model_dump() == {
        "pages": 20,
        "chunks": 1,
        "spheres": 3,
        "spheres_merged": 1,
        "units": 3,
        "units_rejected": 2,
        "prerequisites": 2,
        "prerequisite_candidates": 3,
    }
    assert data.unit_types == {"definition": 1, "fact": 2}
    assert data.cost_usd == 0.75
    assert data.entities is not None and data.entities["count"] == 1
    by = {r.title: r for r in data.by_section}
    assert list(by) == ["Розділ 1", "Розділ 2"]
    assert (by["Розділ 1"].spheres, by["Розділ 1"].units) == (2, 3)
    assert by["Розділ 1"].units_per_10_pages == 3.0
    assert by["Розділ 1"].links == 2
    assert (by["Розділ 2"].spheres, by["Розділ 2"].units, by["Розділ 2"].links) == (1, 0, 1)
    assert any("«C»" in w for w in data.warnings)  # сфера C без ОЗ
    assert any("Відкинуто" in w for w in data.warnings)  # 2 з 5 > 30 %


def test_report_html_unchanged_shape(clean_db: Engine) -> None:
    m = make_mini(clean_db)
    with Session(clean_db) as s:
        html = build_report(s, m.run_id)
    assert html.lstrip().lower().startswith("<!doctype html")
    assert "<h1>Звіт конвеєра: Книга</h1>" in html
    for heading in (
        "Статуси кроків",
        "Граф передумов",
        "Дерево документа",
        "Сфери та одиниці знання",
        "Відхилені ОЗ та ребра",
        "Асоціативні ребра",
        "Сутності",
        "Вартість і токени за кроками",
    ):
        assert f"<h2>{heading}</h2>" in html
    assert "<strong>Сфер у графі:</strong> 3" in html
    assert "$0.750000" in html  # сума llm_calls
    assert "<th>Сутностей</th><td>1</td>" in html
    assert "<th>Зв'язків precedes</th><td>1</td>" in html
    assert "<small>(2 ОЗ," in html  # сфера B: прийняті ОЗ


def test_report_endpoint(api_client: TestClient, clean_db: Engine) -> None:
    m = make_mini(clean_db)
    r = api_client.get(f"/v1/runs/{m.run_id}/report")
    assert r.status_code == 200
    assert r.json()["funnel"]["spheres"] == 3


def test_graph_edge_direction(api_client: TestClient, clean_db: Engine) -> None:
    m = make_mini(clean_db)
    body = api_client.get(f"/v1/runs/{m.run_id}/graph").json()
    pre = [e for e in body["edges"] if e["type"] == "prerequisite"]
    assert {"src": str(m.a), "dst": str(m.b), "type": "prerequisite", "p": 0.9} in pre
    assert not any(e["src"] == str(m.b) and e["dst"] == str(m.a) for e in pre)


def test_graph_excludes_rejected(api_client: TestClient, clean_db: Engine) -> None:
    m = make_mini(clean_db)
    body = api_client.get(f"/v1/runs/{m.run_id}/graph").json()
    sphere_ids = {x["id"] for x in body["spheres"]}
    assert sphere_ids == {str(m.a), str(m.b), str(m.c)}
    assert {u["text"] for u in body["units"]} == {"ua1", "ub1", "ub2"}
    assert {(e["src"], e["dst"], e["type"]) for e in body["edges"]} == {
        (str(m.a), str(m.b), "prerequisite"),
        (str(m.b), str(m.c), "prerequisite"),
        (str(m.a), str(m.b), "encompasses"),
    }
    assert [(x["src"], x["dst"]) for x in body["associations"]] == [(str(m.a), str(m.c))]
    assert len(body["tree"]) == 4
    assert body["entities"][0]["name"] == "Київ"
    assert len(body["entities"][0]["unit_ids"]) == 2
    assert len(body["precedes"]) == 1
    sph = {x["id"]: x for x in body["spheres"]}
    assert sph[str(m.b)]["unit_count"] == 2


def test_sphere_card_neighbours(api_client: TestClient, clean_db: Engine) -> None:
    m = make_mini(clean_db)
    body = api_client.get(f"/v1/runs/{m.run_id}/spheres/{m.b}").json()
    assert body["sphere"]["id"] == str(m.b)
    assert len(body["units"]) == 2
    assert body["prerequisites"] == [{"id": str(m.a), "name": "A"}]
    assert body["dependents"] == [{"id": str(m.c), "name": "C"}]


def test_sphere_from_other_run_404(api_client: TestClient, clean_db: Engine) -> None:
    m = make_mini(clean_db)
    other = make_mini(clean_db)
    r = api_client.get(f"/v1/runs/{other.run_id}/spheres/{m.a}")
    assert r.status_code == 404
    assert r.json()["code"] == "sphere_not_found"
    for sid in (m.merged, m.rejected_sphere):
        assert api_client.get(f"/v1/runs/{m.run_id}/spheres/{sid}").status_code == 404


def test_not_ready_409(api_client: TestClient, clean_db: Engine) -> None:
    m = make_mini(clean_db, status="running")
    for path in ("report", "graph", f"spheres/{m.a}"):
        r = api_client.get(f"/v1/runs/{m.run_id}/{path}")
        assert r.status_code == 409
        assert r.json()["code"] == "run_not_ready"


def test_unknown_run_404(api_client: TestClient) -> None:
    r = api_client.get(f"/v1/runs/{uuid.uuid4()}/graph")
    assert r.status_code == 404 and r.json()["code"] == "run_not_found"


def add_skills(engine: Engine, mini: Mini) -> list[UUID]:
    """Дві навички: {A, B, злита} і {B, C} (ordinal 0 і 1)."""
    from al.db.models import Skill, SkillSphere

    ids: list[UUID] = []
    with Session(engine) as s:
        for ordinal, spheres in enumerate([[mini.a, mini.b, mini.merged], [mini.b, mini.c]]):
            sk = Skill(
                run_id=mini.run_id,
                ordinal=ordinal,
                name=f"Навичка {ordinal}",
                description="Опис",
                model="m",
                prompt="skills@v1",
            )
            s.add(sk)
            s.flush()
            for sid in spheres:
                s.add(SkillSphere(skill_id=sk.id, sphere_id=sid))
            ids.append(sk.id)
        s.commit()
    return ids


def test_get_skills_empty_for_old_run(api_client: TestClient, clean_db: Engine) -> None:
    mini = make_mini(clean_db)
    r = api_client.get(f"/v1/runs/{mini.run_id}/skills")
    assert r.status_code == 200, r.text
    assert r.json() == []


def test_get_skills_lists_sphere_ids(api_client: TestClient, clean_db: Engine) -> None:
    mini = make_mini(clean_db)
    ids = add_skills(clean_db, mini)
    r = api_client.get(f"/v1/runs/{mini.run_id}/skills")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["id"] for x in body] == [str(i) for i in ids]
    assert [x["ordinal"] for x in body] == [0, 1]
    assert body[0]["name"] == "Навичка 0"
    # злита сфера не потрапляє до канонічного складу навички
    assert set(body[0]["sphere_ids"]) == {str(mini.a), str(mini.b)}
    assert set(body[1]["sphere_ids"]) == {str(mini.b), str(mini.c)}


def test_get_skills_run_not_ready(api_client: TestClient, clean_db: Engine) -> None:
    mini = make_mini(clean_db, status="running")
    r = api_client.get(f"/v1/runs/{mini.run_id}/skills")
    assert r.status_code == 409


def test_report_skips_service_sections(clean_db: Engine) -> None:
    m = make_mini(clean_db)
    with Session(clean_db) as s:
        root = s.get(DocNode, m.ch1).parent_id  # type: ignore[union-attr]
        for i, title in enumerate(["Предисловие", "Ответы к упражнениям", "Розділ 3"]):
            s.add(
                DocNode(
                    run_id=m.run_id,
                    parent_id=root,
                    level=1,
                    ordinal=10 + i,
                    title=title,
                    page_start=21 + i,
                    page_end=21 + i,
                    char_start=0,
                    char_end=10,
                    path=title,
                    is_service=title != "Розділ 3",
                )
            )
        s.commit()
        data = compute_report_data(s, m.run_id)
    empty = [w for w in data.warnings if "не має жодної теми" in w]
    # Службові розділи (позначка моделі) не дають ні рядка, ні попередження.
    assert empty == ["Розділ «Розділ 3» не має жодної теми."]
    titles = [r.title for r in data.by_section]
    assert "Розділ 3" in titles and "Предисловие" not in titles
