"""День 23: четыре варианта retrieval, dense-пул, RRF и второй этап.

P1-варианты и бюджет:

======  ==============================  ==========================  =========  =======
variant first stage                     second stage                k_before   k_after
======  ==============================  ==========================  =========  =======
vector  dense top-20                    нет                         20 dense   5
vector_filter dense top-20              cross-encoder + порог       20 dense   5
hybrid  dense 10 + lexical 10 (RRF)     нет                         10+10      5
hybrid_rewrite rewrite + dense 10 + lexical 10 (RRF)  cross-encoder + порог  10+10  5
======  ==============================  ==========================  =========  =======

Слияние каналов — только RRF ``Σ w / (rrf_k + rank)``: native cosine и BM25
несравнимы и не складываются. ``results[].score`` — cosine лучшего dense-
канала (или ``None`` у чисто лексического кандидата), ``rrf_score`` и
``rerank_score`` — отдельные поля.

``search_pool`` — новый dense-пул без порога 0.30; публичный
``search_candidates`` дня 21 не расширяется. P2-модули ``app/retrieval/*``
здесь не используются: P1 от P2 не зависит.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from app import config, day23_lexical, day23_rerank, day23_rewrite
from app.day21_index import EmbeddingUnavailable, openai_embed_texts
from app.day21_search import IndexUnavailable

VARIANTS = tuple(config.DAY23_VARIANTS)
INDEX_VERSIONS = tuple(config.DAY23_INDEX_VERSIONS)
RERANK_VARIANTS = ("vector_filter", "hybrid_rewrite")
HYBRID_VARIANTS = ("hybrid", "hybrid_rewrite")
DEFAULT_INDEX = config.DAY23_DEFAULT_INDEX if config.DAY23_DEFAULT_INDEX in INDEX_VERSIONS else "structural"

DenseFn = Callable[..., Any]
LexicalFn = Callable[..., dict[str, Any]]
RerankerLike = Any


def _now_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


async def _call_with_timeout(
    func: Callable[..., Any],
    *args: Any,
    timeout_s: float,
    **kwargs: Any,
) -> Any:
    """Позвать блокирующую функцию в daemon-потоке с таймаутом.

    ``asyncio.to_thread``/``wait_for`` оставляет поток в default-executor:
    при таймауте ``asyncio.run`` ждёт его на shutdown и зависает. Здесь поток
    daemon, поэтому таймаут возвращает управление сразу.
    """
    outcome: dict[str, Any] = {}
    done = threading.Event()

    def worker() -> None:
        try:
            outcome["value"] = func(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - ошибку решает вызывающий
            outcome["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=worker, name="day23-rerank-query", daemon=True)
    thread.start()
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while not done.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError
        await asyncio.sleep(min(0.05, remaining))
    error = outcome.get("error")
    if error is not None:
        raise error
    return outcome.get("value")


def normalize_variant(value: str | None) -> str | None:
    variant = (value or "").strip().lower()
    return variant if variant in VARIANTS else None


def normalize_index(value: str | None) -> str | None:
    version = (value or "").strip().lower()
    return version if version in INDEX_VERSIONS else None


def _manifest() -> dict[str, Any]:
    path = Path(config.DAY21_INDEX_DIR) / "manifest.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=4)
def _index_hash_cached(version: str, path: str) -> str | None:
    try:
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None
    return digest[:16]


def index_hash(index_version: str) -> str | None:
    """Короткий hash JSON-индекса версии: видно, что сравнивалась одна нарезка."""
    version = normalize_index(index_version)
    if version is None:
        return None
    path = day23_lexical.index_json_path(version)
    return _index_hash_cached(version, str(path))


def corpus_hash() -> str | None:
    return _manifest().get("corpus_hash")


def quotas_for(variant: str, k_before: int = config.DAY23_K_BEFORE) -> dict[str, int]:
    total = max(1, int(k_before))
    if variant in HYBRID_VARIANTS:
        dense = min(config.DAY23_DENSE_BUDGET, total)
        return {"dense": dense, "lexical": max(0, total - dense)}
    return {"dense": total, "lexical": 0}


# ---------------------------------------------------------------------------
# Dense-пул
# ---------------------------------------------------------------------------


def _dense_search_sync(
    query: str,
    *,
    index_version: str,
    limit: int,
) -> dict[str, Any]:
    """Qdrant top-``limit`` без порога 0.30: пул кандидатов, не выдача."""
    if not config.openai_api_key():
        raise EmbeddingUnavailable("OPENAI_API_KEY не задан")
    manifest = _manifest()
    strategy = (manifest.get("strategies") or {}).get(index_version)
    if not isinstance(strategy, dict) or not strategy.get("collection"):
        raise IndexUnavailable(f"в манифесте нет версии индекса: {index_version}")
    collection = str(strategy["collection"])
    try:
        vector = openai_embed_texts([query])[0]
    except EmbeddingUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - сеть/ответ API
        raise EmbeddingUnavailable(f"эмбеддинг запроса недоступен: {type(exc).__name__}") from exc

    from qdrant_client import QdrantClient

    qdrant_path = Path(config.DAY21_QDRANT_DIR)
    if not qdrant_path.exists():
        raise IndexUnavailable(f"нет каталога Qdrant: {qdrant_path}")
    client = QdrantClient(path=str(qdrant_path))
    try:
        names = {getattr(item, "name", None) for item in client.get_collections().collections}
        if collection not in names:
            raise IndexUnavailable(f"нет коллекции: {collection}")
        if hasattr(client, "query_points"):
            points = list(
                client.query_points(
                    collection_name=collection,
                    query=vector,
                    limit=int(limit),
                ).points
            )
        else:  # pragma: no cover - старый клиент
            points = list(
                client.search(collection_name=collection, query_vector=vector, limit=int(limit))
            )
    finally:
        client.close()

    results: list[dict[str, Any]] = []
    for point in points:
        payload = dict(getattr(point, "payload", None) or {})
        text = str(payload.get("text") or "")
        results.append(
            {
                "chunk_id": payload.get("chunk_id"),
                "score": round(float(getattr(point, "score", 0.0) or 0.0), 6),
                "source": payload.get("source"),
                "section": payload.get("section"),
                "title": payload.get("title"),
                "kind": payload.get("kind"),
                "start": payload.get("start"),
                "end": payload.get("end"),
                "chars": int(payload.get("chars") or len(text)),
                "text": text,
            }
        )
    results.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    for rank, item in enumerate(results, start=1):
        item["rank"] = rank
    return {
        "ok": True,
        "index_version": index_version,
        "limit": int(limit),
        "threshold": 0.0,
        "results": results,
        "corpus_hash": corpus_hash(),
        "index_hash": index_hash(index_version),
    }


def _pool_error(
    kind: str,
    message: str,
    *,
    index_version: str | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "error_kind": kind,
        "error": message,
        "index_version": index_version,
        "results": [],
    }


async def search_pool(
    query: str,
    *,
    index_version: str = DEFAULT_INDEX,
    limit: int = config.DAY23_K_BEFORE,
    dense_fn: DenseFn | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Dense-пул без порога: векторный канал для всех вариантов P1."""
    text = (query or "").strip()
    if not text:
        return _pool_error("invalid_query", "пустой запрос", index_version=index_version)
    version = normalize_index(index_version)
    if version is None:
        return _pool_error("invalid_index", f"неизвестная версия индекса: {index_version}")
    try:
        count = max(1, int(limit))
    except (TypeError, ValueError):
        count = int(config.DAY23_K_BEFORE)
    timeout = float(timeout_s or config.DAY21_SEARCH_TIMEOUT_S)
    try:
        if dense_fn is not None:
            payload = await dense_fn(text, index_version=version, limit=count)
        else:
            payload = await asyncio.wait_for(
                asyncio.to_thread(
                    _dense_search_sync,
                    text,
                    index_version=version,
                    limit=count,
                ),
                timeout=timeout,
            )
    except asyncio.TimeoutError:
        return _pool_error("search_timeout", "dense-поиск не уложился в таймаут", index_version=version)
    except EmbeddingUnavailable as exc:
        return _pool_error(
            "embedding_unavailable", f"поиск недоступен: {exc}", index_version=version
        )
    except IndexUnavailable as exc:
        return _pool_error("index_unavailable", f"индекс недоступен: {exc}", index_version=version)
    except Exception as exc:  # noqa: BLE001 - конверт вместо 500
        return _pool_error(
            "search_failed", f"поиск не выполнен: {type(exc).__name__}", index_version=version
        )
    if not isinstance(payload, dict) or not payload.get("ok", True):
        kind = str((payload or {}).get("error_kind") or "search_failed")
        return _pool_error(
            kind, str((payload or {}).get("error") or kind), index_version=version
        )
    results = list(payload.get("results") or [])
    return {
        "ok": True,
        "index_version": version,
        "limit": count,
        "threshold": 0.0,
        "results": results,
        "corpus_hash": payload.get("corpus_hash") if payload.get("corpus_hash") is not None else corpus_hash(),
        "index_hash": payload.get("index_hash") if payload.get("index_hash") is not None else index_hash(version),
    }


