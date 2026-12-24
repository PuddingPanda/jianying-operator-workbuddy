# -*- coding: utf-8 -*-
"""Host integration contract smoke test and Skill rule coverage."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
HOST_DIR = ROOT / "host_integration"
if str(HOST_DIR) not in sys.path:
    sys.path.insert(0, str(HOST_DIR))

import contract_smoke  # noqa: E402


class HostContractTests(unittest.TestCase):
    def test_mcp_contract_smoke(self):
        report = contract_smoke.run_smoke(sys.executable)
        self.assertTrue(report.get("ok"), json.dumps(report, ensure_ascii=False))
        self.assertEqual(report["host"], contract_smoke.HOST_NAME)
        self.assertEqual(report["tool_count"], 30)
        caps = report["capabilities"]
        self.assertEqual(len(caps["confirmation_points"]), 5)
        self.assertEqual(len(caps["fast_mode_redlines"]), 3)
        self.assertIn("叠化", caps["catalog"]["transitions"])
        self.assertIn("模糊", caps["catalog"]["video_effects"])
        self.assertEqual(caps["catalog"]["fonts"], [])
        self.assertEqual(report["fast_mode_gate"]["code"], "PRECONDITION_FAILED")

    def test_skill_covers_v4_rules(self):
        p = HOST_DIR / "skill" / "jianying-operator" / "SKILL.md"
        self.assertTrue(p.is_file(), p)
        t = p.read_text(encoding="utf-8")
        for needle in ("第 0 步", "五个确认点", "复述", "继续调整", "快速模式", "覆盖任何已有文件",
                       "删除类操作", "L3", "不调用剪映智能助手", "不假成功", "jy_get_capabilities", "jy_asset_prepare_analysis", "jy_asset_record_analysis", "逐个素材", "model_analyzed", "jy_audio_tts", "联网", "配音", "配乐", "右键", "点击"):
            self.assertIn(needle, t)


if __name__ == "__main__":
    unittest.main(verbosity=2)