"""Тести HTML-звіту запуску конвеєра."""

from __future__ import annotations

import json
import re
import uuid

from sqlalchemy.orm import Session

from al.db.models import (
    AssocEdge,
    Book,
    DocNode,
    LlmCall,
    PipelineRun,
    Sphere,
    SphereEdge,
    Unit,
    ValidationEvent,
)
from al.report.build import build_report


def test_report_contains_spheres_reasons_cost_json_and_escaping(
    db_session: Session,
) -> None:
    book = Book(
        title="Історія України",
        source_path="/tmp/r.pdf",
        source_sha256=f"rep-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(
        book_id=book.id,
        config={},
        config_hash="abcdef123456",
        status="done",
        steps={"tree": {"status": "done", "stats": {"strategy": "toc"}}},
    )
    db_session.add(run)
    db_session.flush()

    db_session.add(
        DocNode(
            run_id=run.id,
            level=0,
            ordinal=0,
            title="Історія України",
            page_start=1,
            page_end=2,
            char_start=0,
            char_end=100,
            path="Історія України",
        )
    )
    s1 = Sphere(
        run_id=run.id,
        name="<b>Небезпечний заголовок</b>",
        description="Опис 1",
        language="uk",
        book_order=0,
    )
    s2 = Sphere(
        run_id=run.id,
        name="Переяславська рада",
        description="Опис 2",
        language="uk",
        book_order=1,
    )
    db_session.add_all([s1, s2])
    db_session.flush()

    db_session.add_all(
        [
            Unit(
                run_id=run.id,
                sphere_id=s1.id,
                type="fact",
                text="Підтверджена ОЗ",
                language="uk",
                quote="Цитата",
                status="proposed",
            ),
            Unit(
                run_id=run.id,
                sphere_id=s1.id,
                type="fact",
                text="Погана ОЗ 1",
                language="uk",
                quote="Ц1",
                status="rejected",
                status_reason="ungrounded",
                p=0.2,
            ),
            Unit(
                run_id=run.id,
                sphere_id=s1.id,
                type="fact",
                text="Погана ОЗ 2",
                language="uk",
                quote="Ц2",
                status="rejected",
                status_reason="invalid_evidence",
            ),
        ]
    )
    db_session.add_all(
        [
            SphereEdge(
                run_id=run.id,
                src_id=s1.id,
                dst_id=s2.id,
                type="prerequisite",
                p=0.9,
                status="proposed",
            ),
            SphereEdge(
                run_id=run.id,
                src_id=s2.id,
                dst_id=s1.id,
                type="prerequisite",
                p=0.4,
                status="rejected",
                status_reason="cycle_break",
            ),
        ]
    )
    db_session.add(
        AssocEdge(
            run_id=run.id,
            src_id=s1.id,
            dst_id=s2.id,
            type="causes",
            p=0.8,
        )
    )
    db_session.add(
        ValidationEvent(
            run_id=run.id,
            step="validate",
            kind="cycle_broken",
            payload={
                "cycle": ["A", "B"],
                "removed": {"src": str(s2.id), "dst": str(s1.id), "p": 0.4},
            },
        )
    )
    db_session.add(
        LlmCall(
            run_id=run.id,
            step="extract",
            role="extractor",
            kind="generate",
            model="gemini-3.5-flash-lite",
            input_hash="h1",
            input_tokens=1000,
            output_tokens=200,
            cost_usd=0.0008,
            latency_ms=50,
            cached=False,
        )
    )
    db_session.flush()

    html = build_report(db_session, run.id)
    assert "Переяславська рада" in html
    assert "&lt;b&gt;Небезпечний заголовок&lt;/b&gt;" in html
    assert "<b>Небезпечний заголовок</b>" not in html
    assert "cycle_break" in html
    assert "ungrounded" in html
    assert "invalid_evidence" in html
    assert "extract" in html

    m = re.search(
        r'<script type="application/json" id="graph">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert m is not None
    parsed = json.loads(m.group(1))
    assert len(parsed["nodes"]) == 2


def _run_with_units(db: Session, n: int, *, rejected: int = 0) -> tuple[PipelineRun, list[Unit]]:
    book = Book(
        title="Історія",
        source_path="/tmp/e.pdf",
        source_sha256=f"ent-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db.add(book)
    db.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h" * 12, status="done", steps={})
    db.add(run)
    db.flush()
    sp = Sphere(run_id=run.id, name="С", description="Д", language="uk", book_order=0)
    db.add(sp)
    db.flush()
    units = [
        Unit(
            run_id=run.id,
            sphere_id=sp.id,
            type="fact",
            text=f"ОЗ {i}",
            language="uk",
            quote="Ц",
            status="rejected" if i >= n - rejected else "proposed",
        )
        for i in range(n)
    ]
    db.add_all(units)
    db.flush()
    return run, units


def test_report_entities_section(db_session: Session) -> None:
    from al.db.models import BookEntity, UnitEntity, UnitLink

    # 4 невідхилені ОЗ + 1 відхилена (її згадка не рахується).
    run, units = _run_with_units(db_session, 5, rejected=1)
    hm = BookEntity(run_id=run.id, name="Богдан Хмельницький", kind="person", n_units=3)
    kyiv = BookEntity(run_id=run.id, name="Київ", kind="place", n_units=1)
    ukr = BookEntity(run_id=run.id, name="Україна", kind="place", generic=True, n_units=4)
    db_session.add_all([hm, kyiv, ukr])
    db_session.flush()
    mentions = [
        (units[0], hm),
        (units[1], hm),
        (units[2], hm),
        (units[0], kyiv),
        (units[0], ukr),
        (units[1], ukr),
        (units[4], hm),  # відхилена ОЗ
        (units[3], None),  # згадка, яку крок entities не прив'язав
    ]
    db_session.add_all(
        [
            UnitEntity(
                run_id=run.id,
                unit_id=u.id,
                entity_id=e.id if e else None,
                name=e.name if e else "Невідомо",
                kind=e.kind if e else "concept",
                surface="x",
            )
            for u, e in mentions
        ]
    )
    db_session.add_all(
        [
            UnitLink(
                run_id=run.id,
                src_unit_id=units[0].id,
                dst_unit_id=units[1].id,
                type="precedes",
                source="dates",
                evidence={},
            ),
            UnitLink(
                run_id=run.id,
                src_unit_id=units[1].id,
                dst_unit_id=units[2].id,
                type="precedes",
                source="dates",
                evidence={},
            ),
        ]
    )
    db_session.flush()

    html = build_report(db_session, run.id)
    assert "<h2>Сутності</h2>" in html
    m = re.search(r'<section id="entities">(.*?)</section>', html, re.DOTALL)
    assert m is not None
    sec = m.group(1)

    def cell(label: str) -> str:
        mm = re.search(rf"<th>{label}</th>\s*<td>(.*?)</td>", sec)
        assert mm is not None, label
        return mm.group(1)

    assert cell("Сутностей") == "3"
    assert cell("Частка generic") == "33.3%"
    # 6 прив'язаних згадок на 4 невідхилені ОЗ (неприв'язана не рахується).
    assert cell("Згадок на ОЗ") == "1.50"
    # Згадки мають 3 з 4 ОЗ.
    assert cell("ОЗ зі згадками") == "75.0%"
    assert cell("Зв'язків precedes") == "2"
    top = re.findall(r'<li class="entity">(.*?)</li>', sec)
    assert top == [
        "Богдан Хмельницький <small>(person, 3 ОЗ)</small>",
        "Київ <small>(place, 1 ОЗ)</small>",
    ]


def test_report_without_entities_has_no_section(db_session: Session) -> None:
    run, _ = _run_with_units(db_session, 2)
    html = build_report(db_session, run.id)
    assert "Сутності" not in html
    assert 'id="entities"' not in html
