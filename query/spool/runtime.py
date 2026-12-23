# -*- coding: utf-8 -*-
"""Thin shim delegating to repo-level common.runtime (single source of truth)."""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from common.runtime import (  # noqa: E402, F401
    CONFIG_KEYS,
    PLACEHOLDER as _PLACEHOLDER,
    config_path,
    is_placeholder,
    runtime_config,
)
