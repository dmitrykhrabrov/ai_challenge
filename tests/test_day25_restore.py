"""День 25: предохранитель, восстановление вопроса и валидация."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app import day25_chat

pytestmark = pytest.mark.unit


def _history() -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "Какой тип у поля conditionExpression в классе SequenceFlow?"},
        {"role": "assistant", "content": "String, поле conditionExpression."},
    ]


def _completion(content: str, model: str = "fake") -> dict[str, Any]:
    return {
        "model": model,
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _llm(content: str, calls: list[dict[str, Any]] | None = None):
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        if calls is not None:
            calls.append({"messages": messages, **kwargs})
        return _completion(content)

    return call


def _json_llm(payload: dict[str, Any], calls: list[dict[str, Any]] | None = None):
    return _llm(json.dumps(payload, ensure_ascii=False), calls)


def _restore(raw: str, llm, *, vocabulary: frozenset[str] = frozenset(), history=None):
    return asyncio.run(
        day25_chat.restore_turn(
            raw,
            history if history is not None else _history(),
            [],
            llm_call=llm,
            vocabulary=vocabulary,
        )
    )


# --- предохранитель --------------------------------------------------------


def test_first_turn_skips_restore() -> None:
    calls: list[dict[str, Any]] = []
    result = _restore(
        "Какой тип у поля conditionExpression в классе SequenceFlow?",
        _llm("не зови", calls),
        history=[{"role": "system", "content": "system"}],
    )
    assert result["status"] == "skipped_first"
    assert result["question"] == "Какой тип у поля conditionExpression в классе SequenceFlow?"
    assert calls == []


def test_new_identifier_skips_restore() -> None:
    calls: list[dict[str, Any]] = []
    result = _restore(
        "А что с FooBarBaz в версии 9.9.9?",
        _llm("не зови", calls),
        vocabulary=frozenset(),
    )
    assert result["status"] == "skipped_new_identifier"
    assert result["question"] == "А что с FooBarBaz в версии 9.9.9?"
    assert set(result["unknown_identifiers"]) >= {"FooBarBaz", "9.9.9"}
    assert calls == []


def test_identifier_from_chunk_vocabulary_does_not_block() -> None:
    calls: list[dict[str, Any]] = []
    llm = _json_llm(
        {
            "question": "Какие атрибуты у процесса vacationRequest?",
            "ambiguous": False,
            "used_turns": [1],
            "candidates": [],
        },
        calls,
    )
    result = _restore(
        "А в процессе vacationRequest они такие же?",
        llm,
        vocabulary=frozenset({"vacationrequest"}),
    )
    assert result["status"] == "ok"
    assert result["question"] == "Какие атрибуты у процесса vacationRequest?"
    assert len(calls) == 1


# --- один вызов, JSON, параметры ------------------------------------------


def test_one_call_json_fence_and_parameters() -> None:
    calls: list[dict[str, Any]] = []
    content = (
        "```json\n"
        + json.dumps(
            {
                "question": "Какой метод в классе SequenceFlow возвращает поле conditionExpression?",
                "ambiguous": False,
                "used_turns": [1],
                "candidates": [],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    result = _restore("А какой метод его возвращает?", _llm(content, calls))
    assert result["status"] == "ok"
    assert result["used_turns"] == [1]
    assert len(calls) == 1
    assert calls[0]["temperature"] == 0.0
    assert calls[0]["response_format"] == "json_object"
    system = calls[0]["messages"][0]["content"]
    assert day25_chat.CHAT_RESTORE_SYSTEM in system
    assert day25_chat.CHAT_RESTORE_RULES in system
    user = calls[0]["messages"][1]["content"]
    assert "[ТЕКУЩАЯ РЕПЛИКА]" in user
    assert "А какой метод его возвращает?" in user


def test_invalid_json_is_invalid() -> None:
    result = _restore("А какой метод его возвращает?", _llm("не json"))
    assert result["status"] == "invalid"
    assert result["question"] == "А какой метод его возвращает?"


def test_restore_input_has_anchor_sources_and_summary() -> None:
    content = day25_chat.restore_user_content(
        "А какой метод его возвращает?",
        _history(),
        ["цель: настроить conditionExpression."],
        anchor_sources=[
            {
                "n": 1,
                "source": "SequenceFlow.java",
                "section": "conditionExpression",
                "chunk_id": "c1",
            }
        ],
        summary="Ранее обсуждали conditionExpression.",
    )
    assert "[ИСТОЧНИКИ ПРОШЛОГО ХОДА]" in content
    assert "SequenceFlow.java / conditionExpression / c1" in content
    assert "[SUMMARY]" in content
    assert "Ранее обсуждали conditionExpression." in content
    assert "[ТЕКУЩАЯ РЕПЛИКА]" in content


# --- валидация -------------------------------------------------------------


def test_invented_identifier_is_invalid() -> None:
    result = _restore(
        "А какой метод его возвращает?",
        _json_llm(
            {
                "question": "Какой метод класса SecretComponent возвращает поле?",
                "ambiguous": False,
                "used_turns": [1],
                "candidates": [],
            }
        ),
    )
    assert result["status"] == "invalid"
    assert result["question"] == "А какой метод его возвращает?"


def test_identifier_from_current_reply_is_allowed() -> None:
    result = asyncio.run(
        day25_chat.restore_question(
            "А что с vacationRequest?",
            _history(),
            [],
            llm_call=_json_llm(
                {
                    "question": "Что известно про vacationRequest?",
                    "ambiguous": False,
                    "used_turns": [1],
                    "candidates": [],
                }
            ),
            vocabulary=frozenset(),
        )
    )
    assert result["status"] == "ok"


def test_too_long_question_is_invalid() -> None:
    result = _restore(
        "А какой метод его возвращает?",
        _json_llm(
            {
                "question": "а" * (day25_chat.RESTORE_MAX_CHARS + 1),
                "ambiguous": False,
                "used_turns": [1],
                "candidates": [],
            }
        ),
    )
    assert result["status"] == "invalid"


def test_ambiguous_requires_two_supported_candidates() -> None:
    history = _history()
    history[2]["content"] = "String, поле conditionExpression; метод getConditionExpression."
    one = _restore(
        "А какой метод его возвращает?",
        _json_llm(
            {
                "question": "Какой метод возвращает conditionExpression?",
                "ambiguous": True,
                "used_turns": [1],
                "candidates": ["вариант 1"],
            }
        ),
        history=history,
    )
    # Единственный кандидат без опоры в истории отброшен до флага ambiguous.
    assert one["status"] == "ok"
    assert one["ambiguous"] is False
    assert one["candidates"] == []
    two = _restore(
        "А какой метод его возвращает?",
        _json_llm(
            {
                "question": "Какой метод возвращает conditionExpression?",
                "ambiguous": True,
                "used_turns": [1],
                "candidates": ["метод getConditionExpression", "поле conditionExpression"],
            }
        ),
        history=history,
    )
    assert two["status"] == "ok"
    assert two["ambiguous"] is True
    assert len(two["candidates"]) == 2

    implied = _restore(
        "А какой метод его возвращает?",
        _json_llm(
            {
                "question": "Какой метод возвращает conditionExpression?",
                "ambiguous": False,
                "used_turns": [1],
                "candidates": ["метод getConditionExpression", "поле conditionExpression"],
            }
        ),
        history=history,
    )
    assert implied["status"] == "ok"
    assert implied["ambiguous"] is True


def test_narrow_and_wide_identifier_sets() -> None:
    narrow = day25_chat.narrow_identifiers(
        "version 9.9.9 FooBar conditionExpression http://example.test/x"
    )
    assert "FooBar" in narrow
    assert "9.9.9" in narrow
    assert "conditionExpression" in narrow
    assert "http://example.test/x" in narrow
    # Одиночная заглавная и одиночная цифра не входят.
    assert day25_chat.narrow_identifiers("A B") == []
    assert day25_chat.narrow_identifiers("17") == []

    wide = day25_chat.wide_identifiers("JDK 17 FooBar")
    assert "JDK" in wide
    assert "FooBar" in wide
    assert "17" not in wide
    # Широкий набор ловит одиночную заглавную (PascalCase), узкий — только
    # имена с внутренней заглавной или разделителем.
    assert "Flowable" not in day25_chat.narrow_identifiers("Flowable")
    assert "Flowable" in day25_chat.wide_identifiers("Flowable")
    # Обычное строчное английское слово идентификатором не считается.
    assert day25_chat.wide_identifiers("method") == []


def test_candidates_filtered_to_previous_turn_and_sources() -> None:
    history = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "А что вернёт, если миграция невозможна?"},
        {"role": "assistant", "content": "false, миграция невозможна."},
        {"role": "user", "content": "Какая минимальная версия JDK нужна Flowable 8?"},
        {"role": "assistant", "content": "Минимальная версия JDK — 17."},
    ]
    jdk = "На какой версии Flowable работает JDK 17?"
    migration = "На какой версии Flowable работает миграция экземпляра процесса?"
    parsed = day25_chat.filter_restore_candidates(
        {
            "question": migration,
            "ambiguous": True,
            "used_turns": [3, 4],
            "candidates": [jdk, migration],
        },
        history,
        [],
    )
    assert parsed["ambiguous"] is False
    assert parsed["question"] == jdk
    assert parsed["candidates"] == [jdk]

    from_sources = day25_chat.filter_restore_candidates(
        {
            "question": "На какой версии это работает?",
            "ambiguous": True,
            "used_turns": [3, 4],
            "candidates": [jdk, migration],
        },
        history,
        [
            {
                "n": 1,
                "source": "docs/docusaurus/docs/oss-introduction.md",
                "section": "Required software > JDK 17+",
                "chunk_id": "04fae8e0",
            }
        ],
    )
    assert from_sources["ambiguous"] is False
    assert from_sources["question"] == jdk

    no_used = day25_chat.filter_restore_candidates(
        {
            "question": migration,
            "ambiguous": True,
            "used_turns": [],
            "candidates": [jdk, migration],
        },
        history,
        [],
    )
    assert no_used["candidates"] == []
    assert no_used["ambiguous"] is False


def test_two_supported_history_candidates_stay_ambiguous() -> None:
    history = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "Какая минимальная версия JDK нужна Flowable 8?"},
        {"role": "assistant", "content": "JDK 17 и recommendation."},
    ]
    parsed = day25_chat.filter_restore_candidates(
        {
            "question": "На какой версии это работает?",
            "ambiguous": True,
            "used_turns": [1, 2],
            "candidates": [
                "На какой версии JDK работает Flowable 8?",
                "Это минимум или рекомендация для JDK?",
            ],
        },
        history,
        [],
    )
    assert parsed["ambiguous"] is True
    assert len(parsed["candidates"]) == 2


# --- сбой восстановителя ---------------------------------------------------


def _raising_llm():
    async def call(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("восстановитель недоступен")

    return call


def test_failure_with_incompleteness_marker_is_clarification() -> None:
    result = _restore("А какой метод его возвращает?", _raising_llm())
    assert result["status"] == "unavailable"
    assert result["kind"] == "clarification"
    assert day25_chat.is_incomplete("А какой метод его возвращает?") is True


def test_failure_without_marker_searches_raw() -> None:
    result = _restore(
        "Назовите обязательный атрибут элемента process и отображение.",
        _raising_llm(),
    )
    assert result["status"] == "unavailable"
    assert result["kind"] == "raw"
    assert result["question"] == "Назовите обязательный атрибут элемента process и отображение."


def test_no_added_facts_through_unallowed_identifier() -> None:
    result = _restore(
        "А какой метод его возвращает?",
        _json_llm(
            {
                "question": "Какой метод возвращает conditionExpression в JDK 21?",
                "ambiguous": False,
                "used_turns": [1],
                "candidates": [],
            }
        ),
    )
    assert result["status"] == "invalid"
