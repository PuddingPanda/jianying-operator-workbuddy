# -*- coding: utf-8 -*-
"""Phase 1 unit tests: project.json model, revisions, confirmation gates."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from jianying_operator.models import OperatorError
from jianying_operator.resources import load_catalog
from jianying_operator.service import OperatorService

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _fixtures import fixture_dir


class Phase1ModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jyop_phase1_"))
        self._old_draft_root = os.environ.get("JY_DRAFT_ROOT")
        os.environ["JY_DRAFT_ROOT"] = str(self.tmp / "drafts")
        self.svc = OperatorService(self.tmp)
        self.assets = fixture_dir()

    def tearDown(self):
        if self._old_draft_root is None:
            os.environ.pop("JY_DRAFT_ROOT", None)
        else:
            os.environ["JY_DRAFT_ROOT"] = self._old_draft_root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _call(self, tool, **kwargs):
        return self.svc.call_tool(tool, kwargs, client="unittest")

    def _prepare_and_record_analysis(self, pid, path):
        prep = self._call("jy_asset_prepare_analysis", project_id=pid, path=str(path), max_frames=3)
        self.assertEqual(prep["status"], "technical_ready")
        asset = prep["asset"]
        aid = asset["asset_id"]
        tech = asset["technical"]
        kind = tech["kind"]
        self.assertEqual(asset["analysis_status"], "technical_only")
        if kind in ("video", "image"):
            self.assertTrue(tech["frames"], tech)
            self.assertTrue(Path(tech["frames"][0]["frame_path"]).is_file())
        duration = float((tech.get("probe") or {}).get("duration_s") or 0.0)
        if kind == "audio":
            duration = float(((tech.get("probe") or {}).get("audio") or {}).get("duration_s") or duration)
        analysis = {
            "summary": f"测试素材 {Path(path).name}：确定性夹具生成的纯色/纯音画面，用于验证逐个素材的模型详细分析与编译门禁。",
            "tags": ["测试夹具", "纯色" if kind != "audio" else "纯音"],
            "subjects": ["纯色画面"] if kind != "audio" else ["440Hz 正弦音"],
            "actions": [],
            "setting": "测试环境",
            "shot_types": ["固定镜头"] if kind != "audio" else [],
            "camera_motion": "无" if kind != "audio" else "",
            "mood": "中性",
            "quality": {"score": 80, "issues": []},
            "segments": [{
                "start_s": 0.0, "end_s": round(max(duration, 0.1), 3),
                "description": "全片保持单一纯色/纯音，无镜头切换、无人物动作。",
                "visual": "单一颜色背景" if kind != "audio" else "无画面",
                "audio": "无音频" if kind != "audio" else "持续 440Hz 纯音，无静音段",
                "usage": "适合作为占位/测试素材",
            }],
            "suggested_role": "broll" if kind == "video" else ("music" if kind == "audio" else "reference"),
            "risks": [],
        }
        rec = self._call("jy_asset_record_analysis", project_id=pid, asset_id=aid, analysis=analysis)
        self.assertEqual(rec["analysis_status"], "model_analyzed")
        return aid

    def test_per_asset_model_analysis_gate_and_record(self):
        created = self._call("jy_project_create", name="逐素材分析", output_dir=str(self.tmp / "out_analysis"))
        pid = created["project_id"]
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1")
        self._call("jy_project_add_video_clip", project_id=pid, track_id="V1", path=str(self.assets / "main.mp4"), duration_us=3_000_000)
        for point in ("task_goal", "materials", "edit_plan"):
            self._call("jy_project_confirm", project_id=pid, point=point, decision="confirmed", summary="确认")

        # 只有片段、没有逐素材分析：禁止编译
        val = self._call("jy_project_validate", project_id=pid)
        self.assertFalse(val["compile_ready"])
        self.assertTrue(any("尚未逐个分析" in e for e in val["compile_ready_errors"]), val)

        # 只做技术解析（元数据/代表帧）仍不够
        prep = self._call("jy_asset_prepare_analysis", project_id=pid, path=str(self.assets / "main.mp4"), max_frames=3)
        aid = prep["asset"]["asset_id"]
        self.assertEqual(prep["asset"]["analysis_status"], "technical_only")
        self.assertTrue(prep["asset"]["technical"]["frames"])
        val = self._call("jy_project_validate", project_id=pid)
        self.assertFalse(val["compile_ready"])
        self.assertTrue(any("仅有技术解析" in e for e in val["compile_ready_errors"]), val)

        # 模型描述过短/缺分段必须被拒绝，不能伪造“已分析”
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_asset_record_analysis", project_id=pid, asset_id=aid, analysis={"summary": "蓝色", "tags": ["测试"]})
        self.assertEqual(ctx.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(OperatorError) as ctx2:
            self._call("jy_asset_record_analysis", project_id=pid, asset_id=aid, analysis={
                "summary": "纯蓝测试画面，固定镜头无人物无动作，属于合成测试素材。", "tags": ["测试"], "segments": [],
            })
        self.assertEqual(ctx2.exception.code, "INVALID_ARGUMENT")

        # 写入逐个素材的详细描述后，才允许编译
        self._prepare_and_record_analysis(pid, self.assets / "main.mp4")
        val = self._call("jy_project_validate", project_id=pid)
        self.assertTrue(val["compile_ready"], val)
        project = self._call("jy_project_get", project_id=pid)["project"]
        self.assertEqual(len(project["assets"]), 1)
        self.assertEqual(project["assets"][0]["analysis_status"], "model_analyzed")
        self.assertIn("summary", project["assets"][0]["analysis"])
        self.assertTrue(project["assets"][0]["analysis"]["segments"])

        # 文本素材也走逐素材技术解析（无代表帧，提供 preview）
        text_file = self.tmp / "script.txt"
        text_file.write_text("第一句口播文案\n第二句口播文案\n", encoding="utf-8")
        text_prep = self._call("jy_asset_prepare_analysis", project_id=pid, path=str(text_file))
        self.assertEqual(text_prep["asset"]["technical"]["kind"], "text")
        self.assertIn("第一句口播文案", text_prep["asset"]["technical"]["text"]["preview"])
        self.assertEqual(text_prep["asset"]["technical"]["frames"], [])

    @unittest.skipUnless(os.name == "nt", "Windows SAPI only")
    def test_audio_tts_tool_generates_and_refuses_overwrite(self):
        out = self.tmp / "tts" / "voice.wav"
        res = self._call("jy_audio_tts", text="大家好，这是剪映插件配音测试。", output_path=str(out), voice="Huihui")
        self.assertEqual(res["tool_status"], "ok")
        self.assertTrue(out.is_file() and out.stat().st_size > 1000)
        self.assertTrue(res["probe"])
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_audio_tts", text="重复输出测试", output_path=str(out))
        self.assertEqual(ctx.exception.code, "CONFLICT")
        res2 = self._call("jy_audio_tts", text="覆盖输出测试", output_path=str(out), overwrite=True)
        self.assertTrue(res2["size_bytes"] > 1000)

    def test_project_lifecycle_confirmation_and_rollback(self):
        created = self._call("jy_project_create", name="单测项目", goal="验证 project.json", output_dir=str(self.tmp / "out"))
        pid = created["project_id"]
        self.assertTrue(pid.startswith("prj_"))
        self.assertEqual(created["project"]["mode"], "standard")
        self.assertEqual(created["revision"], 1)

        # 快速模式必须由用户明确启用
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_project_set_mode", project_id=pid, mode="fast", enabled_by_user=False)
        self.assertEqual(ctx.exception.code, "PRECONDITION_FAILED")
        fast = self._call("jy_project_set_mode", project_id=pid, mode="fast", enabled_by_user=True, note="用户说按推荐方案走")
        self.assertEqual(fast["mode"], "fast")
        rev_fast = fast["revision"]
        back = self._call("jy_project_set_mode", project_id=pid, mode="standard")
        rev_standard = back["revision"]

        # 建三轨并添加片段
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1", name="V1_main")
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V2", name="V2_broll")
        self._call("jy_project_add_track", project_id=pid, track_type="audio", track_id="A1", name="A1_bgm")
        self._call("jy_project_add_track", project_id=pid, track_type="text", track_id="T1", name="T1_sub")
        v1 = self._call("jy_project_add_video_clip", project_id=pid, track_id="V1", path=str(self.assets / "main.mp4"), duration_us=3_000_000)["clip"]
        v2 = self._call("jy_project_add_video_clip", project_id=pid, track_id="V2", path=str(self.assets / "broll.mp4"), duration_us=2_000_000, target_start_us=300_000, clip={"scale_x": 0.35, "scale_y": 0.35, "transform_x": 0.35, "transform_y": -0.35})["clip"]
        self._call("jy_project_add_audio_clip", project_id=pid, track_id="A1", path=str(self.assets / "bgm.wav"), duration_us=3_000_000, volume=0.6, fade_in_us=200_000, fade_out_us=200_000)
        self._call("jy_project_add_text_clip", project_id=pid, track_id="T1", text="单测字幕", duration_us=2_000_000, style={"size": 12.0, "bold": True})

        # 逐个素材完成模型分析（V4 素材分析门禁）
        for name in ("main.mp4", "broll.mp4", "bgm.wav"):
            self._prepare_and_record_analysis(pid, self.assets / name)

        # 未确认前禁止编译
        val = self._call("jy_project_validate", project_id=pid)
        self.assertFalse(val["compile_ready"])
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_draft_compile", project_id=pid)
        self.assertEqual(ctx.exception.code, "PRECONDITION_FAILED")

        # 特效/转场白名单校验
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_project_add_effect", project_id=pid, track_id="V1", clip_id=v1["clip_id"], name="不存在的特效")
        self.assertEqual(ctx.exception.code, "RESOURCE_NOT_VERIFIED")
        self._call("jy_project_add_effect", project_id=pid, track_id="V1", clip_id=v1["clip_id"], name="模糊")
        self._call("jy_project_add_transition", project_id=pid, track_id="V1", clip_id=v1["clip_id"], name="叠化", duration_us=500_000)
        self._call("jy_project_add_keyframe", project_id=pid, track_id="V1", clip_id=v1["clip_id"], property="alpha", time_offset_us=0, value=1.0)
        self._call("jy_project_add_keyframe", project_id=pid, track_id="V1", clip_id=v1["clip_id"], property="alpha", time_offset_us=1_400_000, value=0.8)
        with self.assertRaises(OperatorError):
            self._call("jy_project_add_keyframe", project_id=pid, track_id="T1", clip_id=v2["clip_id"], property="alpha", time_offset_us=0, value=1.0)

        # 更新片段 + diff + rollback
        before_update = self._call("jy_project_get", project_id=pid)["revision"]
        self._call("jy_project_update_clip", project_id=pid, track_id="V2", clip_id=v2["clip_id"], patch={"volume": 0.5})
        after_update = self._call("jy_project_get", project_id=pid)["revision"]
        self.assertEqual(after_update, before_update + 1)
        diff = self._call("jy_project_diff", project_id=pid, from_revision=before_update, to_revision=after_update)
        self.assertTrue(diff["changed"])
        self.assertTrue(any("volume" in c["path"] for c in diff["changes"]))

        # 逐项确认前三点后可编译
        for point in ("task_goal", "materials", "edit_plan"):
            self._call("jy_project_confirm", project_id=pid, point=point, decision="confirmed", summary=f"{point} 已复述并确认")
        val = self._call("jy_project_validate", project_id=pid)
        self.assertTrue(val["compile_ready"], val)
        self.assertFalse(val["export_ready"])

        compiled = self._call("jy_draft_compile", project_id=pid)
        self.assertEqual(compiled["status"], "compiled")
        self.assertTrue(compiled["draft"]["name"].startswith("JY_"))
        self.assertTrue(Path(compiled["draft"]["content_path"]).is_file())
        self.assertTrue(compiled["compile_report"]["plaintext"])
        self.assertEqual(compiled["compile_report"]["track_count"], 4)
        rev_compiled = compiled["revision"]

        # 回滚到 fast 模式那版：应恢复为 fast，并生成新的 revision 与 stale 草稿
        rolled = self._call("jy_project_rollback", project_id=pid, to_revision=rev_fast)
        self.assertEqual(rolled["project"]["mode"], "fast")
        self.assertGreater(rolled["revision"], rev_compiled)
        self.assertNotIn("tracks", {k for k in rolled["project"] if rolled["project"]["tracks"]})
        # 上一条断言等价于回滚到了还没有轨道的版本
        self.assertEqual(len(rolled["project"]["tracks"]), 0)

    def test_five_point_export_gate(self):
        created = self._call("jy_project_create", name="导出闸门")
        pid = created["project_id"]
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1")
        self._call("jy_project_add_video_clip", project_id=pid, track_id="V1", path=str(self.assets / "main.mp4"), duration_us=1_000_000)
        for point in ("task_goal", "materials", "edit_plan", "polish_plan"):
            self._call("jy_project_confirm", project_id=pid, point=point, decision="confirmed", summary="确认")
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_export_video", project_id=pid)
        self.assertEqual(ctx.exception.code, "PRECONDITION_FAILED")
        self._call("jy_project_confirm", project_id=pid, point="export", decision="confirmed", summary="确认导出 1080p")
        val = self._call("jy_project_validate", project_id=pid)
        self.assertTrue(val["export_ready"], val)


if __name__ == "__main__":
    unittest.main(verbosity=2)