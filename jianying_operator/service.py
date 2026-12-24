# -*- coding: utf-8 -*-
"""Deterministic operator services behind the single-instance daemon."""
from __future__ import annotations

import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .constants import APP_NAME, CONFIRMATION_POINTS, MODES, TRACK_TYPES, default_data_dir
from .ledger import OperationLedger
from .models import (
    OperatorError,
    add_audio_clip,
    add_effect,
    add_keyframe,
    add_text_clip,
    add_track,
    add_transition,
    add_video_clip,
    clone_project,
    compile_ready_errors,
    confirm_point,
    create_project_dict,
    export_ready_errors,
    find_asset,
    get_clip,
    get_track,
    now_iso,
    record_asset_analysis,
    register_asset_technical,
    set_mode,
    set_output,
    update_clip,
    validate_project,
)
from .resources import (
    asset_id_for_path,
    collect_environment_info,
    find_draft_root,
    load_catalog,
    measure_loudness,
    prepare_local_asset,
    probe_media,
    require_supported_jianying_version,
    synthesize_speech,
    validate_export,
)
from .store import ProjectStore


def _args(arguments: Any, allowed: set, required: Optional[set] = None) -> Dict[str, Any]:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise OperatorError("INVALID_ARGUMENT", "arguments 必须是对象")
    unknown = set(arguments) - allowed
    if unknown:
        raise OperatorError("INVALID_ARGUMENT", f"未知参数：{sorted(unknown)}；允许：{sorted(allowed)}")
    missing = (required or set()) - set(arguments)
    if missing:
        raise OperatorError("INVALID_ARGUMENT", f"缺少必填参数：{sorted(missing)}")
    return arguments


def _require_str(args: Dict[str, Any], key: str, allow_empty: bool = False) -> str:
    val = args.get(key)
    if not isinstance(val, str) or (not allow_empty and not val.strip()):
        raise OperatorError("INVALID_ARGUMENT", f"{key} 必须是非空字符串")
    return val.strip() if not allow_empty else val


def _project_total_duration_us(project: Dict[str, Any]) -> int:
    end = 0
    for tr in project.get("tracks", []):
        for seg in tr.get("segments", []):
            end = max(end, int(seg.get("target_start_us", 0)) + int(seg.get("duration_us", 0)))
    return end


