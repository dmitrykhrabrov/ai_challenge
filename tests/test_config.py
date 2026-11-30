"""Юнит-тесты app.config: дефолты, переопределение env, совместимость имён.

Без сети и БД. Файл ``.env`` не читается: на время проверки дефолтов загрузка
dotenv подменяется заглушкой, а нужные переменные удаляются из окружения.
После каждого теста config перезагружается с прежним окружением.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
from unittest import mock

import pytest

from app import config

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[1]

# Переменные, которые config читает на импорте и которые удаляем для дефолтов.
CLEAN_ENV = (
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_MODEL",
    "CONTEXT_WINDOW",
    "DEEPSEEK_REASONING_EFFORT",
    "HOST",
    "PORT",
    "AGENT_MAX_ITERATIONS",
    "AGENT_MAX_SAME_TOOL_CALLS",
    "AGENT_SESSION_DIR",
    "AGENT_SESSION_ID",
    "AGENT_CONTEXT_MODE",
    "AGENT_KEEP_LAST",
    "AGENT_SUMMARIZE_EVERY",
    "TAPE_WINDOW_LITE",
    "DAY18_COLLECT_CRON",
    "DAY18_REPORT_CRON",
    "DAY18_DB_PATH",
    "USD_RUB_RATE",
    "ATLASSIAN_MODE",
    "ATLASSIAN_URL",
    "ATLASSIAN_USER",
    "TRANSACTIONS_PGHOST",
    "TRANSACTIONS_PGPORT",
    "TRANSACTIONS_PGDATABASE",
    "TRANSACTIONS_PGUSER",
    "TRANSACTIONS_PGPASSWORD",
    "DAY19_FAULT_STEP",
    "DAY20_DOWN_SERVERS",
    "DAY20_CONFIRM",
)

API_KEY_ERROR = (
    "Задайте DEEPSEEK_API_KEY в файле .env "
    "(ключ создаётся на https://platform.deepseek.com → API Keys)."
)


@pytest.fixture(autouse=True)
def _config_restored():
    """Вернуть окружение и перезагрузить config после теста."""
    env_before = dict(os.environ)
    yield
    for name in list(os.environ):
        if name not in env_before:
            del os.environ[name]
    os.environ.update(env_before)
    importlib.reload(config)


def _reload_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Удалить env и перезагрузить config без повторной загрузки .env."""
    for name in CLEAN_ENV:
        monkeypatch.delenv(name, raising=False)
    with mock.patch("dotenv.load_dotenv", lambda *args, **kwargs: None):
        importlib.reload(config)


def test_paths_and_static_dir_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_defaults(monkeypatch)

    assert config.ROOT == REPO_ROOT
    assert config.STATIC_DIR == REPO_ROOT / "app" / "static"
    assert config.STATIC_DIR.is_dir()
    assert (config.STATIC_DIR / "index.html").is_file()

    assert config.DATA_DIR == REPO_ROOT / "data"
    assert config.MEMORY_DIR == config.DATA_DIR / "memory"
    assert config.PROFILE_DIR == config.MEMORY_DIR / "profiles"
    assert config.INVARIANTS_PATH == config.DATA_DIR / "invariants.md"
    assert config.CONTRACT_DIR == config.DATA_DIR / "contract"
    assert config.CONTRACT_PROMPT_PATH == REPO_ROOT / "prompts" / "contract_analyst.md"
    assert config.CONTRACT_SAMPLE_PATH == config.CONTRACT_DIR / "sample_api.md"
    assert config.USAGE_DEBUG_PATH == config.DATA_DIR / "debug" / "llm_usage.jsonl"
    assert config.ATLASSIAN_FIXTURE_PATH == (
        config.DATA_DIR / "atlassian_fixture" / "catalog.json"
    )
    assert config.DAY19_REPORT_DIR == config.DATA_DIR / "day19"
    assert config.TRANSACTIONS_CSV_PATH == Path(
        r"C:\Users\khrabrov\Downloads\PS_20174392719_1491204439457_log.csv"
    )


