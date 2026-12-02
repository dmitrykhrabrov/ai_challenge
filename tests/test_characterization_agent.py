"""Characterization: текущее поведение ``run_agent`` до переноса кода.

Фиксируем сборку messages (system + заметка + история), порядок вызовов и
SSE-событий, формат ``tool_trace``/``llm_steps``, лимиты цикла и структуру
результата. Тесты не подменяют внутренние модули, поэтому проходят и до, и
после разделения ``app/agent.py``.
"""

from __future__ import annotations

import hashlib
import json
import unittest
from typing import Any
from unittest import mock

import pytest

from app.agent import DEFAULT_SYSTEM, AgentResult, LlmStep, ToolTrace, run_agent
from app.config import (
    AGENT_CONTEXT_MODE,
    AGENT_KEEP_LAST,
    AGENT_MAX_SAME_TOOL_CALLS,
    AGENT_SUMMARIZE_EVERY,
    CONTEXT_WINDOW,
    DEFAULT_REASONING_EFFORT,
)
from app.mcp_hub import ServerTools
from app.tools import HANDLERS, TOOL_SCHEMAS

pytestmark = pytest.mark.unit

SYSTEM_HASH = "106d7b07ab8cefe2963e7c4f36f45147242039b78c9ed339979875d82472409b"
USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


def _result(
    content: str | None = None,
    *,
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, int] | None = None,
    model: str = "deepseek-flash",
    finish_reason: str = "stop",
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "model": model,
        "usage": usage or dict(USAGE),
        "choices": [{"finish_reason": finish_reason, "message": message}],
    }


def _call(call_id: str, name: str, arguments: Any) -> dict[str, Any]:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": raw},
    }


