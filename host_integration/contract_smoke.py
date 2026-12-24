# -*- coding: utf-8 -*-
"""Contract smoke test for a single host MCP template.

Spawns the stdio MCP proxy exactly as the host config specifies, then checks:
initialize -> tools/list -> jy_get_capabilities -> project create/get ->
unauthorized fast-mode rejection -> clean shutdown.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

HERE = Path(__file__).resolve().parent
OPERATOR_ROOT = HERE.parent
if str(OPERATOR_ROOT) not in sys.path:
    sys.path.insert(0, str(OPERATOR_ROOT))

from jianying_operator import rpc  # noqa: E402

HOST_NAME = "workbuddy"


def _subst(obj: Any, mapping: Dict[str, str]) -> Any:
    if isinstance(obj, str):
        out = obj
        for k, v in mapping.items():
            out = out.replace("{{" + k + "}}", v)
        return out
    if isinstance(obj, list):
        return [_subst(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst(v, mapping) for k, v in obj.items()}
    return obj


def load_host_spec(*, data_dir: str, python_exe: str) -> Dict[str, Any]:
    template = json.loads((HERE / "mcp.template.json").read_text(encoding="utf-8"))
    filled = _subst(template, {
        "PYTHON": python_exe,
        "OPERATOR_ROOT": str(OPERATOR_ROOT),
        "DATA_DIR": data_dir,
    })
    if "mcpServers" in filled:
        entry = filled["mcpServers"]["jianying-operator"]
        transport = entry.get("type")
    elif "mcp-manager" in filled:
        entry = filled["mcp-manager"]["servers"]["jianying-operator"]
        transport = entry.get("transport")
    else:
        entry = filled
        transport = entry.get("transport") or entry.get("type")
    if transport != "stdio":
        raise AssertionError(f"模板 transport 必须为 stdio，实际 {transport!r}")
    return {
        "host": HOST_NAME,
        "command": entry["command"],
        "args": list(entry["args"]),
        "env": dict(entry.get("env") or {}),
        "cwd": entry.get("cwd") or str(OPERATOR_ROOT),
    }


class StdioClient:
    def __init__(self, spec: Dict[str, Any]):
        env = dict(os.environ)
        env.update({str(k): str(v) for k, v in spec["env"].items()})
        self.proc = subprocess.Popen(
            [spec["command"], *spec["args"]],
            cwd=spec["cwd"], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def send(self, msg: Dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def recv(self) -> Dict[str, Any]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            assert self.proc.stderr is not None
            err = self.proc.stderr.read().decode("utf-8", errors="replace")
            raise AssertionError(f"MCP stdio 进程提前退出; stderr={err[-1500:]}")
        return json.loads(line.decode("utf-8"))

    def call_tool(self, req_id: int, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        self.send({"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
        return self.recv()["result"]

    def close(self) -> None:
        try:
            self.send({"jsonrpc": "2.0", "method": "exit"})
        except Exception:
            pass
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def _payload(result: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(result["content"][0]["text"])


def run_smoke(python_exe: str = sys.executable) -> Dict[str, Any]:
    work_root = Path(tempfile.mkdtemp(prefix="jyop_contract_"))
    data_dir = work_root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    report: Dict[str, Any] = {"ok": False, "host": HOST_NAME}
    client = None
    try:
        spec = load_host_spec(data_dir=str(data_dir), python_exe=python_exe)
        client = StdioClient(spec)
        client.send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": f"contract-smoke-{HOST_NAME}", "version": "1.0"},
        }})
        init = client.recv()
        server_info = init["result"]["serverInfo"]
        assert server_info["name"] == "jianying-operator", server_info
        client.send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        client.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = client.recv()["result"]["tools"]
        tool_names = [t["name"] for t in tools]
        schema_sha = hashlib.sha256(json.dumps(tools, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

        caps_res = client.call_tool(3, "jy_get_capabilities", {})
        assert not caps_res.get("isError"), caps_res
        caps = _payload(caps_res)
        jy = caps["environment"].get("jianying") or {}
        if jy.get("error"):
            raise AssertionError(f"未检测到可用的剪映专业版：{jy['error']}（请安装剪映 12.1.x 或设置 JY_JIANYING_EXE）")
        assert jy.get("supported") is True, jy

        created_res = client.call_tool(4, "jy_project_create", {"name": f"契约空跑-{HOST_NAME}"})
        assert not created_res.get("isError"), created_res
        created = _payload(created_res)
        pid = created["project_id"]

        got_res = client.call_tool(5, "jy_project_get", {"project_id": pid})
        assert not got_res.get("isError"), got_res
        got = _payload(got_res)
        assert got["project"]["name"] == f"契约空跑-{HOST_NAME}"
        assert isinstance(got_res.get("structuredContent"), dict)

        gate_res = client.call_tool(6, "jy_project_set_mode", {
            "project_id": pid, "mode": "fast", "enabled_by_user": False,
        })
        assert gate_res.get("isError") is True, gate_res
        gate = _payload(gate_res)
        assert gate["code"] == "PRECONDITION_FAILED", gate

        env = caps.get("environment") or {}
        workflow = caps.get("workflow") or {}
        report.update({
            "ok": True,
            "server_info": server_info,
            "tool_count": len(tools),
            "tool_names_sha256": hashlib.sha256(json.dumps(tool_names, ensure_ascii=False).encode("utf-8")).hexdigest(),
            "schema_sha256": schema_sha,
            "capabilities": {
                "jianying_version": jy.get("version"),
                "jianying_supported": jy.get("supported"),
                "jianying_baseline_verified": jy.get("baseline_verified"),
                "draft_root": env.get("draft_root"),
                "catalog": env.get("catalog"),
                "confirmation_points": workflow.get("confirmation_points"),
                "fast_mode_redlines": workflow.get("fast_mode_redlines"),
            },
            "project_roundtrip": {"project_id": pid, "revision": got.get("revision"), "name": got["project"]["name"]},
            "fast_mode_gate": {"isError": True, "code": gate["code"], "status": gate.get("status")},
        })
        return report
    except Exception as exc:  # noqa: BLE001
        report["error"] = f"{type(exc).__name__}: {exc}"
        return report
    finally:
        if client is not None:
            client.close()
        try:
            rpc.shutdown(data_dir)
        except Exception:
            pass
        time.sleep(0.3)
        shutil.rmtree(work_root, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable)
    args = ap.parse_args()
    report = run_smoke(args.python)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())