# -*- coding: utf-8 -*-
"""Shared constants and path helpers for Jianying Operator."""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "jianying-operator"
VERSION = "0.1.0"
SCHEMA_VERSION = 1

PACKAGE_ROOT = Path(__file__).resolve().parent.parent

CONFIRMATION_POINTS = [
    "task_goal",
    "materials",
    "edit_plan",
    "polish_plan",
    "export",
]
CONFIRMATION_STATUSES = {"pending", "confirmed", "cancelled", "superseded"}
MODES = {"standard", "fast"}
TRACK_TYPES = {"video", "audio", "text"}
PROJECT_STATUSES = {"draft", "compiled", "opened", "exported", "failed"}

# Never allow arbitrary path traversal via project_id.
PROJECT_ID_PREFIX = "prj_"


def default_data_dir() -> Path:
    env = os.environ.get("JY_OPERATOR_DATA_DIR")
    if env:
        return Path(env).expanduser().resolve()
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local) / "JianyingOperator"
    return PACKAGE_ROOT / "data"


def resources_dir() -> Path:
    return PACKAGE_ROOT / "resources"