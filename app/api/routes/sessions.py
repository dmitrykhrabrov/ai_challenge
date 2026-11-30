"""Маршруты сессий: список, поиск, создание, просмотр, сброс."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request

from app import session_store

router = APIRouter()


@router.get("/api/sessions")
def api_sessions_list() -> dict[str, Any]:
    return {"sessions": session_store.list_sessions()}


@router.get("/api/sessions/search")
def api_sessions_search(
    q: str = "",
    limit: int = 40,
    per_session: int = 5,
) -> dict[str, Any]:
    """Поиск по текстам сообщений во всех чатах (JSONL)."""
    query = (q or "").strip()
    hits = session_store.search_sessions(
        query,
        limit=limit,
        per_session=per_session,
    )
    return {"q": query, "count": len(hits), "hits": hits}


@router.post("/api/session/new")
async def api_session_new(request: Request) -> dict[str, str]:
    sid = session_store.new_session_id()
    role = ""
    if request.headers.get("content-type", "").startswith("application/json"):
        raw = await request.body()
        if raw:
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {}
            role = str((payload or {}).get("role") or "").strip().lower()
    if role:
        from app.day10 import register_role

        register_role(sid, role)
    return {"status": "ok", "session_id": sid, "role": role}


@router.get("/api/session/{session_id}")
def api_session_get(session_id: str) -> dict[str, Any]:
    return session_store.session_public_view(session_id)


@router.post("/api/session/{session_id}/reset")
def api_session_reset(session_id: str) -> dict[str, str]:
    session_store.reset_session(session_id)
    return {"status": "ok", "session_id": session_id}
