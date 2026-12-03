"""Тести пошуку цитати за якорем."""

from al.quotes import find_quote

TEXT = (
    "Поляни мали правильний шлюб. У Деревлян, у Сїверян і иньших не було „браченья“, "
    "правильного шлюбу, а хапали собі жінок коло води. Так писав літописець!"
)


def test_find_quote_expands_to_sentence() -> None:
    assert find_quote("У Деревлян, у Сїверян", TEXT) == (
        "У Деревлян, у Сїверян і иньших не було „браченья“, правильного шлюбу, "
        "а хапали собі жінок коло води."
    )


def test_find_quote_ignores_case_quotes_apostrophes_and_spaces() -> None:
    assert find_quote('не   було "браченья"', TEXT) is not None
    text = "Сім’я була основою громади."
    assert find_quote("сім'я була основою", text) == "Сім’я була основою громади."


def test_find_quote_falls_back_to_first_five_words() -> None:
    q = find_quote("хапали собі жінок коло води на ігрищах між селами", TEXT)
    assert q is not None and q.startswith("У Деревлян") and q.endswith("коло води.")


def test_find_quote_missing_returns_none() -> None:
    assert find_quote("Цього речення немає", TEXT) is None
    assert find_quote("", TEXT) is None


def test_find_quote_caps_long_sentence() -> None:
    long = "Початок " + "слово " * 200 + "кінець."
    q = find_quote("Початок слово", long)
    assert q is not None and len(q) <= 400


def test_find_quote_does_not_stop_at_abbreviations_and_initials() -> None:
    text = (
        "Вступ. Родина з 1780 р. володіла 120 тис. десятин землі на Полтавщині, а "
        "згодом М. Грушевський і с.-р. партія підтримали вел. князівство. Кінець."
    )
    assert find_quote("Родина з 1780", text) == (
        "Родина з 1780 р. володіла 120 тис. десятин землі на Полтавщині, а "
        "згодом М. Грушевський і с.-р. партія підтримали вел. князівство."
    )


def test_find_quote_matches_across_line_hyphenation_and_cleans_it() -> None:
    text = "Делегати дякували Ста-\nліну за перемогу, а ще раз ­ сло­во. Далі."
    q = find_quote("дякували Сталіну за перемогу", text)
    assert q == "Делегати дякували Сталіну за перемогу, а ще раз слово."


def test_find_quote_keeps_real_hyphens() -> None:
    text = "Це північно-західний край. Далі."
    assert find_quote("північно-західний", text) == "Це північно-західний край."


def test_find_quote_spans_to_end_anchor() -> None:
    text = "Початок. Перше речення про подію. Друге речення з датою 2004 року. Третє."
    q = find_quote("Перше речення про", text, end_anchor="з датою 2004 року")
    assert q == "Перше речення про подію. Друге речення з датою 2004 року."


def test_find_quote_ignores_missing_or_far_end_anchor() -> None:
    text = "Перше речення про подію. " + "Довге речення. " * 60 + "Кінцеве речення тут."
    assert find_quote("Перше речення", text, end_anchor="немає такого") == (
        "Перше речення про подію."
    )
    assert find_quote("Перше речення", text, end_anchor="Кінцеве речення") == (
        "Перше речення про подію."
    )


def test_find_quote_stops_before_chronicle_items_and_numbered_headings() -> None:
    text = "Підписано договір 10 лютого 1947 р. 1951 р. – обмін ділянками. Далі."
    assert find_quote("Підписано договір", text) == "Підписано договір 10 лютого 1947 р."
    text = "There is a tradeoff. 2.8 Debugging Three kinds of errors can occur."
    assert find_quote("There is a tradeoff", text) == "There is a tradeoff."


def test_clean_text_drops_private_use_glyphs() -> None:
    from al.quotes import clean_text

    assert " ".join(clean_text("мали  право").split()) == "мали право"


def test_find_quote_does_not_stop_at_list_enumerator() -> None:
    text = (
        "Here is the flow of execution for a while statement: 1. Determine whether "
        "the condition is true or false. 2. If false, exit the while statement."
    )
    assert find_quote("Here is the flow of execution", text) == (
        "Here is the flow of execution for a while statement: 1. Determine whether "
        "the condition is true or false."
    )
    q = find_quote("Here is the flow", text, end_anchor="exit the while statement")
    assert q is not None and q.endswith("2. If false, exit the while statement.")


def test_find_quote_drops_heading_line_before_sentence() -> None:
    text = (
        "Write a program that lists all the words that solve the Puzzler. Solution:\n"
        "com/code/homophone.py .\n\nChapter 12\n\nTuples\n"
        "A tuple is a sequence of values. The values can be any type, and they are\n"
        "indexed by integers, so in that respect tuples are a lot like lists.\n"
    )
    assert find_quote("A tuple is a sequence", text) == "A tuple is a sequence of values."


def test_find_quote_keeps_wrapped_body_lines_together() -> None:
    text = (
        "Fruitful functions are functions that return values. In the next chapter\n"
        "we will see that the function returns a value that we\n"
        "Python programmers call the result of the function call.\n"
    )
    assert find_quote("we will see that", text) == (
        "In the next chapter we will see that the function returns a value that we "
        "Python programmers call the result of the function call."
    )


