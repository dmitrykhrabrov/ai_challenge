import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Корень репозитория. Прежние ROOT в app.mcp.client, app.scheduler и
# app.transactions_server указывают сюда же.
ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")


def _as_bool(value: str | None, default: bool = True) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_text(name: str, default: str = "") -> str:
    """Строка из окружения с обрезкой пробелов. Читается в момент вызова."""
    return os.getenv(name, default).strip()


def require_api_key() -> str:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key or key.startswith("sk-your-key"):
        raise RuntimeError(
            "Задайте DEEPSEEK_API_KEY в файле .env "
            "(ключ создаётся на https://platform.deepseek.com → API Keys)."
        )
    return key


DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
# Объявленное окно deepseek-flash. Другая модель меняет только это число.
CONTEXT_WINDOW = int(os.getenv("CONTEXT_WINDOW", "131072"))
# Дефолт API у DeepSeek ≈ high; для челленджа берём low и даём переопределять в запросе.
DEFAULT_REASONING_EFFORT = os.getenv("DEEPSEEK_REASONING_EFFORT", "low").strip().lower()
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
# Таймаут HTTP-клиента DeepSeek (app.deepseek_client).
DEEPSEEK_TIMEOUT_S = 90.0

# День 6 — предохранители цикла агента (в КОДЕ, не в system prompt)
AGENT_MAX_ITERATIONS = int(os.getenv("AGENT_MAX_ITERATIONS", "8"))
AGENT_MAX_SAME_TOOL_CALLS = int(os.getenv("AGENT_MAX_SAME_TOOL_CALLS", "2"))

# День 7 — JSONL-сессия (история messages между рестартами)
AGENT_SESSION_DIR = os.getenv("AGENT_SESSION_DIR", "data/sessions").strip() or "data/sessions"
AGENT_SESSION_ID = os.getenv("AGENT_SESSION_ID", "default").strip() or "default"

# День 9 — управление контекстом (сжатие истории)
# С Дня 11 сборка одна: memory_layers. Старые имена режимов в запрос не выбираются.
AGENT_CONTEXT_MODE = os.getenv("AGENT_CONTEXT_MODE", "memory_layers").strip().lower() or "memory_layers"
AGENT_KEEP_LAST = int(os.getenv("AGENT_KEEP_LAST", "6"))
AGENT_SUMMARIZE_EVERY = int(os.getenv("AGENT_SUMMARIZE_EVERY", "10"))
# Пресеты окна сборки. Доли алгоритма те же, меняется только W.
# Лайт меньше окна модели, чтобы хвост и пересказ включались на коротком чате.
TAPE_WINDOW_LITE = int(os.getenv("TAPE_WINDOW_LITE", "8192"))

# Пути данных: один корень для memory/profile/contract/debug, статики и fixture.
DATA_DIR = ROOT / "data"
MEMORY_DIR = DATA_DIR / "memory"
PROFILE_DIR = MEMORY_DIR / "profiles"
INVARIANTS_PATH = DATA_DIR / "invariants.md"
CONTRACT_DIR = DATA_DIR / "contract"
CONTRACT_PROMPT_PATH = ROOT / "prompts" / "contract_analyst.md"
CONTRACT_SAMPLE_PATH = CONTRACT_DIR / "sample_api.md"
USAGE_DEBUG_PATH = DATA_DIR / "debug" / "llm_usage.jsonl"
ATLASSIAN_FIXTURE_PATH = DATA_DIR / "atlassian_fixture" / "catalog.json"
STATIC_DIR = ROOT / "app" / "static"


def tape_window_presets() -> list[dict[str, int | str]]:
    lite = TAPE_WINDOW_LITE if TAPE_WINDOW_LITE > 0 else CONTEXT_WINDOW
    if lite > CONTEXT_WINDOW:
        lite = CONTEXT_WINDOW
    return [
        {"id": "hard", "label": "Хард", "window": CONTEXT_WINDOW},
        {"id": "lite", "label": "Лайт", "window": lite},
    ]


