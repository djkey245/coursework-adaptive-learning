"""Черга конвеєра: поки одна книга обробляється, друга чекає свого слоту."""

from __future__ import annotations

import threading
import time

from sqlalchemy import Engine

from al.queue import pipeline_slot, queue_waiters

KEY = 0x7E57_0001  # окремий ключ, щоб не зачепити справжню чергу


def test_second_waits_until_first_releases(engine: Engine) -> None:
    order: list[str] = []
    positions: list[int] = []
    first_in = threading.Event()
    release_first = threading.Event()

    def first() -> None:
        with pipeline_slot(engine, key=KEY):
            order.append("first:start")
            first_in.set()
            release_first.wait(5)
            order.append("first:end")

    def second() -> None:
        with pipeline_slot(engine, key=KEY, on_queued=positions.append):
            order.append("second:start")

    t1 = threading.Thread(target=first)
    t1.start()
    assert first_in.wait(5)
    t2 = threading.Thread(target=second)
    t2.start()

    deadline = time.monotonic() + 5
    while queue_waiters(engine, KEY) == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert queue_waiters(engine, KEY) == 1
    assert order == ["first:start"]  # друга не почалась, поки перша тримає слот

    release_first.set()
    t1.join(5)
    t2.join(5)
    assert order == ["first:start", "first:end", "second:start"]
    assert positions == [1]
    assert queue_waiters(engine, KEY) == 0


def test_slot_released_on_error(engine: Engine) -> None:
    try:
        with pipeline_slot(engine, key=KEY):
            raise RuntimeError("крок упав")
    except RuntimeError:
        pass
    queued: list[int] = []
    with pipeline_slot(engine, key=KEY, on_queued=queued.append):
        pass
    assert queued == []  # слот вільний — без очікування
