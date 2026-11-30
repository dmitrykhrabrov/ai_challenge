"""Консоль процесса: след в stdout и ответ y/n на подтверждение.

Кодовая страница консоли Windows не вмещает кириллицу следа, поэтому перед
печатью потоки и консоль переводятся на UTF-8. Ответ читается из терминала
процесса uvicorn, а при закрытом stdin на Windows — из консоли окна.
"""

from __future__ import annotations

import ctypes
import sys


def read_confirmation_line() -> str:
    """Ответ y/n из терминала процесса uvicorn.

    stdin этого процесса часто уже закрыт, и readline возвращает пустую строку,
    не дожидаясь ввода. На Windows тогда читаем консоль окна напрямую.
    """
    stream = sys.stdin
    if stream is not None and getattr(stream, "isatty", lambda: False)():
        return stream.readline()
    if sys.platform == "win32":
        with open("CONIN$", "r", encoding="utf-8", errors="replace") as console:
            return console.readline()
    if stream is None:
        return ""
    return stream.readline()


def write_stdout(text: str) -> None:
    """След в терминал той команды, что в сценарии, без PYTHONIOENCODING.

    Кодовая страница консоли Windows не вмещает кириллицу следа и роняет запрос
    с charmap. Перед печатью поток и консоль переводятся на UTF-8.
    """
    _prepare_stdio()
    print(text, flush=True)


def _prepare_stdio() -> None:
    if getattr(_prepare_stdio, "done", False):
        return
    if sys.platform == "win32":
        try:
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except OSError:
            pass
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="strict")
        except (OSError, ValueError):
            pass
    _prepare_stdio.done = True
