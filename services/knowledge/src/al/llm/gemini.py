"""Клієнти Google Gemini API (єдиний модуль, що імпортує google.genai).

Перевірена форма Gemini Decisions API (`google-genai` 3.6.1, `v1beta`):
- Ініціалізація: `genai.Client(api_key=..., http_options={"api_version": "v1beta"})`.
- Виклик: `client.decisions.create(model="gemini-decision-1", input=context, questions=...)`.
  - `noul` (yes/no): `{"type": "noul", "instructions": "..."}` -> `result.answers[k].noul` (0.01..0.99), `confidence`.
  - `choice`: `{"type": "choice", "instructions": "...", "criteria": {id: desc}}` (2..255 варіантів;
    API сортує ключі за UTF-8 перед оцінкою, тому використовуємо ключі `opt_000`..`opt_NNN` і `z_none`)
    -> `result.answers[k].choice`, `probabilities` (dict key -> float), `confidence`.
  - `score`: `{"type": "score", "instructions": "...", "criteria": [level_0, ...]}`
    -> `result.answers[k].score`, `probabilities`, `legend`, `confidence`.
  - Використання токенів: `result.usage.total_input_tokens` (int), `result.usage.total_output_tokens` (0).
- Ліміти Decisions API: контекст <= 256K токенів, <= 1000 запитань на запит, choice 2..255 варіантів.
- Batch API (`client.batches.create` / `client.batches.create_embeddings`):
  50% знижка на Standard-тариф (відповідь до 24 год), опитування через `client.batches.get`.
"""

from __future__ import annotations

import json
import os
import queue
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Literal, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

from al.llm.base import (
    BatchPendingError,
    CallMeta,
    Choice,
    ContextTooLarge,
    LlmError,
    ProbSource,
    RawClients,
    RawResult,
    Score,
    TooManyOptions,
    Usage,
    YesNo,
)
from al.parallel import pmap
from al.ratelimit import NoLimiter, TokenLimiter
from al.tokens import estimate_tokens

T = TypeVar("T", bound=BaseModel)

MAX_DECISION_CONTEXT_TOKENS = 256_000
MAX_DECISION_QUESTIONS = 1_000
MAX_CHOICE_OPTIONS = 255
NONE_OPTION_LABEL = "Жоден із наведених"
_MAX_INLINE_BYTES = 18 * 1024 * 1024
_EMBED_LIVE_BATCH_SIZE = 100
_TERMINAL_BATCH_STATES = {
    "JOB_STATE_SUCCEEDED",
    "JOB_STATE_FAILED",
    "JOB_STATE_CANCELLED",
    "JOB_STATE_EXPIRED",
}


def _estimate_tokens(text: str) -> int:
    return estimate_tokens(text)


_RETRIABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
TRANSIENT_ATTEMPTS = 3


def _is_retriable(exc: Exception) -> bool:
    """Тимчасова помилка: тайм-аут, обрив з'єднання/SSL або HTTP 408/429/5xx."""
    name = type(exc).__name__
    if "Timeout" in name or name in {"ConnectError", "RemoteProtocolError", "ReadError"}:
        return True
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return isinstance(status, int) and status in _RETRIABLE_STATUS


def _with_retry(fn: Any, *, attempts: int = TRANSIENT_ATTEMPTS, backoff_s: float = 0.5) -> Any:
    """Повторює `fn()` після тимчасових помилок з експоненційною паузою."""
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:
            if attempt == attempts or not _is_retriable(exc):
                raise
            time.sleep(backoff_s * 2 ** (attempt - 1))
    raise AssertionError("недосяжно")


# Моделі 2.5 не знають `thinking_level`, лише бюджет токенів; рівні з конфігу
# переводимо в бюджет, щоб зміна моделі рівня (light/soft/…) не ламала кроки.
_THINKING_BUDGET_2_5 = {"MINIMAL": 0, "LOW": 1024, "MEDIUM": 8192, "HIGH": 24576}


