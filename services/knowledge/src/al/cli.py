"""CLI для конвеєра знань та роадмапів."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

import typer
from dotenv import load_dotenv
from sqlalchemy import select

from al import __version__
from al.config import RunConfig, load_config
from al.db.models import Book, Chunk, PipelineRun
from al.db.session import make_engine, session_scope
from al.edits.apply import apply_ops, preview
from al.edits.ops import ClarifyResult, EditRejected
from al.edits.parse import parse_edit
from al.estimate import ENTITY_LAYER_BUDGET_USD, estimate
from al.funnel.probe import ProbeState, apply_answer, next_probe
from al.funnel.questions import grade, question_for
from al.gold.compare import compare_verifiers
from al.gold.export import export_run
from al.gold.importer import GoldFormatError, import_gold
from al.gold.match import match_spheres
from al.gold.metrics import evaluate
from al.graph import load_graph
from al.ingest.model import BookTooLarge
from al.pipeline import (
    create_run,
    get_or_create_book,
    make_clients,
    run_clients_factory,
    run_pipeline,
)
from al.report.build import build_report
from al.roadmap.model import FunnelAnswers, Overrides
from al.roadmap.plan import plan
from al.roadmap.render import render, render_markdown
from al.roadmap.targets import select_targets
from al.roadmap.timing import schedule
from al.steps.ingest import check_size, read_document

load_dotenv()

app = typer.Typer(
    name="al",
    help="Конвеєр «книга → граф знань → роадмап».",
    no_args_is_help=True,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"al {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Показати версію сервісу і вийти.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """Головна команда CLI."""


def _echo_queued(position: int) -> None:
    typer.echo(f"Обробляється інша книга — у черзі, позиція {position}. Чекаю…")


@app.command("estimate")
def cmd_estimate(
    path: Path = typer.Argument(..., exists=True, help="Шлях до PDF або EPUB."),
    config: Path | None = typer.Option(None, "--config", "-c", help="Шлях до YAML конфігу."),
) -> None:
    """Оцінити кількість токенів і вартість запуску без виклику API."""
    cfg = load_config(config)
    doc = read_document(path)
    est = estimate(doc, cfg)
    typer.echo(f"Сторінок: {est.pages}, символів: {est.chars}")
    for step_name, (in_tok, out_tok) in est.tokens_by_step.items():
        usd = est.usd_by_step[step_name]
        typer.echo(f"  {step_name:12s}: in={in_tok:8d}, out={out_tok:7d}, ~${usd:.4f}")
    typer.echo(f"Оцінка вартості: ${est.total_usd:.4f} (ліміт: ${cfg.limits.max_cost_usd:.2f})")
    # Шар сутностей уже входить у рядки extract/entities і в загальну суму — лише показ.
    mark = "у межах цілі" if est.entity_layer_usd <= ENTITY_LAYER_BUDGET_USD else "ПОНАД ціль"
    typer.echo(
        f"Шар сутностей (крок entities): ${est.entity_layer_usd:.4f} "
        f"(ціль ADR-0011 ${ENTITY_LAYER_BUDGET_USD:.2f}) — {mark}"
    )


@app.command("build")
def cmd_build(
    path: Path = typer.Argument(..., exists=True, help="Шлях до PDF або EPUB."),
    config: Path | None = typer.Option(None, "--config", "-c", help="Шлях до YAML конфігу."),
    force: bool = typer.Option(False, "--force", help="Ігнорувати перевищення ліміту вартості."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
    async_mode: bool = typer.Option(
        False, "--async", help="Не чекати завершення Batch API (статус waiting)."
    ),
) -> None:
    """Запустити повний конвеєр побудови графа для книги."""
    cfg = load_config(config)
    doc = read_document(path)
    try:
        check_size(doc, cfg.limits)
    except BookTooLarge as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    est = estimate(doc, cfg)
    if est.total_usd > cfg.limits.max_cost_usd and not force:
        typer.echo(
            f"Оцінка вартості (${est.total_usd:.4f}) перевищує ліміт "
            f"(${cfg.limits.max_cost_usd:.2f}). Передайте --force для продовження.",
            err=True,
        )
        raise typer.Exit(code=1)

    engine = make_engine()
    try:
        with session_scope(engine) as s:
            book = get_or_create_book(s, path, title=doc.title)
            run = create_run(s, book, cfg)
            run_id = run.id
        typer.echo(f"Запуск: {run_id}")
        finished = run_pipeline(
            engine,
            run_id,
            lambda rid: make_clients(engine, rid, cfg, dry_run=dry_run),
            wait_batch=not async_mode,
            on_queued=_echo_queued,
        )
        for name, info in (finished.steps or {}).items():
            extra = ""
            if info.get("status") == "waiting_batch":
                extra = f" (job={info.get('batch_job')}, state={info.get('state')})"
            typer.echo(f"  {name}: {info.get('status')}{extra}")
        typer.echo(f"Статус запуску: {finished.status}")
        if finished.status == "waiting":
            typer.echo(f"Продовжити опитування: al poll {run_id}")
    finally:
        engine.dispose()


@app.command("step")
def cmd_step(
    run_id: UUID = typer.Argument(..., help="UUID запуску."),
    step: str = typer.Argument(..., help="Назва кроку конвеєра."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
    async_mode: bool = typer.Option(
        False, "--async", help="Не чекати завершення Batch API (статус waiting)."
    ),
) -> None:
    """Виконати або продовжити окремий крок конвеєра."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
        res = run_pipeline(
            engine,
            run_id,
            lambda rid: make_clients(engine, rid, cfg, dry_run=dry_run),
            only=step,
            wait_batch=not async_mode,
            on_queued=_echo_queued,
        )
        typer.echo(f"Крок '{step}' -> статус запуску: {res.status}")
        if res.status == "waiting":
            info = (res.steps or {}).get(step, {})
            typer.echo(
                f"Очікування Batch API: job={info.get('batch_job')}, state={info.get('state')}. "
                f"Запустіть: al poll {run_id}"
            )
    finally:
        engine.dispose()