# День 18 — планировщик: расписание сбора и отчёта, файл накопителя.
DAY18_COLLECT_CRON = os.getenv("DAY18_COLLECT_CRON", "5 1 * * *").strip() or "5 1 * * *"
DAY18_REPORT_CRON = os.getenv("DAY18_REPORT_CRON", "15 1 * * *").strip() or "15 1 * * *"


def day18_db_path() -> Path:
    """Файл накопителя планировщика: DAY18_DB_PATH или data/day18/scheduler.sqlite3."""
    explicit = os.getenv("DAY18_DB_PATH", "").strip()
    root = Path(__file__).resolve().parents[1]
    if explicit:
        path = Path(explicit)
        return path if path.is_absolute() else root / path
    return root / "data" / "day18" / "scheduler.sqlite3"


def clamp_tape_window(value: int | None) -> int:
    """None — окно модели. Число обрезается сверху окном модели."""
    if value is None:
        return CONTEXT_WINDOW
    return max(1, min(int(value), CONTEXT_WINDOW))

# Оценка стоимости (off-peak USD / 1M tokens). Peak в коде ×2.
# Источник: https://api-docs.deepseek.com/quick_start/pricing/
DEEPSEEK_PRICE_FLASH_INPUT_HIT_1M = float(
    os.getenv("DEEPSEEK_PRICE_FLASH_INPUT_HIT_1M", "0.003")
)
DEEPSEEK_PRICE_FLASH_INPUT_MISS_1M = float(
    os.getenv("DEEPSEEK_PRICE_FLASH_INPUT_MISS_1M", "0.15")
)
DEEPSEEK_PRICE_FLASH_OUTPUT_1M = float(
    os.getenv("DEEPSEEK_PRICE_FLASH_OUTPUT_1M", "0.60")
)
DEEPSEEK_PRICE_PRO_INPUT_HIT_1M = float(
    os.getenv("DEEPSEEK_PRICE_PRO_INPUT_HIT_1M", "0.022")
)
DEEPSEEK_PRICE_PRO_INPUT_MISS_1M = float(
    os.getenv("DEEPSEEK_PRICE_PRO_INPUT_MISS_1M", "0.66")
)
DEEPSEEK_PRICE_PRO_OUTPUT_1M = float(
    os.getenv("DEEPSEEK_PRICE_PRO_OUTPUT_1M", "1.98")
)
# Курс для UI (не биржевой фид) — поправьте под себя
USD_RUB_RATE = float(os.getenv("USD_RUB_RATE", "95"))

# Jira / Confluence. fixture — локальный набор, cloud — REST с токеном.
ATLASSIAN_MODE = os.getenv("ATLASSIAN_MODE", "fixture").strip().lower() or "fixture"
ATLASSIAN_URL = os.getenv("ATLASSIAN_URL", "").strip().rstrip("/")
ATLASSIAN_EMAIL = os.getenv("ATLASSIAN_EMAIL", "").strip()
ATLASSIAN_API_TOKEN = os.getenv("ATLASSIAN_API_TOKEN", "").strip()
ATLASSIAN_USER = os.getenv("ATLASSIAN_USER", "Марина").strip() or "Марина"


# День 5 — OpenRouter (сравнение моделей; ключ в .env)
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_BASE_URL = os.getenv(
    "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
).rstrip("/")
OPENROUTER_HTTP_REFERER = os.getenv("OPENROUTER_HTTP_REFERER", "http://localhost").strip()
OPENROUTER_APP_TITLE = os.getenv("OPENROUTER_APP_TITLE", "ai-challenge-day5").strip()


def require_openrouter_api_key() -> str:
    key = OPENROUTER_API_KEY
    if not key or key.startswith("sk-or-v1-your-key"):
        raise RuntimeError(
            "Задайте OPENROUTER_API_KEY в файле .env "
            "(ключ: https://openrouter.ai/keys)."
        )
    return key


