"""Підписаний вебхук прогресу: Python → Laravel.

`WebhookSink` — приймач подій для `ProgressTracker`. Трекер кличе його під
власним замком із потоків пулу, тож `__call__` лише кладе подію в чергу
(з об'єднанням за `run_id`), а мережею й повторами займається один фоновий потік.
Підпис: `sha256=` + hex HMAC-SHA256 від `f"{timestamp}.{body}"`.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import threading
import time
from uuid import UUID

import httpx

from al.progress import RunProgress

log = logging.getLogger(__name__)


def sign(body: bytes, timestamp: int, secret: str) -> str:
    """Підпис тіла вебхука: `sha256=<hex>` від `<timestamp>.<body>`."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"sha256={mac.hexdigest()}"


class WebhookSink:
    def __init__(
        self,
        url: str,
        secret: str,
        *,
        client: httpx.Client | None = None,
        attempts: int = 3,
        backoff: float = 0.5,
        timeout: float = 5.0,
    ) -> None:
        self._url = url
        self._secret = secret
        self._client = client or httpx.Client(timeout=timeout)
        self._attempts = max(1, attempts)
        self._backoff = backoff
        self._cond = threading.Condition()
        self._outbox: dict[UUID, RunProgress] = {}
        self._inflight = False
        self._closed = False
        self._thread: threading.Thread | None = None

    def __call__(self, progress: RunProgress) -> None:
        """Ставить подію в чергу й одразу повертається; мережі тут немає."""
        with self._cond:
            if self._closed:
                return
            pending = self._outbox.get(progress.run_id)
            if pending is None or progress.seq >= pending.seq:
                self._outbox[progress.run_id] = progress
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="al-webhook", daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def flush(self, timeout: float | None = None) -> None:
        """Чекає, поки черга спорожніє й завершиться відправка в польоті."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while self._outbox or self._inflight:
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return
                self._cond.wait(left)

    def close(self) -> None:
        """Зупиняє потік відправки; незаслані події відкидаються."""
        with self._cond:
            self._closed = True
            self._outbox.clear()
            self._cond.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        self._client.close()

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._outbox and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                run_id = next(iter(self._outbox))
                progress = self._outbox.pop(run_id)
                self._inflight = True
            try:
                self._send(progress)
            except Exception:  # noqa: BLE001 — потік не має падати
                log.warning("вебхук прогресу: непередбачена помилка", exc_info=True)
            finally:
                with self._cond:
                    self._inflight = False
                    self._cond.notify_all()

    def _send(self, progress: RunProgress) -> None:
        body = progress.model_dump_json().encode()
        reason = ""
        for attempt in range(1, self._attempts + 1):
            ts = int(time.time())
            headers = {
                "Content-Type": "application/json",
                "X-AL-Timestamp": str(ts),
                "X-AL-Signature": sign(body, ts, self._secret),
            }
            try:
                resp = self._client.post(self._url, content=body, headers=headers)
                if resp.status_code < 500:
                    if resp.status_code >= 400:
                        log.warning(
                            "вебхук прогресу відхилено: статус %s (run %s)",
                            resp.status_code,
                            progress.run_id,
                        )
                    return
                reason = f"статус {resp.status_code}"
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
            if attempt < self._attempts and self._backoff > 0:
                time.sleep(self._backoff * attempt)
        log.warning(
            "вебхук прогресу не доставлено після %d спроб (%s), run %s, seq %s",
            self._attempts,
            reason,
            progress.run_id,
            progress.seq,
        )


def webhook_sink_from_env() -> WebhookSink | None:
    """Збирає приймач з `AL_WEBHOOK_URL`/`AL_WEBHOOK_SECRET`; без URL — `None`."""
    url = os.environ.get("AL_WEBHOOK_URL")
    if not url:
        return None
    secret = os.environ.get("AL_WEBHOOK_SECRET")
    if not secret:
        raise RuntimeError(
            "Задано AL_WEBHOOK_URL, але не задано AL_WEBHOOK_SECRET: "
            "вебхук без підпису не надсилається."
        )
    return WebhookSink(url, secret)
