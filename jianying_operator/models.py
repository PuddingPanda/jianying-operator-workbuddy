# -*- coding: utf-8 -*-
"""project.json domain model, validation and deterministic edit helpers.

The project model is the single source of truth. JianyingPro draft files are
only compiled artifacts.
"""
from __future__ import annotations

import copy
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .constants import (
    CONFIRMATION_POINTS,
    CONFIRMATION_STATUSES,
    MODES,
    SCHEMA_VERSION,
    TRACK_TYPES,
)


class OperatorError(Exception):
    def __init__(self, code: str, message: str, details: Any = None, status: str = "failed"):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.status = status

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}_{secrets.token_hex(3)}"


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _as_pos_int(v: Any, field: str, minimum: int = 1) -> int:
    if not _is_int(v) or v < minimum:
        raise OperatorError("INVALID_ARGUMENT", f"{field} 必须是 >= {minimum} 的整数")
    return int(v)


def _as_nonneg_int(v: Any, field: str) -> int:
    if not _is_int(v) or v < 0:
        raise OperatorError("INVALID_ARGUMENT", f"{field} 必须是 >= 0 的整数（微秒）")
    return int(v)


def _as_number(v: Any, field: str, minimum: Optional[float] = None, maximum: Optional[float] = None) -> float:
    if not _is_num(v):
        raise OperatorError("INVALID_ARGUMENT", f"{field} 必须是数字")
    val = float(v)
    if minimum is not None and val < minimum:
        raise OperatorError("INVALID_ARGUMENT", f"{field} 必须 >= {minimum}")
    if maximum is not None and val > maximum:
        raise OperatorError("INVALID_ARGUMENT", f"{field} 必须 <= {maximum}")
    return val


def default_clip_settings() -> Dict[str, float]:
    return {"scale_x": 1.0, "scale_y": 1.0, "transform_x": 0.0, "transform_y": 0.0, "rotation": 0.0, "alpha": 1.0}


def default_text_style() -> Dict[str, Any]:
    return {"size": 8.0, "bold": False, "italic": False, "underline": False, "color": [1.0, 1.0, 1.0], "alpha": 1.0, "align": 0, "auto_wrapping": True, "max_line_width": 0.82}


def create_project_dict(
    project_id: str,
    name: str,
    output_dir: Path,
    goal: str = "",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    mode: str = "standard",
) -> Dict[str, Any]:
    if not name or not str(name).strip():
        raise OperatorError("INVALID_ARGUMENT", "项目 name 不能为空")
    if mode not in MODES:
        raise OperatorError("INVALID_ARGUMENT", f"mode 只能是 {sorted(MODES)}")
    width = _as_pos_int(width, "width", 16)
    height = _as_pos_int(height, "height", 16)
    fps = _as_pos_int(fps, "fps", 1)
    ts = now_iso()
    output_dir.mkdir(parents=True, exist_ok=True)
    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "name": name.strip(),
        "goal": goal or "",
        "mode": mode,
        "mode_history": [{"mode": mode, "at": ts, "note": "创建项目时设定"}],
        "created_at": ts,
        "updated_at": ts,
        "revision": 1,
        "revision_log": [{"revision": 1, "at": ts, "reason": "create", "tool": "jy_project_create", "summary": "创建 project.json"}],
        "status": "draft",
        "canvas": {"width": width, "height": height, "fps": fps},
        "output": {
            "dir": str(output_dir),
            "filename": "final.mp4",
            "format": "mp4",
            "video_codec": "h264",
            "audio_codec": "aac",
            "overwrite": False,
        },
        "source_paths": [],
        "assets": [],
        "confirmations": [
            {"point": p, "status": "pending", "summary": "", "round": 0, "updated_at": None}
            for p in CONFIRMATION_POINTS
        ],
        "tracks": [],
        "draft": None,
        "exports": [],
        "notes": "",
    }


