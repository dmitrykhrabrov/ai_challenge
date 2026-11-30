"""Юнит-тесты чистых правил памяти: роли, бюджеты, хвост, упаковка слоёв."""

from __future__ import annotations

import pytest

from app.memory import (
    _classify,
    _pack,
    allow_write,
    compute_budgets,
    select_tail_start,
)

pytestmark = pytest.mark.unit


def test_allow_write_role_and_layer_gate() -> None:
    assert allow_write("manager", "working", "любой ключ") == (True, "")
    assert allow_write("analyst", "working", "любой ключ") == (True, "")

    assert allow_write("manager", "long", "клиент: ООО Ромашка") == (True, "")
    assert allow_write("manager", "long", "штраф за простой") == (True, "")
    assert allow_write("manager", "long", "статус договора") == (True, "")

    assert allow_write("lawyer", "long", "штраф 0,1%") == (True, "")
    assert allow_write("lawyer", "long", "клиент: ООО Ромашка")[0] is False
    assert allow_write("analyst", "long", "клиент: ООО Ромашка")[0] is False
    assert allow_write("manager", "long", "погода в Москве")[0] is False

    assert allow_write("manager", "episodic", "ключ")[0] is False
    assert allow_write("manager", "long", "   ")[0] is False


def test_compute_budgets_subtracts_measured_layers() -> None:
    budgets = compute_budgets(1000, sys_tokens=100, tools_tokens=50, long_tokens=30, work_tokens=20)

    assert budgets == {
        "safety": 100,
        "a_out": 80,
        "a_tools": 150,
        "room": 520,
        "long_budget": 30,
        "work_budget": 20,
        "R": 470,
    }


def test_compute_budgets_never_returns_negative_room() -> None:
    budgets = compute_budgets(100, sys_tokens=100, tools_tokens=50, long_tokens=30, work_tokens=20)

    assert budgets["room"] == 0
    assert budgets["long_budget"] == 0
    assert budgets["work_budget"] == 0
    assert budgets["R"] == 0
    all_values = [budgets["safety"], budgets["a_out"], budgets["a_tools"], budgets["R"]]
    assert all(value >= 0 for value in all_values)


def test_select_tail_start_keeps_tool_chain_and_user_boundary() -> None:
    messages = [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "t1"}]},
        {"role": "tool", "content": "r1", "tool_call_id": "t1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "t2"}]},
        {"role": "tool", "content": "r2", "tool_call_id": "t2"},
    ]

    assert select_tail_start([], 100) == 0
    assert select_tail_start(messages, 0) == 3
    assert select_tail_start(messages, 10**6) == 0

    for budget in (0, 1, 5, 50, 500, 10**6):
        start = select_tail_start(messages, budget)
        assert not (start < len(messages) and messages[start].get("role") == "tool")


def test_classify_and_pack_layers() -> None:
    assert _classify("Срок") == ("дедлайн", "scalar")
    assert _classify("принятое решение") == ("решение", "list")
    assert _classify("статус договора") == ("статус", "scalar")
    assert _classify("погода") == ("погода", "plain")

    assert _pack([], 100, "[LONG]", "[END]") == (None, 0)
    assert _pack(["a", "b"], 0, "[LONG]", "[END]") == (None, 0)

    body, tokens = _pack(["a", "b", "c"], 10_000, "[LONG]", "[END]")
    assert body == "[LONG]\na\nb\nc\n[END]"
    assert tokens > 0

    # Одна строка не режется пополам, даже если не влезла.
    tight_body, tight_tokens = _pack(["длинная строка"], 1, "[LONG]", "[END]")
    assert tight_body == "[LONG]\nдлинная строка\n[END]"
    assert tight_tokens > 0
