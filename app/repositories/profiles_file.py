"""Файловый адаптер профилей.

Обёртка над публичными функциями ``app.profile``. Формат JSON, поля и
тексты блока [PROFILE] не меняются.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app import profile


class FileProfileRepository:
    """Адаптер порта ``ProfileRepository`` поверх JSON-файлов профилей."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir

    def load_profile(self, profile_id: str) -> dict[str, Any] | None:
        return profile.load_profile(profile_id, base_dir=self._base_dir)

    def list_profiles(self) -> list[dict[str, Any]]:
        return profile.list_profiles(base_dir=self._base_dir)

    def upsert_profile(
        self,
        profile_id: str,
        *,
        title: str = "",
        style: str = "обычно",
        format: str = "свободно",
        tone: str = "нейтрально",
        constraints: list[str] | None = None,
    ) -> dict[str, Any]:
        return profile.upsert_profile(
            profile_id,
            title=title,
            style=style,
            format=format,
            tone=tone,
            constraints=constraints,
            base_dir=self._base_dir,
        )

    def write_fresh_profile(self, spec: dict[str, Any]) -> dict[str, Any]:
        return profile.write_fresh_profile(spec, base_dir=self._base_dir)

    def bind_profile(self, session_id: str, profile_id: str) -> dict[str, Any]:
        return profile.bind_profile(
            session_id, profile_id, base_dir=self._base_dir
        )

    def unbind_profile(self, session_id: str) -> dict[str, Any]:
        return profile.unbind_profile(session_id)

    def profile_for_session(
        self, session_id: str, events: list[dict[str, Any]] | None = None
    ) -> dict[str, Any] | None:
        return profile.profile_for_session(
            session_id, events, base_dir=self._base_dir
        )

    def save_anketa(
        self,
        session_id: str,
        *,
        style: str = "",
        format: str = "",
        tone: str = "",
        skip: bool = False,
    ) -> dict[str, Any]:
        return profile.save_anketa(
            session_id,
            style=style,
            format=format,
            tone=tone,
            skip=skip,
            base_dir=self._base_dir,
        )

    def save_profile_from_tool(
        self, field: str, value: str, session_id: str
    ) -> dict[str, Any]:
        return profile.save_profile_from_tool(
            field, value, session_id, base_dir=self._base_dir
        )

    def public_profile(self, doc: dict[str, Any]) -> dict[str, Any]:
        return profile.public_profile(doc)

    def render_profile(self, doc: dict[str, Any] | None) -> str:
        return profile.render_profile(doc)
