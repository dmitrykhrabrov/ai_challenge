"""Результат хода агента.

Dataclasses остаются доступными из ``app.agent``; поля и значения по умолчанию
не меняются.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agent_flow.trace import LlmStep, ToolTrace


@dataclass
class AgentResult:
    answer: str
    messages: list[dict[str, Any]]
    tool_trace: list[ToolTrace] = field(default_factory=list)
    llm_steps: list[LlmStep] = field(default_factory=list)
    iterations: int = 0
    stopped_reason: str = "final"  # final | max_iterations | repeated_tool
    model: str | None = None
    usage_total: dict[str, int] = field(default_factory=dict)
    model_time_ms: float = 0.0
    wall_time_ms: float = 0.0
    cost_total: dict[str, Any] = field(default_factory=dict)
    session_id: str | None = None
    context: dict[str, Any] = field(default_factory=dict)
