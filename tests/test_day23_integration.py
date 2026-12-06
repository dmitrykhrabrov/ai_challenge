"""День 23: интеграция retrieval-варианта с ask_rag, /rag/ask и схемами."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.routes.rag as rag_route
import app.main as main_module
from app.api.schemas import RagAskRequest, RagRetrieval, RagRetrievalResult
from app.day21_search import search_candidates, search_documents
from app.rag import RAG_K, RAG_STRATEGY, ask_rag, decide

pytestmark = pytest.mark.unit


def _item(chunk_id: str, text: str, score: float | None, *, rerank: float | None = None) -> dict[str, Any]:
    row = {
        "rank": 1,
        "chunk_id": chunk_id,
        "score": score,
        "source": "docs/a.md",
        "section": "S",
        "text": text,
    }
    if rerank is not None:
        row["rerank_score"] = rerank
    return row


def _variant_payload(*, passed: bool = True) -> dict[str, Any]:
    results = [
        _item("c1", "нужный факт", 0.42, rerank=0.9),
        _item("c2", "лексический факт", None, rerank=0.8),
    ]
    return {
        "ok": True,
        "error_kind": None,
        "variant": "hybrid_rewrite",
        "index_version": "structural",
        "k_before": 20,
        "k_after": 5,
        "quotas": {"dense": 10, "lexical": 10},
        "threshold": 0.5,
        "reranker": {"model": "fake", "max_length": 384},
        "rewrite": {"used": True, "text": "fact", "validation": True},
        "pool": [],
        "per_channel": {"dense": [{"rank": 1, "chunk_id": "c1"}], "lexical": [{"rank": 1, "chunk_id": "c2"}]},
        "reranked": 20,
        "filtered": [],
        "rerank_scores": [],
        "rerank_gate": {"threshold": 0.5, "passed": passed, "best_rerank_score": 0.9},
        "results": results if passed else [],
        "duplicates": 0,
        "neighbors": 0,
        "empty_slots": 3 if passed else 5,
        "latency_ms": 7,
    }


def _llm(content: str = "Ответ [1]") -> Any:
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return {"model": "fake", "choices": [{"message": {"content": content}}]}

    return call


def _day22_search() -> dict[str, Any]:
    return {
        "ok": True,
        "strategy": "structural",
        "k": 5,
        "threshold": 0.3,
        "results": [_item("c1", "нужный факт", 0.5)],
        "error_kind": None,
    }


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    return TestClient(main_module.app)


def _fake_ask(monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake(prompt: str, mode: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"prompt": prompt, "mode": mode, **kwargs})
        return payload

    monkeypatch.setattr(rag_route, "ask_rag", fake)
    return calls


def test_request_schema_has_retrieval_variant() -> None:
    body = RagAskRequest(prompt="q", mode="rag", retrieval_variant="hybrid_rewrite")
    assert body.retrieval_variant == "hybrid_rewrite"
    assert RagAskRequest(prompt="q", mode="rag").retrieval_variant is None


def test_retrieval_schema_allows_null_cosine_and_gate() -> None:
    retrieval = RagRetrieval(
        state="found",
        strategy="day23",
        k=5,
        threshold=0.5,
        variant="hybrid_rewrite",
        k_before=20,
        k_after=5,
        quotas={"dense": 10, "lexical": 10},
        per_channel={"dense": [], "lexical": []},
        rerank_gate={"threshold": 0.5, "passed": True, "best_rerank_score": 0.9},
        results=[
            RagRetrievalResult(rank=1, chunk_id="c1", score=None, rerank_score=0.9),
        ],
    )
    assert retrieval.results[0].score is None
    assert retrieval.rerank_gate["passed"] is True


def test_route_passes_variant_and_returns_additive_fields(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "answer": "Ответ [1]",
        "mode": "rag",
        "model": "fake",
        "decision": "answer",
        "sources": [
            {"n": 1, "chunk_id": "c1", "source": "docs/a.md", "section": "S", "score": 0.42}
        ],
        "retrieval": {
            "state": "found",
            "strategy": "day23",
            "k": 5,
            "k_before": 20,
            "k_after": 5,
            "quotas": {"dense": 10, "lexical": 10},
            "threshold": 0.5,
            "top1": 0.42,
            "top2": None,
            "margin": None,
            "error_kind": None,
            "variant": "hybrid_rewrite",
            "per_channel": {"dense": [{"rank": 1, "chunk_id": "c1"}], "lexical": []},
            "rerank_gate": {"threshold": 0.5, "passed": True, "best_rerank_score": 0.9},
            "results": [
                {
                    "rank": 1,
                    "chunk_id": "c1",
                    "score": 0.42,
                    "source": "docs/a.md",
                    "section": "S",
                    "rrf_score": 0.032,
                    "rerank_score": 0.9,
                    "channels": ["dense"],
                }
            ],
        },
        "citations_valid": True,
        "usage": None,
        "latency_ms": 5,
    }
    calls = _fake_ask(monkeypatch, payload)
    response = client.post(
        "/rag/ask",
        json={"prompt": "q", "mode": "rag", "retrieval_variant": "hybrid_rewrite"},
    )
    assert response.status_code == 200
    body = response.json()
    assert calls == [{"prompt": "q", "mode": "rag", "retrieval_variant": "hybrid_rewrite"}]
    assert body["retrieval"]["variant"] == "hybrid_rewrite"
    assert body["retrieval"]["k_before"] == 20
    assert body["retrieval"]["k_after"] == 5
    assert body["retrieval"]["threshold"] == 0.5
    assert body["retrieval"]["rerank_gate"]["passed"] is True
    assert body["retrieval"]["per_channel"]["dense"]
    first = body["retrieval"]["results"][0]
    assert first["score"] == 0.42
    assert first["rrf_score"] == 0.032
    assert first["rerank_score"] == 0.9


def test_route_unknown_variant_is_422_without_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_ask(monkeypatch, {"answer": "", "mode": "rag", "decision": "unavailable"})
    response = client.post(
        "/rag/ask", json={"prompt": "q", "mode": "rag", "retrieval_variant": "bogus"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_variant"
    assert calls == []


def test_route_without_variant_keeps_day22_default(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "answer": "Ответ [1]",
        "mode": "rag",
        "model": "fake",
        "decision": "answer",
        "sources": [],
        "retrieval": {
            "state": "found",
            "strategy": "structural",
            "k": 5,
            "threshold": 0.3,
            "top1": 0.5,
            "top2": None,
            "margin": None,
            "error_kind": None,
            "results": [],
        },
        "citations_valid": False,
        "usage": None,
        "latency_ms": 1,
    }
    calls = _fake_ask(monkeypatch, payload)
    response = client.post("/rag/ask", json={"prompt": "q", "mode": "rag"})
    assert response.status_code == 200
    assert calls[0]["retrieval_variant"] is None
    assert response.json()["retrieval"]["strategy"] == "structural"


def test_route_maps_retrieval_error_without_500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "answer": "Поиск недоступен (reranker_unavailable).",
        "mode": "rag",
        "model": None,
        "decision": "unavailable",
        "sources": [],
        "retrieval": {
            "state": "error",
            "strategy": "day23",
            "variant": "vector_filter",
            "k": 5,
            "k_before": 20,
            "k_after": 5,
            "threshold": None,
            "top1": None,
            "top2": None,
            "margin": None,
            "error_kind": "reranker_unavailable",
            "results": [],
        },
        "citations_valid": False,
        "usage": None,
        "latency_ms": 2,
    }
    _fake_ask(monkeypatch, payload)
    response = client.post(
        "/rag/ask",
        json={"prompt": "q", "mode": "rag", "retrieval_variant": "vector_filter"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "unavailable"
    assert body["retrieval"]["state"] == "error"
    assert body["retrieval"]["error_kind"] == "reranker_unavailable"


def test_ask_rag_without_variant_does_not_touch_variant_fn() -> None:
    called: list[int] = []

    async def variant_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        called.append(1)
        raise AssertionError("без retrieval_variant вариант дня 23 не вызывается")

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _day22_search()

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm(),
            search_fn=search_fn,
            variant_fn=variant_fn,
        )
    )
    assert called == []
    assert result["retrieval"]["strategy"] == "structural"
    # День 24: ссылка без подтверждённой цитаты — uncertain, не answer.
    assert result["decision"] == "uncertain"
    assert result["sources"][0]["chunk_id"] == "c1"
    assert result["retrieval"]["k"] == RAG_K


def test_ask_rag_variant_end_to_end_with_citations() -> None:
    async def variant_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["variant"] == "hybrid_rewrite"
        assert kwargs["k_before"] == 20 and kwargs["k_after"] == 5
        return _variant_payload()

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm("Ответ [1]"),
            variant_fn=variant_fn,
            retrieval_variant="hybrid_rewrite",
        )
    )
    # День 24: ссылка без подтверждённой цитаты — uncertain, не answer.
    assert result["decision"] == "uncertain"
    assert result["sources"] and result["sources"][0]["chunk_id"] == "c1"
    retrieval = result["retrieval"]
    assert retrieval["variant"] == "hybrid_rewrite"
    assert retrieval["k_before"] == 20 and retrieval["k_after"] == 5
    assert retrieval["rerank_gate"]["passed"] is True
    assert retrieval["per_channel"]["dense"]
    scores = [item["score"] for item in retrieval["results"]]
    assert None in scores  # чисто лексический кандидат: score null, не 0
    assert retrieval["results"][0]["rerank_score"] == 0.9


def test_ask_rag_lexical_only_citation_has_null_cosine() -> None:
    async def variant_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _variant_payload()

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm("Ответ [2]"),
            variant_fn=variant_fn,
            retrieval_variant="hybrid_rewrite",
        )
    )
    # День 24: ссылка без подтверждённой цитаты — uncertain, не answer.
    assert result["decision"] == "uncertain"
    assert result["sources"][0]["chunk_id"] == "c2"
    assert result["sources"][0]["score"] is None  # не 0.0


def test_ask_rag_variant_unavailable_and_vector_alive() -> None:
    async def variant_fn(query: str, **kwargs: Any) -> dict[str, Any]:
        if kwargs["variant"] == "vector_filter":
            return {
                "ok": False,
                "error_kind": "reranker_unavailable",
                "error": "нет модели",
                "variant": "vector_filter",
                "index_version": "structural",
                "k_before": 20,
                "k_after": 5,
                "results": [],
            }
        return _variant_payload()

    failed = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm(),
            variant_fn=variant_fn,
            retrieval_variant="vector_filter",
        )
    )
    assert failed["decision"] == "unavailable"
    assert failed["retrieval"]["error_kind"] == "reranker_unavailable"
    assert failed["sources"] == []


def test_decide_rerank_gate_has_no_cosine_uncertain() -> None:
    gate_pass = {"threshold": 0.5, "passed": True, "best_rerank_score": 0.9}
    gate_fail = {"threshold": 0.5, "passed": False, "best_rerank_score": 0.2}
    results = [_item("c1", "text", 0.01)]

    assert decide(ok=True, results=results, top1=0.01, cited=True, rerank_gate=gate_pass) == "answer"
    assert (
        decide(ok=True, results=results, top1=0.01, cited=False, rerank_gate=gate_pass)
        == "uncertain"
    )
    assert decide(ok=True, results=results, top1=0.9, cited=True, rerank_gate=gate_fail) == "not_found"
    # Без gate поведение дня 22 не меняется.
    assert decide(ok=True, results=results, top1=0.01, cited=True) == "uncertain"


def test_ask_rag_routed_without_p2_is_unavailable_without_import() -> None:
    """P1 не зависит от app.retrieval: routed без инжекции — явная ошибка."""
    import ast

    import app.rag as rag_module

    tree = ast.parse(inspect.getsource(rag_module))
    p2_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.retrieval"):
            p2_imports.append(node.module or "")
        if isinstance(node, ast.Import):
            p2_imports.extend(alias.name for alias in node.names if alias.name.startswith("app.retrieval"))
    assert p2_imports == []
    called: list[int] = []

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        called.append(1)
        return _day22_search()

    result = asyncio.run(
        ask_rag(
            "вопрос",
            "rag",
            llm_call=_llm(),
            search_fn=search_fn,
            retrieval="routed",
        )
    )
    assert called == []
    assert result["decision"] == "unavailable"
    assert result["retrieval"]["error_kind"] == "invalid_variant"
    assert "P2" in result["answer"]
    assert result["sources"] == []


def test_default_strategy_and_search_documents_contract_unchanged() -> None:
    assert RAG_STRATEGY == "structural"
    assert RAG_K == 5
    document_params = list(inspect.signature(search_documents).parameters)
    assert document_params == ["query", "k", "strategy", "index_dir"]
    candidate_params = inspect.signature(search_candidates).parameters
    assert candidate_params["k"].default == 10
    assert "limit" not in document_params
    # Пул 20 — отдельный путь дня 23, публичный k<=10 не расширялся.
    from app.day21_search import _run_search

    assert "min(10" in inspect.getsource(_run_search)