# Локальный MITM-прокси (Clash/V2Ray и т.п.) подменяет TLS-сертификат.
# VS Code это обходит через http.proxyStrictSSL=false; Python — нет.
HTTPS_PROXY = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or ""
SSL_VERIFY = _as_bool(os.getenv("SSL_VERIFY"), default=True)
# Путь к CA прокси, если хотите verify=true, но через MITM.
SSL_CA_BUNDLE = os.getenv("SSL_CA_BUNDLE", "").strip()


# День 16/20 — MCP: URL почты, npm-пакет filesystem и таймауты lifecycle.
YANDEX_MAIL_MCP_URL = "https://mcp.360.yandex.net/v1/mail/mcp"
YANDEX_MAIL_OAUTH_ENV = "YANDEX_360_MAIL_OAUTH_TOKEN"
MCP_FILESYSTEM_NPM = "@modelcontextprotocol/server-filesystem@2026.1.14"
MCP_MAIL_HTTP_TIMEOUT_S = 30.0
MCP_MAIL_HTTP_READ_TIMEOUT_S = 300.0
MCP_TOOL_TIMEOUT_S = 10.0
MCP_OPEN_TIMEOUT_S = 60.0
MCP_LIST_TIMEOUT_S = 60.0
DAY20_DOWN_SERVERS_ENV = "DAY20_DOWN_SERVERS"
DAY20_CONFIRM_ENV = "DAY20_CONFIRM"
DAY20_CONFIRM_AUTO_Y = "auto-y"


def yandex_mail_oauth_token() -> str:
    """Токен почты читается при подключении и при маскировании ошибок."""
    return _env_text(YANDEX_MAIL_OAUTH_ENV)


def day20_down_servers() -> str:
    """Список отключённых серверов читается при open(); разбор — в hub."""
    return _env_text(DAY20_DOWN_SERVERS_ENV)


def day20_confirm() -> str:
    """Тестовый хук подтверждения читается в момент вопроса, не на import."""
    return _env_text(DAY20_CONFIRM_ENV)


# День 17–19 — транзакции: PostgreSQL, CSV, ожидаемое число строк и таймауты.
TRANSACTIONS_CSV_PATH = Path(
    r"C:\Users\khrabrov\Downloads\PS_20174392719_1491204439457_log.csv"
)
TRANSACTIONS_EXPECTED_ROWS = 6_362_620
TRANSACTIONS_STATEMENT_TIMEOUT_MS = 8_000
TRANSACTIONS_CONNECT_TIMEOUT_S = 5
DAY19_REPORT_DIR = DATA_DIR / "day19"
DAY19_REPORT_REL_DIR = "data/day19"
DAY19_FAULT_STEP_ENV = "DAY19_FAULT_STEP"


def pg_settings() -> dict[str, Any]:
    """Параметры PostgreSQL читаются при каждом подключении."""
    return {
        "host": os.getenv("TRANSACTIONS_PGHOST", "127.0.0.1"),
        "port": int(os.getenv("TRANSACTIONS_PGPORT", "5432")),
        "dbname": os.getenv("TRANSACTIONS_PGDATABASE", "transactions"),
        "user": os.getenv("TRANSACTIONS_PGUSER", "postgres"),
        "password": os.getenv("TRANSACTIONS_PGPASSWORD", ""),
    }


def day19_fault_step() -> str:
    """Тестовый сбой шага пайплайна читается при запуске."""
    return (os.getenv(DAY19_FAULT_STEP_ENV) or "").strip().lower()


# День 18 — планировщик: таймауты клиента, повтор и SQLite.
SCHEDULER_SQLITE_TIMEOUT_S = 10.0
SCHEDULER_TOOL_TIMEOUT_S = 10.0
SCHEDULER_RECONNECT_S = 5.0
SCHEDULER_ERROR_RETRY_S = 1.0


# Интеграции: почта, календарь, Битрикс24 и политика proxy/SSL для тулов.
def http_proxy() -> str:
    return os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or ""


