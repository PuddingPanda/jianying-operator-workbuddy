# -*- coding: utf-8 -*-
"""Single-instance local HTTP RPC daemon for Jianying Operator.

Only one daemon per Windows user session may own JianyingPro. All MCP stdio
proxies connect here and every tool call is serialized by one lock.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from .constants import APP_NAME, VERSION, default_data_dir
from .models import OperatorError, now_iso
from .service import OperatorService
from .tools import TOOLS

_MUTEX_HANDLE = None


def _acquire_single_instance(data_dir: Path) -> bool:
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    import ctypes
    import hashlib
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    # 每个 data_dir 各自单例：默认安装只有一个 data_dir（用户目录），
    # 因此仍保证本机只有一个剪映操作守护进程；测试/隔离环境可用不同 data_dir。
    digest = hashlib.sha1(str(Path(data_dir).resolve()).lower().encode("utf-8")).hexdigest()[:12]
    name = f"Local\\JianyingOperatorDaemonMutex_v1_{digest}"
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return False
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    _MUTEX_HANDLE = handle
    return True


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class OperatorHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, service: OperatorService, runtime_info: Dict[str, Any]):
        super().__init__(addr, handler)
        self.service = service
        self.runtime_info = runtime_info
        self.serial_lock = threading.RLock()
        self.shutting_down = threading.Event()
        self.started_at = time.time()
        self.last_activity = self.started_at


class Handler(BaseHTTPRequestHandler):
    server_version = "JianyingOperator/" + VERSION

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # 避免向 stdio/日志泄露请求参数
        logging.getLogger("jianying_operator.http").debug("%s", fmt % args)

    def _send(self, code: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        srv: OperatorHTTPServer = self.server  # type: ignore[assignment]
        srv.last_activity = time.time()
        if self.path.split("?")[0] == "/health":
            self._send(200, {
                "ok": True, "service": APP_NAME, "version": VERSION, "pid": os.getpid(),
                "started_at": srv.runtime_info.get("started_at"),
                "last_activity": srv.last_activity,
            })
            return
        self._send(404, {"ok": False, "error": {"code": "NOT_FOUND", "message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] != "/rpc":
            self._send(404, {"ok": False, "error": {"code": "NOT_FOUND", "message": "not found"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 32 * 1024 * 1024:
                self._send(400, {"ok": False, "error": {"code": "INVALID_REQUEST", "message": "invalid body length"}})
                return
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            method = body.get("method")
            params = body.get("params") or {}
            client = str(body.get("client") or "unknown")[:80]
        except Exception as exc:  # noqa: BLE001
            self._send(400, {"ok": False, "error": {"code": "INVALID_REQUEST", "message": f"bad JSON: {exc}"}})
            return

        srv: OperatorHTTPServer = self.server  # type: ignore[assignment]
        srv.last_activity = time.time()
        if method == "shutdown":
            self._send(200, {"ok": True, "result": {"status": "shutting_down", "pid": os.getpid()}})
            srv.shutting_down.set()
            threading.Thread(target=srv.shutdown, daemon=True).start()
            return

        try:
            with srv.serial_lock:
                if method == "ping":
                    result: Dict[str, Any] = {"status": "ok", "service": APP_NAME, "version": VERSION, "pid": os.getpid()}
                elif method == "tools/list":
                    result = {"status": "ok", "tools": TOOLS}
                elif method == "tools/call":
                    if not isinstance(params, dict) or not params.get("name"):
                        raise OperatorError("INVALID_REQUEST", "tools/call 需要 params.name")
                    result = srv.service.call_tool(str(params["name"]), params.get("arguments") or {}, client=client)
                else:
                    raise OperatorError("UNKNOWN_METHOD", f"未知方法：{method}")
            self._send(200, {"ok": True, "result": result})
        except OperatorError as exc:
            self._send(200, {"ok": False, "error": exc.to_dict()})
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("jianying_operator.daemon").exception("RPC handler crashed")
            self._send(200, {"ok": False, "error": {"status": "failed", "code": "INTERNAL_ERROR", "message": f"{type(exc).__name__}: {exc}", "details": None}})


def run_daemon(data_dir: Path) -> int:
    data_dir = Path(data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir = data_dir / "runtime"
    log_dir = data_dir / "logs"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    info_path = runtime_dir / "daemon.json"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_dir / "daemon.log", encoding="utf-8")],
    )
    logger = logging.getLogger("jianying_operator.daemon")

    if not _acquire_single_instance(data_dir):
        logger.info("another daemon instance already owns the mutex; exiting")
        return 0
    # 已持有单例互斥锁，清理上一次异常退出的旧 runtime 文件
    try:
        if info_path.exists():
            info_path.unlink()
    except OSError:
        pass

    service = OperatorService(data_dir)
    runtime_info = {
        "service": APP_NAME,
        "version": VERSION,
        "pid": os.getpid(),
        "started_at": now_iso(),
        "data_dir": str(data_dir),
        "port": 0,
        "host": "127.0.0.1",
    }
    httpd = OperatorHTTPServer(("127.0.0.1", 0), Handler, service, runtime_info)
    port = httpd.server_address[1]
    runtime_info["port"] = int(port)
    httpd.runtime_info = runtime_info
    _atomic_write_json(info_path, runtime_info)
    logger.info("daemon started pid=%s port=%s data_dir=%s", os.getpid(), port, data_dir)

    stop_signal = {"flag": False}

    def _handle_sig(_signum, _frame):
        stop_signal["flag"] = True
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _handle_sig)
        signal.signal(signal.SIGINT, _handle_sig)
    except Exception:  # noqa: BLE001
        pass

    # 空闲自动退出：避免 MCP 宿主退出后留下永不结束的 python 进程。
    try:
        idle_timeout_s = float(os.environ.get("JY_DAEMON_IDLE_TIMEOUT_S", "1800"))
    except ValueError:
        idle_timeout_s = 1800.0
    if idle_timeout_s > 0:
        def _idle_watch() -> None:
            while not httpd.shutting_down.wait(min(5.0, max(0.2, idle_timeout_s / 4.0))):
                if time.time() - httpd.last_activity >= idle_timeout_s:
                    logger.info("daemon idle for %.1fs; shutting down", idle_timeout_s)
                    httpd.shutting_down.set()
                    threading.Thread(target=httpd.shutdown, daemon=True).start()
                    return

        threading.Thread(target=_idle_watch, name="jyop-idle-watch", daemon=True).start()

    try:
        httpd.serve_forever(poll_interval=0.25)
    finally:
        try:
            httpd.server_close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if info_path.is_file():
                cur = json.loads(info_path.read_text(encoding="utf-8"))
                if cur.get("pid") == os.getpid():
                    info_path.unlink()
        except Exception:  # noqa: BLE001
            pass
        logger.info("daemon stopped pid=%s", os.getpid())
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Jianying Operator daemon")
    parser.add_argument("--data-dir", default=str(default_data_dir()))
    ns = parser.parse_args(argv)
    return run_daemon(Path(ns.data_dir))


if __name__ == "__main__":
    raise SystemExit(main())