def _build_thinking_config(
    thinking: str | int | None, model: str = ""
) -> types.ThinkingConfig | None:
    if thinking is None:
        return None
    if isinstance(thinking, int):
        return types.ThinkingConfig(thinking_budget=thinking)
    level_str = str(thinking).strip().upper()
    if level_str not in _THINKING_BUDGET_2_5:
        return None
    if model.startswith("gemini-2.5"):
        return types.ThinkingConfig(thinking_budget=_THINKING_BUDGET_2_5[level_str])
    return types.ThinkingConfig(thinking_level=types.ThinkingLevel(level_str))


def _batch_state_name(job: Any) -> str:
    state = getattr(job, "state", None)
    if state is None:
        return "JOB_STATE_UNSPECIFIED"
    name = getattr(state, "name", None)
    return str(name) if name is not None else str(state)


def _upload_jsonl(client: Any, lines: list[dict[str, Any]], display_name: str) -> str:
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".jsonl", encoding="utf-8", delete=False
    ) as tmp:
        for obj in lines:
            tmp.write(json.dumps(obj, ensure_ascii=False) + "\n")
        tmp_path = Path(tmp.name)
    try:
        uploaded = client.files.upload(
            file=str(tmp_path),
            config=types.UploadFileConfig(display_name=display_name, mime_type="jsonl"),
        )
        return str(uploaded.name)
    finally:
        tmp_path.unlink(missing_ok=True)


def _wait_or_pending(client: Any, job: Any, *, wait: bool, poll_interval_s: float) -> Any:
    state_name = _batch_state_name(job)
    while state_name not in _TERMINAL_BATCH_STATES:
        if not wait:
            raise BatchPendingError(str(job.name), state_name)
        time.sleep(poll_interval_s)
        job = client.batches.get(name=job.name)
        state_name = _batch_state_name(job)

    if state_name != "JOB_STATE_SUCCEEDED":
        err = getattr(job, "error", None)
        raise LlmError(f"Batch-задача {job.name} завершилась зі станом {state_name}: {err}")
    return job


