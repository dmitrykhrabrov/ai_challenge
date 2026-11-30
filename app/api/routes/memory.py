"""Маршруты памяти и комнаты: очистка слоя, лента писем, сброс комнаты."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.schemas import ClearMemoryRequest
from app.day10 import load_room, reset_room
from app.memory import clear_memory_layer

router = APIRouter()


@router.post("/api/memory/clear")
def api_memory_clear(body: ClearMemoryRequest) -> dict[str, Any]:
    result = clear_memory_layer(body.layer, body.session_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "не очищено")
    return result


@router.get("/api/room")
def api_room(limit: int = 40) -> dict[str, Any]:
    messages = load_room(limit)
    return {"count": len(messages), "messages": messages}


@router.post("/api/room/reset")
def api_room_reset() -> dict[str, str]:
    reset_room()
    return {"status": "ok"}
