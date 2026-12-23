# -*- coding: utf-8 -*-
"""04·分数快照 历史回测引擎（防未来信息泄漏版）。

核心业务目标
------------
检验监测系统能否在企业正式进入「破产审查 / 预重整 / 重整 / 清算」之前提前发出风险预警，
并严格区分「真正提前识别」与「事后信息匹配」。

防未来信息泄漏（Point-in-Time）四条铁律
---------------------------------------
1. 只能使用 `快照日期 < 破产事件日期` 的 04 表只增不改快照；严禁使用 01 表当前状态倒推历史。
2. 若快照明细内记录的 `信号日期 > 快照日期` 或 `查核日期 > 快照日期`，判为 `leakage_suspect`
   （时间戳倒挂，剔除出有效提前预警）。
3. 若在 `快照日期` 当时该企业已经出现 `破产申请 > 0` 或 `窗口状态 == 已关闭`，说明已进入程序或
   已被市场公开破产审查，记为 `post_hoc_match`（事后信息匹配），不计入有效提前预警。
4. 实体对齐优先按 `统一社会信用代码`（防止更名断链），缺失时退化到去空白标准化 `企业名`。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Iterable, Optional

try:
    from .core import cell, parse_detail_snapshot, percentile
except ImportError:  # 允许单文件直接运行
    from core import cell, parse_detail_snapshot, percentile  # type: ignore


EVENT_TYPES = ("预重整", "破产审查", "破产重整", "破产清算", "和解")
TRAJECTORY_WINDOWS = (180, 90, 60, 30)


def _norm_name(value: Any) -> str:
    return "".join(cell(value).split())


def _parse_date(value: Any) -> Optional[dt.date]:
    raw = cell(value)
    if not raw:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def entity_key(row: dict[str, Any]) -> str:
    """实体唯一对齐键：优先统一社会信用代码，缺省退化到去空白企业名。"""
    uscc = cell(row.get("统一社会信用代码") or row.get("uscc")).upper()
    if uscc:
        return f"USCC:{uscc}"
    name = _norm_name(row.get("企业名") or row.get("债务人") or row.get("name"))
    return f"NAME:{name}" if name else ""


def entity_keys(row: dict[str, Any]) -> set[str]:
    """实体的**全部**可用对齐键（USCC 与名称都给），用于跨新旧快照的样本对齐。

    2026-12-23 修复：只给单一键时，「事件有 USCC、旧快照只有名称」的同一家企业
    会同时出现在正样本与负样本里，精确率被系统性低估。正负两侧统一改用这组键。
    """
    keys: set[str] = set()
    uscc = cell(row.get("统一社会信用代码") or row.get("uscc")).upper()
    if uscc:
        keys.add(f"USCC:{uscc}")
    name = _norm_name(row.get("企业名") or row.get("债务人") or row.get("name"))
    if name:
        keys.add(f"NAME:{name}")
    return keys


def validate_point_in_time(snapshot_row: dict[str, Any]) -> dict[str, Any]:
    """对单条 04 表快照执行 Point-in-Time 防未来信息泄漏审计。"""
    snap_date = _parse_date(snapshot_row.get("快照日期") or snapshot_row.get("snapshot_date"))
    parsed = parse_detail_snapshot(snapshot_row.get("构成明细", ""))
    reasons: list[str] = []

    if snap_date is None:
        reasons.append("missing_snapshot_date")
    else:
        sig_date = _parse_date(parsed.get("signal_date") or snapshot_row.get("首次发现日期"))
        chk_date = _parse_date(parsed.get("check_date"))
        if sig_date and sig_date > snap_date:
            reasons.append(f"signal_date({sig_date})>snapshot_date({snap_date})")
        if chk_date and chk_date > snap_date:
            reasons.append(f"check_date({chk_date})>snapshot_date({snap_date})")

    bankruptcy_at_snap = parsed.get("bankruptcy_count")
    window_at_snap = parsed.get("window") or ""
    already_in_procedure = bool(
        (bankruptcy_at_snap is not None and bankruptcy_at_snap > 0)
        or "已关闭" in window_at_snap
    )
    return {
        "snapshot_date": snap_date,
        "valid_pit": not reasons,
        "leakage_reasons": reasons,
        "already_in_procedure": already_in_procedure,
        "parsed": parsed,
    }


def _is_alert_hit(
    row: dict[str, Any],
    *,
    risk_threshold: float,
    top_k: int,
    include_lineup: bool,
) -> bool:
    risk = row.get("风险分")
    rank = row.get("排名")
    if include_lineup and row.get("是否进周报名单") is True:
        return True
    if isinstance(risk, (int, float)) and risk >= risk_threshold:
        return True
    if isinstance(rank, (int, float)) and 1 <= rank <= top_k:
        return True
    return False


def _trajectory_points(
    clean_pre_rows: list[tuple[dt.date, dict[str, Any]]],
    event_date: dt.date,
) -> dict[str, Optional[float]]:
    """还原破产事件前 T-180d / T-90d / T-60d / T-30d 节点可观测的最新风险分。"""
    out: dict[str, Optional[float]] = {}
    for offset in TRAJECTORY_WINDOWS:
        cutoff = event_date - dt.timedelta(days=offset)
        eligible = [r for d, r in clean_pre_rows if d <= cutoff]
        if eligible:
            val = eligible[-1].get("风险分")
            out[f"T-{offset}d"] = round(float(val), 2) if isinstance(val, (int, float)) else None
        else:
            out[f"T-{offset}d"] = None
    return out


def evaluate_event(
    event: dict[str, Any],
    snapshots: Iterable[dict[str, Any]],
    *,
    risk_threshold: float = 60.0,
    top_k: int = 20,
    min_lead_days: int = 1,
    include_lineup: bool = True,
) -> dict[str, Any]:
    """评估单家已破产/预重整正样本是否被系统有效提前识别。

    返回状态 outcome：
      - true_early_warning : 在 event_date 之前 ≥ min_lead_days 天、且当时未出现破产申请/关闭、
                             无时间戳泄漏的情况下触发了风险预警
      - post_hoc_match     : 仅在 event_date 当天及之后、或快照当时已记录破产申请/关闭才命中
      - leakage_suspect    : 命中快照存在未来时间戳倒挂（signal_date/check_date > snapshot_date）
      - missed             : 全程未在破产前触发预警（含压根未进池）
    """
    ev_date = _parse_date(event.get("破产事件日期") or event.get("event_date"))
    if ev_date is None:
        raise ValueError(f"事件缺少有效日期: {event!r}")
    ev_name = cell(event.get("企业名") or event.get("债务人") or event.get("name"))
    ev_type = cell(event.get("事件类型") or event.get("event_type")) or "破产事件"

    # 同时支持按 USCC 与去空白企业名匹配，防止历史快照缺 USCC 时漏匹配。
    ev_uscc = cell(event.get("统一社会信用代码") or event.get("uscc")).upper()
    ev_norm = _norm_name(ev_name)

    matched: list[dict[str, Any]] = []
    for row in snapshots:
        if cell(row.get("记录类型") or "明细") != "明细":
            continue
        row_uscc = cell(row.get("统一社会信用代码") or row.get("uscc")).upper()
        row_norm = _norm_name(row.get("企业名") or row.get("债务人"))
        if (ev_uscc and row_uscc and ev_uscc == row_uscc) or (ev_norm and row_norm == ev_norm):
            matched.append(row)

    audited = []
    for row in matched:
        pit = validate_point_in_time(row)
        if pit["snapshot_date"] is not None:
            audited.append((pit["snapshot_date"], row, pit))
    audited.sort(key=lambda item: item[0])

    first_seen_date = audited[0][0] if audited else None
    clean_pre_rows: list[tuple[dt.date, dict[str, Any]]] = []
    leakage_hits: list[str] = []
    post_hoc_dates: list[dt.date] = []
    early_alert_date: Optional[dt.date] = None
    early_alert_row: Optional[dict[str, Any]] = None

    for snap_date, row, pit in audited:
        hit = _is_alert_hit(
            row, risk_threshold=risk_threshold, top_k=top_k, include_lineup=include_lineup
        )
        if not pit["valid_pit"]:
            if hit:
                leakage_hits.extend(pit["leakage_reasons"])
            continue
        if snap_date < ev_date and not pit["already_in_procedure"]:
            clean_pre_rows.append((snap_date, row))
            if hit and early_alert_date is None and (ev_date - snap_date).days >= min_lead_days:
                early_alert_date = snap_date
                early_alert_row = row
        elif hit:
            post_hoc_dates.append(snap_date)

    if early_alert_date is not None:
        outcome = "true_early_warning"
        lead_days: Optional[int] = (ev_date - early_alert_date).days
    elif leakage_hits:
        outcome = "leakage_suspect"
        lead_days = None
    elif post_hoc_dates:
        outcome = "post_hoc_match"
        lead_days = (ev_date - post_hoc_dates[0]).days
    else:
        outcome = "missed"
        lead_days = None

    return {
        "name": ev_name,
        "uscc": ev_uscc,
        "event_type": ev_type,
        "event_date": ev_date.isoformat(),
        "first_seen_date": first_seen_date.isoformat() if first_seen_date else None,
        "first_alert_date": early_alert_date.isoformat() if early_alert_date else None,
        "first_alert_risk": early_alert_row.get("风险分") if early_alert_row else None,
        "first_alert_rank": early_alert_row.get("排名") if early_alert_row else None,
        "lead_days": lead_days,
        "outcome": outcome,
        "leakage_reasons": sorted(set(leakage_hits)),
        "trajectory": _trajectory_points(clean_pre_rows, ev_date),
    }


def run_backtest(
    snapshots: Iterable[dict[str, Any]],
    positive_events: Iterable[dict[str, Any]],
    *,
    risk_threshold: float = 60.0,
    top_k: int = 20,
    min_lead_days: int = 1,
    include_lineup: bool = True,
) -> dict[str, Any]:
    """对全量 04 表历史快照与正样本破产事件集执行回测，输出核心有效性指标。

    样本定义：
      - 正样本（positives）: positive_events 中已发生破产审查/预重整/重整/清算的企业
      - 负样本（negatives）: 04 表出现过且未在正样本集中的在池企业（同期未发生破产事件）
      - 对照基线（random_base_rate）: 在池全量中达到预警条件的平均比例，用于计算 Lift
    """
    detail_rows = [r for r in snapshots if cell(r.get("记录类型") or "明细") == "明细"]
    events_list = list(positive_events)
    results = [
        evaluate_event(
            ev,
            detail_rows,
            risk_threshold=risk_threshold,
            top_k=top_k,
            min_lead_days=min_lead_days,
            include_lineup=include_lineup,
        )
        for ev in events_list
    ]

    # 2026-12-23 修复：正负样本必须用**同一套多键**对齐。
    # 旧实现只取单一 entity_key()：事件有 USCC、旧快照只有企业名时，
    # evaluate_event() 能正确判为 true_early_warning，同一企业却以 NAME:xxx
    # 落进负样本池并被当成误报，精确率被系统性低估（实测 1.0 被算成 0.5）。
    pos_keys: set[str] = set()
    for ev in events_list:
        pos_keys |= entity_keys(ev)

    # 名称→USCC 的映射来自「两者都齐全」的快照行；用于把只有名称的旧行
    # 归并到同一实体，避免同一家企业在分母里被重复计数。
    # 2026-12-23：事件清单同样提供「名称+USCC」对照（常见于更名企业），一并学习。
    name_to_uscc: dict[str, str] = {}
    for row in list(detail_rows) + list(events_list):
        keys = entity_keys(row)
        name = next((k for k in keys if k.startswith("NAME:")), "")
        uscc = next((k for k in keys if k.startswith("USCC:")), "")
        if name and uscc:
            name_to_uscc.setdefault(name, uscc)

    def _entity_id(keys: set[str]) -> str:
        uscc = next((k for k in keys if k.startswith("USCC:")), "")
        if uscc:
            return uscc
        name = next((k for k in keys if k.startswith("NAME:")), "")
        return name_to_uscc.get(name, name)

    pos_ids = {_entity_id(entity_keys(ev)) for ev in events_list if entity_keys(ev)}
    pos_ids |= {k for k in pos_keys if k.startswith("USCC:")}

    all_entities: dict[str, bool] = {}
    for row in detail_rows:
        pit = validate_point_in_time(row)
        if not pit["valid_pit"]:
            continue
        row_keys = entity_keys(row)
        if not row_keys:
            continue
        entity_id = _entity_id(row_keys)
        hit = _is_alert_hit(
            row, risk_threshold=risk_threshold, top_k=top_k, include_lineup=include_lineup
        )
        all_entities[entity_id] = all_entities.get(entity_id, False) or hit

    # 负样本 = 出现过、且通过任一键能确认不是正样本的实体。
    def _is_positive(entity_id: str) -> bool:
        if entity_id in pos_ids or entity_id in pos_keys:
            return True
        # 同一 USCC 可能对应多个曾用名，逐一检查。
        return any(u == entity_id and n in pos_keys for n, u in name_to_uscc.items())

    neg_entities = {k: v for k, v in all_entities.items() if not _is_positive(k)}
    true_early = [r for r in results if r["outcome"] == "true_early_warning"]
    post_hoc = [r for r in results if r["outcome"] == "post_hoc_match"]
    leakage = [r for r in results if r["outcome"] == "leakage_suspect"]
    missed = [r for r in results if r["outcome"] == "missed"]

    lead_values = [float(r["lead_days"]) for r in true_early if r["lead_days"] is not None]
    total_pos = len(results)
    early_recall = round(len(true_early) / total_pos, 4) if total_pos else 0.0

    flagged_neg = sum(1 for hit in neg_entities.values() if hit)
    flagged_total = len(true_early) + flagged_neg
    precision = round(len(true_early) / flagged_total, 4) if flagged_total else 0.0

    universe_size = len(all_entities)
    base_alert_rate = (
        sum(1 for hit in all_entities.values() if hit) / universe_size if universe_size else 0.0
    )
    lift = round(early_recall / base_alert_rate, 2) if base_alert_rate > 0 else None

    return {
        "config": {
            "risk_threshold": risk_threshold,
            "top_k": top_k,
            "min_lead_days": min_lead_days,
            "include_lineup": include_lineup,
        },
        "cohort": {
            "positives": total_pos,
            "negatives": len(neg_entities),
            "universe_entities": universe_size,
        },
        "counts": {
            "true_early_warning": len(true_early),
            "post_hoc_match": len(post_hoc),
            "leakage_suspect": len(leakage),
            "missed": len(missed),
            "negative_false_alarms": flagged_neg,
        },
        "metrics": {
            "early_recall": early_recall,
            "early_precision": precision,
            "base_alert_rate": round(base_alert_rate, 4),
            "lift_vs_random": lift,
            "median_lead_days": percentile(lead_values, 0.5),
            "mean_lead_days": round(sum(lead_values) / len(lead_values), 1) if lead_values else None,
        },
        "events": results,
    }
