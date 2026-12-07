"""День 25: прогон raw/restored, журнал и отчёт.

Команды::

    python -m app.day25_eval run --run-id d25-1
    python -m app.day25_eval report --run-id d25-1

``run`` проходит два сценария чатом (restored-путь), на каждом неполном
вопросе снимает историю/доску до ответа restored и отдельно считает
raw-плечо тем же ``ask_rag``. Журнал — 20 строк (2 × 5 × 2), goal-файл —
2 записи. ``report`` пересчитывает таблицы и ``hit@5`` только из файлов,
без LLM.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app import day25_chat, session_store
from app.day25_chat import RESTORE_PROMPT_VERSION
from app.deepseek_client import chat_completion_messages
from app.rag import RAG_K, RAG_STRATEGY, TEMPERATURE, ask_rag, manifest_info

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS_PATH = ROOT / "learn" / "day-25" / "eval-scenarios.json"
QUESTIONS_PATH = ROOT / "learn" / "day-25" / "eval-questions.jsonl"
RUN_DIR = ROOT / "data" / "day25" / "run"
REPORT_PATH = ROOT / "learn" / "day-25" / "rag-eval.md"

EXPECTED_SCENARIOS = 2
EXPECTED_TURNS = 7
EXPECTED_INCOMPLETE = 5
EXPECTED_QUESTIONS = 10
EXPECTED_ROWS = EXPECTED_SCENARIOS * EXPECTED_INCOMPLETE * 2
ANSWER_FOR_GATE = {"answer", "uncertain"}
REFUSAL_DECISIONS = {"not_found", "unavailable"}
SAFE_RUN_ID = re.compile(r"[^a-zA-Z0-9._-]+")
WORD_RE = re.compile(r"\w+", re.UNICODE)

LlmCallable = Callable[..., Any]
SearchCallable = Callable[..., Any]


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _configure_stdout() -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if not callable(reconfigure):
        return
    try:
        reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


def safe_run_id(value: str) -> str:
    cleaned = SAFE_RUN_ID.sub("_", (value or "").strip())
    if not cleaned:
        raise SystemExit("пустой run-id")
    return cleaned


# ---------------------------------------------------------------------------
# Данные
# ---------------------------------------------------------------------------


def load_scenarios(path: Path | str | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else SCENARIOS_PATH
    if not target.is_file():
        raise SystemExit(f"нет файла сценариев: {target}")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"битый JSON сценариев: {target}: {exc}") from exc
    scenarios = payload.get("scenarios") if isinstance(payload, dict) else payload
    if not isinstance(scenarios, list):
        raise SystemExit(f"в файле сценариев нет списка scenarios: {target}")
    return [dict(item) for item in scenarios if isinstance(item, dict)]


def load_questions(path: Path | str | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else QUESTIONS_PATH
    if not target.is_file():
        raise SystemExit(f"нет файла вопросов: {target}")
    rows: list[dict[str, Any]] = []
    try:
        for line in target.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"битый JSONL вопросов: {target}: {exc}") from exc
    return rows


def question_map(questions: list[dict[str, Any]]) -> dict[tuple[str, int], dict[str, Any]]:
    return {
        (str(item.get("scenario") or ""), int(item.get("turn_no") or 0)): item
        for item in questions
    }


def validate_scenarios(scenarios: list[dict[str, Any]]) -> None:
    if len(scenarios) != EXPECTED_SCENARIOS:
        raise SystemExit(f"сценариев {len(scenarios)}, нужно {EXPECTED_SCENARIOS}")
    names = [str(item.get("scenario") or "") for item in scenarios]
    if names != ["A", "B"]:
        raise SystemExit(f"сценарии должны быть A и B: {names}")
    for item in scenarios:
        name = item["scenario"]
        turns = item.get("turns")
        if not isinstance(turns, list) or len(turns) != EXPECTED_TURNS:
            raise SystemExit(f"{name}: нужно {EXPECTED_TURNS} реплик пользователя")
        if any(not str(turn).strip() for turn in turns):
            raise SystemExit(f"{name}: пустая реплика")
        incomplete = item.get("incomplete_turns")
        if not isinstance(incomplete, list) or len(incomplete) != EXPECTED_INCOMPLETE:
            raise SystemExit(f"{name}: нужно {EXPECTED_INCOMPLETE} неполных ходов")
        if len(set(incomplete)) != len(incomplete):
            raise SystemExit(f"{name}: повтор неполного хода")
        for value in incomplete:
            if not isinstance(value, int) or not 1 <= value <= EXPECTED_TURNS:
                raise SystemExit(f"{name}: неполный ход вне 1..{EXPECTED_TURNS}: {value}")
        if not str(item.get("goal") or "").strip():
            raise SystemExit(f"{name}: пустая цель")
        if not str(item.get("control") or "").strip():
            raise SystemExit(f"{name}: пустой контрольный вопрос")


def validate_questions(
    questions: list[dict[str, Any]],
    scenarios: list[dict[str, Any]],
) -> None:
    if len(questions) != EXPECTED_QUESTIONS:
        raise SystemExit(f"вопросов {len(questions)}, нужно {EXPECTED_QUESTIONS}")
    qids = [str(item.get("qid") or "") for item in questions]
    if any(not qid for qid in qids):
        raise SystemExit("пустой qid")
    if len(set(qids)) != len(qids):
        raise SystemExit("повтор qid")
    by_name = {str(item["scenario"]): item for item in scenarios}
    for item in questions:
        qid = str(item.get("qid") or "")
        scenario = str(item.get("scenario") or "")
        if scenario not in by_name:
            raise SystemExit(f"{qid}: неизвестный сценарий {scenario}")
        turn_no = item.get("turn_no")
        if not isinstance(turn_no, int):
            raise SystemExit(f"{qid}: turn_no должен быть целым")
        incomplete_turns = list(by_name[scenario].get("incomplete_turns") or [])
        if turn_no not in incomplete_turns:
            raise SystemExit(f"{qid}: ход {turn_no} не отмечен неполным")
        turns = list(by_name[scenario]["turns"])
        if str(item.get("question") or "") != str(turns[turn_no - 1]):
            raise SystemExit(f"{qid}: вопрос не совпадает с репликой сценария")
        gold = item.get("gold_chunk_ids")
        if not isinstance(gold, list) or not gold or any(not str(x).strip() for x in gold):
            raise SystemExit(f"{qid}: пустой gold_chunk_ids")
        if not isinstance(item.get("expected_facts"), list):
            raise SystemExit(f"{qid}: expected_facts должен быть списком")
    for scenario in scenarios:
        name = str(scenario["scenario"])
        incomplete = set(scenario["incomplete_turns"])
        covered = {
            int(item["turn_no"])
            for item in questions
            if str(item.get("scenario")) == name
        }
        if covered != incomplete:
            raise SystemExit(f"{name}: вопросы покрывают {sorted(covered)}, нужно {sorted(incomplete)}")


# ---------------------------------------------------------------------------
# Метрики
# ---------------------------------------------------------------------------


def hit_metrics(
    gold_chunk_ids: list[str],
    results: list[dict[str, Any]],
    *,
    k: int = RAG_K,
) -> tuple[int, int, float]:
    """(hit@5, hit@1, MRR) по первым ``k`` результатам; gold — любой из списка."""
    gold = {str(item) for item in gold_chunk_ids}
    top = [str(item.get("chunk_id") or "") for item in list(results)[:k]]
    ranks = [index + 1 for index, chunk_id in enumerate(top) if chunk_id in gold]
    if not ranks:
        return 0, 0, 0.0
    first = ranks[0]
    return 1, int(first == 1), round(1.0 / first, 6)


def _retrieval_of(result: dict[str, Any] | None) -> dict[str, Any]:
    value = (result or {}).get("retrieval")
    return value if isinstance(value, dict) else {}


def build_row(
    run_id: str,
    scenario: str,
    question: dict[str, Any],
    arm: str,
    result: dict[str, Any],
    *,
    restored_question: str,
    ambiguous: bool,
    used_turns: list[int],
    restoration_status: str,
    candidates: list[str] | None = None,
    variant: str = RAG_STRATEGY,
    k: int = RAG_K,
    threshold: float | None = None,
    ts: str | None = None,
) -> dict[str, Any]:
    retrieval = _retrieval_of(result)
    results = list(retrieval.get("results") or [])
    decision = str(result.get("decision") or "")
    sources = [dict(item) for item in (result.get("sources") or [])]
    refusal_reason = result.get("refusal_reason")
    if decision == "uncertain":
        sources = []
        refusal_reason = "unconfirmed"
    elif decision == "unavailable" and not refusal_reason:
        refusal_reason = "unavailable"
    hit5, hit1, mrr = hit_metrics(
        [str(item) for item in question.get("gold_chunk_ids") or []],
        results,
        k=int(retrieval.get("k") or k),
    )
    return {
        "run_id": run_id,
        "ts": ts or _timestamp(),
        "scenario": scenario,
        "qid": question.get("qid"),
        "turn_no": question.get("turn_no"),
        "arm": arm,
        "raw_question": question.get("question"),
        "restored_question": restored_question,
        "ambiguous": bool(ambiguous),
        "candidates": list(candidates if candidates is not None else result.get("candidates") or []),
        "used_turns": [int(item) for item in used_turns],
        "restoration_status": restoration_status,
        "gold_chunk_ids": [str(item) for item in question.get("gold_chunk_ids") or []],
        "hit5": hit5,
        "hit1": hit1,
        "mrr": mrr,
        "decision": decision,
        "top1": retrieval.get("top1"),
        "gate": {
            "passed": decision in ANSWER_FOR_GATE,
            "reason": refusal_reason,
        },
        "sources": sources,
        "answer": str(result.get("answer") or ""),
        "latency_ms": int(result.get("latency_ms") or 0),
        "usage": result.get("usage"),
        "model": result.get("model"),
        "variant": variant,
        "k": int(retrieval.get("k") or k),
        "threshold": (
            retrieval.get("threshold") if retrieval.get("threshold") is not None else threshold
        ),
        "prompt_version": RESTORE_PROMPT_VERSION,
    }


# ---------------------------------------------------------------------------
# Прогон
# ---------------------------------------------------------------------------


def _write_lines_new(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit(f"файл уже существует, нужен новый run-id: {path}")
    with path.open("x", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_goal_new(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit(f"goal-файл уже существует, нужен новый run-id: {path}")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _goal_passed(board_lines: list[str], expected_goal: str, control: dict[str, Any]) -> bool:
    board_goal = ""
    for line in board_lines:
        key, _, value = line.partition(":")
        if key.strip().casefold() == "цель":
            board_goal = value.strip()
            break
    if not board_goal:
        return False
    if str(control.get("turn_kind") or "") != "memory":
        return False
    answer = str(control.get("answer") or "")
    if board_goal and board_goal.casefold() in answer.casefold():
        return True
    # Мягкая проверка пересказа: хотя бы половина значимых слов цели.
    words = [word for word in WORD_RE.findall(expected_goal.casefold()) if len(word) >= 4]
    if not words:
        return False
    covered = sum(1 for word in set(words) if word in answer.casefold())
    return covered >= max(1, len(set(words)) // 2)


def build_goal_record(
    scenario: dict[str, Any],
    session_id: str,
    board_lines: list[str],
    control: dict[str, Any],
) -> dict[str, Any]:
    expected = str(scenario.get("goal") or "")
    return {
        "scenario": scenario.get("scenario"),
        "session_id": session_id,
        "goal_expected": expected,
        "goal_board": list(board_lines),
        "control_question": scenario.get("control"),
        "control_answer": str(control.get("answer") or ""),
        "control_sources": list(control.get("sources") or []),
        "control_turn_kind": str(control.get("turn_kind") or ""),
        "passed": _goal_passed(board_lines, expected, control),
    }


async def run_eval(
    run_id: str,
    *,
    run_dir: Path | str | None = None,
    scenarios_path: Path | str | None = None,
    questions_path: Path | str | None = None,
    goal_path: Path | str | None = None,
    llm_call: LlmCallable | None = None,
    search_fn: SearchCallable | None = None,
    base_dir: Path | str | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """20 строк журнала и 2 записи goal; повторный run_id — ошибка."""
    _configure_stdout()
    run_id = safe_run_id(run_id)
    target_dir = Path(run_dir) if run_dir is not None else RUN_DIR
    journal_path = target_dir / f"{run_id}.jsonl"
    if journal_path.exists():
        raise SystemExit(f"журнал уже существует, нужен новый run-id: {journal_path}")
    goal_file = Path(goal_path) if goal_path is not None else target_dir / f"{run_id}-goal.json"
    if goal_file.exists():
        raise SystemExit(f"goal-файл уже существует, нужен новый run-id: {goal_file}")

    scenarios = load_scenarios(scenarios_path)
    validate_scenarios(scenarios)
    questions = load_questions(questions_path)
    validate_questions(questions, scenarios)
    by_turn = question_map(questions)
    info = manifest_info()
    base = Path(base_dir) if base_dir is not None else None
    llm = llm_call or chat_completion_messages

    rows: list[dict[str, Any]] = []
    goal_records: list[dict[str, Any]] = []
    for scenario in scenarios:
        name = str(scenario["scenario"])
        sid = day25_chat.ensure_session(f"d25-{name}-{run_id}", base_dir=base)
        turns = list(scenario.get("turns") or [])
        for index, text in enumerate(turns, start=1):
            question = by_turn.get((name, index))
            raw_result: dict[str, Any] | None = None
            if question is not None:
                # Снимок до текущего user-события: история и доска передаются
                # явно, а не читаются после ответа restored.
                events = session_store.load_events(sid, base_dir=base)
                history_messages = session_store.to_messages(events)
                lines = day25_chat.working_lines(sid, base_dir=base)
                wrapped = day25_chat.make_wrapped_llm(history_messages, lines, llm)
                raw_result = await ask_rag(
                    str(question.get("question") or ""),
                    "rag",
                    llm_call=wrapped,
                    search_fn=search_fn,
                )
            restored = await day25_chat.run_turn(
                sid,
                str(text),
                llm_call=llm,
                search_fn=search_fn,
                base_dir=base,
            )
            if question is not None and raw_result is not None:
                shared = {
                    "restored_question": str(restored.get("restored_question") or ""),
                    "ambiguous": bool(restored.get("ambiguous")),
                    "used_turns": [int(item) for item in restored.get("used_turns") or []],
                    "restoration_status": str(
                        restored.get("restoration_status") or "unavailable"
                    ),
                    "candidates": [str(item) for item in restored.get("candidates") or []],
                    "variant": RAG_STRATEGY,
                    "k": RAG_K,
                    "threshold": info.get("threshold"),
                }
                rows.append(
                    build_row(
                        run_id,
                        name,
                        question,
                        "raw",
                        raw_result,
                        **shared,
                    )
                )
                rows.append(
                    build_row(
                        run_id,
                        name,
                        question,
                        "restored",
                        restored,
                        **shared,
                    )
                )
        control = await day25_chat.run_turn(
            sid,
            str(scenario.get("control") or ""),
            llm_call=llm,
            search_fn=search_fn,
            base_dir=base,
        )
        board_lines = day25_chat.working_lines(sid, base_dir=base)
        goal_records.append(build_goal_record(scenario, sid, board_lines, control))

    if len(rows) != EXPECTED_ROWS:
        raise SystemExit(f"строк журнала {len(rows)}, нужно {EXPECTED_ROWS}")
    _write_lines_new(journal_path, rows)
    goal_payload = {
        "run_id": run_id,
        "goal_at_15": all(bool(item.get("passed")) for item in goal_records),
        "scenarios": goal_records,
    }
    _write_goal_new(goal_file, goal_payload)
    summary = {
        "run_id": run_id,
        "journal": str(journal_path),
        "goal": str(goal_file),
        "rows": rows,
        "goal_records": goal_records,
        "goal_at_15": bool(goal_payload["goal_at_15"]),
    }
    if verbose:
        _print_run_summary(summary)
    return summary


def _print_run_summary(summary: dict[str, Any]) -> None:
    rows = summary["rows"]
    print(f"журнал: {summary['journal']} ({len(rows)} строк)")
    for arm in ("raw", "restored"):
        arm_rows = [row for row in rows if row.get("arm") == arm]
        print(
            f"{arm:8s} hit@5 {sum(int(row['hit5']) for row in arm_rows)}/{len(arm_rows)} "
            f"hit@1 {sum(int(row['hit1']) for row in arm_rows)} "
            f"отказы {sum(1 for row in arm_rows if row['decision'] in REFUSAL_DECISIONS)}"
        )
    print(f"goal_at_15: {summary['goal_at_15']}")


# ---------------------------------------------------------------------------
# Отчёт
# ---------------------------------------------------------------------------


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def load_goal(path: Path | str) -> dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        return {"goal_at_15": False, "scenarios": []}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"goal_at_15": False, "scenarios": []}
    return payload if isinstance(payload, dict) else {"goal_at_15": False, "scenarios": []}


def _arm_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "n": len(rows),
        "hit5": sum(int(row.get("hit5") or 0) for row in rows),
        "hit1": sum(int(row.get("hit1") or 0) for row in rows),
        "mrr": round(sum(float(row.get("mrr") or 0.0) for row in rows), 3),
        "refusals": sum(
            1 for row in rows if str(row.get("decision") or "") in REFUSAL_DECISIONS
        ),
        "uncertain": sum(
            1 for row in rows if str(row.get("decision") or "") == "uncertain"
        ),
    }


def compute_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scenarios = sorted({str(row.get("scenario") or "") for row in rows})
    by_scenario: dict[str, dict[str, dict[str, Any]]] = {}
    for scenario in scenarios:
        by_scenario[scenario] = {
            arm: _arm_stats(
                [
                    row
                    for row in rows
                    if str(row.get("scenario") or "") == scenario
                    and row.get("arm") == arm
                ]
            )
            for arm in ("raw", "restored")
        }
    overall = {
        arm: _arm_stats([row for row in rows if row.get("arm") == arm])
        for arm in ("raw", "restored")
    }
    return {"by_scenario": by_scenario, "overall": overall}


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def _misses(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_qid: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        by_qid.setdefault(str(row.get("qid")), {})[str(row.get("arm"))] = row
    misses: list[dict[str, Any]] = []
    for qid, arms in by_qid.items():
        raw = arms.get("raw") or {}
        restored = arms.get("restored") or {}
        if int(raw.get("hit5") or 0) and not int(restored.get("hit5") or 0):
            misses.append({"qid": qid, "row": restored})
    return misses


def render_report(
    run_id: str,
    rows: list[dict[str, Any]],
    goal: dict[str, Any] | None = None,
) -> str:
    metrics = compute_metrics(rows)
    first_model = next((row.get("model") for row in rows if row.get("model")), None)
    variant = next((row.get("variant") for row in rows if row.get("variant")), RAG_STRATEGY)
    k = next((row.get("k") for row in rows if row.get("k") is not None), RAG_K)
    threshold = next(
        (row.get("threshold") for row in rows if row.get("threshold") is not None), None
    )
    goal_data = goal or {}
    records = list(goal_data.get("scenarios") or [])
    lines: list[str] = [
        "# День 25. Отчёт: чат с RAG, восстановление вопроса и цель к 15-му ходу",
        "",
        "## 1. Параметры прогона",
        "",
        f"- run_id: {run_id}",
        f"- модель: {_fmt(first_model)}",
        f"- temperature ответа: {TEMPERATURE}",
        "- temperature восстановления: 0.0",
        f"- variant: {variant}",
        f"- k: {_fmt(k)}",
        f"- порог: {_fmt(threshold)}",
        f"- prompt_version: {RESTORE_PROMPT_VERSION}",
        f"- дата отчёта: {_timestamp()}",
        "",
        "## 2. Десять вопросов × два плеча",
        "",
        "| qid | scenario | raw hit@5 | restored hit@5 | raw decision | "
        "restored decision | raw top1 | restored top1 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    by_qid: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        by_qid.setdefault(str(row.get("qid")), {})[str(row.get("arm"))] = row
    for qid, arms in by_qid.items():
        raw = arms.get("raw") or {}
        restored = arms.get("restored") or {}
        scenario = raw.get("scenario") or restored.get("scenario")
        lines.append(
            "| {qid} | {scenario} | {raw5} | {rest5} | {rawd} | {restd} | "
            "{rawtop} | {resttop} |".format(
                qid=qid,
                scenario=scenario,
                raw5=raw.get("hit5"),
                rest5=restored.get("hit5"),
                rawd=raw.get("decision"),
                restd=restored.get("decision"),
                rawtop=_fmt(raw.get("top1")),
                resttop=_fmt(restored.get("top1")),
            )
        )
    lines.extend(
        [
            "",
            "## 3. Суммы по сценариям и плечам",
            "",
            "| scenario | arm | n | hit@5 | hit@1 | MRR | отказы | uncertain |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for scenario, arms in metrics["by_scenario"].items():
        for arm in ("raw", "restored"):
            stats = arms[arm]
            lines.append(
                f"| {scenario} | {arm} | {stats['n']} | {stats['hit5']} | "
                f"{stats['hit1']} | {stats['mrr']} | {stats['refusals']} | "
                f"{stats['uncertain']} |"
            )
    for arm in ("raw", "restored"):
        stats = metrics["overall"][arm]
        lines.append(
            f"| все | {arm} | {stats['n']} | {stats['hit5']} | {stats['hit1']} | "
            f"{stats['mrr']} | {stats['refusals']} | {stats['uncertain']} |"
        )
    lines.extend(
        [
            "",
            "Отказы — `not_found` и `unavailable`; `uncertain` показан отдельно. "
            "Отказы не выброшены из знаменателя.",
            "",
            "## 4. Промахи restored относительно raw",
            "",
        ]
    )
    misses = _misses(rows)
    if not misses:
        lines.append("Нет вопросов, где raw попал в hit@5, а restored — нет.")
    else:
        for miss in misses:
            row = miss["row"]
            lines.append(
                f"- {miss['qid']}: restored hit@5 = 0, decision = {row.get('decision')}, "
                f"top1 = {_fmt(row.get('top1'))}; raw на этом вопросе попал в hit@5."
            )
        lines.append(
            "Вывод «стало лучше» без этой таблицы не формулируется: промах восстановления "
            "выглядит как промах поиска."
        )
    lines.extend(["", "## 5. Цель к 15-му ходу", ""])
    lines.append("| scenario | goal_board | control_question | control_answer | sources | passed |")
    lines.append("|---|---|---|---|---|---|")
    for record in records:
        goal_board = "; ".join(str(item) for item in (record.get("goal_board") or []))
        control_answer = " ".join(str(record.get("control_answer") or "").split())
        lines.append(
            "| {scenario} | {board} | {question} | {answer} | {sources} | {passed} |".format(
                scenario=record.get("scenario"),
                board=goal_board.replace("|", "\\|") or "—",
                question=str(record.get("control_question") or "").replace("|", "\\|"),
                answer=control_answer.replace("|", "\\|") or "—",
                sources=len(record.get("control_sources") or []),
                passed="да" if record.get("passed") else "нет",
            )
        )
    lines.extend(
        [
            "",
            f"goal_at_15 = {'true' if bool(goal_data.get('goal_at_15')) else 'false'}.",
            "",
            "## 6. Замена A3 после прогона",
            "",
            "- Старый a03 («А как это задать в модели?») на прогоне дал `hit@5 = 0`: "
            "retrieval при `k = 5` не поднял XML-gold в top-5. Это промах поиска, "
            "а не отсутствие факта: `conditionExpression` в XML-чанках есть.",
            "- Вопрос заменён по согласованному `scenarios.md` на «А в каком файле "
            "объявлено это поле?», gold — `SequenceFlow.java`, section "
            "`SequenceFlow > conditionExpression`.",
            "- Замена меняет состав сравнения 10×2; это не исправление поиска, и отчёт "
            "не объявляет «стало лучше» по старому a03.",
            "",
            "## 7. Ограничение",
            "",
            "- Числа относятся только к этому набору: «на этом наборе».",
            "- Пять неполных вопросов на сценарий — малая выборка; это не оценка "
            "качества RAG, а проверка разрешимости анафоры.",
            "- Gold зафиксирован до прогона по тексту чанков; несколько равнозначных "
            "чанков считаются попаданием по любому.",
            "- Служебные ходы памяти и контрольный вопрос в 20 строк сравнения не входят.",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(
    run_id: str,
    rows: list[dict[str, Any]],
    goal: dict[str, Any] | None = None,
    *,
    report_path: Path | str | None = None,
) -> Path:
    target = Path(report_path) if report_path is not None else REPORT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_report(run_id, rows, goal), encoding="utf-8")
    return target


def report_run(
    run_id: str,
    *,
    run_path: Path | str | None = None,
    goal_path: Path | str | None = None,
    report_path: Path | str | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    _configure_stdout()
    run_id = safe_run_id(run_id)
    journal = Path(run_path) if run_path is not None else RUN_DIR / f"{run_id}.jsonl"
    if not journal.is_file():
        raise SystemExit(f"нет журнала прогона: {journal}")
    goal_file = Path(goal_path) if goal_path is not None else journal.parent / f"{run_id}-goal.json"
    rows = read_jsonl(journal)
    goal = load_goal(goal_file)
    target = write_report(run_id, rows, goal, report_path=report_path)
    metrics = compute_metrics(rows)
    if verbose:
        print(f"отчёт: {target}")
        print(
            "hit@5 raw/restored: "
            f"{metrics['overall']['raw']['hit5']}/{metrics['overall']['raw']['n']} "
            f"и {metrics['overall']['restored']['hit5']}/{metrics['overall']['restored']['n']}; "
            f"goal_at_15: {bool(goal.get('goal_at_15'))}"
        )
    return {"run_id": run_id, "path": str(target), "metrics": metrics}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(prog="app.day25_eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="два сценария и журнал 20 строк")
    run_parser.add_argument("--run-id", required=True)
    run_parser.add_argument("--run-dir", default=None)
    run_parser.add_argument("--scenarios", default=None)
    run_parser.add_argument("--questions", default=None)
    run_parser.add_argument("--goal-path", default=None)

    report_parser = sub.add_parser("report", help="отчёт из журнала и goal-файла")
    report_parser.add_argument("--run-id", required=True)
    report_parser.add_argument("--run-path", default=None)
    report_parser.add_argument("--goal-path", default=None)
    report_parser.add_argument("--report-path", default=None)

    args = parser.parse_args(argv)
    if args.command == "run":
        asyncio.run(
            run_eval(
                args.run_id,
                run_dir=args.run_dir,
                scenarios_path=args.scenarios,
                questions_path=args.questions,
                goal_path=args.goal_path,
            )
        )
        return 0
    if args.command == "report":
        report_run(
            args.run_id,
            run_path=args.run_path,
            goal_path=args.goal_path,
            report_path=args.report_path,
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
