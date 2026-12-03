# ДОДАТОК А

## ЛІСТИНГИ КЛЮЧОВИХ МОДУЛІВ

Повний вихідний код застосунку розміщено в репозиторії: https://github.com/djkey245/coursework-adaptive-learning. Нижче наведено уривки ключових модулів.

<!-- Дослівні уривки з services/knowledge/src/al станом на коміт 2732e15. Номери рядків — у назвах лістингів. Якщо код зміниться, перегенеруй тими самими діапазонами. -->

Лістинг А.1 – Логічні вікна екстракції за деревом книги (windows.py, рядки 52–106)

```python
def plan_windows(
    roots: list[NodeLike],
    children_by_parent: dict[uuid.UUID | None, list[NodeLike]],
    chunks_by_node: dict[uuid.UUID, list[ChunkLike]],
    *,
    max_pages: int,
    merge: bool = True,
) -> list[Window]:
    """Вікна для вузлів `roots` у порядку книги; кожен чанк потрапляє рівно в одне вікно."""

    def subtree_chunks(node: NodeLike) -> list[ChunkLike]:
        out = list(chunks_by_node.get(node.id, []))
        for ch in children_by_parent.get(node.id, []):
            out.extend(subtree_chunks(ch))
        return out

    def visit(node: NodeLike) -> list[Window]:
        kids = children_by_parent.get(node.id, [])
        if _pages(node) <= max_pages or not kids:
            chunks = subtree_chunks(node)
            return [Window(node, sorted(chunks, key=lambda c: c.ordinal))] if chunks else []
        windows: list[Window] = []
        own = chunks_by_node.get(node.id, [])
        if own:
            windows.append(Window(node, sorted(own, key=lambda c: c.ordinal)))
        for kid in kids:
            kid_windows = visit(kid)
            if len(kid_windows) > 1:
                for w in kid_windows:
                    w.whole = False
            windows.extend(kid_windows)
        if merge:
            windows = _merge(windows, node, max_pages)
        for w in windows:
            w.whole = False  # для рівня вище це шматки розкладеного вузла
        return windows

    result: list[Window] = []
    for root in roots:
        result.extend(visit(root))
    return result


def _merge(windows: list[Window], parent: NodeLike, max_pages: int) -> list[Window]:
    """Жадібно об'єднує сусідні цілі вікна, поки разом вони вміщаються в `max_pages`."""
    out: list[Window] = []
    for w in windows:
        if out and out[-1].whole and w.whole:
            last = out[-1]
            joined = Window(parent, last.chunks + w.chunks)
            if joined.pages <= max_pages:
                out[-1] = joined
                continue
        out.append(w)
    return out
```

Лістинг А.2 – Пошук дослівної цитати за якорем (quotes.py, рядки 242–300)

```python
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
```

Лістинг А.3 – Прямі свідчення тесту рівня і рівні тем (roadmap/mastery.py, рядки 28–100)