# ---------------------------------------------------------------------------
# RRF
# ---------------------------------------------------------------------------


def rrf_fuse(
    dense: list[dict[str, Any]],
    lexical: list[dict[str, Any]],
    *,
    rrf_k: int = config.DAY23_RRF_K,
    weights: tuple[float, float] = config.DAY23_WEIGHTS,
    limit: int = config.DAY23_K_BEFORE,
) -> list[dict[str, Any]]:
    """Слить dense и lexical по рангам; native score не складывается.

    ``score`` итоговой строки — cosine лучшего dense-канала; у чисто
    лексического кандидата ``None``. Порядок задаёт ``rrf_score``,
    tie-break — ``chunk_id``.
    """
    constant = max(1, int(rrf_k))
    scores: dict[str, float] = {}
    ranks: dict[str, dict[str, int]] = {}
    best_dense: dict[str, float] = {}
    payload: dict[str, dict[str, Any]] = {}
    order: dict[str, int] = {}

    for key, items, weight in (
        ("dense", dense, float(weights[0])),
        ("lexical", lexical, float(weights[1])),
    ):
        for rank, item in enumerate(items, start=1):
            chunk_id = str(item.get("chunk_id") or "")
            if not chunk_id:
                continue
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (constant + rank)
            ranks.setdefault(chunk_id, {})[key] = rank
            order.setdefault(chunk_id, len(order))
            payload.setdefault(chunk_id, dict(item))
            if key == "dense":
                best_dense[chunk_id] = float(item.get("score") or 0.0)

    ordered = sorted(
        scores,
        key=lambda chunk_id: (-scores[chunk_id], chunk_id),
    )
    merged: list[dict[str, Any]] = []
    for rank, chunk_id in enumerate(ordered[: max(0, int(limit))], start=1):
        item = dict(payload[chunk_id])
        item["rank"] = rank
        item["rrf_score"] = round(scores[chunk_id], 6)
        item["channels"] = [key for key in ("dense", "lexical") if key in ranks[chunk_id]]
        item["channel_ranks"] = dict(ranks[chunk_id])
        item["score"] = round(best_dense[chunk_id], 6) if chunk_id in best_dense else None
        merged.append(item)
    return merged


