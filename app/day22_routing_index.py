"""Day 22-routing: нарезка корпуса по ``doc_type`` и сборка двух коллекций.

Маршруты:

* ``docs`` → ``recursive`` (нативный рекурсивный сплиттер) → ``day22r_text``;
* ``bpmn`` → ``structural`` (``chunk_structural`` дня 21) → ``day22r_text``;
* ``java`` → ``ast_java`` (``chunk_ast`` дня 21) → ``day22r_code``.

Коллекции ``day21_*`` не пересобираются; сборка пишет только
``data/day22-routing/``. Манифест пишется последним, поэтому при ошибке
нарезки или эмбеддинга неполного индекса с манифестом не остаётся.

Запуск::

    python -m app.day22_routing_index build
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from app import config
from app.day21_index import (
    EMBEDDER_ID,
    EMBEDDING_DIM,
    METRIC,
    NORMALIZATION,
    STRATEGY_PARAMS,
    Chunk,
    CorpusError,
    Document,
    EmbeddingUnavailable,
    _make_chunk,
    _now,
    _point_id,
    _qdrant_client,
    chunk_ast,
    chunk_structural,
    corpus_hash,
    embed_chunks,
    load_corpus,
    openai_embed_texts,
)

SCHEMA = "day22-routing-index/1"
INDEX_DIR = config.DATA_DIR / "day22-routing"
QDRANT_DIR = INDEX_DIR / "qdrant"
INDEXES_DIR = INDEX_DIR / "indexes"
MANIFEST_PATH = INDEX_DIR / "manifest.json"
CACHE_DIR = INDEX_DIR / "cache"
DAY21_INDEX_DIR = config.DAY21_INDEX_DIR

TEXT_COLLECTION = "day22r_text"
CODE_COLLECTION = "day22r_code"
COLLECTIONS = {"text": TEXT_COLLECTION, "code": CODE_COLLECTION}

ROUTES: dict[str, dict[str, str]] = {
    "docs": {"strategy": "recursive", "collection": "text"},
    "java": {"strategy": "ast_java", "collection": "code"},
    "bpmn": {"strategy": "structural", "collection": "text"},
}
ROUTE_ORDER = ("docs", "java", "bpmn")
TOPO = "two_index_merge"
K = 5
THRESHOLD = 0.30

RECURSIVE_SIZE = 800
RECURSIVE_OVERLAP = 100
RECURSIVE_SEPARATORS = ["\n\n", "\n", ". ", "! ", "? ", "; ", " ", ""]
RECURSIVE_PARAMS: dict[str, Any] = {
    "chunk_size": RECURSIVE_SIZE,
    "chunk_overlap": RECURSIVE_OVERLAP,
    "separators": list(RECURSIVE_SEPARATORS),
    "unit": "parse_markdown",
    "protection": "code fence / table",
}


# ---------------------------------------------------------------------------
# Маршруты и региона защиты
# ---------------------------------------------------------------------------


def route_for(doc_type: str) -> dict[str, str]:
    """Маршрут нарезки для ``doc_type``. Неизвестный тип — ошибка сборки."""
    route = ROUTES.get(doc_type)
    if route is None:
        raise CorpusError(
            f"неизвестный doc_type: {doc_type!r}; маршруты: {sorted(ROUTES)}"
        )
    return route


def _fence_regions(text: str) -> list[tuple[int, int]]:
    """Закрытые блоки ``` как диапазоны ``[start, end)``."""
    regions: list[tuple[int, int]] = []
    position = 0
    opened: int | None = None
    for line in text.splitlines(keepends=True):
        if line.strip().startswith("```"):
            if opened is None:
                opened = position
            else:
                regions.append((opened, position + len(line)))
                opened = None
        position += len(line)
    return regions


def _table_regions(text: str) -> list[tuple[int, int]]:
    """Подряд идущие строки таблицы Markdown как диапазоны ``[start, end)``."""
    regions: list[tuple[int, int]] = []
    position = 0
    table_start: int | None = None
    for line in text.splitlines(keepends=True):
        is_row = line.strip().startswith("|") and len(line.strip()) >= 2
        if is_row and table_start is None:
            table_start = position
        if not is_row and table_start is not None:
            regions.append((table_start, position))
            table_start = None
        position += len(line)
    if table_start is not None:
        regions.append((table_start, position))
    return regions


