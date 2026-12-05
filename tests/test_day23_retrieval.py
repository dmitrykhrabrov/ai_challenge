"""День 23: варианты retrieval, dense-пул 20, RRF, порог и отказы."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

import pytest

from app import config, day23_rerank
from app.day21_index import EmbeddingUnavailable
from app.day23_retrieval import (
    VARIANTS,
    index_hash,
    quotas_for,
    rrf_fuse,
    search_pool,
    search_variant,
)

pytestmark = pytest.mark.unit


def _item(
    chunk_id: str,
    text: str,
    score: float | None,
    *,
    source: str = "docs/a.md",
    section: str = "S",
    rank: int | None = None,
    **extra: Any,
) -> dict[str, Any]:
    row = {
        "chunk_id": chunk_id,
        "score": score,
        "source": source,
        "section": section,
        "text": text,
        "chars": len(text),
    }
    if rank is not None:
        row["rank"] = rank
    row.update(extra)
    return row


class FakeReranker:
    """Детерминированный реранкер: logits → sigmoid, без torch и сети."""

    def __init__(self, logits: list[float] | None = None) -> None:
        self.logits = list(logits or [2.0, 1.0, 0.0, -1.0, -2.0])
        self.calls: list[int] = []
        self.queries: list[str] = []
        self.passages: list[str] = []

    def score_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        self.calls.append(len(pairs))
        self.queries.extend(pair[0] for pair in pairs)
        self.passages.extend(pair[1] for pair in pairs)
        values = []
        for index in range(len(pairs)):
            logit = self.logits[index] if index < len(self.logits) else self.logits[-1]
            values.append(1.0 / (1.0 + math.exp(-logit)))
        return {
            "scores": values,
            "truncated": 0,
            "max_tokens": 10,
            "load_ms": 0,
            "score_ms": 1,
        }

    def meta(self) -> dict[str, Any]:
        return {
            "model": "fake-cross-encoder",
            "max_length": 384,
            "batch": 20,
            "threads": 8,
            "device": "cpu",
        }


def _dense_factory(
    calls: list[dict[str, Any]],
    *,
    count: int = 20,
    texts: dict[int, str] | None = None,
) -> Any:
    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        calls.append({"query": query, "index": index_version, "limit": limit})
        rows = []
        for index in range(limit):
            text = (texts or {}).get(index, f"text {index}")
            rows.append(_item(f"d{index:02d}", text, round(0.95 - index * 0.01, 6)))
        return {
            "ok": True,
            "index_version": index_version,
            "limit": limit,
            "results": rows,
            "corpus_hash": "corpus",
            "index_hash": f"idx-{index_version}",
        }

    return dense


def _lexical_factory(calls: list[dict[str, Any]], rows: list[dict[str, Any]] | None = None) -> Any:
    def lexical(
        query: str,
        *,
        index_version: str,
        limit: int,
        db_path: Any = None,
    ) -> dict[str, Any]:
        calls.append({"query": query, "index": index_version, "limit": limit})
        return {
            "ok": True,
            "index_version": index_version,
            "results": list(rows or []),
            "empty_query": False,
        }

    return lexical


def test_quotas_and_variants_contract() -> None:
    assert VARIANTS == ("vector", "vector_filter", "hybrid", "hybrid_rewrite")
    assert quotas_for("vector") == {"dense": 20, "lexical": 0}
    assert quotas_for("vector_filter") == {"dense": 20, "lexical": 0}
    assert quotas_for("hybrid") == {"dense": 10, "lexical": 10}
    assert quotas_for("hybrid_rewrite") == {"dense": 10, "lexical": 10}


def test_vector_uses_20_dense_and_never_reranks() -> None:
    dense_calls: list[dict[str, Any]] = []
    reranker = FakeReranker()

    async def run() -> dict[str, Any]:
        return await search_variant(
            "query",
            variant="vector",
            dense_fn=_dense_factory(dense_calls),
            reranker=reranker,
        )

    payload = asyncio.run(run())
    assert payload["ok"] is True
    assert dense_calls == [{"query": "query", "index": "structural", "limit": 20}]
    assert payload["k_before"] == 20 and payload["k_after"] == 5
    assert payload["quotas"] == {"dense": 20, "lexical": 0}
    assert len(payload["pool"]) == 20
    assert len(payload["results"]) == 5
    assert [item["rank"] for item in payload["results"]] == [1, 2, 3, 4, 5]
    assert payload["reranked"] == 0
    assert payload["rerank_gate"] is None
    assert payload["threshold"] is None
    assert reranker.calls == []
    assert payload["per_channel"]["dense"]
    assert "lexical" not in payload["per_channel"]
    assert all(item["score"] is not None for item in payload["results"])


def test_vector_filter_reranks_all_candidates_and_keeps_cosine_separate() -> None:
    dense_calls: list[dict[str, Any]] = []
    reranker = FakeReranker([2.0, 2.0, 2.0, -2.0, -2.0])

    async def run() -> dict[str, Any]:
        return await search_variant(
            "query",
            variant="vector_filter",
            dense_fn=_dense_factory(dense_calls),
            reranker=reranker,
            threshold=0.5,
            translation_result={"ok": True, "used": True, "text": "english query"},
        )

    payload = asyncio.run(run())
    assert dense_calls == [{"query": "query", "index": "structural", "limit": 20}]
    assert reranker.calls == [20]
    assert set(reranker.queries) == {"english query"}  # в реранкер — перевод
    assert payload["ok"] is True
    assert payload["rerank_query"] == "english query"
    assert payload["rerank_query_source"] == "translation"
    assert payload["rewrite"]["used"] is False  # это не retrieval-rewrite
    assert payload["threshold"] == 0.5
    assert payload["reranked"] == 20
    assert len(payload["rerank_scores"]) == 20
    assert len(payload["results"]) == 3  # прошли порог 0.5 только первые три
    assert payload["rerank_gate"]["passed"] is True
    assert payload["rerank_gate"]["threshold"] == 0.5
    assert payload["empty_slots"] == 2
    assert payload["reranker"]["truncated"] == 0
    assert payload["rerank_score_ms"] == 1
    assert payload["rerank_load_ms"] == 0
    assert len(payload["per_channel"]["dense"]) == 20
    rerank_channel = payload["per_channel"]["rerank"]
    assert len(rerank_channel) == 20
    assert all(
        {"rank", "chunk_id", "rerank_score", "passed"} <= set(item)
        for item in rerank_channel
    )
    assert sum(1 for item in rerank_channel if item["passed"]) == 3
    reasons = {item["reason"] for item in payload["filtered"]}
    assert "below_threshold" in reasons
    for item in payload["results"]:
        assert item["score"] is not None
        assert item["score"] != item["rerank_score"] or item["score"] is None
        assert 0.5 <= item["rerank_score"] <= 1.0


def test_hybrid_rrf_order_and_score_contract() -> None:
    dense_calls: list[dict[str, Any]] = []
    lexical_calls: list[dict[str, Any]] = []

    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        dense_calls.append({"limit": limit})
        return {
            "ok": True,
            "results": [
                _item("c1", "dense only", 0.90),
                _item("c2", "both channels", 0.80),
            ],
        }

    lexical = _lexical_factory(
        lexical_calls,
        [
            _item("c2", "both channels", -1.0),
            _item("c3", "lexical only", -2.0),
        ],
    )

    async def run() -> dict[str, Any]:
        return await search_variant(
            "query", variant="hybrid", dense_fn=dense, lexical_fn=lexical
        )

    payload = asyncio.run(run())
    assert dense_calls == [{"limit": 10}]
    assert lexical_calls == [{"query": "query", "index": "structural", "limit": 10}]
    assert [item["chunk_id"] for item in payload["results"]] == ["c2", "c1", "c3"]
    by_id = {item["chunk_id"]: item for item in payload["results"]}
    assert by_id["c1"]["score"] == 0.9
    assert by_id["c2"]["score"] == 0.8
    assert by_id["c3"]["score"] is None  # чисто лексический кандидат
    assert by_id["c2"]["channels"] == ["dense", "lexical"]
    expected_c2 = round(1 / 61 + 1 / 62, 6)
    assert by_id["c2"]["rrf_score"] == expected_c2
    assert by_id["c2"]["rrf_score"] > by_id["c1"]["rrf_score"]
    assert payload["rerank_gate"] is None
    assert payload["threshold"] is None
    assert set(payload["per_channel"]) == {"dense", "lexical"}


def test_rrf_dedupes_and_tie_breaks_by_chunk_id() -> None:
    merged = rrf_fuse(
        [_item("b", "x", 0.1), _item("a", "y", 0.2)],
        [_item("a", "y", -1.0), _item("b", "x", -1.0)],
        limit=5,
    )
    assert [item["chunk_id"] for item in merged] == ["a", "b"]
    assert all(item["channels"] == ["dense", "lexical"] for item in merged)


def test_hybrid_without_lexical_hits_is_partial_not_error() -> None:
    dense_calls: list[dict[str, Any]] = []
    lexical_calls: list[dict[str, Any]] = []
    lexical = _lexical_factory(lexical_calls, [])

    async def run() -> dict[str, Any]:
        return await search_variant(
            "query",
            variant="hybrid",
            dense_fn=_dense_factory(dense_calls, count=10),
            lexical_fn=lexical,
        )

    payload = asyncio.run(run())
    assert payload["ok"] is True
    assert payload["partial"] is True
    assert len(payload["results"]) == 5
    assert payload["per_channel"]["lexical"] == []


def test_lexical_error_is_not_silently_dense_only() -> None:
    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        return {"ok": True, "results": [_item("d1", "x", 0.9)]}

    def lexical(query: str, *, index_version: str, limit: int, db_path: Any = None) -> dict[str, Any]:
        return {"ok": False, "error_kind": "lexical_unavailable", "error": "нет таблицы"}

    payload = asyncio.run(
        search_variant("query", variant="hybrid", dense_fn=dense, lexical_fn=lexical)
    )
    assert payload["ok"] is False
    assert payload["error_kind"] == "lexical_unavailable"
    assert payload["results"] == []


def test_hybrid_rewrite_calls_llm_once_and_reuses_result() -> None:
    dense_calls: list[dict[str, Any]] = []
    lexical_calls: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []

    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        calls.append({"messages": messages, **kwargs})
        return {
            "model": "fake",
            "choices": [
                {"message": {"content": '["type of conditionExpression in SequenceFlow"]'}}
            ],
        }

    async def run() -> dict[str, Any]:
        return await search_variant(
            "Какой тип у поля conditionExpression в SequenceFlow?",
            variant="hybrid_rewrite",
            dense_fn=_dense_factory(dense_calls),
            lexical_fn=_lexical_factory(
                lexical_calls,
                [_item(f"l{index:02d}", f"lex {index}", -1.0 - index) for index in range(10)],
            ),
            reranker=reranker,
            rewrite_llm=llm,
            rewrite_vocabulary=frozenset(),
            threshold=0.5,
        )

    reranker = FakeReranker()
    payload = asyncio.run(run())
    assert len(calls) == 1
    assert payload["rewrite"]["used"] is True
    assert payload["rewrite"]["validation"] is True
    assert payload["rerank_query_source"] == "rewrite"
    assert set(reranker.queries) == {payload["rewrite"]["text"]}
    assert dense_calls[0]["query"] == payload["rewrite"]["text"]
    assert lexical_calls[0]["query"] == payload["rewrite"]["text"]
    assert payload["threshold"] == 0.5
    assert payload["reranked"] == 20

    # Второй индекс/канал получает тот же rewrite: LLM больше не зовётся.
    asyncio.run(
        search_variant(
            "Какой тип у поля conditionExpression в SequenceFlow?",
            variant="hybrid_rewrite",
            dense_fn=_dense_factory(dense_calls),
            lexical_fn=_lexical_factory(lexical_calls),
            reranker=FakeReranker(),
            rewrite_llm=llm,
            rewrite_result=payload["rewrite"] | {"ok": True},
            rewrite_vocabulary=frozenset(),
        )
    )
    assert len(calls) == 1


def test_rewrite_is_not_applied_to_other_variants() -> None:
    calls: list[int] = []

    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        calls.append(1)
        raise AssertionError("rewrite не должен вызываться")

    dense_calls: list[dict[str, Any]] = []
    lexical_calls: list[dict[str, Any]] = []

    for variant in ("vector", "hybrid"):
        payload = asyncio.run(
            search_variant(
                "query",
                variant=variant,
                rewrite="on",
                dense_fn=_dense_factory(dense_calls),
                lexical_fn=_lexical_factory(lexical_calls),
                rewrite_llm=llm,
            )
        )
        assert payload["ok"] is True
        assert payload["rewrite"]["used"] is False
    assert calls == []
    assert dense_calls[0]["query"] == "query"


def test_rewrite_off_keeps_original_even_for_hybrid_rewrite() -> None:
    dense_calls: list[dict[str, Any]] = []
    lexical_calls: list[dict[str, Any]] = []
    reranker = FakeReranker()

    payload = asyncio.run(
        search_variant(
            "query",
            variant="hybrid_rewrite",
            rewrite="off",
            dense_fn=_dense_factory(dense_calls),
            lexical_fn=_lexical_factory(lexical_calls),
            reranker=reranker,
        )
    )
    assert payload["rewrite"]["used"] is False
    assert payload["rerank_query"] == "query"
    assert payload["rerank_query_source"] == "original"
    assert set(reranker.queries) == {"query"}
    assert dense_calls[0]["query"] == "query"


def test_invalid_inputs_are_envelopes_not_exceptions() -> None:
    empty = asyncio.run(search_variant("  ", variant="vector"))
    assert empty["ok"] is False and empty["error_kind"] == "invalid_query"

    bad_variant = asyncio.run(search_variant("query", variant="bogus"))
    assert bad_variant["ok"] is False and bad_variant["error_kind"] == "invalid_variant"

    bad_index = asyncio.run(
        search_variant("query", variant="vector", index_version="ast_java")
    )
    assert bad_index["ok"] is False and bad_index["error_kind"] == "invalid_index"


def test_vector_filter_translation_unavailable_is_explicit_error() -> None:
    dense_calls: list[dict[str, Any]] = []
    reranker = FakeReranker()

    payload = asyncio.run(
        search_variant(
            "query",
            variant="vector_filter",
            dense_fn=_dense_factory(dense_calls),
            reranker=reranker,
            translation_result={
                "ok": False,
                "error_kind": "rewrite_unavailable",
                "error": "LLM недоступна",
            },
        )
    )
    assert payload["ok"] is False
    assert payload["error_kind"] == "rewrite_unavailable"
    assert payload["results"] == []
    assert reranker.calls == []  # русского запроса в реранкер нет


def test_vector_filter_rewrite_off_is_ab_control() -> None:
    dense_calls: list[dict[str, Any]] = []
    reranker = FakeReranker()

    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("rewrite off не должен звать LLM")

    payload = asyncio.run(
        search_variant(
            "query",
            variant="vector_filter",
            rewrite="off",
            dense_fn=_dense_factory(dense_calls),
            reranker=reranker,
            rewrite_llm=llm,
        )
    )
    assert payload["ok"] is True
    assert payload["rerank_query"] == "query"
    assert payload["rerank_query_source"] == "original"
    assert set(reranker.queries) == {"query"}


def test_dense_error_propagates_without_rerank() -> None:
    async def dense(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        return {"ok": False, "error_kind": "embedding_unavailable", "error": "нет ключа"}

    payload = asyncio.run(
        search_variant(
            "query",
            variant="vector_filter",
            dense_fn=dense,
            translation_result={"ok": True, "used": True, "text": "english"},
        )
    )
    assert payload["ok"] is False
    assert payload["error_kind"] == "embedding_unavailable"
    assert payload["pool"] == []


def test_search_pool_maps_exceptions() -> None:
    async def raising(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        raise RuntimeError("boom")

    payload = asyncio.run(search_pool("query", dense_fn=raising))
    assert payload["ok"] is False
    assert payload["error_kind"] == "search_failed"

    payload = asyncio.run(search_pool("   ", dense_fn=raising))
    assert payload["error_kind"] == "invalid_query"

    async def embedding(query: str, *, index_version: str, limit: int) -> dict[str, Any]:
        raise EmbeddingUnavailable("нет ключа")

    payload = asyncio.run(search_pool("query", dense_fn=embedding))
    assert payload["error_kind"] == "embedding_unavailable"


@pytest.mark.skipif(
    not (Path(config.DAY21_INDEXES_DIR) / "structural.json").is_file(),
    reason="нет data/day21/indexes — сначала собирается индекс дня 21",
)
def test_index_hash_is_stable() -> None:
    first = index_hash("structural")
    assert first and first == index_hash("structural")
    assert len(first) == 16
