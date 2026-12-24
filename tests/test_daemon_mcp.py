# -*- coding: utf-8 -*-
"""Phase 1 integration tests: singleton daemon + stdio MCP proxy contract."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jianying_operator import rpc
from jianying_operator.tools import TOOLS


class DaemonMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jyop_daemon_"))
        self.env = dict(os.environ)
        self.env["PYTHONPATH"] = str(ROOT)
        self.env["JY_OPERATOR_DATA_DIR"] = str(self.tmp)
        self.env["JY_DRAFT_ROOT"] = str(self.tmp / "drafts")

    def tearDown(self):
        try:
            rpc.shutdown(self.tmp)
        except Exception:
            pass
        time.sleep(0.5)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_single_instance_and_mcp_stdio(self):
        created = rpc.call_tool("jy_project_create", {"name": "守护进程测试"}, data_dir=self.tmp, client="unittest")
        pid = created["project_id"]
        h1 = rpc.health(self.tmp)
        self.assertIsNotNone(h1)
        self.assertEqual(h1["service"], "jianying-operator")

        # 第二个 daemon 进程应因单例互斥锁立即退出，且原守护进程 pid 不变
        proc = subprocess.run(
            [sys.executable, "-m", "jianying_operator.daemon", "--data-dir", str(self.tmp)],
            cwd=str(ROOT), env=self.env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 0)
        h2 = rpc.health(self.tmp)
        self.assertEqual(h1["pid"], h2["pid"])

        # RPC tools/list 与本地 schema 一致
        listed = rpc.list_tools_rpc(self.tmp, client="unittest")
        self.assertEqual([t["name"] for t in listed["tools"]], [t["name"] for t in TOOLS])

        # MCP stdio 握手、工具列表、成功调用、错误调用
        mcp = subprocess.Popen(
            [sys.executable, "-m", "jianying_operator.mcp_server", "--data-dir", str(self.tmp), "--client", "unittest-mcp"],
            cwd=str(ROOT), env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

        def send(msg):
            mcp.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            mcp.stdin.flush()

        def recv():
            line = mcp.stdout.readline()
            if not line:
                raise AssertionError(f"MCP server closed unexpectedly; stderr={mcp.stderr.read().decode('utf-8', errors='replace')}")
            return json.loads(line.decode("utf-8"))

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "unittest", "version": "1"}}})
        init = recv()
        self.assertEqual(init["result"]["serverInfo"]["name"], "jianying-operator")
        self.assertIn("tools", init["result"]["capabilities"])
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tl = recv()
        self.assertEqual(len(tl["result"]["tools"]), len(TOOLS))

        send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "jy_project_get", "arguments": {"project_id": pid}}})
        got = recv()
        self.assertFalse(got["result"]["isError"])
        payload = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual(payload["project"]["name"], "守护进程测试")
        self.assertEqual(payload["project"]["mode"], "standard")
        self.assertIsInstance(got["result"].get("structuredContent"), dict)

        send({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "jy_project_set_mode", "arguments": {"project_id": pid, "mode": "fast", "enabled_by_user": False}}})
        fast_err = recv()
        self.assertTrue(fast_err["result"]["isError"])
        err_payload = json.loads(fast_err["result"]["content"][0]["text"])
        self.assertEqual(err_payload["code"], "PRECONDITION_FAILED")

        send({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "jy_unknown_tool", "arguments": {}}})
        unknown = recv()
        self.assertTrue(unknown["result"]["isError"])

        send({"jsonrpc": "2.0", "id": 6, "method": "no/such/method"})
        bad = recv()
        self.assertEqual(bad["error"]["code"], -32601)

        send({"jsonrpc": "2.0", "method": "exit"})
        mcp.stdin.close()
        mcp.wait(timeout=10)
        self.assertEqual(mcp.returncode, 0)

        # 查询操作账本，确认 MCP 调用已记账
        log = rpc.call_tool("jy_get_operation_log", {"project_id": pid, "limit": 20}, data_dir=self.tmp, client="unittest")
        tools_logged = [e["tool"] for e in log["entries"]]
        self.assertIn("jy_project_get", tools_logged)
        self.assertIn("jy_project_set_mode", tools_logged)

        rpc.shutdown(self.tmp)
        time.sleep(1.0)
        self.assertIsNone(rpc.health(self.tmp))


if __name__ == "__main__":
    unittest.main(verbosity=2)