@app.command("skills")
def cmd_skills(
    run: UUID = typer.Option(..., "--run", help="UUID запуску."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
) -> None:
    """Донавичити старий запуск: додати `steps.skills` у конфіг і виконати лише крок skills."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            row = s.get(PipelineRun, run)
            if row is None:
                typer.echo(f"Запуск {run} не знайдено", err=True)
                raise typer.Exit(code=1)
            config = dict(row.config)
            if "skills" not in config.get("steps", {}):
                current = load_config().model_dump(mode="json")
                config["steps"] = {**config["steps"], "skills": current["steps"]["skills"]}
                row.config = config
            cfg = RunConfig.model_validate(config)
        res = run_pipeline(
            engine,
            run,
            lambda rid: make_clients(engine, rid, cfg, dry_run=dry_run),
            only="skills",
            on_queued=_echo_queued,
        )
        typer.echo(f"Крок 'skills' -> статус запуску: {res.status}")
    finally:
        engine.dispose()


@app.command("poll")
def cmd_poll(
    run_id: UUID = typer.Argument(..., help="UUID запуску для опитування Batch API."),
    wait: bool = typer.Option(False, "--wait", help="Чекати завершення поточної Batch-задачі."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
) -> None:
    """Перевірити стан очікуючих Batch-задач і продовжити конвеєр, якщо вони готові."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
        res = run_pipeline(
            engine,
            run_id,
            lambda rid: make_clients(engine, rid, cfg, dry_run=dry_run),
            wait_batch=wait,
            on_queued=_echo_queued,
        )
        for name, info in (res.steps or {}).items():
            extra = ""
            if info.get("status") == "waiting_batch":
                extra = f" (job={info.get('batch_job')}, state={info.get('state')})"
            typer.echo(f"  {name}: {info.get('status')}{extra}")
        typer.echo(f"Статус запуску: {res.status}")
    finally:
        engine.dispose()


@app.command("runs")
def cmd_runs(
    book_id: UUID = typer.Argument(..., help="UUID книги."),
) -> None:
    """Показати всі запуски для книги."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            book = s.get(Book, book_id)
            if book is None:
                typer.echo(f"Книгу {book_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            runs = (
                s.execute(
                    select(PipelineRun)
                    .where(PipelineRun.book_id == book_id)
                    .order_by(PipelineRun.created_at)
                )
                .scalars()
                .all()
            )
            for r in runs:
                active = " [активний]" if book.active_run_id == r.id else ""
                typer.echo(f"{r.id}  {r.status:8s}  {r.config_hash[:10]}{active}")
    finally:
        engine.dispose()


@app.command("activate")
def cmd_activate(
    run_id: UUID = typer.Argument(..., help="UUID запуску для активації."),
) -> None:
    """Призначити запуск активним для своєї книги."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            book = s.get(Book, run.book_id)
            assert book is not None
            book.active_run_id = run.id
        typer.echo(f"Активний запуск оновлено: {run_id}")
    finally:
        engine.dispose()


@app.command("report")
def cmd_report(
    run_id: UUID = typer.Argument(..., help="UUID запуску."),
    out: Path | None = typer.Option(None, "--out", "-o", help="Куди зберегти HTML-звіт."),
) -> None:
    """Згенерувати самодостатній HTML-звіт запуску."""
    target = out or Path("reports") / f"{run_id}.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            html = build_report(s, run_id)
        target.write_text(html, encoding="utf-8")
        typer.echo(f"Звіт збережено: {target}")
    finally:
        engine.dispose()


@app.command("roadmap")
def cmd_roadmap(
    run_id: UUID = typer.Argument(..., help="UUID запуску."),
    funnel: Path = typer.Option(..., "--funnel", help="Шлях до funnel.json."),
    overrides: Path | None = typer.Option(None, "--overrides", help="Шлях до overrides.json."),
    out: Path = typer.Option(Path("roadmap.json"), "--out", help="Вихідний JSON роадмапу."),
    md: Path | None = typer.Option(None, "--md", help="Необов'язковий Markdown-файл."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
) -> None:
    """Побудувати персональний роадмап за відповідями воронки й графом запуску."""
    answers = FunnelAnswers.model_validate_json(funnel.read_text(encoding="utf-8"))
    ov = (
        Overrides.model_validate_json(overrides.read_text(encoding="utf-8"))
        if overrides is not None and overrides.exists()
        else Overrides()
    )
    ov = ov.model_copy(
        update={
            "known": set(ov.known) | set(answers.known),
            "unknown": set(ov.unknown) | set(answers.unknown),
        }
    )

    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
            gv = load_graph(s, run_id)

        clients = make_clients(engine, run_id, cfg, dry_run=dry_run)
        goal = ov.goal or answers.goal
        hours = ov.hours_per_week if ov.hours_per_week is not None else answers.hours_per_week
        deadline = ov.deadline if ov.deadline is not None else answers.deadline

        t_res = select_targets(
            goal,
            gv,
            clients.dec,
            cfg.roadmap,
            model=cfg.steps["roadmap_targets"].model,
            prompt_ref=cfg.steps["roadmap_targets"].prompt,
        )
        if t_res.needs_clarification:
            typer.echo("Уточніть ціль: жодна сфера книги під неї не підійшла.")
            raise typer.Exit(code=2)

        rm = plan(gv, t_res.spheres, ov, cfg.roadmap, run_id=run_id, goal=goal)
        rm = schedule(rm, hours, deadline)
        rm = render(
            rm,
            gv,
            answers,
            clients.gen,
            cfg.steps["roadmap_render"].model,
            prompt_ref=cfg.steps["roadmap_render"].prompt,
            thinking=cfg.steps["roadmap_render"].thinking,
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rm.model_dump_json(indent=2), encoding="utf-8")
        typer.echo(f"Роадмап збережено: {out}")
        if md is not None:
            md.parent.mkdir(parents=True, exist_ok=True)
            md.write_text(render_markdown(rm, gv), encoding="utf-8")
            typer.echo(f"Markdown збережено: {md}")
    finally:
        engine.dispose()


@app.command("funnel")
def cmd_funnel(
    run_id: UUID = typer.Argument(..., help="UUID запуску."),
    out: Path = typer.Option(Path("funnel.json"), "--out", help="Куди зберегти funnel.json."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
) -> None:
    """Інтерактивна воронка: шаблонні питання та закриті тести на рівень."""
    goal = typer.prompt("Ваша навчальна ціль")
    hours_per_week = float(typer.prompt("Скільки годин на тиждень готові навчатися"))
    deadline_str = typer.prompt(
        "Бажана дата завершення (YYYY-MM-DD, або Enter щоб пропустити)",
        default="",
        show_default=False,
    ).strip()
    deadline = date.fromisoformat(deadline_str) if deadline_str else None
    purpose_choice = typer.prompt(
        "Навіщо вам ця ціль? (1-іспит, 2-робота, 3-інтерес, 4-інше)",
        default="3",
    ).strip()
    purpose_map = {"1": "exam", "2": "work", "3": "interest", "4": "other"}
    purpose = purpose_map.get(purpose_choice, "other")

    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
            gv = load_graph(s, run_id)
            chunk_rows = s.execute(select(Chunk).where(Chunk.run_id == run_id)).scalars().all()
            chunk_texts = {c.id: c.text for c in chunk_rows}

        clients = make_clients(engine, run_id, cfg, dry_run=dry_run)
        t_res = select_targets(
            goal,
            gv,
            clients.dec,
            cfg.roadmap,
            model=cfg.steps["roadmap_targets"].model,
            prompt_ref=cfg.steps["roadmap_targets"].prompt,
        )
        while t_res.needs_clarification:
            goal = typer.prompt("Уточніть ціль (детальніше)")
            t_res = select_targets(
                goal,
                gv,
                clients.dec,
                cfg.roadmap,
                model=cfg.steps["roadmap_targets"].model,
                prompt_ref=cfg.steps["roadmap_targets"].prompt,
            )

        state = ProbeState()
        while True:
            sid = next_probe(gv, t_res.spheres, state, cfg.funnel.max_questions)
            if sid is None:
                break
            sphere = gv.spheres[sid]
            q = question_for(
                sphere,
                chunk_texts,
                clients.gen,
                clients.dec,
                gen_model=cfg.steps["funnel_generate"].model,
                dec_model=cfg.steps["funnel_verify"].model,
                max_regenerations=cfg.funnel.max_regenerations,
                gen_prompt=cfg.steps["funnel_generate"].prompt,
                verify_prompt=cfg.steps["funnel_verify"].prompt,
                thinking=cfg.steps["funnel_generate"].thinking,
            )
            if q is None:
                state = state.model_copy(update={"skipped": state.skipped | {sid}})
                continue
            typer.echo(f"\n[{sphere.name}] {q.stem}")
            for idx, opt in enumerate(q.options, start=1):
                typer.echo(f"  {idx}. {opt}")
            ans_num = int(typer.prompt("Ваша відповідь (1-4)"))
            is_ok = grade(q, ans_num - 1)
            state = apply_answer(gv, state, sid, is_ok)

        answers = FunnelAnswers(
            goal=goal,
            purpose=purpose,  # type: ignore[arg-type]
            hours_per_week=hours_per_week,
            deadline=deadline,
            known=sorted(state.known, key=str),
            unknown=sorted(state.unknown, key=str),
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(answers.model_dump_json(indent=2), encoding="utf-8")
        typer.echo(f"Відповіді воронки збережено: {out}")
    finally:
        engine.dispose()


@app.command("edit")
def cmd_edit(
    run_id: UUID = typer.Argument(..., help="UUID запуску."),
    message: str = typer.Argument(..., help="Повідомлення з правкою роадмапу."),
    funnel: Path = typer.Option(..., "--funnel", help="Шлях до funnel.json."),
    overrides: Path = typer.Option(
        Path("overrides.json"), "--overrides", help="Шлях до overrides.json."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
) -> None:
    """Розібрати правку, показати diff і після підтвердження зберегти в overrides.json."""
    answers = FunnelAnswers.model_validate_json(funnel.read_text(encoding="utf-8"))
    ov = (
        Overrides.model_validate_json(overrides.read_text(encoding="utf-8"))
        if overrides.exists()
        else Overrides()
    )
    eff_ov = ov.model_copy(
        update={
            "known": set(ov.known) | set(answers.known),
            "unknown": set(ov.unknown) | set(answers.unknown),
        }
    )

    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
            gv = load_graph(s, run_id)
            clients = make_clients(engine, run_id, cfg, dry_run=dry_run)

            goal = eff_ov.goal or answers.goal
            hours = (
                eff_ov.hours_per_week
                if eff_ov.hours_per_week is not None
                else answers.hours_per_week
            )
            deadline = eff_ov.deadline if eff_ov.deadline is not None else answers.deadline

            t_res = select_targets(
                goal,
                gv,
                clients.dec,
                cfg.roadmap,
                model=cfg.steps["roadmap_targets"].model,
                prompt_ref=cfg.steps["roadmap_targets"].prompt,
            )
            current_rm = schedule(
                plan(gv, t_res.spheres, eff_ov, cfg.roadmap, run_id=run_id, goal=goal),
                hours,
                deadline,
            )
            parsed = parse_edit(
                message,
                gv,
                current_rm,
                clients.gen,
                cfg.steps["edit_parse"].model,
                s,
                hours_per_week=hours,
                deadline=deadline,
                prompt_ref=cfg.steps["edit_parse"].prompt,
                thinking=cfg.steps["edit_parse"].thinking,
            )

        if isinstance(parsed, ClarifyResult):
            typer.echo(parsed.question)
            return

        try:
            _after_rm, rm_diff, _targets_after = preview(
                gv,
                t_res.spheres,
                eff_ov,
                parsed.ops,
                cfg.roadmap,
                hours_per_week=hours,
                deadline=deadline,
                run_id=run_id,
                goal=goal,
                dec=clients.dec,
                target_model=cfg.steps["roadmap_targets"].model,
            )
        except EditRejected as exc:
            typer.echo(f"Правку відхилено: {exc.reason}", err=True)
            raise typer.Exit(code=1) from exc

        typer.echo(f"Пояснення: {parsed.explanation}")
        typer.echo(
            f"Зміни: +{len(rm_diff.added)} сфер, -{len(rm_diff.removed)} сфер, "
            f"час: {rm_diff.minutes_delta:+d} хв"
        )
        if not typer.confirm("Застосувати?", default=False):
            typer.echo("Скасовано.")
            return

        updated_ov = apply_ops(ov, parsed.ops)
        updated_ov.history.append(
            {
                "at": datetime.now(UTC).isoformat(),
                "message": message,
                "ops": [op.model_dump(mode="json") for op in parsed.ops],
            }
        )
        overrides.parent.mkdir(parents=True, exist_ok=True)
        overrides.write_text(updated_ov.model_dump_json(indent=2), encoding="utf-8")
        typer.echo(f"Правку застосовано та збережено в {overrides}")
    finally:
        engine.dispose()


@app.command("export")
def cmd_export(
    run_id: UUID = typer.Argument(..., help="UUID запуску для експорту."),
    out: Path = typer.Option(..., "--out", "-o", help="Шлях до вихідного YAML-файлу."),
) -> None:
    """Експортувати граф запуску у редагований YAML-файл."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            yaml_text = export_run(s, run_id)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(yaml_text, encoding="utf-8")
        typer.echo(f"Експортовано у {out}")
    finally:
        engine.dispose()


@app.command("import-gold")
def cmd_import_gold(
    run_id: UUID = typer.Argument(..., help="UUID вихідного запуску."),
    file: Path = typer.Argument(..., exists=True, help="Шлях до YAML-еталона."),
) -> None:
    """Імпортувати відредагований еталон як новий PipelineRun."""
    yaml_text = file.read_text(encoding="utf-8")
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            try:
                gold_run = import_gold(s, run_id, yaml_text)
            except GoldFormatError as exc:
                typer.echo(f"Помилка формату еталона: {exc}", err=True)
                raise typer.Exit(code=1) from exc
            gold_id = gold_run.id
        typer.echo(f"Еталон імпортовано: {gold_id}")
    finally:
        engine.dispose()


@app.command("eval")
def cmd_eval(
    run_id: UUID = typer.Argument(..., help="UUID запуску для оцінювання."),
    gold: UUID = typer.Option(..., "--gold", help="UUID еталонного запуску."),
    out: Path | None = typer.Option(None, "--out", "-o", help="Зберегти звіт у Markdown."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові ембединги."),
) -> None:
    """Порахувати Precision / Recall / F1 для сфер, ОЗ і передумов."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None:
                typer.echo(f"Запуск {run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
            pred_gv = load_graph(s, run_id)
            gold_gv = load_graph(s, gold)
            clients = make_clients(engine, run_id, cfg, dry_run=dry_run)
            matching = match_spheres(
                pred_gv,
                gold_gv,
                clients.emb,
                session=s,
                pred_run_id=run_id,
                gold_run_id=gold,
                embed_model=cfg.steps["chunk_index"].model,
            )
            rep = evaluate(pred_gv, gold_gv, matching)

        lines = [
            f"# Eval запуску {run_id} проти еталона {gold}",
            "",
            "| Рівень | Precision | Recall | F1 | TP / FP / FN |",
            "| :--- | ---: | ---: | ---: | :--- |",
            f"| Сфери | {rep.spheres.precision:.3f} | {rep.spheres.recall:.3f} | {rep.spheres.f1:.3f} | {rep.spheres.tp}/{rep.spheres.fp}/{rep.spheres.fn} |",
            f"| ОЗ | {rep.units.precision:.3f} | {rep.units.recall:.3f} | {rep.units.f1:.3f} | {rep.units.tp}/{rep.units.fp}/{rep.units.fn} |",
            f"| Передумови | {rep.prerequisites.precision:.3f} | {rep.prerequisites.recall:.3f} | {rep.prerequisites.f1:.3f} | {rep.prerequisites.tp}/{rep.prerequisites.fp}/{rep.prerequisites.fn} |",
            f"\nНеоднозначних зіставлень: {len(rep.ambiguous)}",
        ]
        md_text = "\n".join(lines)
        typer.echo(md_text)
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md_text, encoding="utf-8")
    finally:
        engine.dispose()


@app.command("compare-verifiers")
def cmd_compare_verifiers(
    gold_run_id: UUID = typer.Argument(..., help="UUID еталонного запуску."),
    generative: str = typer.Option(
        "gemini-3.5-flash-lite", "--generative", help="Генеративна модель для порівняння."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Використати фейкові клієнти."),
) -> None:
    """Порівняти decision-1 із генеративною моделлю (F1, ECE, вартість)."""
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            run = s.get(PipelineRun, gold_run_id)
            if run is None:
                typer.echo(f"Запуск {gold_run_id} не знайдено", err=True)
                raise typer.Exit(code=1)
            cfg = RunConfig.model_validate(run.config)
            clients = make_clients(engine, gold_run_id, cfg, dry_run=dry_run)
            rep = compare_verifiers(
                s,
                gold_run_id,
                clients,
                generative,
                decision_model=cfg.steps["edges"].model,
                threshold=float(cfg.steps["edges"].params.get("p_threshold", 0.6)),
            )
        for row in rep.rows:
            typer.echo(
                f"{row.name:10s} ({row.model}): F1={row.f1:.3f}, ECE={row.ece:.3f}, cost=${row.cost_usd:.6f}"
            )
    finally:
        engine.dispose()


@app.command("serve")
def cmd_serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Адреса прослуховування."),
    port: int = typer.Option(8100, "--port", help="Порт."),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        envvar="AL_DRY_RUN",
        help="Фейкові клієнти (без платних викликів), зокрема для профілю auto.",
    ),
) -> None:
    """Запускає HTTP API (FastAPI) для Laravel."""
    import uvicorn

    from al.api.app import create_app

    if dry_run:
        engine = make_engine()
        app_ = create_app(
            engine,
            clients_factory=lambda rid, cfg: make_clients(engine, rid, cfg, dry_run=True),
        )
    else:
        app_ = create_app()
    uvicorn.run(app_, host=host, port=port)


@app.command("worker")
def cmd_worker(
    worker_id: str | None = typer.Option(None, "--id", help="Ідентифікатор воркера."),
    dry_run: bool = typer.Option(
        False, "--dry-run", envvar="AL_DRY_RUN", help="Фейкові клієнти (без платних викликів)."
    ),
) -> None:
    """Запускає воркер обробки запусків із черги (зупинка — SIGINT/SIGTERM)."""
    import os
    import signal
    import socket
    import threading

    from al.webhook import webhook_sink_from_env
    from al.worker import Worker

    wid = worker_id or f"{socket.gethostname()}-{os.getpid()}"
    engine = make_engine()
    sink = webhook_sink_from_env()
    worker = Worker(
        engine,
        worker_id=wid,
        clients_factory=run_clients_factory(engine, dry_run=dry_run),
        sink=sink,
    )
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    typer.echo(f"Воркер {wid} запущено.")
    try:
        worker.run_forever(stop)
    finally:
        if sink is not None:
            sink.flush(timeout=10)
            sink.close()
        engine.dispose()
    typer.echo("Воркер зупинено.")


@app.command("openapi")
def cmd_openapi(
    out: Path = typer.Option(..., "--out", help="Куди записати OpenAPI JSON."),
) -> None:
    """Пише OpenAPI-схему API у JSON (ключі відсортовані)."""
    from al.api.app import create_app, openapi_json

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(openapi_json(create_app()), encoding="utf-8")
    typer.echo(f"OpenAPI записано: {out}")