```python
def direct_evidence(
    session: Session, run_id: UUID, graph: GraphView, answers: list[QuizAnswer]
) -> tuple[dict[UUID, Evidence], int]:
    """Прямі свідчення сфер: відповідь на розділ зараховується сферам його піддерева.

    Повертає `{сфера: (індекси правильних відповідей, індекси неправильних)}` і кількість
    відповідей, чий якір не вдалося прив'язати до вузла дерева запуску (`unresolved`).
    Індекси (а не лічильники) потрібні, щоб одну відповідь не рахувати двічі.
    """
    nodes = {n.id: n for n in session.scalars(select(DocNode).where(DocNode.run_id == run_id))}
    right: dict[UUID, set[int]] = {}
    wrong: dict[UUID, set[int]] = {}
    unresolved = 0
    for idx, ans in enumerate(answers):
        node_id = resolve_anchor(session, run_id, ans.anchor)
        if node_id is None:
            unresolved += 1
            continue
        for sid in node_spheres(graph, nodes, node_id):
            (right if ans.correct else wrong).setdefault(sid, set()).add(idx)
    return {
        sid: (frozenset(right.get(sid, ())), frozenset(wrong.get(sid, ())))
        for sid in right.keys() | wrong.keys()
    }, unresolved


def mastery_levels(
    graph: GraphView,
    direct: Mapping[UUID, Evidence],
    overrides: Overrides,
    p: MasteryParams,
) -> dict[UUID, Level]:
    """Рівень кожної сфери, яку зачепив тест чи явна дія учня; решта — `normal` (у мапі відсутні).

    `direct[sid]` — індекси правильних і неправильних відповідей прямо на розділ сфери.
    Виведене правильне: сфера — передумова сфери з прямим правильним. Виведене неправильне:
    сфера — передумова (напряму чи через ланцюжок) сфери з прямим неправильним і сама не має
    прямих правильних. Залежні від сфери з хибною відповіддю сфери тест не зачіпає.
    `known` — щонайменше `known_min_correct` РІЗНИХ правильних відповідей, що покривають сферу
    (на її розділ або на сферу-нащадка), і жодної прямої неправильної.
    """
    wrong = {sid for sid, (_r, w) in direct.items() if w}
    # Передумови сфер із прямою хибною відповіддю — кандидати на виведене неправильне.
    inferred_wrong = graph.ancestors(wrong) if wrong else set()
    covering: dict[UUID, set[int]] = {}
    for sid, (r, _w) in direct.items():
        if not r:
            continue
        for sub in (sid, *graph.ancestors([sid])):
            covering.setdefault(sub, set()).update(r)

    levels: dict[UUID, Level] = {}
    for sid in graph.spheres:
        r, w = direct.get(sid, (frozenset(), frozenset()))
        level: Level = "normal"
        if w:
            level = "focus"
        elif len(covering.get(sid, ())) >= p.known_min_correct:
            level = "known"
        elif r:
            level = "review"
        elif sid in inferred_wrong:
            level = "focus"
        elif sid in covering:
            level = "review"

        if sid in overrides.known:
            level = "known"
        elif sid in overrides.unknown and level in ("known", "review"):
            level = "normal"
        if level != "normal":
            levels[sid] = level
    return levels
```

Лістинг А.4 – Орієнтовний час вивчення теми (roadmap/timing.py, рядки 13–18)

```python
def sphere_minutes(info: SphereInfo, p: RoadmapParams) -> int:
    """Обчислює орієнтовний час вивчення сфери в хвилинах."""
    raw = (info.words / p.words_per_minute) * p.study_factor + (
        info.unit_count * p.minutes_per_unit
    )
    return math.ceil(raw)
```

# ДОДАТОК Б

## ІНТЕРФЕЙС ЗАСТОСУНКУ

<!-- Знімки з проєкту «Think Python 2e» (запуск 1c9e738a), ширина вікна ≈1456 px; макет той самий, що на планшеті. Книга в бібліотеці названа за ім'ям файлу. -->

![](img/screen-kabinet.jpg)

Рисунок Б.1 – Кабінет: книга, яку користувач вивчає

![](img/screen-shliakh.jpg)

Рисунок Б.2 – Шлях: наступна тема й етапи за розділами книги

![](img/screen-tema.jpg)

Рисунок Б.3 – Картка теми з одиницями знання та цитатами

![](img/screen-chytalka.jpg)

Рисунок Б.4 – Читалка оригінальних сторінок книги

![](img/screen-kviz.jpg)

Рисунок Б.5 – Квіз за темою

# ДОДАТОК В

## ПРИКЛАД ПОДАННЯ КНИГИ ТА ПЕРСОНАЛЬНОГО ПЛАНУ

<!-- Згенеровано coursework/materials/scripts/dodatok_v.py з запуску 1c9e738a-32c8-4ddb-becf-7fb55482037b і проєкту 01a22eae-4391-7bae-b049-5b2a1610e171. Дані дослівні з БД. -->

Книга: Think Python 2e [@downey2015thinkpython]; цитати подано мовою оригіналу дослівно. Дані взято з робочого запуску застосунку; холодний прогін для табл. 3.6 — окремий запуск, тому кількість тем і ОЗ дещо відрізняється. Розділів першого рівня — 22, підрозділів — 218, тем — 168, одиниць знання — 1002. Фрагмент дерева, теми з прикладами одиниць знання, тест рівня і початок персонального плану наведено в табл. В.1–В.4.

Таблиця В.1 – Фрагмент дерева книги: розділ «The way of the program»

| Рівень | Назва | Сторінки |
| :---: | :--- | :---: |
| 1 | The way of the program | 23–30 |
| 2 | What is a program? | 23–23 |
| 2 | Running Python | 24–24 |
| 2 | The first program | 25–25 |
| 2 | Arithmetic operators | 25–25 |
| 2 | Values and types | 26–26 |
| 2 | Formal and natural languages | 26–27 |
| 2 | Debugging | 28–28 |
| 2 | Glossary | 28–28 |
| 2 | Exercises | 29–30 |