class GeminiGenerative:
    def __init__(
        self,
        client: Any,
        *,
        batch_client: Any | None = None,
        poll_interval_s: float = 15.0,
        limiter: TokenLimiter | None = None,
    ) -> None:
        self._client = client
        self._limiter: TokenLimiter = limiter or NoLimiter()
        # Batch API на Vertex приймає лише Cloud Storage, тож batch іде через Developer API.
        self._batch = batch_client or client
        self._poll_interval_s = poll_interval_s

    def generate(
        self,
        prompt: str,
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
    ) -> RawResult[T]:
        try:
            thinking_cfg = _build_thinking_config(thinking, model)
            cfg = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=schema,
                thinking_config=thinking_cfg,
            )
            estimated = _estimate_tokens(prompt)
            self._limiter.acquire(model, estimated)
            resp = _with_retry(
                lambda: self._client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=cfg,
                )
            )
            text = resp.text
            if not text:
                raise LlmError("Порожня відповідь від generate_content")
            um = getattr(resp, "usage_metadata", None)
            in_tok = int(getattr(um, "prompt_token_count", 0) or 0)
            self._limiter.settle(model, estimated, in_tok)
            parsed = schema.model_validate_json(text)
            out_tok = int(getattr(um, "candidates_token_count", 0) or 0) + int(
                getattr(um, "thoughts_token_count", 0) or 0
            )
            return RawResult(value=parsed, usage=Usage(input_tokens=in_tok, output_tokens=out_tok))
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"Помилка Gemini generate_content ({meta.role}): {exc}") from exc

    def generate_batch(
        self,
        prompts: list[str],
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
        job_name: str | None = None,
        wait: bool = True,
    ) -> list[RawResult[T]]:
        if not prompts and job_name is None:
            return []
        try:
            if job_name is not None:
                job = self._batch.batches.get(name=job_name)
            else:
                thinking_cfg = _build_thinking_config(thinking, model)
                cfg = types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    thinking_config=thinking_cfg,
                )
                approx_bytes = sum(len(p.encode("utf-8")) for p in prompts)
                display = f"al-{meta.step}-{meta.role}"
                if approx_bytes > _MAX_INLINE_BYTES:
                    cfg_dict: dict[str, Any] = {
                        "response_mime_type": "application/json",
                        "response_schema": schema.model_json_schema(),
                    }
                    if thinking_cfg is not None:
                        cfg_dict["thinking_config"] = thinking_cfg.model_dump(exclude_none=True)
                    jsonl_lines = [
                        {
                            "key": f"req_{i}",
                            "request": {
                                "contents": [{"parts": [{"text": p}], "role": "user"}],
                                "generation_config": cfg_dict,
                            },
                        }
                        for i, p in enumerate(prompts)
                    ]
                    src: Any = _upload_jsonl(self._batch, jsonl_lines, display)
                else:
                    src = [
                        types.InlinedRequest(
                            contents=p,
                            config=cfg,
                            metadata={"key": f"req_{i}"},
                        )
                        for i, p in enumerate(prompts)
                    ]
                job = self._batch.batches.create(
                    model=model,
                    src=src,
                    config={"display_name": display},
                )

            job = _wait_or_pending(
                self._batch,
                job,
                wait=wait,
                poll_interval_s=self._poll_interval_s,
            )
            return self._extract_batch_results(job, schema, len(prompts))
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"Помилка Gemini batches.create ({meta.role}): {exc}") from exc

    def _extract_batch_results(
        self, job: Any, schema: type[T], expected_count: int
    ) -> list[RawResult[T]]:
        dest = getattr(job, "dest", None)
        if dest is None:
            raise LlmError(f"Batch-задача {job.name} не повернула dest")

        inlined = getattr(dest, "inlined_responses", None)
        if inlined is not None:
            results: list[RawResult[T]] = []
            for item in inlined:
                err = getattr(item, "error", None)
                if err is not None:
                    raise LlmError(f"Помилка елемента batch: {err}")
                resp = getattr(item, "response", None)
                if resp is None or not getattr(resp, "text", None):
                    raise LlmError("Порожня відповідь елемента batch")
                parsed = schema.model_validate_json(resp.text)
                um = getattr(resp, "usage_metadata", None)
                in_tok = int(getattr(um, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(um, "candidates_token_count", 0) or 0) + int(
                    getattr(um, "thoughts_token_count", 0) or 0
                )
                results.append(
                    RawResult(value=parsed, usage=Usage(input_tokens=in_tok, output_tokens=out_tok))
                )
            return results

        file_name = getattr(dest, "file_name", None)
        if file_name:
            raw_bytes = self._batch.files.download(file=file_name)
            text_data = (
                raw_bytes.decode("utf-8") if isinstance(raw_bytes, bytes) else str(raw_bytes)
            )
            by_key: dict[str, RawResult[T]] = {}
            ordered: list[RawResult[T]] = []
            for line in text_data.splitlines():
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    raise LlmError(f"Помилка елемента batch-файлу: {obj['error']}")
                resp = obj["response"]
                candidates = resp.get("candidates") or []
                parts = candidates[0]["content"]["parts"] if candidates else []
                json_text = "".join(part.get("text", "") for part in parts)
                parsed = schema.model_validate_json(json_text)
                um = resp.get("usageMetadata") or {}
                in_tok = int(um.get("promptTokenCount", 0) or 0)
                out_tok = int(um.get("candidatesTokenCount", 0) or 0) + int(
                    um.get("thoughtsTokenCount", 0) or 0
                )
                rr = RawResult(
                    value=parsed, usage=Usage(input_tokens=in_tok, output_tokens=out_tok)
                )
                key = obj.get("key")
                if key:
                    by_key[str(key)] = rr
                ordered.append(rr)
            if by_key and len(by_key) == expected_count:
                return [by_key[f"req_{i}"] for i in range(expected_count)]
            return ordered

        raise LlmError(f"Batch-задача {job.name} не містить результатів")


# Decision-запит зазвичай триває 0.3–2 с. Довгі паузи (40–60 с без жодної відповіді)
# виявилися чергою на сервері після вичерпання ліміту TPM (Tier 1: 1 млн токенів
# за хвилину для gemini-decision-1; експеримент 05), а не зависанням окремих запитів.
# Дубль або ранній повтор лише додають токени в ту саму чергу, тому за замовчуванням
# дублів немає (`hedge_s=None`), а дедлайн довгий — лише на випадок справжнього
# зависання з'єднання: параметр `timeout` SDK запит не обриває.
# Запити йдуть у daemon-потоках; семафор обмежує кількість запитів у польоті на всі
# гілки конвеєра разом.
DECISION_HEDGE_S: float | None = None
DECISION_TIMEOUT_S = 90.0
DECISION_ATTEMPTS = 2


# Службові токени Decisions API (заміряно 2026-11-27 на коротких контекстах):
# ≈50 на запит, ≈40 на питання понад його текст; варіанти choice і рівні score
# рахуються в кожному питанні окремо. Оцінка лише для обмежувача TPM — реальні
# токени з відповіді виправляють відро після виклику.
_DECISION_REQUEST_OVERHEAD = 50
_DECISION_QUESTION_OVERHEAD = 40


def estimate_decision_tokens(context: Any, questions: dict[str, Any]) -> int:
    total = _DECISION_REQUEST_OVERHEAD + _estimate_tokens(str(context or ""))
    for spec in questions.values():
        total += _DECISION_QUESTION_OVERHEAD + _estimate_tokens(str(spec.get("instructions", "")))
        criteria = spec.get("criteria")
        if criteria:
            items = criteria.values() if isinstance(criteria, dict) else criteria
            total += sum(_estimate_tokens(str(c)) for c in items)
    return total


class DecisionTimeout(LlmError):
    """Decision-запит не повернувся до дедлайну."""


def _call_hedged(fn: Any, *, hedge_s: float | None, timeout_s: float) -> Any:
    """Виконує `fn()` у daemon-потоці; після `hedge_s` запускає дубль, повертає першу відповідь.

    Помилка одного з двох запитів не зупиняє очікування іншого. Якщо до `timeout_s`
    немає жодної успішної відповіді — остання помилка або `DecisionTimeout`.
    """
    results: queue.SimpleQueue[tuple[bool, Any]] = queue.SimpleQueue()

    def _run() -> None:
        try:
            results.put((True, fn()))
        except BaseException as exc:  # noqa: BLE001 — передаємо в потік виклику
            results.put((False, exc))

    deadline = time.monotonic() + timeout_s
    threading.Thread(target=_run, daemon=True).start()
    launched, received = 1, 0
    last_error: BaseException | None = None
    while True:
        now = time.monotonic()
        wait_until = deadline
        if hedge_s is not None and launched == 1:
            wait_until = min(deadline, deadline - timeout_s + hedge_s)
        try:
            ok, value = results.get(timeout=max(0.0, wait_until - now))
        except queue.Empty:
            if time.monotonic() >= deadline:
                if last_error is not None:
                    raise last_error from None
                raise DecisionTimeout(
                    f"decisions.create не відповів за {timeout_s:.0f} с"
                ) from None
            threading.Thread(target=_run, daemon=True).start()  # дубль
            launched = 2
            continue
        received += 1
        if ok:
            return value
        last_error = value
        if received >= launched:  # усі запущені запити завершилися помилкою
            raise value


SCORE_RUBRIC = [
    "0 — зовсім не тренує / не стосується",
    "1 — слабко",
    "2 — помірно",
    "3 — сильно",
    "4 — повністю тренує",
]


class GeminiDecision:
    def __init__(
        self,
        client: Any,
        *,
        max_inflight: int = 32,
        hedge_s: float | None = DECISION_HEDGE_S,
        timeout_s: float = DECISION_TIMEOUT_S,
        attempts: int = DECISION_ATTEMPTS,
        backoff_s: float = 0.5,
        limiter: TokenLimiter | None = None,
    ) -> None:
        self._client = client
        self._limiter: TokenLimiter = limiter or NoLimiter()
        self._slots = threading.BoundedSemaphore(max(1, max_inflight))
        self._hedge_s = hedge_s
        self._timeout_s = timeout_s
        self._attempts = max(1, attempts)
        self._backoff_s = backoff_s

    def _create(self, **kwargs: Any) -> Any:
        """decisions.create з дублем, дедлайном, повтором і спільним лімітом паралельності."""
        model = str(kwargs.get("model", ""))
        estimated = estimate_decision_tokens(kwargs.get("input", ""), kwargs.get("questions", {}))
        for attempt in range(1, self._attempts + 1):
            try:
                # Кожна спроба доходить до сервера й рахується в TPM — тож і в обмежувачі.
                self._limiter.acquire(model, estimated)
                with self._slots:
                    resp = _call_hedged(
                        lambda: self._client.decisions.create(**kwargs),
                        hedge_s=self._hedge_s,
                        timeout_s=self._timeout_s,
                    )
                usage = getattr(resp, "usage", None)
                actual = int(getattr(usage, "total_input_tokens", 0) or 0)
                self._limiter.settle(model, estimated, actual)
                return resp
            except Exception as exc:
                if attempt == self._attempts or not _is_retriable(exc):
                    raise
                time.sleep(self._backoff_s * 2 ** (attempt - 1))
        raise AssertionError("недосяжно")

    @staticmethod
    def _check_context(context: str) -> None:
        if _estimate_tokens(context) > MAX_DECISION_CONTEXT_TOKENS:
            raise ContextTooLarge(f"Контекст перевищує ліміт {MAX_DECISION_CONTEXT_TOKENS} токенів")

    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[YesNo]]:
        if not questions:
            return RawResult(value=[], usage=Usage())
        self._check_context(context)

        results: list[YesNo] = []
        total_in = 0
        try:
            for start in range(0, len(questions), MAX_DECISION_QUESTIONS):
                batch = questions[start : start + MAX_DECISION_QUESTIONS]
                q_map = {f"q_{i}": {"type": "noul", "instructions": q} for i, q in enumerate(batch)}
                resp = self._create(
                    model=model,
                    input=context,
                    questions=q_map,
                )
                answers = resp.answers or {}
                for i in range(len(batch)):
                    ans = answers[f"q_{i}"]
                    p_yes = float(ans.noul)
                    results.append(YesNo(p_yes=p_yes, source=ProbSource.native))
                usage = getattr(resp, "usage", None)
                total_in += int(getattr(usage, "total_input_tokens", 0) or 0)
            return RawResult(value=results, usage=Usage(input_tokens=total_in, output_tokens=0))
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"Помилка Gemini decisions yes_no ({meta.role}): {exc}") from exc

    def choice(
        self,
        context: str,
        question: str,
        options: list[str],
        *,
        model: str,
        meta: CallMeta,
        allow_none: bool = True,
    ) -> RawResult[Choice]:
        total_opts = len(options) + (1 if allow_none else 0)
        if total_opts > MAX_CHOICE_OPTIONS:
            raise TooManyOptions(
                f"Кількість варіантів ({total_opts}) перевищує ліміт {MAX_CHOICE_OPTIONS}"
            )
        if total_opts < 2:
            raise LlmError("Decisions API choice вимагає щонайменше 2 варіанти")
        self._check_context(context)

        criteria: dict[str, str] = {f"opt_{i:03d}": opt for i, opt in enumerate(options)}
        if allow_none:
            criteria["z_none"] = NONE_OPTION_LABEL

        try:
            resp = self._create(
                model=model,
                input=context,
                questions={
                    "q_0": {
                        "type": "choice",
                        "instructions": question,
                        "criteria": criteria,
                    }
                },
            )
            ans = (resp.answers or {})["q_0"]
            probs_map = ans.probabilities or {}
            probs = [float(probs_map.get(f"opt_{i:03d}", 0.0)) for i in range(len(options))]
            chosen_key = ans.choice
            if allow_none and chosen_key == "z_none":
                idx: int | None = None
            elif chosen_key is not None and chosen_key.startswith("opt_"):
                idx = int(chosen_key.removeprefix("opt_"))
            else:
                idx = None
            usage = getattr(resp, "usage", None)
            in_tok = int(getattr(usage, "total_input_tokens", 0) or 0)
            return RawResult(
                value=Choice(index=idx, probs=probs, source=ProbSource.native),
                usage=Usage(input_tokens=in_tok, output_tokens=0),
            )
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"Помилка Gemini decisions choice ({meta.role}): {exc}") from exc

    def score(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> RawResult[list[Score]]:
        if not questions:
            return RawResult(value=[], usage=Usage())
        self._check_context(context)

        rubric = SCORE_RUBRIC
        results: list[Score] = []
        total_in = 0
        try:
            for start in range(0, len(questions), MAX_DECISION_QUESTIONS):
                batch = questions[start : start + MAX_DECISION_QUESTIONS]
                q_map = {
                    f"q_{i}": {
                        "type": "score",
                        "instructions": q,
                        "criteria": rubric,
                    }
                    for i, q in enumerate(batch)
                }
                resp = self._create(
                    model=model,
                    input=context,
                    questions=q_map,
                )
                answers = resp.answers or {}
                for i in range(len(batch)):
                    ans = answers[f"q_{i}"]
                    normalized = min(1.0, max(0.0, float(ans.score) / (len(rubric) - 1)))
                    results.append(Score(value=normalized, source=ProbSource.native))
                usage = getattr(resp, "usage", None)
                total_in += int(getattr(usage, "total_input_tokens", 0) or 0)
            return RawResult(value=results, usage=Usage(input_tokens=total_in, output_tokens=0))
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"Помилка Gemini decisions score ({meta.role}): {exc}") from exc


