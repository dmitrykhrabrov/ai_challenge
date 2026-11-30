"""Политика допуска MCP-инструментов и подтверждение вызова.

Допуск: ``read`` — в массив без подтверждения, ``block`` — не в массив,
``confirm`` — в массив и ждёт ``y``. Подтверждение остаётся консольным, но
отделено от lifecycle и реестра.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app import config
from app.config import (
    DAY20_CONFIRM_AUTO_Y as CONFIRM_AUTO_Y,
    DAY20_CONFIRM_ENV as CONFIRM_ENV,
)
from app.mcp import console

# Простое чтение закреплённых версий: в массив, вызов без отдельного подтверждения.
READ_NAMES = frozenset({
    "read_text_file",
    "read_media_file",
    "read_multiple_files",
    "list_directory",
    "list_directory_with_sizes",
    "directory_tree",
    "search_files",
    "get_file_info",
    "list_allowed_directories",
    "git_status",
    "git_diff_unstaged",
    "git_diff_staged",
    "git_diff",
    "git_log",
    "git_show",
    "git_branch",
    "git_remote",
    "mail.list_folders",
    "mail.list_labels",
    "mail.search_messages",
    "mail.list_messages_in_folder",
    "mail.list_messages_by_label",
    "mail.get_message",
    "mail.read_message",
    "daily_turnover",
    "period_report",
    "search_transactions",
})

# В массив не входят. summarize_transactions и save_report — внутренние шаги пайплайна.
BLOCK_NAMES = frozenset({
    "move_file",
    "git_push",
    "summarize_transactions",
    "save_report",
})

# Композитный инструмент: одна строка подтверждения на всю цепочку.
PIPELINE_TOOL = "run_report_pipeline"

# Одна реплика y на последовательную серию. git_reset и git_merge сюда не входят.
GIT_SERIES = frozenset({"git_add", "git_commit", "git_create_branch", "git_checkout"})

# Если у схемы с подтверждением нет описания в списке сервера, текст берётся отсюда один раз.
CONFIRM_TEXT = {
    "edit_file": "Меняет содержимое файла. После применения файл на диске другой.",
    "write_file": "Записывает файл. После применения на диске лежит записанное содержимое.",
    "create_directory": "Создаёт каталог. После применения каталог есть на диске.",
    "git_reset": "Снимает из индекса то, что было добавлено. Это не откат коммитов.",
    "git_merge": "Сливает другую ветку в текущую. После применения состав ветки другой.",
    "git_add": "Добавляет файлы в индекс. После применения они подготовлены к коммиту.",
    "git_commit": "Создаёт коммит из индекса. После применения в истории репозитория новый коммит.",
    "git_create_branch": "Создаёт ветку. После применения ветка есть в репозитории.",
    "git_checkout": "Переключает ветку. После применения текущая ветка другая.",
    "mail.create_draft": "Создаёт черновик письма. После применения черновик лежит в почте.",
    "mail.update_draft": "Изменяет черновик письма. После применения текст черновика другой.",
    "mail.move_messages": "Перемещает письма между папками. После применения письма в другой папке.",
    "mail.add_message_labels": "Добавляет метки письмам. После применения метки стоят на письмах.",
    "mail.remove_message_labels": "Снимает метки с писем. После применения этих меток на письмах нет.",
    "mail.delete_message": "Переносит письмо в Корзину.",
}

# Тестовый хук подтверждения: auto-y подставляет ответ, не читая консоль.
# Имя и значение — из app.config; CONFIRM_ENV/CONFIRM_AUTO_Y реэкспортированы выше.


def mcp_admission(raw_name: str) -> str:
    """read — в массив без подтверждения; block — не в массив; confirm — в массив и ждёт y."""
    if raw_name in BLOCK_NAMES:
        return "block"
    if raw_name in READ_NAMES:
        return "read"
    return "confirm"


def confirmation_description(raw_name: str, server_description: str) -> str:
    text = (server_description or "").strip()
    if text:
        return text
    return CONFIRM_TEXT.get(raw_name) or (
        "Это не чтение: вызов меняет данные на сервере. Без подтверждения он не выполняется."
    )


def confirmation_line(
    raw_name: str, description: str, arguments: dict[str, Any]
) -> str:
    """Текст строки подтверждения. Для пайплайна — по аргументам: период и путь .md."""
    if raw_name != PIPELINE_TOOL:
        return description
    date_from = str(arguments.get("date_from") or "").strip() or "?"
    date_to = str(arguments.get("date_to") or "").strip() or "?"
    try:
        from app.transactions_server import report_rel_path

        path = report_rel_path(date_from, date_to)
    except Exception:  # noqa: BLE001
        path = "data/day19/report-<date_from>_<date_to>.md"
    return (
        f"запустить цепочку отчёта: чтение проводок с {date_from} по {date_to}, "
        f"сводка по типам, запись файла {path}"
    )


class CallGate:
    """Строка подтверждения и одна реплика y на серию git_add/commit/create_branch/checkout."""

    def __init__(self) -> None:
        self.series_open = False

    async def permit(
        self,
        raw_name: str,
        description: str,
        arguments: dict[str, Any] | None = None,
    ) -> bool:
        if raw_name in GIT_SERIES and self.series_open:
            return True
        line = f"Подтверждение: {confirmation_line(raw_name, description, arguments or {})}. y/n?"
        answer = await self._read_answer(line)
        allowed = answer == "y"
        if allowed and raw_name in GIT_SERIES:
            self.series_open = True
        return allowed

    async def _read_answer(self, line: str) -> str:
        console.write_stdout(line)
        if config.day20_confirm() == CONFIRM_AUTO_Y:
            return "y"
        return (await asyncio.to_thread(console.read_confirmation_line)).strip()
