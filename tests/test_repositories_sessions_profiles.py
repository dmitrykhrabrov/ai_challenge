"""Юнит-тесты файловых адаптеров: tmp_path, формат и поведение прежних модулей."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app import profile, session_store
from app.repositories.profiles_file import FileProfileRepository
from app.repositories.sessions_file import FileSessionRepository

pytestmark = pytest.mark.unit


def _jsonl(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _without_meta(event: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in event.items() if key not in {"id", "ts"}}


def test_session_repository_appends_same_format_as_session_store(tmp_path: Path) -> None:
    repository = FileSessionRepository(base_dir=tmp_path)
    event = {"type": "message", "role": "user", "content": "привет"}

    from_repo = repository.append_event("repo-session", event)
    from_store = session_store.append_event("direct-session", event, base_dir=tmp_path)

    assert list(from_repo) == list(from_store) == [
        "type",
        "role",
        "content",
        "v",
        "seq",
        "id",
        "ts",
    ]
    assert _without_meta(from_repo) == _without_meta(from_store)
    assert from_repo["seq"] == from_store["seq"] == 0
    assert from_repo["id"].startswith("ev-")
    assert from_repo["ts"].endswith("Z")

    path = repository.session_path("repo-session")
    assert path == tmp_path / "repo-session.jsonl"
    assert path.is_file()
    raw = path.read_bytes()
    assert raw.endswith(os.linesep.encode("utf-8"))
    assert _jsonl(path) == [from_repo]
    assert repository.load_events("repo-session") == session_store.load_events(
        "repo-session", base_dir=tmp_path
    ) == [from_repo]


def test_session_repository_appends_messages_and_missing_session(tmp_path: Path) -> None:
    repository = FileSessionRepository(base_dir=tmp_path)

    assert repository.load_events("нет-сессии") == []

    appended = repository.append_message(
        "messages",
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "call-1", "type": "function"}],
        },
        model="deepseek-flash",
        finish_reason="tool_calls",
        usage={
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "ignored": 99,
        },
    )

    assert appended["type"] == "message"
    assert appended["role"] == "assistant"
    assert appended["tool_calls"] == [{"id": "call-1", "type": "function"}]
    assert appended["model"] == "deepseek-flash"
    assert appended["finish_reason"] == "tool_calls"
    assert appended["usage"] == {
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "total_tokens": 12,
    }
    assert repository.load_events("messages") == [appended]
    assert _jsonl(repository.session_path("messages")) == [appended]


def test_profile_repository_writes_same_doc_as_profile_module(tmp_path: Path) -> None:
    repository = FileProfileRepository(base_dir=tmp_path)
    fields = {
        "title": "Репозиторий",
        "style": "кратко",
        "format": "без кода",
        "tone": "формально",
        "constraints": ["без воды", "  ", "без воды"],
    }

    from_repo = repository.upsert_profile("repo-profile", **fields)
    from_module = profile.upsert_profile("direct-profile", base_dir=tmp_path, **fields)

    assert from_repo["ok"] is True
    assert from_module["ok"] is True
    assert from_repo["profile"] == {**from_module["profile"], "id": "repo-profile"}

    loaded = repository.load_profile("repo-profile")
    direct = profile.load_profile("direct-profile", base_dir=tmp_path)
    assert loaded is not None and direct is not None
    assert {**loaded, "id": "same"} == {**direct, "id": "same"}
    assert loaded["history"]
    assert loaded["constraints"] == ["без воды"]

    repo_path = tmp_path / "profiles" / "repo-profile.json"
    direct_path = tmp_path / "profiles" / "direct-profile.json"
    assert (
        repo_path.read_text(encoding="utf-8").replace("repo-profile", "direct-profile")
        == direct_path.read_text(encoding="utf-8")
    )
    assert repo_path.read_text(encoding="utf-8").endswith("\n")
    assert json.loads(repo_path.read_text(encoding="utf-8")) == loaded


def test_profile_repository_missing_profile_is_none(tmp_path: Path) -> None:
    repository = FileProfileRepository(base_dir=tmp_path)

    assert repository.load_profile("нет-профиля") is None
    assert repository.load_profile("нет-профиля") == profile.load_profile(
        "нет-профиля", base_dir=tmp_path
    )
    assert list((tmp_path / "profiles").glob("*.json")) == []


def test_profile_repository_unknown_field_is_rejected(tmp_path: Path) -> None:
    repository = FileProfileRepository(base_dir=tmp_path)

    rejected = repository.save_profile_from_tool("цвет", "синий", "session-1")

    assert rejected == {"ok": False, "error": "неизвестное поле"}
    assert rejected == profile.save_profile_from_tool(
        "цвет", "синий", "session-1", base_dir=tmp_path
    )
    assert list((tmp_path / "profiles").glob("*.json")) == []


def test_profile_repository_profile_for_session_uses_given_events(tmp_path: Path) -> None:
    repository = FileProfileRepository(base_dir=tmp_path)
    repository.write_fresh_profile(
        {
            "id": "bound",
            "title": "Привязанный",
            "style": "кратко",
            "format": "без кода",
            "tone": "нейтрально",
        }
    )

    events = [{"type": "profile_bind", "profile_id": "bound"}]

    assert repository.profile_for_session("session-1", events) == repository.load_profile(
        "bound"
    )
    assert repository.profile_for_session("session-1", []) is None
