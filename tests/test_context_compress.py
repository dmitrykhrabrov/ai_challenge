"""Characterization: сборка контекста после удаления мёртвой legacy-ветки.

С Дня 11 ``prepare_context_messages`` безусловно делегирует в
``memory.prepare_memory_messages``; старые аргументы режима игнорируются.
Тесты фиксируют это поведение (проходили и до удаления недостижимого кода).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app import context_compress
from app.context_compress import (
    ContextPrepareResult,
    format_messages_for_summary,
    prepare_context_messages,
    raw_tail_start,
)

pytestmark = pytest.mark.unit


def test_prepare_context_messages_delegates_to_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, dict[str, Any]]] = []
    expected = ContextPrepareResult(
        messages=[{"role": "system", "content": "sys"}],
        mode="layers",
        note="from memory",
    )
    progress_calls: list[str] = []

    def progress(event: str, payload: dict[str, Any]) -> None:
        progress_calls.append(event)

    async def fake_prepare(session_id: str, **kwargs: Any) -> ContextPrepareResult:
        seen.append((session_id, kwargs))
        return expected

    monkeypatch.setattr("app.memory.prepare_memory_messages", fake_prepare)

    got = asyncio.run(
        prepare_context_messages(
            "session-1",
            system_text="sys",
            mode="sliding_window",
            keep_last=3,
            summarize_every=7,
            on_progress=progress,
            tail_tokens=999,
            tools=[{"type": "function"}],
            window=1234,
        )
    )

    assert got is expected
    assert len(seen) == 1
    session_id, kwargs = seen[0]
    assert session_id == "session-1"
    assert kwargs == {
        "system_text": "sys",
        "on_progress": progress,
        "tools": [{"type": "function"}],
        "window": 1234,
    }
    # Старые режимы не доходят до memory: ветка мертва и удалена.
    assert progress_calls == []


def test_prepare_context_messages_defaults_for_legacy_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, Any]] = []
    expected = ContextPrepareResult(messages=[], mode="layers")

    async def fake_prepare(session_id: str, **kwargs: Any) -> ContextPrepareResult:
        seen.append(kwargs)
        return expected

    monkeypatch.setattr("app.memory.prepare_memory_messages", fake_prepare)

    for mode in ("full", "summary_simple", "summary_facts", "summary_rules", None):
        got = asyncio.run(
            prepare_context_messages(
                "session-2",
                system_text="sys",
                mode=mode,
                keep_last=1,
                summarize_every=1,
            )
        )
        assert got is expected

    assert seen == [
        {"system_text": "sys", "on_progress": None, "tools": None, "window": None}
    ] * 5


def test_dead_legacy_branch_removed_from_source() -> None:
    source = Path(context_compress.__file__).read_text(encoding="utf-8")

    assert "prepare_window_messages" not in source
    assert "_norm_mode(mode)" not in source
    assert source.count("return await prepare_memory_messages(") == 1


def test_surviving_helpers_keep_characterization() -> None:
    messages = [
        {"role": "user", "content": "привет"},
        {"role": "assistant", "content": None, "tool_calls": [{"function": {"name": "lookup"}}]},
        {"role": "tool", "content": "я" * 500, "name": "lookup"},
        {"role": "assistant", "content": "готово"},
    ]

    body = format_messages_for_summary(messages)
    assert "USER: привет" in body
    assert "ASSISTANT: [tool_calls: lookup]" in body
    assert "TOOL(lookup): " + "я" * 400 + "…" in body

    # Хвост не начинается посреди tool-цепочки.
    assert raw_tail_start(messages, 2) == 1
    assert raw_tail_start([], 5) == 0
