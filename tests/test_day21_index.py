"""Day 21: инварианты нарезки, AST fallback и конверты поиска."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path

import pytest

from app import config
from app.day21_index import (
    Chunk,
    Document,
    Unit,
    _make_chunk,
    assess_context,
    build_indexes,
    chunk_ast,
    chunk_document,
    compute_metrics,
    embedding_text,
    load_corpus,
    parse_java,
    parse_markdown,
    plan_chunks,
)
from app.day21_search import search_documents

pytestmark = pytest.mark.unit


def _doc_id(name: str) -> str:
    return name


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _markdown(name: str = "docs/a.md") -> Document:
    paragraphs = "\n\n".join(
        f"Пункт {index}: Flowable process instance migration and lane semantics. "
        "alpha sequence flow connects BPMN elements; gateway chooses a path."
        for index in range(80)
    )
    raw = f"# Заголовок\n\n{paragraphs}\n\n## Раздел\n\nКороткий текст про Lane.\n"
    return parse_markdown(name, name, raw, _hash(raw))


def _java(name: str = "java/Demo.java") -> Document:
    raw = (
        "package demo;\n\n"
        "import java.util.List;\n\n"
        "/** Demo class. */\n"
        "public class Demo {\n"
        "    private int count;\n\n"
        "    public int run(int value) {\n"
        "        int result = value + count;\n"
        "        return result;\n"
        "    }\n"
        "}\n"
    )
    return parse_java(name, name, raw, _hash(raw))


def _coverage_gaps(document: Document, chunks: list[Chunk]) -> int:
    covered = [False] * len(document.text)
    for chunk in chunks:
        for index in range(max(0, chunk.start), min(len(document.text), chunk.end)):
            covered[index] = True
    return sum(
        1
        for index, char in enumerate(document.text)
        if not covered[index] and not char.isspace()
    )


def _fake_embed(texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for text in texts:
        if "alpha" in text.lower():
            vectors.append([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        else:
            vectors.append([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    return vectors


# --- 1. fixed ---------------------------------------------------------------


def test_fixed_size_step_and_coverage() -> None:
    document = _markdown()
    chunks = chunk_document(document, "fixed")
    assert chunks
    assert all(chunk.chars <= 800 for chunk in chunks)
    assert chunks[0].start == 0
    assert chunks[1].start - chunks[0].start == 700
    assert _coverage_gaps(document, chunks) == 0
    assert all(chunk.strategy == "fixed" for chunk in chunks)
    assert all(chunk.embedded_chars > chunk.chars for chunk in chunks)
    assert all(chunk.chars == len(chunk.text) for chunk in chunks)


# --- 2. structural ----------------------------------------------------------


def test_structural_limits_overlap_and_coverage() -> None:
    long_one = " ".join(f"Слово{i}" for i in range(500)) + "."
    medium = " ".join(f"Ещё{i}" for i in range(180)) + "."
    raw = f"# A\n\n{long_one}\n\n# B\n\n{medium}\n"
    document = parse_markdown("docs/s.md", "docs/s.md", raw, _hash(raw))
    chunks = chunk_document(document, "structural")
    assert all(chunk.chars <= 1200 for chunk in chunks)
    assert all(
        chunk.oversized for chunk in chunks if 800 < chunk.chars <= 1200
    )
    assert _coverage_gaps(document, chunks) == 0
    for left, right in zip(chunks, chunks[1:]):
        if left.section != right.section:
            assert left.end <= right.start or right.end <= left.start
    assert any(chunk.oversized for chunk in chunks)


# --- 3. chunk_id ------------------------------------------------------------


def test_chunk_id_is_stable_64_hex() -> None:
    document = _markdown()
    first = chunk_document(document, "structural")
    second = chunk_document(document, "structural")
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert all(re.fullmatch(r"[0-9a-f]{64}", chunk.chunk_id) for chunk in first)
    assert len({chunk.chunk_id for chunk in first}) == len(first)
    assert all(chunk.occurrence >= 1 for chunk in first)


# --- 4. метрики -------------------------------------------------------------


def test_metrics_boundaries_and_sizes() -> None:
    document = _markdown()
    chunks = chunk_document(document, "fixed")
    metrics = compute_metrics([document], chunks, "fixed")
    assert metrics["chunks"] == len(chunks)
    assert metrics["boundaries"] == len(chunks) - 1
    assert metrics["chars"]["max"] == max(chunk.chars for chunk in chunks)
    assert metrics["chars"]["min"] == min(chunk.chars for chunk in chunks)
    assert metrics["duplicates"] == len(chunks) - len({chunk.text_hash for chunk in chunks})
    assert sum(metrics["breaks"].values()) >= 0


# --- 5. AST -----------------------------------------------------------------


def test_ast_java_separates_imports_and_members() -> None:
    document = _java()
    chunks = chunk_ast(document)
    assert chunks
    assert not any(chunk.parse_error for chunk in chunks)
    assert all(chunk.strategy == "ast_java" for chunk in chunks)
    sections = {chunk.section for chunk in chunks}
    assert "package/imports" in sections
    assert "Demo" in sections
    assert "Demo > run" in sections
    run = next(chunk for chunk in chunks if chunk.section == "Demo > run")
    assert "public int run" in run.text
    assert "return result" in run.text
    imports = next(chunk for chunk in chunks if chunk.section == "package/imports")
    assert "import java.util.List;" in imports.text


# --- 6. AST fallback --------------------------------------------------------


def test_ast_fallback_on_broken_java() -> None:
    broken = "public class Broken { void x( { int y = ; }"
    document = parse_java("java/Broken.java", "java/Broken.java", broken, _hash(broken))
    chunks = chunk_ast(document)
    assert chunks
    assert all(chunk.parse_error for chunk in chunks)
    assert all(chunk.strategy == "ast_java_fallback" for chunk in chunks)


# --- 7. ветка крупного файла ------------------------------------------------


def test_ast_large_file_splits_method_and_repeats_signature() -> None:
    statements = "\n".join(f"        total += {index};" for index in range(2200))
    raw = (
        "public class Big {\n"
        "    public void big() {\n"
        "        int total = 0;\n"
        f"{statements}\n"
        "    }\n"
        "}\n"
    )
    assert len(raw.encode("utf-8")) > 20_000
    document = parse_java("java/Big.java", "java/Big.java", raw, _hash(raw))
    chunks = chunk_ast(document)
    assert len(chunks) > 1
    with_signature = [chunk for chunk in chunks if "void big(" in chunk.text]
    assert len(with_signature) >= 2
    assert _coverage_gaps(document, chunks) == 0


# --- 8. no_context ----------------------------------------------------------


def _chunk(document: Document, text: str, start: int, *, starts_unit: bool) -> Chunk:
    return _make_chunk(
        document,
        text=text,
        start=start,
        end=start + len(text),
        section="S",
        kind="text",
        strategy="fixed",
        params={},
        embedder="test",
        dim=1,
        occurrence={},
        oversized=False,
        parse_error=False,
        starts_unit=starts_unit,
        unit_index=0,
    )


def test_no_context_predicate_is_falsifiable() -> None:
    text = "Заголовок.\n" + " ".join(["слово"] * 80) + " конец."
    document = Document(
        doc_id="d",
        source="s",
        title="T",
        doc_type="docs",
        doc_hash="0" * 64,
        text=text,
        units=[Unit("S", "text", 0, len(text), text)],
    )
    with_header = _chunk(document, text, 0, starts_unit=True)
    without_header = _chunk(document, "обрывок", len(text) - 7, starts_unit=False)
    first = assess_context(document, with_header)
    second = assess_context(document, without_header)
    assert first["no_context"] is False
    assert second["no_context"] is True
    assert "no_header" in second["reasons"]
    assert "short" in second["reasons"]
    assert sum(
        1 for item in (first, second) if item["no_context"]
    ) == 1


# --- 9. три индекса ---------------------------------------------------------


def test_three_indexes_points_equal_chunks(tmp_path: Path) -> None:
    docs = [_markdown("docs/a.md"), _java("java/Demo.java")]
    out = tmp_path / "day21"
    manifest = build_indexes(
        docs,
        out_dir=out,
        embed_fn=_fake_embed,
        dim=8,
        calibrate=False,
        threshold=0.30,
    )
    assert set(manifest["strategies"]) == {"fixed", "structural", "ast_java"}
    assert manifest["embedder"]["dim"] == 8
    assert manifest["strategies"]["ast_java"]["scope"] == "code"
    assert manifest["strategies"]["fixed"]["scope"] == "corpus"
    assert manifest["corpus_hash"]

    from qdrant_client import QdrantClient

    client = QdrantClient(path=str(out / "qdrant"))
    try:
        for strategy, info in manifest["strategies"].items():
            assert info["chunks"] == info["points"]
            assert info["collection"].startswith("day21_")
            count = client.count(collection_name=info["collection"], exact=True).count
            assert count == info["chunks"]
            exported = json.loads((out / "indexes" / f"{strategy}.json").read_text("utf-8"))
            assert len(exported["chunks"]) == info["chunks"]
            assert exported["corpus_hash"] == manifest["corpus_hash"]
    finally:
        client.close()

    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert len(summary) <= 1200
    compare = json.loads((out / "compare.json").read_text(encoding="utf-8"))
    assert compare["corpus"]["corpus_hash"] == manifest["corpus_hash"]
    assert compare["strategies"]["fixed"]["chunks"] == manifest["strategies"]["fixed"]["chunks"]
    assert (out / "metrics.json").is_file()


# --- 10. поиск --------------------------------------------------------------


def test_search_envelopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    empty = asyncio.run(search_documents("Lane", index_dir=tmp_path / "none"))
    assert empty["ok"] is False
    assert empty["error_kind"] == "embedding_unavailable"
    assert empty["results"] == []

    docs = [_markdown("docs/a.md"), _java("java/Demo.java")]
    out = tmp_path / "day21"
    build_indexes(
        docs,
        out_dir=out,
        embed_fn=_fake_embed,
        dim=8,
        calibrate=False,
        threshold=0.30,
    )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        "app.day21_search.openai_embed_texts",
        lambda texts: [[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts],
    )
    found = asyncio.run(search_documents("alpha", k=3, index_dir=out))
    assert found["ok"] is True
    assert 1 <= len(found["results"]) <= 3
    assert found["results"] == sorted(
        found["results"], key=lambda item: item["score"], reverse=True
    )
    for item in found["results"]:
        assert item["score"] >= 0.30
        for field in ("chunk_id", "score", "source", "section", "kind", "text", "chars"):
            assert field in item

    monkeypatch.setattr(
        "app.day21_search.openai_embed_texts",
        lambda texts: [[0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts],
    )
    missed = asyncio.run(search_documents("kubernetes", index_dir=out))
    assert missed["ok"] is True
    assert missed["results"] == []

    monkeypatch.setattr(
        "app.day21_search.openai_embed_texts",
        lambda texts: [[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in texts],
    )
    no_index = asyncio.run(search_documents("alpha", index_dir=tmp_path / "missing"))
    assert no_index["ok"] is False
    assert no_index["error_kind"] == "index_unavailable"


# --- 11. префикс эмбеддинга -------------------------------------------------


def test_embedding_prefix_and_chars() -> None:
    document = _markdown()
    chunk = chunk_document(document, "structural")[0]
    embedded = embedding_text(chunk.title, chunk.section, chunk.text)
    assert chunk.embedded_chars == len(embedded)
    assert embedded.startswith(chunk.title)
    assert chunk.section in embedded.splitlines()[0]
    assert chunk.chars == len(chunk.text)


# --- 12. реальный корпус (если скачан; data/flowable8 в .gitignore) ----------


@pytest.mark.skipif(
    not (config.DAY21_CORPUS_DIR / "manifest.sources.json").is_file(),
    reason="корпус day-21 не скачан (data/flowable8 вне git)",
)
def test_real_corpus_criteria() -> None:
    documents = load_corpus()
    assert len(documents) == 32
    by_type = {
        doc_type: [document for document in documents if document.doc_type == doc_type]
        for doc_type in ("docs", "java", "bpmn")
    }
    assert len(by_type["docs"]) == 6
    assert len(by_type["java"]) == 22
    assert len(by_type["bpmn"]) == 4
    docs_chars = sum(len(document.text) for document in by_type["docs"])
    java_chars = sum(len(document.text) for document in by_type["java"])
    bpmn_chars = sum(len(document.text) for document in by_type["bpmn"])
    assert 33_000 <= docs_chars <= 34_000
    assert java_chars == 29_788
    assert 10_000 <= bpmn_chars <= 15_000
    assert 55_000 <= docs_chars + java_chars + bpmn_chars <= 80_000

    fixed = plan_chunks(documents, "fixed")
    structural = plan_chunks(documents, "structural")
    ast = plan_chunks(documents, "ast_java")
    assert all(chunk.chars <= 800 for chunk in fixed)
    assert all(chunk.chars <= 1200 for chunk in structural)
    assert all(chunk.parse_error is False for chunk in ast)
    assert all(
        next(doc for doc in documents if doc.doc_id == chunk.doc_id).doc_type == "java"
        for chunk in ast
    )