def _embed_tokens(resp: Any) -> int:
    """Реальні токени ембедингу: Developer API дає `usage_metadata`, Vertex — `statistics` на вектор."""
    um = getattr(resp, "usage_metadata", None)
    real = int(getattr(um, "prompt_token_count", 0) or 0)
    if real:
        return real
    return sum(
        int(getattr(getattr(e, "statistics", None), "token_count", 0) or 0)
        for e in (resp.embeddings or [])
    )


class GeminiEmbedding:
    def __init__(
        self,
        client: Any,
        concurrency: int = 8,
        *,
        batch_client: Any | None = None,
        poll_interval_s: float = 15.0,
        limiter: TokenLimiter | None = None,
    ) -> None:
        self._client = client
        self._limiter: TokenLimiter = limiter or NoLimiter()
        self._batch = batch_client or client
        self._concurrency = concurrency
        self._poll_interval_s = poll_interval_s

    @staticmethod
    def _format_texts(
        texts: list[str], task: Literal["document", "query"], model: str
    ) -> list[str]:
        if model.startswith("gemini-embedding-2"):
            return [
                f"title: none | text: {text}"
                if task == "document"
                else f"task: search result | query: {text}"
                for text in texts
            ]
        return list(texts)

    def embed(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
    ) -> RawResult[list[list[float]]]:
        if not texts:
            return RawResult(value=[], usage=Usage())
        task_type = "RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY"
        vectors: list[list[float]] = []
        total_in = 0
        try:
            # gemini-embedding-2 при списку str об'єднує частини в один вектор,
            # але при list[types.Content] виконує batchEmbedContents і повертає окремі вектори.
            if model.startswith("gemini-embedding-2"):
                formatted_texts = self._format_texts(texts, task, model)
                chunks = [
                    formatted_texts[start : start + _EMBED_LIVE_BATCH_SIZE]
                    for start in range(0, len(formatted_texts), _EMBED_LIVE_BATCH_SIZE)
                ]

                def _embed_chunk(chunk: list[str]) -> tuple[list[list[float]], int]:
                    contents = [
                        types.Content(parts=[types.Part.from_text(text=text)]) for text in chunk
                    ]
                    estimated = sum(_estimate_tokens(t) for t in chunk)
                    self._limiter.acquire(model, estimated)
                    resp = self._client.models.embed_content(
                        model=model,
                        contents=contents,
                        config=types.EmbedContentConfig(output_dimensionality=dim),
                    )
                    vecs = [[float(x) for x in emb_obj.values] for emb_obj in resp.embeddings]
                    # Реальні токени з відповіді; оцінка — лише якщо API їх не повернув.
                    real = _embed_tokens(resp)
                    self._limiter.settle(model, estimated, real)
                    return vecs, real or estimated

                chunk_results = pmap(_embed_chunk, chunks, self._concurrency)
                for group, _tok in chunk_results:
                    vectors.extend(group)
                if len(vectors) != len(formatted_texts):
                    raise LlmError(
                        f"Очікувано {len(formatted_texts)} ембедингів, отримано {len(vectors)}"
                    )
                total_in = sum(tok for _group, tok in chunk_results)
            else:
                resp = self._client.models.embed_content(
                    model=model,
                    contents=texts,
                    config=types.EmbedContentConfig(
                        task_type=task_type,
                        output_dimensionality=dim,
                    ),
                )
                for emb_obj in resp.embeddings:
                    vectors.append([float(x) for x in emb_obj.values])
                total_in = _embed_tokens(resp) or sum(_estimate_tokens(t) for t in texts)
            return RawResult(value=vectors, usage=Usage(input_tokens=total_in, output_tokens=0))
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(f"Помилка Gemini embed_content ({meta.role}): {exc}") from exc

    def embed_batch(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
        job_name: str | None = None,
        wait: bool = True,
    ) -> list[RawResult[list[float]]]:
        if not texts and job_name is None:
            return []
        formatted_texts = self._format_texts(texts, task, model)
        task_type = "RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY"
        try:
            if job_name is not None:
                job = self._batch.batches.get(name=job_name)
            else:
                display = f"al-{meta.step}-{meta.role}"
                approx_bytes = sum(len(t.encode("utf-8")) for t in formatted_texts)
                if approx_bytes > _MAX_INLINE_BYTES:
                    jsonl_lines = [
                        {
                            "key": f"req_{i}",
                            "request": {
                                "content": {"parts": [{"text": t}]},
                                "outputDimensionality": dim,
                                **(
                                    {}
                                    if model.startswith("gemini-embedding-2")
                                    else {"taskType": task_type}
                                ),
                            },
                        }
                        for i, t in enumerate(formatted_texts)
                    ]
                    uploaded_name = _upload_jsonl(self._batch, jsonl_lines, display)
                    src: dict[str, Any] = {"file_name": uploaded_name}
                else:
                    cfg = (
                        types.EmbedContentConfig(output_dimensionality=dim)
                        if model.startswith("gemini-embedding-2")
                        else types.EmbedContentConfig(
                            task_type=task_type, output_dimensionality=dim
                        )
                    )
                    src = {
                        "inlined_requests": types.EmbedContentBatch(
                            contents=formatted_texts,
                            config=cfg,
                        )
                    }
                job = self._batch.batches.create_embeddings(
                    model=model,
                    src=src,
                    config={"display_name": display},
                )

            job = _wait_or_pending(
                self._batch,
                job,
                wait=wait,
                poll_interval_s=self._poll_interval_s,
            )
            return self._extract_embed_results(job, formatted_texts)
        except LlmError:
            raise
        except Exception as exc:
            raise LlmError(
                f"Помилка Gemini batches.create_embeddings ({meta.role}): {exc}"
            ) from exc

    def _extract_embed_results(
        self, job: Any, formatted_texts: list[str]
    ) -> list[RawResult[list[float]]]:
        dest = getattr(job, "dest", None)
        if dest is None:
            raise LlmError(f"Batch-задача ембедингів {job.name} не повернула dest")

        inlined = getattr(dest, "inlined_embed_content_responses", None)
        if inlined is not None:
            results: list[RawResult[list[float]]] = []
            for idx, item in enumerate(inlined):
                err = getattr(item, "error", None)
                if err is not None:
                    raise LlmError(f"Помилка елемента batch-ембедингу: {err}")
                resp = getattr(item, "response", None)
                emb = getattr(resp, "embedding", None) if resp is not None else None
                if emb is None or getattr(emb, "values", None) is None:
                    raise LlmError("Порожній вектор у відповіді batch-ембедингу")
                vec = [float(x) for x in emb.values]
                fallback_tok = (
                    _estimate_tokens(formatted_texts[idx]) if idx < len(formatted_texts) else 0
                )
                tok = int(getattr(resp, "token_count", 0) or fallback_tok)
                results.append(RawResult(value=vec, usage=Usage(input_tokens=tok, output_tokens=0)))
            return results

        file_name = getattr(dest, "file_name", None)
        if file_name:
            raw_bytes = self._batch.files.download(file=file_name)
            text_data = (
                raw_bytes.decode("utf-8") if isinstance(raw_bytes, bytes) else str(raw_bytes)
            )
            by_key: dict[str, RawResult[list[float]]] = {}
            ordered: list[RawResult[list[float]]] = []
            for idx, line in enumerate(text_data.splitlines()):
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("error"):
                    raise LlmError(f"Помилка елемента batch-ембедингу: {obj['error']}")
                resp = obj["response"]
                vec = [float(x) for x in resp["embedding"]["values"]]
                fallback_tok = (
                    _estimate_tokens(formatted_texts[idx]) if idx < len(formatted_texts) else 0
                )
                tok = int(resp.get("tokenCount", 0) or fallback_tok)
                rr = RawResult(value=vec, usage=Usage(input_tokens=tok, output_tokens=0))
                key = obj.get("key")
                if key:
                    by_key[str(key)] = rr
                ordered.append(rr)
            if by_key and len(by_key) == len(formatted_texts):
                return [by_key[f"req_{i}"] for i in range(len(formatted_texts))]
            return ordered

        raise LlmError(f"Batch-задача ембедингів {job.name} не містить результатів")


