"""Тести CLI build / estimate / activate."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from sqlalchemy import Engine
from typer.testing import CliRunner

from al.cli import app
from al.config import load_config
from al.db.models import Book
from al.db.session import session_scope
from al.pipeline import create_run, get_or_create_book


def _make_pdf(path: Path) -> None:
    doc = pymupdf.open()
    for i in range(3):
        p = doc.new_page()
        p.insert_htmlbox(
            (72, 72, 520, 400),
            f"<p>Сторінка {i + 1}. Україна має багату історію козацтва та культури.</p>",
        )
    doc.save(str(path))
    doc.close()


def test_cli_build_rejects_over_cost_limit(tmp_path: Path) -> None:
    pdf_path = tmp_path / "book.pdf"
    _make_pdf(pdf_path)

    cfg_path = tmp_path / "cheap.yaml"
    from al.config import default_config_path

    raw_yaml = (
        default_config_path()
        .read_text(encoding="utf-8")
        .replace("max_cost_usd: 20.0", "max_cost_usd: 0.000001")
    )
    cfg_path.write_text(raw_yaml, encoding="utf-8")

    result = CliRunner().invoke(app, ["build", str(pdf_path), "--config", str(cfg_path)])
    assert result.exit_code != 0
    assert "Оцінка вартості" in (result.stdout + result.stderr)


def test_cli_estimate_and_activate(clean_db: Engine, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AL_DATABASE_URL", clean_db.url.render_as_string(hide_password=False))
    pdf_path = tmp_path / "book2.pdf"
    _make_pdf(pdf_path)

    est_res = CliRunner().invoke(app, ["estimate", str(pdf_path)])
    assert est_res.exit_code == 0
    assert "Оцінка вартості" in est_res.stdout
    # Шар сутностей — окремим рядком проти цілі ADR-0010 з позначкою.
    assert "Шар сутностей" in est_res.stdout
    assert "ціль ADR-0011 $0.15" in est_res.stdout
    assert "у межах цілі" in est_res.stdout

    cfg = load_config()
    with session_scope(clean_db) as s:
        book = get_or_create_book(s, pdf_path, title="Книга")
        r1 = create_run(s, book, cfg)
        r2 = create_run(s, book, cfg)
        book.active_run_id = r1.id
        book_id, r2_id = book.id, r2.id

    act_res = CliRunner().invoke(app, ["activate", str(r2_id)])
    assert act_res.exit_code == 0

    with session_scope(clean_db) as s:
        b = s.get(Book, book_id)
        assert b is not None
        assert b.active_run_id == r2_id
