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