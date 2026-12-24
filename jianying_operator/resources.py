# -*- coding: utf-8 -*-
"""Capability discovery and local-only media probing helpers."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .constants import PACKAGE_ROOT, resources_dir
from .models import OperatorError, now_iso


def load_catalog() -> Dict[str, Any]:
    path = resources_dir() / "catalog.json"
    if not path.is_file():
        raise OperatorError("CAPABILITY_MISSING", f"资源目录不存在：{path}")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _scan_root_for_exe(root: Path) -> Optional[Path]:
    if not root or not root.is_dir():
        return None
    if root.is_file() and root.name.lower() == "jianyingpro.exe":
        return root
    candidates = list(root.rglob("JianyingPro.exe"))
    if not candidates:
        return None

    def ver_key(p: Path) -> tuple:
        nums = [int(x) for x in re.findall(r"\d+", str(p.parent))]
        return tuple(nums + [0, 0, 0, 0])[:4]

    candidates.sort(key=ver_key, reverse=True)
    return candidates[0]


def find_jianying_exe() -> Path:
    env = os.environ.get("JY_JIANYING_EXE")
    if env and Path(env).is_file():
        return Path(env).resolve()
    roots = []
    if os.environ.get("JY_JIANYING_ROOT"):
        roots.append(Path(os.environ["JY_JIANYING_ROOT"]))
    roots += [
        Path(r"D:\JianyingPro"),
        Path(r"C:\Program Files\JianyingPro"),
        Path(r"C:\Program Files (x86)\JianyingPro"),
    ]
    for root in roots:
        found = _scan_root_for_exe(root)
        if found:
            return found.resolve()
    raise OperatorError("CAPABILITY_MISSING", "未找到 JianyingPro.exe；可用 JY_JIANYING_EXE 指定")


def parse_version_from_exe(exe: Path) -> str:
    env = os.environ.get("JY_JIANYING_VERSION")
    if env:
        return env
    m = re.search(r"(\d+(?:\.\d+){2,3})", str(exe))
    return m.group(1) if m else "unknown"


JIANYING_BASELINE_VERSION = "12.1.0.15067"
JIANYING_SUPPORTED_SERIES = (12, 1)


def jianying_version_info() -> Dict[str, Any]:
    """Return the installed JianyingPro version and whether it is in the verified series.

    Phase 0 verified 12.1.0.15067; other 12.1.x builds are allowed with
    baseline_verified=False (must rerun probe on upgrade), other major/minor
    versions are blocked before any GUI work.
    """
    exe = find_jianying_exe()
    version = parse_version_from_exe(exe)
    nums = [int(x) for x in re.findall(r"\d+", version)[:4]]
    series = tuple(nums[:2]) if len(nums) >= 2 else None
    return {
        "exe": str(exe),
        "version": version,
        "series": ".".join(str(x) for x in series) if series else "unknown",
        "supported": series == JIANYING_SUPPORTED_SERIES,
        "baseline": JIANYING_BASELINE_VERSION,
        "baseline_verified": version == JIANYING_BASELINE_VERSION,
    }


def require_supported_jianying_version() -> Dict[str, Any]:
    info = jianying_version_info()
    if not info["supported"]:
        raise OperatorError(
            "VERSION_UNSUPPORTED",
            f"剪映版本不符：检测到 {info['version']}，当前仅支持已验证的 12.1.x（基线 {JIANYING_BASELINE_VERSION}）；"
            "请安装受支持版本或重新执行第 0 阶段探针后再放开",
            details=info, status="needs_user_action",
        )
    return info


def _ff_tool(exe_name: str) -> str:
    exe = find_jianying_exe()
    sibling = exe.parent / exe_name
    if sibling.is_file():
        return str(sibling)
    found = shutil.which(exe_name)
    if found:
        return found
    raise OperatorError("CAPABILITY_MISSING", f"未找到 {exe_name}（随剪映安装目录或 PATH）")


def ffprobe_exe() -> str:
    return _ff_tool("ffprobe.exe" if os.name == "nt" else "ffprobe")


def ffmpeg_exe() -> str:
    return _ff_tool("ffmpeg.exe" if os.name == "nt" else "ffmpeg")


def find_running_jianying_pids() -> List[int]:
    if os.name != "nt":
        return []
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq JianyingPro.exe", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        text = out.decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return []
    pids: List[int] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) >= 2 and row[0].strip().lower() == "jianyingpro.exe":
            try:
                pids.append(int(row[1]))
            except ValueError:
                pass
    return pids


def find_process_exe(pid: int) -> Optional[Path]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            buf_len = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                p = Path(buf.value)
                return p if p.is_file() else None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return None
    return None


def find_draft_root() -> Path:
    env = os.environ.get("JY_DRAFT_ROOT")
    if env:
        p = Path(env).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        meta = local / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft" / "root_meta_info.json"
        if meta.is_file():
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
                parents: List[Path] = []
                for item in data.get("all_draft_store") or []:
                    fp = item.get("draft_fold_path")
                    if fp:
                        pp = Path(fp).parent
                        if pp.is_dir():
                            parents.append(pp.resolve())
                if parents:
                    # 取出现最多的父目录
                    best = max(set(parents), key=parents.count)
                    return best
            except Exception:  # noqa: BLE001
                pass
    fallbacks = [Path(r"D:\JianyingPro\素材\JianyingPro Drafts")]
    for p in fallbacks:
        if p.is_dir():
            return p.resolve()
    raise OperatorError("CAPABILITY_MISSING", "无法定位剪映草稿根目录；可用 JY_DRAFT_ROOT 指定")


def probe_media(path: str | Path) -> Dict[str, Any]:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise OperatorError("MEDIA_NOT_FOUND", f"文件不存在：{p}")
    cmd = [
        ffprobe_exe(), "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(p),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if proc.returncode != 0:
        raise OperatorError("PROBE_FAILED", f"ffprobe 失败：{proc.stderr.strip()[:500]}")
    try:
        raw = json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        raise OperatorError("PROBE_FAILED", f"ffprobe 输出无法解析：{exc}") from exc

    def _f(v: Any) -> Optional[float]:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    def _rate(v: Any) -> Optional[float]:
        try:
            s = str(v or "")
            if "/" in s:
                a, b = s.split("/", 1)
                return round(float(a) / float(b), 6) if float(b) else None
            return float(s) if s else None
        except Exception:  # noqa: BLE001
            return None

    video: Optional[Dict[str, Any]] = None
    audio: Optional[Dict[str, Any]] = None
    for st in raw.get("streams") or []:
        if st.get("codec_type") == "video" and video is None:
            video = {
                "codec_name": st.get("codec_name"),
                "width": st.get("width"),
                "height": st.get("height"),
                "r_frame_rate": st.get("r_frame_rate"),
                "avg_frame_rate": st.get("avg_frame_rate"),
                "fps": _rate(st.get("avg_frame_rate") or st.get("r_frame_rate")),
                "nb_frames": int(st["nb_frames"]) if str(st.get("nb_frames", "")).isdigit() else None,
                "duration_s": _f(st.get("duration")),
                "pix_fmt": st.get("pix_fmt"),
            }
        elif st.get("codec_type") == "audio" and audio is None:
            audio = {
                "codec_name": st.get("codec_name"),
                "sample_rate": int(st["sample_rate"]) if str(st.get("sample_rate", "")).isdigit() else None,
                "channels": st.get("channels"),
                "duration_s": _f(st.get("duration")),
                "bit_rate": int(st["bit_rate"]) if str(st.get("bit_rate", "")).isdigit() else None,
            }
    fmt = raw.get("format") or {}
    result: Dict[str, Any] = {
        "path": str(p),
        "size_bytes": p.stat().st_size,
        "format_name": fmt.get("format_name"),
        "duration_s": _f(fmt.get("duration")),
        "bit_rate": int(fmt["bit_rate"]) if str(fmt.get("bit_rate", "")).isdigit() else None,
        "video": video,
        "audio": audio,
    }
    if video and video.get("duration_s") is not None:
        result["duration_s"] = max(float(result.get("duration_s") or 0.0), video["duration_s"]) if result.get("duration_s") is None else result["duration_s"]
    return result


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".mts"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".opus"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_EXTS = {".txt", ".md", ".srt", ".vtt", ".json", ".csv"}


def media_kind(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in TEXT_EXTS:
        return "text"
    return "unknown"


def asset_id_for_path(path: str | Path) -> str:
    p = Path(path).expanduser().resolve()
    return "ast_" + hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:10]


def _dedupe_float(values: List[float], tolerance: float = 0.05) -> List[float]:
    out: List[float] = []
    for v in sorted(values):
        if not out or abs(v - out[-1]) > tolerance:
            out.append(v)
    return out


def _detect_scene_cuts(path: Path, threshold: float, duration_s: float) -> List[float]:
    """Return scene-change timestamps (seconds) using ffmpeg's scene score."""
    if duration_s <= 0.1:
        return []
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostats", "-i", str(path),
        "-filter_complex", f"select='gt(scene,{float(threshold):.3f})',showinfo",
        "-an", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    if proc.returncode != 0:
        raise OperatorError("SCENE_DETECT_FAILED", f"ffmpeg 镜头检测失败：{(proc.stderr or '')[-400:]}")
    text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    cuts = []
    for m in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", text):
        t = float(m.group(1))
        if 0.08 < t < duration_s - 0.08:
            cuts.append(round(t, 3))
    return _dedupe_float(cuts)[:80]


