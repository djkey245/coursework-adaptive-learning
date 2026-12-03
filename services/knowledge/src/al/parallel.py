"""Паралельні виклики моделей усередині кроку.

Виклики незалежні (розділ, чанк, сфера), тому їх можна пускати пулом потоків.
Запис у сесію БД робить лише головний потік: функції, передані в `pmap`,
не мають торкатися `ctx.session`. Журнал LLM-викликів відкриває власну сесію
на кожен виклик, тож він потокобезпечний.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait


def pmap[T, R](
    fn: Callable[[T], R],
    items: Sequence[T],
    workers: int,
    on_done: Callable[[], None] | None = None,
) -> list[R]:
    """Застосовує `fn` до кожного елемента, зберігаючи порядок результатів.

    `workers <= 1` — звичайний послідовний цикл (детерміновано для тестів).
    Перший виняток скасовує ще не розпочаті задачі й пробрасується далі.
    `on_done` викликається після кожного успішно завершеного елемента (з потоку
    пулу, якщо `workers > 1`), тож має бути потокобезпечним.
    """

    def call(item: T) -> R:
        result = fn(item)
        if on_done is not None:
            on_done()
        return result

    if workers <= 1 or len(items) <= 1:
        return [call(item) for item in items]

    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        futures = [pool.submit(call, item) for item in items]
        done, _pending = wait(futures, return_when=FIRST_EXCEPTION)
        for fut in futures:
            if fut in done and fut.exception() is not None:
                for other in futures:
                    other.cancel()
                raise fut.exception()  # type: ignore[misc]
        return [fut.result() for fut in futures]