def ssl_ca_bundle() -> str:
    return _env_text("SSL_CA_BUNDLE")


def ssl_verify_disabled() -> bool:
    """Политика тулов: выключение только явными значениями, как было в них."""
    return _env_text("SSL_VERIFY", "true").lower() in {"0", "false", "no", "off"}


def yandex_mail_user() -> str:
    return _env_text("YANDEX_MAIL_USER")


def yandex_mail_app_password() -> str:
    return _env_text("YANDEX_MAIL_APP_PASSWORD")


def yandex_imap_host() -> str:
    return _env_text("YANDEX_IMAP_HOST", "imap.yandex.com")


def yandex_caldav_user() -> str:
    return _env_text("YANDEX_CALDAV_USER") or yandex_mail_user()


def yandex_caldav_app_password() -> str:
    return _env_text("YANDEX_CALDAV_APP_PASSWORD") or yandex_mail_app_password()


def yandex_caldav_url() -> str:
    return os.getenv("YANDEX_CALDAV_URL", "https://caldav.yandex.ru").rstrip("/")


def yandex_calendar_path() -> str:
    return _env_text("YANDEX_CALENDAR_PATH")


def yandex_caldav_use_proxy() -> bool:
    return _as_bool(os.getenv("YANDEX_CALDAV_USE_PROXY"), default=False)


def bitrix24_webhook_url() -> str:
    return os.getenv("BITRIX24_WEBHOOK_URL", "").strip().rstrip("/")


# День 21 — локальный индекс Flowable 8: OpenAI-эмбеддинги и поиск.
OPENAI_API_KEY_ENV = "OPENAI_API_KEY"
OPENAI_API_KEY = os.getenv(OPENAI_API_KEY_ENV, "").strip()
OPENAI_EMBEDDING_MODEL = (
    os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small").strip()
    or "text-embedding-3-small"
)
OPENAI_EMBEDDING_DIM = int(os.getenv("OPENAI_EMBEDDING_DIM", "1536"))
OPENAI_EMBEDDING_URL = os.getenv(
    "OPENAI_EMBEDDING_URL", "https://api.openai.com/v1/embeddings"
).strip()
OPENAI_EMBEDDING_BATCH = int(os.getenv("OPENAI_EMBEDDING_BATCH", "64"))
EMBEDDING_TIMEOUT_S = float(os.getenv("EMBEDDING_TIMEOUT_S", "10"))

DAY21_CORPUS_DIR = DATA_DIR / "flowable8"
DAY21_INDEX_DIR = DATA_DIR / "day21"
DAY21_QDRANT_DIR = DAY21_INDEX_DIR / "qdrant"
DAY21_INDEXES_DIR = DAY21_INDEX_DIR / "indexes"
DAY21_SEARCH_THRESHOLD = float(os.getenv("DAY21_SEARCH_THRESHOLD", "0.30"))
DAY21_SEARCH_TIMEOUT_S = float(os.getenv("DAY21_SEARCH_TIMEOUT_S", "10"))

# День 22-routing / retrieval v2: флаг стратегии, бюджеты и пороги каналов.
RAG_RETRIEVAL = (os.getenv("RAG_RETRIEVAL", "structural").strip().lower() or "structural")
RAG_CANDIDATE_K = int(os.getenv("RAG_CANDIDATE_K", "20"))
RAG_RRF_K = int(os.getenv("RAG_RRF_K", "60"))
RAG_TEXT_THRESHOLD = float(os.getenv("RAG_TEXT_THRESHOLD", str(DAY21_SEARCH_THRESHOLD)))
RAG_CODE_THRESHOLD = float(os.getenv("RAG_CODE_THRESHOLD", str(DAY21_SEARCH_THRESHOLD)))
RAG_QUERY_ROUTING = (os.getenv("RAG_QUERY_ROUTING", "soft").strip().lower() or "soft")


