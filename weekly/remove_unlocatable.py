# -*- coding: utf-8 -*-
"""一次性运维脚本：把「查不到主体」的记录移出信号池 Base。

用法:
    python -X utf8 remove_unlocatable.py           # 只读：定位并归档
    python -X utf8 remove_unlocatable.py --apply   # 真删（先归档）

背景（2026-12-07）：这 2 家在 11-24 查核时企查查搜不到同名主体，
跟进记录已标「待复核」（选批永久跳过），但窗口状态仍是「可触达」，
一直挂在池子与可触达统计里。用户指示「查不到就直接移出吧」。
删除前把整条记录归档到 state/removed/，需要时可原样重建。
"""
import io
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))

import weekly_local as wl

TARGETS = {
    "东方电气集团大件物流有限公司",
    "射洪市筑垒建设有限责任公司",
}
APPLY = "--apply" in sys.argv

cfg = wl.Config()
LIMIT = 200  # lark-cli 上限：1..200


def read_all():
    """分页读全表，返回 [(record_id, record_dict)] 与原始 payload 列表。"""
    out, raws, offset = [], [], 0
    while True:
        argv = [
            cfg.lark_cli, "--profile", cfg.profile,
            "base", "+record-list",
            "--base-token", cfg.base_token,
            "--table-id", cfg.table_id,
            "--limit", str(LIMIT),
            "--offset", str(offset),
            "--json", "--as", "user",
        ]
        done = subprocess.run(argv, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
        if done.returncode != 0:
            raise SystemExit(f"record-list exit={done.returncode}: {(done.stderr or done.stdout)[:400]}")
        payload = json.loads((done.stdout or "").strip())
        if payload.get("ok") is not True:
            raise SystemExit(f"record-list ok!=true: {json.dumps(payload, ensure_ascii=False)[:400]}")
        raws.append(payload)
        body = payload.get("data", payload)
        if isinstance(body.get("data"), dict) and "items" not in body:
            body = body["data"]
        fields = body.get("fields") or body.get("field_names") or []
        rows = body.get("data") or []
        ids = body.get("record_id_list") or []
        if len(ids) != len(rows):
            raise SystemExit(f"record_id_list({len(ids)}) 与 data({len(rows)}) 长度不一致，停止")
        for rid, row in zip(ids, rows):
            rec = dict(zip(fields, row)) if isinstance(row, list) else dict(row)
            out.append((rid, rec))
        if not body.get("has_more"):
            break
        offset += len(rows)
        if not rows:
            raise SystemExit("has_more=true 但本页无记录，停止")
    return out, raws


pairs, _ = read_all()
print(f"读全表：{len(pairs)} 条")

hits = [(rid, rec) for rid, rec in pairs if wl.rec_name(rec) in TARGETS]
print(f"命中目标：{len(hits)} 条")
for rid, rec in hits:
    print("=" * 70)
    print(f"  record_id : {rid}")
    print(f"  债务人    : {wl.rec_name(rec)}")
    print(f"  案号      : {rec.get('案号')!r}")
    print(f"  窗口状态  : {rec.get('窗口状态')!r}")
    print(f"  存续状态  : {rec.get('存续状态')!r}")
    print(f"  司法标签  : {rec.get('司法标签')!r}")
    print(f"  查核日期  : {rec.get('查核日期')!r}")
    print(f"  跟进记录  : {str(rec.get('跟进记录'))[:120]}")

missing = TARGETS - {wl.rec_name(rec) for _, rec in hits}
if missing:
    print(f"\n!! 未命中：{missing}")

if not hits:
    raise SystemExit("没有命中，退出")

# --- 归档 ---
if APPLY:
    stamp = datetime.now().strftime("%Y-%m-%d")
    arch_dir = Path(cfg.state_dir) / "removed"
    arch_dir.mkdir(parents=True, exist_ok=True)
    arch = arch_dir / f"removed-{stamp}.json"
    payload = {
        "removed_at": datetime.now().isoformat(timespec="seconds"),
        "reason": "企查查无同名主体、无法定位（疑更名/注销或名称误差），用户指示移出",
        "pool_size_before": len(pairs),
        "records": [{"record_id": rid, "fields": rec} for rid, rec in hits],
    }
    arch.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已归档 -> {arch}  ({arch.stat().st_size} 字节)")

    # --- 删除 ---
    argv = [
        cfg.lark_cli, "--profile", cfg.profile,
        "base", "+record-delete",
        "--base-token", cfg.base_token,
        "--table-id", cfg.table_id,
    ]
    for rid, _ in hits:
        argv += ["--record-id", rid]
    argv += ["--yes"]
    print("执行删除…")
    done = subprocess.run(argv, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)
    print("  exit:", done.returncode)
    print("  out :", (done.stdout or "").strip()[:400])
    if done.stderr:
        print("  err :", done.stderr.strip()[:400])

    # --- 回读验收 ---
    after, _ = read_all()
    names_after = {wl.rec_name(rec) for _, rec in after}
    print(f"\n回读：{len(after)} 条（删除前 {len(pairs)}）")
    for t in sorted(TARGETS):
        print(f"  {t}: {'仍存在 !!' if t in names_after else '已移出 ✓'}")
else:
    print("\n（只读模式，未删除；加 --apply 执行）")
