# -*- coding: utf-8 -*-
"""04·分数快照 —— 把当期双分制结果冻结成可回测的历史。

为什么要这张表
--------------
双分制（风险分/机会分）没有历史留痕时，只能证明「当期排名有区分度」，
无法回答真正决定性问题：上周排前 15 的，这周有几家真出事？
回测需要每一期都留下完整快照，且**只增不改**。

三种记录类型（由表内「记录类型」区分）
------------------------------------
明细  record_type=明细  每家一行：风险分/机会分/综合分/排名/在池天数/构成明细
摘要  record_type=摘要  每期一行：在池总数/分数均值/中位数/P25/P75/零分家数/满分家数
缺口  record_type=缺口  每期一行：本期算不出来的家数与原因，避免静默缺数据

设计约束
--------
1. 只增不改：同一 快照批次 已存在时默认拒绝重跑，避免把历史改掉。
2. 幂等可查：--snapshot-batch 默认用 YYYYMMDD，重跑要显式 --replace。
3. 缺分不静默：机会分为空的按用户 2026-12-21 定版写 0，并在构成明细里
   标「无资产线索」，摘要里的零分家数会把这个数暴露出来。
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Optional

try:
    from .scoring import (
        classify_source,
        cross_count,
        opp_score,
        risk_score,
        tax_notices,
        total_score,
    )
except ImportError:  # 允许单文件直接运行
    from scoring import (  # type: ignore
        classify_source,
        cross_count,
        opp_score,
        risk_score,
        tax_notices,
        total_score,
    )

try:
    from ..runtime import runtime_config
except ImportError:  # 兼容 sys.path 注入式导入（snapshot 当顶层包）
    from runtime import runtime_config  # type: ignore

CST = dt.timezone(dt.timedelta(hours=8))

TABLE_04 = runtime_config()["tbl_snapshot"]
RECORD_TYPES = ("明细", "摘要", "缺口")

# 只写这些字段，且类型与 04 表实时 schema 一一对应。
FIELD_TYPES = {
    "记录类型": "select",
    "快照批次": "text",
    "快照日期": "datetime",
    "企业名": "text",
    "统一社会信用代码": "text",
    "风险分": "number",
    "机会分": "number",
    "排名": "number",
    "在池天数": "number",
    "构成明细": "text",
    "是否进周报名单": "checkbox",
    "是否在观察区": "checkbox",
    "在池总数": "number",
    "分数均值": "number",
    "分数中位数": "number",
    "零分家数": "number",
    "满分家数": "number",
    "P25": "number",
    "P75": "number",
    "缺口周数": "number",
    "备注": "text",
}

# 04 表二期回测扩展建议字段（未入实时 FIELD_TYPES，避免在飞书表未加列前打挂写入）。
OPTIONAL_BACKTEST_FIELDS = {
    "综合分": "number",
    "首次发现日期": "datetime",
    "样本类型": "select",        # 正样本 / 负样本 / 对照组 / 待定
    "破产事件日期": "datetime",  # 破产审查/预重整/受理裁定首次公开日
    "事件类型": "select",        # 预重整 / 破产审查 / 破产重整 / 破产清算 / 和解
    "提前预警天数": "number",    # 破产事件日期 - 首次达标预警快照日期
    "是否有效提前预警": "checkbox",
}

_BANKRUPTCY_RE = re.compile(r"破产(?:申请|审查案件|案件|审查)\s*[:：]?\s*(\d+)")


# ---------------------------------------------------------------------------
# 读取与归一
# ---------------------------------------------------------------------------

def cell(value: Any) -> str:
    """单元格转文本：select 可能是数组，None 给空串。"""
    if value is None:
        return ""
    if isinstance(value, list):
        return "".join(
            x.get("text", "") if isinstance(x, dict) else str(x) for x in value
        ).strip()
    return str(value).strip()


def column_rows(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    """lark-cli 的 record-list 是列式：data.data 行数组 + data.fields 列名。

    这里还原成 [{字段名: 值}]，调用方不必关心列序。
    """
    data = (envelope or {}).get("data") or {}
    rows = data.get("data") or []
    columns = data.get("fields") or []
    rids = data.get("record_id_list") or []
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        item = {
            col: (row[i] if i < len(row) else None) for i, col in enumerate(columns)
        }
        item["_rid"] = rids[idx] if idx < len(rids) else None
        out.append(item)
    return out


def parse_as_of(value: Any) -> dt.datetime:
    """快照基准日：接受 ISO 串或 YYYY-MM-DD，统一成当天 00:00 CST。

    取 00:00 而不是 23:59 的原因（2026-12-21 实测）：
    `days_since` 按自然日相减，若基准取当天末尾，则「今天刚查核」会算成
    已过 1 天，全库风险分被统一多衰减一天。实测 386 家中 68 家因此与既有
    独立实现差 0.1~0.2 分。取 00:00 后当天查核 = 0 天，与「当天查过」的
    业务语义一致，也与 score_v2.json 完全对齐。
    """
    text = cell(value)
    if text:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
        if m:
            return dt.datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)), 0, 0, tzinfo=CST
            )
    now = dt.datetime.now(CST)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def days_in_pool(row: dict[str, Any], as_of: dt.datetime) -> Optional[int]:
    """在池天数：从信号日期算起；没有信号日期时返回 None（不猜 0）。"""
    raw = cell(row.get("信号日期"))
    if not raw:
        return None
    try:
        start = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=CST)
    return max(0, (as_of - start).days)


def percentile(values: list[float], q: float) -> Optional[float]:
    """线性插值分位数，q∈[0,1]。空列表返回 None。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    pos = q * (len(ordered) - 1)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    frac = pos - low
    return round(ordered[low] * (1 - frac) + ordered[high] * frac, 2)


