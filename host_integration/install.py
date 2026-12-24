# -*- coding: utf-8 -*-
"""Safe installer/renderer for the host integration files.

Default is dry-run. Use --apply to write. For WorkBuddy, merges only
mcpServers["jianying-operator"] into ~/.workbuddy/mcp.json, preserves all
other entries and never prints configuration values.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jianying_operator.constants import default_data_dir  # noqa: E402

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


def _host_python() -> str:
    """Use pythonw.exe on Windows so the MCP stdio proxy has no visible console window."""
    if os.name == "nt":
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return sys.executable


def render_template() -> Dict[str, Any]:
    template = json.loads((HERE / "mcp.template.json").read_text(encoding="utf-8"))
    return _subst(template, {
        "PYTHON": _host_python(),
        "OPERATOR_ROOT": str(ROOT),
        "DATA_DIR": str(default_data_dir()),
    })


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-jyop")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _backup(path: Path) -> str | None:
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = path.with_name(f"{path.name}.bak-jianying-operator-{stamp}")
    shutil.copy2(path, bak)
    return str(bak)


def install_skill(target_dir: Path, *, apply: bool) -> Dict[str, Any]:
    src = HERE / "skill" / "jianying-operator" / "SKILL.md"
    dst = target_dir / "jianying-operator" / "SKILL.md"
    res: Dict[str, Any] = {"action": "plan", "target": str(dst), "ok": True}
    content = src.read_text(encoding="utf-8")
    if dst.exists() and dst.read_text(encoding="utf-8") == content:
        res["action"] = "unchanged"
        return res
    if apply:
        bak = _backup(dst)
        _write_atomic(dst, content)
        res.update({"action": "installed", "backup": bak, "verified": dst.read_text(encoding="utf-8") == content})
    return res


def install_workbuddy(rendered: Dict[str, Any], *, apply: bool, config_path: Path, skills_dir: Path) -> Dict[str, Any]:
    entry = rendered["mcpServers"]["jianying-operator"]
    result: Dict[str, Any] = {"mcp": {"action": "plan", "config_path": str(config_path)}, "skill": install_skill(skills_dir, apply=apply)}
    existing: Dict[str, Any] = {}
    if config_path.exists():
        try:
            existing = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            result["mcp"].update({"ok": False, "error": f"原配置不是有效 JSON，拒绝覆盖：{type(exc).__name__}"})
            return result
        if not isinstance(existing, dict):
            result["mcp"].update({"ok": False, "error": "原配置顶层不是对象，拒绝覆盖"})
            return result
    servers = existing.get("mcpServers")
    if servers is not None and not isinstance(servers, dict):
        result["mcp"].update({"ok": False, "error": "原配置 mcpServers 不是对象，拒绝覆盖"})
        return result
    servers = dict(servers or {})
    before = sorted(servers.keys())
    servers["jianying-operator"] = entry
    updated = dict(existing)
    updated["mcpServers"] = servers
    result["mcp"].update({
        "ok": True,
        "existing_servers_preserved": [n for n in before if n != "jianying-operator"],
        "entry_summary": {
            "type": entry.get("type"),
            "command_exists": Path(entry["command"]).is_file(),
            "env_keys": sorted((entry.get("env") or {}).keys()),
        },
    })
    if apply:
        bak = _backup(config_path)
        _write_atomic(config_path, json.dumps(updated, ensure_ascii=False, indent=2) + "\n")
        reread = json.loads(config_path.read_text(encoding="utf-8"))
        result["mcp"].update({
            "action": "installed",
            "backup": bak,
            "verified": reread["mcpServers"]["jianying-operator"] == entry
            and all(n in reread["mcpServers"] for n in before if n != "jianying-operator"),
        })
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--workbuddy-mcp", default=str(Path.home() / ".workbuddy" / "mcp.json"))
    ap.add_argument("--workbuddy-skills", default=str(Path.home() / ".workbuddy" / "skills"))
    ap.add_argument("--dsh-skills", default=str(Path.home() / ".dsh" / "skills"))
    args = ap.parse_args()
    rendered = render_template()
    report: Dict[str, Any] = {"apply": bool(args.apply), "host": HOST_NAME}

    if HOST_NAME == "workbuddy":
        report.update(install_workbuddy(
            rendered, apply=args.apply,
            config_path=Path(args.workbuddy_mcp).expanduser(),
            skills_dir=Path(args.workbuddy_skills).expanduser(),
        ))
    elif HOST_NAME == "dsh":
        report["skill"] = install_skill(Path(args.dsh_skills).expanduser(), apply=args.apply)
        report["mcp"] = {
            "action": "template_only",
            "note": "将 rendered['mcp-manager']['servers']['jianying-operator'] 合并到 DSH 的 mcp-manager settings，或按 cordis.patch.template.yml 校准现有 client 段；本脚本不直接改 DSH profile。",
            "rendered": rendered,
        }
        if args.apply:
            out = HERE / "mcp.rendered.json"
            _write_atomic(out, json.dumps(rendered, ensure_ascii=False, indent=2) + "\n")
            report["mcp"]["rendered_file"] = str(out)
    else:
        report["mcp"] = {
            "action": "template_only",
            "note": "豆包工作无公开可写本地配置。新建自定义 MCP 连接器，选择 stdio，将 rendered['mcpServers']['jianying-operator'] 的 command/args/env 填入客户端。",
            "rendered": rendered,
        }
        report["skill"] = {
            "action": "template_only",
            "source": str(HERE / "skill" / "jianying-operator" / "SKILL.md"),
            "note": "在豆包工作中导入为任务 Skill；若客户端只支持文本粘贴，粘贴 SKILL.md 正文。",
        }
        if args.apply:
            out = HERE / "mcp.rendered.json"
            _write_atomic(out, json.dumps(rendered, ensure_ascii=False, indent=2) + "\n")
            report["mcp"]["rendered_file"] = str(out)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())