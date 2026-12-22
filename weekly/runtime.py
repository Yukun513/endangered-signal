"""运行时基础设施配置（token／表 ID／open_id）。

2026-12-22 起，所有真实基础设施标识从 `state/runtime.json` 读取，
不再写死在代码里——本仓库公开（public）后代码不含任何真实 token。
`state/` 在 .gitignore 里，本地自行维护；模板见仓库根 `runtime.example.json`。

环境变量 `SIGNAL_RUNTIME_CONFIG` 可覆盖配置文件路径（测试/多环境用）。

缺失时的行为：返回占位值，允许离线测试在未配置环境（公开版新 clone）下正常跑；
任何真实 lark 调用在 lark_cli 出口统一拦截并给出配置指引。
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

_PLACEHOLDER = "__RUNTIME_CONFIG_MISSING__"


def config_path() -> Path:
    override = os.environ.get("SIGNAL_RUNTIME_CONFIG")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[1] / "state" / "runtime.json"


def runtime_config() -> dict[str, str]:
    """读运行时配置；文件缺失时返回占位值（见模块 docstring）。"""
    path = config_path()
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        missing = [k for k in CONFIG_KEYS if not data.get(k)]
        if missing:
            raise SystemExit(
                f"运行时配置不完整：{path} 缺少 {missing}；模板见 runtime.example.json"
            )
        return data
    return {k: _PLACEHOLDER for k in CONFIG_KEYS}
