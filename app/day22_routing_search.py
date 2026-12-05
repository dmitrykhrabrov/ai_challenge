"""Day 22-routing: поиск по двум маршрутным коллекциям со слиянием.

``search_routed`` вычисляет эмбеддинг запроса один раз и опрашивает
``day22r_text`` и ``day22r_code`` с ``k=5`` и порогом 0.30. Результаты
сливаются по ``score`` (при равенстве — по ``chunk_id``), дубли по
``chunk_id`` схлопываются, берётся top-5. Ошибка одной коллекции — весь
ответ ``ok: false``; частичная выдача успехом не отдаётся.

Публичный ``search_documents`` дня 21 и его контракт не меняются.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable

from app import config
from app.day21_index import (
    EmbeddingUnavailable,
    _normalize_vector,
    openai_embed_texts,
)

INDEX_DIR = config.DATA_DIR / "day22-routing"
DEFAULT_K = 5
DEFAULT_THRESHOLD = 0.30
TOPO = "two_index_merge"
COLLECTION_KEYS = ("text", "code")


class IndexUnavailable(RuntimeError):
    """Нет манифеста, каталога индекса или коллекции."""


# ---------------------------------------------------------------------------
# Манифест и Qdrant
# ---------------------------------------------------------------------------


def _load_manifest(index_dir: Path) -> dict[str, Any]:
    path = index_dir / "manifest.json"
    if not path.is_file():
        raise IndexUnavailable(f"нет манифеста индекса: {path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise IndexUnavailable(f"битый манифест индекса: {path}") from exc
    if not isinstance(manifest.get("collections"), dict):
        raise IndexUnavailable("в манифесте нет collections")
    return manifest


def _collection_name(manifest: dict[str, Any], key: str) -> str:
    info = manifest["collections"].get(key)
    if not isinstance(info, dict) or not info.get("collection"):
        raise IndexUnavailable(f"в манифесте нет коллекции: {key}")
    return str(info["collection"])


def _existing(collections: Any, name: str) -> bool:
    return any(getattr(item, "name", None) == name for item in collections)


def _query_points(
    client: Any,
    collection: str,
    vector: list[float],
    k: int,
) -> list[Any]:
    if hasattr(client, "query_points"):
        return list(
            client.query_points(
                collection_name=collection,
                query=vector,
                limit=k,
            ).points
        )
    return list(client.search(collection_name=collection, query_vector=vector, limit=k))


def _item(point: Any, collection: str, rank: int) -> dict[str, Any]:
    payload = dict(getattr(point, "payload", None) or {})
    text = payload.get("text") or ""
    return {
        "rank": rank,
        "chunk_id": payload.get("chunk_id"),
        "score": round(float(getattr(point, "score", 0.0) or 0.0), 6),
        "source": payload.get("source"),
        "section": payload.get("section"),
        "kind": payload.get("kind"),
        "text": text,
        "chars": payload.get("chars") if payload.get("chars") is not None else len(text),
        "collection": collection,
    }


def _sort_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items.sort(
        key=lambda item: (
            -float(item.get("score") or 0.0),
            str(item.get("chunk_id") or ""),
        )
    )
    for rank, item in enumerate(items, start=1):
        item["rank"] = rank
    return items


def _search_sync(
    query: str,
    *,
    k: int,
    threshold: float,
    index_dir: Path,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, Any]:
    """Один эмбеддинг запроса, два индекса, порог и top-k по каждой коллекции."""
    if not config.openai_api_key():
        raise EmbeddingUnavailable("OPENAI_API_KEY не задан")
    manifest = _load_manifest(index_dir)
    names = {key: _collection_name(manifest, key) for key in COLLECTION_KEYS}
    embed = embed_fn or openai_embed_texts
    try:
        raw_vector = embed([query])[0]
    except EmbeddingUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - сеть/ответ API
        raise EmbeddingUnavailable(
            f"эмбеддинг запроса недоступен: {type(exc).__name__}"
        ) from exc
    vector = _normalize_vector([float(value) for value in raw_vector])

    from qdrant_client import QdrantClient

    qdrant_path = index_dir / "qdrant"
    if not qdrant_path.exists():
        raise IndexUnavailable(f"нет каталога Qdrant: {qdrant_path}")
    client = QdrantClient(path=str(qdrant_path))
    per_index: dict[str, list[dict[str, Any]]] = {}
    try:
        collections = client.get_collections().collections
        for key in COLLECTION_KEYS:
            name = names[key]
            if not _existing(collections, name):
                raise IndexUnavailable(f"нет коллекции: {name}")
            points = _query_points(client, name, vector, int(k))
            items: list[dict[str, Any]] = []
            rank = 0
            for point in points:
                score = float(getattr(point, "score", 0.0) or 0.0)
                if score < threshold:
                    continue
                rank += 1
                items.append(_item(point, key, rank))
            per_index[key] = _sort_items(items)[: int(k)]
    finally:
        client.close()
    return {
        "per_index": per_index,
        "k": int(k),
        "threshold": float(threshold),
        "corpus_hash": manifest.get("corpus_hash"),
        "built_at": manifest.get("built_at"),
        "embedder": (manifest.get("embedder") or {}).get("id")
        if isinstance(manifest.get("embedder"), dict)
        else None,
    }


# ---------------------------------------------------------------------------
# Слияние
# ---------------------------------------------------------------------------


def merge_candidates(
    per_index: dict[str, list[dict[str, Any]]],
    *,
    k: int = DEFAULT_K,
) -> list[dict[str, Any]]:
    """Сортировка по score, при равенстве — по chunk_id; дедуп; top-k."""
    combined: list[dict[str, Any]] = []
    for key in COLLECTION_KEYS:
        for item in per_index.get(key) or []:
            row = dict(item)
            row["collection"] = key
            combined.append(row)
    combined.sort(
        key=lambda item: (
            -float(item.get("score") or 0.0),
            str(item.get("chunk_id") or ""),
        )
    )
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for item in combined:
        chunk_id = str(item.get("chunk_id") or "")
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        merged.append(item)
        if len(merged) >= k:
            break
    for rank, item in enumerate(merged, start=1):
        item["rank"] = rank
    return merged


# ---------------------------------------------------------------------------
# Публичная функция
# ---------------------------------------------------------------------------


def _error(
    kind: str,
    message: str,
    *,
    k: int,
    threshold: float,
) -> dict[str, Any]:
    return {
        "ok": False,
        "error_kind": kind,
        "error": message,
        "query": "",
        "route": TOPO,
        "topology": TOPO,
        "k": int(k),
        "threshold": float(threshold),
        "results": [],
        "per_index": {"text": [], "code": []},
        "partial": False,
    }


async def search_routed(
    query: str,
    *,
    k: int = DEFAULT_K,
    threshold: float = DEFAULT_THRESHOLD,
    index_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Routed-поиск: один эмбеддинг, две коллекции, слияние top-5."""
    text = (query or "").strip()
    try:
        count = int(k)
    except (TypeError, ValueError):
        count = DEFAULT_K
    count = max(1, count)
    try:
        cutoff = float(threshold)
    except (TypeError, ValueError):
        cutoff = DEFAULT_THRESHOLD
    if not text:
        return _error("invalid_query", "пустой запрос", k=count, threshold=cutoff)
    if not config.openai_api_key():
        return _error(
            "embedding_unavailable",
            "поиск недоступен: не задан OPENAI_API_KEY",
            k=count,
            threshold=cutoff,
        )
    target = Path(index_dir) if index_dir is not None else INDEX_DIR
    try:
        payload = await asyncio.wait_for(
            asyncio.to_thread(
                _search_sync,
                text,
                k=count,
                threshold=cutoff,
                index_dir=target,
            ),
            timeout=config.DAY21_SEARCH_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        return _error(
            "search_timeout",
            "поиск не уложился в таймаут 10 с",
            k=count,
            threshold=cutoff,
        )
    except EmbeddingUnavailable as exc:
        return _error(
            "embedding_unavailable",
            f"поиск недоступен: {exc}",
            k=count,
            threshold=cutoff,
        )
    except IndexUnavailable as exc:
        return _error(
            "index_unavailable",
            f"индекс недоступен: {exc}",
            k=count,
            threshold=cutoff,
        )
    except Exception as exc:  # noqa: BLE001 - конверт вместо 500
        return _error(
            "search_failed",
            f"поиск не выполнен: {type(exc).__name__}",
            k=count,
            threshold=cutoff,
        )
    per_index = payload["per_index"]
    results = merge_candidates(per_index, k=count)
    text_count = len(per_index.get("text") or [])
    code_count = len(per_index.get("code") or [])
    return {
        "ok": True,
        "query": text,
        "route": TOPO,
        "topology": TOPO,
        "k": count,
        "threshold": cutoff,
        "count": len(results),
        "results": results,
        "per_index": per_index,
        "partial": bool(text_count) != bool(code_count),
        "error_kind": None,
        "corpus_hash": payload.get("corpus_hash"),
        "built_at": payload.get("built_at"),
        "embedder": payload.get("embedder"),
    }
