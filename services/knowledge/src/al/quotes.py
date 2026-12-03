"""Пошук цитати в тексті чанка за її початком (якорем).

Модель повертає лише перші слова цитати, а повне речення бере код з тексту книги.
Так вихід моделі коротший, а цитата гарантовано дослівна.
"""

from __future__ import annotations

import re
from bisect import bisect_left

_APOSTROPHES = "’ʼ'`ʹ′‘"
_QUOTES = '«»„“”"‹›'
_DASHES = "–—−‐‑"
_SENTENCE_END = re.compile(r"[.!?…]+[\"»”)]*(?=\s|$)")
MAX_QUOTE_CHARS = 400
# Найдовша цитата з кількох речень: ОЗ спирається на 2–4 сусідні речення (дата чи
# ім'я в наступному реченні, займенник, розкритий у попередньому; експерименти 07–08).
MAX_SPAN_CHARS = 800
# Перенос слова в PDF: «Ста- ліну», «Ста-\nліну». Справжній дефіс не має пробілу
# після себе («північно-західний»), тож склеюємо лише дефіс перед пробілом і малою
# літерою. Втрачається рідкісний «висячий» дефіс («дво- і тризначний»).
_HYPHENATION = re.compile(r"(?<=[^\W\d_])[-‐‑]\s+(?=[^\W\d_])")
_SOFT_HYPHEN = "\u00ad"
# Гліфи приватної зони Unicode (маркери списків, піктограми шрифтів PDF): «\uf0e7».
_PRIVATE_USE = re.compile("[\ue000-\uf8ff]")


def clean_text(text: str) -> str:
    """Прибирає м'які переноси, службові гліфи й розриви слів переносом рядка."""
    text = _PRIVATE_USE.sub(" ", text.replace(_SOFT_HYPHEN, ""))

    def _join(m: re.Match[str]) -> str:
        nxt = m.string[m.end()]
        return "" if nxt.islower() else m.group(0)

    return _HYPHENATION.sub(_join, text)


def _norm_char(c: str) -> str:
    if c in _APOSTROPHES:
        return "'"
    if c in _QUOTES:
        return '"'
    if c in _DASHES:
        return "-"
    return c.lower()


# OCR-скан змішує схожі латинські й кириличні літери («O(log п)», «нaчинается»,
# «Marjan Васе») і губить «й» («каждыи»). Для запасного пошуку зводимо такі літери
# до одного вигляду — заміна посимвольна, тож мапа позицій не ламається.
_OCR_FOLD = str.maketrans(
    {
        "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h",
        "о": "o", "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "п": "n",
        "и": "u", "й": "u", "і": "i", "ї": "i", "0": "o",
    }
)  # fmt: skip


def _normalize_with_map(text: str, *, ocr: bool = False) -> tuple[str, list[int]]:
    """Нормалізований текст і для кожного його символу — позиція в оригіналі.

    `ocr=True` — запасний режим для сканів: без пробілів (OCR рве слова переносом
    рядка без дефіса: «на каж\nдом шаге») і зі зведенням гомогліфів.
    """
    out: list[str] = []
    pos: list[int] = []
    prev_space = True
    for i, c in enumerate(text):
        if c.isspace():
            if not prev_space and not ocr:
                out.append(" ")
                pos.append(i)
            prev_space = True
            continue
        ch = _norm_char(c)
        out.append(ch.translate(_OCR_FOLD) if ocr else ch)
        pos.append(i)
        prev_space = False
    return "".join(out), pos


def _normalize_anchor(anchor: str) -> str:
    norm, _ = _normalize_with_map(anchor.strip())
    return norm.strip(" .,;:!?-\"'…")


# Найкоротший запасний OCR-якір (символів без пробілів): коротший збігається випадково.
OCR_MIN_ANCHOR = 12


# Початок статті глосарія: новий рядок, 1–4 слова терміна й двокрапка
# («keyword argument: An argument…», «спецпоселення: місця…»).
_GLOSSARY_TERM = r"[^\W\d_][\w'’-]*(?: [\w'’-]+){0,3}: "
_GLOSSARY_ENTRY = re.compile(r"[ \t]*\n\s*" + _GLOSSARY_TERM)
_GLOSSARY_LINE = re.compile(_GLOSSARY_TERM)


