"""Тести розпізнавання службових розділів книги."""

import pytest

from al.service_sections import is_service_title


@pytest.mark.parametrize(
    "title",
    [
        "Предисловие",
        "Благодарности",
        "О книге",
        "Об авторе",
        "Ответы к упражнениям",
        "Приложение А. Ответы к упражнениям",
        "Передмова",
        "Подяки",
        "Про автора",
        "Відповіді до вправ",
        "About the Book",
        "About the Author",
        "Acknowledgments",
        "Preface",
        "Contents",
        "Versioning History",
        "Титульна сторінка",
        "List of Links by Chapter for Print",
        "Appendix B: Answers to Exercises",
        "Index",
        "Список використаної літератури",
    ],
)
def test_service_titles(title: str) -> None:
    assert is_service_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Глава 1. Знакомство с алгоритмами",
        "Глава 11. Что дальше?",
        "Вступ",
        "Введение",
        "Introduction",
        "Glossary",
        "The Goodies",
        "Files",
        "Хеш-таблицы",
        "Індекси масивів",
        "§ 11",
        "Предисловие к хеш-таблицам и индексам",
        None,
        "",
    ],
)
def test_teaching_titles(title: str | None) -> None:
    assert not is_service_title(title)