# ---------------------------------------------------------------------------
# Вариант
# ---------------------------------------------------------------------------


def _error_envelope(
    kind: str,
    message: str,
    *,
    variant: str | None,
    index_version: str | None,
    started: float,
    k_before: int,
    k_after: int,
    quotas: dict[str, int] | None = None,
    threshold: float | None = None,
    rewrite: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "error_kind": kind,
        "error": message,
        "variant": variant,
        "index_version": index_version,
        "k_before": k_before,
        "k_after": k_after,
        "quotas": quotas or {},
        "threshold": threshold,
        "reranker": None,
        "rewrite": rewrite,
        "pool": [],
        "per_channel": {},
        "reranked": 0,
        "filtered": [],
        "rerank_scores": [],
        "rerank_gate": None,
        "rerank_query": None,
        "rerank_query_source": None,
        "rerank_score_ms": None,
        "rerank_load_ms": None,
        "results": [],
        "returned": 0,
        "empty_slots": k_after,
        "partial": False,
        "duplicates": 0,
        "neighbors": 0,
        "latency_ms": _now_ms(started),
        "corpus_hash": corpus_hash(),
        "index_hash": index_hash(index_version) if index_version else None,
    }


def _rewrite_meta(result: dict[str, Any] | None, original: str) -> dict[str, Any]:
    if result is None:
        return {
            "used": False,
            "original": original,
            "queries": [original],
            "text": original,
            "model": None,
            "prompt_version": None,
            "validation": None,
            "rejected": False,
            "reason": None,
        }
    return {
        "used": bool(result.get("used")),
        "original": result.get("original") or original,
        "queries": list(result.get("queries") or []),
        "text": result.get("text") or original,
        "model": result.get("model"),
        "prompt_version": result.get("prompt_version"),
        "validation": result.get("validation"),
        "rejected": bool(result.get("rejected")),
        "reason": result.get("reason"),
        "missing": list(result.get("missing") or []),
        "forced": list(result.get("forced") or []),
        "latency_ms": result.get("latency_ms"),
    }


