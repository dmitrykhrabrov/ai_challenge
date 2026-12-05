"""День 23: CLI прогона P1 и отчёт по журналу.

Команды::

    python -m app.day23_eval lexical-build
    python -m app.day23_eval retrieval --run-id p1-1 --variant all --index all
    python -m app.day23_eval search --query "..." --variant vector --index structural --json
    python -m app.day23_eval rerank-check --pairs 20
    python -m app.day23_eval report --run-id p1-1

``retrieval`` пишет ``data/day23/run/<run_id>.jsonl`` (10+3 вопроса × 4 варианта
× 2 индекса = 104 строки) и отдельный ``<run_id>-ab.jsonl`` (13 × 2 = 26 строк
``hybrid_rewrite`` с исходным запросом). Rewrite считается один раз на вопрос
и переиспользуется для обоих индексов. ``report`` пересчитывает метрики,
sensitivity 0.3/0.5/0.7 по закэшированным score и chunking при равном бюджете
3 000 символов, затем пишет ``learn/day-23/rag-eval.md``.

Числа отчёта берутся только из журнала; ответы LLM в журнал не попадают.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app import config, day23_lexical, day23_rerank, day23_rewrite
from app.day23_retrieval import (
    DEFAULT_INDEX,
    INDEX_VERSIONS,
    RERANK_VARIANTS,
    VARIANTS,
    corpus_hash,
    index_hash,
    search_variant,
)

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_PATH = ROOT / "learn" / "day-23" / "eval-questions.jsonl"
RUN_DIR = Path(config.DAY23_RUN_DIR)
REWRITE_DIR = Path(config.DAY23_REWRITE_DIR)
REPORT_PATH = ROOT / "learn" / "day-23" / "rag-eval.md"

EXPECTED_MAIN = 10
EXPECTED_TOKEN = 3
EXPECTED_TOTAL = EXPECTED_MAIN + EXPECTED_TOKEN
EXPECTED_ROWS = EXPECTED_TOTAL * len(VARIANTS) * len(INDEX_VERSIONS)
EXPECTED_AB_ROWS = EXPECTED_TOTAL * len(INDEX_VERSIONS)
EQUAL_BUDGET_CHARS = 3000
SAFE_RUN_ID = re.compile(r"[^a-zA-Z0-9._-]+")
MAIN_SET = "main"
TOKEN_SET = "token"
CONTROL_TYPES = {"control", "control_lex"}


# ---------------------------------------------------------------------------
# Вопросы
# ---------------------------------------------------------------------------


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_questions(path: Path | str | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else QUESTIONS_PATH
    if not target.is_file():
        raise SystemExit(f"нет файла вопросов: {target}")
    rows: list[dict[str, Any]] = []
    try:
        for line in target.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"битый JSONL вопросов: {target}: {exc}") from exc
    return rows


def validate_questions(questions: list[dict[str, Any]]) -> None:
    if len(questions) != EXPECTED_TOTAL:
        raise SystemExit(f"в наборе {len(questions)} вопросов, нужно ровно {EXPECTED_TOTAL}")
    main = [item for item in questions if item.get("set") == MAIN_SET]
    token = [item for item in questions if item.get("set") == TOKEN_SET]
    if len(main) != EXPECTED_MAIN or len(token) != EXPECTED_TOKEN:
        raise SystemExit(f"состав наборов не по ТЗ: main={len(main)}, token={len(token)}")
    qids = [str(item.get("qid") or "") for item in questions]
    if len(set(qids)) != len(qids):
        raise SystemExit("повтор qid в наборе вопросов")
    for item in questions:
        if not str(item.get("question") or "").strip():
            raise SystemExit(f"{item.get('qid')}: пустой вопрос")
        if not item.get("control") and not item.get("expected_facts"):
            raise SystemExit(f"{item.get('qid')}: нет expected_facts")
        if item.get("control") and item.get("expected_facts"):
            raise SystemExit(f"{item.get('qid')}: у контроля не должно быть фактов")
    controls = {str(item["qid"]) for item in questions if item.get("control")}
    if controls != {"q09", "q10"}:
        raise SystemExit(f"контроли должны быть q09/q10, получено: {sorted(controls)}")


def question_map(questions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item["qid"]): item for item in questions}


def is_control(question: dict[str, Any]) -> bool:
    return bool(question.get("control")) or str(question.get("type") or "") in CONTROL_TYPES


def expected_of(question: dict[str, Any]) -> list[str]:
    return [str(item) for item in question.get("expected_facts") or []]


# ---------------------------------------------------------------------------
# Метрики строки
# ---------------------------------------------------------------------------


def facts_in_text(text: str, expected: list[str]) -> list[str]:
    return [line for line in expected if line in (text or "")]


def full_fact(rows: list[dict[str, Any]], expected: list[str]) -> bool:
    if not expected:
        return False
    union = "\n".join(str(item.get("text") or "") for item in rows)
    return all(line in union for line in expected)


def first_fact_rank(rows: list[dict[str, Any]], expected: list[str]) -> int | None:
    for item in rows:
        if facts_in_text(str(item.get("text") or ""), expected):
            rank = item.get("rank")
            try:
                value = int(rank)
            except (TypeError, ValueError):
                value = 0
            return value or None
    return None


def _journal_result(item: dict[str, Any], expected: list[str]) -> dict[str, Any]:
    text = str(item.get("text") or "")
    found = facts_in_text(text, expected)
    return {
        "rank": item.get("rank"),
        "chunk_id": item.get("chunk_id"),
        "score": item.get("score"),
        "rrf_score": item.get("rrf_score"),
        "rerank_score": item.get("rerank_score"),
        "source": item.get("source"),
        "section": item.get("section"),
        "chars": int(item.get("chars") or len(text)),
        "start": item.get("start"),
        "end": item.get("end"),
        "fact": bool(found),
        "facts": found,
    }


def _journal_pool(item: dict[str, Any], expected: list[str]) -> dict[str, Any]:
    text = str(item.get("text") or "")
    found = facts_in_text(text, expected)
    return {
        "rank": item.get("rank"),
        "chunk_id": item.get("chunk_id"),
        "score": item.get("score"),
        "rrf_score": item.get("rrf_score"),
        "channels": list(item.get("channels") or []),
        "chars": int(item.get("chars") or len(text)),
        "fact": bool(found),
        # Какие именно ожидаемые строки в чанке: нужно для равного бюджета,
        # где в контекст попадают кандидаты за пределами top-k_after.
        "facts": found,
    }


def build_row(
    run_id: str,
    question: dict[str, Any],
    variant: str,
    index_version: str,
    search: dict[str, Any],
) -> dict[str, Any]:
    """Строка журнала: вопрос × вариант × индекс, без текстов чанков."""
    expected = expected_of(question)
    control = is_control(question)
    ok = bool(search.get("ok"))
    results = list(search.get("results") or []) if ok else []
    pool = list(search.get("pool") or []) if ok else []
    journal_results = [_journal_result(item, expected) for item in results]
    journal_pool = [_journal_pool(item, expected) for item in pool]
    returned = len(journal_results)
    garbage_rows = [item for item in journal_results if not item["fact"]]
    garbage = len(garbage_rows)
    fact_before = full_fact(pool, expected) if ok else False
    fact_after = full_fact(results, expected) if ok else False
    rank = first_fact_rank(results, expected) if ok else None
    hit1 = bool(
        ok
        and expected
        and journal_results
        and all(item["fact"] for item in journal_results[:1])
        and len(journal_results[0]["facts"]) == len(expected)
    )
    context_chars = sum(int(item["chars"]) for item in journal_results)

    # score каждого кандидата + факты и chars: sensitivity считается из журнала.
    pool_by_id = {str(item.get("chunk_id") or ""): item for item in pool}
    rerank_scores: list[dict[str, Any]] = []
    for item in search.get("rerank_scores") or []:
        chunk_id = str(item.get("chunk_id") or "")
        source = pool_by_id.get(chunk_id) or {}
        text = str(source.get("text") or "")
        found = facts_in_text(text, expected)
        rerank_scores.append(
            {
                "chunk_id": chunk_id,
                "rerank_score": item.get("rerank_score"),
                "passed": bool(item.get("passed")),
                "chars": int(source.get("chars") or len(text)),
                "facts": found,
            }
        )
    rerank_scores.sort(
        key=lambda item: (-float(item.get("rerank_score") or 0.0), str(item.get("chunk_id") or ""))
    )

    rewrite_meta = search.get("rewrite") if isinstance(search.get("rewrite"), dict) else None
    reranker = search.get("reranker") if isinstance(search.get("reranker"), dict) else None
    return {
        "run_id": run_id,
        "ts": _timestamp(),
        "qid": question.get("qid"),
        "set": question.get("set"),
        "type": question.get("type"),
        "control": control,
        "question": question.get("question"),
        "expected": expected,
        "variant": variant,
        "index_version": index_version,
        "ok": ok,
        "error_kind": search.get("error_kind"),
        "error": search.get("error"),
        "k_before": search.get("k_before"),
        "k_after": search.get("k_after"),
        "quotas": search.get("quotas") or {},
        "threshold": search.get("threshold"),
        "rrf_k": search.get("rrf_k"),
        "weights": search.get("weights"),
        "reranker": reranker,
        "rerank_scores": rerank_scores,
        "rerank_gate": search.get("rerank_gate"),
        "rerank_query": search.get("rerank_query"),
        "rerank_query_source": search.get("rerank_query_source"),
        "rerank_score_ms": search.get("rerank_score_ms"),
        "rerank_load_ms": search.get("rerank_load_ms"),
        "reranked": int(search.get("reranked") or 0),
        "filtered": list(search.get("filtered") or []),
        "truncated": int(search.get("truncated") or 0),
        "rewrite": rewrite_meta,
        "pool": journal_pool,
        "pool_count": len(journal_pool),
        "per_channel": search.get("per_channel") or {},
        "results": journal_results,
        "returned": returned,
        "empty": returned == 0,
        "empty_slots": int(search.get("empty_slots") or 0),
        "partial": bool(search.get("partial")),
        "fact_in_pool": fact_before,
        "fact_in_results": fact_after,
        "hit@1": hit1,
        "mrr_rank": rank,
        "garbage": garbage,
        "garbage_rate": round(garbage / returned, 6) if returned else 0.0,
        "garbage_chars": sum(int(item["chars"]) for item in garbage_rows),
        "context_chars": context_chars,
        "duplicates": int(search.get("duplicates") or 0),
        "neighbors": int(search.get("neighbors") or 0),
        "false_accept": bool(control and returned > 0),
        "top1": journal_results[0]["score"] if journal_results else None,
        "top1_rerank": journal_results[0]["rerank_score"] if journal_results else None,
        "latency_ms": int(search.get("latency_ms") or 0),
        "corpus_hash": search.get("corpus_hash") or corpus_hash(),
        "index_hash": search.get("index_hash") or index_hash(index_version),
    }


# ---------------------------------------------------------------------------
# Прогон матрицы
# ---------------------------------------------------------------------------


def safe_run_id(value: str) -> str:
    cleaned = SAFE_RUN_ID.sub("_", (value or "").strip())
    if not cleaned:
        raise SystemExit("пустой run-id")
    return cleaned


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {path}")
    with path.open("x", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


async def run_matrix(
    run_id: str,
    *,
    variant: str = "all",
    index: str = "all",
    threshold: float | None = None,
    questions_path: Path | str | None = None,
    run_dir: Path | str | None = None,
    rewrite_dir: Path | str | None = None,
    search_fn: Callable[..., Any] | None = None,
    dense_fn: Callable[..., Any] | None = None,
    lexical_fn: Callable[..., Any] | None = None,
    reranker: Any | None = None,
    llm_call: Callable[..., Any] | None = None,
    rewrite_vocabulary: frozenset[str] | set[str] | None = None,
    write_ab: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    """104 основных строки + 26 строк A/B; rewrite один раз на вопрос."""
    run_id = safe_run_id(run_id)
    questions = load_questions(questions_path)
    validate_questions(questions)
    chosen_variants = list(VARIANTS) if variant == "all" else [variant]
    chosen_indexes = list(INDEX_VERSIONS) if index == "all" else [index]
    for item in chosen_variants:
        if item not in VARIANTS:
            raise SystemExit(f"неизвестный вариант: {item}")
    for item in chosen_indexes:
        if item not in INDEX_VERSIONS:
            raise SystemExit(f"неизвестная версия индекса: {item}")

    target_dir = Path(run_dir) if run_dir is not None else RUN_DIR
    main_path = target_dir / f"{run_id}.jsonl"
    ab_path = target_dir / f"{run_id}-ab.jsonl"
    if main_path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {main_path}")
    if write_ab and "hybrid_rewrite" in chosen_variants and ab_path.exists():
        raise SystemExit(f"A/B-журнал уже существует, нужен новый run-id: {ab_path}")

    rewrite_log = Path(rewrite_dir) / f"{run_id}.jsonl" if rewrite_dir is not None else (
        REWRITE_DIR / f"{run_id}.jsonl"
    )
    rewrites: dict[str, dict[str, Any]] = {}
    if "hybrid_rewrite" in chosen_variants:
        for question in questions:
            rewrites[str(question["qid"])] = await day23_rewrite.rewrite_query(
                str(question["question"]),
                qid=str(question["qid"]),
                llm_call=llm_call,
                vocabulary=rewrite_vocabulary,
                log_path=rewrite_log,
                run_id=run_id,
            )

    # Перевод для reranker у vector_filter: один на вопрос, не на индекс и
    # без записи в rewrite-журнал (S-matrix ждёт 13 строк rewrite-лога).
    translations: dict[str, dict[str, Any]] = {}
    if "vector_filter" in chosen_variants:
        for question in questions:
            translations[str(question["qid"])] = await day23_rewrite.rewrite_query(
                str(question["question"]),
                qid=str(question["qid"]),
                llm_call=llm_call,
                vocabulary=rewrite_vocabulary,
                log_path=None,
                run_id=None,
            )

    runner = search_fn or search_variant
    rows: list[dict[str, Any]] = []
    for question in questions:
        qid = str(question["qid"])
        for chosen_variant in chosen_variants:
            for version in chosen_indexes:
                payload = await runner(
                    str(question["question"]),
                    variant=chosen_variant,
                    index_version=version,
                    k_before=config.DAY23_K_BEFORE,
                    k_after=config.DAY23_K_AFTER,
                    threshold=threshold,
                    rewrite="auto",
                    rewrite_result=rewrites.get(qid) if chosen_variant == "hybrid_rewrite" else None,
                    translation_result=translations.get(qid) if chosen_variant == "vector_filter" else None,
                    dense_fn=dense_fn,
                    lexical_fn=lexical_fn,
                    reranker=reranker,
                    rewrite_llm=llm_call,
                    rewrite_vocabulary=rewrite_vocabulary,
                )
                rows.append(build_row(run_id, question, chosen_variant, version, payload))

    ab_rows: list[dict[str, Any]] = []
    if write_ab and "hybrid_rewrite" in chosen_variants:
        for question in questions:
            for version in chosen_indexes:
                payload = await runner(
                    str(question["question"]),
                    variant="hybrid_rewrite",
                    index_version=version,
                    k_before=config.DAY23_K_BEFORE,
                    k_after=config.DAY23_K_AFTER,
                    threshold=threshold,
                    rewrite="off",
                    rewrite_result=None,
                    dense_fn=dense_fn,
                    lexical_fn=lexical_fn,
                    reranker=reranker,
                    rewrite_llm=llm_call,
                    rewrite_vocabulary=rewrite_vocabulary,
                )
                ab_rows.append(build_row(run_id, question, "hybrid_rewrite", version, payload))

    write_jsonl(main_path, rows)
    if write_ab and "hybrid_rewrite" in chosen_variants:
        write_jsonl(ab_path, ab_rows)
    result = {
        "run_id": run_id,
        "path": str(main_path),
        "ab_path": str(ab_path) if ab_rows else None,
        "rows": rows,
        "ab_rows": ab_rows,
    }
    if verbose:
        _print_matrix_summary(result, questions)
    return result


def _print_matrix_summary(result: dict[str, Any], questions: list[dict[str, Any]]) -> None:
    rows = result["rows"]
    print(f"журнал: {result['path']} ({len(rows)} строк)")
    if result.get("ab_path"):
        print(f"A/B: {result['ab_path']} ({len(result['ab_rows'])} строк)")
    errors = [row for row in rows if not row.get("ok")]
    if errors:
        kinds: dict[str, int] = {}
        for row in errors:
            kind = str(row.get("error_kind") or "unknown")
            kinds[kind] = kinds.get(kind, 0) + 1
        print(f"ошибки: {len(errors)} строк {kinds}")
    for version in INDEX_VERSIONS:
        for variant in VARIANTS:
            items = [
                row
                for row in rows
                if row["index_version"] == version and row["variant"] == variant and row.get("ok")
            ]
            if not items:
                continue
            facts = [row for row in items if not row["control"]]
            recall = sum(1 for row in facts if row["fact_in_results"])
            print(
                f"{version:10s} {variant:15s} recall@5 {recall}/{len(facts)} "
                f"garbage {sum(row['garbage'] for row in items)}/{sum(row['returned'] for row in items)} "
                f"empty {sum(1 for row in items if row['empty'])}"
            )


# ---------------------------------------------------------------------------
# Отчёт
# ---------------------------------------------------------------------------


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _mark(value: Any) -> str:
    return "да" if value else "нет"


def _median(values: list[int]) -> float | None:
    return float(statistics.median(values)) if values else None


def aggregate(
    rows: list[dict[str, Any]],
    questions: dict[str, dict[str, Any]],
    *,
    variant: str,
    index_version: str,
    dataset: str = MAIN_SET,
    include_errors: bool = False,
) -> dict[str, Any]:
    items = [
        row
        for row in rows
        if row.get("variant") == variant
        and row.get("index_version") == index_version
        and row.get("set") == dataset
    ]
    facts = [row for row in items if not row.get("control")]
    facts_ok = [row for row in facts if row.get("ok")]
    recall_before = sum(1 for row in facts_ok if row.get("fact_in_pool"))
    recall_after = sum(1 for row in facts_ok if row.get("fact_in_results"))
    hit1 = sum(1 for row in facts_ok if row.get("hit@1"))
    ranks = [int(row["mrr_rank"]) for row in facts_ok if row.get("mrr_rank")]
    mrr = sum(1.0 / rank for rank in ranks) / len(facts_ok) if facts_ok else 0.0
    garbage = sum(int(row.get("garbage") or 0) for row in items if row.get("ok"))
    returned = sum(int(row.get("returned") or 0) for row in items if row.get("ok"))
    return {
        "rows": len(items),
        "errors": sum(1 for row in items if not row.get("ok")),
        "facts": len(facts_ok),
        "recall_before": recall_before,
        "recall_after": recall_after,
        "hit1": hit1,
        "mrr": mrr,
        "median_rank": _median(ranks),
        "garbage": garbage,
        "garbage_chars": sum(int(row.get("garbage_chars") or 0) for row in items if row.get("ok")),
        "returned": returned,
        "garbage_rate": (garbage / returned) if returned else 0.0,
        "context_chars": sum(int(row.get("context_chars") or 0) for row in items if row.get("ok")),
        "empty": sum(1 for row in items if row.get("ok") and row.get("empty")),
        "empty_slots": sum(int(row.get("empty_slots") or 0) for row in items if row.get("ok")),
        "false_accept": sum(1 for row in items if row.get("ok") and row.get("false_accept")),
        "duplicates": sum(int(row.get("duplicates") or 0) for row in items),
        "latency_ms": _median([int(row.get("latency_ms") or 0) for row in items if row.get("ok")]),
    }


def _main_table(rows: list[dict[str, Any]], dataset: str) -> list[str]:
    items = [row for row in rows if row.get("set") == dataset]
    lines = [
        "| qid | set | type | variant | index | k_before | k_after | recall_before | "
        "recall_after | hit@1 | MRR rank | pool | returned | garbage | rate | "
        "ctx chars | empty | false_accept | reranked | filtered | latency ms |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in items:
        if not row.get("ok"):
            lines.append(
                "| {qid} | {set} | {type} | {variant} | {index} | — | — | — | — | — | — | — | "
                "— | — | — | — | — | — | — | — | — | `{error}` |".format(
                    qid=row.get("qid"),
                    set=row.get("set"),
                    type=row.get("type"),
                    variant=row.get("variant"),
                    index=row.get("index_version"),
                    error=row.get("error_kind"),
                )
            )
            continue
        lines.append(
            "| {qid} | {set} | {type} | {variant} | {index} | {kb} | {ka} | {rb} | {ra} | "
            "{hit} | {rank} | {pool} | {ret} | {garbage} | {rate} | {chars} | {empty} | "
            "{false_accept} | {reranked} | {filtered} | {latency} |".format(
                qid=row.get("qid"),
                set=row.get("set"),
                type=row.get("type"),
                variant=row.get("variant"),
                index=row.get("index_version"),
                kb=row.get("k_before"),
                ka=row.get("k_after"),
                rb=_mark(row.get("fact_in_pool")),
                ra=_mark(row.get("fact_in_results")),
                hit=_mark(row.get("hit@1")),
                rank=row.get("mrr_rank") or "—",
                pool=row.get("pool_count"),
                ret=row.get("returned"),
                garbage=row.get("garbage"),
                rate=_fmt(row.get("garbage_rate")),
                chars=row.get("context_chars"),
                empty=_mark(row.get("empty")),
                false_accept=_mark(row.get("false_accept")),
                reranked=row.get("reranked"),
                filtered=len(row.get("filtered") or []),
                latency=row.get("latency_ms"),
            )
        )
    return lines


def _summary_table(rows: list[dict[str, Any]], questions: dict[str, dict[str, Any]], dataset: str) -> list[str]:
    lines = [
        "| variant | index | строк | recall@20 | recall@5 | hit@1 | MRR | мусор | "
        "мусор chars | возвращено | garbage rate | ctx chars | пустых | пустых слотов | "
        "дублей | false_accept | медиана ms |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for variant in VARIANTS:
        for version in INDEX_VERSIONS:
            item = aggregate(rows, questions, variant=variant, index_version=version, dataset=dataset)
            if not item["rows"]:
                continue
            lines.append(
                "| {variant} | {index} | {rows} | {rb}/{n} | {ra}/{n} | {hit}/{n} | {mrr} | "
                "{garbage} | {garbage_chars} | {returned} | {rate} | {chars} | {empty} | "
                "{empty_slots} | {duplicates} | {fa} | {latency} |".format(
                    variant=variant,
                    index=version,
                    rows=item["rows"],
                    rb=item["recall_before"],
                    ra=item["recall_after"],
                    n=item["facts"],
                    hit=item["hit1"],
                    mrr=_fmt(item["mrr"]),
                    garbage=item["garbage"],
                    garbage_chars=item["garbage_chars"],
                    returned=item["returned"],
                    rate=_fmt(item["garbage_rate"]),
                    chars=item["context_chars"],
                    empty=item["empty"],
                    empty_slots=item["empty_slots"],
                    duplicates=item["duplicates"],
                    fa=item["false_accept"],
                    latency=_fmt(item["latency_ms"], 0),
                )
            )
    return lines


def rewrite_ab_rows(
    rows: list[dict[str, Any]],
    ab_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_key = {
        (row.get("qid"), row.get("index_version")): row
        for row in ab_rows
        if row.get("variant") == "hybrid_rewrite"
    }
    out: list[dict[str, Any]] = []
    for row in rows:
        if row.get("variant") != "hybrid_rewrite":
            continue
        key = (row.get("qid"), row.get("index_version"))
        original = by_key.get(key)
        if original is None:
            continue
        out.append({"rewritten": row, "original": original})
    return out


def _rewrite_ab_table(rows: list[dict[str, Any]], ab_rows: list[dict[str, Any]]) -> list[str]:
    pairs = rewrite_ab_rows(rows, ab_rows)
    lines = [
        "| qid | index | rewrite | queries | recall_before O/R | recall_after O/R | "
        "hit@1 O/R | мусор O/R | ctx chars O/R |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for pair in pairs:
        original = pair["original"]
        rewritten = pair["rewritten"]
        meta = rewritten.get("rewrite") or {}
        queries = "; ".join(str(item) for item in meta.get("queries") or []) or "—"
        lines.append(
            "| {qid} | {index} | {used} | {queries} | {rb_o}/{rb_r} | {ra_o}/{ra_r} | "
            "{h_o}/{h_r} | {g_o}/{g_r} | {c_o}/{c_r} |".format(
                qid=rewritten.get("qid"),
                index=rewritten.get("index_version"),
                used=_mark(meta.get("used")),
                queries=queries,
                rb_o=_mark(original.get("fact_in_pool")),
                rb_r=_mark(rewritten.get("fact_in_pool")),
                ra_o=_mark(original.get("fact_in_results")),
                ra_r=_mark(rewritten.get("fact_in_results")),
                h_o=_mark(original.get("hit@1")),
                h_r=_mark(rewritten.get("hit@1")),
                g_o=original.get("garbage"),
                g_r=rewritten.get("garbage"),
                c_o=original.get("context_chars"),
                c_r=rewritten.get("context_chars"),
            )
        )
    return lines


def sensitivity_for_row(
    row: dict[str, Any],
    threshold: float,
    *,
    expected: list[str],
    top_k: int = config.DAY23_K_AFTER,
) -> dict[str, Any]:
    """Применить порог к закэшированным rerank-score: без повторного реранка."""
    if not row.get("ok"):
        return {
            "returned": 0,
            "empty": True,
            "garbage": 0,
            "garbage_rate": 0.0,
            "context_chars": 0,
            "fact": False,
            "facts_found": [],
        }
    scores = sorted(
        row.get("rerank_scores") or [],
        key=lambda item: (-float(item.get("rerank_score") or 0.0), str(item.get("chunk_id") or "")),
    )
    selected = [
        item for item in scores if float(item.get("rerank_score") or 0.0) >= float(threshold)
    ][: max(0, int(top_k))]
    found: list[str] = []
    for item in selected:
        for fact in item.get("facts") or []:
            if fact not in found:
                found.append(fact)
    garbage = sum(1 for item in selected if not (item.get("facts") or []))
    return {
        "returned": len(selected),
        "empty": not selected,
        "garbage": garbage,
        "garbage_rate": (garbage / len(selected)) if selected else 0.0,
        "context_chars": sum(int(item.get("chars") or 0) for item in selected),
        "fact": bool(expected) and all(fact in found for fact in expected),
        "facts_found": found,
    }


def _sensitivity_table(
    rows: list[dict[str, Any]],
    questions: dict[str, dict[str, Any]],
) -> list[str]:
    lines = [
        "| variant | index | threshold | recall@5 main | recall@5 token | garbage rate | "
        "возвращено | пустых | ctx chars |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for variant in RERANK_VARIANTS:
        for version in INDEX_VERSIONS:
            subset = [
                row
                for row in rows
                if row.get("variant") == variant and row.get("index_version") == version
            ]
            if not subset:
                continue
            for threshold in config.DAY23_SENSITIVITY_THRESHOLDS:
                main_total = main_ok = token_total = token_ok = 0
                garbage = returned = empty = chars = 0
                for row in subset:
                    question = questions.get(str(row.get("qid"))) or {}
                    expected = expected_of(question)
                    stats = sensitivity_for_row(row, threshold, expected=expected)
                    if not is_control(question):
                        if question.get("set") == TOKEN_SET:
                            token_total += 1
                            token_ok += int(stats["fact"])
                        else:
                            main_total += 1
                            main_ok += int(stats["fact"])
                    garbage += stats["garbage"]
                    returned += stats["returned"]
                    empty += int(stats["empty"])
                    chars += stats["context_chars"]
                lines.append(
                    "| {variant} | {index} | {threshold} | {m}/{mt} | {t}/{tt} | {rate} | "
                    "{returned} | {empty} | {chars} |".format(
                        variant=variant,
                        index=version,
                        threshold=_fmt(threshold, 1),
                        m=main_ok,
                        mt=main_total,
                        t=token_ok,
                        tt=token_total,
                        rate=_fmt((garbage / returned) if returned else 0.0),
                        returned=returned,
                        empty=empty,
                        chars=chars,
                    )
                )
    return lines


def _type_name(row: dict[str, Any]) -> str:
    """Тип для сводки: token set — отдельная категория ``token``."""
    if row.get("set") == TOKEN_SET:
        return "token"
    if str(row.get("type")) in CONTROL_TYPES:
        return "control"
    return str(row.get("type"))


def _type_table(rows: list[dict[str, Any]], index_version: str) -> list[str]:
    types: list[str] = []
    for row in rows:
        type_name = _type_name(row)
        if type_name not in types:
            types.append(type_name)
    lines = [
        "| type | вопросов | " + " | ".join(VARIANTS) + " |",
        "|---|---|" + "---|" * len(VARIANTS),
    ]
    for type_name in types:
        items = [
            row
            for row in rows
            if row.get("index_version") == index_version
            and _type_name(row) == type_name
        ]
        if not items:
            continue
        question_count = len({str(row.get("qid")) for row in items})
        cells: list[str] = []
        for variant in VARIANTS:
            subset = [row for row in items if row.get("variant") == variant and row.get("ok")]
            if not subset:
                cells.append("—")
                continue
            if type_name == "control":
                cells.append("false_accept " + str(sum(1 for row in subset if row.get("false_accept"))))
            else:
                recall = sum(1 for row in subset if row.get("fact_in_results"))
                cells.append(f"{recall}/{len(subset)}")
        lines.append(
            f"| {type_name} | {question_count} | " + " | ".join(cells) + " |"
        )
    return lines


def _controls_table(rows: list[dict[str, Any]]) -> list[str]:
    """Контроли: top1 отдельно, false_accept — непустой контекст."""
    lines = [
        "| qid | variant | index | возвращено | false_accept | top1 (cosine) | "
        "top1 (rerank) | мусор |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        if not row.get("control") or row.get("set") != MAIN_SET or not row.get("ok"):
            continue
        lines.append(
            "| {qid} | {variant} | {index} | {returned} | {fa} | {top1} | {top1r} | {garbage} |".format(
                qid=row.get("qid"),
                variant=row.get("variant"),
                index=row.get("index_version"),
                returned=row.get("returned"),
                fa=_mark(row.get("false_accept")),
                top1=_fmt(row.get("top1")),
                top1r=_fmt(row.get("top1_rerank")),
                garbage=row.get("garbage"),
            )
        )
    return lines


def budget_metrics(row: dict[str, Any], expected: list[str], budget: int = EQUAL_BUDGET_CHARS) -> dict[str, Any]:
    """Recall/мусор при переменном k до равного бюджета символов.

    Порядок — как в выдаче: для реранк-вариантов по закэшированным
    ``rerank_scores``, иначе по ``pool``, а ``results`` — запасной путь.
    Иначе ``structural`` не добирает до 3 000 символов из-за top-5 и
    сравнение нарезок идёт на разном объёме контекста.
    """
    if not row.get("ok"):
        return {"returned": 0, "garbage": 0, "garbage_rate": 0.0, "chars": 0, "fact": False}
    if row.get("rerank_scores"):
        candidates = sorted(
            row["rerank_scores"],
            key=lambda item: (-float(item.get("rerank_score") or 0.0), str(item.get("chunk_id") or "")),
        )
    elif row.get("pool"):
        candidates = list(row["pool"])
    else:
        candidates = list(row.get("results") or [])
    chosen: list[dict[str, Any]] = []
    used = 0
    for item in candidates:
        chars = int(item.get("chars") or 0)
        if chosen and used + chars > budget:
            break
        chosen.append(item)
        used += chars
        if used >= budget:
            break
    found: list[str] = []
    for item in chosen:
        for fact in item.get("facts") or []:
            if fact not in found:
                found.append(fact)
    garbage = sum(1 for item in chosen if not (item.get("facts") or []))
    return {
        "returned": len(chosen),
        "garbage": garbage,
        "garbage_rate": (garbage / len(chosen)) if chosen else 0.0,
        "chars": used,
        "fact": bool(expected) and all(fact in found for fact in expected),
    }


def _budget_stats(
    rows: list[dict[str, Any]],
    questions: dict[str, dict[str, Any]],
    *,
    variant: str,
    index_version: str,
) -> dict[str, Any] | None:
    """Recall/мусор/символы варианта на равном бюджете 3 000."""
    items = [
        row
        for row in rows
        if row.get("variant") == variant
        and row.get("index_version") == index_version
        and row.get("set") == MAIN_SET
        and row.get("ok")
    ]
    if not items:
        return None
    goods = bad = returned = chars = 0
    facts_total = 0
    for row in items:
        question = questions.get(str(row.get("qid"))) or {}
        metric = budget_metrics(row, expected_of(question))
        if not row.get("control"):
            facts_total += 1
            goods += int(metric["fact"])
        bad += metric["garbage"]
        returned += metric["returned"]
        chars += metric["chars"]
    return {
        "recall": goods,
        "facts": facts_total,
        "garbage": bad,
        "returned": returned,
        "rate": (bad / returned) if returned else 0.0,
        "chars": chars,
    }


def chunking_classes(
    rows: list[dict[str, Any]],
    questions: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Класс каждого варианта на 3 000 символов: ``fixed``/``structural``/``mixed``.

    Доминирование — только при recall не хуже и garbage rate не больше.
    Равенство по обоим показателям — не доминирование, поэтому ``mixed``.
    """
    classes: dict[str, str] = {}
    for variant in VARIANTS:
        fixed = _budget_stats(rows, questions, variant=variant, index_version="fixed")
        structural = _budget_stats(
            rows, questions, variant=variant, index_version="structural"
        )
        if fixed is None or structural is None:
            continue
        structural_ok = (
            structural["recall"] >= fixed["recall"]
            and structural["rate"] <= fixed["rate"]
        )
        fixed_ok = (
            fixed["recall"] >= structural["recall"]
            and fixed["rate"] <= structural["rate"]
        )
        if structural_ok and not fixed_ok:
            classes[variant] = "structural"
        elif fixed_ok and not structural_ok:
            classes[variant] = "fixed"
        else:
            classes[variant] = "mixed"
    return classes


