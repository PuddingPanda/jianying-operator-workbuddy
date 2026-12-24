# -*- coding: utf-8 -*-
"""Append-only operation ledger backed by SQLite."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import now_iso


class OperationLedger:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "operations.sqlite3"
        self._init()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.path), timeout=15)
        con.row_factory = sqlite3.Row
        return con

    def _init(self) -> None:
        with closing(self._connect()) as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS operations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    client TEXT,
                    tool TEXT NOT NULL,
                    project_id TEXT,
                    args_hash TEXT,
                    args_json TEXT,
                    status TEXT,
                    error_code TEXT,
                    summary_json TEXT,
                    duration_ms INTEGER
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_operations_project ON operations(project_id, id)")
            con.commit()

    @staticmethod
    def _safe_json(value: Any, limit: int = 12000) -> str:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            text = str(value)
        return text[:limit]

    def log(
        self,
        *,
        client: str,
        tool: str,
        project_id: Optional[str],
        args: Any,
        status: str,
        error_code: Optional[str],
        summary: Any,
        duration_ms: int,
    ) -> int:
        args_text = self._safe_json(args)
        args_hash = hashlib.sha256(args_text.encode("utf-8")).hexdigest()[:16]
        with closing(self._connect()) as con:
            cur = con.execute(
                """
                INSERT INTO operations(ts, client, tool, project_id, args_hash, args_json, status, error_code, summary_json, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (now_iso(), client or "unknown", tool, project_id, args_hash, args_text, status, error_code, self._safe_json(summary), int(duration_ms)),
            )
            con.commit()
            return int(cur.lastrowid)

    def query(self, project_id: Optional[str] = None, limit: int = 50, tool: Optional[str] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit or 50), 500))
        sql = "SELECT id, ts, client, tool, project_id, args_hash, status, error_code, duration_ms, summary_json FROM operations"
        where: List[str] = []
        params: List[Any] = []
        if project_id:
            where.append("project_id = ?")
            params.append(project_id)
        if tool:
            where.append("tool = ?")
            params.append(tool)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows: List[Dict[str, Any]] = []
        with closing(self._connect()) as con:
            for r in con.execute(sql, params):
                d = dict(r)
                try:
                    d["summary"] = json.loads(d.pop("summary_json") or "null")
                except Exception:  # noqa: BLE001
                    d["summary"] = d.pop("summary_json", None)
                rows.append(d)
        return rows