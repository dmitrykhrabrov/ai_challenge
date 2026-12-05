"""День 22: RAG-запрос «вопрос → поиск → контекст → LLM → ответ со ссылками».

Один пайплайн для двух мод: ``rag`` (пять чанков structural, ссылки ``[n]``)
и ``no_rag`` (то же ядро промпта, без контекста и без инструментов). Моды
stateless: ни сессии, ни истории, ни профиля, ни памяти.

Теневая выдача (k=10, порог 0) считается тем же кодом поиска только для
журнала прогона и на ответ не влияет.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app import config
from app.agent_flow.prompts import RAG_CONTEXT_RULES, RAG_SYSTEM
from app.day21_search import search_candidates, search_documents
from app.deepseek_client import chat_completion_messages, extract_text

RAG_STRATEGY = "structural"
RAG_K = 5
SHADOW_K = 10
SHADOW_THRESHOLD = 0.0
UNCERTAIN_TOP1 = 0.40
TEMPERATURE = 0.2
NOT_FOUND_ANSWER = "В найденных чанках этого нет."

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
    """Пронумерованные блоки ``[n]``: порядок по score, дедуп, текст целиком."""
    ordered = sorted(
        (dict(item) for item in results),
        key=lambda item: float(item.get("score") or 0.0),
        reverse=True,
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
        sources.append(
            {
                "n": citation["n"],
                "chunk_id": citation["chunk_id"],
                "source": citation["source"],
                "section": citation["section"],
                "score": round(float(found.get("score") or 0.0), 6),
            }
        )
    return text, citations, citations_valid, sources


def top_metrics(results: list[dict[str, Any]]) -> tuple[float | None, float | None, float | None]:
    if not results:
        return None, None, None
    top1 = round(float(results[0].get("score") or 0.0), 6)
    if len(results) < 2:
        return top1, None, None
    top2 = round(float(results[1].get("score") or 0.0), 6)
    return top1, top2, round(top1 - top2, 6)


def decide(*, ok: bool, results: list[dict[str, Any]], top1: float | None, cited: bool) -> str:
    """Порядок: unavailable → not_found → uncertain (score) → answer/uncertain."""
    if not ok:
        return "unavailable"
    if not results:
        return "not_found"
    if top1 is not None and top1 < UNCERTAIN_TOP1:
        return "uncertain"
    return "answer" if cited else "uncertain"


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
        if include_text:
            row["text"] = _as_text(item.get("text"))
            row["chars"] = len(_as_text(item.get("text")))
        view_results.append(row)
    threshold = search.get("threshold")
    if threshold is None:
        threshold = manifest_info()["threshold"]
    return {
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
    shadow_fn: SearchFn | None = None,
    with_shadow: bool = False,
    include_text: bool = False,
) -> dict[str, Any]:
    """Один вопрос в одной моде. Роут и раннер зовут эту функцию."""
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
            "usage": _usage(raw),
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": [],
        }

    search = await (search_fn or search_documents)(text, k=RAG_K, strategy=RAG_STRATEGY)

    if not search.get("ok"):
        return {
            "answer": _unavailable_answer(search),
            "mode": "rag",
            "model": None,
            "decision": "unavailable",
            "sources": [],
            "retrieval": error_view(search),
            "citations_valid": False,
            "citations": [],
            "usage": None,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": [],
        }

    results = list(search.get("results") or [])
    retrieval = retrieval_view(search, include_text=include_text)
    top1, _top2, _margin = top_metrics(results)

    if not results:
        return {
            "answer": NOT_FOUND_ANSWER,
            "mode": "rag",
            "model": None,
            "decision": "not_found",
            "sources": [],
            "retrieval": retrieval,
            "citations_valid": False,
            "citations": [],
            "usage": None,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "shadow": await _shadow(text, shadow_fn, with_shadow, include_text),
        }

    context, blocks = build_context(results)
    messages = build_messages(text, blocks, "rag")
    raw = await llm(messages, temperature=TEMPERATURE)
    answer = extract_text(raw)
    answer, citations, citations_valid, sources = apply_citations(answer, blocks, results)
    decision = decide(
        ok=True,
        results=results,
        top1=top1,
        cited=bool(sources),
    )
    if decision == "uncertain":
        note = (
            "По найденному не уверен: ссылок на блоки в ответе нет."
            if not sources
            else "По найденному не уверен."
        )
        answer = f"{answer}\n\n{note}".strip()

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