def _chunking_table(rows: list[dict[str, Any]], questions: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        f"| variant | fixed recall@5 | structural recall@5 | fixed мусор | structural мусор | "
        f"fixed ctx chars | structural ctx chars |",
        "|---|---|---|---|---|---|---|",
    ]
    for variant in VARIANTS:
        cells: list[str] = []
        for version in INDEX_VERSIONS:
            item = aggregate(rows, questions, variant=variant, index_version=version, dataset=MAIN_SET)
            cells.append(f"{item['recall_after']}/{item['facts']}")
        fixed = aggregate(rows, questions, variant=variant, index_version="fixed", dataset=MAIN_SET)
        structural = aggregate(
            rows, questions, variant=variant, index_version="structural", dataset=MAIN_SET
        )
        if not fixed["rows"] or not structural["rows"]:
            continue
        lines.append(
            "| {variant} | {fr} | {sr} | {fg} | {sg} | {fc} | {sc} |".format(
                variant=variant,
                fr=cells[0],
                sr=cells[1],
                fg=_fmt(fixed["garbage_rate"]),
                sg=_fmt(structural["garbage_rate"]),
                fc=fixed["context_chars"],
                sc=structural["context_chars"],
            )
        )

    lines.extend(
        [
            "",
            f"Равный бюджет {EQUAL_BUDGET_CHARS} символов (k переменный, добор по выдаче):",
            "",
            "| variant | fixed recall | structural recall | fixed мусор | structural мусор | "
            "fixed символов | structural символов | класс |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    classes = chunking_classes(rows, questions)
    for variant in VARIANTS:
        fixed = _budget_stats(rows, questions, variant=variant, index_version="fixed")
        structural = _budget_stats(
            rows, questions, variant=variant, index_version="structural"
        )
        if fixed is None or structural is None:
            continue
        lines.append(
            "| {variant} | {fr}/{ft} | {sr}/{st} | {fg} | {sg} | {fc} | {sc} | {cls} |".format(
                variant=variant,
                fr=fixed["recall"],
                ft=fixed["facts"],
                sr=structural["recall"],
                st=structural["facts"],
                fg=_fmt(fixed["rate"]),
                sg=_fmt(structural["rate"]),
                fc=fixed["chars"],
                sc=structural["chars"],
                cls=classes.get(variant, "n/a"),
            )
        )
    return lines


def chunking_verdict(rows: list[dict[str, Any]], questions: dict[str, dict[str, Any]]) -> str:
    """Победитель только при доминировании на всех вариантах, иначе mixed."""
    classes = chunking_classes(rows, questions)
    if not classes:
        return (
            "на равном бюджете 3 000 символов нет данных для сравнения: "
            "безусловного победителя нет (на этом наборе)."
        )
    if set(classes) != set(VARIANTS):
        missing = [variant for variant in VARIANTS if variant not in classes]
        return (
            "на равном бюджете 3 000 символов нет всех вариантов "
            f"(n/a: {', '.join(f'`{item}`' for item in missing)}): "
            "безусловного победителя нет (на этом наборе)."
        )
    if all(value == "fixed" for value in classes.values()):
        return (
            "на равном бюджете 3 000 символов `fixed` не хуже по recall и не больше "
            "по мусору на всех вариантах: победитель — `fixed` (на этом наборе)."
        )
    if all(value == "structural" for value in classes.values()):
        return (
            "на равном бюджете 3 000 символов `structural` не хуже по recall и не больше "
            "по мусору на всех вариантах: победитель — `structural` (на этом наборе)."
        )
    fixed_variants = [variant for variant, value in classes.items() if value == "fixed"]
    structural_variants = [
        variant for variant, value in classes.items() if value == "structural"
    ]
    mixed_variants = [variant for variant, value in classes.items() if value == "mixed"]
    parts: list[str] = []
    if fixed_variants:
        parts.append("`fixed` доминирует на " + ", ".join(f"`{item}`" for item in fixed_variants))
    if structural_variants:
        parts.append(
            "`structural` доминирует на "
            + ", ".join(f"`{item}`" for item in structural_variants)
        )
    if mixed_variants:
        parts.append(
            "mixed (ни один не доминирует) на "
            + ", ".join(f"`{item}`" for item in mixed_variants)
        )
    return (
        "на равном бюджете 3 000 символов безусловного победителя нет: "
        + "; ".join(parts)
        + ". `fixed` не побеждает за счёт длины чанков; вывод — только «на этом наборе»."
    )


def rewrite_stats(run_id: str) -> dict[str, Any] | None:
    """Сводка rewrite-журнала: латентность и токены (сам журнал не в git)."""
    path = REWRITE_DIR / f"{run_id}.jsonl"
    if not path.is_file():
        return None
    rows = _read_jsonl(path)
    if not rows:
        return None
    latencies = [int(row.get("latency_ms") or 0) for row in rows]
    prompt_tokens = completion_tokens = total_tokens = 0
    for row in rows:
        usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
        prompt_tokens += int(usage.get("prompt_tokens") or 0)
        completion_tokens += int(usage.get("completion_tokens") or 0)
        total_tokens += int(usage.get("total_tokens") or 0)
    return {
        "count": len(rows),
        "median_ms": _median(latencies),
        "max_ms": max(latencies),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "rejected": sum(1 for row in rows if row.get("rejected")),
        "forced": sum(1 for row in rows if row.get("forced")),
    }


def rerank_pair_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Фактические пары реранкера по вариантам и всего (дедуп RRF)."""
    by_variant: dict[str, dict[str, Any]] = {}
    total = 0
    for variant in RERANK_VARIANTS:
        values = [
            int(row.get("reranked") or 0)
            for row in rows
            if row.get("variant") == variant and row.get("ok")
        ]
        pairs = sum(values)
        total += pairs
        by_variant[variant] = {
            "rows": len(values),
            "pairs": pairs,
            "min": min(values) if values else 0,
            "max": max(values) if values else 0,
        }
    return {"variants": by_variant, "total": total}


def _n_a(value: Any) -> str:
    return "n/a" if value is None or value == "" else str(value)


def _latency_table(rows: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| variant | index | forward медиана ms | forward max ms | загрузка ms | "
        "rerank-пар | медиана строки ms |",
        "|---|---|---|---|---|---|---|",
    ]
    for variant in VARIANTS:
        for version in INDEX_VERSIONS:
            items = [
                row
                for row in rows
                if row.get("variant") == variant and row.get("index_version") == version
            ]
            if not items:
                continue
            forward = [
                int(row["rerank_score_ms"])
                for row in items
                if row.get("rerank_score_ms") is not None
            ]
            loads = [
                int(row["rerank_load_ms"])
                for row in items
                if row.get("rerank_load_ms") is not None
            ]
            values = [int(row.get("latency_ms") or 0) for row in items]
            pairs = sum(int(row.get("reranked") or 0) for row in items)
            lines.append(
                "| {variant} | {index} | {fmed} | {fmax} | {load} | {pairs} | {med} |".format(
                    variant=variant,
                    index=version,
                    fmed=_fmt(_median(forward), 0) if forward else "n/a",
                    fmax=max(forward) if forward else "n/a",
                    load=max(loads) if loads else "n/a",
                    pairs=pairs,
                    med=_fmt(_median(values), 0),
                )
            )
    return lines


def _max_rerank_load_ms(rows: list[dict[str, Any]]) -> int | None:
    values = [
        int(row["rerank_load_ms"])
        for row in rows
        if row.get("rerank_load_ms") is not None
    ]
    return max(values) if values else None


def _rerank_requests(rows: list[dict[str, Any]]) -> int:
    """Число строк-вызовов реранкера в основной матрице (52 при полном прогоне)."""
    return sum(1 for row in rows if row.get("variant") in RERANK_VARIANTS)


def render_report(
    run_id: str,
    rows: list[dict[str, Any]],
    ab_rows: list[dict[str, Any]],
    questions_list: list[dict[str, Any]],
    *,
    report_path: Path | str | None = None,
) -> str:
    questions = question_map(questions_list)
    first_ok = next((row for row in rows if row.get("ok")), {})
    first_rerank = next(
        (
            row
            for row in rows
            if row.get("variant") in RERANK_VARIANTS and row.get("reranker")
        ),
        {},
    )
    reranker = first_rerank.get("reranker") or {}
    if reranker:
        reranker_model = reranker.get("model") or config.DAY23_RERANKER_MODEL
        reranker_max_length = reranker.get("max_length") or config.DAY23_RERANKER_MAX_LENGTH
        reranker_batch = reranker.get("batch") or config.DAY23_RERANKER_BATCH
        reranker_threads = reranker.get("threads") or config.DAY23_RERANKER_THREADS
        reranker_device = reranker.get("device") or config.DAY23_RERANKER_DEVICE
        reranker_torch = _n_a(reranker.get("torch"))
        reranker_transformers = _n_a(reranker.get("transformers"))
        reranker_cache = reranker.get("cache") or config.DAY23_RERANKER_CACHE
        reranker_cache_display = f"`{reranker_cache}`"
    else:
        reranker_model = reranker_max_length = reranker_batch = "n/a"
        reranker_threads = reranker_device = "n/a"
        reranker_torch = reranker_transformers = "n/a"
        reranker_cache_display = "n/a"
    pair_stats = rerank_pair_stats(rows)
    pair_by_variant = pair_stats["variants"]
    if pair_stats["total"]:
        pair_line = (
            "- реранк: до 20 пар на запрос, batch=20; фактически "
            f"{pair_by_variant['vector_filter']['pairs']} пар у `vector_filter` "
            f"({pair_by_variant['vector_filter']['rows']} строк, "
            f"{pair_by_variant['vector_filter']['min']}–{pair_by_variant['vector_filter']['max']} "
            "на запрос), "
            f"{pair_by_variant['hybrid_rewrite']['pairs']} у `hybrid_rewrite` "
            f"({pair_by_variant['hybrid_rewrite']['rows']} строк, "
            f"{pair_by_variant['hybrid_rewrite']['min']}–{pair_by_variant['hybrid_rewrite']['max']} "
            "на запрос), всего "
            f"{pair_stats['total']} пар (дедуп RRF); A/B — до 26 вызовов отдельно;"
        )
    else:
        pair_line = "- реранк: rerank-строк нет (n/a), пар нет; A/B — отдельно;"
    rewrite_usage = rewrite_stats(run_id)
    rewrite_model = None
    rewrite_prompt = None
    for row in rows:
        meta = row.get("rewrite") or {}
        if meta.get("model"):
            rewrite_model = meta.get("model")
            rewrite_prompt = meta.get("prompt_version")
            break
    if rewrite_usage is None:
        rewrite_line = (
            "- rewrite-журнал не найден рядом с отчётом; латентность и токены — "
            f"в `data/day23/rewrite/{run_id}.jsonl`."
        )
    else:
        rewrite_line = (
            f"- rewrite-запросов: {rewrite_usage['count']}, медиана "
            f"{_fmt(rewrite_usage['median_ms'], 0)} ms, max {rewrite_usage['max_ms']} ms; "
            f"токены prompt/completion/total: {rewrite_usage['prompt_tokens']}/"
            f"{rewrite_usage['completion_tokens']}/{rewrite_usage['total_tokens']}; "
            f"отклонено: {rewrite_usage['rejected']}, forced-токенов: {rewrite_usage['forced']}."
        )
    lines = [
        "# День 23. Прогон P1: реранкинг, лексика и rewrite",
        "",
        f"run_id: {run_id}",
        "",
        "Все числа пересчитаны по журналу `data/day23/run/"
        f"{run_id}.jsonl` (и `{run_id}-ab.jsonl`). Выводы — только «на этом наборе»: "
        "10 утверждённых вопросов дня 22 (8 факт + 2 контроля) и token set из 3 вопросов.",
        "",
        "## 1. Параметры прогона",
        "",
        f"- строк основной матрицы: {len(rows)} (ожидается {EXPECTED_ROWS}: "
        f"13 вопросов × 4 варианта × 2 индекса);",
        f"- строк A/B: {len(ab_rows)} (ожидается {EXPECTED_AB_ROWS}: 13 × 2, "
        "`hybrid_rewrite` с исходным запросом);",
        f"- rerank-запросов основной матрицы: "
        f"{_rerank_requests(rows)} (ожидается 52: 13 × 2 реранк-варианта × 2 индекса);",
        pair_line,
        f"- `k_before` = {config.DAY23_K_BEFORE} (20 dense или 10 dense + 10 lexical), "
        f"`k_after` = {config.DAY23_K_AFTER}, backfill off;",
        f"- порог `t_rerank` = {config.DAY23_THRESHOLD}; sensitivity "
        f"{', '.join(str(item) for item in config.DAY23_SENSITIVITY_THRESHOLDS)} "
        "по закэшированным score, без повторного реранка;",
        f"- RRF: `rrf_k` = {config.DAY23_RRF_K}, веса dense/lexical = "
        f"{config.DAY23_WEIGHTS[0]}/{config.DAY23_WEIGHTS[1]};",
        f"- cross-encoder: `{reranker_model}`, "
        f"`max_length` = {reranker_max_length}, batch = {reranker_batch}, "
        f"threads = {reranker_threads}, device = {reranker_device}, "
        f"torch = {reranker_torch}, transformers = {reranker_transformers}, "
        f"cache = {reranker_cache_display};",
        f"- rewrite: модель `{rewrite_model or config.DAY23_REWRITE_MODEL}`, "
        f"prompt `{rewrite_prompt or config.DAY23_REWRITE_PROMPT_VERSION}`, "
        f"temperature {config.DAY23_REWRITE_TEMPERATURE}, один вызов на вопрос; "
        "1–3 формулировки объединяются в один поисковый текст (multi-query не входит в P1);",
        f"- `corpus_hash` = `{first_ok.get('corpus_hash') or corpus_hash()}`;",
        f"- `index_hash` fixed = `{index_hash('fixed')}`, "
        f"structural = `{index_hash('structural')}`;",
        "- latency измерена на машине прогона (CPU); `latency_ms` строки — полное "
        "время, §8 отдельно показывает forward `rerank_score_ms` и загрузку "
        "`rerank_load_ms`; загрузка в forward не входит.",
        "",
        "## 2. Основная матрица (10 вопросов дня 22)",
        "",
        f"Ожидается {EXPECTED_MAIN * len(VARIANTS) * len(INDEX_VERSIONS)} строк.",
        "",
        *_main_table(rows, MAIN_SET),
        "",
        "## 3. Сводка по вариантам и индексам",
        "",
        "### 3.1. Основной набор (8 факт-вопросов + 2 контроля)",
        "",
        *_summary_table(rows, questions, MAIN_SET),
        "",
        "### 3.2. Token set (3 вопроса с точными токенами)",
        "",
        *_summary_table(rows, questions, TOKEN_SET),
        "",
        "### 3.3. Контроли и ложное принятие (q09/q10)",
        "",
        *_controls_table(rows),
        "",
        "### 3.4. Token set, все 24 строки",
        "",
        *_main_table(rows, TOKEN_SET),
        "",
        "## 4. Rewrite A/B: исходный и переписанный запрос",
        "",
        "Одинаковый pipeline/бюджет/порог/реранкер; переписанные строки — из основной "
        "матрицы `hybrid_rewrite`, исходные — из `-ab.jsonl`.",
        "",
        *_rewrite_ab_table(rows, ab_rows),
        "",
        "### 4.1. Rewrite-журнал: латентность и токены",
        "",
        rewrite_line,
        "",
        "## 5. Sensitivity порога `t_rerank`",
        "",
        "0.5 — основная таблица; 0.3/0.7 — проверка чувствительности на тех же "
        "закэшированных score. Значения зафиксированы до прогона, а не выбраны по лучшему числу.",
        "",
        *_sensitivity_table(rows, questions),
        "",
        "## 6. По типам вопросов",
        "",
        "### 6.1. `structural`",
        "",
        *_type_table(rows, "structural"),
        "",
        "### 6.2. `fixed`",
        "",
        *_type_table(rows, "fixed"),
        "",
        "## 7. Chunking: `fixed` против `structural`",
        "",
        "### 7.1. `k_after = 5` и `context chars`",
        "",
        *_chunking_table(rows, questions),
        "",
        "### 7.2. Вывод по chunking",
        "",
        chunking_verdict(rows, questions),
        "",
        "Отдельно: в дне 22 `structural` уже был лучше по hit@1/MRR (5/8 против 3/8, "
        "MRR 0.792 против 0.594). День 23 проверяет, меняется ли вывод с реранком, "
        "лексикой и rewrite; победитель объявляется только при не худшем recall и "
        "меньшем/равном мусоре на сопоставимом бюджете.",
        "",
        "## 8. Latency на машине прогона",
        "",
        *_latency_table(rows),
        "",
        f"Загрузка модели (первый rerank-вызов) отдельно от forward: "
        f"`rerank_load_ms` max = "
        f"{_max_rerank_load_ms(rows) if _max_rerank_load_ms(rows) is not None else 'n/a'}; "
        "в forward `rerank_score_ms` не входит.",
        "",
        "## 9. Ограничения",
        "",
        "- 10 основных вопросов — 10 п.п.; token set — 3 вопроса: выводы по типам — "
        "направление, а не обещание качества;",
        "- порог 0.5 зафиксирован до прогона, sensitivity 0.3/0.7 — не калибровка "
        "под приёмочный набор;",
        "- rewrite один: одна модель, один промпт, без multi-query/декомпозиции;",
        "- LLM-судья и массовая answer-eval не входят в P1; end-to-end проверяется "
        "отдельным сценарием;",
        "- latency зависит от CPU, потоков, кэша и версий `torch`/`transformers`;",
        "- оба индекса сравниваются на одном наборе и одном бюджете; смешивать "
        "`fixed`/`structural` в одной выдаче нельзя.",
        "",
    ]
    return "\n".join(lines)


def write_report(
    run_id: str,
    *,
    rows: list[dict[str, Any]] | None = None,
    ab_rows: list[dict[str, Any]] | None = None,
    questions_path: Path | str | None = None,
    report_path: Path | str | None = None,
    force: bool = False,
) -> Path:
    run_id = safe_run_id(run_id)
    target = Path(report_path) if report_path is not None else REPORT_PATH
    if rows is None:
        path = RUN_DIR / f"{run_id}.jsonl"
        if not path.is_file():
            raise SystemExit(f"нет журнала: {path}")
        rows = _read_jsonl(path)
    if ab_rows is None:
        ab_path = RUN_DIR / f"{run_id}-ab.jsonl"
        ab_rows = _read_jsonl(ab_path) if ab_path.is_file() else []
    questions = load_questions(questions_path)
    validate_questions(questions)
    if target.is_file() and not force:
        text = target.read_text(encoding="utf-8")
        match = re.search(r"^run_id:\s*(\S+)", text, re.MULTILINE)
        if match and match.group(1) != run_id:
            raise SystemExit(
                f"отчёт уже содержит run_id {match.group(1)}; новый прогон — новый файл "
                "или явный --force"
            )
    content = render_report(run_id, rows, ab_rows, questions, report_path=target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_lexical_build() -> dict[str, Any]:
    try:
        report = day23_lexical.build_index()
    except day23_lexical.LexicalUnavailable as exc:
        raise SystemExit(f"лексический индекс не собран: {exc}") from exc
    manifest = {"strategies": {}}
    manifest_path = Path(config.DAY21_INDEX_DIR) / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {"strategies": {}}
    for version, info in report["versions"].items():
        print(f"{version}: {info['chunks']} чанков, проиндексировано {info['indexed']}")
        expected = (manifest.get("strategies") or {}).get(version, {}).get("chunks")
        if expected is not None and int(expected) != int(info["chunks"]):
            raise SystemExit(
                f"{version}: в манифесте {expected} чанков, в JSON {info['chunks']} — "
                "покрытие неполное"
            )
    print(f"БД: {report['db']}")
    return report


def run_report(run_id: str, *, force: bool = False) -> Path:
    path = write_report(run_id, force=force)
    print(f"отчёт: {path}")
    return path


async def run_search(
    query: str,
    *,
    variant: str,
    index_version: str,
    threshold: float | None,
    rewrite: str,
    json_output: bool,
    reranker: Any | None = None,
    dense_fn: Callable[..., Any] | None = None,
    lexical_fn: Callable[..., Any] | None = None,
    llm_call: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    payload = await search_variant(
        query,
        variant=variant,
        index_version=index_version,
        threshold=threshold,
        rewrite=rewrite,
        reranker=reranker,
        dense_fn=dense_fn,
        lexical_fn=lexical_fn,
        rewrite_llm=llm_call,
    )
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(
            f"диагностика: variant={payload.get('variant')} "
            f"latency_ms={payload.get('latency_ms')} "
            f"error={payload.get('error_kind') or 'нет'}",
            file=sys.stderr,
        )
    else:
        print(
            f"variant={payload.get('variant')} index={payload.get('index_version')} "
            f"k_before={payload.get('k_before')} k_after={payload.get('k_after')} "
            f"ok={payload.get('ok')}"
        )
        if payload.get("error_kind"):
            print(f"ошибка: {payload.get('error_kind')}: {payload.get('error')}")
        if payload.get("rewrite", {}).get("used"):
            print(f"rewrite: {payload['rewrite'].get('text')}")
        if payload.get("rerank_query"):
            print(
                f"rerank_query ({payload.get('rerank_query_source')}): "
                f"{payload.get('rerank_query')}"
            )
        for item in payload.get("results") or []:
            print(
                f"[{item.get('rank')}] {str(item.get('chunk_id'))[:8]} "
                f"score={item.get('score')} rrf={item.get('rrf_score')} "
                f"rerank={item.get('rerank_score')} {item.get('section')}"
            )
    return payload


def run_rerank_check(*, pairs: int = 20, local_only: bool = False) -> dict[str, Any]:
    chunks = day23_lexical.load_chunks("structural")
    count = max(1, int(pairs))
    sample = chunks[:count]
    query = "sequence flow direction between process elements"
    reranker = day23_rerank.CrossEncoderReranker(local_files_only=local_only)
    payload = reranker.score_pairs(
        [(query, day23_rerank.rerank_passage(item)) for item in sample]
    )
    result = {
        "model": reranker.model_name,
        "pairs": len(sample),
        # forward без загрузки весов; загрузка отдельным полем.
        "score_ms": payload.get("score_ms"),
        "load_ms": payload.get("load_ms"),
        "total_ms": int(payload.get("score_ms") or 0) + int(payload.get("load_ms") or 0),
        "truncated": payload.get("truncated"),
        "max_tokens": payload.get("max_tokens"),
        "meta": reranker.meta(),
        "scores": payload.get("scores"),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.day23_eval")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("lexical-build", help="собрать FTS5 по чанкам fixed/structural")

    retrieval = sub.add_parser("retrieval", help="матрица 13×4×2 и A/B")
    retrieval.add_argument("--run-id", required=True)
    retrieval.add_argument("--variant", default="all", choices=["all", *VARIANTS])
    retrieval.add_argument("--index", default="all", choices=["all", *INDEX_VERSIONS])
    retrieval.add_argument("--threshold", type=float, default=None)
    retrieval.add_argument("--questions", default=None)

    search = sub.add_parser("search", help="один запрос без записи журнала")
    search.add_argument("--query", required=True)
    search.add_argument("--variant", required=True, choices=list(VARIANTS))
    search.add_argument("--index", default=DEFAULT_INDEX, choices=list(INDEX_VERSIONS))
    search.add_argument("--threshold", type=float, default=None)
    search.add_argument("--rewrite", default="auto", choices=["auto", "on", "off"])
    search.add_argument("--json", action="store_true", dest="json_output")

    rerank = sub.add_parser("rerank-check", help="live-проверка модели и латентности")
    rerank.add_argument("--pairs", type=int, default=20)
    rerank.add_argument("--local-only", action="store_true")

    report = sub.add_parser("report", help="отчёт по журналу")
    report.add_argument("--run-id", required=True)
    report.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    args = build_parser().parse_args(argv)
    if args.command == "lexical-build":
        run_lexical_build()
    elif args.command == "retrieval":
        asyncio.run(
            run_matrix(
                args.run_id,
                variant=args.variant,
                index=args.index,
                threshold=args.threshold,
                questions_path=args.questions,
            )
        )
    elif args.command == "search":
        asyncio.run(
            run_search(
                args.query,
                variant=args.variant,
                index_version=args.index,
                threshold=args.threshold,
                rewrite=args.rewrite,
                json_output=bool(args.json_output),
            )
        )
    elif args.command == "rerank-check":
        try:
            run_rerank_check(pairs=args.pairs, local_only=bool(args.local_only))
        except day23_rerank.RerankerUnavailable as exc:
            print(f"reranker_unavailable: {exc}", file=sys.stderr)
            return 2
    elif args.command == "report":
        run_report(args.run_id, force=bool(args.force))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