def test_model_and_agent_limits_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_defaults(monkeypatch)

    assert config.DEEPSEEK_MODEL == "deepseek-flash"
    assert config.DEEPSEEK_BASE_URL == "https://api.deepseek.com"
    assert config.CONTEXT_WINDOW == 131_072
    assert config.DEFAULT_REASONING_EFFORT == "low"
    assert config.HOST == "127.0.0.1"
    assert config.PORT == 8000

    assert config.AGENT_CONTEXT_MODE == "memory_layers"
    assert config.AGENT_MAX_ITERATIONS == 8
    assert config.AGENT_MAX_SAME_TOOL_CALLS == 2
    assert config.AGENT_KEEP_LAST == 6
    assert config.AGENT_SUMMARIZE_EVERY == 10
    assert config.TAPE_WINDOW_LITE == 8192
    assert config.AGENT_SESSION_DIR == "data/sessions"
    assert config.AGENT_SESSION_ID == "default"


def test_timeouts_and_service_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_defaults(monkeypatch)

    assert config.DEEPSEEK_TIMEOUT_S == 90.0
    assert config.MCP_MAIL_HTTP_TIMEOUT_S == 30.0
    assert config.MCP_MAIL_HTTP_READ_TIMEOUT_S == 300.0
    assert config.MCP_TOOL_TIMEOUT_S == 10.0
    assert config.MCP_OPEN_TIMEOUT_S == 60.0
    assert config.MCP_LIST_TIMEOUT_S == 60.0

    assert config.TRANSACTIONS_EXPECTED_ROWS == 6_362_620
    assert config.TRANSACTIONS_STATEMENT_TIMEOUT_MS == 8_000
    assert config.TRANSACTIONS_CONNECT_TIMEOUT_S == 5

    assert config.SCHEDULER_SQLITE_TIMEOUT_S == 10.0
    assert config.SCHEDULER_TOOL_TIMEOUT_S == 10.0
    assert config.SCHEDULER_RECONNECT_S == 5.0
    assert config.SCHEDULER_ERROR_RETRY_S == 1.0

    assert config.DAY18_COLLECT_CRON == "5 1 * * *"
    assert config.DAY18_REPORT_CRON == "15 1 * * *"
    assert config.DAY19_REPORT_REL_DIR == "data/day19"
    assert config.DAY19_FAULT_STEP_ENV == "DAY19_FAULT_STEP"

    assert config.YANDEX_MAIL_MCP_URL == "https://mcp.360.yandex.net/v1/mail/mcp"
    assert config.YANDEX_MAIL_OAUTH_ENV == "YANDEX_360_MAIL_OAUTH_TOKEN"
    assert config.MCP_FILESYSTEM_NPM == (
        "@modelcontextprotocol/server-filesystem@2026.1.14"
    )
    assert config.DAY20_DOWN_SERVERS_ENV == "DAY20_DOWN_SERVERS"
    assert config.DAY20_CONFIRM_ENV == "DAY20_CONFIRM"
    assert config.DAY20_CONFIRM_AUTO_Y == "auto-y"

    assert config.ATLASSIAN_MODE == "fixture"
    assert config.ATLASSIAN_URL == ""
    assert config.ATLASSIAN_USER == "Марина"
    assert config.USD_RUB_RATE == 95.0


def test_lazy_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _reload_defaults(monkeypatch)

    assert config.pg_settings() == {
        "host": "127.0.0.1",
        "port": 5432,
        "dbname": "transactions",
        "user": "postgres",
        "password": "",
    }
    assert config.day18_db_path() == (
        config.DATA_DIR / "day18" / "scheduler.sqlite3"
    )
    assert config.day19_fault_step() == ""
    assert config.day20_down_servers() == ""
    assert config.day20_confirm() == ""


def test_tape_window_presets_and_clamp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "CONTEXT_WINDOW", 1000)
    monkeypatch.setattr(config, "TAPE_WINDOW_LITE", 400)

    assert config.tape_window_presets() == [
        {"id": "hard", "label": "Хард", "window": 1000},
        {"id": "lite", "label": "Лайт", "window": 400},
    ]

    # Лайт больше окна модели — прижимается к окну; 0 — значит окно модели.
    monkeypatch.setattr(config, "TAPE_WINDOW_LITE", 5000)
    assert config.tape_window_presets()[1]["window"] == 1000
    monkeypatch.setattr(config, "TAPE_WINDOW_LITE", 0)
    assert config.tape_window_presets()[1]["window"] == 1000

    assert config.clamp_tape_window(None) == 1000
    assert config.clamp_tape_window(0) == 1
    assert config.clamp_tape_window(500) == 500
    assert config.clamp_tape_window(10**9) == 1000


