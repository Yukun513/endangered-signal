#!/usr/bin/env python
"""会话外对账器：抓「投递了但没产出 / 会话中途死掉」。

架构背景：查数/周报的执行者是面团投递 prompt 进来的 AI 会话，会话自己死掉时
任何会话内检查都不会运行。归档闸门堵住了「会话内跳步」，本脚本堵的是
「会话根本没跑完」——由 Windows 计划任务（会话外）每天 11:02 / 17:05 调用。

判定口径（Asia/Shanghai）：
- 查数任务（RRULE DTSTART 20261127T093000）当天有投递：
  * query/runs/spool-<今天>-* 里存在 manifest.state == "notified" → OK
  * 有 run 目录但未 notified：17:00 前算进行中（只记录不告警），之后告警
  * 连 run 目录都没有：11:00 前算还没启动，之后告警
- 周报任务（RRULE DTSTART 20261203T160000）周四有投递：
  * weekly/state/ledger/signal-w*-<今天>.json 且 status ∈ {doc_created, dm_sent} → OK
  * 17:30 后仍没有 → 告警
- 当天没有投递记录 → 不检查（对应 RRULE 改间歇后的非批次日）

告警经灯泡 bot 私聊 notify_user_id（state/runtime.json），每天每任务最多告一次。
用法：
  python -X utf8 ops/reconcile.py            # 检查 + 按需告警
  python -X utf8 ops/reconcile.py --status   # 只打印结论，不发告警
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from common.runtime import is_placeholder, runtime_config  # noqa: E402

SCHEDULE_JSON = Path(
    os.environ.get("MIANTUAN_SCHEDULE_JSON")
    or r"C:\Users\ljadmin\.miantuan\storages\schedule.json"
)
RUNS_DIR = REPO / "query" / "runs"
LEDGER_DIR = REPO / "weekly" / "state" / "ledger"
STATE_FILE = REPO / "state" / "_reconcile_state.json"

CST = timezone(timedelta(hours=8))
QUERY_TASK_KEY = "20261127T093000"
WEEKLY_TASK_KEY = "20261203T160000"
QUERY_HARD_DEADLINE = (17, 0)      # 17:00 后：有投递无完成批次 → 告警
QUERY_NODIR_DEADLINE = (11, 0)     # 11:00 后：有投递连 run 目录都没有 → 告警
WEEKLY_DEADLINE = (17, 30)


def now_cst() -> datetime:
    return datetime.now(CST)


def load_delivered_dates(task_key: str) -> tuple[bool, bool]:
    """返回 (今天是否投递, 任务是否存在)。deliveredAt 是 UTC ISO，转本地日期。"""
    if not SCHEDULE_JSON.exists():
        return False, False
    data = json.loads(SCHEDULE_JSON.read_text(encoding="utf-8"))
    today = now_cst().date()
    found = False
    for task in (data.get("tables", {}).get("tasks") or {}).values():
        record = task.get("record") or {}
        if task_key in str(record.get("rrule") or ""):
            found = True
            last = task.get("lastDelivery") or {}
            delivered = str(last.get("deliveredAt") or "")
            if delivered:
                dt = datetime.fromisoformat(delivered.replace("Z", "+00:00"))
                if dt.astimezone(CST).date() == today:
                    return True, found
    return False, found


def query_run_status(today) -> str:
    """返回 ok / running / no_dir / incomplete。"""
    dirs = sorted(RUNS_DIR.glob(f"spool-{today:%Y%m%d}-*"))
    if not dirs:
        return "no_dir"
    best = "incomplete"
    for d in dirs:
        mf = d / "manifest.json"
        if not mf.exists():
            continue
        try:
            manifest = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if manifest.get("state") == "notified":
            return "ok"
    return best


def weekly_status(today) -> str:
    for path in LEDGER_DIR.glob(f"signal-w*-{today:%Y-%m-%d}.json"):
        try:
            ledger = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if ledger.get("status") in ("doc_created", "dm_sent"):
            return "ok"
    return "missing"


def _lark_argv(text: str) -> list[str]:
    cli = runtime_config()
    if is_placeholder(cli.get("notify_user_id")):
        raise RuntimeError("state/runtime.json 未配置 notify_user_id，拒绝发送告警")
    cli_cmd = cli.get("lark_cli_cmd") or "lark-cli"
    return [
        cli_cmd, "im", "+messages-send",
        "--user-id", cli["notify_user_id"],
        "--text", text,
        "--profile", "claude-app", "--as", "bot",
    ]


def alert(task_name: str, text: str, *, dry: bool) -> None:
    stamp = now_cst().strftime("%Y-%m-%d")
    sent = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    if sent.get(f"{task_name}:{stamp}"):
        return
    if dry:
        print(f"[告警-未发送] {task_name}: {text}")
        return
    argv = _lark_argv(f"【信号池对账】{text}")
    proc = subprocess.run(argv, capture_output=True, cwd=str(REPO))
    if proc.returncode != 0:
        print(f"告警发送失败: {proc.stderr.decode('utf-8', 'replace')[:300]}", file=sys.stderr)
        return
    sent[f"{task_name}:{stamp}"] = True
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(sent, ensure_ascii=False), encoding="utf-8")
    print(f"[已告警] {task_name}: {text}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", action="store_true", help="只打印结论，不发告警")
    args = parser.parse_args()
    now = now_cst()
    today = now.date()
    problems = []

    # ── 查数 ──
    delivered, exists = load_delivered_dates(QUERY_TASK_KEY)
    if exists and delivered:
        status = query_run_status(today)
        if status == "ok":
            print(f"查数: OK（批次已 notified）")
        elif status == "no_dir":
            if (now.hour, now.minute) >= QUERY_NODIR_DEADLINE:
                problems.append(f"今天 {today:%m-%d} 09:30 查数已投递，但 query/runs 下没有任何今天的批次目录（会话可能没跑起来）")
            else:
                print("查数: 投递了但还没看到 run 目录（未到 11:00，暂不告警）")
        else:
            if (now.hour, now.minute) >= QUERY_HARD_DEADLINE:
                problems.append(f"今天 {today:%m-%d} 查数批次存在但直到 17:00 仍未 notified（会话可能中途死掉，请查 run 目录与日志）")
            else:
                print("查数: 批次进行中（未到 17:00，暂不告警）")
    elif exists:
        print("查数: 今天无投递（非批次日，不检查）")

    # ── 周报 ──
    delivered_w, exists_w = load_delivered_dates(WEEKLY_TASK_KEY)
    if exists_w and delivered_w:
        status = weekly_status(today)
        if status == "ok":
            print("周报: OK（今日账本已 dm_sent/doc_created）")
        elif (now.hour, now.minute) >= WEEKLY_DEADLINE:
            problems.append(f"今天 {today:%m-%d} 周报已投递，但 17:30 仍无当日账本（weekly/state/ledger/ 无 signal-w*-{today:%Y-%m-%d}.json）")
        else:
            print("周报: 已投递，账本未落（未到 17:30，暂不告警）")
    elif exists_w:
        print("周报: 今天无投递（非周四，不检查）")

    for p in problems:
        alert("对账", p, dry=args.status)
    if not problems:
        print("对账: 无异常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