def protected_regions(text: str) -> list[tuple[int, int]]:
    """Блоки ``` и таблицы; таблица внутри блока ``` не дублируется."""
    regions = list(_fence_regions(text))
    for start, end in _table_regions(text):
        if any(start < fence_end and fence_start < end for fence_start, fence_end in regions):
            continue
        regions.append((start, end))
    regions.sort()
    return regions


# ---------------------------------------------------------------------------
# Нарезка docs: нативный рекурсивный сплиттер
# ---------------------------------------------------------------------------


def _split_range(
    text: str,
    start: int,
    end: int,
    chunk_size: int,
    separators: list[str],
) -> list[list[int]]:
    """Диапазоны ``[start, end)`` не длиннее ``chunk_size``.

    Разделитель приклеивается к предыдущему куску, поэтому границы кусков
    проходят сразу после разделителя. Если разделитель не даёт деления,
    берётся следующий; последний вариант — посимвольно.
    """
    if end - start <= chunk_size:
        return [[start, end]]
    if not separators:
        return [[index, index + 1] for index in range(start, end)]
    separator = separators[0]
    rest = separators[1:]
    if separator == "":
        return [[index, index + 1] for index in range(start, end)]
    parts: list[list[int]] = []
    position = start
    while True:
        found = text.find(separator, position, end)
        if found < 0:
            parts.append([position, end])
            break
        parts.append([position, found + len(separator)])
        position = found + len(separator)
    parts = [part for part in parts if part[1] > part[0]]
    if len(parts) <= 1:
        return _split_range(text, start, end, chunk_size, rest)
    spans: list[list[int]] = []
    for part_start, part_end in parts:
        if part_end - part_start > chunk_size:
            spans.extend(
                _split_range(text, part_start, part_end, chunk_size, rest)
            )
        else:
            spans.append([part_start, part_end])
    return spans


def _force_region(
    spans: list[list[int]],
    region_start: int,
    region_end: int,
) -> list[list[int]]:
    """Не даёт границе куска попасть внутрь защищённого региона."""
    first: int | None = None
    for index, (start, end) in enumerate(spans):
        if start <= region_start < end:
            first = index
            break
    if first is None:
        for index, (start, _end) in enumerate(spans):
            if start == region_start:
                first = index
                break
    if first is None:
        return spans
    last: int | None = None
    for index, (start, end) in enumerate(spans):
        if start < region_end <= end:
            last = index
            break
    if last is None:
        for index, (_start, end) in enumerate(spans):
            if end == region_end:
                last = index
                break
    if last is None or last <= first:
        return spans
    replacement: list[list[int]] = []
    if region_start > spans[first][0]:
        replacement.append([spans[first][0], region_start])
    replacement.append([region_start, region_end])
    if region_end < spans[last][1]:
        replacement.append([region_end, spans[last][1]])
    return spans[:first] + replacement + spans[last + 1 :]


def _align_lines(
    text: str,
    spans: list[list[int]],
    region_start: int,
    region_end: int,
    chunk_size: int,
) -> list[list[int]]:
    """Для длинного блока/таблицы двигает границы на начало строки."""
    index = 0
    while index < len(spans) - 1:
        boundary = spans[index][1]
        if not (region_start < boundary < region_end):
            index += 1
            continue
        if text[boundary - 1 : boundary] == "\n":
            index += 1
            continue
        newline = text.find("\n", boundary)
        line_start = newline + 1 if newline >= 0 else region_end
        if (
            line_start <= region_end
            and line_start - spans[index][0] <= chunk_size
        ):
            spans[index][1] = line_start
            spans[index + 1][0] = line_start
            index += 1
            continue
        previous = text.rfind("\n", spans[index][0], boundary)
        fallback = previous + 1 if previous >= 0 else spans[index][0]
        if fallback > spans[index][0] and spans[index + 1][1] - fallback <= chunk_size:
            spans[index][1] = fallback
            spans[index + 1][0] = fallback
            index += 1
            continue
        index += 1
    return spans


