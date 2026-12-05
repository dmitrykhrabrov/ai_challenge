"""День 23: лексический канал FTS5/BM25 по чанкам версий индекса дня 21.

Индексируются чанки, а не файлы: только так лексический хит относится к
конкретному ``chunk_id`` и сравнение нарезок ``fixed``/``structural``
остаётся честным. Для каждой версии — отдельная FTS5-таблица, чтобы
статистики BM25 не смешивались.

Токенизатор ``unicode61 tokenchars '_.'``: ``camelCase`` не разбивается,
``_`` и ``.`` — часть токена, регистр не важен. Русский стеммер не
добавляется: вопросы русские, корпус английский, поэтому без rewrite
лексика работает только по латинским токенам.

``data/day21`` только читается; ``data/day23/lexical.sqlite3`` —
производная таблица, а не переиндексация корпуса.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from app import config

INDEX_VERSIONS = ("fixed", "structural")
DEFAULT_INDEX = "structural"
FTS_TABLES = {"fixed": "chunks_fixed", "structural": "chunks_structural"}
QUERY_LIMIT_DEFAULT = 10

# Токен запроса/текста: латиница/цифры, внутри допустимы ``_`` и ``.``.
TOKEN_RE = re.compile(r"[0-9A-Za-z_][0-9A-Za-z_.]*")
QUOTED_RE = re.compile(r'"([^"]+)"')

TOKENIZE = "unicode61 tokenchars '_.'"


class LexicalUnavailable(RuntimeError):
    """Нет файла индекса, таблицы или FTS5 недоступен."""


class InvalidQuery(ValueError):
    """Пустой или неразборчивый запрос."""


def _index_path(index_version: str) -> str:
    version = (index_version or DEFAULT_INDEX).strip().lower()
    if version not in INDEX_VERSIONS:
        raise ValueError(f"неизвестная версия индекса: {index_version}")
    return version


def table_for(index_version: str) -> str:
    return FTS_TABLES[_index_path(index_version)]


def index_json_path(index_version: str, indexes_dir: Path | str | None = None) -> Path:
    base = Path(indexes_dir) if indexes_dir is not None else Path(config.DAY21_INDEXES_DIR)
    return base / f"{_index_path(index_version)}.json"


def load_chunks(
    index_version: str,
    *,
    indexes_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Чанки версии из JSON-экспорта дня 21, в исходном порядке."""
    path = index_json_path(index_version, indexes_dir)
    if not path.is_file():
        raise LexicalUnavailable(f"нет JSON-индекса: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LexicalUnavailable(f"битый JSON-индекс: {path}") from exc
    chunks = payload.get("chunks")
    if not isinstance(chunks, list):
        raise LexicalUnavailable(f"в JSON-индексе нет chunks: {path}")
    return [dict(item) for item in chunks if isinstance(item, dict)]


def term_tokens(text: str) -> list[str]:
    """Уникальные токены в порядке появления (регистр сохраняется)."""
    seen: set[str] = set()
    tokens: list[str] = []
    for match in TOKEN_RE.finditer(text or ""):
        token = match.group(0)
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        tokens.append(token)
    return tokens


def build_match_query(query: str) -> str:
    """MATCH-строка: кавычки у каждого термина, объединение через ``OR``.

    Явные фразы пользователя в кавычках сохраняются как фраза; остальные
    токены становятся отдельными термами. AND-вариант здесь не строится —
    он остаётся диагностикой, а не основной выдачей.
    """
    text = (query or "").strip()
    if not text:
        return ""
    phrases = [match.group(1).strip() for match in QUOTED_RE.finditer(text)]
    rest = QUOTED_RE.sub(" ", text)
    terms = term_tokens(rest)
    parts: list[str] = []
    seen: set[str] = set()
    for item in [*phrases, *terms]:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        parts.append(f'"{cleaned.replace(chr(34), chr(34) * 2)}"')
    return " OR ".join(parts)


def _create_table(conn: sqlite3.Connection, table: str) -> None:
    conn.execute(
        f"""
        CREATE VIRTUAL TABLE {table} USING fts5(
            chunk_id UNINDEXED,
            doc_id,
            source,
            title,
            section,
            kind,
            text,
            tokenize = "{TOKENIZE}"
        )
        """
    )


def build_index(
    *,
    db_path: Path | str | None = None,
    indexes_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Пересобрать ``data/day23/lexical.sqlite3`` из JSON-чанков обеих версий.

    Сборка детерминирована, сети не требует, ``data/day21`` не меняет.
    Файл сначала собирается во временный, затем подменяется целиком.
    """
    target = Path(db_path) if db_path is not None else Path(config.DAY23_LEXICAL_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp{os.getpid()}")
    if tmp.exists():
        tmp.unlink()

    report: dict[str, Any] = {"db": str(target), "versions": {}, "chunks": 0}
    conn = sqlite3.connect(tmp)
    try:
        for version in INDEX_VERSIONS:
            table = table_for(version)
            chunks = load_chunks(version, indexes_dir=indexes_dir)
            ids = [str(item.get("chunk_id") or "") for item in chunks]
            if any(not chunk_id for chunk_id in ids):
                raise LexicalUnavailable(f"{version}: чанк без chunk_id")
            if len(set(ids)) != len(ids):
                raise LexicalUnavailable(f"{version}: повтор chunk_id в JSON-индексе")
            _create_table(conn, table)
            conn.executemany(
                f"INSERT INTO {table} "
                "(chunk_id, doc_id, source, title, section, kind, text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        str(item.get("chunk_id") or ""),
                        str(item.get("doc_id") or ""),
                        str(item.get("source") or ""),
                        str(item.get("title") or ""),
                        str(item.get("section") or ""),
                        str(item.get("kind") or ""),
                        str(item.get("text") or ""),
                    )
                    for item in chunks
                ],
            )
            indexed = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            report["versions"][version] = {
                "table": table,
                "chunks": len(chunks),
                "indexed": int(indexed),
                "unique_chunk_ids": len(set(ids)),
            }
            report["chunks"] += int(indexed)
        conn.commit()
    finally:
        conn.close()

    os.replace(tmp, target)
    return report


def coverage(
    index_version: str,
    *,
    db_path: Path | str | None = None,
) -> int:
    """Сколько строк реально лежит в FTS5-таблице версии."""
    path = Path(db_path) if db_path is not None else Path(config.DAY23_LEXICAL_PATH)
    if not path.is_file():
        raise LexicalUnavailable(f"нет лексического индекса: {path}")
    table = table_for(index_version)
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    except sqlite3.Error as exc:
        raise LexicalUnavailable(f"нет таблицы {table}: {exc}") from exc
    finally:
        conn.close()


def _error(kind: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error_kind": kind,
        "error": message,
        "results": [],
        "match": "",
        "index_version": None,
    }


def search_lexical(
    query: str,
    *,
    index_version: str = DEFAULT_INDEX,
    limit: int = QUERY_LIMIT_DEFAULT,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """BM25-выдача по чанкам версии: ``limit`` лучших, дедуп по ``chunk_id``.

    Пустой запрос — ``invalid_query``. Запрос без латинских термов (например,
    русский перефраз) даёт пустую выдачу с ``empty_query=True``: это не
    ошибка канала, hybrid продолжает работать на dense с ``partial=true``.
    """
    if not (query or "").strip():
        return _error("invalid_query", "пустой лексический запрос")
    try:
        version = _index_path(index_version)
    except ValueError as exc:
        return _error("invalid_index", str(exc))
    try:
        count = max(1, int(limit))
    except (TypeError, ValueError):
        count = QUERY_LIMIT_DEFAULT
    match = build_match_query(query)
    if not match:
        return {
            "ok": True,
            "index_version": version,
            "match": "",
            "empty_query": True,
            "results": [],
            "count": 0,
        }

    path = Path(db_path) if db_path is not None else Path(config.DAY23_LEXICAL_PATH)
    if not path.is_file():
        result = _error("lexical_unavailable", f"нет лексического индекса: {path}")
        result["index_version"] = version
        return result

    table = table_for(version)
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not exists:
                raise LexicalUnavailable(f"нет таблицы {table} в {path}")
            sql = (
                "SELECT chunk_id, doc_id, source, title, section, kind, text, "
                f"bm25({table}) AS score FROM {table} "
                f"WHERE {table} MATCH ? ORDER BY score ASC, chunk_id ASC LIMIT ?"
            )
            rows = conn.execute(sql, (match, count)).fetchall()
        finally:
            conn.close()
    except LexicalUnavailable:
        result = _error(
            "lexical_unavailable",
            f"лексический индекс недоступен: таблица {table}",
        )
        result["index_version"] = version
        return result
    except sqlite3.Error as exc:
        result = _error("lexical_unavailable", f"лексический индекс недоступен: {exc}")
        result["index_version"] = version
        return result

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rank, row in enumerate(rows, start=1):
        chunk_id = str(row[0] or "")
        if not chunk_id or chunk_id in seen:
            continue
        seen.add(chunk_id)
        text = str(row[6] or "")
        results.append(
            {
                "rank": len(results) + 1,
                "chunk_id": chunk_id,
                "doc_id": str(row[1] or ""),
                "source": str(row[2] or ""),
                "title": str(row[3] or ""),
                "section": str(row[4] or ""),
                "kind": str(row[5] or ""),
                "chars": len(text),
                "text": text,
                "score": round(float(row[7]), 6),
            }
        )
    return {
        "ok": True,
        "index_version": version,
        "match": match,
        "empty_query": False,
        "results": results,
        "count": len(results),
    }


async def search_lexical_async(query: str, **kwargs: Any) -> dict[str, Any]:
    """Совместимая async-обёртка для пайплайна: SQLite-запрос без сети."""
    return search_lexical(query, **kwargs)
