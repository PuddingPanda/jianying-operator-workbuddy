# -*- coding: utf-8 -*-
"""MCP tool catalogue (JSON Schema) for Jianying Operator."""
from __future__ import annotations

from typing import Any, Dict, List

from .constants import CONFIRMATION_POINTS

_STR = {"type": "string"}
_INT = {"type": "integer"}
_NUM = {"type": "number"}
_BOOL = {"type": "boolean"}


def _schema(props: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_OBJECT = {"type": "object"}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "jy_get_capabilities",
        "description": "探测本机剪映、草稿目录、实测资源目录（特效/转场/字体）与任务确认规则。新任务首次可调用。",
        "inputSchema": _schema({}, []),
    },
    {
        "name": "jy_project_create",
        "description": "创建 project.json（唯一事实源）。standard 为默认；快速模式必须由用户明确要求后调用 jy_project_set_mode。",
        "inputSchema": _schema({
            "name": {**_STR, "description": "项目名称"},
            "goal": {**_STR, "description": "剪辑目标（用户确认后写入）"},
            "output_dir": {**_STR, "description": "导出目录，默认 data/outputs/<project_id>/export"},
            "width": {**_INT, "default": 1080},
            "height": {**_INT, "default": 1920},
            "fps": {**_INT, "default": 30},
            "mode": {**_STR, "enum": ["standard"], "default": "standard"},
        }, ["name"]),
    },
    {
        "name": "jy_project_get",
        "description": "读取 project.json 当前版本或历史 revision。",
        "inputSchema": _schema({"project_id": _STR, "revision": _INT}, ["project_id"]),
    },
    {
        "name": "jy_project_list",
        "description": "列出本机所有项目。",
        "inputSchema": _schema({}, []),
    },
    {
        "name": "jy_project_update",
        "description": "更新项目基础字段（name/goal/notes）。画布与输出请用 jy_project_set_output。",
        "inputSchema": _schema({"project_id": _STR, "patch": _OBJECT}, ["project_id", "patch"]),
    },
    {
        "name": "jy_project_set_mode",
        "description": "切换 standard/fast 模式。fast 仅在用户明确说出「开启快速模式/按推荐方案走」后，传 enabled_by_user=true；Agent 不得自行推断。快速模式不可跳过覆盖文件、云端发帧、删除三类确认。",
        "inputSchema": _schema({
            "project_id": _STR,
            "mode": {**_STR, "enum": ["standard", "fast"]},
            "enabled_by_user": {**_BOOL, "default": False},
            "note": _STR,
        }, ["project_id", "mode"]),
    },
    {
        "name": "jy_project_confirm",
        "description": "记录五个确认点之一的结果：task_goal/materials/edit_plan/polish_plan/export。Agent 必须先向用户展示 2~3 个候选、复述用户选择并得到确认后再调用；summary 写明复述摘要。",
        "inputSchema": _schema({
            "project_id": _STR,
            "point": {**_STR, "enum": CONFIRMATION_POINTS},
            "decision": {**_STR, "enum": ["confirmed", "pending", "cancelled", "superseded"]},
            "summary": {**_STR, "description": "向用户复述的确认摘要（confirmed 时必填）"},
        }, ["project_id", "point", "decision"]),
    },
    {
        "name": "jy_project_add_track",
        "description": "新增轨道（video/audio/text）。建议主视频轨排 order=0，其后的叠加视频轨排 order=1，再音频、字幕。",
        "inputSchema": _schema({
            "project_id": _STR,
            "track_type": {**_STR, "enum": ["video", "audio", "text"]},
            "name": _STR, "track_id": _STR, "order": _INT,
        }, ["project_id", "track_type"]),
    },
    {
        "name": "jy_project_add_video_clip",
        "description": "向视频轨道添加片段（支持入出点、变速、音量、画中画 clip 变换）。素材只读，不修改原文件。",
        "inputSchema": _schema({
            "project_id": _STR, "track_id": _STR, "path": _STR,
            "duration_us": _INT, "target_start_us": {**_INT, "default": 0},
            "source_start_us": {**_INT, "default": 0}, "speed": {**_NUM, "default": 1.0},
            "volume": {**_NUM, "default": 1.0},
            "clip": {"type": "object", "description": "scale_x/scale_y/transform_x/transform_y/rotation/alpha"},
        }, ["project_id", "track_id", "path", "duration_us"]),
    },
    {
        "name": "jy_project_add_audio_clip",
        "description": "向音频轨道添加片段（支持入出点、音量、淡入淡出）。",
        "inputSchema": _schema({
            "project_id": _STR, "track_id": _STR, "path": _STR,
            "duration_us": _INT, "target_start_us": {**_INT, "default": 0},
            "source_start_us": {**_INT, "default": 0}, "speed": {**_NUM, "default": 1.0},
            "volume": {**_NUM, "default": 1.0}, "fade_in_us": {**_INT, "default": 0}, "fade_out_us": {**_INT, "default": 0},
        }, ["project_id", "track_id", "path", "duration_us"]),
    },
    {
        "name": "jy_project_add_text_clip",
        "description": "向字幕/文本轨道添加字幕片段。",
        "inputSchema": _schema({
            "project_id": _STR, "track_id": _STR, "text": _STR, "duration_us": _INT,
            "target_start_us": {**_INT, "default": 0}, "style": _OBJECT, "clip": _OBJECT,
        }, ["project_id", "track_id", "text", "duration_us"]),
    },
    {
        "name": "jy_project_update_clip",
        "description": "修改片段属性（volume/speed/clip/style/text/fade 等），仅允许该轨道类型支持的字段。",
        "inputSchema": _schema({"project_id": _STR, "track_id": _STR, "clip_id": _STR, "patch": _OBJECT}, ["project_id", "track_id", "clip_id", "patch"]),
    },
    {
        "name": "jy_project_add_effect",
        "description": "为视频片段添加本机实测目录中的特效；禁止凭名字编造未验证资源。",
        "inputSchema": _schema({"project_id": _STR, "track_id": _STR, "clip_id": _STR, "name": _STR}, ["project_id", "track_id", "clip_id", "name"]),
    },
    {
        "name": "jy_project_add_transition",
        "description": "在视频片段后添加本机实测转场（转场记在前一段片段上）。",
        "inputSchema": _schema({"project_id": _STR, "track_id": _STR, "clip_id": _STR, "name": _STR, "duration_us": _INT}, ["project_id", "track_id", "clip_id", "name"]),
    },
    {
        "name": "jy_project_add_keyframe",
        "description": "添加关键帧。视频支持 alpha/scale_x/scale_y/rotation/transform_x/transform_y；音频支持 volume。",
        "inputSchema": _schema({"project_id": _STR, "track_id": _STR, "clip_id": _STR, "property": _STR, "time_offset_us": _INT, "value": _NUM}, ["project_id", "track_id", "clip_id", "property", "time_offset_us", "value"]),
    },
    {
        "name": "jy_project_set_output",
        "description": "设置项目输出目录/文件名/覆盖开关，或画布宽高/fps。",
        "inputSchema": _schema({"project_id": _STR, "dir": _STR, "filename": _STR, "overwrite": _BOOL, "width": _INT, "height": _INT, "fps": _INT}, ["project_id"]),
    },
    {
        "name": "jy_project_validate",
        "description": "校验 project.json 与确认点是否满足编译/导出前置条件。",
        "inputSchema": _schema({"project_id": _STR}, ["project_id"]),
    },
    {
        "name": "jy_project_diff",
        "description": "对比项目两个 revision 的差异。",
        "inputSchema": _schema({"project_id": _STR, "from_revision": _INT, "to_revision": _INT}, ["project_id", "from_revision", "to_revision"]),
    },
    {
        "name": "jy_project_rollback",
        "description": "把 project.json 回滚到指定 revision，并生成一个新的可审计 revision。",
        "inputSchema": _schema({"project_id": _STR, "to_revision": _INT}, ["project_id", "to_revision"]),
    },
    {
        "name": "jy_draft_compile",
        "description": "把 project.json 编译为新明文剪映草稿（仅编译产物，不修改 project.json 事实源）。若目标草稿已存在会先备份。",
        "inputSchema": _schema({"project_id": _STR, "draft_name": _STR, "replace": {**_BOOL, "default": True}}, ["project_id"]),
    },
    {
        "name": "jy_draft_open",
        "description": "重载剪映首页并打开刚编译的草稿（双击首页第一张草稿卡片），校验编辑器窗口与 .locked，保存截图证据。",
        "inputSchema": _schema({"project_id": _STR}, ["project_id"]),
    },
    {
        "name": "jy_draft_close",
        "description": "关闭剪映编辑器并确认草稿 .locked 已释放。",
        "inputSchema": _schema({"project_id": _STR}, ["project_id"]),
    },
    {
        "name": "jy_export_video",
        "description": "通过剪映 UI（Ctrl+E）导出当前已打开草稿；需五个确认点均 confirmed；默认不覆盖已有导出文件。导出后用 ffprobe 与 ebur128 验证。",
        "inputSchema": _schema({
            "project_id": _STR, "output_path": _STR, "overwrite": _BOOL,
            "confirmed_overwrite": {**_BOOL, "description": "覆盖已有导出的用户明确同意；默认 false"},
            "close_editor_after": {**_BOOL, "default": True}, "timeout_s": {**_NUM, "default": 180},
        }, ["project_id"]),
    },
    {
        "name": "jy_validate_export",
        "description": "ffprobe 校验导出文件：可播放、H.264+AAC、分辨率/帧率/时长容差。",
        "inputSchema": _schema({"path": _STR, "expected_duration_s": _NUM, "duration_tolerance_s": _NUM, "expected_width": _INT, "expected_height": _INT, "expected_fps": _NUM}, ["path"]),
    },
    {
        "name": "jy_measure_loudness",
        "description": "使用 ffmpeg ebur128 测量响度与真峰值（验收目标 -14 LUFS ±1 LU、真峰值 ≤ -1 dBTP）。",
        "inputSchema": _schema({"path": _STR}, ["path"]),
    },
    {
        "name": "jy_audio_tts",
        "description": "本地配音/口播合成：使用 Windows 内置 SAPI 语音（中文默认自动选择 zh-CN 语音）生成 WAV 文件，不调用剪映智能助手。用户未提供配音且确认需要配音时使用；输出可用 voice（如 Huihui/Yaoyao/Kangkang）、rate(-10~10)、volume(0~100) 调整；覆盖已有文件前必须取得用户同意。生成后请用 jy_asset_prepare_analysis + jy_asset_record_analysis 登记为 audio 素材。",
        "inputSchema": _schema({
            "text": {**_STR, "description": "口播稿/配音文本（最多 12000 字符）"},
            "output_path": {**_STR, "description": "输出 WAV 路径（非 .wav 会自动补 .wav）"},
            "voice": {**_STR, "description": "可选语音名或子串；留空自动选择中文 zh-CN 语音"},
            "rate": {**_INT, "default": 0, "description": "语速 -10~10，默认 0"},
            "volume": {**_INT, "default": 100, "description": "音量 0~100，默认 100"},
            "overwrite": {**_BOOL, "default": False, "description": "输出已存在时是否覆盖；默认拒绝，需用户明确同意后传 true"},
        }, ["text", "output_path"]),
    },
    {
        "name": "jy_asset_prepare_analysis",
        "description": "对单个素材做本机技术解析：元数据、镜头切分、代表帧、音频响度/静音段、文本预览，并写入 project.json。确认点②素材范围确认后逐个素材调用；把返回的 frames/text.preview 交给宿主多模态模型逐帧分析，再用 jy_asset_record_analysis 写入详细描述。",
        "inputSchema": _schema({
            "project_id": _STR,
            "path": {**_STR, "description": "单个本地素材路径（视频/音频/图片/文本）"},
            "max_frames": {**_INT, "default": 8, "description": "最多提取的代表帧数（1~16，默认 8）"},
            "scene_threshold": {**_NUM, "default": 0.3, "description": "ffmpeg 镜头切换阈值（0.05~0.95，默认 0.3）"},
            "min_scene_s": {**_NUM, "default": 0.5, "description": "最短镜头段秒数（默认 0.5）"},
        }, ["project_id", "path"]),
    },
    {
        "name": "jy_asset_record_analysis",
        "description": "把宿主多模态模型对单个素材的详细分析写回 project.json。必须逐素材调用：summary（≥10 字详细描述主体/场景/动作/景别/运镜/光线色彩/画质/情绪）、tags、subjects、actions、setting、shot_types、camera_motion、mood、quality、segments（视频/音频必填，按时间给 start_s/end_s/description/visual/audio/usage）、suggested_role、risks、on_screen_text。只做技术解析未写本描述的素材会阻断编译。",
        "inputSchema": _schema({
            "project_id": _STR,
            "asset_id": {**_STR, "description": "jy_asset_prepare_analysis 返回的 asset_id"},
            "analysis": {
                "type": "object",
                "description": "结构化详细分析：{summary, content_type?, subjects?, actions?, setting?, shot_types?, camera_motion?, mood?, tags, quality?:{score?,issues?}, segments?:[{start_s,end_s,description,visual?,audio?,usage?,on_screen_text?,confidence?}], suggested_role?, risks?, on_screen_text?, analyzed_by?}",
            },
        }, ["project_id", "asset_id", "analysis"]),
    },
    {
        "name": "jy_media_probe",
        "description": "ffprobe 检查单个音视频素材的分辨率、帧率、时长与音轨信息。仅技术元数据，不做内容分析；内容分析请用 jy_asset_prepare_analysis + jy_asset_record_analysis。",
        "inputSchema": _schema({"path": _STR}, ["path"]),
    },
    {
        "name": "jy_get_operation_log",
        "description": "查询操作账本（SQLite）最近记录，支持按项目或工具过滤。",
        "inputSchema": _schema({"project_id": _STR, "limit": {**_INT, "default": 50}, "tool": _STR}, []),
    },
]

TOOL_BY_NAME = {t["name"]: t for t in TOOLS}
TOOL_NAMES = [t["name"] for t in TOOLS]