def _apply_regions(
    text: str,
    spans: list[list[int]],
    chunk_size: int,
    regions: list[tuple[int, int]],
) -> list[list[int]]:
    """Короткие блоки/таблицы неделимы, длинные режутся по строкам."""
    for region_start, region_end in regions:
        if region_end - region_start <= chunk_size:
            spans = _force_region(spans, region_start, region_end)
        else:
            spans = _align_lines(
                text, spans, region_start, region_end, chunk_size
            )
    return spans


def _snap_forward(text: str, start: int, limit: int) -> int:
    """Сдвигает начало перекрытия вперёд до границы разделителя."""
    position = start
    while position < limit:
        if position == 0:
            return 0
        previous = text[position - 1]
        current = text[position]
        if previous == "\n":
            return position
        if previous in ".!?;:" and current in " \n":
            return position
        if previous == " " and not current.isspace():
            return position
        position += 1
    return limit


def _overlap_start(
    candidate: int,
    chunk_end: int,
    regions: list[tuple[int, int]],
) -> int:
    """Перекрытие не начинается внутри блока ``` или таблицы."""
    for region_start, region_end in regions:
        if region_start < candidate < region_end:
            return min(region_end, chunk_end)
    return candidate


def _merge_spans(
    text: str,
    spans: list[list[int]],
    chunk_size: int,
    chunk_overlap: int,
    regions: list[tuple[int, int]],
) -> list[list[int]]:
    """Склеивает соседние куски до ``chunk_size`` с перекрытием."""
    if not spans:
        return []
    merged: list[list[int]] = []
    current_start, current_end = spans[0]
    for start, end in spans[1:]:
        if end - current_start <= chunk_size:
            current_end = end
            continue
        merged.append([current_start, current_end])
        new_start = current_end
        if chunk_overlap > 0:
            candidate = max(current_start, current_end - chunk_overlap)
            candidate = _snap_forward(text, candidate, current_end)
            candidate = _overlap_start(candidate, current_end, regions)
            if candidate < current_end and end - candidate <= chunk_size:
                new_start = candidate
        current_start, current_end = new_start, end
    merged.append([current_start, current_end])
    return merged


