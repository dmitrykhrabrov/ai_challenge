"""Межпроцессная блокировка JSONL-сессии: два spawn-процесса пишут один файл."""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

WORKERS = 2
EVENTS_PER_WORKER = 40


def _write_events(base_dir: str, session_id: str, worker: int, count: int) -> None:
    """Точка входа spawn-процесса: только append, без доступа к тесту."""
    from app import session_store

    root = Path(base_dir)
    for index in range(count):
        session_store.append_event(
            session_id,
            {
                "type": "message",
                "role": "user",
                "content": f"{worker}:{index}",
            },
            base_dir=root,
        )


def test_two_spawn_processes_share_one_session_without_lost_or_broken_lines(
    tmp_path: Path,
) -> None:
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(
            target=_write_events,
            args=(str(tmp_path), "shared", worker, EVENTS_PER_WORKER),
        )
        for worker in range(WORKERS)
    ]

    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=120)
    assert [process.exitcode for process in processes] == [0, 0]

    from app import session_store

    events = session_store.load_events("shared", base_dir=tmp_path)
    total = WORKERS * EVENTS_PER_WORKER
    assert len(events) == total
    assert {event["type"] for event in events} == {"message"}
    assert {event["role"] for event in events} == {"user"}

    seqs = [event["seq"] for event in events]
    assert len(set(seqs)) == total
    assert seqs == sorted(seqs)
    assert seqs == list(range(total))
    assert {event["content"] for event in events} == {
        f"{worker}:{index}"
        for worker in range(WORKERS)
        for index in range(EVENTS_PER_WORKER)
    }

    path = tmp_path / "shared.jsonl"
    raw = path.read_bytes()
    assert raw.endswith(b"\n")
    lines = raw.decode("utf-8").splitlines()
    assert len(lines) == total
    parsed = [json.loads(line) for line in lines if line.strip()]
    assert len(parsed) == total
    assert [item["seq"] for item in parsed] == seqs
