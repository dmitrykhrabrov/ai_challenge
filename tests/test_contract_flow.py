"""Юнит-тесты чистых функций contract_flow: разбор, вопросы, черновик."""

from __future__ import annotations

import pytest

from app.contract_flow import (
    _looks_like_source,
    _missing,
    _parse_answers,
    _parse_numbers,
    _split_csv,
    build_draft,
    collect_questions,
    parse_source,
    render_document,
    render_state,
)

pytestmark = pytest.mark.unit

SOURCE = """\
name: Погода API
base_url: https://api.example.test
provider: Acme
environments: test, prod
contract_env: prod

# Auth
scheme: Bearer
in: header
required: yes

# Method
http: GET
path: /v1/items
purpose: список точек
fields: id, name
pagination: cursor
"""


def test_parse_source_sections() -> None:
    api = parse_source(SOURCE)

    assert api["name"] == "Погода API"
    assert api["base_url"] == "https://api.example.test"
    assert api["provider"] == "Acme"
    assert api["environments"] == ["test", "prod"]
    assert api["contract_env"] == "prod"
    assert api["auth"] == [{"scheme": "Bearer", "in": "header", "required": "yes"}]
    assert api["methods"] == [
        {
            "http": "GET",
            "path": "/v1/items",
            "purpose": "список точек",
            "fields": "id, name",
            "pagination": "cursor",
        }
    ]
    assert _looks_like_source(SOURCE) is True
    assert _looks_like_source("name: без base_url") is False


def test_collect_questions_finds_missing_facts() -> None:
    api = {
        "auth": [{"scheme": "Bearer"}, {"scheme": "Basic"}],
        "environments": ["test", "prod"],
        "contract_env": "",
        "provider": "",
    }
    selected = [
        {"http": "GET", "path": "/items", "pagination": ""},
        {"http": "POST", "path": "/orders", "errors": "", "money": "amount", "fields": "id"},
    ]

    ids = [item["id"] for item in collect_questions(api, selected)]
    assert ids == [
        "api.auth",
        "api.env",
        "api.provider",
        "GET /items.pagination",
        "POST /orders.errors",
        "POST /orders.currency",
    ]

    complete = {
        "auth": [{"scheme": "Bearer", "required": "yes"}],
        "environments": ["prod"],
        "contract_env": "prod",
        "provider": "Acme",
    }
    assert collect_questions(complete, [{"http": "GET", "path": "/items/{id}"}]) == []


def test_build_draft_and_render_document() -> None:
    api = {
        "name": "Svc",
        "base_url": "https://api.example.test",
        "provider": "P",
        "contract_env": "prod",
        "auth": [{"scheme": "Bearer", "in": "header", "required": "yes"}],
        "environments": ["test", "prod"],
    }
    selected = [
        {
            "http": "get",
            "path": "/items",
            "purpose": "список",
            "fields": "id, name",
            "errors": "404, 500",
            "pagination": "cursor",
        }
    ]

    draft = build_draft(api, selected, {})

    assert draft["document_type"] == "contract_api_map"
    assert draft["service"] == "Svc"
    assert draft["environment"] == "prod"
    assert draft["auth"] == {"scheme": "Bearer", "in": "header"}
    assert draft["methods"] == [
        {
            "http": "GET",
            "path": "/items",
            "purpose": "список",
            "fields": ["id", "name"],
            "money": [],
            "errors": ["404", "500"],
            "pagination": "cursor",
            "currency": "",
        }
    ]

    document = render_document(draft)
    assert document.startswith("# Договор на подключение API «Svc»")
    assert "### GET /items" in document
    assert "Поля: id, name" in document
    assert "Ошибки: 404, 500" in document
    assert "Пагинация: cursor" in document
    assert document.endswith("\n")


def test_build_draft_uses_answers_for_gaps() -> None:
    api = {"name": "S", "auth": [], "environments": [], "contract_env": ""}
    selected = [{"http": "POST", "path": "/pay", "money": "amount", "fields": "amount"}]
    answers = {
        "api.provider": "P2",
        "api.env": "qa",
        "api.auth": "Token",
        "POST /pay.currency": "RUB",
        "POST /pay.errors": "400",
    }

    draft = build_draft(api, selected, answers)

    assert draft["provider"] == "P2"
    assert draft["environment"] == "qa"
    assert draft["auth"] == {"scheme": "Token", "in": "уточнено аналитиком"}
    assert draft["methods"][0]["currency"] == "RUB"
    assert draft["methods"][0]["errors"] == ["400"]


def test_parse_numbers_answers_and_render_state() -> None:
    assert _parse_numbers("беру 1, 3", 4) == [1, 3]
    assert _parse_numbers("1 9", 4) == []
    assert _parse_numbers("да", 3) is None
    assert _parse_numbers("2, 2", 3) == [2]

    questions = [{"id": "a"}, {"id": "b"}]
    assert _parse_answers("1: да\n2) нет", questions) == {"a": "да", "b": "нет"}
    assert _parse_answers("3: мимо", questions) == {}

    assert _missing("") is True
    assert _missing("—") is True
    assert _missing("yes") is False
    assert _split_csv("a, b,,c ") == ["a", "b", "c"]

    task = {
        "state": "planning",
        "step": "select_methods",
        "pause": False,
        "api": {"methods": [{"http": "GET", "path": "/a", "purpose": "p"}]},
    }
    state = render_state(task)
    assert "Этап: planning" in state
    assert "Ожидаемое действие: выбрать номера методов" in state
    assert "1. GET /a — p" in state
    assert state.endswith("[END TASK]")

    passed = render_state({"state": "validation", "validation": {"ok": True}})
    assert "Проверка файла: пройдена" in passed
    assert "сказать «продолжи» для завершения" in passed

    failed = render_state({"state": "validation", "validation": {"ok": False}})
    assert "Проверка файла: не пройдена" in failed

    paused = render_state({"state": "planning", "step": "await_source", "pause": True})
    assert "Ожидаемое действие: сказать «продолжи»" in paused
