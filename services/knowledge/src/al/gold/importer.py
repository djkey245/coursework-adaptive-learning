"""Імпорт еталона з YAML як нового запуску з перевіркою формату та номерами рядків."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import (
    Chunk,
    DocNode,
    Page,
    PipelineRun,
    Sphere,
    SphereChunk,
    SphereEdge,
    Unit,
    ValidationEvent,
)

VALID_STATUSES = {"proposed", "approved", "rejected"}
VALID_UNIT_TYPES = {"fact", "definition", "principle", "procedure"}


class GoldFormatError(Exception):
    """Помилка формату чи посилань у YAML-еталоні з номером рядка."""

    def __init__(self, line: int, message: str) -> None:
        self.line = line
        self.message = message
        super().__init__(f"Рядок {line}: {message}")


def _node_line(node: yaml.Node) -> int:
    return int(node.start_mark.line) + 1


def _mapping_items(node: yaml.Node, context: str) -> dict[str, tuple[yaml.Node, int]]:
    if not isinstance(node, yaml.MappingNode):
        raise GoldFormatError(_node_line(node), f"{context} має бути словником (mapping)")
    out: dict[str, tuple[yaml.Node, int]] = {}
    for k_node, v_node in node.value:
        key = str(yaml.safe_load(yaml.serialize(k_node)))
        out[key] = (v_node, _node_line(v_node))
    return out


def _scalar_value(node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        if node.tag == "tag:yaml.org,2002:null":
            return None
        if node.tag == "tag:yaml.org,2002:float":
            return float(node.value)
        if node.tag == "tag:yaml.org,2002:int":
            return int(node.value)
        return node.value
    raise GoldFormatError(_node_line(node), "Очікувалося скалярне значення")


def _parse_uuid(raw: Any, line: int, label: str) -> UUID:
    try:
        return UUID(str(raw))
    except ValueError as exc:
        raise GoldFormatError(line, f"Некоректний UUID для {label}: {raw!r}") from exc


def import_gold(session: Session, run_id: UUID, yaml_text: str) -> PipelineRun:
    """Валідує YAML еталона й створює новий PipelineRun(gold_of_run_id=run_id)."""
    try:
        root_node = yaml.compose(yaml_text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = (mark.line + 1) if mark is not None else 1
        raise GoldFormatError(line, f"Синтаксична помилка YAML: {exc}") from exc

    if root_node is None:
        raise GoldFormatError(1, "Порожній YAML-файл")

    top = _mapping_items(root_node, "Корінь YAML")
    if "spheres" not in top:
        raise GoldFormatError(1, "Відсутній обов'язковий ключ 'spheres'")
    spheres_seq_node, _ = top["spheres"]
    if not isinstance(spheres_seq_node, yaml.SequenceNode):
        raise GoldFormatError(_node_line(spheres_seq_node), "'spheres' має бути списком")

    orig_run = session.get(PipelineRun, run_id)
    if orig_run is None:
        raise KeyError(f"Вихідний запуск {run_id} не знайдено")

    orig_spheres = {
        s.id: s
        for s in session.execute(select(Sphere).where(Sphere.run_id == run_id)).scalars().all()
    }
    orig_units = {
        u.id: u for u in session.execute(select(Unit).where(Unit.run_id == run_id)).scalars().all()
    }
    orig_edges = {
        e.id: e
        for e in session.execute(
            select(SphereEdge).where(SphereEdge.run_id == run_id, SphereEdge.type == "prerequisite")
        )
        .scalars()
        .all()
    }
    orig_chunks = {
        c.id: c
        for c in session.execute(select(Chunk).where(Chunk.run_id == run_id)).scalars().all()
    }

    parsed_spheres: list[dict[str, Any]] = []
    ref_to_new_id: dict[str, UUID] = {}

    for sp_node in spheres_seq_node.value:
        sp_line = _node_line(sp_node)
        sp_map = _mapping_items(sp_node, "Сфера")
        for req in ("name", "description", "status"):
            if req not in sp_map:
                raise GoldFormatError(sp_line, f"У сфері відсутнє поле '{req}'")

        name = str(_scalar_value(sp_map["name"][0])).strip()
        desc = str(_scalar_value(sp_map["description"][0])).strip()
        status = str(_scalar_value(sp_map["status"][0])).strip()
        if status not in VALID_STATUSES:
            raise GoldFormatError(sp_map["status"][1], f"Неприпустимий status: {status!r}")

        orig_id: UUID | None = None
        if "id" in sp_map and _scalar_value(sp_map["id"][0]) is not None:
            orig_id = _parse_uuid(_scalar_value(sp_map["id"][0]), sp_map["id"][1], "sphere.id")
            if orig_id not in orig_spheres:
                raise GoldFormatError(sp_map["id"][1], f"Невідомий sphere.id: {orig_id}")
        new_id = uuid.uuid4()
        if orig_id is not None:
            ref_to_new_id[str(orig_id)] = new_id
        ref_to_new_id[name] = new_id

        units_data: list[dict[str, Any]] = []
        if "units" in sp_map:
            u_seq = sp_map["units"][0]
            if not isinstance(u_seq, yaml.SequenceNode):
                raise GoldFormatError(_node_line(u_seq), "'units' має бути списком")
            for u_node in u_seq.value:
                u_line = _node_line(u_node)
                u_map = _mapping_items(u_node, "ОЗ")
                for req in ("type", "text", "quote", "status"):
                    if req not in u_map:
                        raise GoldFormatError(u_line, f"У ОЗ відсутнє поле '{req}'")
                u_type = str(_scalar_value(u_map["type"][0])).strip()
                if u_type not in VALID_UNIT_TYPES:
                    raise GoldFormatError(u_map["type"][1], f"Неприпустимий type ОЗ: {u_type!r}")
                u_status = str(_scalar_value(u_map["status"][0])).strip()
                if u_status not in VALID_STATUSES:
                    raise GoldFormatError(
                        u_map["status"][1], f"Неприпустимий status ОЗ: {u_status!r}"
                    )
                u_orig_id: UUID | None = None
                if "id" in u_map and _scalar_value(u_map["id"][0]) is not None:
                    u_orig_id = _parse_uuid(
                        _scalar_value(u_map["id"][0]), u_map["id"][1], "unit.id"
                    )
                    if u_orig_id not in orig_units:
                        raise GoldFormatError(u_map["id"][1], f"Невідомий unit.id: {u_orig_id}")
                u_chunk_id: UUID | None = None
                if "chunk_id" in u_map and _scalar_value(u_map["chunk_id"][0]) is not None:
                    u_chunk_id = _parse_uuid(
                        _scalar_value(u_map["chunk_id"][0]), u_map["chunk_id"][1], "unit.chunk_id"
                    )
                    if u_chunk_id not in orig_chunks:
                        raise GoldFormatError(
                            u_map["chunk_id"][1], f"Невідомий chunk_id: {u_chunk_id}"
                        )
                units_data.append(
                    {
                        "new_id": uuid.uuid4(),
                        "orig_id": u_orig_id,
                        "type": u_type,
                        "text": str(_scalar_value(u_map["text"][0])).strip(),
                        "quote": str(_scalar_value(u_map["quote"][0])).strip(),
                        "chunk_id": u_chunk_id,
                        "status": u_status,
                    }
                )

        parsed_spheres.append(
            {
                "new_id": new_id,
                "orig_id": orig_id,
                "name": name,
                "description": desc,
                "status": status,
                "units": units_data,
            }
        )

    parsed_edges: list[dict[str, Any]] = []
    if "prerequisites" in top:
        e_seq = top["prerequisites"][0]
        if not isinstance(e_seq, yaml.SequenceNode):
            raise GoldFormatError(_node_line(e_seq), "'prerequisites' має бути списком")
        for e_node in e_seq.value:
            e_line = _node_line(e_node)
            e_map = _mapping_items(e_node, "Ребро передумови")
            for req in ("src", "dst", "status"):
                if req not in e_map:
                    raise GoldFormatError(e_line, f"У ребрі відсутнє поле '{req}'")
            src_raw = str(_scalar_value(e_map["src"][0])).strip()
            dst_raw = str(_scalar_value(e_map["dst"][0])).strip()
            if src_raw not in ref_to_new_id:
                raise GoldFormatError(
                    e_map["src"][1], f"Ребро посилається на невідомий src: {src_raw!r}"
                )
            if dst_raw not in ref_to_new_id:
                raise GoldFormatError(
                    e_map["dst"][1], f"Ребро посилається на невідомий dst: {dst_raw!r}"
                )
            e_status = str(_scalar_value(e_map["status"][0])).strip()
            if e_status not in VALID_STATUSES:
                raise GoldFormatError(
                    e_map["status"][1], f"Неприпустимий status ребра: {e_status!r}"
                )
            e_orig_id: UUID | None = None
            if "id" in e_map and _scalar_value(e_map["id"][0]) is not None:
                e_orig_id = _parse_uuid(_scalar_value(e_map["id"][0]), e_map["id"][1], "edge.id")
                if e_orig_id not in orig_edges:
                    raise GoldFormatError(e_map["id"][1], f"Невідомий edge.id: {e_orig_id}")
            p_val: float | None = None
            if "p" in e_map and _scalar_value(e_map["p"][0]) is not None:
                p_val = float(_scalar_value(e_map["p"][0]))
            parsed_edges.append(
                {
                    "new_id": uuid.uuid4(),
                    "orig_id": e_orig_id,
                    "src_id": ref_to_new_id[src_raw],
                    "dst_id": ref_to_new_id[dst_raw],
                    "p": p_val,
                    "status": e_status,
                }
            )

    # Усі перевірки пройдено — створюємо новий еталонний запуск.
    gold_run = PipelineRun(
        book_id=orig_run.book_id,
        config=orig_run.config,
        config_hash=orig_run.config_hash,
        status="done",
        steps=orig_run.steps,
        gold_of_run_id=orig_run.id,
    )
    session.add(gold_run)
    session.flush()

    # Копіюємо джерельний шар (сторінки, дерево, чанки) з картою відповідності ID.
    orig_pages = session.execute(select(Page).where(Page.run_id == run_id)).scalars().all()
    for p in orig_pages:
        session.add(Page(run_id=gold_run.id, page_no=p.page_no, text=p.text))

    orig_nodes = (
        session.execute(select(DocNode).where(DocNode.run_id == run_id).order_by(DocNode.ordinal))
        .scalars()
        .all()
    )
    node_map: dict[UUID, UUID] = {n.id: uuid.uuid4() for n in orig_nodes}
    for n in orig_nodes:
        session.add(
            DocNode(
                id=node_map[n.id],
                run_id=gold_run.id,
                parent_id=node_map[n.parent_id] if n.parent_id else None,
                level=n.level,
                ordinal=n.ordinal,
                title=n.title,
                page_start=n.page_start,
                page_end=n.page_end,
                char_start=n.char_start,
                char_end=n.char_end,
                path=n.path,
                summary=n.summary,
            )
        )
    session.flush()

    chunk_map: dict[UUID, UUID] = {cid: uuid.uuid4() for cid in orig_chunks}
    for cid, ch in orig_chunks.items():
        session.add(
            Chunk(
                id=chunk_map[cid],
                run_id=gold_run.id,
                doc_node_id=node_map[ch.doc_node_id],
                ordinal=ch.ordinal,
                text=ch.text,
                prefix=ch.prefix,
                page_start=ch.page_start,
                page_end=ch.page_end,
                embedding=ch.embedding,
                tsv=ch.tsv,
            )
        )
    session.flush()

    gold_map_spheres: dict[str, str] = {}
    gold_map_units: dict[str, str] = {}
    gold_map_edges: dict[str, str] = {}

    for order_idx, sp_data in enumerate(parsed_spheres):
        orig = orig_spheres.get(sp_data["orig_id"]) if sp_data["orig_id"] else None
        changed = (
            orig is None
            or orig.name != sp_data["name"]
            or orig.description != sp_data["description"]
            or orig.status != sp_data["status"]
        )
        new_sp = Sphere(
            id=sp_data["new_id"],
            run_id=gold_run.id,
            origin="author" if changed else orig.origin,
            p=orig.p if orig else None,
            status=sp_data["status"],
            status_reason="gold_rejected" if sp_data["status"] == "rejected" and changed else None,
            model=orig.model if orig else None,
            name=sp_data["name"],
            description=sp_data["description"],
            language=orig.language if orig else "uk",
            doc_node_id=node_map.get(orig.doc_node_id) if (orig and orig.doc_node_id) else None,
            book_order=orig.book_order if orig else order_idx,
            embedding=orig.embedding if orig else None,
        )
        session.add(new_sp)
        if orig is not None:
            gold_map_spheres[str(orig.id)] = str(new_sp.id)
        session.flush()

        for u_data in sp_data["units"]:
            u_orig = orig_units.get(u_data["orig_id"]) if u_data["orig_id"] else None
            u_changed = (
                u_orig is None
                or u_orig.type != u_data["type"]
                or u_orig.text != u_data["text"]
                or u_orig.quote != u_data["quote"]
                or u_orig.status != u_data["status"]
            )
            mapped_cids = [chunk_map[u_data["chunk_id"]]] if u_data["chunk_id"] in chunk_map else []
            new_u = Unit(
                id=u_data["new_id"],
                run_id=gold_run.id,
                sphere_id=new_sp.id,
                origin="author" if u_changed else u_orig.origin,
                p=u_orig.p if u_orig else None,
                status=u_data["status"],
                model=u_orig.model if u_orig else None,
                evidence_chunk_ids=mapped_cids,
                type=u_data["type"],
                text=u_data["text"],
                language=u_orig.language if u_orig else "uk",
                quote=u_data["quote"],
            )
            session.add(new_u)
            if u_orig is not None:
                gold_map_units[str(u_orig.id)] = str(new_u.id)

    orig_sc = (
        session.execute(select(SphereChunk).where(SphereChunk.run_id == run_id)).scalars().all()
    )
    for sc in orig_sc:
        mapped_sp = gold_map_spheres.get(str(sc.sphere_id))
        mapped_ch = chunk_map.get(sc.chunk_id)
        if mapped_sp and mapped_ch:
            session.add(
                SphereChunk(
                    run_id=gold_run.id,
                    sphere_id=UUID(mapped_sp),
                    chunk_id=mapped_ch,
                    rank=sc.rank,
                    p=sc.p,
                    origin=sc.origin,
                    status=sc.status,
                    model=sc.model,
                    evidence_chunk_ids=[mapped_ch],
                )
            )

    for e_data in parsed_edges:
        e_orig = orig_edges.get(e_data["orig_id"]) if e_data["orig_id"] else None
        e_changed = (
            e_orig is None
            or e_orig.status != e_data["status"]
            or gold_map_spheres.get(str(e_orig.src_id)) != str(e_data["src_id"])
            or gold_map_spheres.get(str(e_orig.dst_id)) != str(e_data["dst_id"])
        )
        new_e = SphereEdge(
            id=e_data["new_id"],
            run_id=gold_run.id,
            src_id=e_data["src_id"],
            dst_id=e_data["dst_id"],
            type="prerequisite",
            p=e_data["p"],
            origin="author" if e_changed else e_orig.origin,
            status=e_data["status"],
            model=e_orig.model if e_orig else None,
            candidate_source=e_orig.candidate_source if e_orig else [],
        )
        session.add(new_e)
        if e_orig is not None:
            gold_map_edges[str(e_orig.id)] = str(new_e.id)

    session.add(
        ValidationEvent(
            run_id=gold_run.id,
            step="gold",
            kind="gold_map",
            payload={
                "source_run_id": str(orig_run.id),
                "spheres": gold_map_spheres,
                "units": gold_map_units,
                "edges": gold_map_edges,
            },
        )
    )
    session.flush()
    return gold_run