def _is_sentence_end(text: str, m: re.Match[str]) -> bool:
    """Чи кінчається тут речення, а не скорочення («1780 р. його», «М. Грушевський»).

    Без словника скорочень: після крапки, що не кінчає речення, йде мала літера
    (можливо, після лапки чи дужки), або крапка стоїть після ініціала — однієї
    великої літери, або це номер пункту списку. Цифра після крапки — початок нового речення чи пункту хроніки
    («1977 р. – рік…»), тому її не вважаємо продовженням.
    """
    if m.group(0)[0] != ".":
        return True
    # Стаття глосарія з нового рядка: «…definition.\ngeneralization: The process…».
    # Термін з малої літери не продовжує речення, якщо рядок починається з «термін:».
    if _GLOSSARY_ENTRY.match(text, m.end()):
        return True
    rest = text[m.end() :].lstrip().lstrip(_QUOTES + "([")
    # Мала літера — продовження речення; тире — продовження пункту хроніки
    # («Квітень 1945 р. – арешт митрополита…»).
    if rest and (rest[0].islower() or rest[0] in _DASHES):
        return False
    before = text[: m.start()].split()
    token = before[-1].lstrip(_QUOTES + "([") if before else ""
    if len(token) == 1 and token.isupper():
        return False
    # Номер пункту списку: «…statement: 1. Determine…». Число після двокрапки, кінця
    # речення чи на початку тексту — маркер пункту, а не кінець речення («розділ 5.» — кінець).
    if token.isdigit() and len(token) <= 2:
        prev = before[-2][-1] if len(before) > 1 else ""
        return prev not in ("", ":", ".", "!", "?", ";")
    return True


# Заголовок у тексті чанка — окремий рядок, помітно коротший за звичайні рядки цього
# тексту, без розділового знака в кінці, що стоїть після кінця речення (чи на початку)
# і перед рядком з великої літери: «…py .\n\nChapter 12\n\nTuples\nThis chapter…».
# Без цієї межі заголовок склеюється з першим реченням цитати. Поріг відносний, бо
# ширина рядка залежить від верстки (колонки підручника — ≈ 45 символів).
HEADING_SHARE = 0.6
_LINE_END_PUNCT = ".!?…:;,-–—"
_BLOCK_END = '.!?…:"»”)'