def _channel_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rank, item in enumerate(items, start=1):
        rows.append(
            {
                "rank": rank,
                "chunk_id": item.get("chunk_id"),
                "score": item.get("score"),
                "source": item.get("source"),
                "section": item.get("section"),
            }
        )
    return rows


def _count_neighbors(results: list[dict[str, Any]]) -> int:
    """Сколько пар соседних чанков одного документа пересекаются/стыкуются."""
    pairs = 0
    by_source: dict[str, list[dict[str, Any]]] = {}
    for item in results:
        by_source.setdefault(str(item.get("source") or ""), []).append(item)
    for items in by_source.values():
        ordered = sorted(items, key=lambda item: int(item.get("start") or 0))
        for left, right in zip(ordered, ordered[1:]):
            left_end = int(left.get("end") or 0)
            right_start = int(right.get("start") or 0)
            if left_end and right_start and right_start <= left_end:
                pairs += 1
    return pairs


async def search_variant(
    query: str,
    *,
    variant: str,
    index_version: str = DEFAULT_INDEX,
    k_before: int = config.DAY23_K_BEFORE,
    k_after: int = config.DAY23_K_AFTER,
    threshold: float | None = None,
    rewrite: str = "auto",
    rewrite_result: dict[str, Any] | None = None,
    translation_result: dict[str, Any] | None = None,
    dense_fn: DenseFn | None = None,
    lexical_fn: LexicalFn | None = None,
    reranker: RerankerLike | None = None,
    rewrite_llm: Callable[..., Any] | None = None,
    rewrite_vocabulary: frozenset[str] | set[str] | None = None,
    db_path: Path | str | None = None,
    search_timeout_s: float | None = None,
    rerank_timeout_s: float | None = None,
) -> dict[str, Any]:
    """Один вариант P1: пул, слияние, реранк/порог, финальный top-k."""
    started = time.perf_counter()
    text = (query or "").strip()
    if not text:
        return _error_envelope(
            "invalid_query",
            "пустой запрос",
            variant=None,
            index_version=None,
            started=started,
            k_before=int(k_before),
            k_after=int(k_after),
        )
    chosen_variant = normalize_variant(variant)
    if chosen_variant is None:
        return _error_envelope(
            "invalid_variant",
            f"неизвестный вариант: {variant}",
            variant=None,
            index_version=None,
            started=started,
            k_before=int(k_before),
            k_after=int(k_after),
        )
    version = normalize_index(index_version)
    if version is None:
        return _error_envelope(
            "invalid_index",
            f"неизвестная версия индекса: {index_version}",
            variant=chosen_variant,
            index_version=None,
            started=started,
            k_before=int(k_before),
            k_after=int(k_after),
        )
    if rewrite not in {"auto", "on", "off"}:
        raise ValueError(f"rewrite должен быть auto/on/off, получено: {rewrite}")
    try:
        budget = max(1, int(k_before))
        final_k = max(0, min(int(k_after), budget))
    except (TypeError, ValueError):
        budget, final_k = int(config.DAY23_K_BEFORE), int(config.DAY23_K_AFTER)
    cutoff = float(config.DAY23_THRESHOLD if threshold is None else threshold)
    quotas = quotas_for(chosen_variant, budget)

    # 1. Rewrite: только hybrid_rewrite, один вызов на вопрос.
    use_rewrite = chosen_variant == "hybrid_rewrite" and rewrite != "off"
    rewrite_meta = _rewrite_meta(rewrite_result if use_rewrite else None, text)
    if use_rewrite and rewrite_result is None:
        result = await day23_rewrite.rewrite_query(
            text,
            llm_call=rewrite_llm,
            vocabulary=rewrite_vocabulary,
        )
        rewrite_meta = _rewrite_meta(result, text)
        rewrite_result = result
    if use_rewrite and rewrite_result is not None:
        if not rewrite_result.get("ok"):
            return _error_envelope(
                "rewrite_unavailable",
                str(rewrite_result.get("error") or "rewrite недоступен"),
                variant=chosen_variant,
                index_version=version,
                started=started,
                k_before=budget,
                k_after=final_k,
                quotas=quotas,
                threshold=cutoff,
                rewrite=rewrite_meta,
            )
        if not rewrite_result.get("used"):
            # Для reranker русский fallback запрещён: ошибка, не подмена.
            return _error_envelope(
                "rewrite_unavailable",
                f"rewrite отклонён: {rewrite_result.get('reason') or 'без причины'}",
                variant=chosen_variant,
                index_version=version,
                started=started,
                k_before=budget,
                k_after=final_k,
                quotas=quotas,
                threshold=cutoff,
                rewrite=rewrite_meta,
            )
    search_query = (rewrite_meta.get("text") or text) if use_rewrite else text

    # 1b. Запрос для cross-encoder — английский (fix-1).
    # hybrid_rewrite использует свой rewrite; vector_filter — отдельный
    # перевод только для реранкера, dense/lexical остаются на исходном.
    rerank_query = text
    rerank_query_source = "original"
    if chosen_variant in RERANK_VARIANTS:
        if chosen_variant == "hybrid_rewrite":
            if use_rewrite:
                rerank_query = str(rewrite_meta.get("text") or text)
                rerank_query_source = "rewrite"
        elif rewrite != "off":
            translation = translation_result
            if translation is None:
                translation = await day23_rewrite.rewrite_query(
                    text,
                    llm_call=rewrite_llm,
                    vocabulary=rewrite_vocabulary,
                )
            if (
                not isinstance(translation, dict)
                or not translation.get("ok")
                or not translation.get("used")
                or not str(translation.get("text") or "").strip()
            ):
                reason = (
                    (translation or {}).get("reason")
                    if isinstance(translation, dict)
                    else None
                )
                return _error_envelope(
                    "rewrite_unavailable",
                    f"перевод для реранкера недоступен: {reason or 'нет результата'}",
                    variant=chosen_variant,
                    index_version=version,
                    started=started,
                    k_before=budget,
                    k_after=final_k,
                    quotas=quotas,
                    threshold=cutoff,
                    rewrite=rewrite_meta,
                )
            rerank_query = str(translation.get("text") or "").strip()
            rerank_query_source = "translation"

    # 2. Dense-пул (20 или 10) без порога 0.30.
    dense = await search_pool(
        search_query,
        index_version=version,
        limit=quotas["dense"],
        dense_fn=dense_fn,
        timeout_s=search_timeout_s,
    )
    if not dense.get("ok"):
        return _error_envelope(
            str(dense.get("error_kind") or "search_failed"),
            str(dense.get("error") or "dense-поиск не выполнен"),
            variant=chosen_variant,
            index_version=version,
            started=started,
            k_before=budget,
            k_after=final_k,
            quotas=quotas,
            threshold=cutoff,
            rewrite=rewrite_meta,
        )
    dense_results = list(dense.get("results") or [])

    # 3. Лексический канал (10) и RRF.
    lexical_results: list[dict[str, Any]] = []
    partial = False
    if chosen_variant in HYBRID_VARIANTS and quotas["lexical"] > 0:
        fn = lexical_fn or day23_lexical.search_lexical
        try:
            lexical = fn(
                search_query,
                index_version=version,
                limit=quotas["lexical"],
                db_path=db_path,
            )
        except Exception as exc:  # noqa: BLE001 - ошибка индекса не 500
            lexical = {
                "ok": False,
                "error_kind": "lexical_unavailable",
                "error": f"лексический индекс недоступен: {type(exc).__name__}",
                "results": [],
            }
        if not isinstance(lexical, dict) or not lexical.get("ok"):
            return _error_envelope(
                str((lexical or {}).get("error_kind") or "lexical_unavailable"),
                str((lexical or {}).get("error") or "лексический индекс недоступен"),
                variant=chosen_variant,
                index_version=version,
                started=started,
                k_before=budget,
                k_after=final_k,
                quotas=quotas,
                threshold=cutoff,
                rewrite=rewrite_meta,
            )
        lexical_results = list(lexical.get("results") or [])
        if lexical.get("empty_query") or not lexical_results:
            partial = True
        pool = rrf_fuse(
            dense_results,
            lexical_results,
            rrf_k=config.DAY23_RRF_K,
            weights=config.DAY23_WEIGHTS,
            limit=budget,
        )
    else:
        pool = []
        for rank, item in enumerate(dense_results[:budget], start=1):
            row = dict(item)
            row["rank"] = rank
            row["score"] = item.get("score")
            pool.append(row)

    # 4. Второй этап: cross-encoder + порог, иначе просто top-k_after.
    reranker_meta: dict[str, Any] | None = None
    rerank_scores: list[dict[str, Any]] = []
    filtered: list[dict[str, Any]] = []
    gate: dict[str, Any] | None = None
    reranked = 0
    truncated = 0
    max_tokens: int | None = None
    rerank_score_ms = 0
    rerank_load_ms = 0
    if chosen_variant in RERANK_VARIANTS:
        if not pool:
            results = []
        else:
            try:
                rerank_payload = await _call_with_timeout(
                    day23_rerank.rerank_candidates,
                    rerank_query,
                    pool,
                    timeout_s=float(rerank_timeout_s or config.DAY23_RERANKER_TIMEOUT_S),
                    reranker=reranker,
                    threshold=cutoff,
                    top_k=final_k,
                )
            except asyncio.TimeoutError:
                return _error_envelope(
                    "reranker_unavailable",
                    "cross-encoder не уложился в таймаут запроса",
                    variant=chosen_variant,
                    index_version=version,
                    started=started,
                    k_before=budget,
                    k_after=final_k,
                    quotas=quotas,
                    threshold=cutoff,
                    rewrite=rewrite_meta,
                )
            except day23_rerank.RerankerUnavailable as exc:
                return _error_envelope(
                    "reranker_unavailable",
                    str(exc),
                    variant=chosen_variant,
                    index_version=version,
                    started=started,
                    k_before=budget,
                    k_after=final_k,
                    quotas=quotas,
                    threshold=cutoff,
                    rewrite=rewrite_meta,
                )
            except Exception as exc:  # noqa: BLE001 - ошибка модели не 500
                return _error_envelope(
                    "reranker_unavailable",
                    f"cross-encoder недоступен: {type(exc).__name__}",
                    variant=chosen_variant,
                    index_version=version,
                    started=started,
                    k_before=budget,
                    k_after=final_k,
                    quotas=quotas,
                    threshold=cutoff,
                    rewrite=rewrite_meta,
                )
            reranker_meta = rerank_payload.get("reranker")
            rerank_scores = list(rerank_payload.get("rerank_scores") or [])
            filtered = list(rerank_payload.get("filtered") or [])
            gate = rerank_payload.get("rerank_gate")
            reranked = int(rerank_payload.get("reranked") or 0)
            truncated = int(rerank_payload.get("truncated") or 0)
            max_tokens = rerank_payload.get("max_tokens")
            rerank_score_ms = int(rerank_payload.get("rerank_score_ms") or 0)
            rerank_load_ms = int(rerank_payload.get("rerank_load_ms") or 0)
            if reranker_meta is not None:
                reranker_meta = dict(reranker_meta)
                reranker_meta["truncated"] = truncated
            results = list(rerank_payload.get("results") or [])
    else:
        results = pool[:final_k]

    for rank, item in enumerate(results, start=1):
        item["rank"] = rank
        item.pop("_passed", None)
        if item.get("score") is not None:
            item["score"] = round(float(item["score"]), 6)
        if item.get("rrf_score") is not None:
            item["rrf_score"] = round(float(item["rrf_score"]), 6)
        if item.get("rerank_score") is not None:
            item["rerank_score"] = round(float(item["rerank_score"]), 6)
    seen: set[str] = set()
    duplicates = 0
    for item in results:
        chunk_id = str(item.get("chunk_id") or "")
        if chunk_id in seen:
            duplicates += 1
        seen.add(chunk_id)

    per_channel: dict[str, list[dict[str, Any]]] = {"dense": _channel_rows(dense_results)}
    if chosen_variant in HYBRID_VARIANTS:
        per_channel["lexical"] = _channel_rows(lexical_results)
    if rerank_scores:
        per_channel["rerank"] = [
            {
                "rank": rank,
                "chunk_id": item.get("chunk_id"),
                "rerank_score": item.get("rerank_score"),
                "passed": bool(item.get("passed")),
            }
            for rank, item in enumerate(rerank_scores, start=1)
        ]

    return {
        "ok": True,
        "error_kind": None,
        "error": None,
        "variant": chosen_variant,
        "index_version": version,
        "k_before": budget,
        "k_after": final_k,
        "quotas": quotas,
        "threshold": cutoff if chosen_variant in RERANK_VARIANTS else None,
        "rrf_k": config.DAY23_RRF_K,
        "weights": {"dense": config.DAY23_WEIGHTS[0], "lexical": config.DAY23_WEIGHTS[1]},
        "reranker": reranker_meta,
        "rerank_scores": rerank_scores,
        "rerank_gate": gate,
        "reranked": reranked,
        "filtered": filtered,
        "truncated": truncated,
        "max_tokens": max_tokens,
        "rerank_query": rerank_query if chosen_variant in RERANK_VARIANTS else None,
        "rerank_query_source": rerank_query_source if chosen_variant in RERANK_VARIANTS else None,
        "rerank_score_ms": rerank_score_ms if chosen_variant in RERANK_VARIANTS else None,
        "rerank_load_ms": rerank_load_ms if chosen_variant in RERANK_VARIANTS else None,
        "rewrite": rewrite_meta,
        "pool": pool,
        "per_channel": per_channel,
        "results": results,
        "returned": len(results),
        "empty_slots": max(0, final_k - len(results)),
        "partial": partial,
        "duplicates": duplicates,
        "neighbors": _count_neighbors(results),
        "latency_ms": _now_ms(started),
        "corpus_hash": dense.get("corpus_hash") or corpus_hash(),
        "index_hash": dense.get("index_hash") or index_hash(version),
    }
