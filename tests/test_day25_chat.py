"""День 25: ход чата, история, память и служебные ответы."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app import day25_chat, session_store
from app.agent_flow.prompts import CHAT_ANSWER_RULES, RAG_CONTEXT_RULES, RAG_SYSTEM
from app.rag import ask_rag

pytestmark = pytest.mark.unit

FULL = "Какой тип у поля conditionExpression в классе SequenceFlow?"
FOLLOW = "А какой метод его возвращает?"
RESTORED = "Какой метод в классе SequenceFlow возвращает поле conditionExpression?"


def _completion(content: str) -> dict[str, Any]:
    return {
        "model": "fake",
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _search(calls: list[str] | None = None):
    async def search(query: str, **kwargs: Any) -> dict[str, Any]:
        if calls is not None:
            calls.append(query)
        if "SequenceFlow" in query and "conditionExpression" in query:
            chunk_id, text = "c1", "getConditionExpression returns conditionExpression"
        else:
            chunk_id, text = "c2", "other chunk"
        return {
            "ok": True,
            "strategy": "structural",
            "k": 5,
            "threshold": 0.3,
            "results": [
                {
                    "chunk_id": chunk_id,
                    "score": 0.9,
                    "source": "SequenceFlow.java",
                    "section": "conditionExpression",
                    "text": text,
                    "chars": len(text),
                }
            ],
        }

    return search


def _llm(
    *,
    restore_map: dict[str, str] | None = None,
    answer: str = "Ответ [1] «getConditionExpression».",
    calls: list[dict[str, Any]] | None = None,
    fail_restore: bool = False,
):
    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        if "восстанавливаешь" in system:
            if calls is not None:
                calls.append({"kind": "restore", "messages": messages, **kwargs})
            if fail_restore:
                raise RuntimeError("восстановитель недоступен")
            user = str(messages[1].get("content") or "")
            raw = user.split("[ТЕКУЩАЯ РЕПЛИКА]")[-1].strip()
            question = (restore_map or {}).get(raw, RESTORED)
            return _completion(
                json.dumps(
                    {
                        "question": question,
                        "ambiguous": False,
                        "used_turns": [1],
                        "candidates": [],
                    },
                    ensure_ascii=False,
                )
            )
        if calls is not None:
            calls.append({"kind": "answer", "messages": messages, **kwargs})
        return _completion(answer)

    return llm


def _run(
    prompt: str,
    *,
    session_id: str = "d25-chat",
    base_dir: Path,
    llm,
    search,
    vocabulary: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    return asyncio.run(
        day25_chat.run_turn(
            session_id,
            prompt,
            llm_call=llm,
            search_fn=search,
            base_dir=base_dir,
            vocabulary=vocabulary,
        )
    )


def test_clean_uncited_quotes_keeps_valid_xml_citation() -> None:
    valid = (
        '[1] «process id="vacationRequest" name="Vacation request" '
        'isExecutable="true"»'
    )
    cleaned = day25_chat.clean_uncited_quotes(
        f'{valid} и "vacationRequest", `id="vacationRequest"` и «Request approved?»'
    )
    assert cleaned.startswith(valid)
    tail = cleaned[len(valid) :]
    assert '"' not in tail
    assert "`" not in cleaned
    assert 'id="vacationRequest"' not in tail
    assert "id=vacationRequest" in tail
    assert "«Request approved?»" not in cleaned
    assert "Request approved?" in tail


def _xml_search():
    async def search(query: str, **kwargs: Any) -> dict[str, Any]:
        text = 'process id="vacationRequest" name="Vacation request" isExecutable="true"'
        return {
            "ok": True,
            "strategy": "structural",
            "k": 5,
            "threshold": 0.3,
            "results": [
                {
                    "chunk_id": "cXML",
                    "score": 0.9,
                    "source": "VacationRequest.bpmn20.xml",
                    "section": "process vacationRequest",
                    "text": text,
                    "chars": len(text),
                }
            ],
        }

    return search


def test_a6_cleanup_keeps_valid_quote_and_sources(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    answer = (
        '[1] «process id="vacationRequest" name="Vacation request" '
        'isExecutable="true"» и "vacationRequest" и «Request approved?»'
    )
    llm = _llm(answer=answer)
    result = _run(
        "А в процессе vacationRequest они такие же?",
        base_dir=base,
        llm=llm,
        search=_xml_search(),
    )
    assert result["decision"] == "answer"
    assert result["sources"] and result["sources"][0]["chunk_id"] == "cXML"
    assert result["quotes"] and all(item["found"] for item in result["quotes"])
    assert all(item["reason"] != "invalid_ref" for item in result["quotes"])


def test_a6_without_valid_citation_stays_uncertain(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    llm = _llm(answer='Это "vacationRequest" без ссылки.')
    result = _run(
        "А в процессе vacationRequest они такие же?",
        base_dir=base,
        llm=llm,
        search=_xml_search(),
    )
    assert result["decision"] == "uncertain"
    assert result["sources"] == []
    assert result["refusal_reason"] == "unconfirmed"


def test_answer_rules_are_second_system_without_history(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    calls: list[dict[str, Any]] = []
    llm = _llm(calls=calls)
    _run(FULL, base_dir=base, llm=llm, search=_search())

    answer_call = next(call for call in calls if call["kind"] == "answer")
    messages = answer_call["messages"]
    assert messages[0]["content"] == f"{RAG_SYSTEM}\n\n{RAG_CONTEXT_RULES}"
    assert CHAT_ANSWER_RULES in messages[1]["content"]
    assert RAG_CONTEXT_RULES not in messages[1]["content"]
    assert "[WORKING]" not in messages[1]["content"]
    assert "[DIALOG]" not in messages[1]["content"]


# --- два хода --------------------------------------------------------------


def test_two_turn_dialog_restored_finds_gold_raw_does_not(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    memory = tmp_path / "memory"
    search = _search()
    search_calls: list[str] = []
    search = _search(search_calls)
    llm = _llm()

    first = _run(FULL, base_dir=base, llm=llm, search=search)
    assert first["turn"] == 1
    assert first["turn_kind"] == "rag"
    assert first["restoration_status"] == "skipped_first"
    assert first["restored_question"] == FULL
    assert first["decision"] == "answer"
    assert first["sources"] and first["sources"][0]["chunk_id"] == "c1"

    raw = asyncio.run(
        ask_rag(FOLLOW, "rag", llm_call=llm, search_fn=search)
    )
    raw_ids = [item["chunk_id"] for item in raw["retrieval"]["results"]]
    assert "c1" not in raw_ids

    second = _run(
        FOLLOW,
        base_dir=base,
        llm=llm,
        search=search,
        vocabulary=frozenset(),
    )
    assert second["turn"] == 2
    assert second["restoration_status"] == "ok"
    assert second["restored_question"] == RESTORED
    assert second["decision"] == "answer"
    assert second["sources"] and second["sources"][0]["chunk_id"] == "c1"
    assert "getConditionExpression" in second["answer"]
    assert search_calls[-1] == RESTORED

    history = day25_chat.chat_history("d25-chat", base_dir=base)
    assert len(history["turns"]) == 2
    assert history["turns"][0]["restored_question"] == FULL
    assert history["turns"][1]["restored_question"] == RESTORED
    assert history["turns"][1]["sources"][0]["chunk_id"] == "c1"

    events = session_store.load_events("d25-chat", base_dir=base)
    assistants = [
        event for event in events if event.get("type") == "message" and event.get("role") == "assistant"
    ]
    assert len(assistants) == 2
    assert assistants[-1]["sources"][0]["chunk_id"] == "c1"
    assert assistants[-1]["decision"] == "answer"
    assert assistants[-1]["turn_kind"] == "rag"


def test_restore_sees_snapshot_without_current_reply(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    calls: list[dict[str, Any]] = []
    llm = _llm(calls=calls)
    search = _search()
    _run(FULL, base_dir=base, llm=llm, search=search)
    _run(FOLLOW, base_dir=base, llm=llm, search=search)

    restore_call = next(call for call in calls if call["kind"] == "restore")
    user_content = str(restore_call["messages"][1]["content"])
    history_part, current_part = user_content.split("[ТЕКУЩАЯ РЕПЛИКА]", 1)
    assert FOLLOW in current_part
    assert FOLLOW not in history_part
    assert FULL in history_part
    assert "[ИСТОЧНИКИ ПРОШЛОГО ХОДА]" in user_content
    assert "c1" in user_content

    answer_call = [call for call in calls if call["kind"] == "answer"][-1]
    context = str(answer_call["messages"][1]["content"])
    assert "[WORKING]" not in context or "цель" not in context
    assert "[DIALOG]" in context
    dialog_part = context.split("[DIALOG]", 1)[1]
    assert FOLLOW not in dialog_part
    assert FULL in dialog_part


def test_old_events_read_with_empty_new_fields(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    sid = "old-session"
    session_store.ensure_session_start(sid, system=RAG_SYSTEM, base_dir=base)
    session_store.append_message_event(
        sid, {"role": "user", "content": "старый вопрос"}, base_dir=base
    )
    session_store.append_message_event(
        sid, {"role": "assistant", "content": "старый ответ"}, base_dir=base
    )
    history = day25_chat.chat_history(sid, base_dir=base)
    assert len(history["turns"]) == 1
    turn = history["turns"][0]
    assert turn["sources"] == []
    assert turn["restored_question"] == ""
    assert turn["turn_kind"] == "rag"
    assert turn["decision"] is None
    assert turn["candidates"] == []


def test_incomplete_pair_is_not_history(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    sid = "broken-session"
    session_store.ensure_session_start(sid, system=RAG_SYSTEM, base_dir=base)
    session_store.append_message_event(
        sid, {"role": "user", "content": "без ответа"}, base_dir=base
    )
    session_store.append_message_event(
        sid, {"role": "user", "content": "снова"}, base_dir=base
    )
    session_store.append_message_event(
        sid, {"role": "assistant", "content": "ответ"}, base_dir=base
    )
    history = day25_chat.chat_history(sid, base_dir=base)
    assert len(history["turns"]) == 1
    assert history["turns"][0]["user"] == "снова"


# --- память и служебные ходы ----------------------------------------------


def test_goal_and_requirement_are_written_and_reach_working_block(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    calls: list[dict[str, Any]] = []
    llm = _llm(calls=calls)
    search = _search()
    first_prompt = (
        "Цель: настроить conditionExpression в BPMN-модели Flowable 8 без Java API.\n"
        "Ограничение: только XML.\n"
        f"{FULL}"
    )
    first = _run(first_prompt, base_dir=base, llm=llm, search=search)
    assert first["turn_kind"] == "rag"
    lines = day25_chat.working_lines("d25-chat", base_dir=base)
    assert any(line.startswith("цель: ") for line in lines)
    assert any(line.startswith("требование: только XML") for line in lines)

    _run(FOLLOW, base_dir=base, llm=llm, search=search)
    context = str([call for call in calls if call["kind"] == "answer"][-1]["messages"][1]["content"])
    assert CHAT_ANSWER_RULES in context
    assert "[WORKING]" in context
    assert "цель: настроить conditionExpression" in context
    assert "требование: только XML" in context
    assert "[DIALOG]" in context
    assert FULL in context
    assert FOLLOW not in context


def test_memory_only_and_task_question_turns(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    llm = _llm()
    search = _search()
    written = _run(
        "Цель: настроить conditionExpression.\nОграничение: только XML.",
        base_dir=base,
        llm=llm,
        search=search,
    )
    assert written["turn_kind"] == "memory"
    assert written["decision"] == "not_found"
    assert written["refusal_reason"] == "memory_only"
    assert written["sources"] == []
    assert "Записал" in written["answer"]

    control = _run(
        "Что мы вообще делаем в этом диалоге?",
        base_dir=base,
        llm=llm,
        search=search,
    )
    assert control["turn_kind"] == "memory"
    assert control["decision"] == "not_found"
    assert control["refusal_reason"] == "memory_only"
    assert control["sources"] == []
    assert "настроить conditionExpression" in control["answer"]
    assert "только XML" in control["answer"]


def test_goal_conflict_requires_confirmation(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    sid = "d25-conflict"
    llm = _llm()
    search = _search()
    _run(
        "Цель: первая цель.\nОграничение: только XML.",
        session_id=sid,
        base_dir=base,
        llm=llm,
        search=search,
    )
    before = day25_chat.working_lines(sid, base_dir=base)

    conflict = _run(
        "Цель: вторая цель.",
        session_id=sid,
        base_dir=base,
        llm=llm,
        search=search,
    )
    assert conflict["turn_kind"] == "memory"
    assert conflict["refusal_reason"] == "goal_conflict"
    assert conflict["sources"] == []
    assert "Заменить цель" in conflict["answer"]
    assert day25_chat.working_lines(sid, base_dir=base) == before

    events = session_store.load_events(sid, base_dir=base)
    pending = [event for event in events if event.get("type") == "chat_pending_goal"]
    assert pending and pending[-1]["status"] == "pending"
    assert pending[-1]["value"] == "вторая цель."

    confirmed = _run("да", session_id=sid, base_dir=base, llm=llm, search=search)
    assert confirmed["turn_kind"] == "memory"
    assert confirmed["refusal_reason"] == "goal_updated"
    assert confirmed["sources"] == []
    lines = day25_chat.working_lines(sid, base_dir=base)
    assert any(line == "цель: вторая цель." for line in lines)
    events = session_store.load_events(sid, base_dir=base)
    settlements = [event for event in events if event.get("type") == "chat_pending_goal"]
    assert settlements[-1]["status"] == "confirmed"


def test_goal_conflict_can_be_rejected(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    sid = "d25-reject"
    llm = _llm()
    search = _search()
    _run("Цель: первая цель.", session_id=sid, base_dir=base, llm=llm, search=search)
    _run("Цель: вторая цель.", session_id=sid, base_dir=base, llm=llm, search=search)
    rejected = _run("нет", session_id=sid, base_dir=base, llm=llm, search=search)
    assert rejected["refusal_reason"] == "goal_kept"
    assert rejected["sources"] == []
    assert day25_chat.working_lines(sid, base_dir=base) == ["цель: первая цель."]


# --- отказы и неоднозначность ----------------------------------------------


def test_gate_refusal_has_no_sources_and_reason(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    calls: list[dict[str, Any]] = []
    llm = _llm(calls=calls)

    async def empty_search(query: str, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "strategy": "structural", "k": 5, "threshold": 0.3, "results": []}

    result = _run(FULL, base_dir=base, llm=llm, search=empty_search)
    assert result["decision"] == "not_found"
    assert result["refusal_reason"] == "empty_results"
    assert result["sources"] == []
    assert result["turn_kind"] == "rag"
    assert "Уточните" in result["answer"]
    assert calls == []  # ни восстановления, ни ответного вызова LLM


def test_uncertain_clears_sources_and_sets_reason(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    llm = _llm(answer="Ответ без ссылок.")
    result = _run(FULL, base_dir=base, llm=llm, search=_search())
    assert result["decision"] == "uncertain"
    assert result["sources"] == []
    assert result["refusal_reason"] == "unconfirmed"
    assert result["turn_kind"] == "rag"
    assert result["retrieval"] is not None
    assert result["retrieval"]["state"] == "found"


def test_failed_restoration_with_marker_is_clarification(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    calls: list[dict[str, Any]] = []
    llm = _llm(calls=calls, fail_restore=True)
    search_calls: list[str] = []
    search = _search(search_calls)
    _run(FULL, base_dir=base, llm=llm, search=search)
    before = len(search_calls)

    result = _run(FOLLOW, base_dir=base, llm=llm, search=search)
    assert result["turn_kind"] == "clarification"
    assert result["decision"] == "not_found"
    assert result["refusal_reason"] == "restoration_unavailable"
    assert result["sources"] == []
    assert result["restored_question"] == FOLLOW
    assert "Уточните" in result["answer"]
    assert len(search_calls) == before  # поиска на уточняющем ходе нет


def test_ambiguous_restoration_gives_two_candidates(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    llm = _llm()
    search = _search()
    _run(FULL, base_dir=base, llm=llm, search=search)

    async def ambiguous_llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        if "восстанавливаешь" in str(messages[0].get("content") or ""):
            return _completion(
                json.dumps(
                    {
                        "question": "Какой метод возвращает conditionExpression?",
                        "ambiguous": True,
                        "used_turns": [1],
                        "candidates": ["метод getConditionExpression", "поле conditionExpression"],
                    },
                    ensure_ascii=False,
                )
            )
        return _completion("Ответ [1] «getConditionExpression».")

    result = _run(FOLLOW, base_dir=base, llm=ambiguous_llm, search=search)
    assert result["turn_kind"] == "clarification"
    assert result["refusal_reason"] == "ambiguous_question"
    assert result["ambiguous"] is True
    assert len(result["candidates"]) == 2
    assert result["sources"] == []
    assert "метод getConditionExpression" in result["answer"]


def test_b6_uses_previous_jdk_turn_not_board(tmp_path: Path) -> None:
    base = tmp_path / "sessions"
    sid = "d25-b6"
    session_store.ensure_session_start(sid, system=RAG_SYSTEM, base_dir=base)
    pairs = [
        (
            "А что вернёт, если миграция невозможна?",
            "false, миграция невозможна.",
        ),
        (
            "А какие методы для этого есть?",
            "validateMigration и isMigrationValid.",
        ),
        (
            "А что будет, если миграция невалидна?",
            "false, миграция невалидна.",
        ),
        (
            "Какая минимальная версия JDK нужна Flowable 8?",
            "Минимальная версия JDK — 17.",
        ),
    ]
    for user, assistant in pairs:
        session_store.append_message_event(
            sid, {"role": "user", "content": user}, base_dir=base
        )
        session_store.append_message_event(
            sid, {"role": "assistant", "content": assistant}, base_dir=base
        )

    async def llm(messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        system = str(messages[0].get("content") or "")
        if "восстанавливаешь" in system:
            return _completion(
                json.dumps(
                    {
                        "question": "На какой версии Flowable работает JDK 17?",
                        "ambiguous": True,
                        "used_turns": [7, 8],
                        "candidates": [
                            "На какой версии Flowable работает JDK 17?",
                            "На какой версии Flowable работает миграция экземпляра процесса?",
                        ],
                    },
                    ensure_ascii=False,
                )
            )
        return _completion("Минимальная версия JDK — 17 [1] «JDK 17+».")

    async def search(query: str, **kwargs: Any) -> dict[str, Any]:
        if "JDK" in query:
            chunk_id, text = "cJDK", "JDK 17+"
        else:
            chunk_id, text = "cOther", "other chunk"
        return {
            "ok": True,
            "strategy": "structural",
            "k": 5,
            "threshold": 0.3,
            "results": [
                {
                    "chunk_id": chunk_id,
                    "score": 0.9,
                    "source": "docs/oss-introduction.md",
                    "section": "Required software > JDK 17+",
                    "text": text,
                    "chars": len(text),
                }
            ],
        }

    result = _run(
        "А на какой версии это работает?",
        session_id=sid,
        base_dir=base,
        llm=llm,
        search=search,
    )
    assert result["ambiguous"] is False
    assert result["candidates"] == []
    assert "JDK" in result["restored_question"]
    assert result["decision"] == "answer"
    assert "17" in result["answer"]
    assert result["sources"] and result["sources"][0]["chunk_id"] == "cJDK"


def test_version_this_prefers_previous_jdk_question() -> None:
    history = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "Какая минимальная версия JDK нужна Flowable 8?"},
        {"role": "assistant", "content": "Минимальная версия JDK — 17."},
    ]
    assert day25_chat.prefer_previous_jdk_question(
        "А на какой версии это работает?",
        "На какой версии Flowable работает JDK 17?",
        history,
    ) == "Какая минимальная версия JDK нужна Flowable 8?"
    assert day25_chat.prefer_previous_jdk_question(
        "А какой метод его возвращает?",
        "Какой метод возвращает conditionExpression?",
        history,
    ) == "Какой метод возвращает conditionExpression?"


# --- CLI -------------------------------------------------------------------


def test_task_question_detection_does_not_hijack_rag_question() -> None:
    assert day25_chat.is_task_question("Что мы вообще делаем в этом диалоге?") is True
    assert day25_chat.is_task_question("Какая цель?") is True
    assert day25_chat.is_task_question("Какие ограничения?") is True
    assert day25_chat.is_task_question("Какие ограничения у Flowable 8?") is False


def test_normalize_session_id() -> None:
    assert day25_chat.normalize_session_id(" d25 demo ") == "d25_demo"
    generated = day25_chat.normalize_session_id("")
    assert generated


def test_cli_prints_searched_answer_and_sources(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake_run_turn(session_id, prompt, **kwargs):
        return {
            "session_id": "d25-cli",
            "turn": 2,
            "turn_kind": "rag",
            "answer": "Ответ",
            "decision": "answer",
            "sources": [{"n": 1, "chunk_id": "c1", "source": "SequenceFlow.java", "section": "conditionExpression", "score": 0.9}],
            "quotes": [],
            "restored_question": RESTORED,
            "ambiguous": False,
            "candidates": [],
            "used_turns": [1],
            "retrieval": None,
            "refusal_reason": None,
            "latency_ms": 1,
            "usage": None,
            "restoration_status": "ok",
        }

    monkeypatch.setattr(day25_chat, "run_turn", fake_run_turn)
    assert day25_chat.main(["--session-id", "d25-cli", FOLLOW]) == 0
    out = capsys.readouterr().out
    assert f"Искал: {RESTORED}" in out
    assert "Ответ: Ответ" in out
    assert "Источники: SequenceFlow.java / conditionExpression" in out


def test_cli_json_and_generated_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake_run_turn(session_id, prompt, **kwargs):
        assert session_id is None
        return {
            "session_id": "chat-new",
            "turn": 1,
            "turn_kind": "rag",
            "answer": "Ответ",
            "decision": "answer",
            "sources": [],
            "quotes": [],
            "restored_question": prompt,
            "ambiguous": False,
            "candidates": [],
            "used_turns": [],
            "retrieval": None,
            "refusal_reason": None,
            "latency_ms": 1,
            "usage": None,
            "restoration_status": "skipped_first",
        }

    monkeypatch.setattr(day25_chat, "run_turn", fake_run_turn)
    assert day25_chat.main(["--json", "вопрос"]) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["session_id"] == "chat-new"
    assert payload["restored_question"] == "вопрос"


def test_cli_error_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def failing(session_id, prompt, **kwargs):
        raise RuntimeError("нет соединения")

    monkeypatch.setattr(day25_chat, "run_turn", failing)
    assert day25_chat.main(["вопрос"]) == 1
    captured = capsys.readouterr()
    assert "Ошибка" in captured.err
    assert "нет соединения" in captured.err
