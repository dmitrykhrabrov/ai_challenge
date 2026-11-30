"""Трассировка хода: dataclasses следа, usage и события прогресса.

Формат ``ToolTrace``/``LlmStep`` и набор полей usage — публичный контракт
``app.agent``; модуль не зависит от LLM, MCP и хранилища.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

ProgressCallback = Callable[[str, dict[str, Any]], None]


@dataclass
class ToolTrace:
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    duration_ms: float = 0.0


@dataclass
class LlmStep:
    iteration: int
    kind: str  # tools | final
    model: str | None
    duration_ms: float
    usage: dict[str, int] = field(default_factory=dict)
    tool_names: list[str] = field(default_factory=list)
    cost: dict[str, Any] = field(default_factory=dict)


def fingerprint(name: str, arguments: dict[str, Any]) -> str:
    """Ключ анти-повтора: имя плюс канонические аргументы."""
    return f"{name}:{json.dumps(arguments, sort_keys=True, ensure_ascii=False)}"


def usage_dict(usage: dict[str, Any] | None) -> dict[str, int]:
    if not usage:
        return {}
    return {
        key: int(usage.get(key) or 0)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    }


def merge_usage(acc: dict[str, int], usage: dict[str, Any] | None) -> None:
    for key, val in usage_dict(usage).items():
        acc[key] = acc.get(key, 0) + val


def emit(cb: ProgressCallback | None, event: str, **payload: Any) -> None:
    if cb:
        cb(event, payload)
