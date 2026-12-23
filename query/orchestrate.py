#!/usr/bin/env python
"""确定性编排器：把查数 happy path 收进代码，agent 只负责浏览器采集与异常处置。

架构背景：定时任务的执行者是一个每次都失忆的 AI 会话，纪律靠写死在 prompt 里的
散文维持。归档三步在 runbook 主序列之外，历史上因此被静默跳过 9 个批次
（17 家注销/吊销漏出池）。归档闸门只能「拒绝发通知」，不能替会话把活干完——
本脚本直接把活排进代码：

    orchestrate.py start    # ① select（唯一事实源选批，产出 run_id）
    （浏览器采集 + merge-banner + normalize 仍由 agent 执行——这步需要真浏览器）
    orchestrate.py finish   # ② dry-run → write-one → write-rest → verify
                            #    → notify；归档未闭环时自动 archive-plan/
                            #      write/purge 后重试 notify。任何一步失败
                            #      立即 alert 并停止。

fail-fast 语义与 runbook 一致：不静默跳过、不宣称成功、失败即告警。
"""
from __future__ import annotations

import argparse
import json

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QUERY = REPO / "query"
STATE_FILE = REPO / "state" / "_orchestrate.json"
SIGNAL_POOL = QUERY / "signal_pool.py"


def run_step(args: list[str]) -> tuple[int, str]:
    """跑一个 signal_pool 子命令，返回 (returncode, stdout)。"""
    argv = [sys.executable, "-X", "utf8", str(SIGNAL_POOL), "--workdir", str(QUERY)] + args
    proc = subprocess.run(argv, capture_output=True, cwd=str(REPO))
    return proc.returncode, proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")


def extract_json(text: str) -> dict | None:
    """从输出中提取最后一个可解析的 JSON 对象（输出可能混有 LARK_ARGV 行等噪声）。"""
    decoder = json.JSONDecoder()
    best = None
    idx = text.find("{")
    while idx != -1:
        try:
            obj, _ = decoder.raw_decode(text[idx:])
            if isinstance(obj, dict):
                best = obj
        except ValueError:
            pass
        idx = text.find("{", idx + 1)
    return best


def fail(run_id: str | None, stage: str, output: str) -> int:
    print(f"[编排失败] 阶段={stage}\n{output[-1200:]}", file=sys.stderr)
    if run_id:
        msg = f"编排器在 {stage} 阶段失败，已停止后续写入；run={run_id}"
        run_step(["alert", "--run-id", run_id, "--message", msg, "--live"])
    return 1


def cmd_start(_args: argparse.Namespace) -> int:
    code, out = run_step(["select"])
    if code != 0:
        return fail(None, "select", out)
    payload = extract_json(out) or {}
    run_id = payload.get("run_id")
    if not run_id:
        return fail(None, "select(解析run_id)", out[-600:])
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"run_id": run_id}, ensure_ascii=False), encoding="utf-8")
    selection = payload.get("selection") or {}
    print(f"[编排] select 完成 run={run_id} fresh={selection.get('fresh_candidates')} refresh={selection.get('refresh_candidates')}")
    print("[编排] 下一步（agent 执行）：浏览器采集 → merge-banner ×N → normalize --qcc-results $RUN_DIR\\qcc_results.json")
    print(f"[编排] 然后运行：python -X utf8 query\\orchestrate.py finish --run-id {run_id}")
    return 0


def build_finish_steps(notify_output: str | None = None) -> list[tuple[str, list[str]]]:
    """返回 finish 阶段的步骤序列。

    notify 失败且原因指向归档时，调用方应追加归档三步后重试 notify
    （build_archive_steps）。这里单参数形式便于离线测试注入。
    """
    steps = [
        ("dry-run", ["dry-run", "--run-id", "{run}"]),
        ("write-one", ["write-one", "--run-id", "{run}", "--live"]),
        ("write-rest", ["write-rest", "--run-id", "{run}", "--live"]),
        ("verify", ["verify", "--run-id", "{run}"]),
        ("notify", ["notify", "--run-id", "{run}", "--live"]),
    ]
    return steps


def build_archive_steps() -> list[tuple[str, list[str]]]:
    return [
        ("archive-plan", ["archive-plan", "--run-id", "{run}"]),
        ("archive-write", ["archive-write", "--run-id", "{run}", "--live"]),
        ("archive-purge", ["archive-purge", "--run-id", "{run}", "--live"]),
        ("notify-retry", ["notify", "--run-id", "{run}", "--live"]),
    ]


ARCHIVE_HINTS = ("archive-plan", "归档闭环后才允许", "未归档", "待归档出池", "未生成归档计划", "归档未完成")


def is_archive_gate_block(stage: str, output: str) -> bool:
    """notify 失败输出是否指向归档闸门（决定是否自动补归档三步）。"""
    return stage == "notify" and any(h in output for h in ARCHIVE_HINTS)


def cmd_finish(args: argparse.Namespace) -> int:
    run_id = args.run_id
    if not run_id and STATE_FILE.exists():
        run_id = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("run_id")
    if not run_id:
        print("[编排失败] 未指定 --run-id 且 state/_orchestrate.json 里没有当前批次；先跑 start", file=sys.stderr)
        return 1

    plan = build_finish_steps()
    for stage, template in plan:
        argv = [a.replace("{run}", run_id) for a in template]
        print(f"[编排] → {stage} …", flush=True)
        code, out = run_step(argv)
        payload = extract_json(out) or {}
        if code != 0 or payload.get("ok") is False:
            # notify 被归档闸门拦下 → 走归档闭环再重试，这正是历史上漏掉的活
            if is_archive_gate_block(stage, out):
                print("[编排] notify 被归档闸门拦下 → 自动补跑归档三步后重试")
                for a_stage, a_template in build_archive_steps():
                    a_argv = [a.replace("{run}", run_id) for a in a_template]
                    print(f"[编排] → {a_stage} …", flush=True)
                    a_code, a_out = run_step(a_argv)
                    a_payload = extract_json(a_out) or {}
                    if a_code != 0 or a_payload.get("ok") is False:
                        return fail(run_id, a_stage, a_out)
                continue
            return fail(run_id, stage, out)
    print(f"[编排] 批次完成 run={run_id}")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    if not STATE_FILE.exists():
        print("当前无编排批次")
        return 0
    run_id = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("run_id")
    mf = QUERY / "runs" / run_id / "manifest.json"
    if mf.exists():
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        print(f"run={run_id} state={manifest.get('state')}")
    else:
        print(f"run={run_id}（无 manifest）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start", help="选批（select），产出 run_id 并记录当前批次")
    p_finish = sub.add_parser("finish", help="dry-run→写回→verify→notify，归档未闭环自动补齐")
    p_finish.add_argument("--run-id", help="不传则用 start 记录的当前批次")
    sub.add_parser("status", help="查看当前编排批次状态")
    args = parser.parse_args()
    return {"start": cmd_start, "finish": cmd_finish, "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
