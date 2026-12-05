"""day-22: wait_health проверяет origin, а не путь страницы /rag."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video"))

import server_util  # noqa: E402


def test_health_url_built_from_origin() -> None:
    assert (
        server_util.health_url("http://127.0.0.1:8000/rag")
        == "http://127.0.0.1:8000/health"
    )
    assert (
        server_util.health_url("http://127.0.0.1:8000")
        == "http://127.0.0.1:8000/health"
    )
    assert (
        server_util.health_url("https://example.test/app/rag/")
        == "https://example.test:443/health"
    )


def test_wait_health_requests_origin(monkeypatch) -> None:
    calls: list[str] = []

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(url: str, timeout: float = 2):
        calls.append(url)
        return _Response()

    monkeypatch.setattr(server_util, "urlopen", fake_urlopen)
    server_util.wait_health("http://127.0.0.1:8000/rag", timeout_s=1)
    assert calls == ["http://127.0.0.1:8000/health"]
