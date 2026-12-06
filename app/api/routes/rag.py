"""Маршруты дня 22: ``POST /rag/ask`` и страница ``GET /rag``.

Роут — тонкая обёртка над ``app.rag.ask_rag``: поиск, контекст, LLM и
ссылки живут в одном пайплайне, который зовёт и раннер прогона.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.api.errors import agent_http_errors
from app.api.schemas import (
    RagAskRequest,
    RagAskResponse,
    RagQuote,
    RagRetrieval,
    RagRetrievalResult,
    RagSource,
)
from app.api.routes.meta import STATIC_DIR
from app.rag import DAY23_VARIANTS, ask_rag

router = APIRouter()


@router.post("/rag/ask", response_model=RagAskResponse)
async def rag_ask(body: RagAskRequest) -> RagAskResponse:
    """Вопрос → поиск → контекст → LLM → ответ со ссылками."""
    variant = (body.retrieval_variant or "").strip().lower() or None
    if variant is not None and variant not in DAY23_VARIANTS:
        # Без тихого fallback на structural: неизвестный вариант — ошибка клиента.
        raise HTTPException(status_code=422, detail="invalid_variant")
    try:
        result = await ask_rag(body.prompt, body.mode, retrieval_variant=variant)
    except Exception as exc:  # noqa: BLE001 - ошибки LLM как у /chat
        raise agent_http_errors(exc) from exc

    retrieval = None
    raw_retrieval = result.get("retrieval")
    if isinstance(raw_retrieval, dict):
        retrieval = RagRetrieval(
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
    return RagAskResponse(
        answer=result["answer"],
        mode=result["mode"],
        model=result.get("model"),
        decision=result["decision"],
        sources=[RagSource(**item) for item in result.get("sources") or []],
        retrieval=retrieval,
        citations_valid=bool(result.get("citations_valid")),
        quotes=[RagQuote(**item) for item in result.get("quotes") or []],
        quotes_valid=bool(result.get("quotes_valid")),
        refusal_reason=result.get("refusal_reason"),
        usage=result.get("usage"),
        latency_ms=int(result.get("latency_ms") or 0),
    )


@router.get("/rag")
def rag_page() -> FileResponse:
    page = STATIC_DIR / "rag.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="Нет app/static/rag.html")
    return FileResponse(page)
