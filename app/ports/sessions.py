"""Порт JSONL-сессий.

Контракт повторяет публичные функции ``app.session_store``: адаптер —
тонкая обёртка, формат событий и seq не меняются.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class SessionRepository(Protocol):
    def session_path(self, session_id: str) -> Path: ...

    def load_events(self, session_id: str) -> list[dict[str, Any]]: ...

    def append_event(
        self, session_id: str, event: dict[str, Any]
    ) -> dict[str, Any]: ...

    def append_message(
        self,
        session_id: str,
        message: dict[str, Any],
        *,
        model: str | None = None,
        finish_reason: str | None = None,
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    def ensure_session_start(
        self, session_id: str, *, system: str, model: str | None = None
    ) -> list[dict[str, Any]]: ...

    def latest_context_summary(
        self,
        events: list[dict[str, Any]] | None = None,
        *,
        session_id: str | None = None,
    ) -> dict[str, Any] | None: ...

    def append_context_summary(
        self,
        session_id: str,
        *,
        content: str,
        mode: str,
        covers_until_seq: int,
        message_count: int | None = None,
        model: str | None = None,
        usage: dict[str, Any] | None = None,
        duration_ms: float | None = None,
        prefix_tokens: int | None = None,
        c_cap: int | None = None,
    ) -> dict[str, Any]: ...

    def reset_session(self, session_id: str) -> None: ...

    def new_session_id(self) -> str: ...

    def list_sessions(self) -> list[dict[str, Any]]: ...

    def search_sessions(
        self, query: str, *, limit: int = 40, per_session: int = 5
    ) -> list[dict[str, Any]]: ...

    def session_public_view(self, session_id: str) -> dict[str, Any]: ...

    def aggregate_session_stats(
        self, events: list[dict[str, Any]]
    ) -> dict[str, Any]: ...

    def session_preview(
        self, events: list[dict[str, Any]], *, max_len: int = 72
    ) -> str: ...
