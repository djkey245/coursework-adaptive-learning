import importlib.util
import sys
from pathlib import Path

import pytest

_P = Path(__file__).resolve().parents[4] / "research/experiments/12-sutnosti-v-konveieri/compare.py"
_spec = importlib.util.spec_from_file_location("exp12_compare", _P)
cmp = importlib.util.module_from_spec(_spec)
sys.modules["exp12_compare"] = cmp
_spec.loader.exec_module(cmp)


def test_layer_cost_sums_entities_and_extra_extract_output() -> None:
    # 200 тис. додаткових вихідних токенів × $0.75/1M = $0.15; + $0.024 злиття.
    res = cmp.layer_cost(
        entities_usd=0.024, extract_out_new=500_000, extract_out_base=300_000, out_price=0.75
    )
    assert res["extract_extra_tokens"] == 200_000
    assert res["extract_extra_usd"] == pytest.approx(0.15)
    assert res["total_usd"] == pytest.approx(0.174)
    assert res["budget_usd"] == 0.15
    assert res["ok"] is False


def test_layer_cost_within_budget_and_negative_delta() -> None:
    # Якщо v9 вивів менше за v8, додатковий вихід рахується як від'ємний, а не нуль.
    res = cmp.layer_cost(
        entities_usd=0.03, extract_out_new=90_000, extract_out_base=100_000, out_price=0.75
    )
    assert res["extract_extra_tokens"] == -10_000
    assert res["total_usd"] == pytest.approx(0.0225)
    assert res["ok"] is True


def test_layer_cost_uses_estimate_budget() -> None:
    from al.estimate import ENTITY_LAYER_BUDGET_USD

    res = cmp.layer_cost(entities_usd=0.0, extract_out_new=0, extract_out_base=0, out_price=1.0)
    assert res["budget_usd"] == ENTITY_LAYER_BUDGET_USD


def test_units_stats() -> None:
    res = cmp.units_stats(["абв", "абвгде", "а" * 9], pages=2)
    assert res == {"count": 3, "mean_len": pytest.approx(6.0), "per_page": pytest.approx(1.5)}


def test_units_stats_empty_and_no_pages() -> None:
    assert cmp.units_stats([], pages=0) == {"count": 0, "mean_len": 0.0, "per_page": 0.0}


def test_within() -> None:
    assert cmp.within(1100, 1000, 0.10)
    assert cmp.within(900, 1000, 0.10)
    assert not cmp.within(1101, 1000, 0.10)
    assert not cmp.within(5, 0, 0.10)


def test_effective_tokens_takes_original_for_cached() -> None:
    rows = [
        {"key": "a", "cached": False, "output_tokens": 10, "cost_usd": 0.1},
        {"key": "b", "cached": True, "output_tokens": 0, "cost_usd": 0.0},
        {"key": "c", "cached": True, "output_tokens": 0, "cost_usd": 0.0},
    ]
    originals = {"b": {"output_tokens": 7, "cost_usd": 0.05}}
    res = cmp.effective_totals(rows, originals)
    # c без оригіналу — рахується нулем і як невідновлений.
    assert res == {"output_tokens": 17, "cost_usd": pytest.approx(0.15), "unresolved": 1}


def test_person_groups_only_multi_name() -> None:
    rows = [
        ("e1", "Богдан Хмельницький", "person", "Богдан Хмельницький"),
        ("e1", "Богдан Хмельницький", "person", "Хмельницький"),
        ("e1", "Богдан Хмельницький", "person", "Хмельницький"),
        ("e2", "Іван Мазепа", "person", "Іван Мазепа"),
        ("e3", "Київ", "place", "Київ"),
        ("e3", "Київ", "place", "м. Київ"),
    ]
    assert cmp.person_groups(rows) == [
        {
            "entity_id": "e1",
            "name": "Богдан Хмельницький",
            "names": ["Богдан Хмельницький", "Хмельницький"],
            "mentions": 3,
        }
    ]


def test_window_signature_ignores_whitespace_and_differs_by_text() -> None:
    a = cmp.window_signature("1/2", ["Текст  один.", "Два\nтри"])
    b = cmp.window_signature("1/2", ["Текст один.", "Два три"])
    c = cmp.window_signature("1/2", ["Текст один.", "Два чотири"])
    assert a == b
    assert a != c
    assert a[0] == "1/2"


def test_window_signature_respects_chunk_boundaries() -> None:
    # Ті самі символи, але інакше розбиті на чанки — інше вікно.
    assert cmp.window_signature("p", ["аб", "в"]) != cmp.window_signature("p", ["а", "бв"])


def test_compare_windows_same() -> None:
    sigs = [("1", "h1"), ("2", "h2")]
    res = cmp.compare_windows(sigs, list(sigs))
    assert res == {
        "same": True,
        "windows_new": 2,
        "windows_base": 2,
        "matching": 2,
        "first_diff": None,
    }


def test_compare_windows_different() -> None:
    new = [("1", "h1"), ("2", "hX"), ("3", "h3")]
    base = [("1", "h1"), ("2", "h2")]
    res = cmp.compare_windows(new, base)
    assert res["same"] is False
    assert res["windows_new"] == 3 and res["windows_base"] == 2
    assert res["matching"] == 1
    assert res["first_diff"] == 1


