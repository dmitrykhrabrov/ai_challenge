"""Маршруты прямого чата: /chat и /chat/text (без агентского цикла)."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from app.api.errors import agent_http_errors
from app.api.schemas import ChatRequest, ChatResponse
from app.deepseek_client import chat_completion, extract_finish_reason, extract_text
from app.pricing import estimate_usage_cost

router = APIRouter()


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest) -> ChatResponse:
    """Принять промпт и параметры → вызвать DeepSeek → вернуть ответ."""
    request_echo = body.model_dump(exclude_none=True)
    try:
        raw = await chat_completion(
            body.prompt,
            system=body.system,
            reasoning_effort=body.reasoning_effort,
            max_tokens=body.max_tokens,
            stop=body.stop,
            response_format=body.response_format,
            temperature=body.temperature,
            top_p=body.top_p,
        )
        answer = extract_text(raw)
        finish_reason = extract_finish_reason(raw)
    except Exception as exc:  # noqa: BLE001
        raise agent_http_errors(exc) from exc

    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else None
    from app.usage_debug import log_llm_usage

    log_llm_usage(usage, source="chat", model=raw.get("model"), finish_reason=finish_reason)
    return ChatResponse(
        answer=answer,
        model=raw.get("model"),
        usage=usage,
        finish_reason=finish_reason,
        reasoning_effort=body.reasoning_effort,
        request=request_echo,
        cost=estimate_usage_cost(usage, model=raw.get("model")),
    )


@router.post("/chat/text", response_class=PlainTextResponse)
async def chat_text(body: ChatRequest) -> str:
    result = await chat(body)
    return result.answer
