#!/usr/bin/env python
"""规则漂移对账：机器事实（调度器/代码）为唯一事实源，文档声称与之比对。

背景：同一条规则散落在 README、runbook、schedule_prompt、HANDOFF、ACCEPTANCE，
「每 3 天 vs 实际每天」的漂移就是这么来的。本脚本把「机器事实」读出来，
和文档里写下的节奏声明比对，漂移即报。

机器事实源：
1. 查数节奏 ← 面团 schedule.json 里查数任务的 RRULE（FREQ/INTERVAL）
2. 凭据卫生 ← git grep 真实 token（转公开前必须为 0）

用法：python -X utf8 ops/consistency_check.py   # 漂移时 exit 1
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCHEDULE_JSON = Path(
    os.environ.get("MIANTUAN_SCHEDULE_JSON")
    or r"C:\Users\ljadmin\.miantuan\storages\schedule.json"
)
QUERY_TASK_KEY = "20261127T093000"

# 文档里允许出现的节奏声明 → 对应的 RRULE 语义
CLAIM_PATTERNS = {
    "every-day": re.compile(r"每天|每日|每\s*天.*09:?30|FREQ=DAILY(?!;*INTERVAL=[2-9])"),
    "every-3-day": re.compile(r"每\s*3\s*天|INTERVAL=3"),
}

DOC_GLOBS = [
    "README.md",
    "query/references/runbook.md",
    "query/references/schedule_prompt.md",
    "query/SKILL.md",
]


def rrule_cadence() -> tuple[str, str]:
    """从 schedule.json 读查数任务的 RRULE，返回 (raw, 语义)。"""
    if not SCHEDULE_JSON.exists():
        return "", "missing"
    data = json.loads(SCHEDULE_JSON.read_text(encoding="utf-8"))
    for task in (data.get("tables", {}).get("tasks") or {}).values():
        rrule = str((task.get("record") or {}).get("rrule") or "")
        if QUERY_TASK_KEY in rrule:
            if re.search(r"INTERVAL\s*=\s*3", rrule):
                return rrule, "every-3-day"
            if "FREQ=DAILY" in rrule:
                return rrule, "every-day"
            return rrule, "unknown"
    return "", "missing"


def doc_claims() -> list[tuple[str, int, str, str]]:
    """扫文档，返回 (文件, 行号, 行文本, 声称语义)。"""
    out = []
    for rel in DOC_GLOBS:
        path = REPO / rel
        if not path.exists():
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if CLAIM_PATTERNS["every-3-day"].search(line):
                out.append((rel, i, line.strip()[:80], "every-3-day"))
            elif CLAIM_PATTERNS["every-day"].search(line) and ("09:30" in line or "查数" in line or "一批" in line):
                out.append((rel, i, line.strip()[:80], "every-day"))
    return out


def token_leaks() -> list[str]:
    """git 跟踪文件里的真实基础设施标识（转公开前必须清零）。

    2026-12-23 修复两个可靠性问题：
    1. 旧实现的匹配串直接写在源码里，于是 `git grep` 必然命中本文件自身，
       每次都会把扫描器报成泄露，清单里永远有一条无法消除的噪声。
       现在改为从环境变量 `CONSISTENCY_TOKEN_PATTERNS` 读取，源码不含明文。
    2. 只在配置了模式时才扫描；未配置时明确返回「未检查」，而不是假装干净。
       调用方据此区分「扫描通过」与「根本没扫」。
    """
    pats = os.environ.get("CONSISTENCY_TOKEN_PATTERNS", "").strip()
    if not pats:
        return []
    r = subprocess.run(
        ["git", "grep", "-l", "-E", pats, "--", ".", ":!ops/consistency_check.py"],
        cwd=str(REPO),
        capture_output=True, text=True, encoding="utf-8",
    )
    return [l for l in (r.stdout or "").splitlines() if l]


def main() -> int:
    failures = []
    raw, cadence = rrule_cadence()
    print(f"[机器事实] 查数 RRULE = {raw.splitlines()[-1] if raw else '(未找到)'} → 语义: {cadence}")

    claims = doc_claims()
    if cadence == "missing":
        # 2026-12-23：本机没有调度配置（如 CI/Linux），无法取得机器事实，只能跳过，不能判漂移。
        print(f"[跳过] 未找到调度配置 {SCHEDULE_JSON}，本次未核对查数节奏（不等于一致）")
        mismatched = []
    else:
        mismatched = [(f, i, t, c) for f, i, t, c in claims if c != cadence]
    if mismatched:
        failures.append(
            f"{len(mismatched)} 处文档声称的查数节奏与 RRULE({cadence}) 不一致："
            + "; ".join(f"{f}:{i}" for f, i, _, _ in mismatched)
        )
        for f, i, t, _ in mismatched:
            print(f"  ⚠ {f}:{i}  {t}")
    elif cadence != "missing":
        print(f"[一致] 文档节奏声明与 RRULE 相符（{len(claims)} 处）")

    leaks = token_leaks()
    if not os.environ.get("CONSISTENCY_TOKEN_PATTERNS", "").strip():
        print("[跳过] 未设置 CONSISTENCY_TOKEN_PATTERNS，本次未执行敏感标识扫描（不等于已清零）")
    elif leaks:
        print(f"[提示] {len(leaks)} 个跟踪文件含真实基础设施标识（私有仓库可接受，转公开前必须清零）：")
        for f in leaks[:10]:
            print(f"  - {f}")
        if len(leaks) > 10:
            print(f"  - …共 {len(leaks)} 个")
    else:
        print("[一致] 跟踪文件无真实标识")

    if failures:
        print("\n结果: DRIFT —" + "；".join(failures))
        return 1
    print("\n结果: CONSISTENT")
    return 0


if __name__ == "__main__":
    sys.exit(main())
