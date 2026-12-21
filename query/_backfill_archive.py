# -*- coding: utf-8 -*-
"""历史批次归档补齐：对每个查出注销/吊销却没跑过 archive-plan 的批次，
补跑一次只读的 archive-plan，让计划落盘、闸门能给出结论。

严格只读：只执行 archive-plan，绝不调 archive-write / archive-purge。
那 17 家已经由用户手工归档进 03，预期全部识别为 gone_from_pool。

用法：
    python -X utf8 query/_backfill_archive.py           # 只报告，不执行
    python -X utf8 query/_backfill_archive.py --go      # 补跑 archive-plan
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "runs")
ENTRY = os.path.join(HERE, "signal_pool.py")
WORKDIR = HERE


def out_pool_count(run_dir):
    """本批 payload 里注销/吊销的条数。"""
    path = os.path.join(run_dir, "payload.json")
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    records = payload.get("update_records") or {}
    return sum(
        1 for f in records.values()
        if isinstance(f, dict) and str(f.get("存续状态") or "").strip() in ("注销", "吊销")
    )


def run_plan(run_id):
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", ENTRY, "--workdir", WORKDIR,
         "archive-plan", "--run-id", run_id],
        capture_output=True,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        return None, (err or out)[-300:]
    try:
        start = out.index("{")
        return json.loads(out[start:]), None
    except (ValueError, json.JSONDecodeError):
        return None, out[-300:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="实际补跑；默认只报告")
    args = ap.parse_args()

    todo = []
    for name in sorted(os.listdir(RUNS)):
        run_dir = os.path.join(RUNS, name)
        if not os.path.isdir(run_dir):
            continue
        need = out_pool_count(run_dir)
        if not need:
            continue
        has_plan = os.path.exists(os.path.join(run_dir, "archive_plan.json"))
        todo.append((name, need, has_plan))

    print(f"查出注销/吊销的批次：{len(todo)} 个\n")
    print(f"{'批次':26s} {'应归档':>4s}  计划")
    print("-" * 52)
    for name, need, has_plan in todo:
        print(f"{name:26s} {need:4d}  {'已有' if has_plan else '缺'}")

    missing = [t for t in todo if not t[2]]
    print(f"\n缺 archive_plan.json：{len(missing)} 个")

    if not args.go:
        print("\n（仅报告；加 --go 补跑）")
        return 0
    if not missing:
        print("无需补跑。")
        return 0

    print("\n开始补跑 archive-plan（只读）…\n")
    ok = fail = 0
    for name, need, _ in missing:
        plan, err = run_plan(name)
        if err:
            print(f"  {name}: 失败 — {err}")
            fail += 1
            continue
        creates = len(plan.get("plan", {}).get("creates") or [])
        skipped = plan.get("plan", {}).get("skipped") or []
        reasons = {}
        for s in skipped:
            reasons[s.get("reason")] = reasons.get(s.get("reason"), 0) + 1
        detail = "、".join(f"{k}×{v}" for k, v in reasons.items()) or "—"
        flag = "需继续 write" if creates else "已闭环"
        print(f"  {name}: 待建{creates} 跳过{len(skipped)}({detail}) → {flag}")
        ok += 1

    print(f"\n完成：成功 {ok}，失败 {fail}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