def _date_iso(value: Any) -> str:
    raw = cell(value)
    if not raw:
        return ""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", raw)
    return m.group(1) if m else raw


def _latest_bankruptcy_count(row: dict[str, Any]) -> Optional[int]:
    direct = row.get("破产申请")
    if isinstance(direct, (int, float)) and not isinstance(direct, bool):
        return int(direct)
    notes = cell(row.get("历史备注")) + "\n" + cell(row.get("跟进记录"))
    matches = _BANKRUPTCY_RE.findall(notes)
    return int(matches[-1]) if matches else None


def parse_detail_snapshot(detail: str) -> dict[str, Any]:
    """从 04 表 `构成明细` 文本反解当期冻结的 Point-in-Time 状态，供历史回测与防泄漏校验。"""
    text = cell(detail)
    out: dict[str, Any] = {}
    if m := re.search(r"综合([0-9]+(?:\.[0-9]+)?)", text):
        out["total"] = float(m.group(1))
    if m := re.search(r"信号日(\d{4}-\d{2}-\d{2})", text):
        out["signal_date"] = m.group(1)
    if m := re.search(r"查核日(\d{4}-\d{2}-\d{2})", text):
        out["check_date"] = m.group(1)
    if m := re.search(r"窗口\[([^\]]+)\]", text):
        out["window"] = m.group(1)
    if m := re.search(r"来源\[([^\]]+)\]", text):
        out["source"] = m.group(1)
    if m := re.search(r"破产申请(\d+)", text):
        out["bankruptcy_count"] = int(m.group(1))
    if m := re.search(r"欠税(\d+)", text):
        out["tax_count"] = int(m.group(1))
    if m := re.search(r"交叉(\d+)源", text):
        out["cross_count"] = int(m.group(1))
    return out


# ---------------------------------------------------------------------------
# 计分
# ---------------------------------------------------------------------------