def _scene_segments(duration_s: float, cuts: List[float], max_frames: int, min_scene_s: float = 0.5) -> List[tuple]:
    """Build representative time ranges covering the whole clip."""
    duration_s = max(0.0, float(duration_s or 0.0))
    if duration_s <= 0:
        return [(0.0, 0.0)]
    boundaries = [0.0]
    for c in cuts:
        if c - boundaries[-1] >= min_scene_s and duration_s - c >= 0.2:
            boundaries.append(c)
    boundaries.append(duration_s)
    segs = [(round(boundaries[i], 3), round(boundaries[i + 1], 3)) for i in range(len(boundaries) - 1)]
    segs = [(a, b) for a, b in segs if b - a > 0.05]
    if not segs:
        return [(0.0, round(duration_s, 3))]
    # 单镜头长素材也按均匀时间采样，保证模型能看清前后变化。
    if len(segs) == 1 and duration_s > 4.0:
        n = min(max_frames, max(2, int(math.ceil(duration_s / 4.0))))
        step = duration_s / n
        segs = [(round(i * step, 3), round((i + 1) * step, 3)) for i in range(n)]
    if len(segs) > max_frames:
        # 切点过多时按时间均匀采样，保留覆盖全片的代表段。
        step = duration_s / max_frames
        segs = [(round(i * step, 3), round((i + 1) * step, 3)) for i in range(max_frames)]
    return segs


