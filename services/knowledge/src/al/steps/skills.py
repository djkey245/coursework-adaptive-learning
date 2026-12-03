"""Крок skills: 5–12 навичок книги — групи сфер із назвою й описом (спека B2, §4.1)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import delete

from al.db.models import Skill, SkillSphere
from al.graph import load_graph
from al.llm.base import CallMeta
from al.prompts.registry import render

if TYPE_CHECKING:
    from al.pipeline import StepContext

MIN_SKILLS = 5
MAX_SKILLS = 12
MIN_SPHERES_PER_SKILL = 3
NAME_MAX = 80
DESCRIPTION_WORDS = 20
DEFAULT_PROMPT = "skills@v1"
# Бажана частка сфер у навичках (skills@v2). Нижче — повторний запит, але не помилка.
MIN_COVERAGE = 0.6
# Розділ з такою кількістю сфер мусить потрапити хоча б до однієї навички.
CHAPTER_MIN_SPHERES = 2

_PROFILE_HINTS: dict[str, str] = {
    "humanities": (
        "Для гуманітарної книги формулюй так: «Пояснюю причини…», «Порівнюю…», «Оцінюю…»."
    ),
}


class SkillOut(BaseModel):
    name: str
    description: str
    sphere_refs: list[int]


class SkillsOut(BaseModel):
    skills: list[SkillOut]


class SkillsInvalid(ValueError):
    """Модель двічі повернула набір навичок, що не проходить перевірку."""


def _short(text: str, words: int = DESCRIPTION_WORDS) -> str:
    parts = text.split()
    return " ".join(parts[:words]) + ("…" if len(parts) > words else "")


def validate_skills(
    out: SkillsOut, sphere_count: int, min_skills: int, max_skills: int
) -> list[str]:
    """Перелік помилок набору навичок; порожній — набір валідний."""
    errors: list[str] = []
    n = len(out.skills)
    if not min_skills <= n <= max_skills:
        errors.append(f"Навичок має бути від {min_skills} до {max_skills}, отримано {n}.")
    seen: set[str] = set()
    for i, sk in enumerate(out.skills, start=1):
        label = f"Навичка {i}"
        key = sk.name.strip().casefold()
        if not key:
            errors.append(f"{label}: порожня назва.")
        elif key in seen:
            errors.append(f"{label}: назва «{sk.name}» повторюється.")
        seen.add(key)
        if len(sk.name) > NAME_MAX:
            errors.append(f"{label}: назва довша за {NAME_MAX} символів.")
        bad = sorted({r for r in sk.sphere_refs if not 1 <= r <= sphere_count})
        if bad:
            errors.append(f"{label}: номери {bad} поза діапазоном 1..{sphere_count}.")
        if len(set(sk.sphere_refs)) != len(sk.sphere_refs):
            errors.append(f"{label}: номери сфер повторюються.")
        if len(set(sk.sphere_refs)) < MIN_SPHERES_PER_SKILL:
            errors.append(f"{label}: потрібно щонайменше {MIN_SPHERES_PER_SKILL} різних сфер.")
    return errors


def salvage_skills(out: SkillsOut, sphere_count: int, max_skills: int) -> SkillsOut:
    """Валідні навички з набору, що не пройшов перевірку.

    Номери сфер поза діапазоном і повтори відкидаються; навичка з порожньою чи повторною
    назвою або з меншим за мінімум складом випадає; довга назва обрізається; зайві навички
    понад `max_skills` відкидаються. Кількість може вийти меншою за мінімум — це краще,
    ніж зупинити обробку всієї книги через одну невдалу навичку.
    """
    kept: list[SkillOut] = []
    seen: set[str] = set()
    for sk in out.skills:
        name = sk.name.strip()[:NAME_MAX].strip()
        key = name.casefold()
        refs = list(dict.fromkeys(r for r in sk.sphere_refs if 1 <= r <= sphere_count))
        if not key or key in seen or len(refs) < MIN_SPHERES_PER_SKILL:
            continue
        seen.add(key)
        kept.append(SkillOut(name=name, description=sk.description, sphere_refs=refs))
        if len(kept) == max_skills:
            break
    return SkillsOut(skills=kept)


def coverage_gaps(out: SkillsOut, chapters: list[str | None], min_coverage: float) -> list[str]:
    """М'які зауваження до покриття: розділи без навичок і замала частка сфер.

    `chapters[i]` — розділ сфери з номером i + 1 (None — поза деревом).
    """
    covered = {r for sk in out.skills for r in sk.sphere_refs if 1 <= r <= len(chapters)}
    gaps: list[str] = []
    sizes: dict[str, int] = {}
    hit: set[str] = set()
    for i, ch in enumerate(chapters, start=1):
        if ch is None:
            continue
        sizes[ch] = sizes.get(ch, 0) + 1
        if i in covered:
            hit.add(ch)
    missing = [ch for ch, n in sizes.items() if n >= CHAPTER_MIN_SPHERES and ch not in hit]
    if missing:
        gaps.append("Розділи без жодної навички: " + "; ".join(f"«{m}»" for m in missing) + ".")
    share = len(covered) / len(chapters) if chapters else 1.0
    if share < min_coverage:
        gaps.append(
            f"Навички покривають {share:.0%} сфер, потрібно щонайменше {min_coverage:.0%}: "
            "додай до навичок сфери, на яких вони тримаються."
        )
    return gaps


def run_skills(ctx: StepContext) -> dict[str, object]:
    """Просить модель згрупувати сфери книги в навички й записує їх у `skills`."""
    step_cfg = ctx.config.steps.get("skills")
    # Старі конфіги без розділу `skills` — крок пропускається (спека B2, §4.10 п. 7).
    if step_cfg is None:
        return {"skipped": True}
    min_skills = int(step_cfg.params.get("min", MIN_SKILLS))
    max_skills = int(step_cfg.params.get("max", MAX_SKILLS))
    prompt_ref = step_cfg.prompt or DEFAULT_PROMPT
    min_coverage = float(step_cfg.params.get("min_coverage", MIN_COVERAGE))

    ctx.session.execute(delete(Skill).where(Skill.run_id == ctx.run.id))
    ctx.session.flush()

    graph = load_graph(ctx.session, ctx.run.id)
    spheres = sorted(graph.spheres.values(), key=lambda s: s.book_order)
    if len(spheres) < MIN_SPHERES_PER_SKILL:
        raise SkillsInvalid(
            f"Замало сфер для навичок: {len(spheres)} (потрібно щонайменше {MIN_SPHERES_PER_SKILL})."
        )

    lines: list[str] = []
    chapter_titles: list[str | None] = []
    for n, s in enumerate(spheres, start=1):
        chapter = graph.chapters.get(s.id)
        title = chapter.title if chapter is not None else "—"
        chapter_titles.append(chapter.title if chapter is not None else None)
        lines.append(f"{n}. [{title}] {s.name} — {_short(s.description)}")

    profile = (ctx.run.profile or {}).get("value")
    base_vars = {
        "language": ctx.book.language,
        "min_skills": min_skills,
        "max_skills": max_skills,
        "min_spheres": MIN_SPHERES_PER_SKILL,
        "min_coverage": round(min_coverage * 100),
        "name_max": NAME_MAX,
        "profile_hint": _PROFILE_HINTS.get(str(profile), ""),
        "spheres": "\n".join(lines),
    }
    meta = CallMeta(step="skills", role="skills_writer", prompt=prompt_ref)

    def _ask(errors: list[str]) -> SkillsOut:
        block = ""
        if errors:
            listed = "\n".join(f"- {e}" for e in errors)
            block = f"\nУ попередній відповіді були помилки, виправ їх:\n{listed}\n"
        prompt = render(prompt_ref, errors_block=block, **base_vars)
        return ctx.clients.gen.generate(
            prompt,
            SkillsOut,
            model=step_cfg.model,
            meta=meta,
            thinking=step_cfg.thinking,
        )

    retries = 0
    dropped = 0
    out = _ask([])
    errors = validate_skills(out, len(spheres), min_skills, max_skills)
    # Покриття перевіряємо лише з промптом, що його вимагає (skills@v1 дозволяв мінімум).
    check_cov = prompt_ref != "skills@v1"
    gaps = coverage_gaps(out, chapter_titles, min_coverage) if check_cov and not errors else []
    if errors or gaps:
        retries = 1
        retry = _ask(errors + gaps)
        retry_errors = validate_skills(retry, len(spheres), min_skills, max_skills)
        if not retry_errors:
            out = retry
        elif errors:
            # Обидві відповіді з помилками: беремо валідні навички з кращої, а не валимо
            # обробку книги. Повтор кроку дав би ту саму відповідь із кешу викликів.
            best = max(
                (salvage_skills(o, len(spheres), max_skills) for o in (retry, out)),
                key=lambda o: len(o.skills),
            )
            if not best.skills:
                raise SkillsInvalid("Навички не пройшли перевірку: " + " ".join(retry_errors))
            dropped = max(len(retry.skills), len(out.skills)) - len(best.skills)
            out = best
        # Повтор лише через покриття зіпсував набір — лишаємо перший, валідний.

    covered: set[int] = set()
    for ordinal, sk in enumerate(out.skills):
        row = Skill(
            run_id=ctx.run.id,
            ordinal=ordinal,
            name=sk.name.strip(),
            description=sk.description.strip(),
            model=step_cfg.model,
            prompt=prompt_ref,
        )
        ctx.session.add(row)
        ctx.session.flush()
        for ref in sk.sphere_refs:
            ctx.session.add(SkillSphere(skill_id=row.id, sphere_id=spheres[ref - 1].id))
            covered.add(ref)

    return {
        "skills": len(out.skills),
        "spheres_covered_share": round(len(covered) / len(spheres), 3),
        "retries": retries,
        "dropped": dropped,
    }
