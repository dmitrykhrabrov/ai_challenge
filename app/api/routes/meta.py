"""Служебные маршруты: /health, /api/meta и отдача UI (index.html)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import (
    AGENT_CONTEXT_MODE,
    AGENT_KEEP_LAST,
    AGENT_SESSION_ID,
    AGENT_SUMMARIZE_EVERY,
    CONTEXT_WINDOW,
    DEEPSEEK_MODEL,
    USD_RUB_RATE,
    tape_window_presets,
)

router = APIRouter()

# Каталог статики: app/static. Тот же путь, что был в app/main.py.
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/")
def ui_index() -> FileResponse:
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Нет app/static/index.html")
    return FileResponse(index)


@router.get("/api/meta")
def api_meta() -> dict[str, Any]:
    return {
        "model": DEEPSEEK_MODEL,
        "usd_rub_rate": USD_RUB_RATE,
        "tools_ring": 5,
        "default_session_id": AGENT_SESSION_ID,
        "context_mode": AGENT_CONTEXT_MODE,
        "keep_last": AGENT_KEEP_LAST,
        "summarize_every": AGENT_SUMMARIZE_EVERY,
        "context_window": CONTEXT_WINDOW,
        "tape_windows": tape_window_presets(),
    }
