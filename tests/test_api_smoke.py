"""Characterization/smoke HTTP-API до разделения ``app/main.py`` на роутеры.

Смысл: заморозить URL, методы, коды ответов и форму JSON всех маршрутов,
которые сейчас объявлены в ``app/main.py`` (22 маршрута), плюс статику и
отдачу ``index.html``.

Тест не ходит в сеть и не поднимает lifespan: ``TestClient`` создаётся без
``with``, поэтому MCP-хаб и планировщик не стартуют. LLM, лог usage и
доменные хранилища подменены/уведены в ``tmp_path``.

Патчи применяются ко всем модулям HTTP-слоя, где встречается имя, поэтому
тест одинаково работает и до, и после переноса роутеров из ``app/main.py``
в ``app/api/routes/*``.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app import day10, memory, profile, session_store, usage_debug
from app.agent import AgentResult, LlmStep, ToolTrace
from app.config import AGENT_SESSION_ID, DEFAULT_REASONING_EFFORT

pytestmark = pytest.mark.unit

# Модули, в которых может жить ссылка на зависимость HTTP-слоя: до переноса это
# app.main, после — app.api.routes.*. Отсутствующие модули пропускаются.
HTTP_MODULES = (
    "app.main",
    "app.api.routes.agent",
    "app.api.routes.chat",
    "app.api.routes.sessions",
    "app.api.routes.profiles",
    "app.api.routes.memory",
    "app.api.routes.meta",
)
SOURCE_MODULES = ("app.agent", "app.deepseek_client", "app.usage_debug")

RAW_CHAT = {
    "model": "deepseek-flash",
    "usage": {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "prompt_cache_hit_tokens": 0,
        "prompt_cache_miss_tokens": 10,
    },
    "choices": [
        {"finish_reason": "stop", "message": {"role": "assistant", "content": "ответ"}}
    ],
}

ROUTE_TABLE = {
    ("GET", "/health"),
    ("GET", "/"),
    ("GET", "/api/meta"),
    ("GET", "/api/sessions"),
    ("GET", "/api/sessions/search"),
    ("POST", "/api/memory/clear"),
    ("GET", "/api/profiles"),
    ("GET", "/api/profiles/{profile_id}"),
    ("POST", "/api/profiles"),
    ("GET", "/api/session/{session_id}/profile"),
    ("POST", "/api/session/{session_id}/profile"),
    ("POST", "/api/session/new"),
    ("GET", "/api/room"),
    ("POST", "/api/room/reset"),
    ("GET", "/api/session/{session_id}"),
    ("POST", "/api/session/{session_id}/reset"),
    ("POST", "/chat"),
    ("POST", "/chat/text"),
    ("POST", "/agent"),
    ("POST", "/agent/text"),
    ("POST", "/agent/stream"),
    ("POST", "/rag/ask"),
    ("GET", "/rag"),
    # День 25: чат с RAG, история и страница.
    ("POST", "/rag/chat"),
    ("GET", "/rag/chat/history"),
    ("GET", "/chat-rag"),
}

AGENT_RESPONSE_KEYS = {
    "answer",
    "model",
    "iterations",
    "stopped_reason",
    "session_id",
    "usage_total",
    "model_time_ms",
    "wall_time_ms",
    "cost_total",
    "context",
    "llm_steps",
    "tool_trace",
}

# Служебные маршруты FastAPI: их наличие не входит в контракт приложения.
DOCS_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


# --- подмена зависимостей -------------------------------------------------


def patch_name(monkeypatch: pytest.MonkeyPatch, name: str, value: Any) -> list[str]:
    """Подменить имя во всех модулях HTTP-слоя и в модуле-источнике.

    Так патч переживает перенос обработчика из ``app.main`` в роутер: список
    целей вычисляется по факту наличия атрибута, а не по жёсткому адресу.
    """
    patched: list[str] = []
    for module_name in (*HTTP_MODULES, *SOURCE_MODULES):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
            patched.append(module_name)
    assert patched, f"нет модуля с атрибутом {name}: патч некуда применить"
    return patched


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Приложение без lifespan и с файловыми хранилищами в tmp_path."""
    sessions = tmp_path / "sessions"
    profiles_root = tmp_path / "memory" / "profiles"
    memory_root = tmp_path / "memory"

    def profile_root(base_dir: Path | None = None) -> Path:
        profiles_root.mkdir(parents=True, exist_ok=True)
        return profiles_root

    def memory_root_path(base_dir: Path | None = None) -> Path:
        memory_root.mkdir(parents=True, exist_ok=True)
        return memory_root

    monkeypatch.setattr(session_store, "AGENT_SESSION_DIR", str(sessions))
    monkeypatch.setattr(day10, "AGENT_SESSION_DIR", str(sessions))
    monkeypatch.setattr(profile, "_root", profile_root)
    monkeypatch.setattr(memory, "_root", memory_root_path)
    monkeypatch.setattr(usage_debug, "log_llm_usage", lambda *args, **kwargs: None)

    client = TestClient(main_module.app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture()
def fake_chat(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Фейковый вызов DeepSeek: без сети, payload как у настоящего ответа."""
    state: dict[str, Any] = {"raw": dict(RAW_CHAT), "error": None, "calls": []}

    async def chat_completion(prompt: str, **kwargs: Any) -> dict[str, Any]:
        state["calls"].append({"prompt": prompt, **kwargs})
        if state["error"] is not None:
            raise state["error"]
        return state["raw"]

    patch_name(monkeypatch, "chat_completion", chat_completion)
    return state


def _agent_result(answer: str = "ответ") -> AgentResult:
    return AgentResult(
        answer=answer,
        messages=[],
        iterations=2,
        stopped_reason="final",
        model="deepseek-flash",
        usage_total={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        model_time_ms=10.4,
        wall_time_ms=20.6,
        cost_total={"usd": 0.0001, "rub": 0.01},
        session_id=AGENT_SESSION_ID,
        context={"tape": {"mode": "memory_layers"}},
        llm_steps=[
            LlmStep(
                iteration=1,
                kind="tools",
                model="deepseek-flash",
                duration_ms=3.6,
                usage={"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
                tool_names=["now"],
                cost={"usd": 0.0},
            )
        ],
        tool_trace=[
            ToolTrace(name="now", arguments={"x": 1}, result={"ok": True}, duration_ms=12.4)
        ],
    )


class Runner:
    """Подмена ``run_agent``: запоминает аргументы и умеет отдавать ошибку."""

    def __init__(self, *, result: AgentResult | None = None, error: Exception | None = None):
        self.result = result or _agent_result()
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, prompt: str, **kwargs: Any) -> AgentResult:
        self.calls.append({"prompt": prompt, **kwargs})
        if self.error is not None:
            raise self.error
        progress = kwargs.get("on_progress")
        if progress is not None:
            progress("llm", {"iteration": 1, "kind": "tools", "tool_names": ["now"]})
        return self.result


@pytest.fixture()
def fake_runner(monkeypatch: pytest.MonkeyPatch) -> Runner:
    runner = Runner()
    patch_name(monkeypatch, "run_agent", runner)
    return runner


def _iter_routes(routes: Any):
    """Обойти дерево маршрутов: FastAPI может включать роутеры вложенно."""
    for route in routes:
        original = getattr(route, "original_router", None)
        if original is not None:
            yield from _iter_routes(original.routes)
        else:
            yield route


def _route_table(application: Any) -> set[tuple[str, str]]:
    table: set[tuple[str, str]] = set()
    for route in _iter_routes(application.routes):
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods or path in DOCS_PATHS:
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            table.add((method.upper(), path))
    return table


def _sse_events(text: str) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    for block in text.strip().split("\n\n"):
        lines = [line for line in block.splitlines() if line]
        if not lines:
            continue
        name = next(line[len("event: ") :] for line in lines if line.startswith("event: "))
        data = next(line[len("data: ") :] for line in lines if line.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


def test_route_table_frozen(client: TestClient) -> None:
    """Пути и методы не должны измениться при переносе в роутеры."""
    assert _route_table(main_module.app) == ROUTE_TABLE


# --- статика и index.html -------------------------------------------------


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ui_index(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    index = Path(main_module.STATIC_DIR) / "index.html"
    assert response.text == index.read_text(encoding="utf-8")


def test_static_index(client: TestClient) -> None:
    response = client.get("/static/index.html")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<html" in response.text.lower()


def test_static_missing_file(client: TestClient) -> None:
    response = client.get("/static/no-such-file.js")
    assert response.status_code == 404


def test_unknown_path(client: TestClient) -> None:
    response = client.get("/no-such-route")
    assert response.status_code == 404


# --- день 22: RAG ---------------------------------------------------------


def test_rag_page_hooks(client: TestClient) -> None:
    response = client.get("/rag")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    text = response.text
    for marker in (
        'id="prompt"',
        'id="send"',
        'id="modeRag"',
        'id="modeNoRag"',
        'id="decision"',
        'id="sources"',
        'id="reqStats"',
        "status-line",
    ):
        assert marker in text


def test_rag_ask_validation(client: TestClient) -> None:
    assert client.post("/rag/ask", json={"prompt": "x", "mode": "bad"}).status_code == 422
    assert client.post("/rag/ask", json={"mode": "rag"}).status_code == 422
    assert client.post("/rag/ask", json={"prompt": "", "mode": "rag"}).status_code == 422


def test_session_anketa_removed(client: TestClient) -> None:
    session_id = client.post("/api/session/new").json()["session_id"]
    response = client.post(f"/api/session/{session_id}/anketa", json={"skip": True})
    assert response.status_code == 404


# --- служебные ------------------------------------------------------------


def test_api_meta(client: TestClient) -> None:
    response = client.get("/api/meta")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "model",
        "usd_rub_rate",
        "tools_ring",
        "default_session_id",
        "context_mode",
        "keep_last",
        "summarize_every",
        "context_window",
        "tape_windows",
    }
    assert response.json()["tools_ring"] == 5
    windows = body["tape_windows"]
    assert isinstance(windows, list) and windows
    for item in windows:
        assert set(item) == {"id", "label", "window"}


# --- сессии ---------------------------------------------------------------


def test_sessions_list_empty(client: TestClient) -> None:
    response = client.get("/api/sessions")
    assert response.status_code == 200
    assert response.json() == {"sessions": []}


def test_sessions_search(client: TestClient) -> None:
    response = client.get("/api/sessions/search", params={"q": "пр"})
    assert response.status_code == 200
    assert response.json() == {"q": "пр", "count": 0, "hits": []}


def test_session_new(client: TestClient) -> None:
    response = client.post("/api/session/new")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "session_id", "role"}
    assert body["status"] == "ok"
    assert body["role"] == ""
    assert body["session_id"].startswith("chat-")


def test_session_new_with_role(client: TestClient) -> None:
    response = client.post("/api/session/new", json={"role": "analyst"})
    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "analyst"
    view = client.get(f"/api/session/{body['session_id']}")
    assert view.status_code == 200
    events = view.json()["events"]
    assert [event["type"] for event in events] == ["agent_role"]


def test_session_get_shape(client: TestClient) -> None:
    session_id = client.post("/api/session/new").json()["session_id"]
    response = client.get(f"/api/session/{session_id}")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "session_id",
        "path",
        "event_count",
        "preview",
        "stats",
        "context_summary",
        "events",
        "messages",
    }
    assert body["event_count"] == 0
    assert body["context_summary"] is None
    assert set(body["stats"]) >= {
        "turns",
        "tool_calls",
        "llm_calls",
        "compress_calls",
        "message_counts",
        "usage_total",
        "cost_total",
    }
    assert body["events"] == []
    assert body["messages"] == []


def test_session_reset(client: TestClient) -> None:
    session_id = client.post("/api/session/new").json()["session_id"]
    response = client.post(f"/api/session/{session_id}/reset")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "session_id": session_id}
    assert client.get(f"/api/session/{session_id}").json()["event_count"] == 0


# --- профили --------------------------------------------------------------


def test_profiles_list(client: TestClient) -> None:
    response = client.get("/api/profiles")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"profiles"}
    assert len(body["profiles"]) >= 2
    for item in body["profiles"]:
        assert {"id", "title", "style", "format", "tone", "constraints", "notes"} <= set(item)


def test_profile_upsert_then_get(client: TestClient) -> None:
    created = client.post("/api/profiles", json={"profile_id": "smoke", "title": "Смоук"})
    assert created.status_code == 200
    body = created.json()
    assert set(body) == {"ok", "profile"}
    assert body["ok"] is True
    assert body["profile"]["id"] == "smoke"
    assert body["profile"]["title"] == "Смоук"

    fetched = client.get("/api/profiles/smoke")
    assert fetched.status_code == 200
    view = fetched.json()
    assert {"id", "title", "style", "format", "tone", "constraints", "notes", "preview"} == set(
        view
    )
    assert view["id"] == "smoke"
    assert view["preview"].startswith("[PROFILE]")


def test_profile_get_missing(client: TestClient) -> None:
    response = client.get("/api/profiles/ghost")
    assert response.status_code == 404
    assert response.json() == {"detail": "нет профиля"}


def test_profile_upsert_validation(client: TestClient) -> None:
    response = client.post("/api/profiles", json={"profile_id": ""})
    assert response.status_code == 422


def test_session_profile_bind_and_unbind(client: TestClient) -> None:
    session_id = client.post("/api/session/new").json()["session_id"]
    client.post("/api/profiles", json={"profile_id": "bound"})

    empty = client.get(f"/api/session/{session_id}/profile")
    assert empty.status_code == 200
    assert empty.json() == {"profile_id": "", "profile": None, "preview": ""}

    bound = client.post(
        f"/api/session/{session_id}/profile", json={"profile_id": "bound"}
    )
    assert bound.status_code == 200
    assert bound.json()["ok"] is True

    view = client.get(f"/api/session/{session_id}/profile")
    assert view.status_code == 200
    body = view.json()
    assert set(body) == {"profile_id", "profile", "preview"}
    assert body["profile_id"] == "bound"
    assert body["profile"]["id"] == "bound"
    assert body["preview"].startswith("[PROFILE]")

    unbound = client.post(f"/api/session/{session_id}/profile", json={"profile_id": ""})
    assert unbound.status_code == 200
    assert unbound.json()["ok"] is True
    assert client.get(f"/api/session/{session_id}/profile").json()["profile_id"] == ""


# --- память и комната -----------------------------------------------------


def test_memory_clear_long(client: TestClient) -> None:
    response = client.post("/api/memory/clear", json={"layer": "long"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "layer": "long"}


def test_memory_clear_tape(client: TestClient) -> None:
    session_id = client.post("/api/session/new").json()["session_id"]
    response = client.post(
        "/api/memory/clear", json={"layer": "tape", "session_id": session_id}
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "layer": "tape", "kept": 0}


def test_memory_clear_tape_without_chat(client: TestClient) -> None:
    response = client.post("/api/memory/clear", json={"layer": "tape"})
    assert response.status_code == 400
    assert response.json() == {"detail": "нет чата"}


def test_memory_clear_invalid_layer(client: TestClient) -> None:
    response = client.post("/api/memory/clear", json={"layer": "nope"})
    assert response.status_code == 422


def test_room_get_and_reset(client: TestClient) -> None:
    response = client.get("/api/room")
    assert response.status_code == 200
    assert response.json() == {"count": 0, "messages": []}

    reset = client.post("/api/room/reset")
    assert reset.status_code == 200
    assert reset.json() == {"status": "ok"}
    assert client.get("/api/room").json() == {"count": 0, "messages": []}


# --- /chat ----------------------------------------------------------------


def test_chat_shape(client: TestClient, fake_chat: dict[str, Any]) -> None:
    response = client.post("/chat", json={"prompt": "привет"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "answer",
        "model",
        "usage",
        "finish_reason",
        "reasoning_effort",
        "request",
        "cost",
    }
    assert body["answer"] == "ответ"
    assert body["model"] == "deepseek-flash"
    assert body["usage"] == RAW_CHAT["usage"]
    assert body["finish_reason"] == "stop"
    assert body["reasoning_effort"] == DEFAULT_REASONING_EFFORT
    assert body["request"] == {
        "prompt": "привет",
        "reasoning_effort": DEFAULT_REASONING_EFFORT,
    }
    assert {"usd", "rub", "peak", "rates_per_1m"} <= set(body["cost"])
    assert fake_chat["calls"][0]["prompt"] == "привет"


def test_chat_text(client: TestClient, fake_chat: dict[str, Any]) -> None:
    response = client.post("/chat/text", json={"prompt": "привет"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "ответ"


def test_chat_validation(client: TestClient) -> None:
    response = client.post("/chat", json={"prompt": ""})
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (ValueError("нет ключа"), 502, "нет ключа"),
        (RuntimeError("boom"), 500, "boom"),
        (httpx.ConnectError("нет сети"), 502, None),
    ],
)
def test_chat_error_mapping(
    client: TestClient,
    fake_chat: dict[str, Any],
    error: Exception,
    status: int,
    detail: str | None,
) -> None:
    fake_chat["error"] = error
    response = client.post("/chat", json={"prompt": "привет"})
    assert response.status_code == status
    if detail is not None:
        assert response.json() == {"detail": detail}
    else:
        assert response.json()["detail"].startswith("Сеть/TLS до DeepSeek")


def test_chat_upstream_status_mapping(
    client: TestClient, fake_chat: dict[str, Any]
) -> None:
    request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    response = httpx.Response(429, text="rate limited", request=request)
    fake_chat["error"] = httpx.HTTPStatusError("boom", request=request, response=response)
    result = client.post("/chat", json={"prompt": "привет"})
    assert result.status_code == 429
    assert result.json() == {"detail": "DeepSeek API error: rate limited"}


# --- /agent ---------------------------------------------------------------


def test_agent_shape(client: TestClient, fake_runner: Runner) -> None:
    response = client.post("/agent", json={"prompt": "привет"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == AGENT_RESPONSE_KEYS
    assert body["answer"] == "ответ"
    assert body["iterations"] == 2
    assert body["stopped_reason"] == "final"
    assert body["session_id"] == AGENT_SESSION_ID
    assert body["usage_total"] == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
    }
    assert body["model_time_ms"] == 10
    assert body["wall_time_ms"] == 21
    assert body["cost_total"] == {"usd": 0.0001, "rub": 0.01}
    assert body["context"] == {"tape": {"mode": "memory_layers"}}
    assert body["llm_steps"] == [
        {
            "iteration": 1,
            "kind": "tools",
            "model": "deepseek-flash",
            "duration_ms": 4,
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            "tool_names": ["now"],
            "cost": {"usd": 0.0},
        }
    ]
    assert body["tool_trace"] == [
        {
            "name": "now",
            "arguments": {"x": 1},
            "result": {"ok": True},
            "duration_ms": 12,
        }
    ]
    call = fake_runner.calls[0]
    assert call["prompt"] == "привет"
    assert call["session_id"] == AGENT_SESSION_ID
    assert call["mcp_hub"] is None
    assert call.get("on_progress") is None


def test_agent_session_id_and_profile_args(client: TestClient, fake_runner: Runner) -> None:
    response = client.post(
        "/agent",
        json={"prompt": "привет", "session_id": " smoke ", "profile_id": "bound"},
    )
    assert response.status_code == 200
    call = fake_runner.calls[0]
    assert call["session_id"] == "smoke"
    assert call["profile_id"] == "bound"


def test_agent_text(client: TestClient, fake_runner: Runner) -> None:
    response = client.post("/agent/text", json={"prompt": "привет"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "ответ"


def test_agent_validation(client: TestClient) -> None:
    response = client.post("/agent", json={"prompt": "привет", "max_iterations": 0})
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("error", "status"),
    [(ValueError("x"), 502), (RuntimeError("boom"), 500)],
)
def test_agent_error_mapping(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, error: Exception, status: int
) -> None:
    patch_name(monkeypatch, "run_agent", Runner(error=error))
    response = client.post("/agent", json={"prompt": "привет"})
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


def test_agent_stream(client: TestClient, fake_runner: Runner) -> None:
    response = client.post("/agent/stream", json={"prompt": "привет"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    events = _sse_events(response.text)
    assert [name for name, _ in events] == ["llm", "result"]
    assert events[0][1] == {"iteration": 1, "kind": "tools", "tool_names": ["now"]}
    assert set(events[1][1]) == AGENT_RESPONSE_KEYS
    assert events[1][1]["answer"] == "ответ"
    assert fake_runner.calls[0]["on_progress"] is not None


def test_agent_stream_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_name(monkeypatch, "run_agent", Runner(error=RuntimeError("boom")))
    response = client.post("/agent/stream", json={"prompt": "привет"})
    assert response.status_code == 200
    events = _sse_events(response.text)
    assert events == [("error", {"status": 500, "detail": "boom"})]