def test_env_overrides_after_reload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-test-model")
    monkeypatch.setenv("AGENT_MAX_ITERATIONS", "3")
    monkeypatch.setenv("AGENT_SESSION_DIR", "data/test-sessions")
    monkeypatch.setenv("DAY20_DOWN_SERVERS", "git,transactions")
    monkeypatch.setenv("DAY20_CONFIRM", "auto-y-test")
    monkeypatch.setenv("TRANSACTIONS_PGHOST", "db.example")
    monkeypatch.setenv("DAY18_DB_PATH", "data/test-day18/scheduler.sqlite3")

    importlib.reload(config)

    assert config.DEEPSEEK_MODEL == "deepseek-test-model"
    assert config.AGENT_MAX_ITERATIONS == 3
    assert config.AGENT_SESSION_DIR == "data/test-sessions"
    assert config.day20_down_servers() == "git,transactions"
    assert config.day20_confirm() == "auto-y-test"
    assert config.pg_settings()["host"] == "db.example"
    assert config.day18_db_path() == REPO_ROOT / "data" / "test-day18" / "scheduler.sqlite3"


def test_day20_hook_reads_env_at_call_not_at_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from app.mcp import hub
    from app.mcp.policy import CallGate

    # Список серверов читается при каждом open(), без reload.
    monkeypatch.setenv("DAY20_DOWN_SERVERS", "git")
    assert hub.down_server_ids() == {"git"}
    monkeypatch.setenv("DAY20_DOWN_SERVERS", "yandex_mail,nosuch")
    assert hub.down_server_ids() == {"yandex_mail"}
    monkeypatch.delenv("DAY20_DOWN_SERVERS", raising=False)
    assert hub.down_server_ids() == set()

    # Подтверждение читается в момент вопроса: между вызовами env меняется.
    monkeypatch.setattr("app.mcp.policy.console.write_stdout", lambda line: None)
    reads: list[str] = []

    def read_answer() -> str:
        reads.append("read")
        return "n\n"

    monkeypatch.setattr("app.mcp.console.read_confirmation_line", read_answer)

    gate = CallGate()
    monkeypatch.setenv("DAY20_CONFIRM", "auto-y")
    assert asyncio.run(gate.permit("write_file", "запись")) is True
    assert reads == []

    monkeypatch.setenv("DAY20_CONFIRM", "")
    assert asyncio.run(gate.permit("write_file", "запись")) is False
    assert reads == ["read"]

    monkeypatch.setenv("DAY20_CONFIRM", "auto-y")
    assert asyncio.run(gate.permit("edit_file", "правка")) is True
    assert reads == ["read"]


def test_require_api_key_rejects_empty_and_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError) as empty:
        config.require_api_key()
    assert str(empty.value) == API_KEY_ERROR

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-your-key")
    with pytest.raises(RuntimeError) as placeholder:
        config.require_api_key()
    assert str(placeholder.value) == API_KEY_ERROR


def test_require_api_key_returns_normal_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "  sk-unit-test-key  ")
    assert config.require_api_key() == "sk-unit-test-key"