def _extract_frame(path: Path, at_s: float, out_path: Path) -> str:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, float(at_s)):.3f}", "-i", str(path),
        "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "3", str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        raise OperatorError("FRAME_EXTRACT_FAILED", f"代表帧提取失败（{at_s:.2f}s）：{(proc.stderr or '')[-300:]}")
    return str(out_path)


def _audio_info(path: Path, duration_s: float) -> Dict[str, Any]:
    info: Dict[str, Any] = {"loudness": None, "silences": [], "warnings": []}
    try:
        info["loudness"] = measure_loudness(path)
    except OperatorError as exc:
        info["warnings"].append(exc.message)
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostats", "-i", str(path),
        "-af", "silencedetect=noise=-35dB:d=0.4", "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        text = (proc.stderr or "") + "\n" + (proc.stdout or "")
        starts: List[float] = []
        silences: List[Dict[str, float]] = []
        for line in text.splitlines():
            m = re.search(r"silence_start:\s*(-?[0-9]+(?:\.[0-9]+)?)", line)
            if m:
                starts.append(max(0.0, float(m.group(1))))
            m = re.search(r"silence_end:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)", line)
            if m and starts:
                silences.append({"start_s": round(starts.pop(0), 3), "end_s": round(float(m.group(1)), 3), "duration_s": round(float(m.group(2)), 3)})
        for s in starts:
            silences.append({"start_s": round(s, 3), "end_s": round(duration_s, 3), "duration_s": round(max(0.0, duration_s - s), 3)})
        info["silences"] = silences
    except Exception as exc:  # noqa: BLE001
        info["warnings"].append(f"静音检测失败：{exc}")
    return info


