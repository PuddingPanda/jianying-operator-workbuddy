# -*- coding: utf-8 -*-
"""V4 10.3 failure cases: missing media, no permission, encrypted draft, wrong
Jianying version, locked draft, and concurrency serialization.

All tests are deterministic and never touch the real JianyingPro draft folder.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from jianying_operator import resources, rpc
from jianying_operator.models import OperatorError
from jianying_operator.service import OperatorService

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _fixtures import fixture_dir


class FailureCaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jyop_fail_"))
        self._old_root = os.environ.get("JY_DRAFT_ROOT")
        self._old_ver = os.environ.get("JY_JIANYING_VERSION")
        os.environ["JY_DRAFT_ROOT"] = str(self.tmp / "drafts")
        os.environ.pop("JY_JIANYING_VERSION", None)
        self.svc = OperatorService(self.tmp)
        self.assets = fixture_dir()

    def tearDown(self):
        if self._old_root is None:
            os.environ.pop("JY_DRAFT_ROOT", None)
        else:
            os.environ["JY_DRAFT_ROOT"] = self._old_root
        if self._old_ver is None:
            os.environ.pop("JY_JIANYING_VERSION", None)
        else:
            os.environ["JY_JIANYING_VERSION"] = self._old_ver
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _call(self, tool, **kwargs):
        return self.svc.call_tool(tool, kwargs, client="unittest")

    def _record_analysis(self, pid, path):
        prep = self._call("jy_asset_prepare_analysis", project_id=pid, path=str(path), max_frames=2)
        asset = prep["asset"]
        duration = float((asset["technical"].get("probe") or {}).get("duration_s") or 1.0)
        self._call("jy_asset_record_analysis", project_id=pid, asset_id=asset["asset_id"], analysis={
            "summary": "自动化失败用例夹具：纯色测试视频，固定镜头、无人物动作、无音频内容。",
            "tags": ["测试夹具", "纯色"],
            "subjects": ["纯色画面"], "actions": [], "shot_types": ["固定镜头"], "camera_motion": "固定",
            "quality": {"score": 80, "issues": []},
            "segments": [{"start_s": 0.0, "end_s": round(duration, 3), "description": "全片单一纯色背景，无切换无动作。", "visual": "纯色", "usage": "测试占位"}],
            "suggested_role": "broll", "risks": [],
        })

    def _make_compiled(self):
        created = self._call("jy_project_create", name="失败用例项目", output_dir=str(self.tmp / "out"))
        pid = created["project_id"]
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1")
        self._call("jy_project_add_video_clip", project_id=pid, track_id="V1", path=str(self.assets / "main.mp4"), duration_us=1_000_000)
        self._record_analysis(pid, self.assets / "main.mp4")
        for point in ("task_goal", "materials", "edit_plan"):
            self._call("jy_project_confirm", project_id=pid, point=point, decision="confirmed", summary="确认")
        res = self._call("jy_draft_compile", project_id=pid)
        return pid, Path(res["draft"]["dir"]), Path(res["draft"]["content_path"])

    # ------------------------------------------------------------ 素材缺失
    def test_missing_material_at_add(self):
        pid = self._call("jy_project_create", name="素材缺失")["project_id"]
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1")
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_project_add_video_clip", project_id=pid, track_id="V1",
                       path=str(self.tmp / "does_not_exist.mp4"), duration_us=1_000_000)
        self.assertEqual(ctx.exception.code, "MEDIA_NOT_FOUND")
        self.assertEqual(len(self._call("jy_project_get", project_id=pid)["project"]["tracks"][0]["segments"]), 0)

    def test_material_deleted_after_add_blocks_compile(self):
        pid = self._call("jy_project_create", name="素材被删")["project_id"]
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1")
        media = self.tmp / "temp_media.mp4"
        shutil.copyfile(self.assets / "main.mp4", media)
        self._call("jy_project_add_video_clip", project_id=pid, track_id="V1", path=str(media), duration_us=1_000_000)
        self._record_analysis(pid, media)
        for point in ("task_goal", "materials", "edit_plan"):
            self._call("jy_project_confirm", project_id=pid, point=point, decision="confirmed", summary="确认")
        media.unlink()
        val = self._call("jy_project_validate", project_id=pid)
        self.assertFalse(val["compile_ready"])
        self.assertTrue(any("素材不存在" in str(e) for e in val.get("errors", [])), val)
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_draft_compile", project_id=pid)
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        self.assertTrue(any("素材不存在" in str(e) for e in ctx.exception.details))
        self.assertFalse((self.tmp / "drafts").exists() and any((self.tmp / "drafts").iterdir()))

    # ------------------------------------------------------------ 路径无权限
    def test_permission_denied_material(self):
        pid = self._call("jy_project_create", name="路径无权限")["project_id"]
        self._call("jy_project_add_track", project_id=pid, track_type="video", track_id="V1")
        media = self.tmp / "locked.mp4"
        media.write_bytes(b"fake")
        real_open = Path.open

        def fake_open(path_self, *args, **kwargs):
            if Path(path_self) == media.resolve():
                raise PermissionError("simulated ACL deny")
            return real_open(path_self, *args, **kwargs)

        with patch.object(Path, "open", fake_open):
            with self.assertRaises(OperatorError) as ctx:
                self._call("jy_project_add_video_clip", project_id=pid, track_id="V1", path=str(media), duration_us=1_000_000)
        self.assertEqual(ctx.exception.code, "PERMISSION_DENIED")
        self.assertEqual(ctx.exception.status, "needs_user_action")

    # ------------------------------------------------------------ 加密草稿
    def test_encrypted_draft_rejected_before_ui(self):
        pid, draft_dir, content = self._make_compiled()
        content.write_bytes(b"Di49DiTI3jHp9TOLYlIX9iidduIc6nUN" + b"\x00" * 256)
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_draft_open", project_id=pid)
        self.assertEqual(ctx.exception.code, "ENCRYPTED_DRAFT")
        self.assertEqual(ctx.exception.status, "needs_user_action")
        self.assertFalse((draft_dir / ".locked").exists())
        # 状态保持 compiled，没有假成功
        self.assertEqual(self._call("jy_project_get", project_id=pid)["project"]["status"], "compiled")

    # ------------------------------------------------------------ 版本不符
    def test_version_mismatch_rejected(self):
        pid, _draft_dir, _content = self._make_compiled()
        os.environ["JY_JIANYING_VERSION"] = "12.2.0"
        info = resources.jianying_version_info()
        self.assertFalse(info["supported"])
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_draft_open", project_id=pid)
        self.assertEqual(ctx.exception.code, "VERSION_UNSUPPORTED")
        self.assertEqual(ctx.exception.status, "needs_user_action")
        self.assertIn("12.2.0", ctx.exception.message)
        # 12.1.x 兼容系列允许但必须标记非基线（升级需重跑探针）
        os.environ["JY_JIANYING_VERSION"] = "12.1.5"
        info2 = resources.jianying_version_info()
        self.assertTrue(info2["supported"])
        self.assertFalse(info2["baseline_verified"])
        self.assertIn("12.1.0.15067", info2["baseline"])

    def test_capabilities_reports_version_gate(self):
        caps = self._call("jy_get_capabilities")
        jy = caps["environment"]["jianying"]
        self.assertTrue(jy["supported"])
        self.assertEqual(jy["baseline"], "12.1.0.15067")
        self.assertTrue(jy["baseline_verified"])

    # ------------------------------------------------------------ 剪映正打开该草稿
    def test_locked_draft_rejected_for_open_and_compile(self):
        pid, draft_dir, _content = self._make_compiled()
        (draft_dir / ".locked").write_text("", encoding="utf-8")
        with self.assertRaises(OperatorError) as ctx:
            self._call("jy_draft_open", project_id=pid)
        self.assertEqual(ctx.exception.code, "PROJECT_LOCKED")
        with self.assertRaises(OperatorError) as ctx2:
            self._call("jy_draft_compile", project_id=pid, replace=True)
        self.assertEqual(ctx2.exception.code, "PROJECT_LOCKED")
        # 编译失败不能破坏原草稿
        self.assertTrue((draft_dir / "draft_content.json").read_bytes().lstrip().startswith(b"{"))


class DaemonConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jyop_concurrency_"))
        self._old_root = os.environ.get("JY_DRAFT_ROOT")
        os.environ["JY_DRAFT_ROOT"] = str(self.tmp / "drafts")

    def tearDown(self):
        if self._old_root is None:
            os.environ.pop("JY_DRAFT_ROOT", None)
        else:
            os.environ["JY_DRAFT_ROOT"] = self._old_root
        try:
            rpc.shutdown(self.tmp)
        except Exception:
            pass
        time.sleep(0.5)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_concurrent_calls_are_serialized(self):
        created = rpc.call_tool("jy_project_create", {"name": "并发测试"}, data_dir=self.tmp, client="unittest")
        pid = created["project_id"]

        def update(i):
            return rpc.call_tool("jy_project_update", {"project_id": pid, "patch": {"notes": f"concurrent-{i}"}},
                                 data_dir=self.tmp, client=f"worker-{i}", timeout=30)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(update, range(4)))
        revisions = sorted(r["revision"] for r in results)
        self.assertEqual(revisions, [2, 3, 4, 5], "4 个并发更新必须被串行化为 4 个连续 revision，不能丢写")
        final = rpc.call_tool("jy_project_get", {"project_id": pid}, data_dir=self.tmp, client="unittest")
        self.assertEqual(final["revision"], 5)
        self.assertTrue(str(final["project"].get("notes", "")).startswith("concurrent-"))
        log = rpc.call_tool("jy_get_operation_log", {"project_id": pid, "limit": 50}, data_dir=self.tmp, client="unittest")
        self.assertEqual(sum(1 for e in log["entries"] if e["tool"] == "jy_project_update"), 4)
        # 快照文件数量一致
        rev_dir = self.tmp / "projects" / pid / "revisions"
        self.assertTrue((rev_dir / "rev_0005.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)