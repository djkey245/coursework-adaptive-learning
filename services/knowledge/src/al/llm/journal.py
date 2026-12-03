"""Журнал викликів моделей і кеш за хешем входу (Standard та Batch API)."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from al.config import Price
from al.db.models import LlmCall
from al.llm.base import (
    BatchPendingError,
    CallMeta,
    Choice,
    Clients,
    RawClients,
    RawResult,
    Score,
    TooManyOptions,
    Usage,
    YesNo,
)

T = TypeVar("T", bound=BaseModel)

MAX_CHOICE_OPTIONS = 255
# Безпечні бюджети символів на один Batch API запит (нижче лімітів токенів Tier 1).
_MAX_EMBED_BATCH_CHARS = 350_000
_MAX_GEN_BATCH_CHARS = 2_000_000


def _split_by_chars(
    indices: list[int],
    items: list[Any],
    max_chars: int | None,
) -> list[tuple[list[int], list[Any]]]:
    """Ділить елементи на послідовні підбатчі за сумарною довжиною тексту."""
    if max_chars is None or len(items) <= 1:
        return [(indices, items)]
    chunks: list[tuple[list[int], list[Any]]] = []
    cur_idx: list[int] = []
    cur_items: list[Any] = []
    cur_chars = 0
    for idx, item in zip(indices, items, strict=True):
        size = len(str(item))
        if cur_items and cur_chars + size > max_chars:
            chunks.append((cur_idx, cur_items))
            cur_idx = []
            cur_items = []
            cur_chars = 0
        cur_idx.append(idx)
        cur_items.append(item)
        cur_chars += size
    if cur_items:
        chunks.append((cur_idx, cur_items))
    return chunks


def _canonical_hash(
    kind: str,
    model: str,
    prompt_ref: str | None,
    payload: Any,
    schema_name: str | None = None,
    dim: int | None = None,
) -> str:
    data = {
        "kind": kind,
        "model": model,
        "prompt": prompt_ref,
        "payload": payload,
        "schema": schema_name,
        "dim": dim,
    }
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _calc_cost(model: str, usage: Usage, prices: dict[str, Price], *, batch: bool = False) -> float:
    price = prices.get(model)
    if price is None:
        return 0.0
    in_price = price.effective_input(batch=batch)
    out_price = price.effective_output(batch=batch)
    return usage.input_tokens / 1_000_000 * in_price + (usage.output_tokens / 1_000_000 * out_price)


class _JournalSupport:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        run_id: UUID | None,
        prices: dict[str, Price],
        cache: bool,
        cache_namespace: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._run_id = run_id
        self._prices = prices
        self._cache = cache
        self._namespace = cache_namespace

    def _stored_model(self, model: str) -> str:
        """Назва моделі в журналі: з простором імен (напр. `dry-run:`), щоб фейкові
        відповіді не потрапляли в кеш справжніх викликів і навпаки."""
        return f"{self._namespace}:{model}" if self._namespace else model

    def lookup_cache(
        self, kind: str, model: str, prompt_ref: str | None, input_hash: str
    ) -> Any | None:
        if not self._cache:
            return None
        with self._session_factory() as session:
            stmt = (
                select(LlmCall.response)
                .where(
                    LlmCall.kind == kind,
                    LlmCall.model == self._stored_model(model),
                    LlmCall.prompt == prompt_ref,
                    LlmCall.input_hash == input_hash,
                    LlmCall.error.is_(None),
                    LlmCall.response.is_not(None),
                )
                .order_by(LlmCall.created_at.desc())
                .limit(1)
            )
            return session.execute(stmt).scalar_one_or_none()

    def logged_in_run(
        self, kind: str, model: str, prompt_ref: str | None, input_hashes: list[str]
    ) -> set[str]:
        """Хеші входів, для яких цей запуск уже має успішний рядок журналу.

        Воркер відновлює batch-крок повторним запуском (`wait_batch=False`): готова
        фаза кроку щоразу дає cache-hit. Писати їх знову означало б дублювати рядки
        журналу при кожному опитуванні батчу (у прогоні `ecee4b04` — 178 зайвих).
        """
        if self._run_id is None or not input_hashes:
            return set()
        with self._session_factory() as session:
            rows = session.execute(
                select(LlmCall.input_hash).where(
                    LlmCall.run_id == self._run_id,
                    LlmCall.kind == kind,
                    LlmCall.model == self._stored_model(model),
                    LlmCall.prompt == prompt_ref,
                    LlmCall.input_hash.in_(input_hashes),
                    LlmCall.error.is_(None),
                )
            ).scalars()
            return set(rows)

    def write_row(
        self,
        *,
        meta: CallMeta,
        kind: str,
        model: str,
        input_hash: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        cached: bool,
        response: Any,
        error: str | None,
    ) -> None:
        stored_model = self._stored_model(model)
        if stored_model.startswith("dry-run:"):
            cost_usd = 0.0  # фейкові відповіді нічого не коштують
        with self._session_factory() as session:
            session.add(
                LlmCall(
                    run_id=self._run_id,
                    step=meta.step,
                    role=meta.role,
                    kind=kind,
                    model=stored_model,
                    prompt=meta.prompt,
                    input_hash=input_hash,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost_usd,
                    latency_ms=latency_ms,
                    cached=cached,
                    response=response,
                    error=error,
                )
            )
            session.commit()

    def execute(
        self,
        *,
        kind: str,
        model: str,
        meta: CallMeta,
        input_hash: str,
        call: Callable[[], RawResult[Any]],
        serialize: Callable[[Any], Any],
        deserialize: Callable[[Any], Any],
    ) -> Any:
        cached_payload = self.lookup_cache(kind, model, meta.prompt, input_hash)
        if cached_payload is not None:
            self.write_row(
                meta=meta,
                kind=kind,
                model=model,
                input_hash=input_hash,
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                latency_ms=0,
                cached=True,
                response=cached_payload,
                error=None,
            )
            return deserialize(cached_payload)

        t0 = time.perf_counter()
        try:
            raw_res = call()
            latency_ms = int((time.perf_counter() - t0) * 1000)
            payload = serialize(raw_res.value)
            cost = _calc_cost(model, raw_res.usage, self._prices)
            self.write_row(
                meta=meta,
                kind=kind,
                model=model,
                input_hash=input_hash,
                input_tokens=raw_res.usage.input_tokens,
                output_tokens=raw_res.usage.output_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                cached=False,
                response=payload,
                error=None,
            )
            return raw_res.value
        except BatchPendingError:
            raise
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            self.write_row(
                meta=meta,
                kind=kind,
                model=model,
                input_hash=input_hash,
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                latency_ms=latency_ms,
                cached=False,
                response=None,
                error=str(exc),
            )
            raise

    def execute_batch(
        self,
        *,
        kind: str,
        model: str,
        meta: CallMeta,
        items_and_hashes: list[tuple[Any, str]],
        batch_call: Callable[[list[Any], str | None], list[RawResult[Any]]],
        serialize: Callable[[Any], Any],
        deserialize: Callable[[Any], Any],
        max_batch_chars: int | None = None,
        job_name: str | None = None,
    ) -> list[Any]:
        if not items_and_hashes:
            return []

        results: list[Any] = [None] * len(items_and_hashes)
        miss_indices: list[int] = []
        miss_items: list[Any] = []
        hit_payloads: list[tuple[int, str, Any]] = []

        for idx, (item, input_hash) in enumerate(items_and_hashes):
            cached_payload = self.lookup_cache(kind, model, meta.prompt, input_hash)
            if cached_payload is not None:
                results[idx] = deserialize(cached_payload)
                hit_payloads.append((idx, input_hash, cached_payload))
            else:
                miss_indices.append(idx)
                miss_items.append(item)

        if miss_items:
            slices = _split_by_chars(miss_indices, miss_items, max_batch_chars)
            for slice_idx, (chunk_indices, chunk_items) in enumerate(slices):
                cur_job = job_name if slice_idx == 0 else None
                t0 = time.perf_counter()
                try:
                    raw_results = batch_call(chunk_items, cur_job)
                except BatchPendingError:
                    # Асинхронне очікування — не фіксуємо як помилку і не пишемо часткові cache-hit рядки.
                    raise
                except Exception as exc:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    self.write_row(
                        meta=meta,
                        kind=kind,
                        model=model,
                        input_hash=items_and_hashes[chunk_indices[0]][1],
                        input_tokens=0,
                        output_tokens=0,
                        cost_usd=0.0,
                        latency_ms=latency_ms,
                        cached=False,
                        response=None,
                        error=str(exc),
                    )
                    raise

                latency_ms = int((time.perf_counter() - t0) * 1000)
                for orig_idx, raw_res in zip(chunk_indices, raw_results, strict=True):
                    input_hash = items_and_hashes[orig_idx][1]
                    payload = serialize(raw_res.value)
                    cost = _calc_cost(model, raw_res.usage, self._prices, batch=True)
                    self.write_row(
                        meta=meta,
                        kind=kind,
                        model=model,
                        input_hash=input_hash,
                        input_tokens=raw_res.usage.input_tokens,
                        output_tokens=raw_res.usage.output_tokens,
                        cost_usd=cost,
                        latency_ms=latency_ms // max(1, len(chunk_indices)),
                        cached=False,
                        response=payload,
                        error=None,
                    )
                    results[orig_idx] = raw_res.value

        already = self.logged_in_run(kind, model, meta.prompt, [h for _i, h, _p in hit_payloads])
        for _idx, input_hash, cached_payload in hit_payloads:
            if input_hash in already:
                continue
            self.write_row(
                meta=meta,
                kind=kind,
                model=model,
                input_hash=input_hash,
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                latency_ms=0,
                cached=True,
                response=cached_payload,
                error=None,
            )

        return results


class _JournaledGenerative:
    def __init__(self, raw: Any, support: _JournalSupport) -> None:
        self._raw = raw
        self._support = support

    def generate(
        self,
        prompt: str,
        schema: type[T],
        *,
        model: str,
        meta: CallMeta,
        thinking: str | int | None = None,
    ) -> T:
        input_hash = _canonical_hash(
            "generate",
            model,
            meta.prompt,
            {"prompt": prompt, "thinking": thinking},
            schema_name=schema.__name__,
        )
        return self._support.execute(
            kind="generate",
            model=model,
            meta=meta,
            input_hash=input_hash,
            call=lambda: self._raw.generate(
                prompt, schema, model=model, meta=meta, thinking=thinking
            ),
            serialize=lambda val: val.model_dump(mode="json"),
            deserialize=lambda data: schema.model_validate(data),
        )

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
    ) -> list[T]:
        items_and_hashes = [
            (
                p,
                _canonical_hash(
                    "generate",
                    model,
                    meta.prompt,
                    {"prompt": p, "thinking": thinking},
                    schema_name=schema.__name__,
                ),
            )
            for p in prompts
        ]
        return self._support.execute_batch(
            kind="generate",
            model=model,
            meta=meta,
            items_and_hashes=items_and_hashes,
            batch_call=lambda miss_prompts, cur_job: self._raw.generate_batch(
                miss_prompts,
                schema,
                model=model,
                meta=meta,
                thinking=thinking,
                job_name=cur_job,
                wait=wait,
            ),
            serialize=lambda val: val.model_dump(mode="json"),
            deserialize=lambda data: schema.model_validate(data),
            max_batch_chars=_MAX_GEN_BATCH_CHARS,
            job_name=job_name,
        )


class _JournaledDecision:
    def __init__(self, raw: Any, support: _JournalSupport) -> None:
        self._raw = raw
        self._support = support

    def yes_no(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> list[YesNo]:
        if not questions:
            return []
        input_hash = _canonical_hash(
            "decision",
            model,
            meta.prompt,
            {"op": "yes_no", "context": context, "questions": questions},
        )
        return self._support.execute(
            kind="decision",
            model=model,
            meta=meta,
            input_hash=input_hash,
            call=lambda: self._raw.yes_no(context, questions, model=model, meta=meta),
            serialize=lambda vals: [v.model_dump(mode="json") for v in vals],
            deserialize=lambda data: [YesNo.model_validate(item) for item in data],
        )

    def choice(
        self,
        context: str,
        question: str,
        options: list[str],
        *,
        model: str,
        meta: CallMeta,
        allow_none: bool = True,
    ) -> Choice:
        total_options = len(options) + (1 if allow_none else 0)
        if total_options > MAX_CHOICE_OPTIONS:
            raise TooManyOptions(
                f"Кількість варіантів ({total_options}) перевищує ліміт {MAX_CHOICE_OPTIONS}"
            )
        input_hash = _canonical_hash(
            "decision",
            model,
            meta.prompt,
            {
                "op": "choice",
                "context": context,
                "question": question,
                "options": options,
                "allow_none": allow_none,
            },
        )
        return self._support.execute(
            kind="decision",
            model=model,
            meta=meta,
            input_hash=input_hash,
            call=lambda: self._raw.choice(
                context,
                question,
                options,
                model=model,
                meta=meta,
                allow_none=allow_none,
            ),
            serialize=lambda val: val.model_dump(mode="json"),
            deserialize=lambda data: Choice.model_validate(data),
        )

    def score(
        self,
        context: str,
        questions: list[str],
        *,
        model: str,
        meta: CallMeta,
    ) -> list[Score]:
        if not questions:
            return []
        input_hash = _canonical_hash(
            "decision",
            model,
            meta.prompt,
            {"op": "score", "context": context, "questions": questions},
        )
        return self._support.execute(
            kind="decision",
            model=model,
            meta=meta,
            input_hash=input_hash,
            call=lambda: self._raw.score(context, questions, model=model, meta=meta),
            serialize=lambda vals: [v.model_dump(mode="json") for v in vals],
            deserialize=lambda data: [Score.model_validate(item) for item in data],
        )


class _JournaledEmbedding:
    def __init__(self, raw: Any, support: _JournalSupport) -> None:
        self._raw = raw
        self._support = support

    def embed(
        self,
        texts: list[str],
        *,
        task: Literal["document", "query"],
        model: str,
        meta: CallMeta,
        dim: int = 1536,
    ) -> list[list[float]]:
        if not texts:
            return []
        input_hash = _canonical_hash(
            "embed",
            model,
            meta.prompt,
            {"task": task, "texts": texts},
            dim=dim,
        )
        return self._support.execute(
            kind="embed",
            model=model,
            meta=meta,
            input_hash=input_hash,
            call=lambda: self._raw.embed(texts, task=task, model=model, meta=meta, dim=dim),
            serialize=lambda vecs: vecs,
            deserialize=lambda data: [[float(x) for x in vec] for vec in data],
        )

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
    ) -> list[list[float]]:
        items_and_hashes = [
            (
                t,
                _canonical_hash(
                    "embed",
                    model,
                    meta.prompt,
                    {"task": task, "text": t},
                    dim=dim,
                ),
            )
            for t in texts
        ]
        return self._support.execute_batch(
            kind="embed",
            model=model,
            meta=meta,
            items_and_hashes=items_and_hashes,
            batch_call=lambda miss_texts, cur_job: self._raw.embed_batch(
                miss_texts,
                task=task,
                model=model,
                meta=meta,
                dim=dim,
                job_name=cur_job,
                wait=wait,
            ),
            serialize=lambda vec: vec,
            deserialize=lambda data: [float(x) for x in data],
            max_batch_chars=_MAX_EMBED_BATCH_CHARS,
            job_name=job_name,
        )


def journaled(
    raw: RawClients,
    session_factory: sessionmaker[Session],
    run_id: UUID | None,
    prices: dict[str, Price],
    cache: bool = True,
    cache_namespace: str | None = None,
) -> Clients:
    """Обгортає сирі клієнти журналом викликів у БД та кешем за хешем входу.

    `cache_namespace` відокремлює записи (і кеш) від справжніх: dry-run передає `dry-run`.
    """
    support = _JournalSupport(session_factory, run_id, prices, cache, cache_namespace)
    return Clients(
        gen=_JournaledGenerative(raw.gen, support),
        dec=_JournaledDecision(raw.dec, support),
        emb=_JournaledEmbedding(raw.emb, support),
    )
