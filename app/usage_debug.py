"""Полный usage провайдера в отдельный JSONL. В ленту чата не пишется."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_PATH = Path(__file__).resolve().parent.parent / "data" / "debug" / "llm_usage.jsonl"

_CACHE_KEYS = (
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)


def log_llm_usage(
    usage: dict[str, Any] | None,
    *,
    source: str,
    session_id: str = "",
    model: str | None = None,
    iteration: int | None = None,
    finish_reason: str | None = None,
    duration_ms: float | None = None,
) -> None:
    """Одна строка на вызов модели. Ошибка записи не роняет ответ."""
    raw = usage if isinstance(usage, dict) else {}
    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "session_id": session_id or "",
        "model": model,
        "iteration": iteration,
        "finish_reason": finish_reason,
        "duration_ms": None if duration_ms is None else round(float(duration_ms), 1),
        "usage": raw,
        "cache_fields_present": all(key in raw for key in _CACHE_KEYS),
    }
    try:
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        with _LOCK:
            _PATH.parent.mkdir(parents=True, exist_ok=True)
            with _PATH.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        return
