# -*- coding: utf-8 -*-
"""Minimal stdio MCP proxy for Jianying Operator.

The proxy is stateless and portable across MCP hosts (WorkBuddy, Doubao Work,
DSH, etc.). It never touches JianyingPro directly: every tool call is forwarded
to the single-instance local daemon.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional

from .constants import APP_NAME, VERSION, default_data_dir
from .models import OperatorError
from . import rpc
from .tools import TOOLS, TOOL_BY_NAME


def _read_message(stream: BinaryIO) -> Optional[bytes]:
    while True:
        line = stream.readline()
        if not line:
            return None
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            try:
                length = int(stripped.split(b":", 1)[1].strip())
            except ValueError:
                return stripped
            # consume remaining headers until blank line
            while True:
                h = stream.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break
            return stream.read(length)
        return stripped


def _write_message(stream: BinaryIO, payload: Dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8") + b"\n"
    stream.write(raw)
    stream.flush()


def _response(req_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _frame_image_blocks(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Attach representative frames as MCP image content so the host model can actually see them."""
    asset = result.get("asset") if isinstance(result, dict) else None
    technical = (asset or {}).get("technical") or {}
    frames = technical.get("frames") or []
    blocks: List[Dict[str, Any]] = []
    for item in frames[:16]:
        raw_path = item.get("frame_path") if isinstance(item, dict) else None
        if not raw_path:
            continue
        p = Path(str(raw_path))
        try:
            if not p.is_file() or p.stat().st_size > 8_000_000:
                continue
            data = p.read_bytes()
        except OSError:
            continue
        suffix = p.suffix.lower()
        mime = {".png": "image/png", ".webp": "image/webp", ".bmp": "image/bmp"}.get(suffix, "image/jpeg")
        blocks.append({
            "type": "image",
            "data": base64.b64encode(data).decode("ascii"),
            "mimeType": mime,
        })
    return blocks


class McpProxy:
    def __init__(self, data_dir: Path, client: str):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.client = client or "unknown"

    def handle(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not isinstance(msg, dict):
            return _error(None, -32600, "Invalid Request")
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        is_notification = "id" not in msg

        if method == "initialize":
            proto = params.get("protocolVersion") if isinstance(params, dict) else None
            result = {
                "protocolVersion": proto or "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": APP_NAME, "version": VERSION},
                "instructions": "Jianying Operator 本地剪映内核。先用 jy_get_capabilities 探测；按项目模型 project.json 工作，遵循标准确认流程，不调用剪映智能助手。",
            }
            return None if is_notification else _response(req_id, result)
        if method in ("notifications/initialized", "initialized"):
            return None
        if method == "ping":
            return None if is_notification else _response(req_id, {})
        if method == "tools/list":
            return None if is_notification else _response(req_id, {"tools": TOOLS})
        if method == "prompts/list":
            return None if is_notification else _response(req_id, {"prompts": []})
        if method == "resources/list":
            return None if is_notification else _response(req_id, {"resources": []})
        if method == "tools/call":
            if not isinstance(params, dict) or not params.get("name"):
                return _error(req_id, -32602, "Invalid params: name required")
            name = str(params["name"])
            arguments = params.get("arguments") or {}
            if name not in TOOL_BY_NAME:
                err = OperatorError("UNKNOWN_TOOL", f"未知工具：{name}")
                return _response(req_id, {"content": [{"type": "text", "text": json.dumps(err.to_dict(), ensure_ascii=False)}], "isError": True})
            try:
                result = rpc.call_tool(name, arguments, data_dir=self.data_dir, client=self.client)
                text = json.dumps(result, ensure_ascii=False, default=str)
                content: List[Dict[str, Any]] = [{"type": "text", "text": text}]
                if name == "jy_asset_prepare_analysis":
                    # 逐个素材分析的关键：让宿主多模态模型直接收到代表帧图像，而不是只拿到文件路径。
                    content.extend(_frame_image_blocks(result))
                # structuredContent 供支持结构化输出的宿主使用；text 供通用宿主读取。
                return _response(req_id, {"content": content, "structuredContent": result, "isError": False})
            except OperatorError as exc:
                payload = exc.to_dict()
                return _response(req_id, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, default=str)}], "isError": True})
            except Exception as exc:  # noqa: BLE001
                payload = OperatorError("INTERNAL_ERROR", f"{type(exc).__name__}: {exc}").to_dict()
                return _response(req_id, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": True})
        if method == "shutdown":
            return None if is_notification else _response(req_id, {})
        if method == "exit":
            return None
        if is_notification:
            return None
        return _error(req_id, -32601, f"Method not found: {method}")

    def run(self, stdin: BinaryIO, stdout: BinaryIO) -> int:
        while True:
            raw = _read_message(stdin)
            if raw is None:
                break
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                _write_message(stdout, _error(None, -32700, f"Parse error: {exc}"))
                continue
            if isinstance(msg, list):
                # JSON-RPC batch not used by MCP, but handle defensively
                responses = []
                for item in msg:
                    try:
                        out = self.handle(item)
                    except Exception as exc:  # noqa: BLE001
                        out = _error(item.get("id") if isinstance(item, dict) else None, -32603, str(exc))
                    if out is not None:
                        responses.append(out)
                if responses:
                    _write_message(stdout, responses)  # type: ignore[arg-type]
            else:
                try:
                    out = self.handle(msg)
                except Exception as exc:  # noqa: BLE001
                    out = _error(msg.get("id") if isinstance(msg, dict) else None, -32603, f"{type(exc).__name__}: {exc}")
                if out is not None:
                    _write_message(stdout, out)
                if isinstance(msg, dict) and msg.get("method") == "exit":
                    break
        return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Jianying Operator stdio MCP proxy")
    parser.add_argument("--data-dir", default=os.environ.get("JY_OPERATOR_DATA_DIR") or str(default_data_dir()))
    parser.add_argument("--client", default=os.environ.get("JY_OPERATOR_CLIENT") or "mcp-stdio")
    ns = parser.parse_args(argv)
    proxy = McpProxy(Path(ns.data_dir), ns.client)
    return proxy.run(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())