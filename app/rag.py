"""День 22 + день 24: RAG «вопрос → поиск → контекст → LLM → ответ».

Один пайплайн для двух мод: ``rag`` (пять чанков structural, ссылки ``[n]``)
и ``no_rag`` (то же ядро промпта, без контекста и без инструментов). Моды
stateless: ни сессии, ни истории, ни профиля, ни памяти.

День 24 добавляет обязательные цитаты ``[n] «фрагмент»``, их разбор и сверку
с текстом своего чанка, а также гейт релевантности: при слабом контексте
LLM не вызывается, ответ — отказ с просьбой уточнить.

Теневая выдача (k=10, порог 0) считается тем же кодом поиска только для
журнала прогона и на ответ не влияет.
"""

from __future__ import annotations

import hashlib
import json
import re
import string
import time
import unicodedata
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app import config
from app.agent_flow.prompts import RAG_CONTEXT_RULES, RAG_SYSTEM
from app.day21_search import search_candidates, search_documents
from app.day23_retrieval import VARIANTS as DAY23_VARIANTS
from app.day23_retrieval import search_variant
from app.deepseek_client import chat_completion_messages, extract_text

RAG_STRATEGY = "structural"
RAG_K = 5
SHADOW_K = 10
SHADOW_THRESHOLD = 0.0
UNCERTAIN_TOP1 = 0.40
TEMPERATURE = 0.2
NOT_FOUND_ANSWER = "В найденных чанках этого нет."
DAY23_RERANK_VARIANTS = ("vector_filter", "hybrid_rewrite")

# День 24: цитаты, сверка с чанком и отказ по порогу.
QUOTE_MAX_CHARS = 500
QUOTE_MIN_WORDS = 3
REFUSAL_HEAD = "В найденных чанках этого нет."
REFUSAL_MARKER = "в найденных чанках этого нет"
CLARIFICATION_MARKER = "уточните"
REFUSAL_TOPICS_TAIL = "Уточните, о чём речь: {topics}."
REFUSAL_NO_TOPICS_TAIL = "Уточните, о каком разделе, классе или процессе речь."
ELLIPSIS_RE = re.compile(r"\s*(?:…|\.{3})\s*")
FENCE_RE = re.compile(r"```[^\n`]*\n?(.*?)```", re.S)
QUOTE_OPENERS = {"«": "»", "“": "”", '"': '"'}
QUOTE_TRANSLATION = str.maketrans(
    {
        "«": '"',
        "»": '"',
        "“": '"',
        "”": '"',
        "„": '"',
        "‟": '"',
        "″": '"',
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "′": "'",
        "—": "-",
        "–": "-",
        "−": "-",
    }
)
TRIM_PUNCTUATION = string.punctuation + "«»“”„‟‘’‚‛…–—−"
_IDENTIFIER_RE = re.compile(
    r"(?:[a-z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*)"
    r"|(?:[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*)"
    r"|(?:[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+)"
    r"|(?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)"
    r"|(?:[A-Z][A-Za-z0-9]*)"
    r"|(?:\d)"
)

CITATION_RE = re.compile(r"\[(\d+)\]")

SearchFn = Callable[..., Awaitable[dict[str, Any]]]
LlmFn = Callable[..., Awaitable[dict[str, Any]]]


def manifest_info() -> dict[str, Any]:
    """Параметры индекса для ответа и журнала: всё берётся из манифеста."""
    path = Path(config.DAY21_INDEX_DIR) / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    embedder = data.get("embedder") if isinstance(data.get("embedder"), dict) else {}
    try:
        threshold = float(data.get("threshold"))
    except (TypeError, ValueError):
        threshold = float(config.DAY21_SEARCH_THRESHOLD)
    return {
        "corpus_hash": data.get("corpus_hash"),
        "built_at": data.get("built_at"),
        "embedder": embedder.get("id"),
        "threshold": threshold,
    }


def _as_text(value: Any) -> str:
    return "" if value is None else str(value)


