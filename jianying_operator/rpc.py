# -*- coding: utf-8 -*-
"""HTTP RPC client used by stdio MCP proxies and the CLI."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from .constants import APP_NAME, PACKAGE_ROOT, VERSION, default_data_dir
from .models import OperatorError


# 环境可能设置 HTTP_PROXY/HTTPS_PROXY 且 NO_PROXY 未覆盖 127.0.0.1；
# 本地守护进程流量必须明确绕过代理，避免被系统代理拦截成 HTTP 502。
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _runtime_paths(data_dir: Path) -> tuple:
    data_dir = Path(data_dir).expanduser().resolve()
    return data_dir, data_dir / "runtime" / "daemon.json"


def health(data_dir: Optional[Path] = None, timeout: float = 0.8) -> Optional[Dict[str, Any]]:
    data_dir = Path(data_dir or default_data_dir()).expanduser().resolve()
    _, info_path = _runtime_paths(data_dir)
    if not info_path.is_file():
        return None
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        port = int(info["port"])
        url = f"http://127.0.0.1:{port}/health"
        with _LOCAL_OPENER.open(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if payload.get("ok") and payload.get("service") == APP_NAME:
            return payload
    except Exception:  # noqa: BLE001
        return None
    return None


def _read_info(data_dir: Path) -> Optional[Dict[str, Any]]:
    _, info_path = _runtime_paths(data_dir)
    try:
        return json.loads(info_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _background_python() -> str:
    """Prefer pythonw.exe on Windows so daemon/stdio helpers never open a console window."""
    exe = Path(sys.executable)
    if os.name == "nt":
        pyw = exe.with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return str(exe)


def spawn_daemon(data_dir: Path) -> subprocess.Popen:
    data_dir = Path(data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PACKAGE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["JY_OPERATOR_DATA_DIR"] = str(data_dir)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    cmd = [_background_python(), "-m", "jianying_operator.daemon", "--data-dir", str(data_dir)]
    kwargs: Dict[str, Any] = dict(
        cwd=str(PACKAGE_ROOT), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
    )
    if os.name == "nt":
        # DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP + 无控制台：代理退出后守护进程继续存活，
        # 且不会弹出黑色 python.exe 控制台窗口（空闲超时由 daemon 自行退出）。
        kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def ensure_daemon(data_dir: Optional[Path] = None, timeout: float = 25.0, client: str = "client") -> Dict[str, Any]:
    data_dir = Path(data_dir or default_data_dir()).expanduser().resolve()
    h = health(data_dir)
    if h:
        info = _read_info(data_dir) or {}
        return {"port": int(info.get("port") or 0), "pid": h.get("pid"), "health": h}
    proc = spawn_daemon(data_dir)
    deadline = time.time() + timeout
    last_log_tail = ""
    while time.time() < deadline:
        h = health(data_dir)
        if h:
            info = _read_info(data_dir) or {}
            return {"port": int(info.get("port") or 0), "pid": h.get("pid"), "health": h}
        rc = proc.poll()
        if rc is not None:
            if rc != 0:
                log_path = data_dir / "logs" / "daemon.log"
                try:
                    last_log_tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-8:])
                except Exception:  # noqa: BLE001
                    last_log_tail = ""
                raise OperatorError("DAEMON_UNAVAILABLE", f"守护进程启动失败（exit={rc}）。{last_log_tail}")
            # rc == 0 可能是单例互斥锁被另一个正在启动的守护进程持有；继续等 health。
        time.sleep(0.25)
    raise OperatorError("DAEMON_UNAVAILABLE", f"等待守护进程就绪超时（{timeout}s）。{last_log_tail}")


def call(method: str, params: Optional[Dict[str, Any]] = None, *, data_dir: Optional[Path] = None, client: str = "client", timeout: float = 360.0) -> Dict[str, Any]:
    data_dir = Path(data_dir or default_data_dir()).expanduser().resolve()
    ready = ensure_daemon(data_dir, client=client)
    port = int(ready["port"])
    body = json.dumps({"method": method, "params": params or {}, "client": client}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/rpc", data=body, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
    try:
        with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise OperatorError("DAEMON_HTTP_ERROR", f"守护进程返回 HTTP {exc.code}: {raw[:400]}") from exc
    except urllib.error.URLError as exc:
        raise OperatorError("DAEMON_UNAVAILABLE", f"无法连接守护进程：{exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise OperatorError("DAEMON_UNAVAILABLE", f"RPC 调用异常：{type(exc).__name__}: {exc}") from exc
    if payload.get("ok"):
        return payload.get("result") or {}
    err = payload.get("error") or {}
    raise OperatorError(
        str(err.get("code") or "RPC_ERROR"), str(err.get("message") or "RPC error"),
        details=err.get("details"), status=str(err.get("status") or "failed"),
    )


def call_tool(name: str, arguments: Optional[Dict[str, Any]] = None, *, data_dir: Optional[Path] = None, client: str = "client", timeout: float = 360.0) -> Dict[str, Any]:
    return call("tools/call", {"name": name, "arguments": arguments or {}}, data_dir=data_dir, client=client, timeout=timeout)


def list_tools_rpc(data_dir: Optional[Path] = None, client: str = "client") -> Dict[str, Any]:
    return call("tools/list", {}, data_dir=data_dir, client=client, timeout=60.0)


def shutdown(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    data_dir = Path(data_dir or default_data_dir()).expanduser().resolve()
    if not health(data_dir):
        return {"status": "not_running"}
    try:
        return call("shutdown", {}, data_dir=data_dir, client="cli", timeout=10.0)
    except OperatorError:
        return {"status": "shutdown_requested"}