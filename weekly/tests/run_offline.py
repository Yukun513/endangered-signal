#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键离线验收：本地单测、CLI help、两组 fixture dry-run、纯度和清理。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "tests" / "evidence"
ENV = os.environ.copy()
ENV.update(
    PYTHONUTF8="1",
    PYTHONDONTWRITEBYTECODE="1",
    PYTHONIOENCODING="utf-8",
    LARKSUITE_CLI_NO_UPDATE_NOTIFIER="1",
    LARKSUITE_CLI_NO_SKILLS_NOTIFIER="1",
)


def run(name: str, argv: list[str], output: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        argv,
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=120,
    )
    output.write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"{name} exit={result.returncode}; 见 {output}")
    return result


def _fingerprint(root: Path):
    if not root.exists():
        return None
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size, int(p.stat().st_mtime_ns))
        for p in root.rglob("*")
        if p.is_file()
    )


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    prod_state = ROOT / "state"
    state_fingerprint_before = _fingerprint(prod_state)
    unit = run(
        "unit",
        [sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-v"],
        EVIDENCE / "unit_tests.txt",
    )
    unit_text = unit.stdout + unit.stderr
    match = re.search(r"Ran (\d+) tests .*?[\r\n]+OK", unit_text, re.S)
    if not match:
        raise RuntimeError("单测证据缺少 Ran N tests + OK")
    test_count = int(match.group(1))

    help_result = run(
        "help",
        [sys.executable, "-X", "utf8", "weekly_local.py", "--help"],
        EVIDENCE / "cli_help.txt",
    )
    for marker in ("--execute", "--dry-run", "--fixture", "--as-of"):
        if marker not in help_result.stdout:
            raise RuntimeError(f"CLI help 缺少 {marker}")
    if "Traceback" in help_result.stdout or "Warning" in help_result.stdout:
        raise RuntimeError("CLI help 含异常或警告")

    dry_outputs = {}
    for name, fixtures in (
        ("synthetic", ["fixtures/synthetic_pool.json"]),
        ("legacy", ["fixtures/legacy_full_p1.json", "fixtures/legacy_full_p2.json"]),
    ):
        argv = [sys.executable, "-X", "utf8", "weekly_local.py", "--dry-run", "offline"]
        for fixture in fixtures:
            argv.extend(["--fixture", fixture])
        argv.extend(["--as-of", "2026-11-26T16:00:00+08:00"])
        output = EVIDENCE / f"{name}_dry_run.json"
        result = run(name, argv, output)
        dry_outputs[name] = json.loads(result.stdout)

    # 离线纯度：测试不导入 subprocess；生产与测试都没有绕过 run_lark 的直接 subprocess.run 调用。
    runner_source = (ROOT / "weekly_local.py").read_text(encoding="utf-8")
    test_source = (ROOT / "tests" / "test_weekly_local.py").read_text(encoding="utf-8")
    if "import subprocess" in test_source or "subprocess.run(" in test_source:
        raise RuntimeError("测试代码含真实 subprocess 入口")
    if "subprocess.run(" in runner_source:
        raise RuntimeError("runner 含中央入口以外的直接 subprocess.run 调用")
    # 生产 state 在真实运行后会合法存在：只要求离线 dry-run 不改动它。
    if _fingerprint(prod_state) != state_fingerprint_before:
        raise RuntimeError("离线 dry-run 改动了生产 state")
    if dry_outputs["legacy"]["record_count"] != 380 or dry_outputs["legacy"]["candidate_count"] != 10:
        raise RuntimeError("380 条快照 dry-run 汇总不符合预期")
    if dry_outputs["synthetic"]["state_writes"] is not False:
        raise RuntimeError("dry-run state_writes 标记异常")

    # 只清理本目录内派生缓存，保留可复核证据。
    for target in [ROOT / "__pycache__", ROOT / "tests" / "__pycache__", ROOT / "tests" / ".tmp"]:
        resolved = target.resolve()
        if ROOT.resolve() not in resolved.parents:
            raise RuntimeError(f"不安全清理目标：{resolved}")
        if resolved.exists():
            shutil.rmtree(resolved)

    summary = {
        "ok": True,
        "unit_tests": test_count,
        "reference_revision": 37,
        "synthetic": {
            "records": dry_outputs["synthetic"]["record_count"],
            "candidates": dry_outputs["synthetic"]["candidate_count"],
        },
        "legacy": {
            "records": dry_outputs["legacy"]["record_count"],
            "candidates": dry_outputs["legacy"]["candidate_count"],
            "observations": dry_outputs["legacy"]["observation_count"],
        },
        "state_writes": False,
        "online_operations_performed": False,
    }
    (EVIDENCE / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