def _heading_breaks(text: str) -> list[int]:
    lines = text.split("\n")
    lengths = sorted(len(x.strip()) for x in lines if x.strip())
    if len(lengths) < 3:
        return []
    # Типова ширина повного рядка — 75-й перцентиль: короткі рядки коду й списків
    # тягнуть медіану вниз (Think Python: медіана 24, перцентиль 75 — 75 символів).
    limit = HEADING_SHARE * lengths[3 * len(lengths) // 4]
    breaks: list[int] = []
    heads: set[str] = set()
    offset = 0
    prev = ""  # попередній непорожній рядок
    for i, raw in enumerate(lines):
        line = raw.strip()
        offset_next = offset + len(raw) + 1
        nxt = next((x.strip() for x in lines[i + 1 :] if x.strip()), "")
        if (
            line
            and len(line) <= limit
            and (line[0].isupper() or line[0].isdigit())
            and line[-1] not in _LINE_END_PUNCT
            and (not prev or prev[-1] in _BLOCK_END or prev in heads)
            and nxt
            # Після заголовка «Glossary» стаття може йти з малої літери.
            and (nxt[0].isupper() or nxt[0].isdigit() or _GLOSSARY_LINE.match(nxt))
        ):
            breaks.append(offset_next)
            heads.add(line)
        if line:
            prev = line
        offset = offset_next
    return breaks


def _boundaries(text: str) -> list[int]:
    ends = [m.end() for m in _SENTENCE_END.finditer(text) if _is_sentence_end(text, m)]
    return sorted(set(ends) | set(_heading_breaks(text)))


def _span(text: str, a: int, b: int) -> str:
    return " ".join(text[a:b].split())


def _locate(
    norm_anchor: str, norm_text: str, pos: list[int], from_idx: int = 0
) -> tuple[int, int] | None:
    idx = norm_text.find(norm_anchor, from_idx)
    if idx < 0:
        return None
    return pos[idx], pos[idx + len(norm_anchor) - 1] + 1


def _locate_ocr(candidates: list[str], text: str) -> tuple[int, int] | None:
    """Запасний пошук якоря для OCR-тексту: без пробілів і з гомогліфами (див. _OCR_FOLD)."""
    norm_text, pos = _normalize_with_map(text, ocr=True)
    for cand in candidates:
        folded, _ = _normalize_with_map(cand, ocr=True)
        if len(folded) >= OCR_MIN_ANCHOR:
            found = _locate(folded, norm_text, pos)
            if found is not None:
                return found
    return None


def _segments(text: str, bounds: list[int]) -> list[tuple[int, int]]:
    """Непорожні відрізки-речення між межами."""
    edges = [0, *[b for b in bounds if 0 < b < len(text)], len(text)]
    return [(a, b) for a, b in zip(edges, edges[1:], strict=False) if text[a:b].strip()]


def _window(
    segs: list[tuple[int, int]],
    heads: set[int],
    si: int,
    ei: int,
    min_sentences: int,
    max_chars: int,
) -> tuple[int, int]:
    """Розширює [si, ei] до min_sentences речень, не заходячи за заголовки й max_chars.

    Спершу вперед (думка зазвичай розгортається далі), потім назад. Заголовок —
    відрізок, що закінчується межею заголовка; у цитату він не потрапляє.
    """

    def ok(j: int) -> bool:
        return 0 <= j < len(segs) and segs[j][1] not in heads

    def fits(a: int, b: int) -> bool:
        return segs[b][1] - segs[a][0] <= max_chars

    while ei - si + 1 < min_sentences:
        if ok(ei + 1) and fits(si, ei + 1):
            ei += 1
        elif ok(si - 1) and fits(si - 1, ei):
            si -= 1
        else:
            break
    return si, ei


def find_quote(
    anchor: str,
    text: str,
    end_anchor: str | None = None,
    *,
    min_sentences: int = 1,
    max_sentences: int = 4,
    max_chars: int = MAX_SPAN_CHARS,
) -> str | None:
    """Цитата з `text`: речення з `anchor` і сусідні; None, якщо якоря немає.

    Порівняння нечутливе до регістру, пробілів, виду лапок, апострофів, тире й
    переносів слів. Для OCR-сканів є запасний пошук без пробілів і з
    гомогліфами латиниці/кирилиці. Якщо повний якір не знайдено, пробує його перші 5 слів.
    `end_anchor` (кінець останнього речення) розтягує цитату до свого речення,
    якщо воно не далі `max_sentences` речень і `max_chars` символів; інакше його
    ігноруємо. Далі цитата добирається до `min_sentences` речень у межах розділу
    (заголовок не перетинаємо).
    """
    text = clean_text(text)
    norm_anchor = _normalize_anchor(clean_text(anchor))
    if not norm_anchor:
        return None
    norm_text, pos = _normalize_with_map(text)
    candidates = [norm_anchor]
    words = norm_anchor.split()
    if len(words) > 5:
        candidates.append(" ".join(words[:5]))
    found = next(
        (f for f in (_locate(c, norm_text, pos) for c in candidates) if f is not None), None
    ) or _locate_ocr(candidates, text)
    if found is not None:
        start, end = found
        heads = set(_heading_breaks(text))
        segs = _segments(text, _boundaries(text))
        si = next(i for i, (a, b) in enumerate(segs) if a <= start < b)
        # Якір, скопійований разом із заголовком, — цитата починається після заголовка.
        while segs[si][1] in heads and si + 1 < len(segs):
            si += 1
        ei = si
        if end_anchor:
            norm_end = _normalize_anchor(clean_text(end_anchor))
            idx = bisect_left(pos, end)
            tail = _locate(norm_end, norm_text, pos, idx) if norm_end else None
            if tail is not None:
                tj = next(i for i, (a, b) in enumerate(segs) if a < tail[1] <= b)
                inside_heading = any(segs[j][1] in heads for j in range(si, tj))
                if (
                    tj - si + 1 <= max_sentences
                    and segs[tj][1] - segs[si][0] <= max_chars
                    and not inside_heading
                ):
                    ei = tj
        si, ei = _window(segs, heads, si, ei, min_sentences, max_chars)
        quote = _span(text, segs[si][0], segs[ei][1])
        if si == ei and len(quote) > MAX_QUOTE_CHARS:
            quote = _span(text, start, start + MAX_QUOTE_CHARS)
        return quote
    return None
