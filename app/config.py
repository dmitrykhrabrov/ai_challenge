import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _as_bool(value: str | None, default: bool = True) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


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
