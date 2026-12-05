"""Day 22-routing: сравнение routed-поиска с текущей structural.

Только поиск: 15 вопросов (10 основных из дня 22 и 5 граничных) × 2 стратегии
= 30 строк журнала. LLM не вызывается, ответов и ``usage`` в строках нет.

Запуск::

    python -m app.day22_routing_eval retrieval --run-id route1

Журнал: ``data/day22-routing/run/<run_id>.jsonl``. Отчёт:
``learn/day-22-routing/rag-eval.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from app import config
from app.day21_search import search_documents
from app.day22_rag_eval import load_questions, validate_questions
from app.day22_routing_index import (
    INDEX_DIR,
    K as DEFAULT_K,
    MANIFEST_PATH,
    THRESHOLD as DEFAULT_THRESHOLD,
    TOPO,
)
from app.day22_routing_search import search_routed

ROOT = Path(__file__).resolve().parent.parent
MAIN_QUESTIONS_PATH = ROOT / "learn" / "day-22" / "eval-questions.md"
BOUNDARY_QUESTIONS_PATH = ROOT / "learn" / "day-22-routing" / "eval-questions.md"
RUN_DIR = ROOT / "data" / "day22-routing" / "run"
REPORT_PATH = ROOT / "learn" / "day-22-routing" / "rag-eval.md"
DAY21_STRUCTURAL_PATH = config.DAY21_INDEX_DIR / "indexes" / "structural.json"
DAY21_MANIFEST_PATH = config.DAY21_INDEX_DIR / "manifest.json"

STRATEGIES = ("routed", "structural")
CONTROL_IDS = {"q09", "q10"}
GROUP_ORDER = (
    "java",
    "docs",
    "bpmn",
    "paraphrase",
    "needle",
    "comparison",
    "boundary",
    "control",
)
SAFE_RUN_ID = re.compile(r"[^a-zA-Z0-9._-]+")
BOUNDARY_ID = re.compile(r"b\d{2}")

SearchFn = Callable[..., Awaitable[dict[str, Any]]]


# ---------------------------------------------------------------------------
# Вопросы
# ---------------------------------------------------------------------------


def _clean(value: str) -> str:
    return value.strip().strip("`").strip()


def _split(value: str) -> list[str]:
    parts = [_clean(item) for item in value.split(";")]
    return [item for item in parts if item and item not in {"—", "-", "–"}]


def parse_boundary_questions(text: str) -> list[dict[str, Any]]:
    """Разобрать таблицу граничных вопросов (7 колонок, id b01–b05)."""
    questions: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [_clean(cell) for cell in stripped.strip("|").split("|")]
        if len(cells) < 7 or not BOUNDARY_ID.fullmatch(cells[0]):
            continue
        questions.append(
            {
                "id": cells[0],
                "question": cells[1],
                "type": cells[2],
                "expected": _split(cells[3]),
                "sources": _split(cells[4]),
                "section": _clean(cells[5]),
                "comment": cells[6],
            }
        )
    return questions


def validate_boundary_questions(questions: list[dict[str, Any]]) -> None:
    if len(questions) != 5:
        raise SystemExit(f"в граничном наборе {len(questions)} вопросов, нужно 5")
    ids = [item["id"] for item in questions]
    if ids != ["b01", "b02", "b03", "b04", "b05"]:
        raise SystemExit(f"граничные id не по ТЗ: {ids}")
    for item in questions:
        if not item["question"] or not item["sources"] or not item["section"]:
            raise SystemExit(f"у {item['id']} нет вопроса, source или section")
        if not 1 <= len(item["expected"]) <= 3:
            raise SystemExit(f"у {item['id']} должно быть 1–3 ожидаемые строки")
        if item["type"] not in {"docs", "java", "bpmn"}:
            raise SystemExit(f"у {item['id']} неизвестный тип: {item['type']}")


def load_boundary_questions(
    path: Path = BOUNDARY_QUESTIONS_PATH,
) -> list[dict[str, Any]]:
    if not path.is_file():
        raise SystemExit(f"нет файла граничных вопросов: {path}")
    questions = parse_boundary_questions(path.read_text(encoding="utf-8"))
    validate_boundary_questions(questions)
    return questions


def load_all_questions() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    main, approved = load_questions(MAIN_QUESTIONS_PATH)
    validate_questions(main)
    if not approved:
        raise SystemExit(
            "основной набор не утверждён: в learn/day-22/eval-questions.md "
            "стоит «утверждено: нет»"
        )
    return main, load_boundary_questions()


# ---------------------------------------------------------------------------
# Метрики
# ---------------------------------------------------------------------------


def split_fact(expected: list[str], chunk_texts: list[str]) -> bool:
    """Факт разрезан нарезкой, если хотя бы одна строка не встречается целиком."""
    if not expected:
        return False
    for line in expected:
        if not any(line in text for text in chunk_texts):
            return True
    return False


def fact_rank(results: list[dict[str, Any]], expected: list[str]) -> int | None:
    if not expected:
        return None
    for rank, item in enumerate(results, start=1):
        text = str(item.get("_text") or item.get("text") or "")
        if any(line in text for line in expected):
            return rank
    return None


def _results_view(
    search: dict[str, Any],
    strategy: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(search.get("results") or [], start=1):
        text = str(item.get("text") or "")
        rank = item.get("rank")
        collection = item.get("collection")
        if not collection:
            collection = "day21_structural" if strategy == "structural" else None
        rows.append(
            {
                "rank": int(rank) if rank is not None else index,
                "chunk_id": item.get("chunk_id"),
                "score": item.get("score"),
                "source": item.get("source"),
                "section": item.get("section"),
                "chars": item.get("chars")
                if item.get("chars") is not None
                else len(text),
                "collection": collection,
                # текст нужен только для расчёта строки, в журнал не попадает
                "_text": text,
            }
        )
    return rows


def _per_index_view(search: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    view: dict[str, list[dict[str, Any]]] = {}
    per_index = search.get("per_index") or {}
    for key in ("text", "code"):
        items: list[dict[str, Any]] = []
        for index, item in enumerate(per_index.get(key) or [], start=1):
            text = str(item.get("text") or "")
            rank = item.get("rank")
            items.append(
                {
                    "rank": int(rank) if rank is not None else index,
                    "chunk_id": item.get("chunk_id"),
                    "score": item.get("score"),
                    "source": item.get("source"),
                    "section": item.get("section"),
                    "chars": item.get("chars")
                    if item.get("chars") is not None
                    else len(text),
                }
            )
        view[key] = items
    return view


def build_retrieval_row(
    run_id: str,
    question: dict[str, Any],
    set_name: str,
    strategy: str,
    search: dict[str, Any],
    manifest: dict[str, Any],
    *,
    split: bool,
) -> dict[str, Any]:
    expected = list(question.get("expected") or [])
    results = _results_view(search, strategy)
    union = "\n".join(item["_text"] for item in results)
    found = bool(expected) and all(line in union for line in expected)
    rank = fact_rank(results, expected)
    top1 = float(results[0]["score"]) if results else None
    threshold_value = search.get("threshold")
    if threshold_value is None:
        threshold_value = manifest.get("threshold", DEFAULT_THRESHOLD)
    threshold = float(threshold_value)
    embedder = manifest.get("embedder")
    return {
        "run_id": run_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "qid": question["id"],
        "set": set_name,
        "type": question["type"],
        "strategy": strategy,
        "topology": TOPO if strategy == "routed" else "single_index",
        "k": int(search.get("k") or manifest.get("k") or DEFAULT_K),
        "threshold": threshold,
        "params": manifest.get("params"),
        "corpus_hash": manifest.get("corpus_hash"),
        "built_at": manifest.get("built_at"),
        "embedder": embedder.get("id") if isinstance(embedder, dict) else None,
        "results": results,
        "per_index": _per_index_view(search) if strategy == "routed" else None,
        "top1": top1,
        "fact_in_top5": found,
        "fact_rank": rank,
        "split_fact": bool(split),
        "empty": not results,
        "false_accept": bool(
            question["id"] in CONTROL_IDS
            and top1 is not None
            and top1 >= threshold
        ),
    }


def _journal_row(row: dict[str, Any]) -> dict[str, Any]:
    """Строка журнала: без текстов чанков и служебных полей."""
    clean = {key: value for key, value in row.items() if not key.startswith("_")}
    clean["results"] = [
        {key: value for key, value in item.items() if not key.startswith("_")}
        for item in row.get("results") or []
    ]
    return clean


# ---------------------------------------------------------------------------
# Индекс: тексты, метаданные чанков, манифест
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _collection_json_paths(index_dir: Path) -> dict[str, Path]:
    manifest = _read_json(index_dir / "manifest.json")
    collections = (manifest or {}).get("collections") or {}
    paths: dict[str, Path] = {}
    for key in ("text", "code"):
        info = collections.get(key) or {}
        relative = info.get("json")
        if relative:
            path = Path(relative)
            paths[key] = path if path.is_absolute() else config.ROOT / path
        else:
            paths[key] = index_dir / "indexes" / f"{key}.json"
    return paths


def _chunks(path: Path) -> list[dict[str, Any]]:
    payload = _read_json(path)
    if not isinstance(payload, dict):
        return []
    return list(payload.get("chunks") or [])


def _texts_from_json(paths: list[Path]) -> list[str]:
    texts: list[str] = []
    for path in paths:
        for chunk in _chunks(path):
            texts.append(str(chunk.get("text") or ""))
    return texts


def index_split_texts(index_dir: Path = INDEX_DIR) -> dict[str, list[str]]:
    """Тексты чанков коллекций для ``split_fact``: routed и structural."""
    routed_paths = list(_collection_json_paths(index_dir).values())
    missing = [str(path) for path in routed_paths if not path.is_file()]
    if missing:
        raise SystemExit(
            "нет JSON-индекса routed; сначала сборка: " + ", ".join(missing)
        )
    if not DAY21_STRUCTURAL_PATH.is_file():
        raise SystemExit(f"нет baseline-индекса: {DAY21_STRUCTURAL_PATH}")
    return {
        "routed": _texts_from_json(routed_paths),
        "structural": _texts_from_json([DAY21_STRUCTURAL_PATH]),
    }


def index_chunk_map(index_dir: Path = INDEX_DIR) -> dict[str, dict[str, Any]]:
    """``chunk_id`` → ``source/start/end`` для дублей и соседей в top-5."""
    mapping: dict[str, dict[str, Any]] = {}
    paths = list(_collection_json_paths(index_dir).values())
    paths.append(DAY21_STRUCTURAL_PATH)
    for path in paths:
        for chunk in _chunks(path):
            chunk_id = str(chunk.get("chunk_id") or "")
            if not chunk_id or chunk_id in mapping:
                continue
            mapping[chunk_id] = {
                "source": chunk.get("source"),
                "start": int(chunk.get("start") or 0),
                "end": int(chunk.get("end") or 0),
            }
    return mapping


# ---------------------------------------------------------------------------
# Журнал и отчёт
# ---------------------------------------------------------------------------


def _run_id(value: str) -> str:
    cleaned = SAFE_RUN_ID.sub("_", (value or "").strip())
    if not cleaned:
        raise SystemExit("пустой run-id")
    return cleaned


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {path}")
    with path.open("x", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _p90(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(math.ceil(0.9 * len(ordered))) - 1))
    return ordered[index]


def _group(row: dict[str, Any]) -> str:
    if row["set"] == "boundary":
        return "boundary"
    if row["type"] in {"control", "control_lex"}:
        return "control"
    return row["type"]


def _metrics(
    rows: list[dict[str, Any]],
    strategy: str,
    fact_ids: set[str],
) -> dict[str, Any]:
    items = [row for row in rows if row["strategy"] == strategy]
    facts = [row for row in items if row["qid"] in fact_ids]
    total = len(facts)
    recall = sum(1 for row in facts if row["fact_in_top5"])
    hit1 = sum(
        1
        for row in facts
        if row["fact_in_top5"] and row["fact_rank"] == 1
    )
    mrr = (
        sum(1.0 / row["fact_rank"] for row in facts if row["fact_rank"])
        / total
        if total
        else 0.0
    )
    ranks = [row["fact_rank"] for row in facts if row["fact_rank"]]
    return {
        "questions": len({row["qid"] for row in items}),
        "facts": total,
        "recall": recall,
        "hit1": hit1,
        "mrr": mrr,
        "mean_rank": sum(ranks) / len(ranks) if ranks else None,
        "empty": sum(1 for row in items if row["empty"]),
        "false_accept": sum(1 for row in items if row["false_accept"]),
    }


def _top5(row: dict[str, Any]) -> str:
    if not row["results"]:
        return "—"
    bits: list[str] = []
    for item in row["results"]:
        chunk_id = str(item.get("chunk_id") or "")[:8]
        suffix = ""
        if row["strategy"] == "routed" and item.get("collection"):
            suffix = f"({item['collection']})"
        bits.append(f"{chunk_id}:{item['rank']}:{_fmt(item.get('score'))}{suffix}")
    return "<br>".join(bits)


def _pairs(
    results: list[dict[str, Any]],
    chunk_map: dict[str, dict[str, Any]],
) -> tuple[int, int]:
    duplicate = 0
    neighbor = 0
    positions: list[tuple[str, int, int]] = []
    for item in results:
        meta = chunk_map.get(str(item.get("chunk_id") or ""))
        if not meta:
            continue
        positions.append(
            (str(meta.get("source") or ""), int(meta["start"]), int(meta["end"]))
        )
    for left_index in range(len(positions)):
        for right_index in range(left_index + 1, len(positions)):
            left = positions[left_index]
            right = positions[right_index]
            if left[0] != right[0]:
                continue
            if left[1] < right[2] and right[1] < left[2]:
                duplicate += 1
                continue
            distance = max(left[1], right[1]) - min(left[2], right[2])
            if 0 <= distance <= 50:
                neighbor += 1
    return duplicate, neighbor


def _context_stats(
    rows: list[dict[str, Any]],
    strategy: str,
    fact_ids: set[str],
    chunk_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    facts = [
        row
        for row in rows
        if row["strategy"] == strategy and row["qid"] in fact_ids
    ]
    top5_sizes = [
        sum(int(item.get("chars") or 0) for item in row["results"]) for row in facts
    ]
    chunk_sizes = [
        int(item.get("chars") or 0) for row in facts for item in row["results"]
    ]
    duplicate_questions = 0
    duplicate_pairs = 0
    neighbor_questions = 0
    neighbor_pairs = 0
    for row in facts:
        duplicate, neighbor = _pairs(row["results"], chunk_map)
        if duplicate:
            duplicate_questions += 1
            duplicate_pairs += duplicate
        if neighbor:
            neighbor_questions += 1
            neighbor_pairs += neighbor
    return {
        "avg_top5_chars": sum(top5_sizes) / len(top5_sizes) if top5_sizes else 0.0,
        "median": statistics.median(chunk_sizes) if chunk_sizes else 0,
        "p90": _p90(chunk_sizes),
        "max": max(chunk_sizes) if chunk_sizes else 0,
        "share_lt200": (
            sum(1 for size in chunk_sizes if size < 200) / len(chunk_sizes)
            if chunk_sizes
            else 0.0
        ),
        "duplicate_questions": duplicate_questions,
        "duplicate_pairs": duplicate_pairs,
        "neighbor_questions": neighbor_questions,
        "neighbor_pairs": neighbor_pairs,
        "questions": len(facts),
    }


def _baseline_chunks() -> int | None:
    payload = _read_json(DAY21_MANIFEST_PATH)
    if not isinstance(payload, dict):
        return None
    info = (payload.get("strategies") or {}).get("structural") or {}
    return int(info["chunks"]) if info.get("chunks") is not None else None


def _build_report(
    run_id: str,
    rows: list[dict[str, Any]],
    questions: list[tuple[dict[str, Any], str]],
    manifest: dict[str, Any],
    threshold: float,
    k: int,
    chunk_map: dict[str, dict[str, Any]],
) -> str:
    by_id = {question["id"]: question for question, _set in questions}
    fact_ids = {qid for qid, question in by_id.items() if question.get("expected")}
    embedder = manifest.get("embedder")
    embedder_id = embedder.get("id") if isinstance(embedder, dict) else None
    collections = manifest.get("collections") or {}
    text_chunks = (collections.get("text") or {}).get("chunks", "—")
    code_chunks = (collections.get("code") or {}).get("chunks", "—")
    baseline_chunks = _baseline_chunks()
    params = manifest.get("params") or {}
    recursive_params = params.get("recursive") or {}
    structural_params = params.get("structural") or {}
    ast_params = params.get("ast_java") or {}
    chunking_line = (
        f"`recursive`: {recursive_params.get('chunk_size', '—')}/"
        f"{recursive_params.get('chunk_overlap', '—')}; "
        f"`structural`: target {structural_params.get('target', '—')}, "
        f"soft {structural_params.get('soft_max', '—')}, "
        f"hard {structural_params.get('hard_max', '—')}, "
        f"overlap {structural_params.get('overlap', '—')}; "
        f"`ast_java`: max_chars {ast_params.get('max_chars', '—')}, "
        f"large_file_bytes {ast_params.get('large_file_bytes', '—')}"
    )

    lines = [
        "# Day 22-routing. Сравнение поиска: routed vs structural",
        "",
        "## 1. Параметры",
        "",
        f"- `run_id`: `{run_id}`",
        f"- `built_at`: `{manifest.get('built_at')}`",
        f"- `corpus_hash`: `{manifest.get('corpus_hash')}`",
        f"- эмбеддер: `{embedder_id}`",
        f"- `k = {k}`, порог `{threshold:.2f}` (без перекалибровки)",
        f"- нарезка: {chunking_line}",
        f"- `day22r_text`: {text_chunks} чанков; `day22r_code`: {code_chunks} чанков; "
        f"baseline `day21_structural`: {baseline_chunks if baseline_chunks is not None else '—'} чанков",
        f"- строк журнала: {len(rows)} (15 вопросов × 2 стратегии)",
        "",
        "## 2. Таблица по вопросам",
        "",
        "| qid | набор | тип | стратегия | top1 | факт в top-5 | ранг факта | "
        "split_fact | пусто | false_accept | top-5 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['qid']} | {row['set']} | {row['type']} | {row['strategy']} | "
            f"{_fmt(row['top1'])} | {'да' if row['fact_in_top5'] else 'нет'} | "
            f"{_fmt(row['fact_rank'], 0)} | {'да' if row['split_fact'] else 'нет'} | "
            f"{'да' if row['empty'] else 'нет'} | "
            f"{'да' if row['false_accept'] else 'нет'} | {_top5(row)} |"
        )

    lines += [
        "",
        "## 3. Сводка по типам",
        "",
        "| тип | вопросов | стратегия | recall@5 | hit@1 | MRR | средний ранг | "
        "пустых | false_accept |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for group in GROUP_ORDER:
        group_rows = [row for row in rows if _group(row) == group]
        if not group_rows:
            continue
        for strategy in STRATEGIES:
            item = _metrics(group_rows, strategy, fact_ids)
            if item["facts"]:
                recall_text = f"{item['recall']}/{item['facts']}"
                hit1_text = f"{item['hit1']}/{item['facts']}"
                mrr_text = _fmt(item["mrr"])
                rank_text = _fmt(item["mean_rank"], 1)
            else:
                recall_text = hit1_text = mrr_text = rank_text = "—"
            lines.append(
                f"| {group} | {item['questions']} | {strategy} | "
                f"{recall_text} | {hit1_text} | {mrr_text} | {rank_text} | "
                f"{item['empty']} | {item['false_accept']} |"
            )
    lines += [
        "",
        "`recall@5` — все ожидаемые строки вопроса в объединении текстов top-5; "
        "`hit@1` — полный факт в чанке на первом месте; MRR и средний ранг — "
        "по первому чанку, где встретилась хотя бы одна ожидаемая строка "
        "(поэтому у q08 факт неполный, но ранг 1).",
        "",
        "### Вывод по типам",
        "",
    ]
    for group in GROUP_ORDER:
        group_rows = [row for row in rows if _group(row) == group]
        if not group_rows:
            continue
        routed_metrics = _metrics(group_rows, "routed", fact_ids)
        structural_metrics = _metrics(group_rows, "structural", fact_ids)
        if not routed_metrics["facts"]:
            lines.append(
                f"- {group}: так же — у обеих стратегий пустая выдача на контролях."
            )
            continue

        def _score(item: dict[str, Any]) -> tuple[int, int, float]:
            return (item["recall"], item["hit1"], round(item["mrr"], 6))

        if _score(routed_metrics) > _score(structural_metrics):
            verdict_word = "routed лучше"
        elif _score(routed_metrics) < _score(structural_metrics):
            verdict_word = "routed хуже"
        else:
            verdict_word = "так же"
        total = routed_metrics["facts"]
        lines.append(
            f"- {group}: {verdict_word}; recall@5 "
            f"{routed_metrics['recall']}/{total} против "
            f"{structural_metrics['recall']}/{total}, hit@1 "
            f"{routed_metrics['hit1']}/{total} против "
            f"{structural_metrics['hit1']}/{total}, MRR "
            f"{_fmt(routed_metrics['mrr'])} против "
            f"{_fmt(structural_metrics['mrr'])}."
        )

    routed = {row["qid"]: row for row in rows if row["strategy"] == "routed"}
    structural = {row["qid"]: row for row in rows if row["strategy"] == "structural"}
    fact_order = [question["id"] for question, _set in questions if question.get("expected")]
    better = [qid for qid in fact_order if routed[qid]["fact_in_top5"] and not structural[qid]["fact_in_top5"]]
    worse = [qid for qid in fact_order if not routed[qid]["fact_in_top5"] and structural[qid]["fact_in_top5"]]
    same = [qid for qid in fact_order if routed[qid]["fact_in_top5"] == structural[qid]["fact_in_top5"]]
    rank_better = [
        qid
        for qid in fact_order
        if routed[qid]["fact_rank"]
        and structural[qid]["fact_rank"]
        and routed[qid]["fact_rank"] < structural[qid]["fact_rank"]
    ]
    rank_worse = [
        qid
        for qid in fact_order
        if routed[qid]["fact_rank"]
        and structural[qid]["fact_rank"]
        and routed[qid]["fact_rank"] > structural[qid]["fact_rank"]
    ]
    text_hits = sum(
        1
        for row in rows
        if row["strategy"] == "routed"
        for item in row["results"]
        if item.get("collection") == "text"
    )
    code_hits = sum(
        1
        for row in rows
        if row["strategy"] == "routed"
        for item in row["results"]
        if item.get("collection") == "code"
    )
    both_collections = sum(
        1
        for row in rows
        if row["strategy"] == "routed"
        and {item.get("collection") for item in row["results"]} == {"text", "code"}
    )
    aggregates = {
        strategy: _metrics(rows, strategy, fact_ids) for strategy in STRATEGIES
    }
    missed_facts = [qid for qid in fact_order if not routed[qid]["fact_in_top5"]]

    lines += [
        "",
        "## 4. Routed vs structural",
        "",
        f"- агрегат по 13 факт-вопросам: routed — recall@5 "
        f"{aggregates['routed']['recall']}/13, hit@1 "
        f"{aggregates['routed']['hit1']}/13, MRR "
        f"{_fmt(aggregates['routed']['mrr'])}; structural — recall@5 "
        f"{aggregates['structural']['recall']}/13, hit@1 "
        f"{aggregates['structural']['hit1']}/13, MRR "
        f"{_fmt(aggregates['structural']['mrr'])};",
        f"- `split_fact` на 13 факт-вопросах: routed — "
        f"{sum(1 for row in rows if row['strategy'] == 'routed' and row['split_fact'])}/13, "
        f"structural — "
        f"{sum(1 for row in rows if row['strategy'] == 'structural' and row['split_fact'])}/13;",
        f"- промахи routed по `fact_in_top5`: {', '.join(missed_facts) or '—'}; "
        "если `split_fact` не сработал, факт в коллекции есть целиком, но не "
        "поднялся в top-5 (промах ранга или отсутствия нужного чанка);",
        f"- попадание факта (`fact_in_top5`) на 13 факт-вопросах: routed лучше — "
        f"{len(better)} ({', '.join(better) or '—'}); хуже — {len(worse)} "
        f"({', '.join(worse) or '—'}); так же — {len(same)} ({', '.join(same) or '—'});",
        f"- ранг факта при попадании у обоих: routed выше — "
        f"{len(rank_better)} ({', '.join(rank_better) or '—'}); ниже — "
        f"{len(rank_worse)} ({', '.join(rank_worse) or '—'});",
        f"- вклад коллекций в top-5 routed: `text` — {text_hits} чанков, "
        f"`code` — {code_hits} чанков; вопросы с обеими коллекциями в top-5 — "
        f"{both_collections};",
        "- score между коллекциями не сравнивается: тексты чанков разные, "
        "распределение score сдвигается; вывод — по попаданию и рангу.",
    ]
    if len(better) > len(worse):
        verdict = (
            "на этом наборе routed чаще находит факт, чем structural "
            f"({len(better)} против {len(worse)} вопросов)"
        )
    elif len(worse) > len(better):
        verdict = (
            "на этом наборе routed реже находит факт, чем structural "
            f"({len(better)} против {len(worse)} вопросов)"
        )
    elif rank_better or rank_worse:
        verdict = (
            "по попаданию факта routed и structural идут вровень "
            f"({len(same)} из 13), по рангу routed выше на {len(rank_better)} "
            f"вопросах и ниже на {len(rank_worse)}"
        )
    else:
        verdict = "на этом наборе routed и structural не различаются"
    lines.append(f"- вывод: {verdict} (оговорка — 13 факт-вопросов, 2–3 на тип).")

    lines += [
        "",
        "## 5. Размер контекста",
        "",
        "| стратегия | средний top-5, символов | медиана чанка | p90 | max | "
        "доля чанков < 200 | дубли: вопросов / пар | соседи: вопросов / пар |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for strategy in STRATEGIES:
        item = _context_stats(rows, strategy, fact_ids, chunk_map)
        lines.append(
            f"| {strategy} | {item['avg_top5_chars']:.0f} | {item['median']:.0f} | "
            f"{item['p90']} | {item['max']} | {item['share_lt200']:.0%} | "
            f"{item['duplicate_questions']}/{item['questions']} / "
            f"{item['duplicate_pairs']} | {item['neighbor_questions']}/{item['questions']} / "
            f"{item['neighbor_pairs']} |"
        )

    lines += [
        "",
        "## 6. Ограничения",
        "",
        "- 13 факт-вопросов и 2 контроля, 2–3 вопроса на тип; вывод только "
        "«на этом наборе», не переносится на корпус.",
        "- Сравниваются ровно две стратегии: routed (два индекса и слияние) и "
        "structural (baseline дня 21). Вклад text/code виден в `per_index` "
        "журнала, отдельных строк по коллекциям нет.",
        "- Только поиск: LLM не вызывается, ответов, `usage` и цитат в журнале нет.",
        "- `split_fact` — свойство нарезки (по чанкам коллекции), а не выдачи; "
        "`fact_in_top5` и `fact_rank` считаются по выдаче.",
        "- `false_accept` — только для контролей q09/q10 и только при "
        "`top1 >= 0.30`.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Прогон
# ---------------------------------------------------------------------------


async def retrieval(
    run_id: str,
    *,
    journal_dir: Path | None = None,
    report_path: Path | None = None,
    routed_fn: SearchFn | None = None,
    structural_fn: SearchFn | None = None,
    split_texts: dict[str, list[str]] | None = None,
    chunk_map: dict[str, dict[str, Any]] | None = None,
    questions: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None,
    manifest: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """30 строк журнала и отчёт; параметры и вопросы фиксированы до прогона."""
    run = _run_id(run_id)
    target_dir = Path(journal_dir) if journal_dir is not None else RUN_DIR
    journal_path = target_dir / f"{run}.jsonl"
    if journal_path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {journal_path}")

    if questions is None:
        main, boundary = load_all_questions()
    else:
        main, boundary = questions
    pairs: list[tuple[dict[str, Any], str]] = [
        (question, "main") for question in main
    ] + [(question, "boundary") for question in boundary]
    if len(pairs) != 15:
        raise SystemExit(f"вопросов {len(pairs)}, нужно 15")

    if manifest is None:
        payload = _read_json(MANIFEST_PATH)
        if not isinstance(payload, dict) or not payload.get("collections"):
            raise SystemExit(
                f"нет манифеста routed-индекса: {MANIFEST_PATH}; сначала "
                "python -m app.day22_routing_index build"
            )
        manifest = payload
    threshold = float(manifest.get("threshold") or DEFAULT_THRESHOLD)
    k = int(manifest.get("k") or DEFAULT_K)

    routed_search = routed_fn or search_routed
    structural_search = structural_fn or search_documents
    if split_texts is None:
        split_texts = index_split_texts()
    if chunk_map is None:
        chunk_map = index_chunk_map()

    rows: list[dict[str, Any]] = []
    for question, set_name in pairs:
        for strategy in STRATEGIES:
            if strategy == "routed":
                search = await routed_search(
                    question["question"], k=k, threshold=threshold
                )
            else:
                search = await structural_search(
                    question["question"], k=k, strategy="structural"
                )
            if not search.get("ok"):
                raise SystemExit(
                    f"поиск остановлен на {question['id']}/{strategy}: "
                    f"{search.get('error_kind')} — {search.get('error')}"
                )
            rows.append(
                build_retrieval_row(
                    run,
                    question,
                    set_name,
                    strategy,
                    search,
                    manifest,
                    split=split_fact(
                        list(question.get("expected") or []),
                        split_texts[strategy],
                    ),
                )
            )
    if len(rows) != 30:
        raise SystemExit(f"строк журнала {len(rows)}, нужно 30")

    report = _build_report(run, rows, pairs, manifest, threshold, k, chunk_map)
    _write_jsonl(journal_path, [_journal_row(row) for row in rows])
    destination = Path(report_path) if report_path is not None else REPORT_PATH
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(report, encoding="utf-8")

    print(f"Routed-сравнение: {journal_path} ({len(rows)} строк)")
    print(f"Отчёт: {destination}")
    for strategy in STRATEGIES:
        item = _metrics(rows, strategy, {q["id"] for q in main + boundary if q.get("expected")})
        print(
            f"{strategy}: recall@5 {item['recall']}/{item['facts']}, "
            f"hit@1 {item['hit1']}/{item['facts']}, MRR {item['mrr']:.3f}, "
            f"пустых {item['empty']}, false_accept {item['false_accept']}"
        )
    return rows


def run_retrieval(run_id: str) -> list[dict[str, Any]]:
    return asyncio.run(retrieval(run_id))


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(prog="python -m app.day22_routing_eval")
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser(
        "retrieval", help="15 вопросов × 2 стратегии, только поиск"
    )
    command.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    if args.command != "retrieval":
        parser.error(f"неизвестная команда: {args.command}")
    run_retrieval(args.run_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
