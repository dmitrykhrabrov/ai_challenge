"""Порт профилей пользователя.

Контракт повторяет публичные функции ``app.profile``. Формат
``data/memory/profiles/*.json`` и тексты остаются прежними.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ProfileRepository(Protocol):
    def load_profile(self, profile_id: str) -> dict[str, Any] | None: ...

    def list_profiles(self) -> list[dict[str, Any]]: ...

    def upsert_profile(
        self,
        profile_id: str,
        *,
        title: str = "",
        style: str = "обычно",
        format: str = "свободно",
        tone: str = "нейтрально",
        constraints: list[str] | None = None,
    ) -> dict[str, Any]: ...

    def write_fresh_profile(self, spec: dict[str, Any]) -> dict[str, Any]: ...

    def bind_profile(self, session_id: str, profile_id: str) -> dict[str, Any]: ...

    def unbind_profile(self, session_id: str) -> dict[str, Any]: ...

    def profile_for_session(
        self, session_id: str, events: list[dict[str, Any]] | None = None
    ) -> dict[str, Any] | None: ...

    def save_anketa(
        self,
        session_id: str,
        *,
        style: str = "",
        format: str = "",
        tone: str = "",
        skip: bool = False,
    ) -> dict[str, Any]: ...

    def save_profile_from_tool(
        self, field: str, value: str, session_id: str
    ) -> dict[str, Any]: ...

    def public_profile(self, doc: dict[str, Any]) -> dict[str, Any]: ...

    def render_profile(self, doc: dict[str, Any] | None) -> str: ...