def prepare_local_asset(
    path: str | Path,
    evidence_dir: str | Path,
    max_frames: int = 8,
    scene_threshold: float = 0.3,
    min_scene_s: float = 0.5,
) -> Dict[str, Any]:
    """Deterministic, local-only technical analysis for ONE asset.

    The output is intentionally factual: metadata, scene boundaries,
    representative frame paths, loudness/silence and text preview. Semantic
    descriptions must be filled by the host multimodal model through
    jy_asset_record_analysis; this function never pretends to understand content.
    """
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise OperatorError("MEDIA_NOT_FOUND", f"文件不存在：{p}")
    try:
        with p.open("rb") as fh:
            fh.read(1)
    except PermissionError as exc:
        raise OperatorError("PERMISSION_DENIED", f"素材文件无读取权限：{p}", status="needs_user_action") from exc
    except OSError as exc:
        raise OperatorError("MEDIA_NOT_READABLE", f"素材文件无法读取：{p}（{exc}）", status="needs_user_action") from exc

    max_frames = max(1, min(16, int(max_frames or 8)))
    scene_threshold = min(0.95, max(0.05, float(scene_threshold if scene_threshold is not None else 0.3)))
    min_scene_s = max(0.0, float(min_scene_s if min_scene_s is not None else 0.5))
    kind = media_kind(p)
    ev_dir = Path(evidence_dir).expanduser().resolve()
    ev_dir.mkdir(parents=True, exist_ok=True)
    asset_id = asset_id_for_path(p)
    technical: Dict[str, Any] = {
        "asset_id": asset_id,
        "path": str(p),
        "name": p.name,
        "kind": kind,
        "size_bytes": p.stat().st_size,
        "probe": None,
        "scenes": [],
        "scene_cuts_s": [],
        "frames": [],
        "audio": None,
        "text": None,
        "warnings": [],
        "evidence_dir": str(ev_dir),
        "technical_analyzed_at": now_iso(),
    }

    if kind == "text":
        try:
            raw = p.read_bytes()
        except PermissionError as exc:
            raise OperatorError("PERMISSION_DENIED", f"文本素材无读取权限：{p}", status="needs_user_action") from exc
        text = raw.decode("utf-8-sig", errors="replace")
        technical["text"] = {
            "chars": len(text),
            "lines": len(text.splitlines()),
            "preview": text[:4000],
            "truncated": len(text) > 4000,
        }
        return technical

    if kind == "unknown":
        # 扩展名未知时根据 ffprobe 判断；仍不支持则明确报错。
        try:
            probe = probe_media(p)
        except OperatorError as exc:
            raise OperatorError("UNSUPPORTED_MEDIA_TYPE", f"无法识别素材类型：{p.name}（{exc.message}）") from exc
        if (probe.get("video") or {}).get("width") and (probe.get("video") or {}).get("nb_frames") == 1:
            kind = "image"
        elif probe.get("video"):
            kind = "video"
        elif probe.get("audio"):
            kind = "audio"
        else:
            raise OperatorError("UNSUPPORTED_MEDIA_TYPE", f"不支持的素材类型：{p.name}")
        technical["kind"] = kind

    probe = probe_media(p)
    technical["probe"] = probe
    duration_s = float(probe.get("duration_s") or 0.0)
    video = probe.get("video") or {}
    if kind in ("video", "image"):
        if kind == "image":
            technical["scenes"] = [{
                "index": 0, "start_s": 0.0, "end_s": 0.0,
                "frame_timestamp_s": 0.0, "frame_path": str(p),
            }]
            technical["frames"] = [{"index": 0, "timestamp_s": 0.0, "frame_path": str(p)}]
        else:
            if video.get("duration_s") is not None:
                duration_s = max(duration_s, float(video["duration_s"]))
            cuts: List[float] = []
            try:
                cuts = _detect_scene_cuts(p, scene_threshold, duration_s)
            except OperatorError as exc:
                technical["warnings"].append(exc.message)
            technical["scene_cuts_s"] = cuts
            segs = _scene_segments(duration_s, cuts, max_frames=max_frames, min_scene_s=min_scene_s)
            for idx, (start_s, end_s) in enumerate(segs):
                ts = round((start_s + end_s) / 2.0, 3) if end_s > start_s else 0.0
                frame_path = ev_dir / f"{asset_id}_frame_{idx:02d}.jpg"
                try:
                    _extract_frame(p, ts, frame_path)
                except OperatorError as exc:
                    technical["warnings"].append(exc.message)
                    continue
                scene = {
                    "index": idx, "start_s": start_s, "end_s": end_s,
                    "frame_timestamp_s": ts, "frame_path": str(frame_path),
                }
                technical["scenes"].append(scene)
                technical["frames"].append({"index": idx, "timestamp_s": ts, "frame_path": str(frame_path)})
            if not technical["frames"]:
                technical["warnings"].append("未能提取任何代表帧，请检查 ffmpeg 与素材编码")

    if probe.get("audio") or kind == "audio":
        if not duration_s:
            duration_s = float((probe.get("audio") or {}).get("duration_s") or 0.0)
        technical["audio"] = _audio_info(p, duration_s)

    return technical