def _trim_span(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def split_recursive(
    text: str,
    *,
    chunk_size: int = RECURSIVE_SIZE,
    chunk_overlap: int = RECURSIVE_OVERLAP,
    separators: list[str] | None = None,
) -> list[tuple[int, int, str]]:
    """Режет текст на куски не длиннее ``chunk_size``.

    Возвращает ``(relative_start, relative_end, text)``; координаты
    относительны переданному тексту. Блоки ``` и таблицы, помещающиеся
    в ``chunk_size``, не разрезаются; длинные делятся по границам строк.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size должен быть положительным")
    if chunk_overlap < 0:
        raise ValueError("chunk_overlap не может быть отрицательным")
    if not text or not text.strip():
        return []
    chosen = list(separators) if separators is not None else list(RECURSIVE_SEPARATORS)
    regions = protected_regions(text)
    spans = _split_range(text, 0, len(text), chunk_size, chosen)
    spans = _apply_regions(text, spans, chunk_size, regions)
    spans = _merge_spans(text, spans, chunk_size, chunk_overlap, regions)
    pieces: list[tuple[int, int, str]] = []
    for start, end in spans:
        start, end = _trim_span(text, start, end)
        if end <= start:
            continue
        piece = text[start:end]
        if not piece.strip():
            continue
        pieces.append((start, end, piece))
    return pieces


def chunk_recursive(
    document: Document,
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> list[Chunk]:
    """Нарезка docs внутри единиц ``parse_markdown``; section — из единицы."""
    chunks: list[Chunk] = []
    occurrence: dict[tuple[str, str, str], int] = {}
    for unit_index, unit in enumerate(document.units):
        for piece_index, (relative_start, relative_end, piece) in enumerate(
            split_recursive(unit.text)
        ):
            start = unit.start + relative_start
            end = unit.start + relative_end
            chunks.append(
                _make_chunk(
                    document,
                    text=piece,
                    start=start,
                    end=end,
                    section=unit.section,
                    kind=unit.kind,
                    strategy="recursive",
                    params=RECURSIVE_PARAMS,
                    embedder=embedder,
                    dim=dim,
                    occurrence=occurrence,
                    oversized=len(piece) > RECURSIVE_SIZE,
                    parse_error=False,
                    starts_unit=piece_index == 0,
                    unit_index=unit_index,
                )
            )
    return chunks


# ---------------------------------------------------------------------------
# Маршрутная нарезка
# ---------------------------------------------------------------------------


def plan_routed_chunks(
    documents: list[Document],
    *,
    embedder: str = EMBEDDER_ID,
    dim: int = EMBEDDING_DIM,
) -> dict[str, list[Chunk]]:
    """Разложить чанки по коллекциям согласно ``doc_type``."""
    by_collection: dict[str, list[Chunk]] = {"text": [], "code": []}
    for document in documents:
        route = route_for(document.doc_type)
        strategy = route["strategy"]
        if strategy == "recursive":
            chunks = chunk_recursive(document, embedder=embedder, dim=dim)
        elif strategy == "structural":
            chunks = chunk_structural(document, embedder=embedder, dim=dim)
        elif strategy == "ast_java":
            chunks = chunk_ast(document, embedder=embedder, dim=dim)
        else:  # pragma: no cover - маршруты фиксированы
            raise CorpusError(f"неизвестная нарезка: {strategy}")
        if strategy == "ast_java" and document.doc_type != "java":
            raise CorpusError(f"ast_java применим только к java: {document.doc_id}")
        by_collection[route["collection"]].extend(chunks)
    for chunks in by_collection.values():
        chunks.sort(key=lambda item: (item.doc_id, item.start, item.chunk_id))
    return by_collection


# ---------------------------------------------------------------------------
# Метаданные и манифест
# ---------------------------------------------------------------------------


def _doc_types(documents: list[Document]) -> dict[str, str]:
    return {document.doc_id: document.doc_type for document in documents}


def _routed_meta(
    chunk: Chunk,
    doc_types: dict[str, str],
    *,
    include_text: bool = True,
) -> dict[str, Any]:
    payload = chunk.meta(include_text=include_text)
    payload["doc_type"] = doc_types[chunk.doc_id]
    return payload


def _write_routed_collection(
    client: Any,
    collection: str,
    chunks: list[Chunk],
    vectors: dict[str, list[float]],
    doc_types: dict[str, str],
) -> int:
    from qdrant_client.models import Distance, PointStruct, VectorParams

    if client.collection_exists(collection):
        client.delete_collection(collection)
    client.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(
            size=chunks[0].dim if chunks else EMBEDDING_DIM,
            distance=Distance.COSINE,
        ),
    )
    points: list[Any] = []
    for chunk in chunks:
        points.append(
            PointStruct(
                id=_point_id(chunk),
                vector=vectors[chunk.text_hash],
                payload=_routed_meta(chunk, doc_types, include_text=True),
            )
        )
        if len(points) >= 256:
            client.upsert(collection_name=collection, points=points, wait=True)
            points = []
    if points:
        client.upsert(collection_name=collection, points=points, wait=True)
    return client.count(collection_name=collection, exact=True).count


def _relative(path: Path) -> str:
    try:
        return str(path.relative_to(config.ROOT))
    except ValueError:
        return str(path)


def _day21_snapshot() -> dict[str, str]:
    """Хэши файлов дня 21: сборка не должна их менять."""
    paths = [DAY21_INDEX_DIR / "manifest.json"]
    paths.extend(sorted((DAY21_INDEX_DIR / "indexes").glob("*.json")))
    snapshot: dict[str, str] = {}
    for path in paths:
        if path.is_file():
            snapshot[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return snapshot


def _day21_manifest() -> dict[str, Any]:
    path = DAY21_INDEX_DIR / "manifest.json"
    if not path.is_file():
        raise CorpusError(f"нет манифеста дня 21: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CorpusError(f"битый манифест дня 21: {path}") from exc
    if not isinstance(data, dict):
        raise CorpusError(f"битый манифест дня 21: {path}")
    return data


def _default_threshold() -> float:
    try:
        value = float(_day21_manifest().get("threshold"))
    except (TypeError, ValueError, CorpusError):
        return THRESHOLD
    return value if value > 0 else THRESHOLD


def _index_payload(
    collection: str,
    chunks: list[Chunk],
    doc_types: dict[str, str],
    *,
    corpus_hash_value: str,
    built_at: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "collection": collection,
        "doc_types": sorted({doc_types[chunk.doc_id] for chunk in chunks}),
        "params": params,
        "embedder": EMBEDDER_ID,
        "dim": chunks[0].dim if chunks else EMBEDDING_DIM,
        "metric": METRIC,
        "normalization": NORMALIZATION,
        "corpus_hash": corpus_hash_value,
        "built_at": built_at,
        "chunks": [
            _routed_meta(chunk, doc_types, include_text=True) for chunk in chunks
        ],
    }


def build_routed_index(
    documents: list[Document],
    *,
    out_dir: Path | str | None = None,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    dim: int | None = None,
    threshold: float | None = None,
    k: int = K,
) -> dict[str, Any]:
    """Собрать ``day22r_text`` и ``day22r_code`` из готовых документов."""
    target = Path(out_dir) if out_dir is not None else INDEX_DIR
    target.mkdir(parents=True, exist_ok=True)
    actual_dim = dim or config.OPENAI_EMBEDDING_DIM
    actual_threshold = _default_threshold() if threshold is None else float(threshold)
    doc_types = _doc_types(documents)
    chunks_by_collection = plan_routed_chunks(
        documents,
        embedder=EMBEDDER_ID,
        dim=actual_dim,
    )
    all_chunks = [
        chunk for chunks in chunks_by_collection.values() for chunk in chunks
    ]
    corpus_hash_value = corpus_hash(
        (document.source, document.doc_hash) for document in documents
    )
    vectors = embed_chunks(
        all_chunks,
        out_dir=target,
        embed_fn=embed_fn or openai_embed_texts,
    )
    built_at = _now()
    # Манифест описывает только полный индекс: до записи коллекций убираем
    # прошлый манифест, чтобы сбой не оставил его над неполной сборкой.
    for stale in (target / "manifest.json", target / "manifest.json.tmp"):
        if stale.is_file():
            stale.unlink()
    before = _day21_snapshot()
    client = _qdrant_client(target / "qdrant")
    points: dict[str, int] = {}
    try:
        for key, chunks in chunks_by_collection.items():
            points[key] = _write_routed_collection(
                client,
                COLLECTIONS[key],
                chunks,
                vectors,
                doc_types,
            )
    finally:
        client.close()
    after = _day21_snapshot()
    if before != after:
        raise CorpusError("файлы day21 изменились во время сборки")
    if points.get("code", 0) and any(
        chunk.doc_id not in doc_types or doc_types[chunk.doc_id] != "java"
        for chunk in chunks_by_collection["code"]
    ):
        raise CorpusError("в code-коллекцию попал не java-документ")

    (target / "indexes").mkdir(parents=True, exist_ok=True)
    collection_params: dict[str, dict[str, Any]] = {
        "text": {
            "docs": deepcopy(RECURSIVE_PARAMS),
            "bpmn": deepcopy(STRATEGY_PARAMS["structural"]),
        },
        "code": {"java": deepcopy(STRATEGY_PARAMS["ast_java"])},
    }
    json_paths: dict[str, str] = {}
    for key, chunks in chunks_by_collection.items():
        # В одной коллекции может быть два маршрута; у чанка свои strategy/params,
        # а параметры коллекции перечислены по doc_type.
        payload = _index_payload(
            COLLECTIONS[key],
            chunks,
            doc_types,
            corpus_hash_value=corpus_hash_value,
            built_at=built_at,
            params=collection_params[key],
        )
        path = target / "indexes" / f"{key}.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        json_paths[key] = _relative(path)

    chunks_by_doc_type: dict[str, int] = {}
    for document in documents:
        count = sum(
            1
            for chunk in all_chunks
            if chunk.doc_id == document.doc_id
        )
        chunks_by_doc_type[document.doc_type] = (
            chunks_by_doc_type.get(document.doc_type, 0) + count
        )
    parse_error_chunks = [chunk for chunk in all_chunks if chunk.parse_error]
    manifest = {
        "schema": SCHEMA,
        "built_at": built_at,
        "corpus_hash": corpus_hash_value,
        "corpus": {
            "files": len(documents),
            "chars": sum(len(document.text) for document in documents),
            "docs": sum(1 for document in documents if document.doc_type == "docs"),
            "java": sum(1 for document in documents if document.doc_type == "java"),
            "bpmn": sum(1 for document in documents if document.doc_type == "bpmn"),
        },
        "embedder": {
            "id": EMBEDDER_ID,
            "provider": "openai",
            "model": config.OPENAI_EMBEDDING_MODEL,
            "dim": actual_dim,
            "metric": METRIC,
            "normalization": NORMALIZATION,
            "preprocessing": "title | section + text",
            "cache": "text_hash",
        },
        "threshold": actual_threshold,
        "k": int(k),
        "topology": TOPO,
        "routes": [
            {
                "doc_type": doc_type,
                "strategy": ROUTES[doc_type]["strategy"],
                "collection": COLLECTIONS[ROUTES[doc_type]["collection"]],
            }
            for doc_type in ROUTE_ORDER
        ],
        "collections": {
            key: {
                "collection": COLLECTIONS[key],
                "doc_types": sorted(
                    {doc_types[chunk.doc_id] for chunk in chunks}
                ),
                "chunks": len(chunks),
                "points": points.get(key, 0),
                "json": json_paths.get(key),
            }
            for key, chunks in chunks_by_collection.items()
        },
        "chunks_by_doc_type": chunks_by_doc_type,
        "chunks_by_strategy": {
            strategy: sum(
                1 for chunk in all_chunks if chunk.strategy == strategy
            )
            for strategy in ("recursive", "structural", "ast_java", "ast_java_fallback")
        },
        "params": {
            "recursive": deepcopy(RECURSIVE_PARAMS),
            "structural": deepcopy(STRATEGY_PARAMS["structural"]),
            "ast_java": deepcopy(STRATEGY_PARAMS["ast_java"]),
        },
        "parse_errors": len(parse_error_chunks),
        "parse_error_files": sorted({chunk.source for chunk in parse_error_chunks}),
        "docs": [
            {
                "doc_id": document.doc_id,
                "source": document.source,
                "title": document.title,
                "doc_type": document.doc_type,
                "doc_hash": document.doc_hash,
                "chars": len(document.text),
            }
            for document in documents
        ],
    }
    temporary = target / "manifest.json.tmp"
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target / "manifest.json")
    return manifest


def _copy_day21_cache(target: Path) -> None:
    source = DAY21_INDEX_DIR / "cache" / "embeddings-text-embedding-3-small.npz"
    destination = target / "cache" / source.name
    if source.is_file() and not destination.is_file():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def build(
    *,
    corpus_dir: Path | str | None = None,
    out_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Сборка из ``data/flowable8``: проверка корпуса и маршрутная нарезка."""
    documents = load_corpus(corpus_dir)
    base = _day21_manifest()
    value = corpus_hash((document.source, document.doc_hash) for document in documents)
    if base.get("corpus_hash") != value:
        raise CorpusError(
            "corpus_hash не совпал с днём 21: "
            f"{value} != {base.get('corpus_hash')}"
        )
    target = Path(out_dir) if out_dir is not None else INDEX_DIR
    _copy_day21_cache(target)
    return build_routed_index(
        documents,
        out_dir=target,
        threshold=float(base.get("threshold") or THRESHOLD),
        k=int(base.get("k") or K),
    )


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(prog="python -m app.day22_routing_index")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="собрать day22r_text и day22r_code")
    args = parser.parse_args(argv)
    if args.command != "build":
        parser.error(f"неизвестная команда: {args.command}")
    try:
        manifest = build()
    except CorpusError as exc:
        print(f"ОШИБКА КОРПУСА: {exc}", file=sys.stderr)
        return 2
    except EmbeddingUnavailable as exc:
        print(f"ОШИБКА ЭМБЕДДИНГОВ: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - сборка не должна падать трейсом
        print(f"ОШИБКА СБОРКИ: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for key, info in manifest["collections"].items():
        print(
            f"{key}: {info['chunks']} чанков, {info['points']} точек, "
            f"коллекция {info['collection']}"
        )
    print(f"Манифест: {config.DATA_DIR / 'day22-routing' / 'manifest.json'}")
    print(f"Порог: {manifest['threshold']:.2f}, k: {manifest['k']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