def build_context(results: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Пронумерованные блоки ``[n]``: порядок, дедуп, текст целиком.

    Если в строке есть ``rank`` (routed v2), порядок задаёт он: RRF уже
    решил, что важнее, а ``score`` остаётся cosine для порога и решения.
    Без ``rank`` поведение прежнее — по ``score``.
    """
    def order_key(item: dict[str, Any]) -> tuple[int, int, float]:
        rank = item.get("rank")
        try:
            value = int(rank)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return (0, value, 0.0)
        return (1, 0, -float(item.get("score") or 0.0))

    ordered = sorted(
        (dict(item) for item in results),
        key=order_key,
    )
    seen_chunks: set[str] = set()
    seen_texts: set[str] = set()
    blocks: list[dict[str, Any]] = []
    for item in ordered:
        chunk_id = _as_text(item.get("chunk_id"))
        text = _as_text(item.get("text"))
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if chunk_id and chunk_id in seen_chunks:
            continue
        if text_hash in seen_texts:
            continue
        if chunk_id:
            seen_chunks.add(chunk_id)
        seen_texts.add(text_hash)
        blocks.append(
            {
                "n": len(blocks) + 1,
                "chunk_id": chunk_id,
                "source": _as_text(item.get("source")),
                "section": _as_text(item.get("section")),
                "score": float(item.get("score") or 0.0),
                "text": text,
                "text_hash": text_hash,
            }
        )
    lines: list[str] = []
    for block in blocks:
        lines.append(
            f"[{block['n']}] source={block['source']}; "
            f"section={block['section']}; chunk_id={block['chunk_id']}"
        )
        lines.append(block["text"])
        lines.append("")
    return "\n".join(lines).strip(), blocks


def build_messages(
    prompt: str,
    blocks: list[dict[str, Any]],
    mode: str,
) -> list[dict[str, Any]]:
    """Сообщения LLM. Блок контекста и правила — только в ``rag``."""
    if mode == "rag":
        context = _render_blocks(blocks)
        system = f"{RAG_SYSTEM}\n\n{RAG_CONTEXT_RULES}"
        user = f"Контекст:\n\n{context}\n\nВопрос: {prompt}"
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
    return [
        {"role": "system", "content": RAG_SYSTEM},
        {"role": "user", "content": prompt},
    ]


def _render_blocks(blocks: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for block in blocks:
        lines.append(
            f"[{block['n']}] source={block['source']}; "
            f"section={block['section']}; chunk_id={block['chunk_id']}"
        )
        lines.append(_as_text(block.get("text")))
        lines.append("")
    return "\n".join(lines).strip()


# ---------------------------------------------------------------------------
# День 24: разбор цитат, нормализация и сверка с текстом чанка
# ---------------------------------------------------------------------------


def _word_count(text: str) -> int:
    return len(re.findall(r"\w+", text, re.UNICODE))


def _has_exact_token(text: str) -> bool:
    """Число или идентификатор: короткая цитата с ним не отбрасывается."""
    for raw in text.split():
        token = raw.strip(TRIM_PUNCTUATION)
        if not token:
            continue
        if _IDENTIFIER_RE.search(token):
            return True
    return False


def normalize_text(text: str, *, trim: bool = False) -> str:
    """Нормализация дня 24: NFKC, пробелы, перенос, кавычки/тире, casefold."""
    value = unicodedata.normalize("NFKC", _as_text(text))
    value = value.replace("\u00ad", "")
    value = re.sub(r"\s+", " ", value)
    value = value.translate(QUOTE_TRANSLATION)
    value = value.casefold()
    if trim:
        value = value.strip().strip(TRIM_PUNCTUATION)
    return value


def _truncate_quote(text: str) -> str:
    if len(text) <= QUOTE_MAX_CHARS:
        return text
    cut = text[:QUOTE_MAX_CHARS]
    boundary = max(cut.rfind(" "), cut.rfind("\n"), cut.rfind("\t"))
    if boundary > 0:
        cut = cut[:boundary]
    return cut.rstrip()


def normalize_answer_format(answer: str) -> tuple[str, bool]:
    """Снять код-фенсы и развернуть JSON с полем ``answer``.

    Возвращает текст для разбора и признак нарушения формата. Повторного
    вызова LLM нет: что пришло, то и разбираем.
    """
    text = _as_text(answer)
    violation = False
    if "```" in text:
        violation = True
        fenced = FENCE_RE.findall(text)
        if fenced:
            text = "\n".join(fenced).strip()
        else:
            text = text.replace("```", "").strip()
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            data = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("answer"), str):
            text = data["answer"]
            violation = True
    return text.strip(), violation


def parse_quotes(answer: str) -> tuple[list[dict[str, Any]], int]:
    """Пары ``(n, цитата)`` из текста ответа.

    Цитата привязывается к ближайшему предшествующему ``[n]``; несколько
    номеров подряд — к последнему. Цитата без номера попадает в
    ``unlinked_quotes``. Незакрытая — ``parse_error``, длинная — ``too_long``.
    """
    text = _as_text(answer)
    entries: list[dict[str, Any]] = []
    unlinked = 0
    last_n = 0
    index = 0
    while index < len(text):
        if text[index] == "[":
            match = CITATION_RE.match(text, index)
            if match:
                last_n = int(match.group(1))
                index = match.end()
                continue
        opener = text[index]
        closer = QUOTE_OPENERS.get(opener)
        if closer is None:
            index += 1
            continue

        depth = 1
        cursor = index + 1
        closed = False
        while cursor < len(text):
            char = text[cursor]
            if opener == closer:
                if char == closer:
                    depth -= 1
                    if depth == 0:
                        closed = True
                        break
            else:
                if char == opener:
                    depth += 1
                elif char == closer:
                    depth -= 1
                    if depth == 0:
                        closed = True
                        break
            cursor += 1

        content = text[index + 1 : cursor]
        end = cursor + 1 if closed else len(text)
        index = end
        # Перенос строки внутри цитаты склеивается в пробел.
        content = content.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
        content = content.strip()
        if not content:
            continue
        entry: dict[str, Any] = {"n": last_n, "quote": content, "reason": None}
        if not closed:
            entry["reason"] = "parse_error"
        elif len(content) > QUOTE_MAX_CHARS:
            entry["quote"] = _truncate_quote(content)
            entry["reason"] = "too_long"
        entries.append(entry)
        if last_n == 0:
            unlinked += 1
    return entries, unlinked


def check_quote(quote: str, chunk_text: str) -> tuple[bool, bool, str | None]:
    """Сверить цитату с текстом чанка.

    Возвращает ``(found, normalized, reason)``. Многоточие делит цитату на
    фрагменты; подтверждена только если найдены все. Пересказ не спасается.
    """
    fragments = [part.strip() for part in ELLIPSIS_RE.split(_as_text(quote)) if part.strip()]
    if not fragments:
        return False, False, "not_in_chunk"
    if _word_count(quote) < QUOTE_MIN_WORDS and not _has_exact_token(quote):
        return False, False, "short"
    normalized_chunk = normalize_text(chunk_text)
    any_normalized = False
    for fragment in fragments:
        if fragment in chunk_text:
            continue
        normalized_fragment = normalize_text(fragment, trim=True)
        if normalized_fragment and normalized_fragment in normalized_chunk:
            any_normalized = True
            continue
        return False, False, "not_in_chunk"
    return True, any_normalized, None


def extract_quotes(
    answer: str,
    blocks: list[dict[str, Any]],
    citations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool, int]:
    """Разобрать ответ и вернуть ``quotes``, ``quotes_valid`` и ``unlinked``."""
    entries, unlinked = parse_quotes(answer)
    validity = {int(item.get("n") or 0): bool(item.get("valid")) for item in citations}
    quotes: list[dict[str, Any]] = []
    for entry in entries:
        n = int(entry.get("n") or 0)
        block = blocks[n - 1] if 1 <= n <= len(blocks) else None
        quote_text = _as_text(entry.get("quote"))
        reason = entry.get("reason")
        found = False
        normalized = False
        if reason is None:
            if n == 0 or block is None or not validity.get(n, False):
                reason = "invalid_ref"
            else:
                found, normalized, reason = check_quote(
                    quote_text, _as_text(block.get("text"))
                )
        quotes.append(
            {
                "n": n,
                "chunk_id": _as_text(block.get("chunk_id")) if block else "",
                "source": _as_text(block.get("source")) if block else "",
                "section": _as_text(block.get("section")) if block else "",
                "quote": quote_text,
                "found": bool(found),
                "normalized": bool(normalized),
                "reason": reason,
                "chars": len(quote_text),
            }
        )
    quotes_valid = bool(quotes) and all(item["found"] for item in quotes)
    return quotes, quotes_valid, unlinked


def refusal_topics(results: list[dict[str, Any]], *, limit: int = 5, max_topics: int = 3) -> list[str]:
    """Темы из top-5: ``section`` с фолбэком на ``source``, до 3 уникальных."""
    topics: list[str] = []
    for item in list(results)[:limit]:
        topic = _as_text(item.get("section")).strip() or _as_text(item.get("source")).strip()
        if topic and topic not in topics:
            topics.append(topic)
        if len(topics) >= max_topics:
            break
    return topics


def clarification_text(results: list[dict[str, Any]]) -> str:
    """Каноническая просьба уточнить: до 3 тем из top-5 или общая фраза."""
    topics = refusal_topics(results)
    if topics:
        return REFUSAL_TOPICS_TAIL.format(topics="; ".join(topics))
    return REFUSAL_NO_TOPICS_TAIL


def refusal_answer(results: list[dict[str, Any]]) -> str:
    return f"{REFUSAL_HEAD} {clarification_text(results)}"


def ensure_refusal_clarification(
    answer: str,
    sources: list[dict[str, Any]],
    results: list[dict[str, Any]],
) -> str:
    """Дописать «Уточните…» к отказу модели, не переписывая сам ответ.

    Трогаем только случай, когда модель сказала «в найденных чанках этого
    нет», но не попросила уточнить, и валидных ссылок нет. Факты модели не
    удаляются: иначе сочинённый ответ выглядел бы чистым отказом.
    """
    text = _as_text(answer)
    folded = text.casefold()
    if (
        REFUSAL_MARKER in folded
        and CLARIFICATION_MARKER not in folded
        and not sources
    ):
        return f"{text}\n\n{clarification_text(results)}".strip()
    return text


def relevance_gate(
    results: list[dict[str, Any]],
    top1: float | None,
    *,
    variant: str | None,
    rerank_gate: dict[str, Any] | None,
) -> tuple[bool, str | None]:
    """Гейт релевантности до вызова LLM.

    Для реранк-вариантов судья — ``rerank_gate.passed`` (порог 0,5), для
    остальных — cosine ``top1`` и ``UNCERTAIN_TOP1`` (0,40).
    """
    if not results:
        return False, "empty_results"
    if variant in DAY23_RERANK_VARIANTS:
        if not bool((rerank_gate or {}).get("passed")):
            return False, "rerank_gate"
        return True, None
    if top1 is not None and top1 < UNCERTAIN_TOP1:
        return False, "below_threshold"
    return True, None


def _answer_if_supported(cited: bool, quotes: list[dict[str, Any]] | None) -> str:
    if not cited:
        return "uncertain"
    if quotes is None:
        return "answer"
    if any(item.get("found") for item in quotes) and not any(
        not item.get("found") for item in quotes
    ):
        return "answer"
    return "uncertain"


def apply_citations(
    answer: str,
    blocks: list[dict[str, Any]],
    results: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], bool, list[dict[str, Any]]]:
    """Подставить ``[n]`` и срезать невалидные ссылки.

    Валидность: номер в диапазоне блоков, а ``chunk_id``/``source``/``section``
    блока совпадают с выдачей поиска. Повторного вызова LLM нет.
    """
    by_chunk: dict[str, dict[str, Any]] = {}
    for item in results:
        by_chunk.setdefault(_as_text(item.get("chunk_id")), item)

    citations: list[dict[str, Any]] = []
    seen: set[tuple[int, str, bool]] = set()
    invalidated: set[int] = set()
    bad = False

    def replace(match: re.Match[str]) -> str:
        nonlocal bad
        n = int(match.group(1))
        if not 1 <= n <= len(blocks):
            bad = True
            if (n, "", False) not in seen:
                seen.add((n, "", False))
                citations.append(
                    {"n": n, "chunk_id": "", "source": "", "section": "", "valid": False}
                )
            return ""
        block = blocks[n - 1]
        chunk_id = _as_text(block.get("chunk_id"))
        source = _as_text(block.get("source"))
        section = _as_text(block.get("section"))
        found = by_chunk.get(chunk_id)
        valid = bool(
            found
            and _as_text(found.get("source")) == source
            and _as_text(found.get("section")) == section
        )
        if not valid:
            bad = True
            if n not in invalidated:
                invalidated.add(n)
                citations.append(
                    {
                        "n": n,
                        "chunk_id": chunk_id,
                        "source": source,
                        "section": section,
                        "valid": False,
                    }
                )
            return ""
        if (n, chunk_id, True) not in seen:
            seen.add((n, chunk_id, True))
            citations.append(
                {
                    "n": n,
                    "chunk_id": chunk_id,
                    "source": source,
                    "section": section,
                    "valid": True,
                }
            )
        return f"[{n}] source={source}; section={section}; chunk_id={chunk_id}"

    text = CITATION_RE.sub(replace, _as_text(answer))
    citations_valid = any(item.get("valid") for item in citations) and not bad
    sources: list[dict[str, Any]] = []
    for citation in citations:
        if not citation.get("valid"):
            continue
        found = by_chunk.get(citation["chunk_id"]) or {}
        raw_score = found.get("score")
        sources.append(
            {
                "n": citation["n"],
                "chunk_id": citation["chunk_id"],
                "source": citation["source"],
                "section": citation["section"],
                # Чисто лексический кандидат дня 23 не имеет cosine: null, не 0.
                "score": None if raw_score is None else round(float(raw_score), 6),
            }
        )
    return text, citations, citations_valid, sources


def top_metrics(results: list[dict[str, Any]]) -> tuple[float | None, float | None, float | None]:
    if not results:
        return None, None, None
    scores = sorted(
        (float(item.get("score") or 0.0) for item in results),
        reverse=True,
    )
    top1 = round(scores[0], 6)
    if len(scores) < 2:
        return top1, None, None
    top2 = round(scores[1], 6)
    return top1, top2, round(top1 - top2, 6)


def decide(
    *,
    ok: bool,
    results: list[dict[str, Any]],
    top1: float | None,
    cited: bool,
    rerank_gate: dict[str, Any] | None = None,
    quotes: list[dict[str, Any]] | None = None,
) -> str:
    """Порядок: unavailable → not_found → uncertain (score) → answer/uncertain.

    Для реранк-вариантов дня 23 решение опирается на ``rerank_gate.passed``,
    а не на низкий cosine: порог реранкера — единственный судья отсечения.
    Без ``rerank_gate`` поведение прежнее (день 22).

    ``quotes`` передаёт день 24: ``answer`` только при валидной ссылке,
    подтверждённой цитате и отсутствии неподтверждённых. ``quotes=None``
    сохраняет поведение дня 22 для старых вызовов.
    """
    if not ok:
        return "unavailable"
    if not results:
        return "not_found"
    if rerank_gate is not None:
        if not bool(rerank_gate.get("passed")):
            return "not_found"
        return _answer_if_supported(cited, quotes)
    if top1 is not None and top1 < UNCERTAIN_TOP1:
        return "uncertain"
    return _answer_if_supported(cited, quotes)


def retrieval_view(
    search: dict[str, Any],
    *,
    include_text: bool = False,
) -> dict[str, Any]:
    results = list(search.get("results") or [])
    top1, top2, margin = top_metrics(results)
    view_results: list[dict[str, Any]] = []
    for rank, item in enumerate(results, start=1):
        row = {
            "rank": rank,
            "chunk_id": _as_text(item.get("chunk_id")),
            "score": round(float(item.get("score") or 0.0), 6),
            "source": _as_text(item.get("source")),
            "section": _as_text(item.get("section")),
        }
        if item.get("rrf_score") is not None:
            row["rrf_score"] = round(float(item.get("rrf_score") or 0.0), 6)
        if item.get("channels"):
            row["channels"] = list(item.get("channels") or [])
        if item.get("channel_ranks"):
            row["channel_ranks"] = dict(item.get("channel_ranks") or {})
        if item.get("collection"):
            row["collection"] = _as_text(item.get("collection"))
        if include_text:
            row["text"] = _as_text(item.get("text"))
            row["chars"] = len(_as_text(item.get("text")))
        view_results.append(row)
    threshold = search.get("threshold")
    if threshold is None:
        threshold = manifest_info()["threshold"]
    view = {
        "state": "found" if results else "empty",
        "strategy": _as_text(search.get("strategy")) or RAG_STRATEGY,
        "k": int(search.get("k") or RAG_K),
        "threshold": float(threshold),
        "top1": top1,
        "top2": top2,
        "margin": margin,
        "error_kind": None,
        "results": view_results,
    }
    if search.get("candidate_k") is not None:
        view["candidate_k"] = int(search.get("candidate_k") or 0)
    if search.get("thresholds"):
        view["thresholds"] = {
            key: float(value)
            for key, value in dict(search.get("thresholds") or {}).items()
        }
    if search.get("retrieval"):
        view["retrieval"] = _as_text(search.get("retrieval"))
    if search.get("topology"):
        view["topology"] = _as_text(search.get("topology"))
    return view


def error_view(search: dict[str, Any]) -> dict[str, Any]:
    info = manifest_info()
    return {
        "state": "error",
        "strategy": RAG_STRATEGY,
        "k": RAG_K,
        "threshold": info["threshold"],
        "top1": None,
        "top2": None,
        "margin": None,
        "error_kind": _as_text(search.get("error_kind")) or "search_failed",
        "results": [],
    }


def variant_error_view(search: dict[str, Any], variant: str | None) -> dict[str, Any]:
    """Ошибка дня 23: конверт, не 500; baseline не подменяется."""
    return {
        "state": "error",
        "strategy": "day23",
        "variant": variant,
        "k": int(search.get("k_after") or RAG_K),
        "k_before": search.get("k_before"),
        "k_after": search.get("k_after"),
        "quotas": dict(search.get("quotas") or {}),
        "threshold": search.get("threshold"),
        "top1": None,
        "top2": None,
        "margin": None,
        "error_kind": _as_text(search.get("error_kind")) or "search_failed",
        "rerank_gate": search.get("rerank_gate"),
        "per_channel": {},
        "results": [],
    }


def variant_retrieval_view(
    search: dict[str, Any],
    *,
    include_text: bool = False,
) -> dict[str, Any]:
    """Выдача дня 23: variant/k_before/k_after, per_channel, rerank_gate.

    ``results[].score`` остаётся cosine (у чисто лексического кандидата —
    ``None``); ``rrf_score`` и ``rerank_score`` — отдельные поля.
    """
    results = list(search.get("results") or [])
    view_results: list[dict[str, Any]] = []
    scores: list[float] = []
    for rank, item in enumerate(results, start=1):
        raw_score = item.get("score")
        score = None if raw_score is None else round(float(raw_score), 6)
        if score is not None:
            scores.append(score)
        row = {
            "rank": rank,
            "chunk_id": _as_text(item.get("chunk_id")),
            "score": score,
            "source": _as_text(item.get("source")),
            "section": _as_text(item.get("section")),
        }
        if item.get("rrf_score") is not None:
            row["rrf_score"] = round(float(item.get("rrf_score") or 0.0), 6)
        if item.get("rerank_score") is not None:
            row["rerank_score"] = round(float(item.get("rerank_score") or 0.0), 6)
        if item.get("channels"):
            row["channels"] = list(item.get("channels") or [])
        if item.get("channel_ranks"):
            row["channel_ranks"] = dict(item.get("channel_ranks") or {})
        if include_text:
            row["text"] = _as_text(item.get("text"))
            row["chars"] = len(_as_text(item.get("text")))
        view_results.append(row)
    top1 = round(scores[0], 6) if scores else None
    top2 = round(scores[1], 6) if len(scores) > 1 else None
    return {
        "state": "found" if results else "empty",
        "strategy": "day23",
        "variant": _as_text(search.get("variant")) or None,
        "k": int(search.get("k_after") or RAG_K),
        "k_before": search.get("k_before"),
        "k_after": search.get("k_after"),
        "quotas": dict(search.get("quotas") or {}),
        "threshold": search.get("threshold"),
        "top1": top1,
        "top2": top2,
        "margin": round(top1 - top2, 6) if top1 is not None and top2 is not None else None,
        "error_kind": None,
        "rerank_gate": search.get("rerank_gate"),
        "per_channel": search.get("per_channel") or {},
        "results": view_results,
    }


def _unavailable_answer(search: dict[str, Any]) -> str:
    error_kind = _as_text(search.get("error_kind")) or "search_failed"
    detail = _as_text(search.get("error")).strip()
    detail = detail.removeprefix("поиск недоступен:").strip()
    tail = f" {detail}" if detail else ""
    return (
        f"Поиск недоступен ({error_kind}).{tail} "
        "Ответ без поиска не даю, фактов и ссылок нет."
    )


def _usage(raw: dict[str, Any]) -> dict[str, int] | None:
    usage = raw.get("usage")
    return usage if isinstance(usage, dict) else None


async def ask_rag(
    prompt: str,
    mode: str,
    *,
    llm_call: LlmFn | None = None,
    search_fn: SearchFn | None = None,
    routed_fn: SearchFn | None = None,
    shadow_fn: SearchFn | None = None,
    with_shadow: bool = False,
    include_text: bool = False,
    retrieval: str | None = None,
    retrieval_variant: str | None = None,
    variant_fn: SearchFn | None = None,
    variant_index: str | None = None,
    variant_threshold: float | None = None,
) -> dict[str, Any]:
    """Один вопрос в одной моде. Роут и раннер зовут эту функцию.

    Без ``retrieval_variant`` поведение дня 22 (``structural``,
    ``search_documents``, ``k=5``). С вариантом дня 23 вызывается
    ``search_variant``; второй этап стоит до ``build_context``.
    """
    started = time.perf_counter()
    llm = llm_call or chat_completion_messages
    text = (prompt or "").strip()

    if mode == "no_rag":
        messages = build_messages(text, [], "no_rag")
        raw = await llm(messages, temperature=TEMPERATURE)
        answer = extract_text(raw)
        return {
            "answer": answer,
            "mode": "no_rag",
            "model": raw.get("model") or config.DEEPSEEK_MODEL,
            "decision": "answer",
            "sources": [],
            "retrieval": None,
            "citations_valid": False,
            "citations": [],
            "quotes": [],
            "quotes_valid": False,
            "refusal_reason": None,
            "format_violation": False,
            "unlinked_quotes": 0,
            "llm_called": True,
            "usage": _usage(raw),
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": [],
        }

    selected = (retrieval or config.RAG_RETRIEVAL or "structural").strip().lower()
    chosen_variant: str | None = None
    if retrieval_variant is not None:
        chosen_variant = str(retrieval_variant).strip().lower()
        if chosen_variant not in DAY23_VARIANTS:
            payload = {
                "ok": False,
                "error_kind": "invalid_variant",
                "error": f"неизвестный retrieval_variant: {retrieval_variant}",
                "variant": chosen_variant,
                "k_before": config.DAY23_K_BEFORE,
                "k_after": config.DAY23_K_AFTER,
                "threshold": None,
                "results": [],
            }
            return {
                "answer": (
                    f"Поиск недоступен (invalid_variant): неизвестный вариант "
                    f"{retrieval_variant}. Допустимые: {', '.join(DAY23_VARIANTS)}."
                ),
                "mode": "rag",
                "model": None,
                "decision": "unavailable",
                "sources": [],
                "retrieval": variant_error_view(payload, chosen_variant),
                "citations_valid": False,
                "citations": [],
                "quotes": [],
                "quotes_valid": False,
                "refusal_reason": None,
                "format_violation": False,
                "unlinked_quotes": 0,
                "llm_called": False,
                "usage": None,
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "shadow": [],
            }
        search = await (variant_fn or search_variant)(
            text,
            variant=chosen_variant,
            index_version=variant_index or config.DAY23_DEFAULT_INDEX,
            k_before=config.DAY23_K_BEFORE,
            k_after=config.DAY23_K_AFTER,
            threshold=variant_threshold,
        )
    elif selected == "routed":
        # P2-маршрут в P1 не обслуживается: app.retrieval/* в открытый
        # репозиторий не входит. Инжектированный routed_fn нужен только
        # P2-тестам/отдельной ветке; без него — явная ошибка, не fallback.
        if routed_fn is None:
            search = {
                "ok": False,
                "error_kind": "invalid_variant",
                "error": "routed — P2, вне P1",
                "results": [],
            }
        else:
            search = await routed_fn(
                text,
                k=RAG_K,
                candidate_k=config.RAG_CANDIDATE_K,
            )
    else:
        search = await (search_fn or search_documents)(
            text,
            k=RAG_K,
            strategy=RAG_STRATEGY,
        )

    if not search.get("ok"):
        return {
            "answer": _unavailable_answer(search),
            "mode": "rag",
            "model": None,
            "decision": "unavailable",
            "sources": [],
            "retrieval": (
                variant_error_view(search, chosen_variant)
                if chosen_variant is not None
                else error_view(search)
            ),
            "citations_valid": False,
            "citations": [],
            "quotes": [],
            "quotes_valid": False,
            "refusal_reason": None,
            "format_violation": False,
            "unlinked_quotes": 0,
            "llm_called": False,
            "usage": None,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": [],
        }

    results = list(search.get("results") or [])
    retrieval = (
        variant_retrieval_view(search, include_text=include_text)
        if chosen_variant is not None
        else retrieval_view(search, include_text=include_text)
    )
    top1, _top2, _margin = top_metrics(results)

    if not results:
        return {
            "answer": refusal_answer(results),
            "mode": "rag",
            "model": None,
            "decision": "not_found",
            "sources": [],
            "retrieval": retrieval,
            "citations_valid": False,
            "citations": [],
            "quotes": [],
            "quotes_valid": False,
            "refusal_reason": "empty_results",
            "format_violation": False,
            "unlinked_quotes": 0,
            "llm_called": False,
            "usage": None,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": await _shadow(text, shadow_fn, with_shadow, include_text),
        }

    # День 24: гейт релевантности до вызова LLM. Ниже порога модель не зовём.
    gate_rerank = (
        search.get("rerank_gate") if chosen_variant in DAY23_RERANK_VARIANTS else None
    )
    gate_passed, gate_reason = relevance_gate(
        results,
        top1,
        variant=chosen_variant,
        rerank_gate=gate_rerank,
    )
    if not gate_passed:
        return {
            "answer": refusal_answer(results),
            "mode": "rag",
            "model": None,
            "decision": "not_found",
            "sources": [],
            "retrieval": retrieval,
            "citations_valid": False,
            "citations": [],
            "quotes": [],
            "quotes_valid": False,
            "refusal_reason": gate_reason,
            "format_violation": False,
            "unlinked_quotes": 0,
            "llm_called": False,
            "usage": None,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": await _shadow(text, shadow_fn, with_shadow, include_text),
        }

    context, blocks = build_context(results)
    messages = build_messages(text, blocks, "rag")
    raw = await llm(messages, temperature=TEMPERATURE)
    # P2-маршрут (`routed`) вне дня 24: контракт цитат к нему не применяется.
    quote_rules = not (chosen_variant is None and selected == "routed")
    if quote_rules:
        parsed_answer, format_violation = normalize_answer_format(extract_text(raw))
    else:
        parsed_answer, format_violation = extract_text(raw), False
    answer, citations, citations_valid, sources = apply_citations(
        parsed_answer, blocks, results
    )
    if quote_rules:
        quotes, quotes_valid, unlinked_quotes = extract_quotes(
            parsed_answer, blocks, citations
        )
    else:
        quotes, quotes_valid, unlinked_quotes = [], False, 0
    decision = decide(
        ok=True,
        results=results,
        top1=top1,
        cited=bool(sources),
        rerank_gate=gate_rerank,
        quotes=quotes if quote_rules else None,
    )
    if decision == "uncertain":
        if not sources:
            note = "По найденному не уверен: ссылок на блоки в ответе нет."
        elif not any(item.get("found") for item in quotes):
            note = "По найденному не уверен: подтверждённых цитат нет."
        else:
            note = "По найденному не уверен: часть цитат не подтверждена источником."
        answer = f"{answer}\n\n{note}".strip()
    answer = ensure_refusal_clarification(answer, sources, results)

    latency_ms = round((time.perf_counter() - started) * 1000)
    shadow = await _shadow(text, shadow_fn, with_shadow, include_text)
    return {
        "answer": answer,
        "mode": "rag",
        "model": raw.get("model") or config.DEEPSEEK_MODEL,
        "decision": decision,
        "sources": sources,
        "retrieval": retrieval,
        "citations_valid": citations_valid,
        "citations": citations,
        "quotes": quotes,
        "quotes_valid": quotes_valid,
        "refusal_reason": None,
        "format_violation": format_violation,
        "unlinked_quotes": unlinked_quotes,
        "llm_called": True,
        "usage": _usage(raw),
        "latency_ms": latency_ms,
        "shadow": shadow,
    }


async def _shadow(
    text: str,
    shadow_fn: SearchFn | None,
    enabled: bool,
    include_text: bool,
) -> list[dict[str, Any]]:
    if not enabled:
        return []
    search = await (shadow_fn or search_candidates)(
        text,
        k=SHADOW_K,
        threshold=SHADOW_THRESHOLD,
        strategy=RAG_STRATEGY,
    )
    results = list(search.get("results") or [])
    rows: list[dict[str, Any]] = []
    for rank, item in enumerate(results, start=1):
        row = {
            "rank": rank,
            "chunk_id": _as_text(item.get("chunk_id")),
            "score": round(float(item.get("score") or 0.0), 6),
        }
        if include_text:
            row["text"] = _as_text(item.get("text"))
        rows.append(row)
    return rows