def score_one(row: dict[str, Any], as_of: dt.datetime) -> dict[str, Any]:
    """算一家企业的三个分，并给出可追溯、可用于防泄漏回测的 Point-in-Time 构成明细。

    机会分为空时按 2026-12-21 用户定版写 0，并在明细里标注，不静默变 0。
    """
    name = cell(row.get("债务人")) or cell(row.get("企业名"))
    uscc = cell(row.get("统一社会信用代码")) or cell(row.get("信用代码")) or cell(row.get("uscc"))
    risk = risk_score(row, as_of)
    opp_raw = opp_score(row, as_of)
    opp_missing = opp_raw is None
    opp = 0.0 if opp_missing else opp_raw
    total = total_score(risk, opp_raw)

    jud = cell(row.get("司法标签")) or "未填"
    clues = row.get("财产线索数")
    val = row.get("预估价值(亿)")
    clues_text = "未填" if not isinstance(clues, (int, float)) else str(int(clues))
    val_text = "未评" if not isinstance(val, (int, float)) else f"{val:g}亿"
    src = classify_source(row)
    win = cell(row.get("窗口状态")) or "未填"
    sig_date = _date_iso(row.get("信号日期"))
    chk_date = _date_iso(row.get("查核日期"))
    po = _latest_bankruptcy_count(row)
    tax = tax_notices(row)
    xcnt = cross_count(row)

    parts = [f"综合{total:g}" if total is not None else "综合未算", f"来源[{src}]", f"窗口[{win}]"]
    if sig_date:
        parts.append(f"信号日{sig_date}")
    if chk_date:
        parts.append(f"查核日{chk_date}")
    parts.extend([f"司法[{jud}]", f"线索{clues_text}", f"估值{val_text}"])
    if po is not None:
        parts.append(f"破产申请{po}")
    if tax is not None:
        parts.append(f"欠税{tax}")
    if xcnt >= 2:
        parts.append(f"交叉{xcnt}源")
    if opp_missing:
        parts.append("无资产线索(机会分记0)")
    detail = "；".join(parts)

    return {
        "name": name,
        "uscc": uscc,
        "group": cell(row.get("集团归属")),
        "rid": row.get("_rid"),
        "risk": risk,
        "opp": opp,
        "opp_missing": opp_missing,
        "total": total,
        "days": days_in_pool(row, as_of),
        "detail": detail,
    }


