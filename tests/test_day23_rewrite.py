"""День 23: rewrite — JSON 1–3, сохранение токенов, fallback и лог."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app import day23_rewrite

pytestmark = pytest.mark.unit

Q01 = "Какой тип у поля conditionExpression в классе SequenceFlow?"
T01 = "Что возвращает метод getConditionExpression в SequenceFlow?"
T03 = "Какая минимальная версия JDK требуется для Flowable?"


def _llm(content: str) -> tuple[Any, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        calls.append({"messages": messages, **kwargs})
        return {
            "model": "fake-deepseek",
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        }

    return call, calls


def test_required_tokens_include_identifiers_and_versions() -> None:
    assert day23_rewrite.required_tokens(Q01) == ["conditionExpression", "SequenceFlow"]
    assert day23_rewrite.required_tokens(T01) == ["getConditionExpression", "SequenceFlow"]
    assert day23_rewrite.required_tokens(T03) == ["JDK", "Flowable"]
    assert day23_rewrite.required_tokens("Что задаёт направление перехода?") == []
    assert day23_rewrite.required_tokens("версия 8.0.0 и JDK") == ["JDK", "8.0.0"]


def test_parse_rewrite_response_variants() -> None:
    assert day23_rewrite.parse_rewrite_response('["a", "b"]') == (["a", "b"], None)
    assert day23_rewrite.parse_rewrite_response('```json\n["a"]\n```') == (["a"], None)
    assert day23_rewrite.parse_rewrite_response('{"queries": ["a", "b"]}') == (
        ["a", "b"],
        None,
    )
    assert day23_rewrite.parse_rewrite_response("не json") == ([], "json")
    assert day23_rewrite.parse_rewrite_response('["a", "b", "c", "d"]') == ([], "too_many")
    assert day23_rewrite.parse_rewrite_response("[]") == ([], "empty")


def test_validation_preserves_tokens_with_forced_add() -> None:
    result = day23_rewrite.validate_rewrite(
        Q01,
        ["type of conditionExpression field in sequence flow"],
        vocabulary=frozenset(),
    )
    assert result["valid"] is True
    assert result["reason"] is None
    assert result["forced"] == ["SequenceFlow"]
    assert result["queries"][0].endswith("SequenceFlow")
    assert all(token in result["queries"][0] for token in ("conditionExpression", "SequenceFlow"))


def test_validation_rejects_invented_class_name() -> None:
    result = day23_rewrite.validate_rewrite(
        Q01,
        ["FlowElementFactory builds conditionExpression in SequenceFlow"],
        vocabulary=frozenset(),
    )
    assert result["valid"] is False
    assert result["reason"] == "invented_names"
    assert result["invented"] == ["FlowElementFactory"]


def test_validation_deduplicates_case_insensitive() -> None:
    result = day23_rewrite.validate_rewrite(
        T01,
        ["what does getconditionexpression return in sequenceflow"],
        vocabulary=frozenset(),
    )
    assert result["valid"] is True
    assert result["forced"] == []


def test_rewrite_one_llm_call_and_log(tmp_path: Path) -> None:
    llm, calls = _llm('["type of conditionExpression field in SequenceFlow"]')
    log = tmp_path / "rewrite" / "run.jsonl"
    row = asyncio.run(
        day23_rewrite.rewrite_query(
            Q01,
            qid="q01",
            llm_call=llm,
            vocabulary=frozenset(),
            log_path=log,
            run_id="run",
        )
    )
    assert len(calls) == 1
    assert calls[0]["temperature"] == 0.0
    assert row["ok"] is True
    assert row["used"] is True
    assert row["validation"] is True
    assert row["rejected"] is False
    assert row["queries"] == ["type of conditionExpression field in SequenceFlow"]
    assert row["text"] == row["queries"][0]
    assert row["usage"]["total_tokens"] == 30
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    logged = json.loads(lines[0])
    assert logged["qid"] == "q01" and logged["run_id"] == "run"
    assert logged["original"] == Q01


def test_missing_token_is_added_and_reported(tmp_path: Path) -> None:
    llm, _calls = _llm('["where is the type of the field"]')
    row = asyncio.run(
        day23_rewrite.rewrite_query(Q01, llm_call=llm, vocabulary=frozenset(), qid="q01")
    )
    assert row["validation"] is True
    assert row["forced"] == ["conditionExpression", "SequenceFlow"]
    assert "conditionExpression" in row["text"] and "SequenceFlow" in row["text"]


def test_invented_name_falls_back_to_original() -> None:
    llm, _calls = _llm('["FlowElementFactory returns conditionExpression from SequenceFlow"]')
    row = asyncio.run(
        day23_rewrite.rewrite_query(Q01, llm_call=llm, vocabulary=frozenset())
    )
    assert row["ok"] is True
    assert row["used"] is False
    assert row["rejected"] is True
    assert row["reason"] == "invented_names"
    assert row["text"] == Q01
    assert row["queries"] == [Q01]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("не json", "parse:json"),
        ('["a", "b", "c", "d"]', "parse:too_many"),
        ("[]", "parse:empty"),
    ],
)
def test_bad_json_falls_back_to_original(content: str, reason: str) -> None:
    llm, _calls = _llm(content)
    row = asyncio.run(
        day23_rewrite.rewrite_query(Q01, llm_call=llm, vocabulary=frozenset())
    )
    assert row["used"] is False
    assert row["rejected"] is True
    assert row["reason"] == reason
    assert row["text"] == Q01


def test_llm_error_is_rewrite_unavailable(tmp_path: Path) -> None:
    async def broken(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("нет ключа")

    log = tmp_path / "rewrite.jsonl"
    row = asyncio.run(
        day23_rewrite.rewrite_query(
            Q01, llm_call=broken, vocabulary=frozenset(), log_path=log, run_id="run"
        )
    )
    assert row["ok"] is False
    assert row["error_kind"] == "rewrite_unavailable"
    assert row["used"] is False
    assert row["text"] == Q01
    assert log.read_text(encoding="utf-8").strip()  # ошибка тоже в журнале


def test_empty_question_is_invalid_query() -> None:
    row = asyncio.run(day23_rewrite.rewrite_query("   ", vocabulary=frozenset()))
    assert row["ok"] is False
    assert row["error_kind"] == "invalid_query"
