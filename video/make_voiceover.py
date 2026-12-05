"""Собрать дорожку озвучки по timeline.json + script.

TTS:
  1) edge-tts (если сеть/прокси позволяют)
  2) fallback: Windows SAPI (System.Speech) → wav → mp3

  .\\.venv\\Scripts\\python.exe -u video\\make_voiceover.py --run data\\video\\YYYYMMDD_HHMMSS
  .\\.venv\\Scripts\\python.exe -u video\\make_voiceover.py --run ... --engine windows

Голоса edge-tts (приятные RU):
  ru-RU-SvetlanaNeural  — женский, по умолчанию
  ru-RU-DariyaNeural    — женский, чуть мягче
  ru-RU-DmitryNeural    — мужской
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from time import monotonic

from ffmpeg_util import find_ffmpeg

DEFAULT_VOICE = "ru-RU-SvetlanaNeural"

# Кеш сегментов: готовый mp3 не пересинтезируется, пока текст, голос и темп те же.
# Рядом с mp3 лежит sidecar .src с хешем — правка narration инвалидирует кеш.
TTS_MIN_BYTES = 2000
TTS_RETRY_ATTEMPTS = int(os.getenv("TTS_RETRY_ATTEMPTS", "8"))
TTS_RETRY_BASE_S = float(os.getenv("TTS_RETRY_PAUSE_S", "15"))
TTS_RETRY_MAX_S = 120.0
# Длинная реплика (572 символа) у edge синтезируется 60–70 с: 30 с мало.
TTS_EDGE_TIMEOUT_S = float(os.getenv("TTS_EDGE_TIMEOUT_S", "120"))
# Смешанный ru/en текст edge иногда не отдаёт вовсе: после падения режем на части.
TTS_EDGE_SPLIT_MIN_CHARS = 400
TTS_EDGE_PART_CHARS = 240


def _probe_duration(ffmpeg: str, path: Path) -> float:
    probe = subprocess.run(
        [ffmpeg, "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    for line in (probe.stderr or "").splitlines():
        if "Duration:" in line:
            try:
                hhmmss = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = hhmmss.split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
            except Exception:  # noqa: BLE001
                return 2.0
    return 2.0


def _silence_mp3(path: Path, seconds: float, ffmpeg: str) -> None:
    seconds = max(0.05, float(seconds))
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=24000:cl=mono",
            "-t",
            f"{seconds:.3f}",
            "-q:a",
            "9",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _synth_windows(text: str, out_mp3: Path, ffmpeg: str) -> None:
    """Офлайн TTS через Windows SAPI.

    Текст передаётся файлом UTF-8, а не строкой в ``-Command``: PowerShell
    5.1 на русском тексте в командной строке отдаёт пустой wav. Скрипт
    читает файл через ``[IO.File]::ReadAllText(..., UTF8)``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "speech.wav"
        text_path = Path(tmp) / "text.txt"
        ps_path = Path(tmp) / "speech.ps1"
        text_path.write_text(text, encoding="utf-8")
        ps = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = -1
