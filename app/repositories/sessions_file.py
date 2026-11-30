"""Файловый адаптер JSONL-сессий.

Тонкая обёртка над ``app.session_store``: формат, seq, блокировки и
публичный вид не дублируются и не меняются.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app import session_store


class FileSessionRepository:
    """Адаптер порта ``SessionRepository`` поверх существующего JSONL-хранилища."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir

    def session_path(self, session_id: str) -> Path:
        return session_store.session_path(session_id, base_dir=self._base_dir)

    def load_events(self, session_id: str) -> list[dict[str, Any]]:
        return session_store.load_events(session_id, base_dir=self._base_dir)

    def append_event(
        self, session_id: str, event: dict[str, Any]
    ) -> dict[str, Any]:
        return session_store.append_event(
            session_id, event, base_dir=self._base_dir
        )

    def append_message(
        self,
        session_id: str,
        message: dict[str, Any],
        *,
        model: str | None = None,
        finish_reason: str | None = None,
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return session_store.append_message_event(
            session_id,
            message,
            model=model,
            finish_reason=finish_reason,
            usage=usage,
            base_dir=self._base_dir,
        )

    def ensure_session_start(
        self, session_id: str, *, system: str, model: str | None = None
    ) -> list[dict[str, Any]]:
        return session_store.ensure_session_start(
            session_id,
            system=system,
            model=model,
            base_dir=self._base_dir,
        )

    def latest_context_summary(
        self,
        events: list[dict[str, Any]] | None = None,
        *,
        session_id: str | None = None,
    ) -> dict[str, Any] | None:
        return session_store.latest_context_summary(
            events, session_id=session_id, base_dir=self._base_dir
        )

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
    ) -> dict[str, Any]:
        return session_store.append_context_summary(
            session_id,
            content=content,
            mode=mode,
            covers_until_seq=covers_until_seq,
            message_count=message_count,
            model=model,
            usage=usage,
            duration_ms=duration_ms,
            prefix_tokens=prefix_tokens,
            c_cap=c_cap,
            base_dir=self._base_dir,
        )

    def reset_session(self, session_id: str) -> None:
        session_store.reset_session(session_id, base_dir=self._base_dir)

    def new_session_id(self) -> str:
        return session_store.new_session_id()

    def list_sessions(self) -> list[dict[str, Any]]:
        return session_store.list_sessions(base_dir=self._base_dir)

    def search_sessions(
        self, query: str, *, limit: int = 40, per_session: int = 5
    ) -> list[dict[str, Any]]:
        return session_store.search_sessions(
            query,
            limit=limit,
            per_session=per_session,
            base_dir=self._base_dir,
        )

    def session_public_view(self, session_id: str) -> dict[str, Any]:
        return session_store.session_public_view(
            session_id, base_dir=self._base_dir
        )

    def aggregate_session_stats(
        self, events: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return session_store.aggregate_session_stats(events)

    def session_preview(
        self, events: list[dict[str, Any]], *, max_len: int = 72
    ) -> str:
        return session_store.session_preview(events, max_len=max_len)
