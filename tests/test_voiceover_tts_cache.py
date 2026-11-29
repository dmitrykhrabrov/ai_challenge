"""Кеш и повторы озвучки: без сети, движок подменяется заглушкой."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video"))

import make_voiceover as mv  # noqa: E402

VOICE = "ru-RU-SvetlanaNeural"
RATE = "-5%"
PAYLOAD = b"\x00" * 5000


class TtsCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.mp3 = self.dir / "001_intro_before.mp3"
        self.voice = VOICE
        self.rate = RATE

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed(self, text: str) -> None:
        self.mp3.write_bytes(PAYLOAD)
        mv._remember(self.mp3, mv._tts_key(text, self.voice, self.rate))

    def test_reuses_segment_with_same_text(self) -> None:
        self._seed("Первый слот.")
        with mock.patch.object(mv, "_synth_edge", side_effect=AssertionError("не должен звать сеть")):
            mv.synth("Первый слот.", voice=self.voice, out_mp3=self.mp3, ffmpeg="ffmpeg", engine="edge")
        self.assertEqual(self.mp3.read_bytes(), PAYLOAD)

    def test_invalidates_cache_when_text_changes(self) -> None:
        self._seed("Старый текст.")

        def fake(text: str, voice: str, rate: str, out: Path) -> None:
            Path(out).write_bytes(PAYLOAD)

        with mock.patch.object(mv, "_synth_edge", side_effect=fake) as called:
            mv.synth("Новый текст.", voice=self.voice, out_mp3=self.mp3, ffmpeg="ffmpeg", engine="edge")
        self.assertEqual(called.call_count, 1)
        sidecar = mv._sidecar(self.mp3).read_text(encoding="utf-8").strip()
        self.assertEqual(sidecar, mv._tts_key("Новый текст.", self.voice, self.rate))

    def test_retries_after_failure(self) -> None:
        calls = {"n": 0}

        def flaky(text: str, voice: str, rate: str, out: Path) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("NoAudioReceived")
            Path(out).write_bytes(PAYLOAD)

        with mock.patch.object(mv, "_synth_edge", side_effect=flaky), \
                mock.patch.object(mv, "time") as fake_time, \
                mock.patch.object(mv, "TTS_RETRY_ATTEMPTS", 3):
            fake_time.sleep = lambda *_: None
            mv.synth("Текст.", voice=self.voice, out_mp3=self.mp3, ffmpeg="ffmpeg", engine="edge")

        self.assertEqual(calls["n"], 2)
        self.assertTrue(self.mp3.is_file())
        self.assertTrue(mv._cached(self.mp3, mv._tts_key("Текст.", self.voice, self.rate)))

    def test_failed_segment_leaves_no_file(self) -> None:
        def always_fail(text: str, voice: str, rate: str, out: Path) -> None:
            Path(out).write_bytes(b"\x00" * 10)
            raise RuntimeError("NoAudioReceived")

        with mock.patch.object(mv, "_synth_edge", side_effect=always_fail), \
                mock.patch.object(mv, "time") as fake_time, \
                mock.patch.object(mv, "TTS_RETRY_ATTEMPTS", 2):
            fake_time.sleep = lambda *_: None
            with self.assertRaises(SystemExit):
                mv.synth("Текст.", voice=self.voice, out_mp3=self.mp3, ffmpeg="ffmpeg", engine="edge")

        self.assertFalse(self.mp3.exists())
        self.assertFalse(mv._sidecar(self.mp3).exists())


if __name__ == "__main__":
    unittest.main()