def synthesize_speech(
    text: str,
    output_path: str | Path,
    voice: str = "",
    rate: int = 0,
    volume: int = 100,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Local Windows SAPI voiceover synthesis (no Jianying assistant, no cloud TTS required)."""
    if os.name != "nt":
        raise OperatorError("CAPABILITY_MISSING", "jy_audio_tts 仅支持 Windows 本机 SAPI 语音合成")
    if not isinstance(text, str) or not text.strip():
        raise OperatorError("INVALID_ARGUMENT", "text 不能为空")
    text = text.strip()
    if len(text) > 12000:
        raise OperatorError("INVALID_ARGUMENT", "text 过长（最多 12000 字符），请分段合成")
    rate = int(rate)
    volume = int(volume)
    if not -10 <= rate <= 10:
        raise OperatorError("INVALID_ARGUMENT", "rate 需在 -10~10")
    if not 0 <= volume <= 100:
        raise OperatorError("INVALID_ARGUMENT", "volume 需在 0~100")
    out = Path(output_path).expanduser().resolve()
    if out.suffix.lower() != ".wav":
        out = out.with_suffix(".wav")
    if out.exists() and not overwrite:
        raise OperatorError("CONFLICT", f"配音输出已存在：{out}；如需覆盖请先取得用户同意并传 overwrite=true", status="needs_user_action")
    out.parent.mkdir(parents=True, exist_ok=True)
    ps = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps:
        raise OperatorError("CAPABILITY_MISSING", "未找到 powershell.exe，无法调用 Windows SAPI 语音合成")

    work = Path(tempfile.mkdtemp(prefix="jyop_tts_"))
    try:
        text_file = work / "text.txt"
        text_file.write_text(text, encoding="utf-8")
        script_file = work / "tts.ps1"
        script_file.write_text(r'''
param([string]$TextFile,[string]$OutFile,[string]$Voice,[int]$Rate,[int]$Volume)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$text = [System.IO.File]::ReadAllText($TextFile, [System.Text.Encoding]::UTF8)
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voices = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name })
  if ($Voice -and $Voice.Trim()) {
    $term = $Voice.Trim()
    $match = $voices | Where-Object { $_ -eq $term -or $_ -like "*$term*" } | Select-Object -First 1
    if (-not $match) { throw ("voice not found: " + $term + "; available: " + ($voices -join ', ')) }
    $s.SelectVoice($match)
  } else {
    $zh = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1
    if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }
  }
  $s.Rate = [Math]::Max(-10, [Math]::Min(10, $Rate))
  $s.Volume = [Math]::Max(0, [Math]::Min(100, $Volume))
  $s.SetOutputToWaveFile($OutFile)
  $s.Speak($text)
  Write-Output $s.Voice.Name
} finally {
  $s.Dispose()
}
''', encoding="utf-8-sig")
        cmd = [
            ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
            "-File", str(script_file), "-TextFile", str(text_file), "-OutFile", str(out),
            "-Voice", str(voice or ""), "-Rate", str(rate), "-Volume", str(volume),
        ]
        kwargs: Dict[str, Any] = dict(capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        proc = subprocess.run(cmd, **kwargs)
        if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
            detail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-600:]
            raise OperatorError("TTS_FAILED", f"Windows SAPI 语音合成失败：{detail}")
        used_voice = (proc.stdout or "").strip().splitlines()[-1] if (proc.stdout or "").strip() else (voice or "auto")
        return {
            "output_path": str(out),
            "voice": used_voice,
            "rate": rate,
            "volume": volume,
            "chars": len(text),
            "size_bytes": out.stat().st_size,
            "probe": probe_media(out),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def measure_loudness(path: str | Path) -> Dict[str, Any]:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise OperatorError("MEDIA_NOT_FOUND", f"文件不存在：{p}")
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostats", "-i", str(p),
        "-filter_complex", "ebur128=peak=true", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if proc.returncode != 0:
        raise OperatorError("LOUDNESS_FAILED", f"ffmpeg ebur128 失败：{text[-500:]}")
    tail = text[text.rfind("Summary:"):] if "Summary:" in text else text
    m_i = re.search(r"Integrated loudness:\s*\n\s*I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", tail)
    m_p = re.search(r"True peak:\s*\n\s*Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", tail)
    m_lra = re.search(r"Loudness range:\s*\n\s*LRA:\s*(-?\d+(?:\.\d+)?)\s*LU", tail)
    integrated = float(m_i.group(1)) if m_i else None
    true_peak = float(m_p.group(1)) if m_p else None
    lra = float(m_lra.group(1)) if m_lra else None
    checks = {
        "target": "-14 LUFS ±1 LU",
        "target_met": integrated is not None and -15.0 <= integrated <= -13.0,
        "true_peak_le_minus_1": true_peak is not None and true_peak <= -1.0,
        "no_clipping": true_peak is not None and true_peak <= -0.1,
    }
    return {
        "path": str(p),
        "integrated_lufs": integrated,
        "true_peak_dbtp": true_peak,
        "loudness_range_lu": lra,
        "checks": checks,
    }


def validate_export(
    path: str | Path,
    expected_duration_s: Optional[float] = None,
    duration_tolerance_s: float = 0.5,
    expected_width: Optional[int] = None,
    expected_height: Optional[int] = None,
    expected_fps: Optional[float] = None,
    require_video: bool = True,
    require_audio: bool = True,
) -> Dict[str, Any]:
    p = Path(path).expanduser().resolve()
    probe = probe_media(p)
    issues: List[str] = []
    video = probe.get("video")
    audio = probe.get("audio")
    if require_video and not video:
        issues.append("缺少视频流")
    if require_audio and not audio:
        issues.append("缺少音频流")
    if video:
        if expected_width is not None and video.get("width") != expected_width:
            issues.append(f"宽度不符：{video.get('width')} != {expected_width}")
        if expected_height is not None and video.get("height") != expected_height:
            issues.append(f"高度不符：{video.get('height')} != {expected_height}")
        if expected_fps is not None and video.get("fps") is not None and abs(float(video["fps"]) - expected_fps) > 0.01:
            issues.append(f"帧率不符：{video.get('fps')} != {expected_fps}")
    duration = video.get("duration_s") if video and video.get("duration_s") is not None else probe.get("duration_s")
    duration_settled = (video.get("duration_s") if video else probe.get("duration_s")) or probe.get("duration_s")
    if expected_duration_s is not None:
        if duration_settled is None or abs(float(duration_settled) - float(expected_duration_s)) > duration_tolerance_s:
            issues.append(f"时长偏差超限：{duration_settled} vs 期望 {expected_duration_s} ±{duration_tolerance_s}s")
    checks = {
        "playable_container": bool(video and audio),
        "video_codec_h264": bool(video and video.get("codec_name") == "h264"),
        "audio_codec_aac": bool(audio and audio.get("codec_name") == "aac"),
        "duration_ok": not any("时长" in i for i in issues),
        "resolution_ok": not any(("宽度" in i or "高度" in i) for i in issues),
        "fps_ok": not any("帧率" in i for i in issues),
    }
    return {
        "status": "passed" if not issues else "failed",
        "valid": not issues,
        "issues": issues,
        "checks": checks,
        "probe": probe,
        "video_duration_s": video.get("duration_s") if video else None,
        "container_duration_s": probe.get("duration_s"),
    }


def collect_environment_info() -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "package_root": str(PACKAGE_ROOT),
        "data_dir": os.environ.get("JY_OPERATOR_DATA_DIR") or "",
    }
    try:
        exe = find_jianying_exe()
        info["jianying"] = {
            "exe": str(exe),
            "version": parse_version_from_exe(exe),
            "running_pids": find_running_jianying_pids(),
            "baseline": JIANYING_BASELINE_VERSION,
            "supported": jianying_version_info()["supported"],
            "baseline_verified": jianying_version_info()["baseline_verified"],
        }
    except OperatorError as exc:
        info["jianying"] = {"error": exc.message}
    try:
        root = find_draft_root()
        info["draft_root"] = str(root)
    except OperatorError as exc:
        info["draft_root_error"] = exc.message
    try:
        catalog = load_catalog()
        info["catalog_verified_on"] = catalog.get("verified_on")
        info["catalog"] = {
            "transitions": [t.get("name") for t in catalog.get("transitions", [])],
            "video_effects": [e.get("name") for e in catalog.get("video_effects", [])],
            "fonts": [f.get("name") for f in catalog.get("fonts", [])],
            "keyframe_properties": catalog.get("keyframe_properties", []),
        }
    except OperatorError as exc:
        info["catalog_error"] = exc.message
    try:
        info["ffprobe"] = ffprobe_exe()
        info["ffmpeg"] = ffmpeg_exe()
    except OperatorError as exc:
        info["ffmpeg_error"] = exc.message
    return info