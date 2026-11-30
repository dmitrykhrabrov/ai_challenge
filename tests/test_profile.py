"""Юнит-тесты профиля: нормализация, извлечение просьб, оценка ответа."""

from __future__ import annotations

import pytest

from app.profile import (
    classify_choice,
    extract_preferences,
    has_any_code,
    has_fenced_code,
    normalize_field,
    normalize_value,
    phrase_supports,
    score_answer,
    sentence_count,
)

pytestmark = pytest.mark.unit


def test_normalize_field_and_value() -> None:
    assert normalize_field("Стиль") == "style"
    assert normalize_field("ОГРАНИЧЕНИЕ") == "constraint"
    assert normalize_field("note") == "note"
    assert normalize_field("неизвестно") == ""

    assert normalize_value("style", "Кратко") == "кратко"
    assert normalize_value("style", "покороче") == ""
    assert normalize_value("format", "с кодом") == "с кодом"
    assert normalize_value("tone", "Формально") == "формально"
    assert normalize_value("tone", "на вы") == ""
    assert normalize_value("constraint", "  без воды. ") == "без воды"
    assert normalize_value("constraint", " a ") == ""
    assert normalize_value("неизвестно", "что-то") == ""


def test_extract_preferences_short_explicit_requests() -> None:
    assert extract_preferences("Отвечай кратко и без кода.") == [
        {"field": "style", "value": "кратко"},
        {"field": "format", "value": "без кода"},
    ]
    assert extract_preferences("Пиши подробно, приводи код.") == [
        {"field": "style", "value": "подробно"},
        {"field": "format", "value": "с кодом"},
    ]
    assert extract_preferences("Обращайся на ты") == [{"field": "tone", "value": "неформально"}]
    assert extract_preferences("Объясни, пожалуйста, как работает asyncio") == []
    assert extract_preferences("кратко " * 100) == []


def test_phrase_supports_and_choice_classification() -> None:
    assert phrase_supports("Отвечай кратко", "style", "кратко") is True
    assert phrase_supports("Отвечай кратко", "style", "подробно") is False
    assert phrase_supports("Отвечай кратко", "unknown", "кратко") is False

    assert classify_choice("Заменить!") == "replace"
    assert classify_choice("только этот вопрос.") == "once"
    assert classify_choice("Придерживаться профиля") == "keep"
    assert classify_choice("другое") == ""


def test_sentence_count_ignores_code() -> None:
    assert sentence_count("Привет. Как дела?") == 2
    assert sentence_count("```python\nprint(1)\n```\nИтог.") == 1
    assert sentence_count("") == 0
    assert sentence_count("`x = 1`\nОдин. Два!") == 2

    assert has_fenced_code("```x```") is True
    assert has_fenced_code("просто текст") is False
    assert has_any_code("`x`") is True
    assert has_any_code("    def f(): pass") is True
    assert has_any_code("просто текст") is False


def test_score_answer_hard_axes() -> None:
    short_profile = {"style": "кратко", "format": "без кода", "tone": "нейтрально"}

    held = score_answer(short_profile, "Короткий ответ. Второе предложение.")
    assert held["held"] is True
    assert held["axes"] == {"style": True, "format": True, "tone": True}
    assert held["sentences"] == 2

    with_code = score_answer(short_profile, "Коротко.\n```python\nprint(1)\n```")
    assert with_code["held"] is False
    assert with_code["axes"]["format"] is False

    long_profile = {"style": "подробно"}
    too_short = score_answer(long_profile, "Одно предложение.")
    assert too_short["axes"]["style"] is False
    assert too_short["held"] is False

    formal = score_answer({"tone": "формально"}, "Вы получите ответ.")
    assert formal["axes"] == {"tone": True}
    informal = score_answer({"tone": "неформально"}, "Ты получишь ответ.")
    assert informal["axes"] == {"tone": True}
    neutral_ty = score_answer({"tone": "нейтрально"}, "Ты получишь ответ.")
    assert neutral_ty["axes"] == {"tone": False}
