"""Службові розділи книги (передмова, подяки, «про книгу», відповіді до вправ…).

Це метадані видання, а не навчальний матеріал: у графі вони дають сфери на кшталт
«Контактная информация издательства» й ізольовані вершини DAG. Крок extract їх
пропускає. Розпізнаємо за назвою вузла дерева (uk/ru/en); «Вступ», «Введение»,
«Introduction» і глосарій — навчальні, їх не чіпаємо.
"""

from __future__ import annotations

import re

_PATTERNS = [
    # Передмова й подяки.
    r"передмова( до .*(видання|перекладу))?|від автора|від видавця|від перекладача",
    r"предисловие( (к|ко) .*(изданию|переводу))?|от автора|от издательства|от издателя|от переводчика",
    r"preface|foreword|prologue to the .* edition",
    r"подяк[аи]|благодарност[ьи]|acknowledg(e)?ments?",
    # Відомості про книгу, автора, видання.
    r"(про|о|об) (цю )?(книг[уеи]|автор[аіеи]|авторах|этой книге)",
    r"about (this|the) (book|authors?)|about the authors?",
    r"зміст|содержание|оглавление|(table of )?contents",
    r"титульна сторінка|титульный лист|title page|copyright( page)?|colophon|колофон",
    r"(versioning|version|revision) history|історія версій|история версий",
    r"list of links.*",
    # Відповіді, бібліографія, покажчики.
    r"відповіді( до (вправ|завдань))?|ответы( (к|на) (упражнени\w+|задани\w+|вопрос\w+))?",
    r"answers?( to (the )?(exercises|questions|quizzes))?|solutions to (the )?exercises",
    r"(бібліографія|список (використаної )?літератури|література)",
    r"(библиография|список (использованной )?литературы|литература)",
    r"bibliography|references|further reading",
    r"(предметний |алфавітний )?покажчик|(предметный |алфавитный )?указатель|index",
]
_SERVICE = re.compile(r"(?:" + "|".join(_PATTERNS) + r")", re.IGNORECASE)
# Префікс додатка чи номера: «Приложение А. Ответы…», «Appendix B: Answers…», «12. Index».
_PREFIX = re.compile(
    r"^(?:(?:додаток|приложение|appendix)\s*[\w\d]{0,3}\s*[.:—–-]?\s*|\d+[.)]?\s+)",
    re.IGNORECASE,
)


def is_service_title(title: str | None) -> bool:
    """Чи назва вузла дерева — службовий розділ (вся назва, без префікса додатка)."""
    if not title:
        return False
    t = " ".join(title.replace("ё", "е").replace("Ё", "Е").split()).strip(" .:")
    t = _PREFIX.sub("", t)
    return _SERVICE.fullmatch(t) is not None
