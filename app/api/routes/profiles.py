"""Маршруты профиля: список, просмотр, запись, привязка к чату, анкета."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.schemas import AnketaBody, ProfileBind, ProfileUpsert
from app.profile import (
    bind_profile,
    list_profiles,
    load_profile,
    profile_for_session,
    public_profile,
    render_profile,
    save_anketa,
    unbind_profile,
    upsert_profile,
)

router = APIRouter()


@router.get("/api/profiles")
def api_profiles() -> dict[str, Any]:
    return {"profiles": list_profiles()}


@router.get("/api/profiles/{profile_id}")
def api_profile_get(profile_id: str) -> dict[str, Any]:
    doc = load_profile(profile_id)
    if not doc:
        raise HTTPException(status_code=404, detail="нет профиля")
    view = public_profile(doc)
    view["preview"] = render_profile(doc)
    return view


@router.post("/api/profiles")
def api_profile_upsert(body: ProfileUpsert) -> dict[str, Any]:
    result = upsert_profile(
        body.profile_id,
        title=body.title,
        style=body.style,
        format=body.format,
        tone=body.tone,
        constraints=body.constraints,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "профиль не записан")
    return result


@router.get("/api/session/{session_id}/profile")
def api_session_profile(session_id: str) -> dict[str, Any]:
    doc = profile_for_session(session_id)
    if not doc:
        return {"profile_id": "", "profile": None, "preview": ""}
    view = public_profile(doc)
    return {"profile_id": view["id"], "profile": view, "preview": render_profile(doc)}


@router.post("/api/session/{session_id}/anketa")
def api_session_anketa(session_id: str, body: AnketaBody) -> dict[str, Any]:
    result = save_anketa(
        session_id,
        style=body.style,
        format=body.format,
        tone=body.tone,
        skip=body.skip,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "анкета не записана")
    return result


@router.post("/api/session/{session_id}/profile")
def api_session_profile_bind(session_id: str, body: ProfileBind) -> dict[str, Any]:
    if body.profile_id.strip():
        result = bind_profile(session_id, body.profile_id)
    else:
        result = unbind_profile(session_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "профиль не привязан")
    return result
