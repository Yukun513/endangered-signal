# -*- coding: utf-8 -*-
"""跨层共享的运行时基础设施配置（query / weekly / ops 单一事实源）。

所有真实基础设施标识（token / 表 ID / open_id / 租户域名）统一从
`state/runtime.json` 读取，不再在代码里硬编码或跨包复制粘贴。
模板见仓库根 `runtime.example.json`；环境变量 `SIGNAL_RUNTIME_CONFIG`
可覆盖配置文件路径（用于测试或多环境隔离）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

CONFIG_KEYS = (
    "tenant_domain",
    "base_token",
    "tbl_pool",
    "tbl_archive",
    "tbl_snapshot",
    "notify_user_id",
)

PLACEHOLDER_PREFIX = "__RUNTIME_CONFIG_MISSING"
PLACEHOLDER = "__RUNTIME_CONFIG_MISSING__"
REPO_ROOT = Path(__file__).resolve().parents[1]


def placeholder_for(key: str) -> str:
    """为缺失配置生成键级唯一占位值，避免未配置环境下不同表 ID 碰撞；
    base_token 保留既有精确串以兼容既有跳过判断。"""
    if key == "base_token":
        return PLACEHOLDER
    return f"{PLACEHOLDER_PREFIX}_{key.upper()}__"


def is_placeholder(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PLACEHOLDER_PREFIX)


def config_path() -> Path:
    override = os.environ.get("SIGNAL_RUNTIME_CONFIG")
    if override:
        return Path(override)
    return REPO_ROOT / "state" / "runtime.json"


def runtime_config() -> dict[str, str]:
    """读取运行时配置；文件缺失时返回各键唯一占位值以允许离线测试正常运行。"""
    path = config_path()
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        missing = [k for k in CONFIG_KEYS if not data.get(k)]
        if missing:
            raise SystemExit(
                f"运行时配置不完整：{path} 缺少 {missing}；模板见 runtime.example.json"
            )
        return data
    return {k: placeholder_for(k) for k in CONFIG_KEYS}
