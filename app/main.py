"""Точка входа ``uvicorn app.main:app``.

Сборка приложения живёт в ``app.app_factory``, HTTP-слой — в ``app.api``.
Здесь остаются прежние публичные имена ``app/main.py``: ``app``,
``app_lifespan``, ``McpHub``, ``STATIC_DIR``, DTO и мапперы. Точки подмены в
тестах сохранены: ``app.main.McpHub`` (ленивый lookup в ``_make_hub``) и
``app.scheduler.Scheduler`` (импорт внутри ``_make_scheduler``).
"""

from __future__ import annotations

from app.agent import AgentResult, run_agent
from app.api.errors import _agent_http_errors
from app.api.routes.agent import _session_id
from app.api.routes.meta import STATIC_DIR
from app.api.schemas import (
    AgentLlmStep,
    AgentRequest,
    AgentResponse,
    AgentToolTraceItem,
    AnketaBody,
    ChatRequest,
    ChatResponse,
    ClearMemoryRequest,
    ContextMode,
    ProfileBind,
    ProfileUpsert,
    ReasoningEffort,
    _to_agent_response,
)
from app.app_factory import create_app, make_lifespan
from app.mcp_hub import McpHub

__all__ = [
    "AgentLlmStep",
    "AgentRequest",
    "AgentResponse",
    "AgentResult",
    "AgentToolTraceItem",
    "AnketaBody",
    "ChatRequest",
    "ChatResponse",
    "ClearMemoryRequest",
    "ContextMode",
    "McpHub",
    "ProfileBind",
    "ProfileUpsert",
    "ReasoningEffort",
    "STATIC_DIR",
    "_agent_http_errors",
    "_session_id",
    "_to_agent_response",
    "app",
    "app_lifespan",
    "create_app",
    "make_lifespan",
    "run_agent",
]


def _make_hub() -> McpHub:
    """Хаб на процесс. Имя ``McpHub`` читается из этого модуля при вызове."""
    return McpHub()


def _make_scheduler():
    """Планировщик дня 18: импорт ленивый, как в прежнем lifespan."""
    from app.scheduler import Scheduler

    return Scheduler()


app_lifespan = make_lifespan(_make_hub, _make_scheduler)
app = create_app(lifespan=app_lifespan)
