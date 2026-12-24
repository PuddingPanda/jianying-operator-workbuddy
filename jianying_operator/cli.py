# -*- coding: utf-8 -*-
"""Command-line helper for testing / scripting Jianying Operator."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from . import rpc
from .constants import default_data_dir
from .models import OperatorError
from .tools import TOOLS


def _out(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n")


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="jianying-operator", description="Jianying Operator CLI")
    parser.add_argument("--data-dir", default=str(default_data_dir()))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_call = sub.add_parser("call", help="call a jy_* tool through the daemon")
    p_call.add_argument("tool")
    p_call.add_argument("args", nargs="?", default="{}", help="JSON object arguments")
    p_call.add_argument("--client", default="cli")
    p_call.add_argument("--timeout", type=float, default=360.0)

    p_rpc = sub.add_parser("rpc", help="raw RPC method")
    p_rpc.add_argument("method")
    p_rpc.add_argument("params", nargs="?", default="{}")
    p_rpc.add_argument("--client", default="cli")

    sub.add_parser("tools", help="list tools")
    sub.add_parser("health", help="check daemon health")
    sub.add_parser("shutdown", help="shutdown daemon")
    p_daemon = sub.add_parser("daemon", help="run daemon in foreground (normally auto-spawned)")
    p_daemon.add_argument("--data-dir-foreground", default=None)

    ns = parser.parse_args(argv)
    data_dir = Path(ns.data_dir).expanduser().resolve()
    try:
        if ns.cmd == "call":
            args = json.loads(ns.args)
            _out(rpc.call_tool(ns.tool, args, data_dir=data_dir, client=ns.client, timeout=ns.timeout))
        elif ns.cmd == "rpc":
            params = json.loads(ns.params)
            _out(rpc.call(ns.method, params, data_dir=data_dir, client=ns.client))
        elif ns.cmd == "tools":
            _out({"count": len(TOOLS), "tools": [t["name"] for t in TOOLS]})
        elif ns.cmd == "health":
            _out({"health": rpc.health(data_dir), "data_dir": str(data_dir)})
        elif ns.cmd == "shutdown":
            _out(rpc.shutdown(data_dir))
        elif ns.cmd == "daemon":
            from .daemon import run_daemon
            return run_daemon(Path(ns.data_dir_foreground or data_dir))
        return 0
    except OperatorError as exc:
        _out({"ok": False, "error": exc.to_dict()})
        return 1
    except Exception as exc:  # noqa: BLE001
        _out({"ok": False, "error": {"code": "CLI_ERROR", "message": f"{type(exc).__name__}: {exc}"}})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())