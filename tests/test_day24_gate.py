"""День 24: гейт релевантности — отказ до вызова LLM."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.rag import UNCERTAIN_TOP1, ask_rag

pytestmark = pytest.mark.unit


def _item(
    chunk_id: str,
    score: float,
    text: str,
    *,
    source: str = "docs/a.md",
    section: str = "S",
) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "score": score,
        "source": source,
        "section": section,
        "text": text,
        "chars": len(text),
    }


def _search(*items: dict[str, Any], ok: bool = True) -> dict[str, Any]:
    return {
        "ok": ok,
        "error_kind": None if ok else "embedding_unavailable",
        "error": None if ok else "поиск недоступен: не задан OPENAI_API_KEY",
        "strategy": "structural",
        "k": 5,
        "threshold": 0.3,
        "results": list(items) if ok else [],
    }


def _llm(content: str, calls: list[dict[str, Any]] | None = None):
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        if calls is not None:
            calls.append({"messages": messages, **kwargs})
        return {
            "model": "deepseek-flash",
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    return call


def _run(result: dict[str, Any], *, search: dict[str, Any] | None = None, content: str = "Ответ."):
    calls: list[dict[str, Any]] = []

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert search is not None
        return search

    answer = asyncio.run(
        ask_rag("вопрос", "rag", llm_call=_llm(content, calls), search_fn=search_fn)
    )
    return answer, calls


def test_unavailable_does_not_call_llm() -> None:
    result, calls = _run({}, search=_search(ok=False))
    assert result["decision"] == "unavailable"
    assert result["refusal_reason"] is None
    assert calls == []
    assert result["quotes"] == []
    assert result["quotes_valid"] is False


def test_empty_results_refuse_with_generic_clarification() -> None:
    result, calls = _run({}, search=_search())
    assert result["decision"] == "not_found"
    assert result["refusal_reason"] == "empty_results"
    assert calls == []
    assert result["sources"] == [] and result["quotes"] == []
    assert "В найденных чанках этого нет" in result["answer"]
    assert "Уточните, о каком разделе, классе или процессе речь" in result["answer"]


def test_top1_below_threshold_refuses_without_llm() -> None:
    search = _search(
        _item("c1", UNCERTAIN_TOP1 - 0.01, "alpha beta gamma", section="A"),
        _item("c2", 0.30, "delta epsilon zeta", section="B"),
    )
    result, calls = _run({}, search=search)
    assert result["decision"] == "not_found"
    assert result["refusal_reason"] == "below_threshold"
    assert calls == []
    assert result["sources"] == [] and result["quotes"] == []
    assert result["citations_valid"] is False
    assert result["quotes_valid"] is False
    # Выдача остаётся найденной: причина отказа видна в retrieval.
    assert result["retrieval"]["state"] == "found"
    assert result["retrieval"]["top1"] == pytest.approx(0.39)
    assert "Уточните, о чём речь:" in result["answer"]


def test_top1_at_threshold_calls_llm_once() -> None:
    search = _search(
        _item("c1", UNCERTAIN_TOP1, "alpha beta gamma", section="A", source="docs/a.md"),
    )
    result, calls = _run(
        {},
        search=search,
        content="Ответ [1] «alpha beta gamma».",
    )
    assert result["decision"] == "answer"
    assert result["refusal_reason"] is None
    assert len(calls) == 1
    assert result["quotes"][0]["found"] is True
    assert result["quotes_valid"] is True


def test_rerank_gate_failed_refuses_without_llm() -> None:
    calls: list[dict[str, Any]] = []

    async def variant_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "variant": "hybrid_rewrite",
            "k_before": 20,
            "k_after": 5,
            "quotas": {},
            "threshold": 0.5,
            "results": [_item("c1", 0.42, "alpha beta gamma")],
            "rerank_gate": {"threshold": 0.5, "passed": False},
            "per_channel": {},
            "latency_ms": 1,
        }

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm("Ответ.", calls),
            variant_fn=variant_fn,
            retrieval_variant="hybrid_rewrite",
        )
    )
    assert result["decision"] == "not_found"
    assert result["refusal_reason"] == "rerank_gate"
    assert calls == []
    assert result["sources"] == [] and result["quotes"] == []


def test_hybrid_rewrite_low_cosine_is_not_judge() -> None:
    calls: list[dict[str, Any]] = []

    async def variant_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "variant": "hybrid_rewrite",
            "k_before": 20,
            "k_after": 5,
            "quotas": {},
            "threshold": 0.5,
            "results": [_item("c1", 0.01, "alpha beta gamma")],
            "rerank_gate": {"threshold": 0.5, "passed": True, "best_rerank_score": 0.9},
            "per_channel": {},
            "latency_ms": 1,
        }

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm("Ответ [1] «alpha beta gamma».", calls),
            variant_fn=variant_fn,
            retrieval_variant="hybrid_rewrite",
        )
    )
    assert len(calls) == 1
    assert result["decision"] == "answer"
    assert result["retrieval"]["top1"] == pytest.approx(0.01)


def test_clarification_topics_are_section_with_source_fallback_up_to_three() -> None:
    search = _search(
        _item("c1", 0.30, "one", section="A"),
        _item("c2", 0.29, "two", section="A"),
        _item("c3", 0.28, "three", section="", source="docs/fallback.md"),
        _item("c4", 0.27, "four", section="B"),
        _item("c5", 0.26, "five", section="C"),
        _item("c6", 0.25, "six", section="D"),
    )
    result, calls = _run({}, search=search)
    assert calls == []
    answer = result["answer"]
    assert "Уточните, о чём речь: A; docs/fallback.md; B." in answer
    assert "C" not in answer.split("Уточните, о чём речь:", 1)[1]