$s.Volume = 100
$selected = $false
foreach ($name in @('Microsoft Irina Desktop', 'Microsoft Pavel Desktop', 'Microsoft Irina')) {{
  try {{ $s.SelectVoice($name); $selected = $true; break }} catch {{}}
}}
if (-not $selected) {{
  try {{
    $ru = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -like 'ru*' }} | Select-Object -First 1
    if ($ru) {{ $s.SelectVoice($ru.VoiceInfo.Name) }}
  }} catch {{}}
}}
$text = [System.IO.File]::ReadAllText('{str(text_path).replace("'", "''")}', [System.Text.Encoding]::UTF8)
$s.SetOutputToWaveFile('{str(wav).replace("'", "''")}')
$s.Speak($text)
$s.Dispose()
"""
        ps_path.write_text(ps, encoding="utf-8")
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_path),
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Windows SAPI вернул {proc.returncode}: {(proc.stderr or '').strip()[:300]}"
            )
        if not wav.is_file() or wav.stat().st_size < 100:
            raise RuntimeError(
                "Windows SAPI не создал wav: "
                f"{(proc.stderr or proc.stdout or '').strip()[:300]}"
            )
        subprocess.run(
            [ffmpeg, "-y", "-i", str(wav), "-q:a", "4", str(out_mp3)],
            check=True,
            capture_output=True,
        )


async def _synth_edge(text: str, voice: str, rate: str, out_mp3: Path) -> None:
    import edge_tts

    # MITM-прокси часто ломает websocket edge-tts
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        os.environ.pop(key, None)
    os.environ.setdefault("NO_PROXY", "*")
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    await asyncio.wait_for(communicate.save(str(out_mp3)), timeout=TTS_EDGE_TIMEOUT_S)


def _split_for_tts(text: str, limit: int = TTS_EDGE_PART_CHARS) -> list[str]:
    """Резать текст на части ~limit символов по границам предложений."""
    pieces = re.split(r"(?<=[.!?…])\s+", text)
    parts: list[str] = []
    current = ""
    for piece in pieces:
        piece = " ".join(piece.split())
        if not piece:
            continue
        if len(piece) > limit:
            # Предложение длиннее лимита: делим по словам.
            for word in piece.split():
                if current and len(current) + 1 + len(word) > limit:
                    parts.append(current)
                    current = word
                else:
                    current = f"{current} {word}".strip()
            continue
        if current and len(current) + 1 + len(piece) > limit:
            parts.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip()
    if current:
        parts.append(current)
    return parts


def _concat_mp3(parts: list[Path], out_mp3: Path, ffmpeg: str) -> None:
    list_file = out_mp3.with_name(out_mp3.name + ".concat.txt")
    try:
        lines = [f"file '{part.as_posix().replace(chr(39), '')}'" for part in parts]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c:a",
                "libmp3lame",
                "-q:a",
                "4",
                str(out_mp3),
            ],
            check=True,
            capture_output=True,
        )
    finally:
        list_file.unlink(missing_ok=True)


def _synth_edge_segment(
    text: str,
    voice: str,
    rate: str,
    out_mp3: Path,
    ffmpeg: str,
) -> str:
    """edge целиком; если длинный текст не дался — по частям и склейка.

    Возвращает «whole» или «split:N» для лога. Кеш-ключ считается по полному
    тексту до вызова, поэтому повторная сборка части не пересинтезирует.
    """
    try:
        asyncio.run(_synth_edge(text, voice, rate, out_mp3))
        return "whole"
    except Exception as exc:  # noqa: BLE001
        if len(text) <= TTS_EDGE_SPLIT_MIN_CHARS:
            raise
        parts = _split_for_tts(text)
        if len(parts) <= 1:
            raise
        print(
            f"  tts[edge] {out_mp3.name}: {type(exc).__name__} на {len(text)} символах, "
            f"режу на {len(parts)} частей",
            flush=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            files: list[Path] = []
            for number, part in enumerate(parts, start=1):
                piece = Path(tmp) / f"part{number:02d}.mp3"
                asyncio.run(_synth_edge(part, voice, rate, piece))
                files.append(piece)
            _concat_mp3(files, out_mp3, ffmpeg)
        return f"split:{len(parts)}"


def _tts_key(text: str, voice: str, rate: str) -> str:
    """Хеш того, что делает mp3 другим: текст, голос, темп."""
    return hashlib.sha1(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()


def _sidecar(out_mp3: Path) -> Path:
    return out_mp3.with_name(out_mp3.name + ".src")


def _cached(out_mp3: Path, key: str) -> bool:
    """Готовый сегмент с тем же хешем: синтез не нужен."""
    try:
        if not out_mp3.is_file() or out_mp3.stat().st_size < TTS_MIN_BYTES:
            return False
        sidecar = _sidecar(out_mp3)
        return sidecar.is_file() and sidecar.read_text(encoding="utf-8").strip() == key
    except OSError:
        return False


def _remember(out_mp3: Path, key: str) -> None:
    try:
        _sidecar(out_mp3).write_text(key + "\n", encoding="utf-8")
    except OSError:
        pass


def _forget(out_mp3: Path) -> None:
    out_mp3.unlink(missing_ok=True)
    _sidecar(out_mp3).unlink(missing_ok=True)


def _retry_pause(attempt: int) -> float:
    return min(TTS_RETRY_BASE_S * (2 ** attempt), TTS_RETRY_MAX_S)


def synth(
    text: str,
    *,
    voice: str,
    out_mp3: Path,
    ffmpeg: str,
    engine: str = "auto",
    rate: str = "-5%",
) -> None:
    text = " ".join(text.split())
    if not text:
        raise ValueError("пустой narration")

    key = _tts_key(text, voice, rate)
    if _cached(out_mp3, key):
        print(f"  tts[cache]: {out_mp3.name}", flush=True)
        return

    errors: list[str] = []
    engines = []
    if engine == "auto":
        engines = ["edge", "windows"]
    elif engine == "edge":
        engines = ["edge"]
    elif engine == "windows":
        engines = ["windows"]
    else:
        raise SystemExit(f"unknown engine: {engine}")

    started = monotonic()
    for eng in engines:
        try:
            if eng == "edge":
                saved = False
                last_exc: Exception | None = None
                for attempt in range(1, TTS_RETRY_ATTEMPTS + 1):
                    attempt_started = monotonic()
                    try:
                        _synth_edge_segment(text, voice, rate, out_mp3, ffmpeg)
                        saved = True
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_exc = exc
                        _forget(out_mp3)
                        pause = (
                            _retry_pause(attempt - 1)
                            if attempt < TTS_RETRY_ATTEMPTS
                            else 0.0
                        )
                        print(
                            f"  tts[edge] {out_mp3.name}: try {attempt}/"
                            f"{TTS_RETRY_ATTEMPTS}, chars={len(text)}, "
                            f"{monotonic() - attempt_started:.1f}s, "
                            f"error={type(exc).__name__}"
                            + (f", pause {pause:.0f}s" if pause else ""),
                            flush=True,
                        )
                        if pause:
                            time.sleep(pause)
                if not saved and last_exc is not None:
                    raise last_exc
            else:
                _synth_windows(text, out_mp3, ffmpeg)
            if out_mp3.is_file() and out_mp3.stat().st_size >= TTS_MIN_BYTES:
                _remember(out_mp3, key)
                print(
                    f"  tts[ok]: {out_mp3.name} "
                    f"({out_mp3.stat().st_size} B, {eng}, {monotonic() - started:.1f}s)",
                    flush=True,
                )
                return
            errors.append(f"{eng}: empty file")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{eng}: {exc}")
            _forget(out_mp3)

    print(
        f"  tts[fail]: {out_mp3.name}, chars={len(text)}, "
        f"{monotonic() - started:.1f}s",
        flush=True,
    )
    raise SystemExit("TTS failed:\n  - " + "\n  - ".join(errors))


def _clip_events(events: list[dict], sid: str) -> list[dict]:
    """События шага с непустой narration, по времени."""
    clips = [
        e
        for e in events
        if e.get("id") == sid and (e.get("narration") or "").strip()
    ]
    clips.sort(key=lambda e: float(e.get("t_s") or 0))
    return clips


def sync_narrations_from_script(events: list[dict], script: dict) -> list[dict]:
    """Подставить narration из script_copy (после ручного разбора теста).

    before/start ← narration_before | narration
    after ← narration_after
    """
    steps = {s.get("id"): s for s in (script.get("steps") or []) if s.get("id")}
    out: list[dict] = []
    for ev in events:
        e = dict(ev)
        step = steps.get(e.get("id") or "") or {}
        phase = e.get("phase") or ""
        if phase in {"before", "start", "narrate"}:
            text = (step.get("narration_before") or step.get("narration") or "").strip()
            if text:
                e["narration"] = text
        elif phase == "after":
            text = (step.get("narration_after") or "").strip()
            if text:
                e["narration"] = text
        out.append(e)
    return out


def build(run_dir: Path, *, engine: str = "auto") -> Path:
    ffmpeg = find_ffmpeg()
    timeline_path = run_dir / "timeline.json"
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    script_path = run_dir / "script_copy.json"
    script = json.loads(script_path.read_text(encoding="utf-8")) if script_path.is_file() else {}
    voice = script.get("voice") or DEFAULT_VOICE
    rate = str(script.get("voice_rate") or "-5%")
    events = sync_narrations_from_script(timeline.get("events") or [], script)
    # сохраняем актуальные тексты озвучки (после правок script_copy)
    timeline["events"] = events
    timeline_path.write_text(
        json.dumps(timeline, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    by_id: dict[str, list[dict]] = {}
    for ev in events:
        sid = ev.get("id") or ""
        by_id.setdefault(sid, []).append(ev)

    audio_dir = run_dir / "audio"
    audio_dir.mkdir(exist_ok=True)
    parts: list[Path] = []
    cursor = 0.0
    idx = 0

    step_order = [s.get("id") for s in (script.get("steps") or [])]
    if not step_order:
        step_order = list(dict.fromkeys(e.get("id") for e in events if e.get("id")))

    def append_silence(seconds: float, tag: str) -> None:
        nonlocal idx, cursor
        if seconds <= 0.05:
            return
        sil = audio_dir / f"{idx:03d}_{tag}.mp3"
        _silence_mp3(sil, seconds, ffmpeg)
        parts.append(sil)
        idx += 1
        cursor += seconds

    for sid in step_order:
        step_events = by_id.get(sid) or []
        if not step_events:
            continue
        t_end = max(float(e.get("t_s") or 0) for e in step_events)
        clips = _clip_events(events, sid)

        # legacy: только start/end с одной narration на start
        if not clips:
            pair = {e.get("phase"): e for e in step_events}
            start = pair.get("start") or pair.get("before") or {}
            narration = (start.get("narration") or "").strip()
            if narration:
                clips = [
                    {
                        "id": sid,
                        "phase": "before",
                        "t_s": float(start.get("t_s") or cursor),
                        "narration": narration,
                    }
                ]

        for clip in clips:
            t_at = float(clip.get("t_s") or cursor)
            narration = (clip.get("narration") or "").strip()
            if not narration:
                continue

            gap = t_at - cursor
            if gap > 0.05:
                append_silence(gap, "silence")
            elif gap < -0.05:
                # речь предыдущего клипа залезла — чуть подожмём старт
                t_at = cursor

            mp3 = audio_dir / f"{idx:03d}_{sid}_{clip.get('phase') or 'n'}.mp3"
            synth(
                narration,
                voice=voice,
                out_mp3=mp3,
                ffmpeg=ffmpeg,
                engine=engine,
                rate=rate,
            )
            parts.append(mp3)
            idx += 1
            narr_dur = _probe_duration(ffmpeg, mp3)
            cursor = t_at + narr_dur

        pad = t_end - cursor
        if pad > 0.05:
            append_silence(pad, "pad")
        else:
            cursor = max(cursor, t_end)

    list_file = audio_dir / "concat.txt"
    lines = []
    for p in parts:
        ap = str(p.resolve()).replace("'", "'\\''")
        lines.append(f"file '{ap}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_mp3 = run_dir / "voiceover.mp3"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(out_mp3),
        ],
        check=True,
        capture_output=True,
    )
    print(f"voiceover: {out_mp3} (voice={voice}, rate={rate})")
    return out_mp3


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True, help="data/video/<run_dir>")
    parser.add_argument(
        "--engine",
        choices=["auto", "edge", "windows"],
        default="auto",
        help="auto: edge-tts → Windows SAPI",
    )
    args = parser.parse_args()
    build(args.run.resolve(), engine=args.engine)
    return 0


if __name__ == "__main__":
    sys.exit(main())
