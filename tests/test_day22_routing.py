"""Day 22-routing: ветвление нарезки, recursive, маршрутный поиск, сравнение."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from pathlib import Path
from typing import Any

import pytest

from app import config
from app.day21_index import (
    Document,
    Unit,
    ast_units,
    chunk_ast,
    chunk_structural,
    load_corpus,
    parse_bpmn,
    parse_java,
    parse_markdown,
)
from app.day21_search import search_documents
from app.day22_routing_eval import (
    fact_rank,
    load_all_questions,
    load_boundary_questions,
    parse_boundary_questions,
    retrieval,
    split_fact,
    validate_boundary_questions,
)
from app.day22_routing_index import (
    RECURSIVE_OVERLAP,
    RECURSIVE_SIZE,
    CorpusError,
    build_routed_index,
    chunk_recursive,
    plan_routed_chunks,
    split_recursive,
)
from app.day22_routing_search import (
    _search_sync,
    merge_candidates,
    search_routed,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
DIM = 8


# ---------------------------------------------------------------------------
# Синтетический корпус
# ---------------------------------------------------------------------------


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _markdown_doc(name: str = "docs/a.md") -> Document:
    raw = (
        "# Alpha\n\n"
        "alpha sequence flow connects BPMN elements; gateway chooses a path. "
        + " ".join(f"Слово{index}" for index in range(180))
        + "\n\n## Beta\n\n"
        "| col1 | col2 |\n| --- | --- |\n| alpha | beta |\n\n"
        "Короткий текст про Lane и process instance migration.\n"
    )
    return parse_markdown(name, name, raw, _hash(raw))


def _java_doc(name: str = "java/Demo.java") -> Document:
    raw = (
        "package demo;\n\n"
        "import java.util.List;\n\n"
        "public class Demo {\n"
        "    private int count;\n\n"
        "    public int run(int value) {\n"
        "        int result = value + count + beta;\n"
        "        return result;\n"
        "    }\n"
        "}\n"
    )
    return parse_java(name, name, raw, _hash(raw))


def _bpmn_doc(name: str = "bpmn/demo.bpmn20.xml") -> Document:
    raw = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL">\n'
        '<process id="demo" name="Demo">\n'
        '<startEvent id="start" />\n'
        '<userTask id="task1" name="Handle" />\n'
        '<sequenceFlow id="flow1" sourceRef="start" targetRef="task1" />\n'
        "</process>\n"
        "</definitions>\n"
    )
    return parse_bpmn(name, name, raw, _hash(raw))


def _fake_embed(texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for text in texts:
        low = text.lower()
        if "alpha" in low:
            vectors.append([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif "beta" in low:
            vectors.append([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        elif "gamma" in low:
            vectors.append([0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        else:
            vectors.append([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0])
    return vectors


def _build(
    tmp_path: Path,
    documents: list[Document] | None = None,
) -> tuple[list[Document], Path, dict[str, Any]]:
    docs = documents if documents is not None else [
        _markdown_doc(),
        _java_doc(),
        _bpmn_doc(),
    ]
    out = tmp_path / "routing"
    manifest = build_routed_index(
        docs,
        out_dir=out,
        embed_fn=_fake_embed,
        dim=DIM,
        threshold=0.30,
        k=5,
    )
    return docs, out, manifest


def _coverage_gaps(document: Document, chunks: list[Any]) -> int:
    covered = [False] * len(document.text)
    for chunk in chunks:
        for index in range(max(0, chunk.start), min(len(document.text), chunk.end)):
            covered[index] = True
    return sum(
        1
        for index, char in enumerate(document.text)
        if not covered[index] and not char.isspace()
    )


def _chunks_of(manifest_path: Path, key: str) -> list[dict[str, Any]]:
    payload = json.loads(
        (manifest_path / "indexes" / f"{key}.json").read_text(encoding="utf-8")
    )
    return list(payload["chunks"])


# ---------------------------------------------------------------------------
# 1. Ветвление по doc_type
# ---------------------------------------------------------------------------


def test_routes_branching_and_manifest(tmp_path: Path) -> None:
    docs, out, manifest = _build(tmp_path)
    assert manifest["schema"] == "day22-routing-index/1"
    assert manifest["threshold"] == 0.30
    assert manifest["k"] == 5
    assert manifest["topology"] == "two_index_merge"
    routes = {
        route["doc_type"]: (route["strategy"], route["collection"])
        for route in manifest["routes"]
    }
    assert routes == {
        "docs": ("recursive", "day22r_text"),
        "java": ("ast_java", "day22r_code"),
        "bpmn": ("structural", "day22r_text"),
    }
    assert manifest["params"]["recursive"]["chunk_size"] == RECURSIVE_SIZE
    assert manifest["params"]["recursive"]["chunk_overlap"] == RECURSIVE_OVERLAP
    assert manifest["parse_errors"] == 0
    assert manifest["collections"]["text"]["chunks"] > 0
    assert manifest["collections"]["code"]["chunks"] > 0
    assert manifest["collections"]["text"]["points"] == manifest["collections"]["text"]["chunks"]

    text_chunks = _chunks_of(out, "text")
    code_chunks = _chunks_of(out, "code")
    assert {chunk["doc_type"] for chunk in text_chunks} == {"docs", "bpmn"}
    assert {chunk["doc_type"] for chunk in code_chunks} == {"java"}
    assert all(chunk["strategy"] != "recursive" for chunk in text_chunks if chunk["doc_type"] == "bpmn")
    assert any(chunk["strategy"] == "recursive" for chunk in text_chunks if chunk["doc_type"] == "docs")
    assert all(chunk["strategy"].startswith("ast_java") for chunk in code_chunks)
    assert {chunk["strategy"] for chunk in text_chunks if chunk["doc_type"] == "bpmn"} == {"structural"}

    planned = plan_routed_chunks(docs)
    assert all(chunk.strategy == "recursive" for chunk in planned["text"] if chunk.source.startswith("docs/"))
    assert all(chunk.strategy == "structural" for chunk in planned["text"] if chunk.source.startswith("bpmn/"))


def test_unknown_doc_type_is_corpus_error(tmp_path: Path) -> None:
    unknown = Document(
        doc_id="xml/a.xml",
        source="xml/a.xml",
        title="a",
        doc_type="xml",
        doc_hash="0" * 64,
        text="<a/>",
        units=[Unit("S", "xml", 0, 4, "<a/>")],
    )
    with pytest.raises(CorpusError):
        build_routed_index(
            [_markdown_doc(), unknown],
            out_dir=tmp_path / "bad",
            embed_fn=_fake_embed,
            dim=DIM,
        )
    assert not (tmp_path / "bad" / "manifest.json").exists()


# ---------------------------------------------------------------------------
# 2. Инварианты координат, section, покрытие
# ---------------------------------------------------------------------------


def test_coordinate_invariants_and_coverage() -> None:
    docs = [_markdown_doc(), _java_doc(), _bpmn_doc()]
    planned = plan_routed_chunks(docs)
    all_chunks = planned["text"] + planned["code"]
    assert len({chunk.chunk_id for chunk in all_chunks}) == len(all_chunks)
    ast_units_by_doc: dict[str, list[Unit]] = {}
    for chunk in all_chunks:
        document = next(doc for doc in docs if doc.doc_id == chunk.doc_id)
        assert 0 <= chunk.start < chunk.end <= len(document.text)
        assert document.text[chunk.start : chunk.end] == chunk.text
        assert chunk.chars == len(chunk.text)
        assert chunk.occurrence >= 1
        if chunk.strategy.startswith("ast_java"):
            if chunk.doc_id not in ast_units_by_doc:
                ast_units_by_doc[chunk.doc_id] = ast_units(document)
            units = ast_units_by_doc[chunk.doc_id]
        else:
            units = document.units
        own = [
            unit
            for unit in units
            if unit.start <= chunk.start and chunk.end <= unit.end
        ]
        assert own, f"чанк вне единиц: {chunk.chunk_id}"
        assert chunk.section == own[0].section
    for document in docs:
        own = [chunk for chunk in all_chunks if chunk.doc_id == document.doc_id]
        assert _coverage_gaps(document, own) == 0


def test_occurrence_grows_on_repeated_unit() -> None:
    text = "Повтор."
    document = Document(
        doc_id="docs/dup.md",
        source="docs/dup.md",
        title="dup",
        doc_type="docs",
        doc_hash="0" * 64,
        text=f"{text}\n\n{text}",
        units=[
            Unit("S", "text", 0, len(text), text),
            Unit("S", "text", len(text) + 2, len(text) + 2 + len(text), text),
        ],
    )
    chunks = chunk_recursive(document)
    assert len(chunks) == 2
    assert [chunk.occurrence for chunk in chunks] == [1, 2]
    assert chunks[0].chunk_id != chunks[1].chunk_id
    assert all(
        document.text[chunk.start : chunk.end] == chunk.text for chunk in chunks
    )


# ---------------------------------------------------------------------------
# 3. Recursive: размер, перекрытие, защита блоков, детерминизм
# ---------------------------------------------------------------------------


def test_recursive_size_overlap_and_determinism() -> None:
    text = "\n\n".join(
        " ".join(f"слово{index}" for index in range(120)) + "."
        for _ in range(8)
    )
    pieces = split_recursive(text, chunk_size=300, chunk_overlap=60)
    assert pieces
    assert all(len(piece) <= 300 for _start, _end, piece in pieces)
    assert all(piece.strip() for _start, _end, piece in pieces)
    assert all(text[start:end] == piece for start, end, piece in pieces)
    for left, right in zip(pieces, pieces[1:]):
        if right[0] < left[1]:
            assert left[1] - right[0] <= 60
    assert pieces == split_recursive(text, chunk_size=300, chunk_overlap=60)


def _assert_no_boundary_inside(
    pieces: list[tuple[int, int, str]],
    region_start: int,
    region_end: int,
) -> None:
    for start, end, _piece in pieces:
        assert not (region_start < start < region_end)
        assert not (region_start < end < region_end)


def test_recursive_keeps_short_fence_and_table() -> None:
    fence = "```\nfenced line one\nfenced line two\n```"
    table = "| col1 | col2 |\n| --- | --- |\n| 1 | 2 |"
    for block in (fence, table):
        text = ("до блока. " * 12) + "\n\n" + block + "\n\n" + ("после блока. " * 12)
        region_start = text.find(block)
        region_end = region_start + len(block)
        pieces = split_recursive(text, chunk_size=120, chunk_overlap=40)
        assert pieces
        _assert_no_boundary_inside(pieces, region_start, region_end)
        assert any(
            block in piece for _start, _end, piece in pieces
        )


def test_recursive_long_fence_splits_by_lines() -> None:
    lines = ["```"] + [
        f"code line {index:02d} " + "x" * 30 for index in range(12)
    ] + ["```"]
    block = "\n".join(lines)
    text = "Вступление.\n\n" + block + "\n\nПосле."
    region_start = text.find(block)
    region_end = region_start + len(block)
    pieces = split_recursive(text, chunk_size=120, chunk_overlap=20)
    assert pieces
    for start, end, _piece in pieces:
        if region_start < start < region_end:
            assert text[start - 1] == "\n"
        if region_start < end < region_end:
            assert text[end] == "\n"
    in_block = [
        piece
        for start, end, piece in pieces
        if start < region_end and end > region_start
    ]
    assert in_block
    closing = text.rfind("```")
    assert any(
        start <= closing and closing + 3 <= end for start, end, _piece in pieces
    )


def test_recursive_does_not_create_empty_chunks() -> None:
    pieces = split_recursive("   \n\n\t\n", chunk_size=10)
    assert pieces == []
    pieces = split_recursive("а" * 1500, chunk_size=100, chunk_overlap=10)
    assert all(len(piece) <= 100 for _start, _end, piece in pieces)
    assert all(piece.strip() for _start, _end, piece in pieces)


# ---------------------------------------------------------------------------
# 4. Java и BPMN: совпадение с днём 21
# ---------------------------------------------------------------------------


CORPUS_READY = (config.DAY21_CORPUS_DIR / "manifest.sources.json").is_file()
AST_READY = (config.DAY21_INDEX_DIR / "indexes" / "ast_java.json").is_file()
STRUCTURAL_READY = (config.DAY21_INDEX_DIR / "indexes" / "structural.json").is_file()


@pytest.mark.skipif(
    not (CORPUS_READY and AST_READY),
    reason="нет корпуса или индекса дня 21",
)
def test_java_chunks_match_day21_ast() -> None:
    documents = load_corpus()
    document = next(doc for doc in documents if doc.doc_id == "java/SequenceFlow.java")
    chunks = chunk_ast(document)
    payload = json.loads(
        (config.DAY21_INDEX_DIR / "indexes" / "ast_java.json").read_text(
            encoding="utf-8"
        )
    )
    expected = [
        chunk for chunk in payload["chunks"] if chunk["doc_id"] == document.doc_id
    ]
    assert chunks
    assert [chunk.chunk_id for chunk in chunks] == [
        chunk["chunk_id"] for chunk in expected
    ]
    assert [chunk.text for chunk in chunks] == [chunk["text"] for chunk in expected]
    assert [(chunk.start, chunk.end, chunk.section) for chunk in chunks] == [
        (chunk["start"], chunk["end"], chunk["section"]) for chunk in expected
    ]


@pytest.mark.skipif(
    not (CORPUS_READY and STRUCTURAL_READY),
    reason="нет корпуса или индекса дня 21",
)
def test_bpmn_chunks_match_day21_structural_and_have_no_tag_cuts() -> None:
    documents = load_corpus()
    bpmn_docs = [doc for doc in documents if doc.doc_type == "bpmn"]
    payload = json.loads(
        (config.DAY21_INDEX_DIR / "indexes" / "structural.json").read_text(
            encoding="utf-8"
        )
    )
    bpmn_ids = {doc.doc_id for doc in bpmn_docs}
    expected = [
        chunk for chunk in payload["chunks"] if chunk["doc_id"] in bpmn_ids
    ]
    expected_by_doc: dict[str, list[dict[str, Any]]] = {}
    for chunk in expected:
        expected_by_doc.setdefault(chunk["doc_id"], []).append(chunk)
    for document in bpmn_docs:
        chunks = chunk_structural(document)
        match = expected_by_doc.get(document.doc_id, [])
        assert [(chunk.chunk_id, chunk.text) for chunk in chunks] == [
            (chunk["chunk_id"], chunk["text"]) for chunk in match
        ]
        assert all("process" in chunk.section for chunk in chunks)
        for chunk in chunks:
            assert not _inside_tag_name_or_value(document.text, chunk.start)
            assert not _inside_tag_name_or_value(document.text, chunk.end)
        for unit in document.units:
            if len(unit.text) <= 1200:
                assert any(
                    chunk.start == unit.start
                    and chunk.end == unit.end
                    and chunk.text == unit.text
                    for chunk in chunks
                )


def _inside_tag_name_or_value(text: str, position: int) -> bool:
    """Граница не внутри имени/значения атрибута (пробел между атрибутами можно)."""
    if position <= 0 or position >= len(text):
        return False
    tag_start = text.rfind("<", 0, position)
    if tag_start < 0 or text.rfind(">", 0, position) > tag_start:
        return False
    if text[tag_start:position].count('"') % 2 == 1:
        return True
    previous = text[position - 1]
    current = text[position]
    name_symbols = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-:.")
    return previous in name_symbols and current in name_symbols


def test_synthetic_bpmn_lane_unit() -> None:
    raw = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL">\n'
        '<process id="p" name="P">\n'
        '<laneSet><lane id="lane1" name="Manager">'
        "<flowNodeRef>task1</flowNodeRef></lane></laneSet>\n"
        '<startEvent id="start" />\n'
        '<userTask id="task1" name="Do" />\n'
        '<sequenceFlow id="f1" sourceRef="start" targetRef="task1" />\n'
        "</process>\n</definitions>\n"
    )
    document = parse_bpmn("bpmn/lane.bpmn20.xml", "bpmn/lane.bpmn20.xml", raw, _hash(raw))
    chunks = chunk_structural(document)
    sections = {chunk.section for chunk in chunks}
    assert "process p > lane lane1" in sections
    assert "process p > lane lane1 > userTask task1" in sections
    assert all(chunk.strategy == "structural" for chunk in chunks)


# ---------------------------------------------------------------------------
# 5. Слияние и маршрутный поиск
# ---------------------------------------------------------------------------


def test_merge_order_dedup_topk_and_tie() -> None:
    per_index = {
        "text": [
            {"chunk_id": "b", "score": 0.9, "text": "b"},
            {"chunk_id": "a", "score": 0.7, "text": "a"},
        ],
        "code": [
            {"chunk_id": "c", "score": 0.9, "text": "c"},
            {"chunk_id": "a", "score": 0.95, "text": "a"},
        ],
    }
    merged = merge_candidates(per_index, k=5)
    assert [item["chunk_id"] for item in merged] == ["a", "b", "c"]
    assert [item["rank"] for item in merged] == [1, 2, 3]
    assert [item["collection"] for item in merged] == ["code", "text", "code"]
    assert [item["chunk_id"] for item in merge_candidates(per_index, k=2)] == ["a", "b"]
    assert merge_candidates({"text": [], "code": []}, k=5) == []


def test_search_one_embedding_partial_and_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _docs, out, _manifest = _build(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls: list[list[str]] = []

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        return [[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts]

    payload = _search_sync("alpha", k=5, threshold=0.3, index_dir=out, embed_fn=embed)
    assert len(calls) == 1
    assert payload["per_index"]["text"]
    assert payload["per_index"]["code"] == []

    def zero(texts: list[str]) -> list[list[float]]:
        return [[0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in texts]

    empty = _search_sync("nothing", k=5, threshold=0.3, index_dir=out, embed_fn=zero)
    assert empty["per_index"] == {"text": [], "code": []}


def test_search_routed_partial_and_both_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _docs, out, _manifest = _build(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        "app.day22_routing_search.openai_embed_texts",
        lambda texts: [[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts],
    )
    partial = asyncio.run(search_routed("alpha", index_dir=out))
    assert partial["ok"] is True
    assert partial["partial"] is True
    assert partial["results"]
    assert all(item["collection"] in {"text", "code"} for item in partial["results"])
    assert partial["per_index"]["text"]
    assert partial["per_index"]["code"] == []
    assert partial["route"] == "two_index_merge"

    monkeypatch.setattr(
        "app.day22_routing_search.openai_embed_texts",
        lambda texts: [[0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0] for _ in texts],
    )
    empty = asyncio.run(search_routed("nothing", index_dir=out))
    assert empty["ok"] is True
    assert empty["results"] == []
    assert empty["partial"] is False


def test_search_routed_errors_and_empty_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert asyncio.run(search_routed("   "))["error_kind"] == "invalid_query"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert asyncio.run(search_routed("alpha"))["error_kind"] == "embedding_unavailable"

    _docs, out, _manifest = _build(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    missing = asyncio.run(search_routed("alpha", index_dir=tmp_path / "none"))
    assert missing["ok"] is False
    assert missing["error_kind"] == "index_unavailable"

    from qdrant_client import QdrantClient

    client = QdrantClient(path=str(out / "qdrant"))
    try:
        client.delete_collection("day22r_code")
    finally:
        client.close()
    monkeypatch.setattr(
        "app.day22_routing_search.openai_embed_texts",
        lambda texts: [[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts],
    )
    broken = asyncio.run(search_routed("alpha", index_dir=out))
    assert broken["ok"] is False
    assert broken["error_kind"] == "index_unavailable"
    assert broken["results"] == []


def test_search_documents_signature_unchanged() -> None:
    parameters = list(inspect.signature(search_documents).parameters)
    assert parameters == ["query", "k", "strategy", "index_dir"]


# ---------------------------------------------------------------------------
# 6. Сравнение: метрики, журнал, отчёт
# ---------------------------------------------------------------------------


MAIN_QUESTIONS = [
    {"id": "q01", "question": "вопрос q01", "type": "java", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q02", "question": "вопрос q02", "type": "java", "expected": ["missing"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q03", "question": "вопрос q03", "type": "docs", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q04", "question": "вопрос q04", "type": "docs", "expected": ["alpha", "beta"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q05", "question": "вопрос q05", "type": "bpmn", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q06", "question": "вопрос q06", "type": "paraphrase", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q07", "question": "вопрос q07", "type": "needle", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q08", "question": "вопрос q08", "type": "comparison", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "q09", "question": "вопрос q09", "type": "control", "expected": [], "sources": [], "section": "", "comment": ""},
    {"id": "q10", "question": "вопрос q10", "type": "control_lex", "expected": [], "sources": [], "section": "", "comment": ""},
]
BOUNDARY_QUESTIONS = [
    {"id": "b01", "question": "вопрос b01", "type": "docs", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "b02", "question": "вопрос b02", "type": "docs", "expected": ["missing"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "b03", "question": "вопрос b03", "type": "java", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "b04", "question": "вопрос b04", "type": "bpmn", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
    {"id": "b05", "question": "вопрос b05", "type": "bpmn", "expected": ["alpha"], "sources": ["docs/a.md"], "section": "S", "comment": ""},
]


def _item(chunk_id: str, score: float, text: str, collection: str) -> dict[str, Any]:
    return {
        "rank": 1,
        "chunk_id": chunk_id,
        "score": score,
        "source": "docs/a.md",
        "section": "S",
        "chars": len(text),
        "text": text,
        "collection": collection,
    }


def _manifest() -> dict[str, Any]:
    return {
        "threshold": 0.30,
        "k": 5,
        "corpus_hash": "hash",
        "built_at": "2026-12-05T15:00:00+00:00",
        "embedder": {"id": "openai:text-embedding-3-small"},
        "collections": {"text": {"chunks": 3}, "code": {"chunks": 2}},
    }


async def _routed_search(query: str, **kwargs: Any) -> dict[str, Any]:
    qid = query.split()[-1]
    if qid == "q09":
        results = [_item("c9", 0.35, "kubernetes", "text")]
    elif qid == "q01":
        results = [_item("c1", 0.50, "alpha beta", "text")]
    else:
        results = [_item("c2", 0.40, "нет факта", "text")]
    return {
        "ok": True,
        "results": results,
        "per_index": {"text": results, "code": []},
        "k": 5,
        "threshold": 0.30,
    }


async def _structural_search(query: str, **kwargs: Any) -> dict[str, Any]:
    qid = query.split()[-1]
    if qid == "q09":
        results: list[dict[str, Any]] = []
    elif qid == "q01":
        results = [_item("c1", 0.50, "alpha beta", "day21_structural")]
    else:
        results = [_item("c2", 0.40, "нет факта", "day21_structural")]
    return {"ok": True, "results": results, "k": 5, "threshold": 0.30}


def test_split_fact_and_fact_rank() -> None:
    assert split_fact(["alpha"], ["alpha beta"]) is False
    assert split_fact(["alpha", "beta"], ["alpha only", "beta only"]) is False
    assert split_fact(["alpha"], ["alp", "ha"]) is True
    assert split_fact([], []) is False
    results = [
        {"text": "нет"},
        {"text": "тут alpha"},
    ]
    assert fact_rank(results, ["alpha"]) == 2
    assert fact_rank(results, ["missing"]) is None
    assert fact_rank(results, []) is None


def test_retrieval_journal_and_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("LLM не должен вызываться")

    monkeypatch.setattr("app.deepseek_client.chat_completion_messages", boom)
    journal_dir = tmp_path / "run"
    report_path = tmp_path / "rag-eval.md"
    rows = asyncio.run(
        retrieval(
            "test-run",
            journal_dir=journal_dir,
            report_path=report_path,
            routed_fn=_routed_search,
            structural_fn=_structural_search,
            split_texts={"routed": ["alpha only"], "structural": ["alpha only"]},
            chunk_map={
                "c1": {"source": "docs/a.md", "start": 0, "end": 20},
                "c2": {"source": "docs/a.md", "start": 30, "end": 50},
                "c9": {"source": "docs/a.md", "start": 60, "end": 80},
            },
            questions=(MAIN_QUESTIONS, BOUNDARY_QUESTIONS),
            manifest=_manifest(),
        )
    )
    assert len(rows) == 30
    journal = journal_path = journal_dir / "test-run.jsonl"
    lines = journal.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 30
    first = json.loads(lines[0])
    assert first["strategy"] == "routed"
    for key in (
        "run_id",
        "ts",
        "qid",
        "set",
        "type",
        "strategy",
        "topology",
        "k",
        "threshold",
        "params",
        "corpus_hash",
        "built_at",
        "embedder",
        "results",
        "per_index",
        "top1",
        "fact_in_top5",
        "fact_rank",
        "split_fact",
        "empty",
        "false_accept",
    ):
        assert key in first
    assert not {"answer", "usage", "citations"} & set(first)

    routed_q01 = next(row for row in rows if row["qid"] == "q01" and row["strategy"] == "routed")
    structural_q01 = next(row for row in rows if row["qid"] == "q01" and row["strategy"] == "structural")
    assert routed_q01["fact_in_top5"] is True
    assert routed_q01["fact_rank"] == 1
    assert routed_q01["per_index"]["text"]
    assert structural_q01["per_index"] is None
    assert structural_q01["results"][0]["collection"] == "day21_structural"

    routed_q02 = next(row for row in rows if row["qid"] == "q02" and row["strategy"] == "routed")
    assert routed_q02["split_fact"] is True
    assert routed_q02["fact_in_top5"] is False

    routed_q09 = next(row for row in rows if row["qid"] == "q09" and row["strategy"] == "routed")
    structural_q09 = next(row for row in rows if row["qid"] == "q09" and row["strategy"] == "structural")
    assert routed_q09["false_accept"] is True
    assert structural_q09["empty"] is True
    assert structural_q09["false_accept"] is False

    report = report_path.read_text(encoding="utf-8")
    assert "## 4. Routed vs structural" in report
    assert "## 5. Размер контекста" in report
    table_rows = [
        line
        for line in report.splitlines()
        if line.startswith("| q") and not line.startswith("| qid")
    ]
    boundary_rows = [
        line for line in report.splitlines() if line.startswith("| b0")
    ]
    assert len(table_rows) == 20
    assert len(boundary_rows) == 10

    with pytest.raises(SystemExit):
        asyncio.run(
            retrieval(
                "test-run",
                journal_dir=journal_dir,
                report_path=report_path,
                routed_fn=_routed_search,
                structural_fn=_structural_search,
                split_texts={"routed": [], "structural": []},
                chunk_map={},
                questions=(MAIN_QUESTIONS, BOUNDARY_QUESTIONS),
                manifest=_manifest(),
            )
        )
    assert len(journal_path.read_text(encoding="utf-8").strip().splitlines()) == 30


# ---------------------------------------------------------------------------
# 7. Граничный набор и запрет чужих библиотек
# ---------------------------------------------------------------------------


def test_boundary_questions_fixed_before_run() -> None:
    questions = load_boundary_questions()
    assert [item["id"] for item in questions] == ["b01", "b02", "b03", "b04", "b05"]
    e4_text = (ROOT / "learn" / "day-22" / "e4-smart.md").read_text(encoding="utf-8")
    for item in questions[:3]:
        assert f"| {item['id']} | {item['question']} |" in e4_text
    assert all(item["expected"] for item in questions)
    assert all(item["sources"] and item["section"] for item in questions)
    assert all("lane" not in item["question"].lower() for item in questions)
    assert parse_boundary_questions(
        (ROOT / "learn" / "day-22-routing" / "eval-questions.md").read_text(
            encoding="utf-8"
        )
    )[0]["id"] == "b01"


@pytest.mark.skipif(not CORPUS_READY, reason="корпус дня 21 не скачан")
def test_boundary_expected_strings_exist_in_corpus() -> None:
    documents = {document.source: document for document in load_corpus()}
    for question in load_boundary_questions():
        for source in question["sources"]:
            document = documents.get(source)
            assert document is not None, source
            for expected in question["expected"]:
                assert expected in document.text, (question["id"], expected)


def test_main_questions_and_boundary_counts() -> None:
    main, boundary = load_all_questions()
    assert len(main) == 10
    assert len(boundary) == 5
    assert sum(len(question["expected"]) for question in main if question["expected"]) >= 8


def test_new_modules_have_no_foreign_splitters() -> None:
    forbidden = ("lang" + "chain", "tiktoken", "text_splitters")
    for name in (
        "app/day22_routing_index.py",
        "app/day22_routing_search.py",
        "app/day22_routing_eval.py",
    ):
        text = (ROOT / name).read_text(encoding="utf-8").lower()
        for word in forbidden:
            assert word not in text, f"{word} найден в {name}"


def test_boundary_question_validation_rejects_wrong_set() -> None:
    with pytest.raises(SystemExit):
        validate_boundary_questions([])
    question = {
        "id": "b01",
        "question": "вопрос",
        "type": "docs",
        "expected": ["alpha"],
        "sources": ["docs/a.md"],
        "section": "S",
        "comment": "",
    }
    with pytest.raises(SystemExit):
        validate_boundary_questions([question] * 5)