# День 23 — второй этап (cross-encoder + порог), лексика FTS5, rewrite и прогон.
DAY23_DIR = DATA_DIR / "day23"
DAY23_LEXICAL_PATH = DAY23_DIR / "lexical.sqlite3"
DAY23_RUN_DIR = DAY23_DIR / "run"
DAY23_REWRITE_DIR = DAY23_DIR / "rewrite"

DAY23_VARIANTS = ("vector", "vector_filter", "hybrid", "hybrid_rewrite")
DAY23_INDEX_VERSIONS = ("fixed", "structural")
DAY23_DEFAULT_INDEX = os.getenv("DAY23_DEFAULT_INDEX", "structural").strip().lower() or "structural"

DAY23_K_BEFORE = int(os.getenv("DAY23_K_BEFORE", "20"))
DAY23_K_AFTER = int(os.getenv("DAY23_K_AFTER", "5"))
DAY23_DENSE_BUDGET = int(os.getenv("DAY23_DENSE_BUDGET", "10"))
DAY23_LEXICAL_BUDGET = int(os.getenv("DAY23_LEXICAL_BUDGET", "10"))
DAY23_RRF_K = int(os.getenv("DAY23_RRF_K", "60"))
DAY23_WEIGHTS = (1.0, 1.0)  # dense, lexical
# Порог фиксируется до прогона: 0.5 — основная таблица, 0.3/0.7 — sensitivity.
DAY23_THRESHOLD = float(os.getenv("DAY23_THRESHOLD", "0.5"))
DAY23_SENSITIVITY_THRESHOLDS = (0.3, 0.5, 0.7)

DAY23_RERANKER_MODEL = (
    os.getenv("DAY23_RERANKER_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1").strip()
    or "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
)
DAY23_RERANKER_MAX_LENGTH = int(os.getenv("DAY23_RERANKER_MAX_LENGTH", "384"))
DAY23_RERANKER_BATCH = int(os.getenv("DAY23_RERANKER_BATCH", "20"))
DAY23_RERANKER_THREADS = int(
    os.getenv("DAY23_RERANKER_THREADS", str(min(8, os.cpu_count() or 1)))
)
DAY23_RERANKER_DEVICE = os.getenv("DAY23_RERANKER_DEVICE", "cpu").strip().lower() or "cpu"
DAY23_RERANKER_LOAD_TIMEOUT_S = float(os.getenv("DAY23_RERANKER_LOAD_TIMEOUT_S", "300"))
DAY23_RERANKER_TIMEOUT_S = float(os.getenv("DAY23_RERANKER_TIMEOUT_S", "60"))
DAY23_RERANKER_LOCAL_ONLY = _as_bool(os.getenv("DAY23_RERANKER_LOCAL_ONLY"), default=False)
# Кэш весов: HF_HOME/TRANSFORMERS_CACHE, иначе проектный data/day23/hf-cache.
# Проектный путь выбран по умолчанию, чтобы скачивание работало в песочнице
# (домашний HF-кэш может быть недоступен на запись) и не попадал в git.
DAY23_RERANKER_CACHE = (
    os.getenv("HF_HOME")
    or os.getenv("TRANSFORMERS_CACHE")
    or str(DAY23_DIR / "hf-cache")
)

DAY23_REWRITE_MODEL = os.getenv("DAY23_REWRITE_MODEL", DEEPSEEK_MODEL).strip() or DEEPSEEK_MODEL
DAY23_REWRITE_TEMPERATURE = float(os.getenv("DAY23_REWRITE_TEMPERATURE", "0"))
DAY23_REWRITE_MAX_TOKENS = int(os.getenv("DAY23_REWRITE_MAX_TOKENS", "300"))
DAY23_REWRITE_PROMPT_VERSION = os.getenv("DAY23_REWRITE_PROMPT_VERSION", "day23-rewrite/1")


def openai_api_key() -> str:
    """Ключ OpenAI читается при вызове: пустой — embedding_unavailable."""
    return _env_text(OPENAI_API_KEY_ENV)
