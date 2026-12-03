"""Тести pmap: порядок, виняток, послідовний режим, справжня паралельність."""

from __future__ import annotations

import threading
import time

import pytest

from al.parallel import pmap


def test_pmap_preserves_order() -> None:
    def slow_square(x: int) -> int:
        time.sleep(0.01 * (5 - x))  # пізніші елементи завершуються раніше
        return x * x

    assert pmap(slow_square, [1, 2, 3, 4], workers=4) == [1, 4, 9, 16]


def test_pmap_sequential_when_one_worker() -> None:
    threads: set[int] = set()

    def record(x: int) -> int:
        threads.add(threading.get_ident())
        return x

    assert pmap(record, list(range(10)), workers=1) == list(range(10))
    assert threads == {threading.get_ident()}


def test_pmap_runs_concurrently() -> None:
    t0 = time.perf_counter()
    pmap(lambda _x: time.sleep(0.2), list(range(8)), workers=8)
    assert time.perf_counter() - t0 < 0.8


def test_pmap_propagates_first_error() -> None:
    def boom(x: int) -> int:
        if x == 3:
            raise ValueError("збій на 3")
        return x

    with pytest.raises(ValueError, match="збій на 3"):
        pmap(boom, list(range(6)), workers=3)


@pytest.mark.parametrize("workers", [1, 4])
def test_pmap_on_done_called_per_item(workers: int) -> None:
    calls: list[int] = []
    lock = threading.Lock()

    def on_done() -> None:
        with lock:
            calls.append(1)

    items = list(range(7))
    assert pmap(lambda x: x + 1, items, workers, on_done=on_done) == [x + 1 for x in items]
    assert len(calls) == len(items)
