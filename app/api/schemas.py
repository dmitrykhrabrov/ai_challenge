"""DTO HTTP-слоя: тела запросов/ответов и маппинг результата агента.

Имена и поля — прежний контракт ``app/main.py``: ``ChatRequest``,
``ChatResponse``, ``AgentRequest``, ``AgentResponse``, ``ProfileUpsert``,
``ProfileBind``, ``ClearMemoryRequest``. День 22 добавляет ``RagAskRequest``
и ``RagAskResponse``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from app.config import DEFAULT_REASONING_EFFORT

if TYPE_CHECKING:  # pragma: no cover - только для типов, без импорта агента
    from app.agent import AgentResult

ReasoningEffort = Literal["none", "low", "high", "max"]

ContextMode = Literal[
    "full",
    "summary_simple",
    "summary_facts",
    "summary_rules",
    "sliding_window",
    "sticky_facts",
    "memory_layers",
]


class ChatRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="Промпт для модели")
    system: str | None = Field(default=None, description="System-сообщение")
    reasoning_effort: ReasoningEffort = Field(
        default_factory=lambda: DEFAULT_REASONING_EFFORT,  # type: ignore[arg-type]
        description="none|low|high|max",
    )
    max_tokens: int | None = Field(default=None, ge=1, le=393216)
    stop: str | list[str] | None = None
    response_format: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)


class ChatResponse(BaseModel):
    answer: str
    model: str | None = None
    usage: dict | None = None
    finish_reason: str | None = None
    reasoning_effort: str | None = None
    request: dict | None = None
    cost: dict[str, Any] | None = None


class AgentRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="Запрос пользователя агенту")
    system: str | None = Field(default=None, description="Переопределить system prompt")
    session_id: str | None = Field(
        default=None,
        description="ID JSONL-сессии (день 7). По умолчанию AGENT_SESSION_ID.",
    )
    reasoning_effort: ReasoningEffort = Field(
        default_factory=lambda: DEFAULT_REASONING_EFFORT,  # type: ignore[arg-type]
    )
    temperature: float | None = Field(default=0.2, ge=0, le=2)
    max_iterations: int | None = Field(default=None, ge=1, le=20)
    context_mode: ContextMode | None = Field(
        default=None,
        description="memory_layers. Старые режимы в сборке больше не выбираются",
    )
    keep_last: int | None = Field(
        default=None,
        ge=1,
        le=100,
        description="Сырой хвост после сжатия",
    )
    summarize_every: int | None = Field(
        default=None,
        ge=1,
        le=200,
        description="Сжимать когда uncovered >= keep_last + summarize_every",
    )
    tail_tokens: int | None = Field(
        default=None,
        ge=200,
        le=20000,
        description="Бюджет хвоста в токенах для sliding_window и sticky_facts",
    )
    context_window: int | None = Field(
        default=None,
        ge=1,
        description="Окно W сборки ленты. Пусто — окно модели. Больше модели обрезается.",
    )
    profile_id: str | None = Field(
        default=None,
        description="Профиль этого чата. Пустая строка снимает привязку, null не меняет её.",
    )


class AgentToolTraceItem(BaseModel):
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    duration_ms: float | None = None


class AgentLlmStep(BaseModel):
    iteration: int
    kind: str  # tools | final
    model: str | None = None
    duration_ms: float
    usage: dict[str, int] = Field(default_factory=dict)
    tool_names: list[str] = Field(default_factory=list)
    cost: dict[str, Any] = Field(default_factory=dict)


class AgentResponse(BaseModel):
    answer: str
    model: str | None = None
    iterations: int
    stopped_reason: str
    session_id: str | None = None
    usage_total: dict[str, int] | None = None
    model_time_ms: float | None = None
    wall_time_ms: float | None = None
    cost_total: dict[str, Any] | None = None
    context: dict[str, Any] | None = None
    llm_steps: list[AgentLlmStep] = Field(default_factory=list)
    tool_trace: list[AgentToolTraceItem] = Field(default_factory=list)


class ClearMemoryRequest(BaseModel):
    layer: Literal["long", "working", "tape"]
    session_id: str = ""


class ProfileUpsert(BaseModel):
    profile_id: str = Field(..., min_length=1)
    title: str = ""
    style: str = "обычно"
    format: str = "свободно"
    tone: str = "нейтрально"
    constraints: list[str] = Field(default_factory=list)


class ProfileBind(BaseModel):
    profile_id: str = ""


class RagAskRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="Вопрос пользователя")
    mode: Literal["rag", "no_rag"] = Field(..., description="rag или no_rag")
    retrieval_variant: str | None = Field(
        default=None,
        description=(
            "Вариант дня 23: vector|vector_filter|hybrid|hybrid_rewrite. "
            "Неизвестный — 422/invalid_variant, без тихого fallback."
        ),
    )


class RagSource(BaseModel):
    n: int
    chunk_id: str
    source: str
    section: str | None = None
    # У чисто лексического кандидата дня 23 cosine отсутствует: null, не 0.
    score: float | None = None


class RagQuote(BaseModel):
    """Цитата дня 24: текст как написала модель и результат сверки с чанком."""

    n: int
    chunk_id: str
    source: str
    section: str | None = None
    quote: str
    found: bool
    normalized: bool
    reason: Literal[
        "short", "not_in_chunk", "parse_error", "invalid_ref", "too_long"
    ] | None = None
    chars: int


class RagRetrievalResult(BaseModel):
    rank: int
    chunk_id: str
    # У чисто лексического кандидата дня 23 cosine отсутствует: null, не 0.
    score: float | None = None
    source: str | None = None
    section: str | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    channels: list[str] | None = None


class RagRetrieval(BaseModel):
    state: Literal["found", "empty", "error"]
    strategy: str
    k: int
    threshold: float | None = None
    top1: float | None = None
    top2: float | None = None
    margin: float | None = None
    error_kind: str | None = None
    results: list[RagRetrievalResult] = Field(default_factory=list)
    # День 23: аддитивные поля, у дня 22 остаются None.
    variant: str | None = None
    k_before: int | None = None
    k_after: int | None = None
    quotas: dict[str, int] | None = None
    per_channel: dict[str, list[dict[str, Any]]] | None = None
    rerank_gate: dict[str, Any] | None = None


class RagAskResponse(BaseModel):
    answer: str
    mode: Literal["rag", "no_rag"]
    model: str | None = None
    decision: Literal["answer", "uncertain", "not_found", "unavailable"]
    sources: list[RagSource] = Field(default_factory=list)
    retrieval: RagRetrieval | None = None
    citations_valid: bool
    # День 24: аддитивные поля, старый контракт не меняется.
    quotes: list[RagQuote] = Field(default_factory=list)
    quotes_valid: bool = False
    refusal_reason: str | None = None
    usage: dict | None = None
    latency_ms: int


class ChatRagRequest(BaseModel):
    """День 25: реплика в чат с историей, памятью и RAG."""

    session_id: str | None = Field(
        default=None,
        description="ID сессии; без него создаётся новый и возвращается.",
    )
    prompt: str = Field(..., min_length=1, description="Реплика пользователя")


class ChatRagResponse(BaseModel):
    """Ответ одного хода чата. Поля аддитивны к дню 22–24."""

    session_id: str
    turn: int
    turn_kind: Literal["rag", "clarification", "memory"]
    answer: str
    decision: Literal["answer", "uncertain", "not_found", "unavailable"]
    sources: list[RagSource] = Field(default_factory=list)
    quotes: list[RagQuote] = Field(default_factory=list)
    restored_question: str
    ambiguous: bool = False
    candidates: list[str] = Field(default_factory=list)
    used_turns: list[int] = Field(default_factory=list)
    retrieval: RagRetrieval | None = None
    refusal_reason: str | None = None
    latency_ms: int
    usage: dict | None = None


class ChatRagHistoryTurn(BaseModel):
    turn: int
    user: str
    assistant: str
    sources: list[RagSource] = Field(default_factory=list)
    restored_question: str = ""
    decision: str | None = None
    refusal_reason: str | None = None
    turn_kind: str = "rag"
    candidates: list[str] = Field(default_factory=list)


class ChatRagHistoryResponse(BaseModel):
    session_id: str
    turns: list[ChatRagHistoryTurn] = Field(default_factory=list)



def _to_agent_response(result: AgentResult) -> AgentResponse:
    return AgentResponse(
        answer=result.answer,
        model=result.model,
        iterations=result.iterations,
        stopped_reason=result.stopped_reason,
        session_id=result.session_id,
        usage_total=result.usage_total or None,
        model_time_ms=round(result.model_time_ms),
        wall_time_ms=round(result.wall_time_ms),
        cost_total=result.cost_total or None,
        context=result.context or None,
        llm_steps=[
            AgentLlmStep(
                iteration=s.iteration,
                kind=s.kind,
                model=s.model,
                duration_ms=round(s.duration_ms),
                usage=s.usage,
                tool_names=s.tool_names,
                cost=s.cost,
            )
            for s in result.llm_steps
        ],
        tool_trace=[
            AgentToolTraceItem(
                name=t.name,
                arguments=t.arguments,
                result=t.result,
                duration_ms=round(t.duration_ms),
            )
            for t in result.tool_trace
        ],
    )
