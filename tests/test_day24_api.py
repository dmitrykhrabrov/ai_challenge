"""День 24: API-поля quotes / quotes_valid / refusal_reason."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.routes.rag as rag_route
import app.main as main_module
from app.api.schemas import RagAskResponse, RagQuote
from app.rag import ask_rag

pytestmark = pytest.mark.unit


@pytest.fixture()
def client() -> TestClient:
    return TestClient(main_module.app)


def _fake_ask(monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake(prompt: str, mode: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"prompt": prompt, "mode": mode, **kwargs})
        return payload

    monkeypatch.setattr(rag_route, "ask_rag", fake)
    return calls


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "answer": "Ответ [1] «alpha beta gamma».",
        "mode": "rag",
        "model": "fake",
        "decision": "answer",
        "sources": [
            {"n": 1, "chunk_id": "c1", "source": "docs/a.md", "section": "S", "score": 0.9}
        ],
        "retrieval": {
            "state": "found",
            "strategy": "structural",
            "k": 5,
            "threshold": 0.3,
            "top1": 0.9,
            "results": [],
        },
        "citations_valid": True,
        "quotes": [
            {
                "n": 1,
                "chunk_id": "c1",
                "source": "docs/a.md",
                "section": "S",
                "quote": "alpha beta gamma",
                "found": True,
                "normalized": False,
                "reason": None,
                "chars": 16,
            }
        ],
        "quotes_valid": True,
        "refusal_reason": None,
        "usage": None,
        "latency_ms": 7,
    }
    payload.update(overrides)
    return payload


def test_rag_quote_schema_fields() -> None:
    quote = RagQuote(
        n=1,
        chunk_id="c1",
        source="docs/a.md",
        section="S",
        quote="alpha beta gamma",
        found=True,
        normalized=False,
        reason=None,
        chars=16,
    )
    assert quote.model_dump()["reason"] is None
    assert RagQuote(
        n=0,
        chunk_id="",
        source="",
        quote="x",
        found=False,
        normalized=False,
        reason="invalid_ref",
        chars=1,
    ).reason == "invalid_ref"


def test_rag_ask_response_defaults_are_additive() -> None:
    response = RagAskResponse(
        answer="a",
        mode="no_rag",
        decision="answer",
        sources=[],
        retrieval=None,
        citations_valid=False,
        usage=None,
        latency_ms=1,
    )
    assert response.quotes == []
    assert response.quotes_valid is False
    assert response.refusal_reason is None


def test_route_passes_quotes_and_flags(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_ask(monkeypatch, _payload())
    response = client.post("/rag/ask", json={"prompt": "q", "mode": "rag"})
    assert response.status_code == 200
    body = response.json()
    assert calls[0]["retrieval_variant"] is None
    assert body["decision"] == "answer"
    assert body["quotes_valid"] is True
    assert body["refusal_reason"] is None
    assert body["sources"][0]["chunk_id"] == "c1"
    assert body["quotes"][0]["quote"] == "alpha beta gamma"
    assert body["quotes"][0]["found"] is True
    assert body["quotes"][0]["reason"] is None


def test_route_passes_refusal_reason(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _payload(
        answer="В найденных чанках этого нет. Уточните, о чём речь: A; B.",
        decision="not_found",
        model=None,
        sources=[],
        citations_valid=False,
        quotes=[],
        quotes_valid=False,
        refusal_reason="below_threshold",
    )
    _fake_ask(monkeypatch, payload)
    response = client.post("/rag/ask", json={"prompt": "q", "mode": "rag"})
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "not_found"
    assert body["refusal_reason"] == "below_threshold"
    assert body["sources"] == []
    assert body["quotes"] == []
    assert body["quotes_valid"] is False


def test_no_rag_route_has_empty_quotes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _payload(
        answer="ответ из памяти",
        mode="no_rag",
        sources=[],
        retrieval=None,
        citations_valid=False,
        quotes=[],
        quotes_valid=False,
        refusal_reason=None,
    )
    _fake_ask(monkeypatch, payload)
    response = client.post("/rag/ask", json={"prompt": "q", "mode": "no_rag"})
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "no_rag"
    assert body["quotes"] == []
    assert body["quotes_valid"] is False
    assert body["retrieval"] is None


def test_real_no_rag_result_has_no_quotes() -> None:
    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return {"model": "fake", "choices": [{"message": {"content": "ответ"}}]}

    result = asyncio.run(ask_rag("вопрос", "no_rag", llm_call=llm))
    assert result["decision"] == "answer"
    assert result["quotes"] == []
    assert result["quotes_valid"] is False
    assert result["refusal_reason"] is None
    assert result["retrieval"] is None


def test_unknown_variant_returns_422(client: TestClient) -> None:
    response = client.post(
        "/rag/ask", json={"prompt": "q", "mode": "rag", "retrieval_variant": "bogus"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid_variant"
