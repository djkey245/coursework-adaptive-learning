import uuid

import pytest

from al.relations.dates import chronology_chain, extract_date
from al.relations.units import UnitRec


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 грудня 2013 р. у Києві…", (2013, 12, 1)),
        ("У травні 1945 р. ЦК…", (1945, 5, 0)),
        ("У 1949 р. радянська влада…", (1949, 0, 0)),
        ("У 1945–1949 рр. …", (1945, 0, 0)),
        ("наприкінці 1950-х років", None),
        ("у XX ст.", None),
        ("відбудовано 129 шахт", None),
        ("відбудовано 1500 шахт", None),
        ("за 1200 років", None),
        ("понад 2000 років тому", None),
        ("5 Sept. 2014 talks", (2014, 9, 5)),
        ("on 5 Jan. 2014", (2014, 1, 5)),
        ("on 5 Jan 2014", (2014, 1, 5)),
        ("листопад 1991 року", (1991, 11, 0)),
        ("12 лютого 1991 р.", (1991, 2, 12)),
        ("У 1945-1949 рр.", (1945, 0, 0)),
        ("у 1990-х", None),
        ("2 млрд", None),
        ("In March 2001 it", (2001, 3, 0)),
        ("On 5 September 2014 the talks…", (2014, 9, 5)),
        ("Python 3 was released in 2008.", (2008, 0, 0)),
    ],
)
def test_extract_date_cases(text, expected):
    assert extract_date(text) == expected


def _unit(text: str, type_: str = "fact") -> UnitRec:
    return UnitRec(
        id=uuid.uuid4(),
        text=text,
        quote="",
        type=type_,
        sphere_id=uuid.uuid4(),
        order=0,
        window=0,
        chapter=None,
    )


def test_chain_links_neighbours_only():
    u45 = _unit("У 1945 р. a")
    u49a = _unit("У 1949 р. b")
    u49b = _unit("У 1949 р. c")
    u53 = _unit("У 1953 р. d")
    p = _unit("У 1947 р. принцип", "principle")
    units = [u53, u49a, p, u45, u49b]
    members = {u.id for u in units}
    pairs = chronology_chain(units, members)
    assert set(pairs) == {
        (u45.id, u49a.id),
        (u45.id, u49b.id),
        (u49a.id, u53.id),
        (u49b.id, u53.id),
    }
    assert len(pairs) == 4
    assert all(p.id not in pair for pair in pairs)


def test_chain_partial_dates_not_ordered():
    a = _unit("У 1945 р. a")
    b = _unit("У травні 1945 р. b")
    c = _unit("У 1946 р. c")
    pairs = chronology_chain([a, b, c], {a.id, b.id, c.id})
    assert set(pairs) == {(a.id, c.id), (b.id, c.id)}
