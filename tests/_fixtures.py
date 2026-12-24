# -*- coding: utf-8 -*-
"""Generate small local media fixtures for tests using JianyingPro's ffmpeg.

No binary assets are stored in the repository. Fixtures are synthesized once
per test process into a temporary directory.
"""
from __future__ import annotations

import atexit
import math
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Optional

_FIXTURE_DIR: Optional[Path] = None


def _ffmpeg() -> str:
    try:
        from jianying_operator.resources import ffmpeg_exe
        return ffmpeg_exe()
    except Exception:  # noqa: BLE001
        found = shutil.which("ffmpeg")
        if not found:
            raise RuntimeError("测试需要 ffmpeg（随剪映安装目录提供，或在 PATH 中）")
        return found


def _make_video(path: Path, color: str, duration: int) -> None:
    ff = _ffmpeg()
    last_err = ""
    for encoder in ("libx264", "h264_mf", "mpeg4"):
        cmd = [
            ff, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=30:d={duration}",
            "-c:v", encoder, "-pix_fmt", "yuv420p", str(path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and path.is_file() and path.stat().st_size > 0:
            return
        last_err = proc.stderr[-500:]
    raise RuntimeError(f"无法生成测试视频（尝试 libx264/h264_mf/mpeg4 均失败）：{last_err}")


def _make_wav(path: Path, duration: int = 3, freq: int = 440) -> None:
    rate = 44100
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = b"".join(
            struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * i / rate)))
            for i in range(rate * duration)
        )
        w.writeframes(frames)


def fixture_dir() -> Path:
    """Return a cached directory containing main.mp4, broll.mp4 and bgm.wav."""
    global _FIXTURE_DIR
    if _FIXTURE_DIR is None:
        d = Path(tempfile.mkdtemp(prefix="jyop_fixtures_"))
        _make_video(d / "main.mp4", "blue", 3)
        _make_video(d / "broll.mp4", "red", 2)
        _make_wav(d / "bgm.wav", 3)
        _FIXTURE_DIR = d
        atexit.register(lambda: shutil.rmtree(d, ignore_errors=True))
    return _FIXTURE_DIR