"""День 24: decision answer/uncertain по ссылкам и подтверждённым цитатам."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.rag import ask_rag, decide

pytestmark = pytest.mark.unit


def _item(
    chunk_id: str,
    text: str,
    score: float = 0.9,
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


def _search(*items: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "error_kind": None,
        "strategy": "structural",
        "k": 5,
        "threshold": 0.3,
        "results": list(items),
    }


def _llm(content: str):
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return {
            "model": "deepseek-flash",
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    return call


async def _ask(content: str, *items: dict[str, Any]) -> dict[str, Any]:
    search = _search(*items)

    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return search

    return await ask_rag("вопрос", "rag", llm_call=_llm(content), search_fn=search_fn)


def test_answer_requires_reference_and_confirmed_quote() -> None:
    result = asyncio.run(
        _ask("Ответ [1] «alpha beta gamma».", _item("c1", "alpha beta gamma"))
    )
    assert result["decision"] == "answer"
    assert result["sources"] and result["sources"][0]["chunk_id"] == "c1"
    assert result["quotes"][0]["found"] is True
    assert result["quotes_valid"] is True


def test_no_quote_gives_uncertain() -> None:
    result = asyncio.run(_ask("Ответ [1].", _item("c1", "alpha beta gamma")))
    assert result["decision"] == "uncertain"
    assert result["sources"]
    assert result["quotes"] == []
    assert result["quotes_valid"] is False
    assert "По найденному не уверен" in result["answer"]


def test_quote_not_found_in_chunk_gives_uncertain() -> None:
    result = asyncio.run(
        _ask(
            "Ответ [1] «совсем другой текст здесь».",
            _item("c1", "alpha beta gamma"),
        )
    )
    assert result["decision"] == "uncertain"
    assert result["quotes"][0]["found"] is False
    assert result["quotes"][0]["reason"] == "not_in_chunk"
    assert result["quotes_valid"] is False
    assert "подтверждённых цитат нет" in result["answer"]


def test_quote_from_foreign_chunk_gives_uncertain() -> None:
    result = asyncio.run(
        _ask(
            "Ответ [1] «delta epsilon zeta».",
            _item("c1", "alpha beta gamma", 0.9),
            _item("c2", "delta epsilon zeta", 0.8),
        )
    )
    assert result["decision"] == "uncertain"
    assert result["quotes"][0]["chunk_id"] == "c1"
    assert result["quotes"][0]["reason"] == "not_in_chunk"


def test_unlinked_quote_gives_uncertain() -> None:
    result = asyncio.run(
        _ask("Ответ «alpha beta gamma» без номера.", _item("c1", "alpha beta gamma"))
    )
    assert result["decision"] == "uncertain"
    assert result["unlinked_quotes"] == 1
    assert result["quotes"][0]["reason"] == "invalid_ref"


def test_invalid_reference_quote_is_not_confirmed() -> None:
    result = asyncio.run(
        _ask("Ответ [9] «alpha beta gamma».", _item("c1", "alpha beta gamma"))
    )
    assert result["decision"] == "uncertain"
    assert result["sources"] == []
    assert result["quotes"][0]["reason"] == "invalid_ref"


def test_no_rag_keeps_day22_contract() -> None:
    async def search_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("в no_rag поиск не вызывается")

    result = asyncio.run(
        ask_rag("вопрос", "no_rag", llm_call=_llm("ответ из памяти"), search_fn=search_fn)
    )
    assert result["decision"] == "answer"
    assert result["retrieval"] is None
    assert result["sources"] == []
    assert result["quotes"] == []
    assert result["quotes_valid"] is False
    assert result["refusal_reason"] is None
    assert result["format_violation"] is False


def test_decide_with_quotes_argument() -> None:
    results = [_item("c1", "alpha beta gamma")]
    assert (
        decide(
            ok=True,
            results=results,
            top1=0.9,
            cited=True,
            quotes=[{"found": True, "normalized": False}],
        )
        == "answer"
    )
    assert (
        decide(ok=True, results=results, top1=0.9, cited=True, quotes=[])
        == "uncertain"
    )
    assert (
        decide(
            ok=True,
            results=results,
            top1=0.9,
            cited=True,
            quotes=[{"found": True}, {"found": False}],
        )
        == "uncertain"
    )
    assert (
        decide(ok=True, results=results, top1=0.9, cited=False, quotes=[{"found": True}])
        == "uncertain"
    )