def rank_all(scored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按综合分降序排名；同分用企业名做稳定次序，保证可复现。"""
    ordered = sorted(scored, key=lambda x: (-(x["total"] or 0), x["name"]))
    for idx, item in enumerate(ordered, start=1):
        item["rank"] = idx
    return ordered


def summarize(scored: list[dict[str, Any]]) -> dict[str, Any]:
    """当期摘要：分布指标一次算齐，供回测看趋势。"""
    totals = [x["total"] for x in scored if x["total"] is not None]
    opps = [x["opp"] for x in scored]
    zero = sum(1 for x in scored if x["opp_missing"])
    full = sum(1 for x in scored if (x["total"] or 0) >= 99.9)
    return {
        "count": len(scored),
        "mean": round(sum(totals) / len(totals), 2) if totals else None,
        "median": percentile(totals, 0.5),
        "p25": percentile(totals, 0.25),
        "p75": percentile(totals, 0.75),
        "zero": zero,
        "full": full,
        "opp_mean": round(sum(opps) / len(opps), 2) if opps else None,
    }


# ---------------------------------------------------------------------------
# 组装写入记录
# ---------------------------------------------------------------------------

def _in_lineup(item: dict[str, Any], lineup: set[str]) -> bool:
    if item["name"] in lineup:
        return True
    group = str(item.get("group") or "").strip()
    if not group:
        return False
    # 周报名单里集团行用「白盐系」这类集团名占位，成员的「集团归属」含该标识即视同上榜。
    return any(
        key == group or (key.endswith("系") and key[:-1] and key[:-1] in group)
        for key in lineup
    )


def build_detail_records(
    scored: list[dict[str, Any]],
    *,
    batch: str,
    as_of: dt.datetime,
    lineup_names: Optional[set[str]] = None,
    watch_names: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """明细行。是否进周报名单/是否在观察区由调用方给名单，未给则全 False。"""
    lineup = lineup_names or set()
    watch = watch_names or set()
    stamp = as_of.replace(microsecond=0).isoformat()
    out: list[dict[str, Any]] = []
    for item in scored:
        record: dict[str, Any] = {
            "记录类型": "明细",
            "快照批次": batch,
            "快照日期": stamp,
            "企业名": item["name"],
            "风险分": round(item["risk"], 2) if item["risk"] is not None else None,
            "机会分": round(item["opp"], 2),
            "排名": item["rank"],
            "构成明细": item["detail"],
            "是否进周报名单": _in_lineup(item, lineup),
            "是否在观察区": _in_lineup(item, watch),
        }
        if item.get("uscc"):
            record["统一社会信用代码"] = item["uscc"]
        if item["days"] is not None:
            record["在池天数"] = item["days"]
        out.append({k: v for k, v in record.items() if v is not None})
    return out


def build_summary_record(
    scored: list[dict[str, Any]], *, batch: str, as_of: dt.datetime
) -> dict[str, Any]:
    """摘要行：每期一行，回测时按 快照批次 取即可画出趋势。"""
    stat = summarize(scored)
    stamp = as_of.replace(microsecond=0).isoformat()
    record: dict[str, Any] = {
        "记录类型": "摘要",
        "快照批次": batch,
        "快照日期": stamp,
        "在池总数": stat["count"],
        "零分家数": stat["zero"],
        "满分家数": stat["full"],
        "备注": f"双分制：综合=0.6×风险+0.4×机会；机会分均值{stat['opp_mean']}",
    }
    for key, field in (("mean", "分数均值"), ("median", "分数中位数"), ("p25", "P25"), ("p75", "P75")):
        if stat[key] is not None:
            record[field] = stat[key]
    return record


def build_gap_record(
    scored: list[dict[str, Any]], *, batch: str, as_of: dt.datetime
) -> Optional[dict[str, Any]]:
    """缺口行：有任何算不出的项就写一行，没有则返回 None（不留空噪声）。"""
    missing_opp = [x["name"] for x in scored if x["opp_missing"]]
    missing_days = [x["name"] for x in scored if x["days"] is None]
    if not missing_opp and not missing_days:
        return None
    notes = []
    if missing_opp:
        notes.append(f"机会分缺{len(missing_opp)}家（无资产线索，记0）")
    if missing_days:
        notes.append(f"在池天数缺{len(missing_days)}家（无信号日期）")
    stamp = as_of.replace(microsecond=0).isoformat()
    return {
        "记录类型": "缺口",
        "快照批次": batch,
        "快照日期": stamp,
        "在池总数": len(scored),
        "零分家数": len(missing_opp),
        "缺口周数": 1,
        "备注": "；".join(notes),
    }


def validate_records(records: list[dict[str, Any]]) -> None:
    """写前自检：字段名、类型、记录类型取值全部要对得上，否则拒绝写。"""
    for rec in records:
        unknown = set(rec) - set(FIELD_TYPES)
        if unknown:
            raise ValueError(f"非白名单字段: {sorted(unknown)}")
        rtype = rec.get("记录类型")
        if rtype not in RECORD_TYPES:
            raise ValueError(f"记录类型非法: {rtype!r}")
        for key, value in rec.items():
            expected = FIELD_TYPES[key]
            if expected == "number" and value is not None and not isinstance(value, (int, float)):
                raise ValueError(f"{key} 应为数字，实为 {type(value).__name__}")
            if expected == "text" and not isinstance(value, str):
                raise ValueError(f"{key} 应为文本，实为 {type(value).__name__}")
            if expected == "checkbox" and not isinstance(value, bool):
                raise ValueError(f"{key} 应为布尔，实为 {type(value).__name__}")
        if not cell(rec.get("企业名")) and rtype == "明细":
            raise ValueError("明细行缺企业名")


def snapshot_batch_id(as_of: dt.datetime) -> str:
    """批次号：YYYYMMDD，与查数批次 run_id 区分开。"""
    return as_of.strftime("%Y%m%d")
