# -*- coding: utf-8 -*-
"""04·分数快照 CLI。

用法：
    python -X utf8 weekly/snapshot/run.py --dry-run
    python -X utf8 weekly/snapshot/run.py --live
    python -X utf8 weekly/snapshot/run.py --live --replace     # 覆盖同一批次
    python -X utf8 weekly/snapshot/run.py --as-of 2026-12-21 --dry-run

默认从实时 01 表读取；--from-dump 可改用离线 ndjson 做回归（不连网）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from snapshot import core, writer  # noqa: E402

try:
    from runtime import runtime_config  # noqa: E402
except ImportError:  # pragma: no cover
    from ..runtime import runtime_config  # type: ignore

TABLE_01 = runtime_config()["tbl_pool"]


def load_from_dump(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    for row in rows:
        row.setdefault("_rid", row.get("record_id"))
    return rows


def load_from_live() -> list[dict]:
    return writer.fetch_all(TABLE_01)


def latest_lineup(state_dir: str) -> tuple[set[str], str | None]:
    """从最新一期周报账本读「本周上榜名单」。

    周报把名单存在 state/ledger/*.json 的 list_keys。按 issue_date 取最新一条，
    这样快照里的「是否进周报名单」就是真实的，而不是调用方随手给的。
    读不到就返回空集——宁可标 False，也不猜一份假名单。
    """
    ledger_dir = os.path.join(state_dir, "ledger")
    if not os.path.isdir(ledger_dir):
        return set(), None
    best = None
    for name in os.listdir(ledger_dir):
        if not name.endswith(".json"):
            continue
        path = os.path.join(ledger_dir, name)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        issue = str(data.get("issue_date") or "")
        keys = data.get("list_keys") or []
        if not issue or not isinstance(keys, list):
            continue
        if best is None or issue > best[0]:
            best = (issue, {str(k).strip() for k in keys if str(k).strip()})
    return (best[1], best[0]) if best else (set(), None)


def latest_watch(state_dir: str) -> set[str]:
    """从最新一期周报账本读「本期观察区名单」（watch_keys），读不到返回空集。"""
    ledger_dir = os.path.join(state_dir, "ledger")
    if not os.path.isdir(ledger_dir):
        return set()
    best = None
    for name in os.listdir(ledger_dir):
        if not name.endswith(".json"):
            continue
        path = os.path.join(ledger_dir, name)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        issue = str(data.get("issue_date") or "")
        keys = data.get("watch_keys") or []
        if not issue or not isinstance(keys, list):
            continue
        if best is None or issue > best[0]:
            best = (issue, {str(k).strip() for k in keys if str(k).strip()})
    return best[1] if best else set()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="04 分数快照")
    ap.add_argument("--as-of", dest="as_of", help="快照基准日 YYYY-MM-DD，默认今天")
    ap.add_argument("--batch", help="快照批次号，默认取基准日 YYYYMMDD")
    ap.add_argument("--from-dump", help="改用离线 ndjson 回归，不连网")
    ap.add_argument("--dry-run", action="store_true", help="只算不写")
    ap.add_argument("--live", action="store_true", help="实际写进 04 表")
    ap.add_argument("--replace", action="store_true", help="允许覆盖同批次旧数据")
    ap.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON")
    ap.add_argument(
        "--state-dir",
        default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state"),
        help="周报状态目录，用于读取最新上榜名单",
    )
    args = ap.parse_args(argv)

    if not args.dry_run and not args.live:
        ap.error("必须指定 --dry-run 或 --live")

    as_of = core.parse_as_of(args.as_of)
    batch = args.batch or core.snapshot_batch_id(as_of)

    rows = load_from_dump(args.from_dump) if args.from_dump else load_from_live()
    if not rows:
        print("01 表为空，无可快照内容", file=sys.stderr)
        return 1

    lineup, issue = latest_lineup(args.state_dir)
    watch = latest_watch(args.state_dir)
    scored = core.rank_all([core.score_one(row, as_of) for row in rows])
    details = core.build_detail_records(
        scored, batch=batch, as_of=as_of, lineup_names=lineup, watch_names=watch
    )
    summary = core.build_summary_record(scored, batch=batch, as_of=as_of)
    gap = core.build_gap_record(scored, batch=batch, as_of=as_of)
    records = details + [summary] + ([gap] if gap else [])
    core.validate_records(records)

    stat = core.summarize(scored)
    report = {
        "as_of": as_of.isoformat(),
        "batch": batch,
        "rows_in_pool": len(rows),
        "detail_rows": len(details),
        "summary_rows": 1,
        "gap_rows": 1 if gap else 0,
        "total_records": len(records),
        "lineup_from": issue,
        "lineup_size": len(lineup),
        "lineup_marked": sum(1 for r in details if r.get("是否进周报名单")),
        "watch_marked": sum(1 for r in details if r.get("是否在观察区")),
        "mean": stat["mean"],
        "median": stat["median"],
        "p25": stat["p25"],
        "p75": stat["p75"],
        "zero_opp": stat["zero"],
        "top3": [f"{x['name']}({x['total']})" for x in scored[:3]],
    }

    if args.dry_run:
        report["dry_run"] = True
        report["written"] = 0
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"批次 {batch}｜基准 {as_of.date()}｜在池 {len(rows)} 家")
            print(f"将写入 {len(records)} 行（明细{len(details)} + 摘要1 + 缺口{1 if gap else 0}）")
            print(f"综合分 均值{stat['mean']} 中位{stat['median']} P25 {stat['p25']} P75 {stat['p75']}")
            print(f"机会分为空 {stat['zero']} 家（按定版记0并标注）")
            if issue:
                print(f"上榜名单取自 {issue}（{len(lineup)} 项，标记 {report['lineup_marked']} 家为True）")
            else:
                print("未读到周报账本，是否进周报名单将全部为 False")
            print(f"前3：{'、'.join(report['top3'])}")
        return 0

    existing = writer.existing_batches()
    if batch in existing:
        if not args.replace:
            msg = f"批次 {batch} 已存在，拒绝重复写入（如需覆盖加 --replace）"
            print(msg, file=sys.stderr)
            return 2
        removed = writer.delete_batch(batch, live=True)
        report["replaced"] = removed

    created = writer.create_records(records, live=True)
    report["written"] = len(created)
    checks = writer.verify_sample(created, records)
    report["verify"] = checks
    bad = [c for c in checks if not c["ok"]]
    if bad:
        report["ok"] = False
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"回读校验失败 {len(bad)} 条，请检查 04 表", file=sys.stderr)
        return 3
    report["ok"] = True
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"批次 {batch} 写入完成：{len(created)} 行，回读 {len(checks)} 条全部一致")
        print(f"前3：{'、'.join(report['top3'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
