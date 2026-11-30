"""Маршруты агента: /agent, /agent/text и SSE /agent/stream."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, StreamingResponse

from app.agent import run_agent
from app.api.errors import agent_http_errors
from app.api.schemas import AgentRequest, AgentResponse, _to_agent_response
from app.config import AGENT_SESSION_ID

router = APIRouter()


def _session_id(body: AgentRequest) -> str:
    return (body.session_id or AGENT_SESSION_ID).strip() or AGENT_SESSION_ID


@router.post("/agent", response_model=AgentResponse)
async def agent(body: AgentRequest, request: Request) -> AgentResponse:
    """Агент: цикл LLM ↔ tools + JSONL-сессия (день 7)."""
    try:
        result = await run_agent(
            body.prompt,
            system=body.system,
            session_id=_session_id(body),
            reasoning_effort=body.reasoning_effort,
            temperature=body.temperature,
            max_iterations=body.max_iterations,
            context_mode=body.context_mode,
            keep_last=body.keep_last,
            summarize_every=body.summarize_every,
            tail_tokens=body.tail_tokens,
            context_window=body.context_window,
            profile_id=body.profile_id,
            mcp_hub=getattr(request.app.state, "mcp_hub", None),
        )
    except Exception as exc:  # noqa: BLE001
        raise agent_http_errors(exc) from exc
    return _to_agent_response(result)


@router.post("/agent/text", response_class=PlainTextResponse)
async def agent_text(body: AgentRequest, request: Request) -> str:
    result = await agent(body, request)
    return result.answer


@router.post("/agent/stream")
async def agent_stream(body: AgentRequest, request: Request) -> StreamingResponse:
    """SSE: live progress (llm/tools) + финальный result."""

    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def on_progress(kind: str, data: dict[str, Any]) -> None:
        queue.put_nowait({"event": kind, "data": data})

    async def runner() -> None:
        try:
            result = await run_agent(
                body.prompt,
                system=body.system,
                session_id=_session_id(body),
                reasoning_effort=body.reasoning_effort,
                temperature=body.temperature,
                max_iterations=body.max_iterations,
                context_mode=body.context_mode,
                keep_last=body.keep_last,
                summarize_every=body.summarize_every,
                tail_tokens=body.tail_tokens,
                context_window=body.context_window,
                on_progress=on_progress,
                profile_id=body.profile_id,
                mcp_hub=getattr(request.app.state, "mcp_hub", None),
            )
            await queue.put(
                {
                    "event": "result",
                    "data": _to_agent_response(result).model_dump(),
                }
            )
        except Exception as exc:  # noqa: BLE001
            http_exc = agent_http_errors(exc)
            await queue.put(
                {
                    "event": "error",
                    "data": {"status": http_exc.status_code, "detail": http_exc.detail},
                }
            )
        finally:
            await queue.put(None)

    async def event_gen():
        task = asyncio.create_task(runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                payload = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {item['event']}\ndata: {payload}\n\n"
        finally:
            await task

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