LEGACY_ALIASES: tuple[tuple[str, dict[str, str]], ...] = (
    (
        "app.mcp.client",
        {
            "ROOT": "ROOT",
            "FILESYSTEM_NPM": "MCP_FILESYSTEM_NPM",
        },
    ),
    (
        "app.mcp.hub",
        {
            "OPEN_TIMEOUT_S": "MCP_OPEN_TIMEOUT_S",
            "LIST_TIMEOUT_S": "MCP_LIST_TIMEOUT_S",
            "TOOL_TIMEOUT_S": "MCP_TOOL_TIMEOUT_S",
            "DOWN_SERVERS_ENV": "DAY20_DOWN_SERVERS_ENV",
        },
    ),
    (
        "app.mcp.policy",
        {
            "CONFIRM_ENV": "DAY20_CONFIRM_ENV",
            "CONFIRM_AUTO_Y": "DAY20_CONFIRM_AUTO_Y",
        },
    ),
    (
        "app.repositories.transactions_pg",
        {
            "CSV_PATH": "TRANSACTIONS_CSV_PATH",
            "EXPECTED_ROWS": "TRANSACTIONS_EXPECTED_ROWS",
            "STATEMENT_TIMEOUT_MS": "TRANSACTIONS_STATEMENT_TIMEOUT_MS",
            "CONNECT_TIMEOUT_S": "TRANSACTIONS_CONNECT_TIMEOUT_S",
        },
    ),
    (
        "app.scheduler",
        {
            "ROOT": "ROOT",
            "TOOL_TIMEOUT_S": "SCHEDULER_TOOL_TIMEOUT_S",
            "RECONNECT_S": "SCHEDULER_RECONNECT_S",
        },
    ),
    (
        "app.memory",
        {
            "CONTEXT_WINDOW": "CONTEXT_WINDOW",
            "MEMORY_DIR": "MEMORY_DIR",
        },
    ),
    ("app.profile", {"PROFILE_DIR": "PROFILE_DIR"}),
    # _PATH — прежнее приватное имя пути JSONL, оставлено для совместимости.
    ("app.usage_debug", {"_PATH": "USAGE_DEBUG_PATH"}),
    (
        "app.transactions_server",
        {
            "ROOT": "ROOT",
            "REPORT_DIR": "DAY19_REPORT_DIR",
            "REPORT_REL_DIR": "DAY19_REPORT_REL_DIR",
            "DAY19_FAULT_ENV": "DAY19_FAULT_STEP_ENV",
            "CSV_PATH": "TRANSACTIONS_CSV_PATH",
            "EXPECTED_ROWS": "TRANSACTIONS_EXPECTED_ROWS",
            "STATEMENT_TIMEOUT_MS": "TRANSACTIONS_STATEMENT_TIMEOUT_MS",
            "CONNECT_TIMEOUT_S": "TRANSACTIONS_CONNECT_TIMEOUT_S",
        },
    ),
    # Публичный фасад app.mcp_hub держит те же старые имена.
    (
        "app.mcp_hub",
        {
            "ROOT": "ROOT",
            "FILESYSTEM_NPM": "MCP_FILESYSTEM_NPM",
            "YANDEX_MAIL_MCP_URL": "YANDEX_MAIL_MCP_URL",
            "YANDEX_MAIL_OAUTH_ENV": "YANDEX_MAIL_OAUTH_ENV",
            "OPEN_TIMEOUT_S": "MCP_OPEN_TIMEOUT_S",
            "LIST_TIMEOUT_S": "MCP_LIST_TIMEOUT_S",
            "TOOL_TIMEOUT_S": "MCP_TOOL_TIMEOUT_S",
            "DOWN_SERVERS_ENV": "DAY20_DOWN_SERVERS_ENV",
            "CONFIRM_ENV": "DAY20_CONFIRM_ENV",
            "CONFIRM_AUTO_Y": "DAY20_CONFIRM_AUTO_Y",
        },
    ),
    (
        "app.deepseek_client",
        {
            "DEEPSEEK_MODEL": "DEEPSEEK_MODEL",
            "DEEPSEEK_TIMEOUT_S": "DEEPSEEK_TIMEOUT_S",
            "DEFAULT_REASONING_EFFORT": "DEFAULT_REASONING_EFFORT",
        },
    ),
)


def test_legacy_modules_reexport_config_values() -> None:
    mismatches: list[str] = []
    for module_name, aliases in LEGACY_ALIASES:
        module = importlib.import_module(module_name)
        for legacy, source in aliases.items():
            legacy_value = getattr(module, legacy)
            config_value = getattr(config, source)
            if legacy_value != config_value:
                mismatches.append(
                    f"{module_name}.{legacy}={legacy_value!r} != "
                    f"app.config.{source}={config_value!r}"
                )
    assert mismatches == []


def test_scheduler_server_default_db_path_matches_config() -> None:
    import app.scheduler_server as scheduler_server

    assert scheduler_server.day18_db_path() == config.day18_db_path()


def test_atlassian_fixture_path_duplicate_matches_config() -> None:
    """Находка волны 3b: путь фикстуры считается в модуле, а не берётся из config.

    app.config.ATLASSIAN_FIXTURE_PATH пока никем не используется, хотя
    app.tools.atlassian_wiki._catalog_path() даёт тот же путь. Значения
    совпадают — расхождения дефолта нет, поэтому код не унифицирован.
    """
    from app.tools import atlassian_wiki

    assert atlassian_wiki._catalog_path() == config.ATLASSIAN_FIXTURE_PATH