def clone_project(project: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(project)


def confirmation_by_point(project: Dict[str, Any], point: str) -> Dict[str, Any]:
    if point not in CONFIRMATION_POINTS:
        raise OperatorError("INVALID_ARGUMENT", f"未知确认点 {point!r}，允许值：{CONFIRMATION_POINTS}")
    for item in project.get("confirmations", []):
        if item.get("point") == point:
            return item
    raise OperatorError("PRECONDITION_FAILED", f"project 缺少确认点 {point}")


def confirm_point(project: Dict[str, Any], point: str, decision: str, summary: str) -> Dict[str, Any]:
    if decision not in CONFIRMATION_STATUSES:
        raise OperatorError("INVALID_ARGUMENT", f"decision 只能是 {sorted(CONFIRMATION_STATUSES)}")
    if decision == "confirmed" and not (summary or "").strip():
        raise OperatorError("INVALID_ARGUMENT", "确认时必须提供 summary（复述给用户确认的内容摘要）")
    item = confirmation_by_point(project, point)
    item["status"] = decision
    item["summary"] = (summary or "").strip()
    item["round"] = int(item.get("round") or 0) + 1
    item["updated_at"] = now_iso()
    project["notes"] = project.get("notes") or ""
    return item


def set_mode(project: Dict[str, Any], mode: str, enabled_by_user: bool, note: str = "") -> Dict[str, Any]:
    if mode not in MODES:
        raise OperatorError("INVALID_ARGUMENT", f"mode 只能是 {sorted(MODES)}")
    if mode == "fast" and enabled_by_user is not True:
        raise OperatorError(
            "PRECONDITION_FAILED",
            "快速模式只能由用户明确要求启用（enabled_by_user 必须为 true）；Agent 不得自行推断启用",
        )
    if project.get("mode") == mode:
        return project
    ts = now_iso()
    project["mode"] = mode
    project.setdefault("mode_history", []).append({"mode": mode, "at": ts, "note": note or ("用户明确启用快速模式" if mode == "fast" else "用户退出快速模式")})
    return project


def set_output(project: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
    out = project.setdefault("output", {})
    if "dir" in kwargs and kwargs["dir"] is not None:
        d = Path(str(kwargs["dir"])).expanduser().resolve()
        d.mkdir(parents=True, exist_ok=True)
        out["dir"] = str(d)
    if "filename" in kwargs and kwargs["filename"] is not None:
        fn = str(kwargs["filename"]).strip()
        if not fn or any(ch in fn for ch in '<>:"/\\|?*'):
            raise OperatorError("INVALID_ARGUMENT", "filename 不能为空且不能包含路径字符")
        if not fn.lower().endswith(".mp4"):
            fn += ".mp4"
        out["filename"] = fn
    if "overwrite" in kwargs and kwargs["overwrite"] is not None:
        out["overwrite"] = bool(kwargs["overwrite"])
    canvas = project.setdefault("canvas", {})
    if "width" in kwargs and kwargs["width"] is not None:
        canvas["width"] = _as_pos_int(kwargs["width"], "width", 16)
    if "height" in kwargs and kwargs["height"] is not None:
        canvas["height"] = _as_pos_int(kwargs["height"], "height", 16)
    if "fps" in kwargs and kwargs["fps"] is not None:
        canvas["fps"] = _as_pos_int(kwargs["fps"], "fps", 1)
    return project


def get_track(project: Dict[str, Any], track_id: str, track_type: Optional[str] = None) -> Dict[str, Any]:
    for tr in project.get("tracks", []):
        if tr.get("id") == track_id:
            if track_type and tr.get("type") != track_type:
                raise OperatorError("INVALID_ARGUMENT", f"轨道 {track_id} 类型为 {tr.get('type')}，不是 {track_type}")
            return tr
    raise OperatorError("NOT_FOUND", f"找不到轨道 {track_id}")


def get_clip(project: Dict[str, Any], track_id: str, clip_id: str) -> tuple[Dict[str, Any], Dict[str, Any]]:
    track = get_track(project, track_id)
    for clip in track.get("segments", []):
        if clip.get("clip_id") == clip_id:
            return track, clip
    raise OperatorError("NOT_FOUND", f"轨道 {track_id} 中找不到片段 {clip_id}")


def add_track(project: Dict[str, Any], track_type: str, name: Optional[str] = None, track_id: Optional[str] = None, order: Optional[int] = None) -> Dict[str, Any]:
    if track_type not in TRACK_TYPES:
        raise OperatorError("INVALID_ARGUMENT", f"track_type 只能是 {sorted(TRACK_TYPES)}")
    tracks = project.setdefault("tracks", [])
    existing_ids = {t.get("id") for t in tracks}
    if track_id:
        if track_id in existing_ids:
            raise OperatorError("CONFLICT", f"轨道 ID {track_id} 已存在")
        tid = track_id
    else:
        same = [t for t in tracks if t.get("type") == track_type]
        prefix = {"video": "V", "audio": "A", "text": "T"}[track_type]
        n = len(same) + 1
        while f"{prefix}{n}" in existing_ids:
            n += 1
        tid = f"{prefix}{n}"
    if order is None:
        order = len(tracks)
    if not _is_int(order):
        raise OperatorError("INVALID_ARGUMENT", "order 必须是整数")
    track = {
        "id": tid,
        "type": track_type,
        "name": name or f"{tid}_{track_type}",
        "order": int(order),
        "locked": False,
        "segments": [],
    }
    tracks.append(track)
    tracks.sort(key=lambda t: (t.get("order", 0), t.get("id", "")))
    return track


def _validate_clip_settings(clip: Dict[str, Any]) -> Dict[str, Any]:
    base = default_clip_settings()
    if "clip" in clip and clip["clip"] is not None:
        if not isinstance(clip["clip"], dict):
            raise OperatorError("INVALID_ARGUMENT", "clip 必须是对象")
        base.update(clip["clip"])
    for k in ("scale_x", "scale_y"):
        base[k] = _as_number(base[k], f"clip.{k}", 0.01, 20.0)
    for k in ("transform_x", "transform_y", "rotation"):
        base[k] = _as_number(base[k], f"clip.{k}", -100.0, 100.0)
    base["alpha"] = _as_number(base["alpha"], "clip.alpha", 0.0, 1.0)
    return base


def _make_segment_base(clip_id: str, path: str) -> Dict[str, Any]:
    p = Path(str(path)).expanduser().resolve()
    if not p.is_file():
        raise OperatorError("MEDIA_NOT_FOUND", f"素材文件不存在：{p}")
    try:
        with p.open("rb") as fh:
            fh.read(1)
    except PermissionError as exc:
        raise OperatorError("PERMISSION_DENIED", f"素材文件无读取权限：{p}", status="needs_user_action") from exc
    except OSError as exc:
        raise OperatorError("MEDIA_NOT_READABLE", f"素材文件无法读取：{p}（{exc}）", status="needs_user_action") from exc
    return {"clip_id": clip_id, "path": str(p)}


def add_video_clip(
    project: Dict[str, Any],
    track_id: str,
    path: str,
    duration_us: int,
    target_start_us: int = 0,
    source_start_us: int = 0,
    speed: float = 1.0,
    volume: float = 1.0,
    clip: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    track = get_track(project, track_id, "video")
    duration_us = _as_pos_int(duration_us, "duration_us")
    target_start_us = _as_nonneg_int(target_start_us, "target_start_us")
    source_start_us = _as_nonneg_int(source_start_us, "source_start_us")
    speed = _as_number(speed, "speed", 0.1, 10.0)
    volume = _as_number(volume, "volume", 0.0, 2.0)
    seg = _make_segment_base(new_id("seg"), path)
    seg.update({
        "duration_us": duration_us,
        "target_start_us": target_start_us,
        "source_start_us": source_start_us,
        "source_duration_us": int(round(duration_us * speed)),
        "speed": speed,
        "volume": volume,
        "clip": _validate_clip_settings({"clip": clip or {}}),
        "effects": [],
        "transition": None,
        "keyframes": [],
    })
    track.setdefault("segments", []).append(seg)
    return seg


def add_audio_clip(
    project: Dict[str, Any],
    track_id: str,
    path: str,
    duration_us: int,
    target_start_us: int = 0,
    source_start_us: int = 0,
    speed: float = 1.0,
    volume: float = 1.0,
    fade_in_us: int = 0,
    fade_out_us: int = 0,
) -> Dict[str, Any]:
    track = get_track(project, track_id, "audio")
    duration_us = _as_pos_int(duration_us, "duration_us")
    target_start_us = _as_nonneg_int(target_start_us, "target_start_us")
    source_start_us = _as_nonneg_int(source_start_us, "source_start_us")
    speed = _as_number(speed, "speed", 0.1, 10.0)
    volume = _as_number(volume, "volume", 0.0, 2.0)
    fade_in_us = _as_nonneg_int(fade_in_us, "fade_in_us")
    fade_out_us = _as_nonneg_int(fade_out_us, "fade_out_us")
    if fade_in_us + fade_out_us > duration_us:
        raise OperatorError("INVALID_ARGUMENT", "fade_in_us + fade_out_us 不能超过 duration_us")
    seg = _make_segment_base(new_id("seg"), path)
    seg.update({
        "duration_us": duration_us,
        "target_start_us": target_start_us,
        "source_start_us": source_start_us,
        "source_duration_us": int(round(duration_us * speed)),
        "speed": speed,
        "volume": volume,
        "fade_in_us": fade_in_us,
        "fade_out_us": fade_out_us,
        "keyframes": [],
    })
    track.setdefault("segments", []).append(seg)
    return seg


def add_text_clip(
    project: Dict[str, Any],
    track_id: str,
    text: str,
    duration_us: int,
    target_start_us: int = 0,
    style: Optional[Dict[str, Any]] = None,
    clip: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    track = get_track(project, track_id, "text")
    if not isinstance(text, str) or not text.strip():
        raise OperatorError("INVALID_ARGUMENT", "字幕 text 不能为空")
    duration_us = _as_pos_int(duration_us, "duration_us")
    target_start_us = _as_nonneg_int(target_start_us, "target_start_us")
    st = default_text_style()
    if style:
        if not isinstance(style, dict):
            raise OperatorError("INVALID_ARGUMENT", "style 必须是对象")
        st.update(style)
    if "size" in st:
        st["size"] = _as_number(st["size"], "style.size", 1.0, 60.0)
    seg = {
        "clip_id": new_id("seg"),
        "duration_us": duration_us,
        "target_start_us": target_start_us,
        "text": text.strip(),
        "style": st,
        "clip": _validate_clip_settings({"clip": clip or {}}),
    }
    track.setdefault("segments", []).append(seg)
    return seg


def list_clip(project: Dict[str, Any], clip_id: str) -> Dict[str, Any]:
    for tr in project.get("tracks", []):
        for seg in tr.get("segments", []):
            if seg.get("clip_id") == clip_id:
                return seg
    raise OperatorError("NOT_FOUND", f"找不到片段 {clip_id}")


def add_effect(project: Dict[str, Any], track_id: str, clip_id: str, name: str, catalog: Dict[str, Any]) -> Dict[str, Any]:
    track = get_track(project, track_id, "video")
    _, seg = get_clip(project, track_id, clip_id)
    names = {e.get("name") for e in catalog.get("video_effects", [])}
    if name not in names:
        raise OperatorError("RESOURCE_NOT_VERIFIED", f"特效 {name!r} 不在本机实测目录中；可选：{sorted(names)}")
    item = {"name": name, "added_at": now_iso()}
    seg.setdefault("effects", []).append(item)
    return item


def add_transition(project: Dict[str, Any], track_id: str, clip_id: str, name: str, duration_us: Optional[int], catalog: Dict[str, Any]) -> Dict[str, Any]:
    get_track(project, track_id, "video")
    _, seg = get_clip(project, track_id, clip_id)
    matches = [t for t in catalog.get("transitions", []) if t.get("name") == name]
    if not matches:
        raise OperatorError("RESOURCE_NOT_VERIFIED", f"转场 {name!r} 不在本机实测目录中")
    if seg.get("transition"):
        raise OperatorError("CONFLICT", "该片段已有转场（转场加在前一段片段上）")
    if duration_us is None:
        duration_us = int(matches[0].get("default_duration_us") or 500000)
    duration_us = _as_pos_int(duration_us, "duration_us")
    if duration_us > int(seg.get("duration_us", 0)):
        raise OperatorError("INVALID_ARGUMENT", "转场时长不能超过片段时长")
    seg["transition"] = {"name": name, "duration_us": duration_us}
    return seg["transition"]


def add_keyframe(project: Dict[str, Any], track_id: str, clip_id: str, property_name: str, time_offset_us: int, value: float, catalog: Dict[str, Any]) -> Dict[str, Any]:
    track = get_track(project, track_id)
    _, seg = get_clip(project, track_id, clip_id)
    allowed = set(catalog.get("keyframe_properties", []))
    if track["type"] == "text":
        raise OperatorError("INVALID_ARGUMENT", "文本片段暂不支持关键帧")
    if property_name not in allowed:
        raise OperatorError("RESOURCE_NOT_VERIFIED", f"关键帧属性 {property_name!r} 不在实测目录中")
    if track["type"] == "audio" and property_name != "volume":
        raise OperatorError("INVALID_ARGUMENT", "音频轨道只支持 volume 关键帧")
    if track["type"] == "video" and property_name == "volume":
        # pyJianYingDraft 的视频关键帧属性也可以支持 volume，但当前探针只验证了 alpha；先不放开。
        raise OperatorError("RESOURCE_NOT_VERIFIED", "视频片段 volume 关键帧尚未在本机验证")
    time_offset_us = _as_nonneg_int(time_offset_us, "time_offset_us")
    if time_offset_us > int(seg.get("duration_us", 0)):
        raise OperatorError("INVALID_ARGUMENT", "关键帧时间偏移不能超过片段时长")
    value = _as_number(value, "value")
    if property_name == "alpha" and not (0.0 <= value <= 1.0):
        raise OperatorError("INVALID_ARGUMENT", "alpha 关键帧值需在 0~1")
    if property_name == "volume" and not (0.0 <= value <= 2.0):
        raise OperatorError("INVALID_ARGUMENT", "volume 关键帧值需在 0~2")
    if property_name in ("scale_x", "scale_y") and value <= 0:
        raise OperatorError("INVALID_ARGUMENT", "缩放关键帧值必须 > 0")
    kf = {"property": property_name, "time_offset_us": time_offset_us, "value": value}
    seg.setdefault("keyframes", []).append(kf)
    return kf


def update_clip(project: Dict[str, Any], track_id: str, clip_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(patch, dict) or not patch:
        raise OperatorError("INVALID_ARGUMENT", "patch 不能为空对象")
    track, seg = get_clip(project, track_id, clip_id)
    allowed_video = {"volume", "speed", "clip", "fade_in_us", "fade_out_us"}
    allowed_text = {"text", "style", "clip"}
    allowed = allowed_text if track["type"] == "text" else (allowed_video | ({"fade_in_us", "fade_out_us"} if track["type"] == "audio" else set()))
    unknown = set(patch) - allowed
    if unknown:
        raise OperatorError("INVALID_ARGUMENT", f"该轨道类型不允许修改字段：{sorted(unknown)}；允许：{sorted(allowed)}")
    if "volume" in patch:
        seg["volume"] = _as_number(patch["volume"], "volume", 0.0, 2.0)
    if "speed" in patch and track["type"] != "text":
        seg["speed"] = _as_number(patch["speed"], "speed", 0.1, 10.0)
        seg["source_duration_us"] = int(round(int(seg["duration_us"]) * float(seg["speed"])))
    if "clip" in patch:
        seg["clip"] = _validate_clip_settings({"clip": patch["clip"]})
    if "text" in patch and track["type"] == "text":
        if not str(patch["text"]).strip():
            raise OperatorError("INVALID_ARGUMENT", "text 不能为空")
        seg["text"] = str(patch["text"]).strip()
    if "style" in patch and track["type"] == "text":
        if not isinstance(patch["style"], dict):
            raise OperatorError("INVALID_ARGUMENT", "style 必须是对象")
        merged = dict(seg.get("style") or default_text_style())
        merged.update(patch["style"])
        seg["style"] = merged
    for k in ("fade_in_us", "fade_out_us"):
        if k in patch:
            val = _as_nonneg_int(patch[k], k)
            if val > int(seg.get("duration_us", 0)):
                raise OperatorError("INVALID_ARGUMENT", f"{k} 不能超过 duration_us")
            seg[k] = val
    if int(seg.get("fade_in_us", 0)) + int(seg.get("fade_out_us", 0)) > int(seg.get("duration_us", 0)):
        raise OperatorError("INVALID_ARGUMENT", "淡入 + 淡出不能超过片段时长")
    return seg


ASSET_ANALYSIS_STATUSES = {"technical_only", "model_analyzed"}


def find_asset(project: Dict[str, Any], asset_id: Optional[str] = None, path: Optional[str] = None) -> Dict[str, Any]:
    assets = project.get("assets") or []
    if asset_id:
        for asset in assets:
            if asset.get("asset_id") == asset_id:
                return asset
        raise OperatorError("NOT_FOUND", f"找不到素材分析记录：{asset_id}")
    if path:
        resolved = str(Path(str(path)).expanduser().resolve())
        for asset in assets:
            if str(Path(str(asset.get("path", ""))).expanduser().resolve()) == resolved:
                return asset
        raise OperatorError("NOT_FOUND", f"素材尚未做技术解析：{resolved}")
    raise OperatorError("INVALID_ARGUMENT", "必须提供 asset_id 或 path")


def register_asset_technical(project: Dict[str, Any], technical: Dict[str, Any]) -> Dict[str, Any]:
    """Store deterministic local analysis facts for one asset, preserving any model analysis."""
    if not isinstance(technical, dict) or not technical.get("asset_id") or not technical.get("path"):
        raise OperatorError("INVALID_ARGUMENT", "technical 必须包含 asset_id 与 path")
    assets = project.setdefault("assets", [])
    existing = None
    for asset in assets:
        if asset.get("asset_id") == technical["asset_id"]:
            existing = asset
            break
    if existing is None:
        existing = {
            "asset_id": technical["asset_id"],
            "path": technical["path"],
            "kind": technical.get("kind"),
            "analysis_status": "technical_only",
            "technical": {},
            "analysis": None,
            "analyzed_at": None,
        }
        assets.append(existing)
    existing["path"] = technical["path"]
    existing["name"] = technical.get("name")
    existing["kind"] = technical.get("kind")
    existing["size_bytes"] = technical.get("size_bytes")
    existing["technical"] = copy.deepcopy(technical)
    existing["technical_analyzed_at"] = technical.get("technical_analyzed_at") or now_iso()
    if existing.get("analysis"):
        existing["analysis_status"] = "model_analyzed"
    else:
        existing["analysis_status"] = "technical_only"
    return existing


def _asset_duration_s(asset: Dict[str, Any]) -> Optional[float]:
    technical = asset.get("technical") or {}
    probe = technical.get("probe") or {}
    values: List[float] = []
    if isinstance(probe.get("duration_s"), (int, float)):
        values.append(float(probe["duration_s"]))
    video = probe.get("video") or {}
    if isinstance(video.get("duration_s"), (int, float)):
        values.append(float(video["duration_s"]))
    scenes = technical.get("scenes") or []
    if scenes:
        try:
            values.append(max(float(s.get("end_s") or 0.0) for s in scenes))
        except Exception:  # noqa: BLE001
            pass
    return max(values) if values else None


def validate_asset_analysis(analysis: Dict[str, Any], asset: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not isinstance(analysis, dict):
        raise OperatorError("INVALID_ARGUMENT", "analysis 必须是对象")
    summary = analysis.get("summary")
    if not isinstance(summary, str) or len(summary.strip()) < 10:
        raise OperatorError(
            "INVALID_ARGUMENT",
            "analysis.summary 必须是至少 10 个字符的详细内容描述（主体、场景、动作、景别、运镜、光线/色彩、画质等），不能只写文件名或一句标签",
        )
    tags = analysis.get("tags")
    if not isinstance(tags, list) or not [t for t in tags if isinstance(t, str) and t.strip()]:
        raise OperatorError("INVALID_ARGUMENT", "analysis.tags 必须是非空字符串列表（至少 1 个标签）")
    normalized: Dict[str, Any] = {
        "summary": summary.strip(),
        "content_type": str(analysis.get("content_type") or "").strip(),
        "subjects": [],
        "actions": [],
        "setting": str(analysis.get("setting") or "").strip(),
        "shot_types": [],
        "camera_motion": str(analysis.get("camera_motion") or "").strip(),
        "mood": str(analysis.get("mood") or "").strip(),
        "tags": [str(t).strip() for t in tags if isinstance(t, str) and t.strip()],
        "quality": {},
        "segments": [],
        "suggested_role": str(analysis.get("suggested_role") or "").strip(),
        "risks": [],
        "on_screen_text": str(analysis.get("on_screen_text") or "").strip(),
        "analyzed_by": str(analysis.get("analyzed_by") or "host_model").strip() or "host_model",
    }
    for field in ("subjects", "actions", "shot_types", "risks"):
        val = analysis.get(field)
        if val is None:
            continue
        if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
            raise OperatorError("INVALID_ARGUMENT", f"analysis.{field} 必须是字符串列表")
        normalized[field] = [x.strip() for x in val if x.strip()]
    quality = analysis.get("quality")
    if quality is not None:
        if not isinstance(quality, dict):
            raise OperatorError("INVALID_ARGUMENT", "analysis.quality 必须是对象（可含 score/issues）")
        q: Dict[str, Any] = {}
        if "score" in quality:
            q["score"] = _as_number(quality["score"], "analysis.quality.score", 0.0, 100.0)
        issues = quality.get("issues")
        if issues is not None:
            if not isinstance(issues, list) or any(not isinstance(x, str) for x in issues):
                raise OperatorError("INVALID_ARGUMENT", "analysis.quality.issues 必须是字符串列表")
            q["issues"] = [x.strip() for x in issues if x.strip()]
        normalized["quality"] = q
    segments = analysis.get("segments")
    if segments is not None:
        if not isinstance(segments, list):
            raise OperatorError("INVALID_ARGUMENT", "analysis.segments 必须是对象列表")
        max_dur = _asset_duration_s(asset) if asset else None
        for i, seg in enumerate(segments):
            if not isinstance(seg, dict):
                raise OperatorError("INVALID_ARGUMENT", f"analysis.segments[{i}] 必须是对象")
            start = _as_number(seg.get("start_s"), f"analysis.segments[{i}].start_s", 0.0, None)
            end = _as_number(seg.get("end_s"), f"analysis.segments[{i}].end_s", 0.0, None)
            if end < start:
                raise OperatorError("INVALID_ARGUMENT", f"analysis.segments[{i}].end_s 不能小于 start_s")
            if max_dur is not None and end > max_dur + 0.5:
                raise OperatorError("INVALID_ARGUMENT", f"analysis.segments[{i}].end_s={end} 超出素材时长 {max_dur:.2f}s")
            desc = seg.get("description")
            if not isinstance(desc, str) or len(desc.strip()) < 4:
                raise OperatorError("INVALID_ARGUMENT", f"analysis.segments[{i}].description 必须具体描述该时间段的画面/声音内容")
            item: Dict[str, Any] = {
                "start_s": round(start, 3), "end_s": round(end, 3), "description": desc.strip(),
                "visual": str(seg.get("visual") or "").strip(),
                "audio": str(seg.get("audio") or "").strip(),
                "usage": str(seg.get("usage") or "").strip(),
                "on_screen_text": str(seg.get("on_screen_text") or "").strip(),
            }
            if "confidence" in seg and seg["confidence"] is not None:
                item["confidence"] = _as_number(seg["confidence"], f"analysis.segments[{i}].confidence", 0.0, 1.0)
            normalized["segments"].append(item)
    kind = (asset or {}).get("kind") or normalized.get("content_type")
    if kind in ("video", "audio") and not normalized["segments"]:
        raise OperatorError("INVALID_ARGUMENT", "视频/音频素材的 analysis.segments 不能为空：必须按时间给出分段详细描述")
    return normalized


def record_asset_analysis(project: Dict[str, Any], asset_id: str, analysis: Dict[str, Any]) -> Dict[str, Any]:
    asset = find_asset(project, asset_id=asset_id)
    normalized = validate_asset_analysis(analysis, asset=asset)
    asset["analysis"] = normalized
    asset["analysis_status"] = "model_analyzed"
    asset["analyzed_at"] = now_iso()
    return asset


def compile_ready_errors(project: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    required = ("task_goal", "materials", "edit_plan")
    for p in required:
        try:
            item = confirmation_by_point(project, p)
        except OperatorError as exc:
            errors.append(exc.message)
            continue
        if item.get("status") != "confirmed":
            errors.append(f"确认点 {p} 尚未 confirmed（当前 {item.get('status')}）")
    vtracks = [t for t in project.get("tracks", []) if t.get("type") == "video"]
    if not vtracks or not any(t.get("segments") for t in vtracks):
        errors.append("至少需要一条含片段的视频轨道才能编译")
    if len(project.get("tracks", [])) < 1:
        errors.append("project 没有轨道")
    # 逐个素材模型分析门禁：所有被引用的视频/音频素材都必须有 model_analyzed 的详细描述，
    # 只做 ffprobe/抽帧等技术解析不够，避免 Agent 凭文件名/时长直接粗剪。
    assets_by_path: Dict[str, Dict[str, Any]] = {}
    for asset in project.get("assets") or []:
        if asset.get("path"):
            assets_by_path[str(Path(str(asset["path"])).expanduser().resolve())] = asset
    checked: set = set()
    for tr in project.get("tracks", []):
        if tr.get("type") == "text":
            continue
        for seg in tr.get("segments", []):
            raw_path = seg.get("path")
            if not raw_path:
                continue
            key = str(Path(str(raw_path)).expanduser().resolve())
            if key in checked:
                continue
            checked.add(key)
            name = Path(key).name
            asset = assets_by_path.get(key)
            if asset is None:
                errors.append(f"素材 {name} 尚未逐个分析：需先调用 jy_asset_prepare_analysis 与 jy_asset_record_analysis")
            elif asset.get("analysis_status") != "model_analyzed":
                errors.append(f"素材 {name} 仅有技术解析，缺少模型逐个描述（analysis_status={asset.get('analysis_status')}）")
    return errors


def export_ready_errors(project: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    for p in CONFIRMATION_POINTS:
        it = confirmation_by_point(project, p)
        if it.get("status") != "confirmed":
            errors.append(f"确认点 {p} 尚未 confirmed（当前 {it.get('status')}），禁止导出")
    return errors


def validate_project(project: Dict[str, Any], catalog: Optional[Dict[str, Any]] = None) -> List[str]:
    errors: List[str] = []
    if not isinstance(project, dict):
        return ["project 不是对象"]
    if project.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version 不匹配")
    if not str(project.get("project_id", "")).startswith("prj_"):
        errors.append("project_id 非法")
    if project.get("mode") not in MODES:
        errors.append("mode 非法")
    canvas = project.get("canvas") or {}
    for k in ("width", "height", "fps"):
        if not _is_int(canvas.get(k)) or canvas.get(k, 0) <= 0:
            errors.append(f"canvas.{k} 非法")
    cps = project.get("confirmations") or []
    points = [c.get("point") for c in cps]
    if set(points) != set(CONFIRMATION_POINTS) or len(points) != len(set(points)):
        errors.append("confirmations 必须且只能包含 5 个确认点")
    for c in cps:
        if c.get("status") not in CONFIRMATION_STATUSES:
            errors.append(f"确认点 {c.get('point')} 状态非法")
    assets = project.get("assets")
    if assets is not None:
        if not isinstance(assets, list):
            errors.append("assets 必须是列表")
        else:
            seen_asset_ids: set = set()
            for i, asset in enumerate(assets):
                if not isinstance(asset, dict):
                    errors.append(f"assets[{i}] 必须是对象")
                    continue
                aid = asset.get("asset_id")
                if not isinstance(aid, str) or not aid:
                    errors.append(f"assets[{i}].asset_id 非法")
                elif aid in seen_asset_ids:
                    errors.append(f"素材 asset_id 重复：{aid}")
                seen_asset_ids.add(aid)
                if not asset.get("path"):
                    errors.append(f"assets[{i}].path 为空")
                if asset.get("analysis_status") not in ASSET_ANALYSIS_STATUSES:
                    errors.append(f"assets[{i}].analysis_status 非法：{asset.get('analysis_status')!r}")
                if asset.get("analysis_status") == "model_analyzed" and not isinstance(asset.get("analysis"), dict):
                    errors.append(f"assets[{i}] 标记为 model_analyzed 但缺少 analysis")
    track_ids: set = set()
    clip_ids: set = set()
    effects_names = {e.get("name") for e in (catalog or {}).get("video_effects", [])} if catalog else None
    transitions_names = {e.get("name") for e in (catalog or {}).get("transitions", [])} if catalog else None
    for tr in project.get("tracks", []):
        tid = tr.get("id")
        ttype = tr.get("type")
        if not tid or tid in track_ids:
            errors.append(f"轨道 ID 重复或为空：{tid!r}")
        track_ids.add(tid)
        if ttype not in TRACK_TYPES:
            errors.append(f"轨道 {tid} 类型非法：{ttype!r}")
        if not isinstance(tr.get("segments"), list):
            errors.append(f"轨道 {tid} segments 不是列表")
            continue
        for seg in tr.get("segments", []):
            cid = seg.get("clip_id")
            if not cid or cid in clip_ids:
                errors.append(f"片段 ID 重复或为空：{cid!r}")
            clip_ids.add(cid)
            if not _is_int(seg.get("duration_us")) or seg.get("duration_us", 0) <= 0:
                errors.append(f"片段 {cid} duration_us 非法")
            if not _is_int(seg.get("target_start_us")) or seg.get("target_start_us", -1) < 0:
                errors.append(f"片段 {cid} target_start_us 非法")
            if ttype == "text":
                if not str(seg.get("text", "")).strip():
                    errors.append(f"字幕片段 {cid} text 为空")
                continue
            p = seg.get("path")
            if not p or not Path(p).is_file():
                errors.append(f"片段 {cid} 素材不存在：{p}")
            if not _is_int(seg.get("source_start_us")) or seg.get("source_start_us", -1) < 0:
                errors.append(f"片段 {cid} source_start_us 非法")
            if ttype == "video":
                cls = seg.get("clip") or {}
                for k in ("scale_x", "scale_y"):
                    if not _is_num(cls.get(k)) or cls.get(k, 0) <= 0:
                        errors.append(f"片段 {cid} clip.{k} 非法")
                if not _is_num(cls.get("alpha")) or not (0 <= cls.get("alpha", -1) <= 1):
                    errors.append(f"片段 {cid} clip.alpha 非法")
                for eff in seg.get("effects", []):
                    if effects_names is not None and eff.get("name") not in effects_names:
                        errors.append(f"片段 {cid} 特效未在实测目录：{eff.get('name')!r}")
                trans = seg.get("transition")
                if trans:
                    if transitions_names is not None and trans.get("name") not in transitions_names:
                        errors.append(f"片段 {cid} 转场未在实测目录：{trans.get('name')!r}")
                    dur = trans.get("duration_us")
                    if not _is_int(dur) or dur <= 0 or dur > seg.get("duration_us", 0):
                        errors.append(f"片段 {cid} 转场时长非法")
            for kf in seg.get("keyframes", []):
                prop = kf.get("property")
                off = kf.get("time_offset_us")
                if not _is_int(off) or off < 0 or off > seg.get("duration_us", 0):
                    errors.append(f"片段 {cid} 关键帧 time_offset_us 非法：{off!r}")
                if ttype == "video" and prop not in {"alpha", "scale_x", "scale_y", "rotation", "transform_x", "transform_y"}:
                    errors.append(f"视频片段 {cid} 关键帧属性 {prop!r} 未验证")
                if ttype == "audio" and prop != "volume":
                    errors.append(f"音频片段 {cid} 关键帧属性必须为 volume")
                if not _is_num(kf.get("value")):
                    errors.append(f"片段 {cid} 关键帧 value 非法")
    return errors