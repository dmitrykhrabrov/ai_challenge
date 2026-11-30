"""Юнит-тесты JSONL-хранилища сессии: append, формат, параллельные записи."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from app import session_store

pytestmark = pytest.mark.unit


def _read_lines(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_append_keeps_jsonl_format(tmp_path: Path) -> None:
    first = session_store.append_event(
        "format", {"type": "message", "role": "user", "content": "привет"}, base_dir=tmp_path
    )
    second = session_store.append_event(
        "format", {"type": "message", "role": "assistant", "content": "ответ"}, base_dir=tmp_path
    )

    assert list(first) == ["type", "role", "content", "v", "seq", "id", "ts"]
    assert first["v"] == 1
    assert first["seq"] == 0
    assert second["seq"] == 1
    assert first["id"].startswith("ev-")
    assert first["ts"].endswith("Z")

    path = tmp_path / "format.jsonl"
    raw = path.read_bytes()
    assert raw.endswith(os.linesep.encode("utf-8"))
    # Текстовый append писал системный перевод строки; формат не меняется.
    assert os.linesep.encode("utf-8") in raw
    assert _read_lines(path) == [first, second]


def test_parallel_appends_from_threads_do_not_lose_lines(tmp_path: Path) -> None:
    workers = 8
    per_worker = 30
    barrier = threading.Barrier(workers)
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            for step in range(per_worker):
                session_store.append_event(
                    "parallel",
                    {"type": "message", "role": "user", "content": f"{index}:{step}"},
                    base_dir=tmp_path,
                )
        except BaseException as exc:  # noqa: BLE001 - фиксируем и падаем в тесте
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    events = session_store.load_events("parallel", base_dir=tmp_path)
    assert len(events) == workers * per_worker
    assert len({event["seq"] for event in events}) == workers * per_worker
    assert [event["seq"] for event in events] == list(range(workers * per_worker))

    lines = _read_lines(tmp_path / "parallel.jsonl")
    assert len(lines) == workers * per_worker
    assert {line["content"] for line in lines} == {
        f"{index}:{step}" for index in range(workers) for step in range(per_worker)
    }


def test_repeated_read_returns_same_events(tmp_path: Path) -> None:
    for index in range(5):
        session_store.append_event(
            "repeat", {"type": "message", "role": "user", "content": f"m{index}"}, base_dir=tmp_path
        )

    first = session_store.load_events("repeat", base_dir=tmp_path)
    second = session_store.load_events("repeat", base_dir=tmp_path)
    assert first == second
    assert [event["seq"] for event in first] == list(range(5))
    assert session_store.session_preview(first) == "m0"


def test_append_compatible_with_old_files_and_broken_lines(tmp_path: Path) -> None:
    path = tmp_path / "old.jsonl"
    old = [
        {
            "type": "session_start",
            "session_id": "old",
            "system": "system",
            "model": "deepseek-flash",
            "v": 1,
            "seq": 0,
            "id": "ev-old-0",
            "ts": "2026-01-01T00:00:00.000Z",
        },
        {
            "type": "message",
            "role": "user",
            "content": "старое",
            "v": 1,
            "seq": 1,
            "id": "ev-old-1",
            "ts": "2026-01-01T00:00:01.000Z",
        },
    ]
    old_text = "\n".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in old)
    # Старый файл с LF, пустой строкой и обрезанной последней строкой.
    path.write_bytes(("\n\n" + old_text + "\n" + '{"type":"message","seq":2').encode("utf-8"))

    appended = session_store.append_event(
        "old", {"type": "message", "role": "assistant", "content": "новое"}, base_dir=tmp_path
    )

    assert appended["seq"] == 2
    events = session_store.load_events("old", base_dir=tmp_path)
    assert [event["seq"] for event in events] == [0, 1, 2]
    assert events[-1]["content"] == "новое"


def test_append_does_not_reread_whole_history(tmp_path: Path) -> None:
    path = tmp_path / "no-reread.jsonl"
    lines = [
        json.dumps(
            {"type": "message", "role": "user", "content": f"m{index}", "v": 1, "seq": index},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for index in range(20)
    ]
    path.write_text(os.linesep.join(lines) + os.linesep, encoding="utf-8")

    with mock.patch.object(session_store, "load_events", side_effect=AssertionError("full reread")):
        appended = session_store.append_event(
            "no-reread", {"type": "message", "role": "user", "content": "next"}, base_dir=tmp_path
        )

    assert appended["seq"] == 20
    assert len(session_store.load_events("no-reread", base_dir=tmp_path)) == 21


def test_explicit_seq_is_kept_and_reset_clears_cache(tmp_path: Path) -> None:
    session_store.append_event("seq", {"type": "message", "content": "a", "seq": 10}, base_dir=tmp_path)
    appended = session_store.append_event("seq", {"type": "message", "content": "b"}, base_dir=tmp_path)
    assert appended["seq"] == 11

    session_store.reset_session("seq", base_dir=tmp_path)
    fresh = session_store.append_event("seq", {"type": "message", "content": "c"}, base_dir=tmp_path)
    assert fresh["seq"] == 0
