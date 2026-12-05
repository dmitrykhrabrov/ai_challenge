"""Day 21: поиск по локальному индексу Flowable 8.

Qdrant local открывается на каждый запрос; коллекция и порог берутся из
``data/day21/manifest.json``. Без ключа — ``embedding_unavailable``, без
тихого fallback: офлайн-поиска нет. Блокирующая часть уходит в
``asyncio.to_thread`` с таймаутом 10 с.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from app import config
from app.day21_index import EmbeddingUnavailable, openai_embed_texts

INDEX_DIR = config.DAY21_INDEX_DIR
DEFAULT_STRATEGY = "structural"
STRATEGIES = {"fixed", "structural", "ast_java"}


class IndexUnavailable(RuntimeError):
    """Нет манифеста, коллекции или каталога индекса."""


def _normalize_strategy(value: str | None) -> str:
    strategy = (value or DEFAULT_STRATEGY).strip().lower()
    if strategy == "ast":
        strategy = "ast_java"
    return strategy


def _threshold(index_dir: Path) -> float:
    manifest_path = index_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        value = float(manifest.get("threshold") or 0.0)
        if value > 0:
            return value
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return float(config.DAY21_SEARCH_THRESHOLD)


def _load_manifest(index_dir: Path) -> dict[str, Any]:
    path = index_dir / "manifest.json"
    if not path.is_file():
        raise IndexUnavailable(f"нет манифеста индекса: {path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise IndexUnavailable(f"битый манифест индекса: {path}") from exc
    if not isinstance(manifest.get("strategies"), dict):
        raise IndexUnavailable("в манифесте нет strategies")
    return manifest


def _collection_name(manifest: dict[str, Any], strategy: str) -> str:
    info = manifest["strategies"].get(strategy)
    if not isinstance(info, dict) or not info.get("collection"):
        raise IndexUnavailable(f"в индексе нет стратегии: {strategy}")
    return str(info["collection"])


def _existing(collections: Any, name: str) -> bool:
    return any(getattr(item, "name", None) == name for item in collections)


def _query_points(client: Any, collection: str, vector: list[float], k: int) -> list[Any]:
    if hasattr(client, "query_points"):
        return list(
            client.query_points(
                collection_name=collection,
                query=vector,
                limit=k,
            ).points
        )
    return list(client.search(collection_name=collection, query_vector=vector, limit=k))


def _search_sync(
    query: str,
    *,
    k: int,
    strategy: str,
    index_dir: Path,
    threshold: float | None = None,
) -> dict[str, Any]:
    if not config.openai_api_key():
        raise EmbeddingUnavailable("OPENAI_API_KEY не задан")
    manifest = _load_manifest(index_dir)
    collection = _collection_name(manifest, strategy)
    cutoff = _threshold(index_dir) if threshold is None else float(threshold)
    try:
        vector = openai_embed_texts([query])[0]
    except EmbeddingUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - сеть/ответ API
        raise EmbeddingUnavailable(f"эмбеддинг запроса недоступен: {type(exc).__name__}") from exc

    from qdrant_client import QdrantClient

    qdrant_path = index_dir / "qdrant"
    if not qdrant_path.exists():
        raise IndexUnavailable(f"нет каталога Qdrant: {qdrant_path}")
    client = QdrantClient(path=str(qdrant_path))
    try:
        if not _existing(client.get_collections().collections, collection):
            raise IndexUnavailable(f"нет коллекции: {collection}")
        points = _query_points(client, collection, vector, k)
    finally:
        client.close()

    results: list[dict[str, Any]] = []
    for point in points:
        score = float(getattr(point, "score", 0.0) or 0.0)
        if score < cutoff:
            continue
        payload = dict(getattr(point, "payload", None) or {})
        results.append(
            {
                "chunk_id": payload.get("chunk_id"),
                "score": round(score, 6),
                "source": payload.get("source"),
                "section": payload.get("section"),
                "kind": payload.get("kind"),
                "text": payload.get("text"),
                "chars": payload.get("chars"),
            }
        )
    results.sort(key=lambda item: item["score"], reverse=True)
    return {
        "ok": True,
        "query": query,
        "strategy": strategy,
        "k": k,
        "threshold": cutoff,
        "count": len(results),
        "results": results,
    }


def _error(kind: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error_kind": kind,
        "error": message,
        "results": [],
    }


async def _run_search(
    query: str,
    *,
    k: int,
    strategy: str,
    threshold: float | None,
    index_dir: Path | str | None,
) -> dict[str, Any]:
    text = (query or "").strip()
    if not text:
        return _error("invalid_query", "пустой запрос")
    try:
        count = int(k)
    except (TypeError, ValueError):
        count = 5
    count = max(1, min(10, count))
    normalized = _normalize_strategy(strategy)
    if normalized not in STRATEGIES:
        return _error("invalid_strategy", f"неизвестная стратегия: {strategy}")
    if not config.openai_api_key():
        return _error(
            "embedding_unavailable",
            "поиск недоступен: не задан OPENAI_API_KEY",
        )
    target = Path(index_dir) if index_dir is not None else INDEX_DIR
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                _search_sync,
                text,
                k=count,
                strategy=normalized,
                index_dir=target,
                threshold=threshold,
            ),
            timeout=config.DAY21_SEARCH_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        return _error("search_timeout", "поиск не уложился в таймаут 10 с")
    except EmbeddingUnavailable as exc:
        return _error("embedding_unavailable", f"поиск недоступен: {exc}")
    except IndexUnavailable as exc:
        return _error("index_unavailable", f"индекс недоступен: {exc}")
    except Exception as exc:  # noqa: BLE001 - конверт вместо 500
        return _error("search_failed", f"поиск не выполнен: {type(exc).__name__}")


async def search_documents(
    query: str,
    k: int = 5,
    strategy: str = DEFAULT_STRATEGY,
    *,
    index_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Top-k чанков по эмбеддингу запроса. Конверт: ok/results/error_kind."""
    return await _run_search(
        query,
        k=k,
        strategy=strategy,
        threshold=None,
        index_dir=index_dir,
    )


async def search_candidates(
    query: str,
    *,
    k: int = 10,
    threshold: float = 0.0,
    strategy: str = DEFAULT_STRATEGY,
    index_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Теневая выдача: тот же код поиска с явными k и порогом.

    Публичный ``search_documents`` её не использует: контракт и поведение
    инструмента дня 21 остаются прежними.
    """
    return await _run_search(
        query,
        k=k,
        strategy=strategy,
        threshold=threshold,
        index_dir=index_dir,
    )
