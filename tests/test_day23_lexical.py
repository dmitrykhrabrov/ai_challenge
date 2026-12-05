"""День 23: FTS5/BM25 по чанкам, покрытие, токенизатор и дедуп."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app import config, day23_lexical

pytestmark = pytest.mark.unit

INDEXES_DIR = Path(config.DAY21_INDEXES_DIR)
REAL_INDEXES = (INDEXES_DIR / "fixed.json").is_file() and (
    INDEXES_DIR / "structural.json"
).is_file()
needs_real_indexes = pytest.mark.skipif(
    not REAL_INDEXES,
    reason="нет data/day21/indexes — сначала собирается индекс дня 21",
)


def _chunk(chunk_id: str, text: str, *, source: str = "docs/a.md", section: str = "S") -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "doc_id": "docs/a.md",
        "source": source,
        "title": "A",
        "section": section,
        "kind": "text",
        "text": text,
    }


def _write_indexes(root: Path, *, fixed: list[dict[str, Any]], structural: list[dict[str, Any]]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for version, chunks in (("fixed", fixed), ("structural", structural)):
        payload = {"schema": "day21-index/1", "strategy": version, "chunks": chunks}
        (root / f"{version}.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )


@pytest.fixture()
def synthetic(tmp_path: Path) -> dict[str, Path | str]:
    indexes = tmp_path / "indexes"
    fixed = [
        _chunk("f1", "public String getConditionExpression() { return conditionExpression; }"),
        _chunk("f2", "sequence flow has a source and target"),
        _chunk("f3", "jdbc.url=jdbc:h2:tcp://localhost/flowable"),
    ]
    structural = [
        _chunk("s1", "public String getConditionExpression", section="SequenceFlow > SequenceFlow"),
        _chunk("s2", "FlowableException generated ID too long", section="Defining a process"),
        _chunk("s3", "version 17 is required for JDK", section="Required software > JDK 17+"),
        _chunk("s4", "правка без латинских токенов", section="RU"),
    ]
    _write_indexes(indexes, fixed=fixed, structural=structural)
    db = tmp_path / "lexical.sqlite3"
    report = day23_lexical.build_index(db_path=db, indexes_dir=indexes)
    return {"indexes": indexes, "db": db, "report": report}


@needs_real_indexes
def test_build_covers_every_chunk_of_both_versions(tmp_path: Path) -> None:
    db = tmp_path / "lexical.sqlite3"
    report = day23_lexical.build_index(db_path=db)
    assert report["versions"]["fixed"]["indexed"] == 127
    assert report["versions"]["structural"]["indexed"] == 223
    assert day23_lexical.coverage("fixed", db_path=db) == 127
    assert day23_lexical.coverage("structural", db_path=db) == 223

    for version, expected in (("fixed", 127), ("structural", 223)):
        chunks = day23_lexical.load_chunks(version)
        assert len(chunks) == expected
        assert len({item["chunk_id"] for item in chunks}) == expected


def test_build_rebuilds_same_file_and_rejects_duplicates(tmp_path: Path) -> None:
    indexes = tmp_path / "indexes"
    _write_indexes(
        indexes,
        fixed=[_chunk("f1", "alpha")],
        structural=[_chunk("s1", "beta")],
    )
    db = tmp_path / "lexical.sqlite3"
    day23_lexical.build_index(db_path=db, indexes_dir=indexes)
    day23_lexical.build_index(db_path=db, indexes_dir=indexes)
    assert day23_lexical.coverage("fixed", db_path=db) == 1

    _write_indexes(
        indexes,
        fixed=[_chunk("dup", "alpha"), _chunk("dup", "beta")],
        structural=[_chunk("s1", "beta")],
    )
    with pytest.raises(day23_lexical.LexicalUnavailable):
        day23_lexical.build_index(db_path=db, indexes_dir=indexes)


def test_bm25_search_and_tokenizer(synthetic: dict[str, Any]) -> None:
    db = synthetic["db"]

    exact = day23_lexical.search_lexical(
        "getConditionExpression", index_version="structural", limit=5, db_path=db
    )
    assert exact["ok"] is True
    assert exact["results"][0]["chunk_id"] == "s1"
    assert exact["results"][0]["score"] < 0  # bm25 FTS5: меньше — лучше

    # camelCase не разбивается: точный токен находит, часть слова — нет.
    assert day23_lexical.search_lexical(
        "getCondition", index_version="structural", limit=5, db_path=db
    )["results"] == []
    # регистр не важен
    assert day23_lexical.search_lexical(
        "getconditionexpression", index_version="structural", limit=5, db_path=db
    )["results"][0]["chunk_id"] == "s1"
    # unicode61 + tokenchars '_.' : точка — часть токена
    assert day23_lexical.search_lexical(
        "jdbc.url", index_version="fixed", limit=5, db_path=db
    )["results"][0]["chunk_id"] == "f3"
    assert day23_lexical.search_lexical(
        "jdbcXurl", index_version="fixed", limit=5, db_path=db
    )["results"] == []
    # фраза в кавычках
    phrase = day23_lexical.search_lexical(
        '"public String getConditionExpression"', index_version="structural", limit=5, db_path=db
    )
    assert phrase["results"][0]["chunk_id"] == "s1"
    # OR по нескольким термам
    many = day23_lexical.search_lexical(
        "FlowableException JDK", index_version="structural", limit=5, db_path=db
    )
    assert {item["chunk_id"] for item in many["results"]} == {"s2", "s3"}


def test_match_query_quotes_terms_and_phrases() -> None:
    assert day23_lexical.build_match_query("FlowableException") == '"FlowableException"'
    assert day23_lexical.build_match_query('"sequence flow" direction') == (
        '"sequence flow" OR "direction"'
    )
    assert day23_lexical.build_match_query("") == ""
    assert day23_lexical.term_tokens("a a b") == ["a", "b"]


def test_empty_query_invalid_and_russian_only_is_empty(synthetic: dict[str, Any]) -> None:
    db = synthetic["db"]
    empty = day23_lexical.search_lexical("   ", index_version="structural", db_path=db)
    assert empty["ok"] is False
    assert empty["error_kind"] == "invalid_query"

    russian = day23_lexical.search_lexical(
        "Что задаёт направление перехода", index_version="structural", db_path=db
    )
    assert russian["ok"] is True
    assert russian["empty_query"] is True
    assert russian["results"] == []


def test_missing_db_and_table_are_lexical_unavailable(tmp_path: Path) -> None:
    missing = day23_lexical.search_lexical(
        "alpha", index_version="structural", db_path=tmp_path / "no.sqlite3"
    )
    assert missing["ok"] is False
    assert missing["error_kind"] == "lexical_unavailable"

    indexes = tmp_path / "indexes"
    _write_indexes(
        indexes,
        fixed=[_chunk("f1", "alpha")],
        structural=[_chunk("s1", "beta")],
    )
    db = tmp_path / "lexical.sqlite3"
    day23_lexical.build_index(db_path=db, indexes_dir=indexes)
    import sqlite3

    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE chunks_structural")
    conn.commit()
    conn.close()
    dropped = day23_lexical.search_lexical(
        "beta", index_version="structural", db_path=db
    )
    assert dropped["ok"] is False
    assert dropped["error_kind"] == "lexical_unavailable"


def test_invalid_index_version() -> None:
    assert day23_lexical.table_for("structural") == "chunks_structural"
    with pytest.raises(ValueError):
        day23_lexical.table_for("ast_java")
    result = day23_lexical.search_lexical("alpha", index_version="ast_java")
    assert result["ok"] is False
    assert result["error_kind"] == "invalid_index"