class GeminiRaw:
    """Фабрика сирих клієнтів Google Gemini API."""

    @staticmethod
    def from_env(
        api_key: str | None = None,
        concurrency: int = 8,
        limiter: TokenLimiter | None = None,
    ) -> RawClients:
        load_dotenv()
        resolved_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not resolved_key:
            raise LlmError("Не задано GEMINI_API_KEY в оточенні або .env")
        client = genai.Client(
            api_key=resolved_key,
            http_options={"api_version": "v1beta"},
        )
        # Гібрид: Decisions API є лише в Developer API (AI Studio); live-генерація
        # й ембединги — через Vertex AI: за ключем AL_VERTEX_API_KEY або за проєктом
        # AL_VERTEX_PROJECT (вхід — ADC). Нічого не задано — усе через AI Studio.
        vertex_key = os.environ.get("AL_VERTEX_API_KEY")
        vertex_project = os.environ.get("AL_VERTEX_PROJECT")
        live = client
        live_emb = client
        if vertex_key:
            # Express-режим (ключ) не обслуговує gemini-embedding-2 (404, а з регіоном —
            # «API keys are not supported»), тож ембединги з ключем — через AI Studio.
            live = genai.Client(vertexai=True, api_key=vertex_key)
        elif vertex_project:
            live = live_emb = genai.Client(
                vertexai=True,
                project=vertex_project,
                location=os.environ.get("AL_VERTEX_LOCATION", "global"),
            )
        return RawClients(
            gen=GeminiGenerative(live, batch_client=client, limiter=limiter),
            dec=GeminiDecision(client, max_inflight=concurrency, limiter=limiter),
            emb=GeminiEmbedding(
                live_emb, concurrency=concurrency, batch_client=client, limiter=limiter
            ),
        )
