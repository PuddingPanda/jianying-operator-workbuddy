# -*- coding: utf-8 -*-
"""Compile project.json into a fresh plaintext pyJianYingDraft draft.

This is a compiler, not a source of truth: every output can be regenerated
from a project.json revision.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .constants import TRACK_TYPES
from .models import OperatorError, compile_ready_errors, validate_project

DRAFT_ENGINE = "pyJianYingDraft==0.3.1"


def sanitize_draft_name(name: str, project_id: str) -> str:
    base = str(name or "").strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    base = base.strip(" .")
    if not base:
        base = "draft"
    short = project_id[-6:] if project_id else "000000"
    out = f"JY_{base}_{short}"
    if len(out) > 64:
        out = out[: 64 - len(short) - 4] + "_" + short
    return out


def default_draft_name(project: Dict[str, Any]) -> str:
    draft = project.get("draft") or {}
    if draft.get("name"):
        return str(draft["name"])
    return sanitize_draft_name(project.get("name") or "draft", project.get("project_id") or "")


def _clip_settings_cls(ClipSettings: Any, data: Dict[str, Any]) -> Any:
    return ClipSettings(
        alpha=float(data.get("alpha", 1.0)),
        rotation=float(data.get("rotation", 0.0)),
        scale_x=float(data.get("scale_x", 1.0)),
        scale_y=float(data.get("scale_y", 1.0)),
        transform_x=float(data.get("transform_x", 0.0)),
        transform_y=float(data.get("transform_y", 0.0)),
    )


def _backup_existing_draft(draft_dir: Path, backup_root: Path, label: str) -> Optional[Path]:
    if not draft_dir.exists():
        return None
    stamp = __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root.mkdir(parents=True, exist_ok=True)
    target = backup_root / f"{label}_{stamp}"
    n = 1
    while target.exists():
        target = backup_root / f"{label}_{stamp}_{n}"
        n += 1
    shutil.copytree(draft_dir, target)
    return target


def compile_project(
    project: Dict[str, Any],
    draft_root: Path,
    *,
    draft_name: Optional[str] = None,
    catalog: Optional[Dict[str, Any]] = None,
    backup_dir: Optional[Path] = None,
    replace: bool = True,
) -> Dict[str, Any]:
    errors = validate_project(project, catalog)
    if errors:
        raise OperatorError("VALIDATION_FAILED", "project.json 校验失败，不能编译", details=errors)
    ready_errors = compile_ready_errors(project)
    if ready_errors:
        raise OperatorError("PRECONDITION_FAILED", "确认点未就绪，禁止编译草稿", details=ready_errors)

    try:
        from pyJianYingDraft import (
            AudioSegment,
            ClipSettings,
            DraftFolder,
            KeyframeProperty,
            TextSegment,
            TextStyle,
            Timerange,
            TrackSpec,
            TrackType,
            TransitionType,
            VideoSceneEffectType,
            VideoSegment,
        )
    except Exception as exc:  # noqa: BLE001
        raise OperatorError("CAPABILITY_MISSING", f"无法导入 pyJianYingDraft（需在探针 venv/Python 3.10 运行）：{exc}") from exc

    draft_root = Path(draft_root).resolve()
    draft_root.mkdir(parents=True, exist_ok=True)
    name = draft_name or default_draft_name(project)
    if not re.match(r"^[^<>:\"/\\|?*\x00-\x1f]+$", name) or name.strip(" .") != name:
        raise OperatorError("INVALID_ARGUMENT", f"draft_name 非法：{name!r}")
    draft_dir = draft_root / name
    if draft_dir.exists() and not replace:
        raise OperatorError("CONFLICT", f"草稿 {name} 已存在")
    if (draft_dir / ".locked").exists():
        raise OperatorError("PROJECT_LOCKED", f"草稿 {name} 正在剪映中打开（发现 .locked）；请先关闭后再编译")

    backup_path: Optional[Path] = None
    if draft_dir.exists() and backup_dir is not None:
        backup_path = _backup_existing_draft(draft_dir, Path(backup_dir), name)

    width = int(project["canvas"]["width"])
    height = int(project["canvas"]["height"])
    fps = int(project["canvas"]["fps"])
    folder = DraftFolder(str(draft_root))
    try:
        script = folder.create_draft(name, width, height, fps, allow_replace=bool(replace))
    except Exception as exc:  # noqa: BLE001
        raise OperatorError("COMPILE_FAILED", f"创建草稿失败：{exc}") from exc

    track_refs: Dict[str, Any] = {}
    track_type_enum = {"video": TrackType.video, "audio": TrackType.audio, "text": TrackType.text}
    tracks = sorted(project.get("tracks") or [], key=lambda t: (int(t.get("order", 0)), str(t.get("id", ""))))
    try:
        for tr in tracks:
            if tr.get("type") not in TRACK_TYPES:
                raise OperatorError("VALIDATION_FAILED", f"未知轨道类型：{tr.get('type')}")
            # 使用轨道 id 作为 pyJianYingDraft 内部轨道名，保证与 project.json 一一对应。
            track_refs[tr["id"]] = script.append_track(TrackSpec(track_type_enum[tr["type"]], tr["id"]))

        for tr in tracks:
            ttype = tr["type"]
            ref = track_refs[tr["id"]]
            segs = sorted(tr.get("segments") or [], key=lambda s: (int(s.get("target_start_us", 0)), str(s.get("clip_id", ""))))
            for seg in segs:
                if ttype == "video":
                    clip_data = seg.get("clip") or {}
                    vseg = VideoSegment(
                        seg["path"],
                        Timerange(int(seg["target_start_us"]), int(seg["duration_us"])),
                        source_timerange=Timerange(int(seg["source_start_us"]), int(seg.get("source_duration_us") or seg["duration_us"])),
                        speed=float(seg.get("speed", 1.0)),
                        volume=float(seg.get("volume", 1.0)),
                        clip_settings=_clip_settings_cls(ClipSettings, clip_data),
                    )
                    if seg.get("transition"):
                        name_t = seg["transition"]["name"]
                        try:
                            trans_enum = getattr(TransitionType, name_t)
                        except AttributeError as exc:
                            raise OperatorError("RESOURCE_NOT_VERIFIED", f"pyJianYingDraft 无转场 {name_t!r}") from exc
                        vseg.add_transition(trans_enum, duration=int(seg["transition"]["duration_us"]))
                    for eff in seg.get("effects") or []:
                        eff_name = eff.get("name")
                        try:
                            eff_enum = getattr(VideoSceneEffectType, eff_name)
                        except AttributeError as exc:
                            raise OperatorError("RESOURCE_NOT_VERIFIED", f"pyJianYingDraft 无特效 {eff_name!r}") from exc
                        vseg.add_effect(eff_enum)
                    if int(seg.get("fade_in_us", 0)) or int(seg.get("fade_out_us", 0)):
                        vseg.add_fade(int(seg.get("fade_in_us", 0)), int(seg.get("fade_out_us", 0)))
                    for kf in seg.get("keyframes") or []:
                        prop_name = kf["property"]
                        try:
                            prop_enum = getattr(KeyframeProperty, prop_name)
                        except AttributeError as exc:
                            raise OperatorError("RESOURCE_NOT_VERIFIED", f"pyJianYingDraft 无关键帧属性 {prop_name!r}") from exc
                        vseg.add_keyframe(prop_enum, int(kf["time_offset_us"]), float(kf["value"]))
                    script.add_segment(vseg, ref)
                elif ttype == "audio":
                    aseg = AudioSegment(
                        seg["path"],
                        Timerange(int(seg["target_start_us"]), int(seg["duration_us"])),
                        source_timerange=Timerange(int(seg["source_start_us"]), int(seg.get("source_duration_us") or seg["duration_us"])),
                        speed=float(seg.get("speed", 1.0)),
                        volume=float(seg.get("volume", 1.0)),
                    )
                    if int(seg.get("fade_in_us", 0)) or int(seg.get("fade_out_us", 0)):
                        aseg.add_fade(int(seg.get("fade_in_us", 0)), int(seg.get("fade_out_us", 0)))
                    for kf in seg.get("keyframes") or []:
                        if kf.get("property") != "volume":
                            raise OperatorError("RESOURCE_NOT_VERIFIED", "音频关键帧只支持 volume")
                        aseg.add_keyframe(int(kf["time_offset_us"]), float(kf["value"]))
                    script.add_segment(aseg, ref)
                elif ttype == "text":
                    style_in = seg.get("style") or {}
                    style_kwargs: Dict[str, Any] = {}
                    for key in ("size", "bold", "italic", "underline", "align", "auto_wrapping", "max_line_width"):
                        if key in style_in:
                            style_kwargs[key] = style_in[key]
                    if "color" in style_in:
                        color = style_in["color"]
                        if isinstance(color, (list, tuple)) and len(color) == 3:
                            style_kwargs["color"] = tuple(float(c) for c in color)
                    if "alpha" in style_in:
                        style_kwargs["alpha"] = float(style_in["alpha"])
                    tseg = TextSegment(
                        str(seg["text"]),
                        Timerange(int(seg["target_start_us"]), int(seg["duration_us"])),
                        style=TextStyle(**style_kwargs),
                        clip_settings=_clip_settings_cls(ClipSettings, seg.get("clip") or {}),
                    )
                    script.add_segment(tseg, ref)
                else:
                    raise OperatorError("VALIDATION_FAILED", f"未知轨道类型：{ttype}")

        script.save()
    except OperatorError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OperatorError("COMPILE_FAILED", f"编译草稿失败：{exc}") from exc

    content_path = draft_dir / "draft_content.json"
    if not content_path.is_file() or content_path.stat().st_size <= 0:
        raise OperatorError("COMPILE_FAILED", "草稿保存后 draft_content.json 不存在或为空")
    raw = content_path.read_bytes()
    try:
        content = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise OperatorError("COMPILE_FAILED", f"生成的 draft_content.json 不是明文 JSON：{exc}") from exc
    sha = hashlib.sha256(raw).hexdigest()
    tracks_report = []
    for tr in content.get("tracks") or []:
        segs = tr.get("segments") or []
        tracks_report.append({
            "name": tr.get("name"),
            "type": tr.get("type"),
            "segments": len(segs),
            "render_index": segs[0].get("render_index") if segs else None,
        })
    report = {
        "status": "compiled",
        "draft_name": name,
        "draft_dir": str(draft_dir),
        "draft_content_path": str(content_path),
        "draft_content_size_bytes": len(raw),
        "draft_content_sha256": sha,
        "plaintext": True,
        "engine": DRAFT_ENGINE,
        "canvas": content.get("canvas_config") or project["canvas"],
        "fps": content.get("fps"),
        "duration_us": content.get("duration"),
        "track_count": len(content.get("tracks") or []),
        "tracks": tracks_report,
        "backup_dir": str(backup_path) if backup_path else None,
        "replaced_existing": bool(draft_dir.exists() and backup_path is not None),
        "notes": "明文草稿是编译产物；剪映 12.1.0 打开后会改写为密文。",
    }
    return report