Таблиця В.2 – Теми розділу «The way of the program» і приклади одиниць знання

<!-- По одній ОЗ на тему: та, чий текст найбільше збігається зі своєю цитатою. -->

| Тема | ОЗ | Тип | Приклад одиниці знання | Цитата з книги (початок) |
| :--- | :---: | :--- | :--- | :--- |
| The way of the program | 2 | визначення | A program is defined as a sequence of instructions specifying how to perform a computation. | A program is a sequence of instructions that specifies how to perform a computation. |
| Running Python | 2 | визначення | The Python interpreter is a program that reads and executes Python code. | The Python interpreter is a program that reads and executes Python code. |
| The first program | 2 | факт | In Python 2, the print statement does not use parentheses because it is not a function. | In Python 2, the print statement is slightly different; it is not a function, so it… |
| Arithmetic operators | 5 | визначення | Operators are special symbols that represent computations like addition and multiplication. | Python provides operators, which are special symbols that represent computations like… |
| Values and types | 6 | факт | Integers belong to type int, strings belong to str, and floating-point numbers belong to float. | Not surprisingly, integers belong to the type int, strings belong to str and… |
| Formal and natural languages | 9 | принцип | Formal languages are designed to be nearly or completely unambiguous, meaning any statement has exactly one meaning regardless of context, unlike natural languages. | Although formal and natural languages have many features in common—tokens, structure, and… |
| Debugging | 33 | визначення | Programming errors are called bugs, and the process of tracking them down is called debugging. | Programmers make mistakes. For whimsical reasons, programming errors are called bugs and… |
| Glossary of programming concepts | 7 | визначення | A high-level language is a programming language designed to be easy for humans to read and write. | high-level language: A programming language like Python that is designed to be easy for… |
| Programming syntax and data basics | 14 | визначення | A token is one of the basic elements of the syntactic structure of a program, analogous to a word in a natural language. | token: One of the basic elements of the syntactic structure of a program, analogous to a… |
| Debugging and learning methodology | 3 | принцип | Reading the book in front of a computer allows you to test examples as you learn. | Exercise 1.1. It is a good idea to read this book in front of a computer so you can try… |
| Python exercises | 4 | факт | There are 1.61 kilometers in a mile. | Hint: there are 1.61 kilometers in a mile. |

Таблиця В.3 – Тест рівня: розділи, на які поставлено питання

| № | Розділ книги | Відповідь |
| :---: | :--- | :---: |
| 1 | The way of the program › Values and types | неправильна |
| 2 | Functions › Fruitful functions and void functions | неправильна |
| 3 | Lists › A list is a sequence | неправильна |
| 4 | The way of the program › What is a program? | неправильна |
| 5 | Functions › Parameters and arguments | неправильна |
| 6 | Classes and functions › Time | неправильна |
| 7 | Preface | неправильна |
| 8 | Variables, expressions and statements › Expressions and statements | неправильна |
| 9 | Analysis of Algorithms › Order of growth | правильна |
| 10 | Variables, expressions and statements › Assignment statements | неправильна |

Ціль користувача: «Підготовка до іспиту». Цільових тем: 167; етапів: 35; орієнтовний час: 2751 хв (10 тижнів за обраним навантаженням).

Таблиця В.4 – Перші 6 етапів персонального плану

| Етап | Назва | Тем | Хв | Теми (перші три) |
| :---: | :--- | :---: | :---: | :--- |
| 1 | The way of the program · частина 1 | 6 | 73 | The way of the program; Running Python; The first program |
| 2 | The way of the program · частина 2 | 5 | 175 | Debugging; Glossary of programming concepts; Programming syntax and data basics |
| 3 | Variables, expressions and statements · частина 1 | 6 | 58 | Variables and Assignment; Variable Names; Expressions and Statements |
| 4 | Variables, expressions and statements · частина 2 | 3 | 162 | Comments; Errors; Glossary |
| 5 | Functions | 4 | 217 | Functions; Stack diagrams; Fruitful and void functions |
| 6 | Case study: interface design · частина 1 | 6 | 79 | Turtle module; Simple repetition; The for statement |
