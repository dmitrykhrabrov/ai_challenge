"""День 22: прогон E1 (две моды) и E2 (три стратегии только по поиску).

Запуск::

    python -m app.day22_rag_eval run --run-id day22-run1
    python -m app.day22_rag_eval retrieval --run-id day22-e2

E1 пишет ``data/day22/run/<run_id>.jsonl`` (20 строк) и раздел E1 в
``learn/day-22/rag-eval.md``. E2 пишет ``<run_id>-retrieval.jsonl`` (30 строк)
и раздел E2. До утверждения набора в ``learn/day-22/eval-questions.md``
команды не запускаются.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import config
from app.day21_search import search_documents
from app.rag import (
    RAG_K,
    RAG_STRATEGY,
    TEMPERATURE,
    ask_rag,
    manifest_info,
)

ROOT = Path(__file__).resolve().parent.parent
EVAL_PATH = ROOT / "learn" / "day-22" / "eval-questions.md"
RUN_DIR = ROOT / "data" / "day22" / "run"
REPORT_PATH = ROOT / "learn" / "day-22" / "rag-eval.md"
MODES = ("rag", "no_rag")
STRATEGIES = ("structural", "fixed", "ast_java")
FACT_TYPES = {"java", "docs", "bpmn", "paraphrase", "needle", "comparison"}
CONTROL_TYPES = {"control", "control_lex"}
REQUIRED_COUNTS = {
    "java": 2,
    "docs": 2,
    "bpmn": 1,
    "paraphrase": 1,
    "needle": 1,
    "comparison": 1,
    "control": 1,
    "control_lex": 1,
}
SAFE_RUN_ID = re.compile(r"[^a-zA-Z0-9._-]+")


def _clean(value: str) -> str:
    return value.strip().strip("`").strip()


def _split(value: str) -> list[str]:
    parts = [_clean(item) for item in value.split(";")]
    return [item for item in parts if item and item not in {"—", "-", "–"}]


def parse_questions(text: str) -> tuple[list[dict[str, Any]], bool]:
    """Разобрать markdown-таблицу вопросов и флаг утверждения."""
    approved = False
    match = re.search(r"^утверждено:\s*(\S+)", text, re.MULTILINE | re.IGNORECASE)
    if match:
        approved = match.group(1).strip().lower() in {"да", "yes", "true", "1"}

    questions: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [_clean(cell) for cell in stripped.strip("|").split("|")]
        if len(cells) < 7:
            continue
        qid = cells[0]
        if not re.fullmatch(r"q\d{2}", qid):
            continue
        questions.append(
            {
                "id": qid,
                "question": cells[1],
                "type": cells[2],
                "expected": _split(cells[3]),
                "sources": _split(cells[4]),
                "section": _clean(cells[5]),
                "comment": cells[6],
            }
        )
    return questions, approved


def load_questions(path: Path = EVAL_PATH) -> tuple[list[dict[str, Any]], bool]:
    if not path.is_file():
        raise SystemExit(f"нет файла вопросов: {path}")
    return parse_questions(path.read_text(encoding="utf-8"))


def validate_questions(questions: list[dict[str, Any]]) -> None:
    if len(questions) != 10:
        raise SystemExit(f"в наборе {len(questions)} вопросов, нужно ровно 10")
    counts: dict[str, int] = {}
    for item in questions:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    if counts != REQUIRED_COUNTS:
        raise SystemExit(f"состав набора не по ТЗ: {counts}, нужно {REQUIRED_COUNTS}")


def fact_present(
    results: list[dict[str, Any]],
    expected: list[str],
    *,
    any_of: bool = False,
) -> bool:
    """Ожидаемые строки как подстроки объединённых текстов выдачи."""
    if not expected:
        return False
    text = "\n".join(str(item.get("text") or "") for item in results)
    if any_of:
        return any(line in text for line in expected)
    return all(line in text for line in expected)


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _run_id(value: str) -> str:
    cleaned = SAFE_RUN_ID.sub("_", (value or "").strip())
    if not cleaned:
        raise SystemExit("пустой run-id")
    return cleaned


def _questions_or_exit() -> list[dict[str, Any]]:
    questions, approved = load_questions()
    validate_questions(questions)
    if not approved:
        raise SystemExit(
            "набор вопросов не утверждён: в learn/day-22/eval-questions.md "
            "стоит «утверждено: нет». Нужен блок «Решение:» в чате."
        )
    return questions


def _base_row(run_id: str, question: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "ts": _timestamp(),
        "qid": question["id"],
        "type": question["type"],
        "model": None,
        "temperature": TEMPERATURE,
        "strategy": RAG_STRATEGY,
        "k": RAG_K,
        "threshold": info["threshold"],
        "corpus_hash": info["corpus_hash"],
        "built_at": info["built_at"],
        "embedder": info["embedder"],
        "decision": None,
        "error_kind": None,
        "retrieval_state": None,
        "top1": None,
        "top2": None,
        "margin": None,
        "results": [],
        "shadow": [],
        "fact_in_top5": False,
        "fact_in_shadow": False,
        "false_accept": False,
        "answer": "",
        "citations": [],
        "citations_valid": False,
        "latency_ms": 0,
        "usage": None,
    }


def _results_for_journal(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        rows.append(
            {
                "rank": item.get("rank"),
                "chunk_id": item.get("chunk_id"),
                "score": item.get("score"),
                "source": item.get("source"),
                "section": item.get("section"),
                "chars": item.get("chars", len(str(item.get("text") or ""))),
            }
        )
    return rows


def e1_row(
    run_id: str,
    question: dict[str, Any],
    mode: str,
    result: dict[str, Any],
    info: dict[str, Any],
) -> dict[str, Any]:
    row = _base_row(run_id, question, info)
    row["mode"] = mode
    row["model"] = result.get("model") or config.DEEPSEEK_MODEL
    row["decision"] = result.get("decision")
    retrieval = result.get("retrieval") or {}
    results = list(retrieval.get("results") or [])
    shadow = list(result.get("shadow") or [])
    row["strategy"] = retrieval.get("strategy") or RAG_STRATEGY
    row["k"] = retrieval.get("k") or RAG_K
    row["threshold"] = retrieval.get("threshold", info["threshold"])
    row["error_kind"] = retrieval.get("error_kind")
    row["retrieval_state"] = retrieval.get("state")
    row["top1"] = retrieval.get("top1")
    row["top2"] = retrieval.get("top2")
    row["margin"] = retrieval.get("margin")
    row["results"] = _results_for_journal(results)
    row["shadow"] = [
        {"rank": item.get("rank"), "chunk_id": item.get("chunk_id"), "score": item.get("score")}
        for item in shadow
    ]
    row["fact_in_top5"] = fact_present(results, question["expected"])
    row["fact_in_shadow"] = fact_present(shadow, question["expected"])
    shadow_top1 = float(shadow[0]["score"]) if shadow else None
    row["false_accept"] = bool(
        question["type"] in CONTROL_TYPES
        and shadow_top1 is not None
        and shadow_top1 >= float(info["threshold"])
    )
    row["answer"] = result.get("answer") or ""
    row["citations"] = list(result.get("citations") or [])
    row["citations_valid"] = bool(result.get("citations_valid"))
    row["latency_ms"] = int(result.get("latency_ms") or 0)
    row["usage"] = result.get("usage")
    return row


def e2_row(
    run_id: str,
    question: dict[str, Any],
    strategy: str,
    search: dict[str, Any],
    info: dict[str, Any],
) -> dict[str, Any]:
    results = list(search.get("results") or [])
    ranked: list[dict[str, Any]] = []
    for rank, item in enumerate(results, start=1):
        ranked.append(
            {
                "rank": rank,
                "chunk_id": item.get("chunk_id"),
                "score": item.get("score"),
                "source": item.get("source"),
                "section": item.get("section"),
                "text": item.get("text"),
            }
        )
    java_in_top5 = sum(
        1
        for item in ranked
        if item.get("source", "").endswith(".java")
    )
    return {
        "run_id": run_id,
        "ts": _timestamp(),
        "qid": question["id"],
        "type": question["type"],
        "strategy": strategy,
        "k": RAG_K,
        "threshold": float(search.get("threshold") or info["threshold"]),
        "corpus_hash": info["corpus_hash"],
        "built_at": info["built_at"],
        "embedder": info["embedder"],
        "results": [
            {
                "rank": item["rank"],
                "chunk_id": item["chunk_id"],
                "score": item["score"],
                "source": item["source"],
                "section": item["section"],
                "text": item["text"],
            }
            for item in ranked
        ],
        "top1": ranked[0]["score"] if ranked else None,
        "fact_in_top5": fact_present(ranked, question["expected"]),
        "java_in_top5": java_in_top5,
        "empty": not ranked,
    }


def _strip_e2(row: dict[str, Any]) -> dict[str, Any]:
    """Строка журнала E2: без текстов чанков, ожиданий и служебных полей."""
    clean = {key: value for key, value in row.items() if not key.startswith("_")}
    clean["results"] = [
        {key: value for key, value in item.items() if key != "text"}
        for item in row.get("results") or []
    ]
    return clean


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


def _top5(results: list[dict[str, Any]]) -> str:
    if not results:
        return "—"
    bits = []
    for item in results:
        chunk_id = str(item.get("chunk_id") or "")
        bits.append(f"{chunk_id[:8]}:{item.get('rank')}:{_fmt(item.get('score'))}")
    return "<br>".join(bits)


def _e1_section(rows: list[dict[str, Any]], questions: list[dict[str, Any]], run_id: str) -> str:
    lines = [
        f"## E1. Прогон `{run_id}`",
        "",
        "20 строк: 10 вопросов × 2 моды. Параметры: `structural`, k=5, "
        "порог из манифеста, `deepseek-flash`, temperature 0.2. "
        "Человеческие вердикты (`ответ верный`, `подкреплён`, `класс`, "
        "`подвид`, `комментарий`) заполняются после разбора ответов; "
        "остальные колонки берутся из журнала.",
        "",
        "| № | Вопрос | Тип | Ожидание | Документ | Мода | decision | top1 | top2 | margin | top-5 (chunk_id:rank:score) | факт в top-5 | факт в shadow | ложное принятие | ответ верный | подкреплён | ссылки верны | класс | подвид | комментарий |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    by_qid = {item["id"]: item for item in questions}
    for row in rows:
        question = by_qid.get(row["qid"], {})
        expected = "; ".join(question.get("expected") or []) or "—"
        sources = "; ".join(question.get("sources") or []) or "—"
        lines.append(
            "| {qid} | {question} | {type} | {expected} | {source} | {mode} | "
            "{decision} | {top1} | {top2} | {margin} | {top5} | {fact5} | "
            "{factshadow} | {false_accept} | — | — | {cited} | — | — | — |".format(
                qid=row["qid"],
                question=question.get("question", ""),
                type=row["type"],
                expected=expected,
                source=sources,
                mode=row["mode"],
                decision=row["decision"],
                top1=_fmt(row["top1"]),
                top2=_fmt(row["top2"]),
                margin=_fmt(row["margin"]),
                top5=_top5(row["results"]),
                fact5="да" if row["fact_in_top5"] else "нет",
                factshadow="да" if row["fact_in_shadow"] else "нет",
                false_accept="да" if row["false_accept"] else "нет",
                cited="да" if row["citations_valid"] else "нет",
            )
        )

    fact_rows = [row for row in rows if row["type"] in FACT_TYPES]
    recall_rows = [
        row
        for row in fact_rows
        if row["mode"] == "rag" and row["decision"] != "unavailable"
    ]
    recall = sum(1 for row in recall_rows if row["fact_in_top5"])
    uncertain = sum(1 for row in rows if row["decision"] == "uncertain")
    unavailable = sum(1 for row in rows if row["decision"] == "unavailable")
    false_accepts = sum(1 for row in rows if row["false_accept"] and row["mode"] == "rag")
    lines.extend(
        [
            "",
            "### Счётчики",
            "",
            f"- строк журнала: {len(rows)} (нужно 20);",
            f"- `recall@5` по вопросам с фактом: {recall}/{len(recall_rows)};",
            f"- `uncertain` (эксперимент, в заголовочные числа не входит): {uncertain};",
            f"- `unavailable`: {unavailable};",
            f"- `false_accept`: {false_accepts};",
            "- верно и подкреплено: — (заполняется вручную);",
            "- верных с RAG: —; из них подкреплено: —; верных без RAG: —;",
            "- промахов поиска: —; промахов генерации: —; верно без опоры: —.",
            "",
            "### Четыре клетки «нашли × верно»",
            "",
            "| | ответ верный | ответ неверный |",
            "|---|---|---|",
            "| факт в top-5 | — | — |",
            "| факта в top-5 нет | — | — |",
            "",
            "Сумма клеток — 10, заполняется вручную после разбора. Строка "
            "`uncertain` показывается отдельно и в заголовочные числа не входит.",
        ]
    )
    return "\n".join(lines)


def _strategy_metrics(rows: list[dict[str, Any]], questions: list[dict[str, Any]]) -> dict[str, Any]:
    fact_ids = {item["id"] for item in questions if item["expected"]}
    by_strategy: dict[str, list[dict[str, Any]]] = {name: [] for name in STRATEGIES}
    for row in rows:
        by_strategy[row["strategy"]].append(row)
    metrics: dict[str, Any] = {}
    for strategy, items in by_strategy.items():
        eligible = [row for row in items if row["qid"] in fact_ids]
        recall = sum(1 for row in eligible if row["fact_in_top5"])
        hit1 = sum(1 for row in eligible if row["fact_in_top5"] and _rank_of_fact(row) == 1)
        ranks = [rank for row in eligible if (rank := _rank_of_fact(row)) is not None]
        mrr = sum(1.0 / rank for rank in ranks) / len(eligible) if eligible else 0.0
        metrics[strategy] = {
            "recall": recall,
            "total": len(eligible),
            "hit1": hit1,
            "mrr": mrr,
            "median": statistics.median(ranks) if ranks else None,
            "empty": sum(1 for row in items if row["empty"]),
            "java": sum(int(row.get("java_in_top5") or 0) for row in items),
        }
    return metrics


def _rank_of_fact(row: dict[str, Any]) -> int | None:
    """Ранг первого чанка, в котором встречается хоть одна ожидаемая строка."""
    expected = row.get("_expected") or []
    if not expected:
        return None
    for item in row.get("results") or []:
        if any(line in str(item.get("text") or "") for line in expected):
            return int(item.get("rank") or 0) or None
    return None


def _e2_section(rows: list[dict[str, Any]], questions: list[dict[str, Any]], run_id: str) -> str:
    by_qid = {item["id"]: item for item in questions}
    for row in rows:
        row["_expected"] = by_qid.get(row["qid"], {}).get("expected") or []
    metrics = _strategy_metrics(rows, questions)
    lines = [
        f"## E2. Прогон `{run_id}` (только поиск)",
        "",
        "30 строк: 10 вопросов × 3 стратегии. k=5, порог 0.30, тот же "
        "эмбеддер; LLM не вызывается, ответов и `usage` в строках нет. "
        "`ast_java` не фильтруется по типу вопроса: Java-чанки в выдаче "
        "на docs/BPMN-вопросы видны в `java_in_top5`.",
        "",
        "| Стратегия | recall@5 | hit@1 | MRR | медиана ранга | пустых выдач | docs/BPMN-вопросы: ожидаемый чанк найден | Java-чанки в выдаче | примечание |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for strategy in STRATEGIES:
        item = metrics[strategy]
        found = sum(
            1
            for row in rows
            if row["strategy"] == strategy
            and row["qid"] in by_qid
            and by_qid[row["qid"]]["type"] in {"docs", "bpmn"}
            and row["fact_in_top5"]
        )
        lines.append(
            "| {strategy} | {recall}/{total} | {hit1}/{total} | {mrr} | {median} | "
            "{empty} | {found} | {java} | — |".format(
                strategy=strategy,
                recall=item["recall"],
                total=item["total"],
                hit1=item["hit1"],
                mrr=_fmt(item["mrr"]),
                median=_fmt(item["median"], 1),
                empty=item["empty"],
                found=found,
                java=item["java"],
            )
        )
    lines.extend(
        [
            "",
            "Оговорка: 3–4 вопроса на тип, вывод только «на этом наборе». "
            "Числа E2 не подмешаны в счётчики E1; «умная черепица» в E2 не участвует.",
        ]
    )
    return "\n".join(lines)


E1_PLACEHOLDER = "## E1. Прогон E1\n\nне запускался."
E2_PLACEHOLDER = "## E2. Прогон E2 (только поиск)\n\nне запускался."


def _write_e1_report(section: str) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tail = E2_PLACEHOLDER
    if REPORT_PATH.is_file():
        text = REPORT_PATH.read_text(encoding="utf-8")
        index = text.find("## E2")
        if index >= 0:
            tail = text[index:].strip()
    REPORT_PATH.write_text(
        "# День 22. Разбор прогона\n\n" + section.strip() + "\n\n" + tail + "\n",
        encoding="utf-8",
    )


def _write_e2_report(section: str) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if REPORT_PATH.is_file():
        text = REPORT_PATH.read_text(encoding="utf-8")
        index = text.find("## E2")
        head = text[:index].rstrip() if index >= 0 else text.rstrip()
        if "## E1" not in head:
            head = head + "\n\n" + E1_PLACEHOLDER
    else:
        head = "# День 22. Разбор прогона\n\n" + E1_PLACEHOLDER
    REPORT_PATH.write_text(head + "\n\n" + section.strip() + "\n", encoding="utf-8")


async def run_e1(run_id: str) -> list[dict[str, Any]]:
    questions = _questions_or_exit()
    info = manifest_info()
    rows: list[dict[str, Any]] = []
    for question in questions:
        for mode in MODES:
            result = await ask_rag(
                question["question"],
                mode,
                with_shadow=(mode == "rag"),
                include_text=True,
            )
            rows.append(e1_row(run_id, question, mode, result, info))
    path = RUN_DIR / f"{run_id}.jsonl"
    _write_jsonl(path, rows)
    _write_e1_report(_e1_section(rows, questions, run_id))
    print(f"E1: {path} ({len(rows)} строк)")
    fact_rows = [
        row
        for row in rows
        if row["type"] in FACT_TYPES
        and row["mode"] == "rag"
        and row["decision"] != "unavailable"
    ]
    recall = sum(1 for row in fact_rows if row["fact_in_top5"])
    uncertain = sum(1 for row in rows if row["decision"] == "uncertain")
    unavailable = sum(1 for row in rows if row["decision"] == "unavailable")
    print(
        f"E1: recall@5 {recall}/{len(fact_rows)}, uncertain {uncertain}, "
        f"unavailable {unavailable}, false_accept "
        f"{sum(1 for row in rows if row['false_accept'])}"
    )
    return rows


async def run_e2(run_id: str) -> list[dict[str, Any]]:
    questions = _questions_or_exit()
    info = manifest_info()
    rows: list[dict[str, Any]] = []
    for question in questions:
        for strategy in STRATEGIES:
            search = await search_documents(question["question"], k=RAG_K, strategy=strategy)
            if not search.get("ok"):
                raise SystemExit(
                    f"E2 остановлен на {question['id']}/{strategy}: "
                    f"{search.get('error_kind')} — {search.get('error')}"
                )
            rows.append(e2_row(run_id, question, strategy, search, info))
    path = RUN_DIR / f"{run_id}-retrieval.jsonl"
    _write_jsonl(path, [_strip_e2(row) for row in rows])
    _write_e2_report(_e2_section(rows, questions, run_id))
    print(f"E2: {path} ({len(rows)} строк)")
    metrics = _strategy_metrics(rows, questions)
    for strategy in STRATEGIES:
        item = metrics[strategy]
        print(
            f"E2 {strategy}: recall@5 {item['recall']}/{item['total']}, "
            f"hit@1 {item['hit1']}/{item['total']}, MRR {item['mrr']:.3f}, "
            f"empty {item['empty']}, java_in_top5 {item['java']}"
        )
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.day22_rag_eval")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("run", "E1: 10 вопросов × 2 моды"),
        ("retrieval", "E2: 10 вопросов × 3 стратегии, только поиск"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument("--run-id", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    run_id = _run_id(args.run_id)
    if args.command == "run":
        asyncio.run(run_e1(run_id))
    else:
        asyncio.run(run_e2(run_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
