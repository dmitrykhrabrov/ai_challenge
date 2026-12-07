"""Маршруты дня 25: ``POST /rag/chat``, история и страница ``GET /chat-rag``.

Роут — тонкая обёртка над ``app.day25_chat``: история, восстановление
вопроса, память задачи и вызов ``ask_rag`` живут в сервисе. ``/rag/ask``
остаётся stateless и не меняется.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.api.errors import agent_http_errors
from app.api.schemas import (
    ChatRagHistoryResponse,
    ChatRagHistoryTurn,
    ChatRagRequest,
    ChatRagResponse,
    RagQuote,
    RagRetrieval,
    RagRetrievalResult,
    RagSource,
)
from app.api.routes.meta import STATIC_DIR
from app.day25_chat import chat_history, run_turn

router = APIRouter()


def _retrieval(raw_retrieval: dict | None) -> RagRetrieval | None:
    if not isinstance(raw_retrieval, dict):
        return None
    return RagRetrieval(
        state=raw_retrieval["state"],
        strategy=raw_retrieval["strategy"],
        k=raw_retrieval["k"],
        threshold=raw_retrieval.get("threshold"),
        top1=raw_retrieval.get("top1"),
        top2=raw_retrieval.get("top2"),
        margin=raw_retrieval.get("margin"),
        error_kind=raw_retrieval.get("error_kind"),
        variant=raw_retrieval.get("variant"),
        k_before=raw_retrieval.get("k_before"),
        k_after=raw_retrieval.get("k_after"),
        quotas=raw_retrieval.get("quotas"),
        per_channel=raw_retrieval.get("per_channel"),
        rerank_gate=raw_retrieval.get("rerank_gate"),
        results=[
            RagRetrievalResult(
                rank=item["rank"],
                chunk_id=item["chunk_id"],
                score=item.get("score"),
                source=item.get("source"),
                section=item.get("section"),
                rrf_score=item.get("rrf_score"),
                rerank_score=item.get("rerank_score"),
                channels=item.get("channels"),
            )
            for item in raw_retrieval.get("results") or []
        ],
    )


@router.post("/rag/chat", response_model=ChatRagResponse)
async def rag_chat(body: ChatRagRequest) -> ChatRagResponse:
    """Один ход чата: история → восстановление → поиск → ответ → событие."""
    try:
        result = await run_turn(body.session_id, body.prompt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - ошибки LLM как у /rag/ask
        raise agent_http_errors(exc) from exc
    return ChatRagResponse(
        session_id=result["session_id"],
        turn=int(result["turn"]),
        turn_kind=result["turn_kind"],
        answer=result["answer"],
        decision=result["decision"],
        sources=[RagSource(**item) for item in result.get("sources") or []],
        quotes=[RagQuote(**item) for item in result.get("quotes") or []],
        restored_question=str(result.get("restored_question") or ""),
        ambiguous=bool(result.get("ambiguous")),
        candidates=list(result.get("candidates") or []),
        used_turns=[int(item) for item in result.get("used_turns") or []],
        retrieval=_retrieval(result.get("retrieval")),
        refusal_reason=result.get("refusal_reason"),
        latency_ms=int(result.get("latency_ms") or 0),
        usage=result.get("usage"),
    )


@router.get("/rag/chat/history", response_model=ChatRagHistoryResponse)
def rag_chat_history(session_id: str) -> ChatRagHistoryResponse:
    """Полные ходы сессии; неполные пары не отдаются."""
    if not (session_id or "").strip():
        raise HTTPException(status_code=422, detail="session_id обязателен")
    data = chat_history(session_id)
    return ChatRagHistoryResponse(
        session_id=data["session_id"],
        turns=[ChatRagHistoryTurn(**item) for item in data["turns"]],
    )


@router.get("/chat-rag")
def chat_rag_page() -> FileResponse:
    page = STATIC_DIR / "chat_rag.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="Нет app/static/chat_rag.html")
    return FileResponse(page)