class OperatorService:
    def __init__(self, data_dir: Optional[Path] = None):
        self.data_dir = Path(data_dir or default_data_dir()).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = ProjectStore(self.data_dir)
        self.ledger = OperationLedger(self.data_dir)
        self.catalog = load_catalog()
        self.backups_root = self.data_dir / "backups"
        self.evidence_root = self.data_dir / "evidence"
        self.outputs_root = self.data_dir / "outputs"
        for d in (self.backups_root, self.evidence_root, self.outputs_root):
            d.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ wrapper
    def call_tool(self, name: str, arguments: Any = None, client: str = "unknown") -> Dict[str, Any]:
        start = time.perf_counter()
        args = arguments if isinstance(arguments, dict) else {}
        project_id = args.get("project_id") if isinstance(args, dict) else None
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            err = OperatorError("UNKNOWN_TOOL", f"未知工具：{name}")
            self.ledger.log(client=client, tool=name, project_id=project_id, args=args, status="failed", error_code=err.code, summary=err.to_dict(), duration_ms=int((time.perf_counter() - start) * 1000))
            raise err
        try:
            result = handler(args)
            if isinstance(result, dict):
                st = result.get("status") if isinstance(result.get("status"), str) else "ok"
                pid = project_id or result.get("project_id")
                lid = self.ledger.log(client=client, tool=name, project_id=pid, args=args, status=st, error_code=None, summary=result, duration_ms=int((time.perf_counter() - start) * 1000))
                result["ledger_id"] = lid
            return result
        except OperatorError as exc:
            self.ledger.log(client=client, tool=name, project_id=project_id, args=args, status=exc.status, error_code=exc.code, summary=exc.to_dict(), duration_ms=int((time.perf_counter() - start) * 1000))
            raise
        except Exception as exc:  # noqa: BLE001
            wrapped = OperatorError("INTERNAL_ERROR", f"{type(exc).__name__}: {exc}", details=traceback.format_exc()[-2000:])
            self.ledger.log(client=client, tool=name, project_id=project_id, args=args, status="failed", error_code=wrapped.code, summary=wrapped.to_dict(), duration_ms=int((time.perf_counter() - start) * 1000))
            raise wrapped from exc

    def _load(self, project_id: str) -> Dict[str, Any]:
        return self.store.load(project_id)

    def _commit(self, project: Dict[str, Any], reason: str, tool: str, summary: str = "") -> Dict[str, Any]:
        return self.store.commit(project, reason=reason, tool=tool, summary=summary, catalog=self.catalog)

    # ------------------------------------------------------------ capabilities
    def _tool_jy_get_capabilities(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, set())
        env = collect_environment_info()
        env["data_dir"] = str(self.data_dir)
        return {
            "status": "ok",
            "service": {"name": APP_NAME, "version": __version__},
            "time": now_iso(),
            "environment": env,
            "catalog": self.catalog,
            "workflow": {
                "default_mode": "standard",
                "confirmation_points": CONFIRMATION_POINTS,
                "fast_mode_rule": "仅当用户明确说「开启快速模式/按推荐方案走」时才可调用 jy_project_set_mode(mode=fast, enabled_by_user=true)；不可由 Agent 推断。",
                "fast_mode_redlines": ["覆盖任何已有文件", "把代表帧/截图发给云端模型", "删除类操作"],
                "asset_analysis_rule": "确认点②素材范围确认后，逐个素材调用 jy_asset_prepare_analysis；宿主多模态模型逐帧查看代表帧/文本并用 jy_asset_record_analysis 写入详细描述；analysis_status 不为 model_analyzed 的引用素材会阻断编译。",
                "audio_rule": "用户未提供配音/配乐时，确认点③必须给出 2~3 个候选（本机 SAPI 配音 jy_audio_tts / 用户录音 / 仅字幕；用户音乐 / 宿主音乐生成 / 免版权搜索 / 无配乐），经用户确认后执行并登记为 audio 素材；不调用剪映智能助手。",
                "creative_rule": "文案/口播稿由宿主模型基于逐个素材分析创作；宿主有联网搜索能力时仅发送必要文本关键字查询并标明来源，不发送原始素材/代表帧；输出 2~3 个候选待用户确认。",
                "full_feature_rule": "jy_project_* 编译工具仅支持 catalog 白名单；更多特效/转场/模板/滤镜/贴纸/花字/蒙版/画中画等由宿主 Windows 桌面操作（点击/双击/右键/拖拽/截图）在剪映界面完成，操作前确认用户意图与会员/下载风险，操作后截图验证并记录，不虚构已应用。",
                "new_project_intake": "首次响应先简短说明能力，并列出必需信息（剪辑目标、素材路径）与非必需信息（时长/横竖屏/分辨率/风格/字幕/配音/配乐/输出格式）。",
            },
        }

    # ----------------------------------------------------------------- projects
    def _tool_jy_project_create(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"name", "goal", "output_dir", "width", "height", "fps", "mode"}, {"name"})
        name = _require_str(args, "name")
        mode = args.get("mode") or "standard"
        if mode != "standard":
            raise OperatorError("PRECONDITION_FAILED", "创建项目只能使用默认 standard 模式；快速模式必须由用户明确要求后调用 jy_project_set_mode(enabled_by_user=true)")
        pid = self.store.new_project_id()
        output_dir = Path(args["output_dir"]).expanduser().resolve() if args.get("output_dir") else (self.outputs_root / pid / "export")
        project = create_project_dict(
            pid, name, output_dir,
            goal=str(args.get("goal") or ""),
            width=args.get("width", 1080), height=args.get("height", 1920), fps=args.get("fps", 30),
            mode="standard",
        )
        self.store.save_initial(project, self.catalog)
        result = {"status": "created", "project_id": pid, "revision": project["revision"], "project": project}
        return result

    def _tool_jy_project_get(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "revision"}, {"project_id"})
        pid = _require_str(args, "project_id")
        if args.get("revision") is not None:
            project = self.store.load_revision(pid, int(args["revision"]))
            return {"status": "ok", "project": project, "revision": project["revision"]}
        project = self._load(pid)
        return {"status": "ok", "project": project, "revision": project["revision"]}

    def _tool_jy_project_list(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, set())
        return {"status": "ok", "projects": self.store.list_projects()}

    def _tool_jy_project_update(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "patch"}, {"project_id", "patch"})
        pid = _require_str(args, "project_id")
        patch = args["patch"]
        if not isinstance(patch, dict) or not patch:
            raise OperatorError("INVALID_ARGUMENT", "patch 必须是非空对象")
        allowed = {"name", "goal", "notes"}
        unknown = set(patch) - allowed
        if unknown:
            raise OperatorError("INVALID_ARGUMENT", f"patch 只允许 {sorted(allowed)}；画布/输出请用 jy_project_set_output")
        project = self._load(pid)
        for k in allowed:
            if k in patch:
                if k == "name" and not str(patch[k]).strip():
                    raise OperatorError("INVALID_ARGUMENT", "name 不能为空")
                project[k] = str(patch[k])
        updated = self._commit(project, "update", "jy_project_update", f"更新字段：{sorted(patch)}")
        return {"status": "updated", "project_id": pid, "revision": updated["revision"], "project": updated}

    def _tool_jy_project_set_mode(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "mode", "enabled_by_user", "note"}, {"project_id", "mode"})
        pid = _require_str(args, "project_id")
        mode = _require_str(args, "mode")
        enabled = bool(args.get("enabled_by_user", False))
        note = str(args.get("note") or "")
        project = self._load(pid)
        set_mode(project, mode, enabled_by_user=enabled, note=note)
        updated = self._commit(project, "set_mode", "jy_project_set_mode", f"模式切换为 {mode}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "mode": updated["mode"], "mode_history": updated.get("mode_history")}

    def _tool_jy_project_confirm(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "point", "decision", "summary"}, {"project_id", "point", "decision"})
        pid = _require_str(args, "project_id")
        point = _require_str(args, "point")
        decision = _require_str(args, "decision")
        summary = str(args.get("summary") or "")
        project = self._load(pid)
        item = confirm_point(project, point, decision, summary)
        updated = self._commit(project, "confirm", "jy_project_confirm", f"{point}: {decision}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "confirmation": item, "confirmations": updated["confirmations"]}

    # ------------------------------------------------------------------- tracks
    def _tool_jy_project_add_track(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "track_type", "name", "track_id", "order"}, {"project_id", "track_type"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        track = add_track(project, _require_str(args, "track_type"), name=args.get("name"), track_id=args.get("track_id"), order=args.get("order"))
        updated = self._commit(project, "add_track", "jy_project_add_track", f"新增轨道 {track['id']} ({track['type']})")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "track": track}

    def _tool_jy_project_add_video_clip(self, args: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {"project_id", "track_id", "path", "duration_us", "target_start_us", "source_start_us", "speed", "volume", "clip"}
        _args(args, allowed, {"project_id", "track_id", "path", "duration_us"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        seg = add_video_clip(
            project, _require_str(args, "track_id"), _require_str(args, "path"),
            duration_us=args["duration_us"], target_start_us=args.get("target_start_us", 0),
            source_start_us=args.get("source_start_us", 0), speed=args.get("speed", 1.0),
            volume=args.get("volume", 1.0), clip=args.get("clip"),
        )
        p = str(Path(seg["path"]))
        if p not in project.setdefault("source_paths", []):
            project["source_paths"].append(p)
        updated = self._commit(project, "add_video_clip", "jy_project_add_video_clip", f"{seg['clip_id']} -> {args['track_id']}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "clip": seg}

    def _tool_jy_project_add_audio_clip(self, args: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {"project_id", "track_id", "path", "duration_us", "target_start_us", "source_start_us", "speed", "volume", "fade_in_us", "fade_out_us"}
        _args(args, allowed, {"project_id", "track_id", "path", "duration_us"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        seg = add_audio_clip(
            project, _require_str(args, "track_id"), _require_str(args, "path"),
            duration_us=args["duration_us"], target_start_us=args.get("target_start_us", 0),
            source_start_us=args.get("source_start_us", 0), speed=args.get("speed", 1.0),
            volume=args.get("volume", 1.0), fade_in_us=args.get("fade_in_us", 0), fade_out_us=args.get("fade_out_us", 0),
        )
        p = str(Path(seg["path"]))
        if p not in project.setdefault("source_paths", []):
            project["source_paths"].append(p)
        updated = self._commit(project, "add_audio_clip", "jy_project_add_audio_clip", f"{seg['clip_id']} -> {args['track_id']}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "clip": seg}

    def _tool_jy_project_add_text_clip(self, args: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {"project_id", "track_id", "text", "duration_us", "target_start_us", "style", "clip"}
        _args(args, allowed, {"project_id", "track_id", "text", "duration_us"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        seg = add_text_clip(
            project, _require_str(args, "track_id"), args["text"], duration_us=args["duration_us"],
            target_start_us=args.get("target_start_us", 0), style=args.get("style"), clip=args.get("clip"),
        )
        updated = self._commit(project, "add_text_clip", "jy_project_add_text_clip", f"{seg['clip_id']} -> {args['track_id']}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "clip": seg}

    def _tool_jy_project_update_clip(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "track_id", "clip_id", "patch"}, {"project_id", "track_id", "clip_id", "patch"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        seg = update_clip(project, _require_str(args, "track_id"), _require_str(args, "clip_id"), args["patch"])
        updated = self._commit(project, "update_clip", "jy_project_update_clip", f"{args['clip_id']} 更新 {sorted(args['patch'])}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "clip": seg}

    def _tool_jy_project_add_effect(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "track_id", "clip_id", "name"}, {"project_id", "track_id", "clip_id", "name"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        eff = add_effect(project, _require_str(args, "track_id"), _require_str(args, "clip_id"), _require_str(args, "name"), self.catalog)
        updated = self._commit(project, "add_effect", "jy_project_add_effect", f"{args['clip_id']} + 特效 {args['name']}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "effect": eff}

    def _tool_jy_project_add_transition(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "track_id", "clip_id", "name", "duration_us"}, {"project_id", "track_id", "clip_id", "name"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        trans = add_transition(project, _require_str(args, "track_id"), _require_str(args, "clip_id"), _require_str(args, "name"), args.get("duration_us"), self.catalog)
        updated = self._commit(project, "add_transition", "jy_project_add_transition", f"{args['clip_id']} + 转场 {args['name']}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "transition": trans}

    def _tool_jy_project_add_keyframe(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "track_id", "clip_id", "property", "time_offset_us", "value"}, {"project_id", "track_id", "clip_id", "property", "time_offset_us", "value"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        kf = add_keyframe(project, _require_str(args, "track_id"), _require_str(args, "clip_id"), _require_str(args, "property"), args["time_offset_us"], args["value"], self.catalog)
        updated = self._commit(project, "add_keyframe", "jy_project_add_keyframe", f"{args['clip_id']} + {args['property']}@{args['time_offset_us']}")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "keyframe": kf}

    def _tool_jy_project_set_output(self, args: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {"project_id", "dir", "filename", "overwrite", "width", "height", "fps"}
        _args(args, allowed, {"project_id"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        set_output(project, dir=args.get("dir"), filename=args.get("filename"), overwrite=args.get("overwrite"), width=args.get("width"), height=args.get("height"), fps=args.get("fps"))
        updated = self._commit(project, "set_output", "jy_project_set_output", "更新输出/画布设置")
        return {"status": "ok", "project_id": pid, "revision": updated["revision"], "output": updated["output"], "canvas": updated["canvas"]}

    def _tool_jy_project_validate(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id"}, {"project_id"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        errors = validate_project(project, self.catalog)
        ready = compile_ready_errors(project)
        export_ready = export_ready_errors(project)
        blocked = errors + ready
        return {"status": "ok" if not errors else "invalid", "valid": not errors, "errors": errors, "compile_ready": not blocked, "compile_ready_errors": blocked, "export_ready": not export_ready, "export_ready_errors": export_ready, "duration_us": _project_total_duration_us(project)}

    def _tool_jy_project_diff(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "from_revision", "to_revision"}, {"project_id", "from_revision", "to_revision"})
        pid = _require_str(args, "project_id")
        res = self.store.diff_revisions(pid, int(args["from_revision"]), int(args["to_revision"]))
        res["status"] = "ok"
        return res

    def _tool_jy_project_rollback(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "to_revision"}, {"project_id", "to_revision"})
        pid = _require_str(args, "project_id")
        before = self._load(pid)["revision"]
        rolled = self.store.rollback(pid, int(args["to_revision"]), catalog=self.catalog)
        diff = self.store.diff_revisions(pid, before, rolled["revision"])
        return {"status": "rolled_back", "project_id": pid, "revision": rolled["revision"], "rolled_back_to": int(args["to_revision"]), "diff_from_previous": diff, "project": rolled}

    # ------------------------------------------------------------ draft / export
    def _tool_jy_draft_compile(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "draft_name", "replace"}, {"project_id"})
        from . import compiler

        pid = _require_str(args, "project_id")
        project = self._load(pid)
        ready = compile_ready_errors(project)
        if ready:
            raise OperatorError("PRECONDITION_FAILED", "确认点未就绪，禁止编译草稿", details=ready)
        draft_root = find_draft_root()
        draft_name = args.get("draft_name") or compiler.default_draft_name(project)
        backup_dir = self.backups_root / pid
        report = compiler.compile_project(
            project, draft_root, draft_name=draft_name, catalog=self.catalog,
            backup_dir=backup_dir, replace=bool(args.get("replace", True)),
        )
        project["draft"] = {
            "name": report["draft_name"],
            "dir": report["draft_dir"],
            "content_path": report["draft_content_path"],
            "content_size_bytes": report["draft_content_size_bytes"],
            "content_sha256": report["draft_content_sha256"],
            "compiled_at": now_iso(),
            "compiled_revision": project["revision"],
            "engine": report["engine"],
            "backup_dir": report["backup_dir"],
            "stale": False,
            "ui_status": "compiled",
            "opened_at": None,
            "opened_evidence": [],
            "locked": False,
        }
        project["status"] = "compiled"
        updated = self._commit(project, "compile_draft", "jy_draft_compile", f"编译 {report['draft_name']}")
        return {"status": "compiled", "project_id": pid, "revision": updated["revision"], "draft": updated["draft"], "compile_report": report}

    def _tool_jy_draft_open(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id"}, {"project_id"})
        from . import ui
        from .resources import find_jianying_exe

        pid = _require_str(args, "project_id")
        project = self._load(pid)
        draft = project.get("draft") or {}
        if not draft.get("name") or not draft.get("dir"):
            raise OperatorError("PRECONDITION_FAILED", "项目尚未编译明文草稿，请先调用 jy_draft_compile")
        draft_dir = Path(draft["dir"])
        if not (draft_dir / "draft_content.json").is_file():
            raise OperatorError("PRECONDITION_FAILED", f"草稿文件不存在：{draft_dir / 'draft_content.json'}")
        if (draft_dir / ".locked").exists():
            raise OperatorError("PROJECT_LOCKED", f"草稿 {draft['name']} 存在 .locked，剪映可能已打开；请先调用 jy_draft_close 关闭", status="needs_gui")
        # MVP 只支持本插件编译出的新建明文草稿；剪映打开后会改写为加密格式，
        # 此时必须先重新 jy_draft_compile，不能把旧加密文件当作可复用输入。
        try:
            head = (draft_dir / "draft_content.json").read_bytes()[:64].lstrip()
        except OSError as exc:
            raise OperatorError("DRAFT_NOT_READABLE", f"草稿文件无法读取：{draft_dir / 'draft_content.json'}", status="needs_user_action") from exc
        if not head.startswith(b"{"):
            raise OperatorError(
                "ENCRYPTED_DRAFT",
                f"草稿 {draft['name']} 已是剪映加密格式（或不是 JSON），MVP 只支持新建明文草稿；请重新调用 jy_draft_compile 生成明文草稿",
                details={"draft_dir": str(draft_dir), "header_hex": head[:8].hex()}, status="needs_user_action",
            )
        version_info = require_supported_jianying_version()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        evidence_dir = self.evidence_root / pid / f"open_{stamp}"
        try:
            info = ui.open_draft_from_home(draft["name"], evidence_dir, exe_path=find_jianying_exe())
        except OperatorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise OperatorError("UI_AUTOMATION_FAILED", f"打开草稿失败：{type(exc).__name__}: {exc}", status="needs_gui") from exc
        # 等待 .locked 出现（剪映打开草稿后创建）
        locked = False
        deadline = time.time() + 6.0
        while time.time() < deadline:
            if (draft_dir / ".locked").exists():
                locked = True
                break
            time.sleep(0.3)
        draft.update({
            "ui_status": "opened",
            "opened_at": now_iso(),
            "opened_evidence": info.get("evidence") or [],
            "locked": locked,
            "last_open_click": info.get("click"),
        })
        project["status"] = "opened"
        updated = self._commit(project, "open_draft", "jy_draft_open", f"打开 {draft['name']}")
        return {
            "status": "opened", "project_id": pid, "revision": updated["revision"], "draft": updated["draft"],
            "evidence": info.get("evidence") or [], "editor_window": info.get("editor_window"),
            "locked": locked, "opened_at": updated["draft"]["opened_at"], "jianying_version": version_info,
        }

    def _tool_jy_draft_close(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id"}, {"project_id"})
        from . import ui

        pid = _require_str(args, "project_id")
        project = self._load(pid)
        draft = project.get("draft") or {}
        stamp = time.strftime("%Y%m%d_%H%M%S")
        evidence_dir = self.evidence_root / pid / f"close_{stamp}"
        if not ui.find_editor_window():
            # 若目录仍残留 .locked 且剪映已无编辑器窗口，则记录并保持只读提示。
            if draft.get("dir") and (Path(draft["dir"]) / ".locked").exists():
                raise OperatorError("NEEDS_GUI", "剪映编辑器未检测到，但草稿目录仍有 .locked；请人工检查剪映窗口", status="needs_gui")
            if draft:
                draft.update({"ui_status": "closed", "locked": False, "closed_at": now_iso()})
                project["status"] = "compiled"
                updated = self._commit(project, "close_draft", "jy_draft_close", "剪映未打开，状态同步为 closed")
                return {"status": "closed", "already_closed": True, "project_id": pid, "revision": updated["revision"], "draft": updated["draft"]}
            return {"status": "closed", "already_closed": True, "project_id": pid}
        close_res = ui.close_editor(evidence_dir=evidence_dir)
        locked = False
        if draft.get("dir"):
            deadline = time.time() + 6.0
            while time.time() < deadline:
                locked = (Path(draft["dir"]) / ".locked").exists()
                if not locked:
                    break
                time.sleep(0.3)
        if draft:
            draft.update({"ui_status": "closed", "locked": locked, "closed_at": now_iso()})
            project["status"] = "compiled"
            updated = self._commit(project, "close_draft", "jy_draft_close", "关闭剪映草稿")
            return {"status": "closed", "project_id": pid, "revision": updated["revision"], "draft": updated["draft"], "close_result": close_res, "locked_still_exists": locked}
        return {"status": "closed", "project_id": pid, "close_result": close_res}

    def _tool_jy_export_video(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "output_path", "overwrite", "confirmed_overwrite", "close_editor_after", "timeout_s"}, {"project_id"})
        from . import ui

        pid = _require_str(args, "project_id")
        project = self._load(pid)
        ready = export_ready_errors(project)
        if ready:
            raise OperatorError("PRECONDITION_FAILED", "五个确认点未全部 confirmed，禁止导出", details=ready)
        draft = project.get("draft") or {}
        if not draft.get("name") or not draft.get("ui_status") == "opened":
            raise OperatorError("PRECONDITION_FAILED", "草稿尚未在剪映中打开，请先 jy_draft_compile → jy_draft_open")
        version_info = require_supported_jianying_version()
        if args.get("output_path"):
            target = Path(args["output_path"]).expanduser().resolve()
            if target.suffix.lower() != ".mp4":
                raise OperatorError("INVALID_ARGUMENT", "output_path 必须以 .mp4 结尾")
            output_dir, filename = target.parent, target.name
        else:
            output_dir = Path(project["output"]["dir"]).expanduser().resolve()
            filename = project["output"]["filename"]
            target = output_dir / filename
        overwrite = bool(args.get("overwrite", project["output"].get("overwrite", False)))
        confirmed_overwrite = bool(args.get("confirmed_overwrite", False))
        close_after = bool(args.get("close_editor_after", True))
        timeout_s = float(args.get("timeout_s", 180))
        stamp = time.strftime("%Y%m%d_%H%M%S")
        evidence_dir = self.evidence_root / pid / f"export_{stamp}"
        ui_result = ui.export_current_draft(
            draft["name"], output_dir, filename, overwrite=overwrite, confirmed_overwrite=confirmed_overwrite,
            evidence_dir=evidence_dir, timeout_s=timeout_s, close_editor_after=close_after,
        )
        expected_dur = _project_total_duration_us(project) / 1_000_000.0
        validation = validate_export(
            target, expected_duration_s=expected_dur,
            expected_width=int(project["canvas"]["width"]), expected_height=int(project["canvas"]["height"]),
            expected_fps=float(project["canvas"]["fps"]),
        )
        loudness = None
        if validation.get("probe", {}).get("audio"):
            try:
                loudness = measure_loudness(target)
            except OperatorError as exc:
                loudness = {"error": exc.message}
        validation_passed = bool(validation.get("valid"))
        loudness_target_met = bool(loudness and loudness.get("checks", {}).get("target_met") and loudness.get("checks", {}).get("true_peak_le_minus_1"))
        status = "exported" if validation_passed else "verification_failed"
        exported_at = now_iso()
        record = {
            "output_path": str(target),
            "filename": filename,
            "size_bytes": target.stat().st_size,
            "exported_at": exported_at,
            "source_revision": project["revision"],
            "draft_name": draft["name"],
            "validation_status": validation.get("status"),
            "validation_issues": validation.get("issues") or [],
            "video_duration_s": validation.get("video_duration_s"),
            "loudness_integrated_lufs": (loudness or {}).get("integrated_lufs") if isinstance(loudness, dict) else None,
            "loudness_true_peak_dbtp": (loudness or {}).get("true_peak_dbtp") if isinstance(loudness, dict) else None,
            "loudness_target_met": loudness_target_met,
            "evidence": ui_result.get("evidence") or [],
        }
        project.setdefault("exports", []).append(record)
        if close_after:
            draft.update({"ui_status": "closed", "locked": False, "closed_at": exported_at})
        draft["last_export_evidence"] = ui_result.get("evidence") or []
        project["status"] = "exported" if validation_passed else "failed"
        updated = self._commit(project, "export_video", "jy_export_video", f"导出 {target.name}（验证 {'通过' if validation_passed else '失败'}）")
        result = {
            "status": status,
            "project_id": pid, "revision": updated["revision"],
            "output_path": str(target), "size_bytes": target.stat().st_size,
            "exported_at": exported_at, "source_revision": record["source_revision"],
            "draft": updated["draft"], "ui_result": ui_result,
            "validation": validation, "loudness": loudness,
            "acceptance": {"validation_passed": validation_passed, "loudness_target_met": loudness_target_met},
            "project_status": updated["status"], "jianying_version": version_info,
        }
        if not validation_passed or not loudness_target_met:
            result["warnings"] = ([] if validation_passed else ["导出文件 ffprobe 校验失败"]) + ([] if loudness_target_met else ["响度未达到 -14 LUFS ±1 LU / 真峰值 ≤ -1 dBTP 目标"])
        return result

    # ------------------------------------------------------------------ media
    def _tool_jy_validate_export(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"path", "expected_duration_s", "duration_tolerance_s", "expected_width", "expected_height", "expected_fps"}, {"path"})
        res = validate_export(
            args["path"], expected_duration_s=args.get("expected_duration_s"),
            duration_tolerance_s=float(args.get("duration_tolerance_s", 0.5)),
            expected_width=args.get("expected_width"), expected_height=args.get("expected_height"), expected_fps=args.get("expected_fps"),
        )
        res["status"] = res.pop("status", "ok")
        res["tool_status"] = "ok"
        return res

    def _tool_jy_audio_tts(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"text", "output_path", "voice", "rate", "volume", "overwrite"}, {"text", "output_path"})
        wording = _require_str(args, "text")
        output_path = _require_str(args, "output_path")
        res = synthesize_speech(
            wording, output_path,
            voice=str(args.get("voice") or ""),
            rate=int(args.get("rate", 0)),
            volume=int(args.get("volume", 100)),
            overwrite=bool(args.get("overwrite", False)),
        )
        res["tool_status"] = "ok"
        res["next_step"] = "请用 jy_asset_prepare_analysis 登记该 WAV 为音频素材，并在确认点③方案中说明配音语音/语速/时长。"
        return res

    def _tool_jy_measure_loudness(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"path"}, {"path"})
        res = measure_loudness(args["path"])
        res["tool_status"] = "ok"
        return res

    def _tool_jy_media_probe(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"path"}, {"path"})
        res = probe_media(args["path"])
        res["status"] = "ok"
        return res

    def _tool_jy_asset_prepare_analysis(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "path", "max_frames", "scene_threshold", "min_scene_s"}, {"project_id", "path"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        path = _require_str(args, "path")
        aid = asset_id_for_path(path)
        evidence_dir = self.evidence_root / pid / "assets" / aid
        technical = prepare_local_asset(
            path, evidence_dir,
            max_frames=int(args.get("max_frames", 8)),
            scene_threshold=float(args.get("scene_threshold", 0.3)),
            min_scene_s=float(args.get("min_scene_s", 0.5)),
        )
        asset = register_asset_technical(project, technical)
        updated = self._commit(
            project, "asset_prepare_analysis", "jy_asset_prepare_analysis",
            f"技术解析 {technical.get('name')} ({technical.get('kind')}，{len(technical.get('frames') or [])} 帧)",
        )
        return {
            "status": "technical_ready",
            "project_id": pid,
            "revision": updated["revision"],
            "asset": asset,
            "next_step": "请宿主多模态模型逐个素材查看 frames 中的代表帧（或 text.preview），再调用 jy_asset_record_analysis 写入 summary、tags、segments 等详细描述；未写入描述前该素材不可用于编译。",
        }

    def _tool_jy_asset_record_analysis(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "asset_id", "analysis"}, {"project_id", "asset_id", "analysis"})
        pid = _require_str(args, "project_id")
        project = self._load(pid)
        asset_id = _require_str(args, "asset_id")
        asset = record_asset_analysis(project, asset_id, args["analysis"])
        updated = self._commit(
            project, "asset_record_analysis", "jy_asset_record_analysis",
            f"模型分析 {asset.get('name')}（{len((asset.get('analysis') or {}).get('segments') or [])} 段）",
        )
        return {
            "status": "analyzed",
            "project_id": pid,
            "revision": updated["revision"],
            "asset": asset,
            "analysis_status": asset.get("analysis_status"),
        }

    def _tool_jy_get_operation_log(self, args: Dict[str, Any]) -> Dict[str, Any]:
        _args(args, {"project_id", "limit", "tool"})
        entries = self.ledger.query(project_id=args.get("project_id"), limit=int(args.get("limit", 50)), tool=args.get("tool"))
        return {"status": "ok", "entries": entries}