def test_compare_windows_same_set_other_order_is_not_same() -> None:
    a, b = ("1", "h1"), ("2", "h2")
    res = cmp.compare_windows([a, b], [b, a])
    assert res["same"] is False and res["matching"] == 2 and res["first_diff"] == 0


def test_verdicts_comparable() -> None:
    v = cmp.verdicts(
        cost_ok=True, units_count_ok=False, units_len_ok=True, share_ok=True, comparable=True
    )
    assert v["layer_cost"] is True
    assert v["units_count"] is False
    assert v["units_mean_len"] is True
    assert v["share_with_mentions"] is True
    assert v["person_merges"] == "ручна розмітка"


def test_verdicts_incomparable_windows() -> None:
    v = cmp.verdicts(
        cost_ok=True, units_count_ok=True, units_len_ok=True, share_ok=False, comparable=False
    )
    assert v["layer_cost"] == cmp.INCOMPARABLE
    assert v["units_count"] == cmp.INCOMPARABLE
    assert v["units_mean_len"] == cmp.INCOMPARABLE
    # Частка згадок рахується лише за новим прогоном — від вікон не залежить.
    assert v["share_with_mentions"] is False


def test_pick_originals_skips_errors_cached_and_empty_responses() -> None:
    rows = [
        # Помилка з нулями — не оригінал.
        {"key": "a", "cached": False, "error": "429", "has_response": False,
         "output_tokens": 0, "cost_usd": 0.0},
        {"key": "a", "cached": True, "error": None, "has_response": True,
         "output_tokens": 0, "cost_usd": 0.0},
        {"key": "a", "cached": False, "error": None, "has_response": True,
         "output_tokens": 9, "cost_usd": 0.02},
        {"key": "a", "cached": False, "error": None, "has_response": True,
         "output_tokens": 11, "cost_usd": 0.03},
        {"key": "b", "cached": False, "error": None, "has_response": False,
         "output_tokens": 0, "cost_usd": 0.0},
    ]  # fmt: skip
    assert cmp.pick_originals(rows) == {"a": {"output_tokens": 9, "cost_usd": 0.02}}


def test_render_marks_incomparable_windows() -> None:
    cost = cmp.layer_cost(entities_usd=0.02, extract_out_new=10, extract_out_base=5, out_price=0.75)
    cost["ok"] = cmp.INCOMPARABLE
    cost |= {"extract_out_price_per_m": 0.75, "unresolved_cached_calls": 0}
    u = cmp.units_stats(["аб"], pages=1)
    res = {
        "new_run": "11111111-x",
        "baseline_run": "eaa0cd1f-x",
        "windows": {
            **cmp.compare_windows([("1", "a")], [("1", "b")]),
            "extract_calls_new": 1,
            "extract_calls_base": 1,
        },
        "cost": cost,
        "units": {"new": u, "baseline": u},
        "entities": {
            "new": {
                "entities": 1, "mentions": 1, "unbound_mentions": 0, "mentions_per_unit": 1.0,
                "share_with_mentions": 1.0, "generic": 0, "precedes": 0,
            },
            "exp11": cmp.EXP11,
        },
        "person_groups": [],
        "verdict": cmp.verdicts(
            cost_ok=True, units_count_ok=True, units_len_ok=True, share_ok=True, comparable=False
        ),
    }  # fmt: skip
    text = cmp.render(res)
    assert "УВАГА: вікна різні" in text
    assert text.count(cmp.INCOMPARABLE) >= 4
    assert "в межах" not in text


def test_layer_cost_extract_v8_adds_no_extract_difference() -> None:
    # extract@v8 не виводить згадок: шар — лише крок entities, навіть якщо виходи різняться.
    res = cmp.layer_cost(
        entities_usd=0.02,
        extract_out_new=500_000,
        extract_out_base=300_000,
        out_price=0.75,
        extract_prompt="extract@v8",
    )
    assert res["extract_extra_tokens"] == 0
    assert res["extract_extra_usd"] == 0.0
    assert res["total_usd"] == pytest.approx(0.02)
    assert res["ok"] is True


def test_effective_totals_counts_key_once_when_paid_in_same_run():
    # Перша спроба прогону оплатила виклик, повтор у тому самому прогоні — кешований:
    # «без кешу» це один виклик, а не два.
    rows = [
        {"key": "k1", "cached": False, "output_tokens": 100, "cost_usd": 0.5},
        {"key": "k1", "cached": True, "output_tokens": 0, "cost_usd": 0.0},
        {"key": "k2", "cached": True, "output_tokens": 0, "cost_usd": 0.0},
    ]
    originals = {
        "k1": {"output_tokens": 100, "cost_usd": 0.5},
        "k2": {"output_tokens": 40, "cost_usd": 0.2},
    }
    res = cmp.effective_totals(rows, originals)
    assert res["output_tokens"] == 140
    assert res["cost_usd"] == pytest.approx(0.7)
    assert res["unresolved"] == 0
