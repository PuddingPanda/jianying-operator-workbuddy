# -*- coding: utf-8 -*-
"""Durable, revisioned project.json storage."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .constants import PROJECT_ID_PREFIX
from .models import OperatorError, clone_project, now_iso, validate_project

_ID_RE = re.compile(r"^prj_[A-Za-z0-9_]{6,80}$")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def deep_diff(a: Any, b: Any, path: str = "") -> List[Dict[str, Any]]:
    """Return a bounded, path-oriented diff between two project snapshots."""
    out: List[Dict[str, Any]] = []

    def walk(x: Any, y: Any, p: str) -> None:
        if len(out) >= 300:
            return
        if type(x) is not type(y):
            out.append({"path": p or "$", "before": x, "after": y})
            return
        if isinstance(x, dict):
            for k in sorted(set(x) | set(y)):
                np = f"{p}.{k}" if p else k
                if k not in x:
                    out.append({"path": np, "before": None, "after": y[k]})
                elif k not in y:
                    out.append({"path": np, "before": x[k], "after": None})
                else:
                    walk(x[k], y[k], np)
            return
        if isinstance(x, list):
            for i in range(max(len(x), len(y))):
                np = f"{p}[{i}]"
                if i >= len(x):
                    out.append({"path": np, "before": None, "after": y[i]})
                elif i >= len(y):
                    out.append({"path": np, "before": x[i], "after": None})
                else:
                    walk(x[i], y[i], np)
            return
        if x != y:
            out.append({"path": p or "$", "before": x, "after": y})

    walk(a, b, path)
    return out


class ProjectStore:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.projects_dir = self.data_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)

    def _dir(self, project_id: str) -> Path:
        if not _ID_RE.match(project_id or "") or not project_id.startswith(PROJECT_ID_PREFIX):
            raise OperatorError("INVALID_ARGUMENT", f"project_id 非法：{project_id!r}")
        return self.projects_dir / project_id

    def project_path(self, project_id: str) -> Path:
        return self._dir(project_id) / "project.json"

    def revisions_dir(self, project_id: str) -> Path:
        return self._dir(project_id) / "revisions"

    def exists(self, project_id: str) -> bool:
        try:
            return self.project_path(project_id).is_file()
        except OperatorError:
            return False

    def new_project_id(self) -> str:
        from .models import new_id

        for _ in range(20):
            pid = new_id("prj")
            if not self.exists(pid):
                return pid
        raise OperatorError("INTERNAL_ERROR", "无法生成唯一 project_id")

    def _revision_path(self, project_id: str, revision: int) -> Path:
        return self.revisions_dir(project_id) / f"rev_{int(revision):04d}.json"

    def save_initial(self, project: Dict[str, Any], catalog: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        pid = project["project_id"]
        if self.exists(pid):
            raise OperatorError("CONFLICT", f"项目 {pid} 已存在")
        errors = validate_project(project, catalog)
        if errors:
            raise OperatorError("VALIDATION_FAILED", "project.json 校验失败", details=errors)
        _atomic_write_json(self.project_path(pid), project)
        _atomic_write_json(self._revision_path(pid, project["revision"]), project)
        return project

    def load(self, project_id: str) -> Dict[str, Any]:
        path = self.project_path(project_id)
        if not path.is_file():
            raise OperatorError("NOT_FOUND", f"找不到项目 {project_id}")
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:  # noqa: BLE001
            raise OperatorError("CORRUPT_PROJECT", f"读取 project.json 失败：{exc}") from exc
        return data

    def load_revision(self, project_id: str, revision: int) -> Dict[str, Any]:
        path = self._revision_path(project_id, revision)
        if not path.is_file():
            raise OperatorError("NOT_FOUND", f"项目 {project_id} 没有 revision {revision}")
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def commit(self, project: Dict[str, Any], reason: str, tool: str, summary: str = "", catalog: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        pid = project["project_id"]
        current = self.load(pid)
        new_rev = int(current.get("revision", 0)) + 1
        project["revision"] = new_rev
        project["updated_at"] = now_iso()
        log = list(current.get("revision_log") or [])
        log.append({"revision": new_rev, "at": project["updated_at"], "reason": reason, "tool": tool, "summary": summary})
        project["revision_log"] = log[-200:]
        errors = validate_project(project, catalog)
        if errors:
            raise OperatorError("VALIDATION_FAILED", "project.json 校验失败，未落盘", details=errors)
        _atomic_write_json(self.revisions_dir(pid) / f"rev_{new_rev:04d}.json", project)
        _atomic_write_json(self.project_path(pid), project)
        return project

    def list_projects(self) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for d in sorted(self.projects_dir.iterdir()) if self.projects_dir.is_dir() else []:
            if not d.is_dir() or not (d / "project.json").is_file():
                continue
            try:
                p = self.load(d.name)
            except Exception:  # noqa: BLE001
                continue
            result.append({
                "project_id": p.get("project_id"),
                "name": p.get("name"),
                "revision": p.get("revision"),
                "status": p.get("status"),
                "mode": p.get("mode"),
                "updated_at": p.get("updated_at"),
                "tracks": len(p.get("tracks") or []),
                "draft_name": (p.get("draft") or {}).get("name"),
            })
        result.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
        return result

    def diff_revisions(self, project_id: str, from_revision: int, to_revision: int) -> Dict[str, Any]:
        a = self.load_revision(project_id, from_revision)
        b = self.load_revision(project_id, to_revision)
        changes = deep_diff(a, b)
        return {
            "project_id": project_id,
            "from_revision": from_revision,
            "to_revision": to_revision,
            "changed": len(changes) > 0,
            "change_count": len(changes),
            "changes": changes,
        }

    def rollback(self, project_id: str, to_revision: int, catalog: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        current = self.load(project_id)
        if int(current.get("revision", 0)) == int(to_revision):
            raise OperatorError("INVALID_ARGUMENT", "目标 revision 就是当前版本，无需回滚")
        target = self.load_revision(project_id, to_revision)
        rolled = clone_project(target)
        rolled["revision_log"] = current.get("revision_log") or []
        # 回滚后草稿/导出缓存状态需要重新验证，避免误以为旧产物仍有效。
        if rolled.get("draft"):
            rolled["draft"]["stale"] = True
        rolled["exports"] = []
        return self.commit(rolled, reason="rollback", tool="jy_project_rollback", summary=f"回滚到 revision {to_revision}", catalog=catalog)