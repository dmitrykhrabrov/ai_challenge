"""День 25: схемы и HTTP-контракт чата."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.api.routes.chat_rag as chat_rag_route
import app.main as main_module
from app.api.schemas import (
    ChatRagHistoryTurn,
    ChatRagRequest,
    ChatRagResponse,
)
from app.day25_chat import normalize_session_id

pytestmark = pytest.mark.unit


@pytest.fixture()
def client() -> TestClient:
    return TestClient(main_module.app)


def _sources() -> list[dict[str, Any]]:
    return [
        {
            "n": 1,
            "chunk_id": "c1",
            "source": "SequenceFlow.java",
            "section": "conditionExpression",
            "score": 0.9,
        }
    ]


def _retrieval() -> dict[str, Any]:
    return {
        "state": "found",
        "strategy": "structural",
        "k": 5,
        "threshold": 0.3,
        "top1": 0.9,
        "results": [],
    }


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": "d25-api",
        "turn": 2,
        "turn_kind": "rag",
        "answer": "Ответ [1].",
        "decision": "answer",
        "sources": _sources(),
        "quotes": [],
        "restored_question": "Какой метод SequenceFlow возвращает conditionExpression?",
        "ambiguous": False,
        "candidates": [],
        "used_turns": [1],
        "retrieval": _retrieval(),
        "refusal_reason": None,
        "latency_ms": 12,
        "usage": {"total_tokens": 15},
        "restoration_status": "ok",
    }
    payload.update(overrides)
    return payload


def _fake_run_turn(monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    async def fake(session_id: str | None, prompt: str, **kwargs: Any) -> dict[str, Any]:
        calls.append((session_id, prompt, kwargs))
        return payload

    monkeypatch.setattr(chat_rag_route, "run_turn", fake)
    return calls


# --- схемы -----------------------------------------------------------------


def test_request_requires_non_empty_prompt() -> None:
    with pytest.raises(ValidationError):
        ChatRagRequest(prompt="")
    request = ChatRagRequest(prompt="q")
    assert request.session_id is None


def test_response_defaults_are_additive() -> None:
    response = ChatRagResponse(
        session_id="s",
        turn=1,
        turn_kind="rag",
        answer="a",
        decision="not_found",
        restored_question="q",
        latency_ms=1,
    )
    assert response.sources == []
    assert response.quotes == []
    assert response.candidates == []
    assert response.used_turns == []
    assert response.ambiguous is False
    assert response.refusal_reason is None


def test_history_turn_defaults() -> None:
    turn = ChatRagHistoryTurn(turn=1, user="u", assistant="a")
    assert turn.sources == []
    assert turn.restored_question == ""
    assert turn.decision is None
    assert turn.turn_kind == "rag"


# --- POST /rag/chat --------------------------------------------------------


def test_post_rag_chat_returns_contract(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_run_turn(monkeypatch, _payload())
    response = client.post(
        "/rag/chat",
        json={"session_id": "d25-api", "prompt": "А какой метод его возвращает?"},
    )
    assert response.status_code == 200
    body = response.json()
    assert calls == [("d25-api", "А какой метод его возвращает?", {})]
    assert body["session_id"] == "d25-api"
    assert body["turn"] == 2
    assert body["turn_kind"] == "rag"
    assert body["decision"] == "answer"
    assert body["sources"][0]["chunk_id"] == "c1"
    assert body["restored_question"].startswith("Какой метод")
    assert body["used_turns"] == [1]
    assert body["retrieval"]["state"] == "found"
    assert body["latency_ms"] == 12


def test_post_without_session_id_returns_generated(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_run_turn(monkeypatch, _payload(session_id="chat-generated"))
    response = client.post("/rag/chat", json={"prompt": "q"})
    assert response.status_code == 200
    assert response.json()["session_id"] == "chat-generated"


def test_empty_prompt_is_422(client: TestClient) -> None:
    response = client.post("/rag/chat", json={"session_id": "s", "prompt": ""})
    assert response.status_code == 422


def test_clarification_turn_kind_and_candidates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_run_turn(
        monkeypatch,
        _payload(
            turn_kind="clarification",
            decision="not_found",
            answer="Уточните, о чём речь.",
            sources=[],
            retrieval=None,
            refusal_reason="ambiguous_question",
            ambiguous=True,
            candidates=["метод getConditionExpression", "поле conditionExpression"],
        ),
    )
    response = client.post("/rag/chat", json={"prompt": "А какой метод?"})
    assert response.status_code == 200
    body = response.json()
    assert body["turn_kind"] == "clarification"
    assert body["decision"] == "not_found"
    assert body["sources"] == []
    assert body["ambiguous"] is True
    assert len(body["candidates"]) == 2
    assert body["refusal_reason"] == "ambiguous_question"


def test_unavailable_is_a_turn_with_reason(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_run_turn(
        monkeypatch,
        _payload(
            turn_kind="rag",
            decision="unavailable",
            answer="Поиск недоступен.",
            sources=[],
            retrieval={
                "state": "error",
                "strategy": "structural",
                "k": 5,
                "error_kind": "search_failed",
                "results": [],
            },
            refusal_reason="unavailable",
        ),
    )
    response = client.post("/rag/chat", json={"prompt": "q"})
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "unavailable"
    assert body["sources"] == []
    assert body["refusal_reason"] == "unavailable"


# --- GET /rag/chat/history -------------------------------------------------


def test_history_endpoint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_history(session_id: str, **kwargs: Any) -> dict[str, Any]:
        assert session_id == "d25-api"
        return {
            "session_id": "d25_api",
            "turns": [
                {
                    "turn": 1,
                    "user": "u",
                    "assistant": "a",
                    "sources": _sources(),
                    "restored_question": "r",
                    "decision": "answer",
                    "refusal_reason": None,
                    "turn_kind": "rag",
                    "candidates": [],
                }
            ],
        }

    monkeypatch.setattr(chat_rag_route, "chat_history", fake_history)
    response = client.get("/rag/chat/history", params={"session_id": "d25-api"})
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "d25_api"
    assert len(body["turns"]) == 1
    assert body["turns"][0]["sources"][0]["chunk_id"] == "c1"


def test_history_requires_session_id(client: TestClient) -> None:
    response = client.get("/rag/chat/history")
    assert response.status_code == 422


# --- страница --------------------------------------------------------------


def test_chat_page_is_served(client: TestClient) -> None:
    response = client.get("/chat-rag")
    assert response.status_code == 200
    text = response.text
    assert "Искал" in text
    assert "источников нет: ответ не подтверждён" in text
    assert "Новый чат" in text


# --- нормализация и ошибки -------------------------------------------------


def test_session_id_is_normalized() -> None:
    assert normalize_session_id(" d25 api ") == "d25_api"
    assert normalize_session_id("../bad/id") == ".._bad_id"
    assert normalize_session_id("") != ""


def test_error_does_not_add_secrets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(session_id: str | None, prompt: str, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("нет соединения")

    monkeypatch.setattr(chat_rag_route, "run_turn", failing)
    response = client.post("/rag/chat", json={"prompt": "q"})
    assert response.status_code == 500
    body = response.json()
    assert "нет соединения" in body["detail"]
    assert "sk-" not in body["detail"]
    assert "OPENAI_API_KEY" not in body["detail"]