class FakeLLM:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[list[dict[str, Any]], dict[str, Any]]] = []

    async def __call__(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        self.requests.append(([dict(message) for message in messages], dict(kwargs)))
        if not self.responses:
            raise AssertionError("лишний вызов LLM")
        return self.responses.pop(0)


class StubHub:
    """Только то, что нужно run_agent: servers и заметка."""

    def __init__(self, servers: list[ServerTools] | None = None, note: str = "") -> None:
        self.servers = servers or []
        self.note = note

    def servers_note(self) -> str:
        return self.note

    def is_available(self, server_id: str) -> bool:
        return True


def _events(calls: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [name for name, _payload in calls]


class PromptCharacterizationTest(unittest.TestCase):
    def test_default_system_text_is_frozen(self) -> None:
        self.assertEqual(len(DEFAULT_SYSTEM), 2788)
        self.assertEqual(
            hashlib.sha256(DEFAULT_SYSTEM.encode("utf-8")).hexdigest(),
            SYSTEM_HASH,
        )

    def test_agent_result_defaults(self) -> None:
        result = AgentResult(answer="x", messages=[])
        self.assertEqual(result.answer, "x")
        self.assertEqual(result.tool_trace, [])
        self.assertEqual(result.llm_steps, [])
        self.assertEqual(result.iterations, 0)
        self.assertEqual(result.stopped_reason, "final")
        self.assertIsNone(result.model)
        self.assertEqual(result.usage_total, {})
        self.assertEqual(result.model_time_ms, 0.0)
        self.assertEqual(result.wall_time_ms, 0.0)
        self.assertEqual(result.cost_total, {})
        self.assertIsNone(result.session_id)
        self.assertEqual(result.context, {})


class AgentPromptTest(unittest.TestCase):
    """День 21: промпт и реестр знают про поиск по индексу документов."""

    def test_search_contract_in_system_prompt(self) -> None:
        for token in (
            "search_documents",
            "chunk_id",
            "section",
            "embedding_unavailable",
            "в корпусе не найдено",
        ):
            self.assertIn(token, DEFAULT_SYSTEM)
        self.assertIn("include_full_text=true", DEFAULT_SYSTEM)
        self.assertIn("не по превью", DEFAULT_SYSTEM)

    def test_day21_source_citation_rules(self) -> None:
        """fix-1: цитаты только из results последнего поиска и лимит вызовов."""
        self.assertIn("results последнего поиска", DEFAULT_SYSTEM)
        self.assertIn("chunk_id подписывай ровно его section", DEFAULT_SYSTEM)
        self.assertIn("не называй файлы и разделы вне results", DEFAULT_SYSTEM)
        self.assertIn("read_local_text", DEFAULT_SYSTEM)
        self.assertIn("summary.md", DEFAULT_SYSTEM)
        self.assertIn("manifest.json", DEFAULT_SYSTEM)
        self.assertIn("не больше двух раз на вопрос", DEFAULT_SYSTEM)
        self.assertIn("третий и дальнейшие запрещены", DEFAULT_SYSTEM)
        self.assertIn("в найденных чанках этого нет", DEFAULT_SYSTEM)
        self.assertIn("При ok: false", DEFAULT_SYSTEM)
        self.assertNotIn("Process.java", DEFAULT_SYSTEM)

    def test_search_documents_registered(self) -> None:
        names = [schema["function"]["name"] for schema in TOOL_SCHEMAS]
        self.assertIn("search_documents", names)
        self.assertIn("search_documents", HANDLERS)
        schema = next(
            item for item in TOOL_SCHEMAS if item["function"]["name"] == "search_documents"
        )
        parameters = schema["function"]["parameters"]
        self.assertEqual(set(parameters["properties"]), {"query", "k", "strategy"})
        self.assertEqual(parameters["required"], ["query"])


class MessageAssemblyCharacterizationTest(unittest.IsolatedAsyncioTestCase):
    async def test_system_then_note_then_history(self) -> None:
        note = "MCP-серверы: git — работает."
        hub = StubHub([ServerTools("git", True, "установлено", [])], note=note)
        llm = FakeLLM([_result("готово")])
        progress: list[tuple[str, dict[str, Any]]] = []

        with mock.patch("app.agent.chat_completion_messages", llm):
            result = await run_agent(
                "Что нового?",
                history=[
                    {"role": "system", "content": "основной system"},
                    {"role": "user", "content": "старый вопрос"},
                    {"role": "assistant", "content": "старый ответ"},
                ],
                mcp_hub=hub,  # type: ignore[arg-type]
                on_progress=lambda event, payload: progress.append((event, payload)),
            )

        request_messages, kwargs = llm.requests[0]
        self.assertEqual(
            request_messages,
            [
                {"role": "system", "content": "основной system"},
                {"role": "system", "content": note},
                {"role": "user", "content": "старый вопрос"},
                {"role": "assistant", "content": "старый ответ"},
                {"role": "user", "content": "Что нового?"},
            ],
        )
        self.assertEqual(kwargs["tool_choice"], "auto")
        self.assertEqual(kwargs["reasoning_effort"], DEFAULT_REASONING_EFFORT)
        self.assertEqual(kwargs["temperature"], 0.2)
        self.assertEqual(
            [tool["function"]["name"] for tool in kwargs["tools"]],
            [tool["function"]["name"] for tool in TOOL_SCHEMAS],
        )

        self.assertEqual(_events(progress), ["llm_start", "llm_done", "done"])
        self.assertEqual(progress[0][1], {"iteration": 1, "phase": "request"})
        self.assertEqual(progress[1][1]["iteration"], 1)
        self.assertEqual(progress[1][1]["step_kind"], "final")
        self.assertEqual(progress[1][1]["model"], "deepseek-flash")
        self.assertEqual(progress[1][1]["usage"], USAGE)
        self.assertEqual(progress[1][1]["tool_names"], [])
        self.assertGreaterEqual(progress[1][1]["duration_ms"], 0)
        done = progress[2][1]
        self.assertEqual(done["stopped_reason"], "final")
        self.assertEqual(done["iterations"], 1)
        self.assertEqual(done["tools"], 0)
        self.assertIsNone(done["session_id"])
        self.assertEqual(done["usage_total"], USAGE)
        self.assertEqual(done["context"]["mode"], AGENT_CONTEXT_MODE)
        self.assertEqual(done["context"]["keep_last"], AGENT_KEEP_LAST)
        self.assertEqual(done["context"]["summarize_every"], AGENT_SUMMARIZE_EVERY)
        self.assertEqual(done["context"]["window"], CONTEXT_WINDOW)
        self.assertFalse(done["context"]["compressed"])

        self.assertEqual(result.answer, "готово")
        self.assertEqual(
            result.messages,
            request_messages + [{"role": "assistant", "content": "готово"}],
        )
        self.assertEqual(result.tool_trace, [])
        self.assertEqual(len(result.llm_steps), 1)
        step = result.llm_steps[0]
        self.assertIsInstance(step, LlmStep)
        self.assertEqual(step.iteration, 1)
        self.assertEqual(step.kind, "final")
        self.assertEqual(step.model, "deepseek-flash")
        self.assertEqual(step.usage, USAGE)
        self.assertEqual(step.tool_names, [])
        self.assertIn("usd", step.cost)
        self.assertIn("rub", step.cost)
        self.assertEqual(result.iterations, 1)
        self.assertEqual(result.stopped_reason, "final")
        self.assertEqual(result.model, "deepseek-flash")
        self.assertEqual(result.usage_total, USAGE)
        self.assertGreaterEqual(result.model_time_ms, 0.0)
        self.assertGreaterEqual(result.wall_time_ms, 0.0)
        self.assertEqual(result.cost_total, done["cost_total"])
        self.assertIsNone(result.session_id)
        self.assertEqual(result.context["mode"], AGENT_CONTEXT_MODE)

    async def test_note_goes_first_when_history_has_no_system(self) -> None:
        note = "MCP-серверы: git — работает."
        hub = StubHub([ServerTools("git", True, "установлено", [])], note=note)
        llm = FakeLLM([_result("ок")])
        with mock.patch("app.agent.chat_completion_messages", llm):
            await run_agent(
                "новый",
                history=[{"role": "user", "content": "старый"}],
                mcp_hub=hub,  # type: ignore[arg-type]
            )
        self.assertEqual(
            llm.requests[0][0],
            [
                {"role": "system", "content": note},
                {"role": "user", "content": "старый"},
                {"role": "user", "content": "новый"},
            ],
        )

    async def test_tools_disabled_has_no_note_and_no_tools(self) -> None:
        hub = StubHub([ServerTools("git", True, "установлено", [])], note="не должна попасть")
        llm = FakeLLM([_result("текст")])
        progress: list[tuple[str, dict[str, Any]]] = []
        with mock.patch("app.agent.chat_completion_messages", llm):
            result = await run_agent(
                "просто текст",
                history=[{"role": "system", "content": "system"}],
                tools_enabled=False,
                mcp_hub=hub,  # type: ignore[arg-type]
                on_progress=lambda event, payload: progress.append((event, payload)),
            )
        request_messages, kwargs = llm.requests[0]
        self.assertEqual(
            request_messages,
            [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "просто текст"},
            ],
        )
        self.assertIsNone(kwargs["tools"])
        self.assertIsNone(kwargs["tool_choice"])
        self.assertEqual(result.answer, "текст")
        self.assertEqual(_events(progress), ["llm_start", "llm_done", "done"])


class ToolExecutionCharacterizationTest(unittest.IsolatedAsyncioTestCase):
    async def test_two_tool_calls_rewrite_args_and_keep_trace(self) -> None:
        calls = [
            _call("c1", "calculator", {"expression": "2+2"}),
            _call("c2", "save_memory", {"layer": "working", "key": "цель", "value": "сдать"}),
        ]
        llm = FakeLLM([_result(tool_calls=calls, finish_reason="tool_calls"), _result("Итог")])
        progress: list[tuple[str, dict[str, Any]]] = []
        saved: dict[str, Any] = {}

        def fake_save_memory(layer, key, value, session_id="", role=""):
            saved.update(
                layer=layer,
                key=key,
                value=value,
                session_id=session_id,
                role=role,
            )
            return {"ok": True, "key": key}

        with mock.patch("app.agent.chat_completion_messages", llm):
            with mock.patch.dict(HANDLERS, {"save_memory": fake_save_memory}):
                result = await run_agent(
                    "Посчитай и запомни",
                    history=[{"role": "system", "content": "system"}],
                    on_progress=lambda event, payload: progress.append((event, payload)),
                )

        self.assertEqual(
            saved,
            {
                "layer": "working",
                "key": "цель",
                "value": "сдать",
                "session_id": "",
                "role": "",
            },
        )
        self.assertEqual(len(result.tool_trace), 2)
        first, second = result.tool_trace
        self.assertIsInstance(first, ToolTrace)
        self.assertEqual(first.name, "calculator")
        self.assertEqual(first.arguments, {"expression": "2+2"})
        self.assertEqual(
            first.result,
            {"ok": True, "expression": "2+2", "result": 4},
        )
        self.assertGreaterEqual(first.duration_ms, 0.0)
        self.assertEqual(second.name, "save_memory")
        self.assertEqual(
            second.arguments,
            {
                "layer": "working",
                "key": "цель",
                "value": "сдать",
                "session_id": "",
                "role": "",
            },
        )
        self.assertEqual(second.result, {"ok": True, "key": "цель"})
        self.assertGreaterEqual(second.duration_ms, 0.0)

        self.assertEqual(
            _events(progress),
            [
                "llm_start",
                "llm_done",
                "tool_call",
                "tool_done",
                "tool_call",
                "tool_done",
                "llm_start",
                "llm_done",
                "done",
            ],
        )
        self.assertEqual(progress[2][1], {"name": "calculator", "arguments": {"expression": "2+2"}})
        self.assertEqual(progress[3][1]["name"], "calculator")
        self.assertIs(progress[3][1]["ok"], True)
        self.assertEqual(
            progress[4][1],
            {
                "name": "save_memory",
                "arguments": {
                    "layer": "working",
                    "key": "цель",
                    "value": "сдать",
                    "session_id": "",
                    "role": "",
                },
            },
        )
        self.assertEqual(progress[1][1]["step_kind"], "tools")
        self.assertEqual(progress[1][1]["tool_names"], ["calculator", "save_memory"])
        self.assertEqual(progress[7][1]["step_kind"], "final")
        self.assertEqual(progress[8][1]["iterations"], 2)
        self.assertEqual(progress[8][1]["tools"], 2)

        roles = [message["role"] for message in result.messages]
        self.assertEqual(roles, ["system", "user", "assistant", "tool", "tool", "assistant"])
        assistant_with_tools = result.messages[2]
        self.assertEqual(assistant_with_tools["tool_calls"], calls)
        tool_one, tool_two = result.messages[3], result.messages[4]
        self.assertEqual(tool_one["tool_call_id"], "c1")
        self.assertEqual(tool_one["name"], "calculator")
        self.assertEqual(json.loads(tool_one["content"]), first.result)
        self.assertEqual(tool_two["tool_call_id"], "c2")
        self.assertEqual(tool_two["name"], "save_memory")
        self.assertEqual(json.loads(tool_two["content"]), second.result)

        self.assertEqual(result.answer, "Итог")
        self.assertEqual(result.iterations, 2)
        self.assertEqual(result.stopped_reason, "final")
        self.assertEqual([step.kind for step in result.llm_steps], ["tools", "final"])
        self.assertEqual(
            [step.tool_names for step in result.llm_steps],
            [["calculator", "save_memory"], []],
        )
        self.assertEqual(result.usage_total, {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30})

        second_request = llm.requests[1][0]
        self.assertEqual(second_request[-3]["role"], "assistant")
        self.assertEqual(second_request[-2]["role"], "tool")
        self.assertEqual(second_request[-1]["role"], "tool")

    async def test_repeated_same_tool_stops_after_limit(self) -> None:
        calls = [_call("c1", "calculator", {"expression": "2+2"})]
        llm = FakeLLM([_result(tool_calls=calls, finish_reason="tool_calls")] * 10)
        with mock.patch("app.agent.chat_completion_messages", llm):
            result = await run_agent(
                "повторяй",
                history=[{"role": "system", "content": "system"}],
            )
        self.assertEqual(result.stopped_reason, "repeated_tool")
        self.assertEqual(
            result.answer,
            "Остановлено: tool `calculator` с теми же аргументами "
            f"повторяется > {AGENT_MAX_SAME_TOOL_CALLS} раз.",
        )
        self.assertEqual(result.iterations, AGENT_MAX_SAME_TOOL_CALLS + 1)
        self.assertEqual(len(result.tool_trace), AGENT_MAX_SAME_TOOL_CALLS)
        self.assertEqual(len(result.llm_steps), AGENT_MAX_SAME_TOOL_CALLS + 1)
        self.assertEqual(len(llm.requests), AGENT_MAX_SAME_TOOL_CALLS + 1)

    async def test_max_iterations_answer_and_stopped_reason(self) -> None:
        counter = {"n": 0}

        async def fake(messages, **kwargs):
            counter["n"] += 1
            call = _call(f"c{counter['n']}", "calculator", {"expression": f"{counter['n']}+0"})
            return _result(tool_calls=[call], finish_reason="tool_calls")

        with mock.patch("app.agent.chat_completion_messages", fake):
            result = await run_agent(
                "долго",
                history=[{"role": "system", "content": "system"}],
                max_iterations=2,
            )
        self.assertEqual(result.stopped_reason, "max_iterations")
        self.assertEqual(
            result.answer,
            "Достигнут лимит итераций (2). "
            "Частичный контекст собран в tool_trace; финальный текст модель не успела отдать.",
        )
        self.assertEqual(result.iterations, 2)
        self.assertEqual(len(result.tool_trace), 2)
        self.assertEqual(len(result.llm_steps), 2)

    async def test_bad_arguments_become_empty_dict_and_empty_answer(self) -> None:
        calls = [
            _call("c1", "calculator", "не json"),
            _call("c2", "calculator", "[1, 2]"),
        ]
        llm = FakeLLM([_result(tool_calls=calls, finish_reason="tool_calls"), _result("   ")])
        with mock.patch("app.agent.chat_completion_messages", llm):
            result = await run_agent(
                "битые аргументы",
                history=[{"role": "system", "content": "system"}],
            )
        self.assertEqual([item.arguments for item in result.tool_trace], [{}, {}])
        for item in result.tool_trace:
            self.assertIs(item.result["ok"], False)
            self.assertTrue(
                item.result["error"].startswith("Аргументы не подошли к calculator:")
            )
            self.assertEqual(item.result["arguments"], {})
        self.assertEqual(result.answer, "(пустой ответ модели)")
        self.assertEqual(result.messages[-1], {"role": "assistant", "content": "   "})


if __name__ == "__main__":
    unittest.main()