def test_find_quote_keeps_chronicle_item_after_year_abbreviation() -> None:
    text = "Квітень 1945 р. – арешт митрополита УГКЦ Йосипа Сліпого. 1946 р. – собор."
    assert find_quote("Квітень 1945", text) == (
        "Квітень 1945 р. – арешт митрополита УГКЦ Йосипа Сліпого."
    )


WINDOW = (
    "Вступ до теми. Колективізація почалася 1929 р. Вона знищила одноосібні господарства. "
    "Селян примусово об'єднували в колгоспи. Опір придушували. Наслідком став Голодомор."
)


def test_find_quote_takes_at_least_min_sentences() -> None:
    q = find_quote("Колективізація почалася", WINDOW, min_sentences=2)
    assert q == "Колективізація почалася 1929 р. Вона знищила одноосібні господарства."


def test_find_quote_extends_backwards_at_end_of_text() -> None:
    q = find_quote("Наслідком став Голодомор", WINDOW, min_sentences=2)
    assert q == "Опір придушували. Наслідком став Голодомор."


def test_find_quote_end_anchor_within_max_sentences() -> None:
    q = find_quote(
        "Колективізація почалася", WINDOW, end_anchor="Опір придушували", max_sentences=4
    )
    assert q is not None and q.startswith("Колективізація") and q.endswith("Опір придушували.")


def test_find_quote_ignores_end_anchor_beyond_max_sentences() -> None:
    q = find_quote(
        "Вступ до теми", WINDOW, end_anchor="став Голодомор", min_sentences=2, max_sentences=4
    )
    assert q == "Вступ до теми. Колективізація почалася 1929 р."


def test_find_quote_window_does_not_cross_heading() -> None:
    text = (
        "Перше речення розділу про колгоспи й радгоспи на селі.\n"
        "Друге речення закриває цей розділ про колгоспи.\n"
        "Індустріалізація\n"
        "Третє речення вже з наступного розділу про заводи й фабрики.\n"
    )
    q = find_quote("Друге речення закриває", text, min_sentences=2)
    assert q == (
        "Перше речення розділу про колгоспи й радгоспи на селі. "
        "Друге речення закриває цей розділ про колгоспи."
    )


def test_find_quote_skips_heading_copied_into_anchor() -> None:
    text = (
        "Previous paragraph ends here with a long enough line of text to set width.\n"
        "12.1\nTuples are immutable\n"
        "A tuple is a sequence of values. The values can be any type, and they are\n"
        "indexed by integers, so in that respect tuples are a lot like lists.\n"
    )
    q = find_quote("12.1 Tuples are immutable A tuple", text, min_sentences=2)
    assert q is not None and q.startswith("A tuple is a sequence of values.")


GLOSSARY = (
    "Glossary\n"
    "loop: A part of a program that can run repeatedly.\n"
    "encapsulation: The process of transforming a sequence of statements into a function definition.\n"
    "generalization: The process of replacing something unnecessarily specific (like a number)\n"
    "with something appropriately general (like a variable or parameter).\n"
    "keyword argument: An argument that includes the name of the parameter as a “keyword”.\n"
    "development plan: A process for writing programs.\n"
)


def test_find_quote_stops_at_next_glossary_entry() -> None:
    assert find_quote("encapsulation: The process", GLOSSARY, min_sentences=1) == (
        "encapsulation: The process of transforming a sequence of statements into a "
        "function definition."
    )
    q = find_quote("generalization: The process", GLOSSARY)
    assert q is not None and q.endswith("(like a variable or parameter).")
    assert find_quote("keyword argument", GLOSSARY) == (
        "keyword argument: An argument that includes the name of the parameter as a “keyword”."
    )


def test_find_quote_glossary_rule_keeps_wrapped_lowercase_line() -> None:
    text = "The value is stored in a variable.\nthat we call x and use later. Next.\n"
    assert find_quote("The value is stored", text) == (
        "The value is stored in a variable. that we call x and use later."
    )


def test_find_quote_glossary_heading_is_not_glued_to_entry() -> None:
    text = (
        "The previous section ends with a complete sentence of ordinary length here.\n"
        "Exercises\n" + GLOSSARY
    )
    q = find_quote("Exercises Glossary loop: A part", text, min_sentences=2)
    assert q is not None and q.startswith("loop: A part of a program")
    q = find_quote("encapsulation: The process", text, min_sentences=2)
    assert q is not None and "Glossary" not in q


def test_find_quote_ocr_word_split_without_hyphen() -> None:
    # OCR губить дефіс переносу: «на каж\ndом шаге».
    text = "Жадный алгоритм прост: на каж\nдом шаге он выбирает оптимальный вариант. Далее."
    q = find_quote("Жадный алгоритм прост: на каждом шаге", text)
    assert q == "Жадный алгоритм прост: на каж дом шаге он выбирает оптимальный вариант."


def test_find_quote_ocr_mixed_latin_cyrillic() -> None:
    # У тексті кирилична «п» і «О», модель пише латиницею.
    text = "Время выполнения O(log п) быстрее О(п), а это важно. Далее."
    assert find_quote("Время выполнения O(log n) быстрее O(n),", text) is not None
    text = "Вспомните: нумерация элементов нaчинается с 0. Далее."
    assert find_quote("нумерация элементов начинается с О", text) is not None


def test_find_quote_ocr_fallback_ignores_short_anchor() -> None:
    assert find_quote("ab cd", "abcd efgh.") is None
