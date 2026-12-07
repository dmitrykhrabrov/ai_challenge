"""День 25: данные прогона, журнал 20 строк, hit@5 и отчёт."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app import day25_chat, day25_eval, session_store

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
RUN_ID = "eval-1"


def _completion(content: str) -> dict[str, Any]:
    return {
        "model": "fake",
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


@pytest.fixture(scope="module")
def eval_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    tmp = tmp_path_factory.mktemp("day25-eval")
    base = tmp / "base"
    run_dir = tmp / "run"
    questions = day25_eval.load_questions()
    by_raw = {str(item["question"]): item for item in questions}
    sid_by_scenario = {"A": f"d25-A-{RUN_ID}", "B": f"d25-B-{RUN_ID}"}
    prefix = "Восстановленный вопрос:"
    b06_raw = next(item["question"] for item in questions if item["qid"] == "b06")
    b06_previous = "Какая минимальная версия JDK нужна Flowable 8?"
    search_calls: list[dict[str, Any]] = []

    def user_count(scenario: str) -> int:
        sid = sid_by_scenario.get(scenario, "")
        events = session_store.load_events(sid, base_dir=base) if sid else []
        return sum(
            1
            for event in events
            if event.get("type") == "message" and event.get("role") == "user"
        )

    async def search(query: str, **kwargs: Any) -> dict[str, Any]:
        if query.strip() == b06_previous:
            # B6: предохранитель «на какой версии это» подставил вопрос B5.
            raw = b06_raw
            arm = "restored"
        elif query.startswith(prefix):
            raw = query[len(prefix) :].strip()
            arm = "restored"
        else:
            raw = query
            arm = "raw"
        question = by_raw.get(raw)
        if arm == "restored" and question is not None:
            chunk_id, text = question["gold_chunk_ids"][0], "alpha beta gamma"
        else:
            chunk_id, text = "other", "wrong chunk"
        scenario = str(question["scenario"]) if question else ""
        search_calls.append(
            {
                "query": query,
                "arm": arm,
                "raw": raw,
                "scenario": scenario,
                "turn_no": question["turn_no"] if question else None,
                "user_count": user_count(scenario),
            }
        )
        return {
            "ok": True,
            "strategy": "structural",
            "k": 5,
            "threshold": 0.3,
            "results": [
                {
                    "chunk_id": chunk_id,
                    "score": 0.9,
                    "source": "docs/a.md",
                    "section": "S",
                    "text": text,
                    "chars": len(text),
                }
            ],
        }

    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        if "восстанавливаешь" in system:
            user = str(messages[1].get("content") or "")
            raw = user.split("[ТЕКУЩАЯ РЕПЛИКА]")[-1].strip()
            return _completion(
                json.dumps(
                    {
                        "question": f"{prefix} {raw}",
                        "ambiguous": False,
                        "used_turns": [1],
                        "candidates": [],
                    },
                    ensure_ascii=False,
                )
            )
        return _completion("Ответ [1] «alpha beta gamma».")

    mp = pytest.MonkeyPatch()
    mp.setattr(
        day25_chat,
        "chunk_vocabulary",
        lambda: frozenset({"vacationrequest", "jdk"}),
    )
    try:
        result = asyncio.run(
            day25_eval.run_eval(
                RUN_ID,
                run_dir=run_dir,
                base_dir=base,
                llm_call=llm,
                search_fn=search,
                verbose=False,
            )
        )
    finally:
        mp.undo()
    result["questions"] = questions
    result["search_calls"] = search_calls
    result["base"] = base
    result["run_dir"] = run_dir
    return result


# --- данные до прогона -----------------------------------------------------


def test_scenarios_and_questions_are_fixed_before_run() -> None:
    scenarios = day25_eval.load_scenarios()
    day25_eval.validate_scenarios(scenarios)
    questions = day25_eval.load_questions()
    day25_eval.validate_questions(questions, scenarios)
    assert [item["scenario"] for item in scenarios] == ["A", "B"]
    assert scenarios[0]["incomplete_turns"] == [2, 3, 5, 6, 7]
    assert scenarios[1]["incomplete_turns"] == [2, 3, 4, 6, 7]
    assert len(questions) == 10
    assert len([item for item in questions if item["scenario"] == "A"]) == 5
    assert len([item for item in questions if item["scenario"] == "B"]) == 5

    index = json.loads(
        (ROOT / "data" / "day21" / "indexes" / "structural.json").read_text(
            encoding="utf-8"
        )
    )
    known = {str(item["chunk_id"]) for item in index["chunks"]}
    for question in questions:
        assert set(question["gold_chunk_ids"]) <= known, question["qid"]
        assert question["expected_facts"], question["qid"]


def test_a03_uses_new_question_and_sequenceflow_gold() -> None:
    questions = {item["qid"]: item for item in day25_eval.load_questions()}
    a03 = questions["a03"]
    assert a03["question"] == "А в каком файле объявлено это поле?"
    assert a03["gold_chunk_ids"] == [
        "3d5a076ca9d3b44c409591a15f328ca0ffdda040f31fbee6de6e1071d7065347"
    ]
    assert "SequenceFlow.java" in a03["expected_facts"]
    assert "conditionExpression" in a03["expected_facts"]


# --- журнал ----------------------------------------------------------------


def test_journal_has_20_rows_and_fields(eval_run: dict[str, Any]) -> None:
    rows = eval_run["rows"]
    assert len(rows) == 20
    assert [row["arm"] for row in rows].count("raw") == 10
    assert [row["arm"] for row in rows].count("restored") == 10
    assert [row["scenario"] for row in rows].count("A") == 10
    assert [row["scenario"] for row in rows].count("B") == 10
    assert len({row["qid"] for row in rows}) == 10
    required = {
        "run_id",
        "ts",
        "scenario",
        "qid",
        "turn_no",
        "arm",
        "raw_question",
        "restored_question",
        "ambiguous",
        "candidates",
        "used_turns",
        "restoration_status",
        "gold_chunk_ids",
        "hit5",
        "hit1",
        "mrr",
        "decision",
        "top1",
        "gate",
        "sources",
        "answer",
        "latency_ms",
        "usage",
        "model",
        "variant",
        "k",
        "threshold",
        "prompt_version",
    }
    for row in rows:
        assert required <= set(row)
        assert row["run_id"] == RUN_ID
        assert row["variant"] == "structural"
        assert row["k"] == 5
        assert row["prompt_version"] == day25_chat.RESTORE_PROMPT_VERSION
    journal = Path(eval_run["journal"])
    assert len(journal.read_text(encoding="utf-8").strip().splitlines()) == 20


def test_hit_metrics_single_and_multiple_gold() -> None:
    assert day25_eval.hit_metrics(["c1"], [{"chunk_id": "c1"}]) == (1, 1, 1.0)
    assert day25_eval.hit_metrics(
        ["c1", "c2"], [{"chunk_id": "c0"}, {"chunk_id": "c2"}]
    ) == (1, 0, 0.5)
    assert day25_eval.hit_metrics(["c1"], [{"chunk_id": "c0"}]) == (0, 0, 0.0)
    assert day25_eval.hit_metrics(["c1"], [{"chunk_id": "c1"}], k=0) == (0, 0, 0.0)


def test_restored_hits_and_raw_misses(eval_run: dict[str, Any]) -> None:
    rows = eval_run["rows"]
    restored = [row for row in rows if row["arm"] == "restored"]
    raw = [row for row in rows if row["arm"] == "raw"]
    assert all(row["hit5"] == 1 for row in restored)
    assert all(row["hit1"] == 1 for row in restored)
    assert all(row["mrr"] == 1.0 for row in restored)
    assert all(row["hit5"] == 0 for row in raw)
    assert all(row["decision"] == "answer" for row in restored)
    assert all(row["decision"] == "uncertain" for row in raw)


def test_arms_share_parameters(eval_run: dict[str, Any]) -> None:
    by_qid: dict[str, dict[str, dict[str, Any]]] = {}
    for row in eval_run["rows"]:
        by_qid.setdefault(str(row["qid"]), {})[str(row["arm"])] = row
    for qid, arms in by_qid.items():
        raw, restored = arms["raw"], arms["restored"]
        for field in ("variant", "k", "threshold", "model", "prompt_version"):
            assert raw[field] == restored[field], (qid, field)
        assert raw["raw_question"] == restored["raw_question"]
        assert raw["restored_question"] == restored["restored_question"]
        assert raw["gold_chunk_ids"] == restored["gold_chunk_ids"]


def test_gate_passed_only_for_answer_and_uncertain(eval_run: dict[str, Any]) -> None:
    for row in eval_run["rows"]:
        expected = row["decision"] in {"answer", "uncertain"}
        assert row["gate"]["passed"] is expected
        if row["decision"] == "uncertain":
            assert row["gate"]["reason"] == "unconfirmed"
            assert row["sources"] == []


def test_raw_arm_uses_snapshot_before_restored_answer(eval_run: dict[str, Any]) -> None:
    for question in eval_run["questions"]:
        raw_calls = [
            call
            for call in eval_run["search_calls"]
            if call["arm"] == "raw"
            and call["raw"] == question["question"]
            and call["scenario"] == question["scenario"]
        ]
        restored_calls = [
            call
            for call in eval_run["search_calls"]
            if call["arm"] == "restored"
            and call["raw"] == question["question"]
            and call["scenario"] == question["scenario"]
        ]
        assert len(raw_calls) == 1, question["qid"]
        assert len(restored_calls) == 1, question["qid"]
        assert raw_calls[0]["user_count"] == int(question["turn_no"]) - 1
        assert restored_calls[0]["user_count"] == int(question["turn_no"])
        raw_index = eval_run["search_calls"].index(raw_calls[0])
        restored_index = eval_run["search_calls"].index(restored_calls[0])
        assert raw_index < restored_index


def test_goal_file_and_goal_at_15(eval_run: dict[str, Any]) -> None:
    goal = json.loads(Path(eval_run["goal"]).read_text(encoding="utf-8"))
    assert goal["run_id"] == RUN_ID
    assert goal["goal_at_15"] is True
    records = goal["scenarios"]
    assert len(records) == 2
    for record in records:
        assert record["passed"] is True
        assert record["goal_board"]
        assert any(line.startswith("цель: ") for line in record["goal_board"])
        assert record["control_sources"] == []
        assert record["control_turn_kind"] == "memory"
        assert record["control_question"] == "Что мы вообще делаем в этом диалоге?"
        goal_word = "настроить" if record["scenario"] == "A" else "миграцию"
        assert goal_word in record["control_answer"]


def test_build_row_uncertain_clears_sources() -> None:
    question = {
        "qid": "x",
        "turn_no": 2,
        "question": "q",
        "gold_chunk_ids": ["gold"],
    }
    result = {
        "decision": "uncertain",
        "sources": [{"n": 1, "chunk_id": "gold"}],
        "refusal_reason": None,
        "retrieval": {
            "state": "found",
            "strategy": "structural",
            "k": 5,
            "top1": 0.9,
            "threshold": 0.3,
            "results": [{"chunk_id": "gold", "score": 0.9}],
        },
        "answer": "a",
        "latency_ms": 1,
        "usage": None,
        "model": "fake",
    }
    row = day25_eval.build_row(
        "r",
        "A",
        question,
        "restored",
        result,
        restored_question="rq",
        ambiguous=False,
        used_turns=[],
        restoration_status="ok",
    )
    assert row["sources"] == []
    assert row["gate"] == {"passed": True, "reason": "unconfirmed"}
    assert row["hit5"] == 1


def test_build_row_gate_for_refusal() -> None:
    question = {
        "qid": "r",
        "turn_no": 2,
        "question": "q",
        "gold_chunk_ids": ["gold"],
    }
    result = {
        "decision": "not_found",
        "sources": [],
        "refusal_reason": "below_threshold",
        "retrieval": {
            "state": "found",
            "strategy": "structural",
            "k": 5,
            "top1": 0.2,
            "threshold": 0.3,
            "results": [{"chunk_id": "other", "score": 0.2}],
        },
        "answer": "В найденных чанках этого нет.",
        "latency_ms": 1,
        "usage": None,
        "model": "fake",
    }
    row = day25_eval.build_row(
        "r",
        "A",
        question,
        "restored",
        result,
        restored_question="rq",
        ambiguous=False,
        used_turns=[],
        restoration_status="ok",
    )
    assert row["gate"] == {"passed": False, "reason": "below_threshold"}
    assert row["hit5"] == 0


# --- метрики и отчёт -------------------------------------------------------


def test_refusals_stay_in_denominator() -> None:
    def row(decision: str) -> dict[str, Any]:
        return {
            "scenario": "A",
            "arm": "raw",
            "decision": decision,
            "hit5": 0,
            "hit1": 0,
            "mrr": 0.0,
        }

    rows = [
        row("answer"),
        row("uncertain"),
        row("not_found"),
        row("unavailable"),
        row("answer"),
    ]
    metrics = day25_eval.compute_metrics(rows)
    stats = metrics["overall"]["raw"]
    assert stats["n"] == 5
    assert stats["refusals"] == 2
    assert stats["uncertain"] == 1


def test_report_is_built_from_journal(
    eval_run: dict[str, Any], tmp_path: Path
) -> None:
    report_path = tmp_path / "rag-eval.md"
    result = day25_eval.report_run(
        RUN_ID,
        run_path=eval_run["journal"],
        goal_path=eval_run["goal"],
        report_path=report_path,
        verbose=False,
    )
    text = Path(result["path"]).read_text(encoding="utf-8")
    for marker in (
        "run_id: eval-1",
        "## 2. Десять вопросов × два плеча",
        "raw hit@5",
        "restored hit@5",
        "## 3. Суммы по сценариям и плечам",
        "hit@5",
        "hit@1",
        "MRR",
        "## 5. Цель к 15-му ходу",
        "goal_at_15 = true",
        "## 6. Замена A3",
        "промах поиска",
        "на этом наборе",
        "a02",
        "b07",
        "| A | restored | 5 | 5 |",
        "| B | restored | 5 | 5 |",
        "| A | raw | 5 | 0 |",
    ):
        assert marker in text, marker


def test_report_explains_restored_miss() -> None:
    rows = [
        {
            "qid": "a02",
            "scenario": "A",
            "arm": "raw",
            "hit5": 1,
            "hit1": 1,
            "mrr": 1.0,
            "decision": "answer",
            "top1": 0.9,
            "model": "fake",
            "variant": "structural",
            "k": 5,
            "threshold": 0.3,
        },
        {
            "qid": "a02",
            "scenario": "A",
            "arm": "restored",
            "hit5": 0,
            "hit1": 0,
            "mrr": 0.0,
            "decision": "not_found",
            "top1": 0.2,
            "model": "fake",
            "variant": "structural",
            "k": 5,
            "threshold": 0.3,
        },
    ]
    text = day25_eval.render_report("miss", rows, {})
    assert "a02" in text
    assert "restored hit@5 = 0" in text
    assert "raw на этом вопросе попал в hit@5" in text
    assert "стало лучше" in text


def test_repeat_run_id_is_error_and_journal_unchanged(
    eval_run: dict[str, Any],
) -> None:
    journal = Path(eval_run["journal"])
    before = journal.read_bytes()
    with pytest.raises(SystemExit):
        asyncio.run(
            day25_eval.run_eval(
                RUN_ID,
                run_dir=eval_run["run_dir"],
                base_dir=eval_run["base"],
                verbose=False,
            )
        )
    assert journal.read_bytes() == before
