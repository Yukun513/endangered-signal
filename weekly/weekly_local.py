#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 W 系列濒危周报 runner。

纯数据变换与状态提交分离：Base 仅读取，衰减分只在内存计算。两种 dry-run
都不会创建状态目录、ledger、名单历史或发送状态。真实执行使用固定周 run_id，
可从 ledger 恢复，文档授权未确认前不会发送私聊。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr


# ───────────────────────────── 集中配置 ─────────────────────────────

BASE_DIR = Path(__file__).resolve().parent
LARK_CLI = r"C:\Users\ljadmin\AppData\Roaming\npm\lark-cli.cmd"
PROFILE = "claude-app"
BASE_TOKEN = "NtirbnCCTamOyusWDUJcfR3cnVc"
TABLE_ID = "tblKTZrkVd89qgd6"
OPEN_ID = "ou_7ab581ba002c795220978c2b5e37f5c1"
STATE_DIR = BASE_DIR / "state"
LIST_HISTORY_FILE = "list_history.json"
EVIDENCE_HISTORY_FILE = "evidence_history.json"
NEWS_HISTORY_FILE = "news_history.json"
STALE_EVIDENCE_NOTE = "证据同上期，明细见 Base"
# 计划触发槽位：周四 16:00（Asia/Shanghai）。落在容差窗口内才视为计划任务；
# 其他时刻执行（例如界面上的「立即运行」）视为一次性手动运行，使用独立账本，
# 不占用当周，也不推进名单/证据/结论三份历史，因而不影响既定的自动化任务。
SCHEDULE_WEEKDAY = 3          # Monday=0 → Thursday
SCHEDULE_HOUR = 16
SCHEDULE_MINUTE = 0
SCHEDULE_TOLERANCE_MIN = 30
BASE_URL = (
    f"https://vzyjg03bu3.feishu.cn/base/{BASE_TOKEN}?table={TABLE_ID}"
)
TZ_NAME = "Asia/Shanghai"
TZ = timezone(timedelta(hours=8), name=TZ_NAME)
ORIGIN = datetime(2026, 10, 24, tzinfo=TZ)
PAGE_SIZE = 200
MAX_ROWS = 7
TIERS = ["T1", "T2", "T3", "T4", "T5"]
WIN_W = {"可触达": 1.0, "疑似关闭": 0.5, "待核实": 0.5, "已关闭": 0.0}
GROUP_MARKS = [
    ("白盐系", "白盐"),
    ("青羊系", "青羊"),
    ("朗基系", "朗基"),
    ("空港系", "空港"),
    ("正成系", "正成"),
]
GROUP_NOTE = {"白盐系": "集团实名「白盐」，成员企业多用「百盐」商号"}
SRC_LABEL = {
    "SRC票交所": "票交所源",
    "SRC集团反查": "集团反查",
    "SRC程序内文书": "程序内文书",
}
FLAG_PATTERNS = ("疑似关联方", "重算分数", "重算完成前", "构成复核")

# 2026-11-18 人工快照（非实时事实）：每期出稿必须复核，禁止当作实时 Base 数据。
GROUP_OVERRIDES = {
    "朗基系": {
        "why": (
            "母公司被执行+限高：执行标的 1.13 亿（2026-09-24）+ 395.7 万"
            "（2026-10-21）、11-05 新增限高、11-24 开庭；成员 28 家按母集团风险联动入库"
        ),
        "asset": "集团财产线索 999+ 条、预估 93 亿（归属待深挖）",
        "asset_short": "集团 999+ 条·预估 93 亿",
        "evidence_short": "母公司被执行＋限高：标的 1.13 亿；11-05 新增限高，11-24 开庭",
        "debt": "母公司自身风险 62（重要 26）、借款合同纠纷/买卖合同纠纷多起、合同违约高风险",
        "action": "优先触达：谈集团层面预重整合作；线索归属按成员拉取排产（触达前必核程序现状）",
        "qcc_name": "成都朗基恒兴建设集团有限公司",
        "qcc_label": "朗基恒兴",
    },
}

READ_COMMANDS = {
    ("base", "+record-list"),
    ("base", "+field-list"),
    ("base", "+record-get"),
}
DOC_COMMAND = ("docs", "+create")
DM_COMMAND = ("im", "+messages-send")
ONLINE_READONLY_DENIED_SERVICES = frozenset({"docs", "im"})


class WeeklyError(RuntimeError):
    """可预期的 runner 错误。"""


class LarkPolicyError(WeeklyError):
    """命令被中央策略拒绝。"""


class LarkResultError(WeeklyError):
    """lark-cli 退出码或 JSON 信封不合格。"""


class PermissionGrantError(WeeklyError):
    """bot 建文档后未确认用户权限。"""


@dataclass(frozen=True)
class Config:
    lark_cli: str = LARK_CLI
    profile: str = PROFILE
    base_token: str = BASE_TOKEN
    table_id: str = TABLE_ID
    open_id: str = OPEN_ID
    state_dir: Path = STATE_DIR

    @property
    def base_url(self) -> str:
        return BASE_URL


@dataclass
class LarkResult:
    payload: dict[str, Any]
    argv: list[str]


@dataclass
class Report:
    week: int
    issue_date: str
    data_date: str
    run_id: str
    stats: dict[str, Any]
    recent_review_dates: list[str]
    candidates: list[dict[str, Any]]
    observations: list[dict[str, str]]
    flagged: list[dict[str, str]]
    self_signal_names: list[str]
    override_groups: list[str]
    reviewed_count: int
    list_keys: list[str]
    closed_recent: list[dict[str, str]] = field(default_factory=list)
    list_changes: dict[str, Any] = field(default_factory=dict)
    stale_rows: int = 0
    news_items: dict[str, str] = field(default_factory=dict)
    suppressed_news: set[str] = field(default_factory=set)
    xml: str = ""
    summary: str = ""


# ───────────────────────────── 通用纯函数 ─────────────────────────────


def now_shanghai() -> datetime:
    return datetime.now(TZ)


def parse_as_of(value: str | None) -> datetime:
    if not value:
        return now_shanghai()
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise WeeklyError("--as-of 必须是 ISO 日期或日期时间") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    return parsed.astimezone(TZ)


def week_no(as_of: datetime) -> int:
    """W1=2026-10-24 当周；同一周刷新不递增。"""
    local = as_of.astimezone(TZ)
    return (local - ORIGIN).days // 7 + 1


def issue_thursday(as_of: datetime) -> date:
    local_date = as_of.astimezone(TZ).date()
    return local_date - timedelta(days=(local_date.weekday() - 3) % 7)


def make_run_id(as_of: datetime) -> tuple[int, str, str]:
    week = week_no(as_of)
    issue = issue_thursday(as_of).isoformat()
    return week, issue, f"signal-w{week}-{issue}"


def cell(value: Any) -> Any:
    if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
        if any("text" in x for x in value):
            return "".join(str(x.get("text", "")) for x in value)
        return [x.get("name", x) for x in value]
    if isinstance(value, list):
        return [x.get("name", x) if isinstance(x, dict) else x for x in value]
    return value


def text(value: Any) -> str:
    value = cell(value)
    if value is None:
        return ""
    if isinstance(value, list):
        return "、".join(str(x) for x in value if x is not None)
    if isinstance(value, dict):
        return str(value.get("text") or value.get("name") or value.get("link") or "")
    return str(value)


def follow(record: dict[str, Any]) -> str:
    return text(record.get("历史备注")) + text(record.get("跟进记录"))


def rec_name(record: dict[str, Any]) -> str:
    return text(record.get("债务人 全称") or record.get("债务人")) or "全称待核"


def signal_date(record: dict[str, Any]) -> str:
    parsed = parse_date_value(record.get("信号日期"), datetime(2099, 1, 1, tzinfo=TZ))
    return parsed.isoformat() if parsed else ""


def parse_date_value(value: Any, as_of: datetime) -> date | None:
    """解析 Base 日期、ISO 字符串与 MM-DD；MM-DD 取不晚于 as_of 的最近一年。"""
    value = cell(value)
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        value = value.get("timestamp") or value.get("date") or value.get("text")
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        # Base datetime 使用毫秒；秒级时间戳也兼容。
        seconds = value / 1000 if abs(value) > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(seconds, TZ).date()
        except (OverflowError, OSError, ValueError):
            return None
    raw = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    if re.fullmatch(r"\d{11,13}", raw):
        return parse_date_value(int(raw), as_of)
    if re.fullmatch(r"\d{2}-\d{2}", raw):
        month, day = (int(x) for x in raw.split("-"))
        candidates = []
        for year in (as_of.year, as_of.year - 1):
            try:
                candidates.append(date(year, month, day))
            except ValueError:
                pass
        past = [d for d in candidates if d <= as_of.date()]
        return max(past) if past else None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(TZ).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def recent_review_dates(records: Sequence[dict[str, Any]], as_of: datetime) -> list[str]:
    start = as_of.date() - timedelta(days=6)
    found = set()
    for record in records:
        parsed = parse_date_value(record.get("查核日期"), as_of)
        if parsed and start <= parsed <= as_of.date():
            found.add(parsed.isoformat())
    return sorted(found)


def decayed_parts(record: dict[str, Any]) -> tuple[str | None, int | None, int | None]:
    detail = text(record.get("信号明细"))
    match = re.match(r"\s*([ABC])(\d+)\(", detail)
    half_life = re.search(r"/(\d+)d?[)≈=]", detail)
    if not (match and half_life):
        return None, None, None
    return match.group(1), int(match.group(2)), max(int(half_life.group(1)), 1)


def decayed_score(record: dict[str, Any], as_of: datetime) -> float:
    stored = record.get("综合分")
    stored = float(stored) if isinstance(stored, (int, float)) else -1.0
    _, base, half_life = decayed_parts(record)
    if base is None or half_life is None:
        return stored
    parsed = parse_date_value(record.get("信号日期"), as_of)
    if not parsed:
        return stored
    days = (as_of.date() - parsed).days
    window = text(record.get("窗口状态"))
    coefficient = next((v for key, v in WIN_W.items() if key in window), 1.0)
    return round(min(base * 0.5 ** (max(days, 0) / half_life), 40) * coefficient, 1)


def tier(record: dict[str, Any]) -> str | None:
    match = re.search(r"(T[1-5])(?:\([^)]*\))?x[\d.]+", text(record.get("价值档")))
    return match.group(1) if match else None


def estimate_for_sort(record: dict[str, Any]) -> float | None:
    value = record.get("预估价值(亿)")
    if not isinstance(value, (int, float)):
        return None
    notes = follow(record)
    # 免费页 9999+ 亿等封顶展示只是下限，同档排序保守按 T1 过线值 10。
    if value >= 1000 and ("页面" in notes or "9999" in notes):
        return 10.0
    return float(value)


def value_key(record: dict[str, Any]) -> tuple[float, float, float]:
    current = tier(record)
    estimate = estimate_for_sort(record)
    if current:
        return 2.0, float(len(TIERS) - TIERS.index(current)), estimate or 0.0
    if estimate is None and not record.get("财产线索数"):
        return 0.0, 0.0, 0.0
    return 1.0, 0.0, 0.0


def old_rank(record: dict[str, Any]) -> int:
    match = re.search(r"重信号序第(\d+)", follow(record))
    return int(match.group(1)) if match else 99


def rank_record(record: dict[str, Any], as_of: datetime) -> tuple[Any, ...]:
    return (
        decayed_score(record, as_of),
        value_key(record),
        signal_date(record),
        -old_rank(record),
    )


def is_flagged(record: dict[str, Any]) -> bool:
    return any(pattern in follow(record) for pattern in FLAG_PATTERNS)


def flag_reasons(record: dict[str, Any]) -> str:
    hits = [p for p in FLAG_PATTERNS if p in follow(record)]
    categories = []
    for pattern in hits:
        category = {
            "疑似关联方": "线索规模与体量明显不符（疑似属关联企业资产），构成待复核",
            "构成复核": "线索规模与体量明显不符（疑似属关联企业资产），构成待复核",
            "重算分数": "信号分数重算中（需核对历史执行案件金额）",
            "重算完成前": "信号分数重算中（需核对历史执行案件金额）",
        }.get(pattern, pattern)
        if category not in categories:
            categories.append(category)
    return "、".join(categories) or "复核中"


def asset_text(record: dict[str, Any]) -> str:
    clues = record.get("财产线索数")
    raw = record.get("预估价值(亿)")
    if isinstance(clues, (int, float)) and clues:
        result = "财产线索999+条" if int(clues) >= 999 else f"财产线索{int(clues)}条"
        if isinstance(raw, (int, float)):
            result += f"·预估{raw:g}" + ("+亿" if raw >= 9999 else "亿")
        return result
    return "普通账号权限内暂无公开线索"


SHORT_LABELS = {
    "成都市兴光华城市建设有限公司": "兴光华",
    "重庆百盐乡村建设有限公司": "百盐乡村建设",
    "成都朗基恒兴建设集团有限公司": "朗基恒兴",
    "成都双流一心湖房地产开发有限责任公司": "一心湖",
    "成都市正成信和置业有限公司": "正成信和",
    "四川中科达信建设发展有限公司": "中科达信",
    "四川泓宇友豪建筑工程有限公司": "泓宇友豪",
}


def short_label(name: str) -> str:
    """仅为链接显示使用已确认短名；未知主体保留全称，不按后缀猜。"""
    return SHORT_LABELS.get(name, name)


def short_asset_text(record: dict[str, Any], *, prefix: str = "名下") -> str:
    clues = record.get("财产线索数")
    raw = record.get("预估价值(亿)")
    if not (isinstance(clues, (int, float)) and clues):
        return "普通账号权限内暂无公开线索"
    count = "999+ 条" if int(clues) >= 999 else f"{int(clues)} 条"
    result = f"{prefix} {count}"
    if isinstance(raw, (int, float)):
        result += f"·预估 {raw:g}" + ("+ 亿" if raw >= 9999 else " 亿")
    return result


def short_signal_text(record: dict[str, Any]) -> str:
    source = text(record.get("信号源"))
    notes = follow(record)
    if "延迟披露" in source:
        return "票交所延迟披露名单连续两期在榜" if "连续在榜" in notes else "票交所延迟披露名单在榜（9 月期）"
    if "票交所" in source:
        if "连续在榜" in notes:
            return "票交所商票逾期名单连续两期在榜"
        suffix = "（2026 年 10 月期）" if "票交所202610" in text(record.get("案号")) else ""
        return "票交所商票逾期名单在榜" + suffix
    return SRC_LABEL.get(source, source or "公开风险信号")


def tag_snapshot(record: dict[str, Any]) -> str:
    notes = follow(record)
    match = re.search(r"11-12复核[^：]*：执(\d+)/终(\d+)/失(\d+)/限(\d+)/破(\d+)", notes)
    if match:
        return (
            f"11-12标签快照 执{match.group(1)}/终{match.group(2)}"
            f"/失{match.group(3)}/限{match.group(4)}/破{match.group(5)}"
        )
    match = re.search(r"执x(\d+)；终x(\d+)；失x(\d+)；限x(\d+)", notes)
    if match:
        values = [int(x) for x in match.groups()]
        if not any(values):
            return "现存无执行中案件"
        return f"现存：被执行{values[0]}/终本{values[1]}/失信{values[2]}/限高{values[3]}"
    match = re.search(r"执x(\d+)失x(\d+)", notes)
    return f"被执行x{match.group(1)}·失信x{match.group(2)}" if match else "标签待复核"


def latest_review(record: dict[str, Any]) -> str | None:
    parts = re.findall(
        r"(?:0[1-9]|1[0-2])-[0-3]\d(?:复核|查核)(?:\([^)]*\))?[：:]\s*([^｜|]+)",
        follow(record),
    )
    return parts[-1].strip().rstrip("。") if parts else None


def qcc_url(name: str) -> str:
    return "https://www.qcc.com/web/search?key=" + quote(name, safe="")


def has_asset(record: dict[str, Any]) -> bool:
    clues = record.get("财产线索数")
    return bool(
        tier(record)
        or estimate_for_sort(record) is not None
        or (isinstance(clues, (int, float)) and clues > 0)
    )


# ───────────────────────────── W 纯数据变换 ─────────────────────────────


def _history_keys(history: dict[Any, Any], week: int) -> set[str]:
    value = history.get(week, history.get(str(week), []))
    return {str(x) for x in value} if isinstance(value, list) else set()


def _streak(key: str, week: int, history: dict[Any, Any]) -> int:
    """连续在榜期数（含本期）。上期不在榜则本期=1。

    list_history 只在本期 dm_sent 后写入，构建时历史里没有 week 这一项，
    因此从 week-1 往回数，再补上本期。
    """
    if key not in _history_keys(history, week - 1):
        return 1
    count = 1
    current = week - 1
    while key in _history_keys(history, current):
        count += 1
        current -= 1
    return count


def _streak_suffix(count: int) -> str:
    return f"（连续第{count}期在榜）" if count >= 2 else ""


def _history_map(history: dict[Any, Any] | None, week: int) -> dict[str, Any]:
    if not isinstance(history, dict):
        return {}
    value = history.get(week, history.get(str(week), {}))
    return value if isinstance(value, dict) else {}


def _compress_stale_rows(
    candidates: Sequence[dict[str, Any]],
    evidence_history: dict[Any, Any] | None,
    week: int,
) -> int:
    """连续 ≥2 期在榜且证据未变的行：违约证据列压成短句，不整段复读上周原话。

    是否“变”由 evidence_history 按行键记录的上期证据文本判定；
    GROUP_OVERRIDES 人工稿同样适用。
    """
    previous = _history_map(evidence_history, week - 1)
    if not previous:
        return 0
    compressed = 0
    for candidate in candidates:
        if int(candidate.get("streak") or 1) < 2:
            continue
        before = previous.get(candidate["key"])
        current = str(candidate.get("evidence_short") or candidate.get("evidence") or "").strip()
        if isinstance(before, str) and before.strip() and before.strip() == current:
            candidate["evidence_short"] = STALE_EVIDENCE_NOTE
            candidate["evidence_stale"] = True
            compressed += 1
    return compressed


def _list_changes(
    list_keys: Sequence[str],
    history: dict[Any, Any] | None,
    week: int,
) -> dict[str, Any]:
    """对比上期在榜行键，点名新进/移出；常驻行不点。"""
    previous = _history_keys(history or {}, week - 1)
    current = {str(key) for key in list_keys}
    if not previous:
        return {"new": [], "dropped": [], "baseline": False}
    return {
        "new": sorted(current - previous),
        "dropped": sorted(previous - current),
        "baseline": True,
    }


def _news_items(report: "Report") -> dict[str, str]:
    return {
        "review_scale": f"{len(report.recent_review_dates)}|{len(report.candidates)}",
        "exclusion": f"{len(report.flagged)}|{len(report.observations)}",
        "self_signal": "|".join(report.self_signal_names),
        "override": "|".join(report.override_groups),
    }


def _single_candidate(record: dict[str, Any], as_of: datetime, streak: int = 1) -> dict[str, Any]:
    source = text(record.get("信号源"))
    notes = follow(record)
    if "延迟披露" in source:
        evidence = "上海票据交易所 2026 年 9 月延迟披露名单在榜（连续 3 月以上未按期披露）"
    elif "票交所" in source:
        if "连续在榜" in notes:
            evidence = "上海票据交易所商票逾期名单连续两期在榜（2026 年 9 月、10 月）"
        else:
            evidence = "上海票据交易所商票逾期名单在榜"
            if "票交所202610" in text(record.get("案号")):
                evidence += "（2026 年 10 月《信用信息未披露名单》）"
    else:
        evidence = SRC_LABEL.get(source, source or "公开风险信号")
    review = latest_review(record)
    if review:
        match = re.search(r"执(\d+)/终(\d+)/失(\d+)/限(\d+)", review)
        if match:
            executed, finished, dishonest, limited = (int(match.group(i)) for i in range(1, 5))
            debt = f"现存：被执行{executed}/终本{finished}/失信{dishonest}/限高{limited}"
        else:
            debt = "现存无执行中案件" if any(x in review for x in ("清零", "现存0", "全0")) else "标签待复核"
        if "已全部了结" in review:
            evidence += "；历史执行记录已全部了结"
    else:
        snapshot = tag_snapshot(record)
        evidence += f"；{snapshot}"
        debt = snapshot if snapshot.startswith("现存") else "标签待复核"
    name = rec_name(record) + _streak_suffix(streak)
    return {
        "key": rec_name(record),
        "name": name,
        "kind": "single",
        "streak": streak,
        "evidence": evidence,
        "evidence_short": short_signal_text(record),
        "asset": "名下" + asset_text(record) if "暂无公开" not in asset_text(record) else asset_text(record),
        "asset_short": short_asset_text(record),
        "debt": debt,
        "window": "可触达",
        "action": "优先触达：核财产线索权属与执行案件现状（触达前必核程序现状）",
        "signal_date": signal_date(record),
        "qcc_name": rec_name(record),
        "qcc_label": short_label(rec_name(record)),
        "qcc_url": qcc_url(rec_name(record)),
        "group_affiliation": text(record.get("集团归属")),
        "note": "",
        "manual_snapshot": False,
    }


def _group_portrait(record: dict[str, Any]) -> str:
    match = re.search(r"集团(?:合计)?免费口径：([^｜|]+)", follow(record))
    if not match:
        return "成员个体负债待查"
    result = match.group(1).split("。本企业核验")[0].strip()
    result = re.sub(r"[、，]?线索\d+\+?条?", "", result)
    result = re.sub(r"[、，]?[^、，；]*出质\d+[^、，；]*", "", result)
    result = re.sub(r"[、，]?[^、，；]*处罚\d+[^、，；]*", "", result)
    result = re.sub(r"[、，]?司法案件\d+[^、，；]*", "", result)
    return result.strip("、， ").rstrip("；。") or "待评"


def _group_key(members: Sequence[dict[str, Any]], as_of: datetime) -> tuple[Any, ...]:
    scores = max(decayed_score(r, as_of) for r in members)
    with_tier = [r for r in members if tier(r)]
    value = (
        max((len(TIERS) - TIERS.index(tier(r)), estimate_for_sort(r) or 0) for r in with_tier)
        if with_tier
        else (-1, 0)
    )
    latest = max(signal_date(r) for r in members)
    return scores, value, latest


def build_report(
    records: Sequence[dict[str, Any]],
    as_of: datetime,
    history: dict[Any, Any] | None = None,
    evidence_history: dict[Any, Any] | None = None,
    news_history: dict[Any, Any] | None = None,
) -> Report:
    """纯函数：不读/写 list_history，不执行 lark，不提交任何状态。"""
    history = history or {}
    week, issue, run_id = make_run_id(as_of)
    stats_windows = Counter(text(r.get("窗口状态")) or "空" for r in records)
    stats = {"total": len(records), "win": dict(sorted(stats_windows.items()))}
    reviews = recent_review_dates(records, as_of)
    reach = [r for r in records if "可触达" in text(r.get("窗口状态"))]
    flagged_records = [r for r in reach if is_flagged(r)]
    reach_ok = [r for r in reach if not is_flagged(r)]

    groups: dict[str, list[dict[str, Any]]] = {}
    singles: list[dict[str, Any]] = []
    for record in reach_ok:
        affiliation = text(record.get("集团归属"))
        for group_name, mark in GROUP_MARKS:
            if mark in affiliation:
                groups.setdefault(group_name, []).append(record)
                break
        else:
            singles.append(record)

    # 新进池但未查核的月榜记录只进统计，不占名单行。
    singles = [
        r
        for r in singles
        if not (
            text(r.get("案号")).startswith("票交所202610")
            and not (isinstance(r.get("财产线索数"), (int, float)) and r.get("财产线索数"))
        )
    ]

    candidates: list[dict[str, Any]] = []
    group_watch: list[dict[str, str]] = []
    self_signals: list[dict[str, Any]] = []
    self_signal_names: list[str] = []
    override_groups: list[str] = []

    for group_name, _ in GROUP_MARKS:
        members = groups.get(group_name)
        if not members:
            continue
        members = sorted(members, key=lambda r: rank_record(r, as_of), reverse=True)
        top = members[0]
        count = len(members)
        override = GROUP_OVERRIDES.get(group_name)
        note = GROUP_NOTE.get(group_name, "")
        display = f"{group_name}（成员{count}家）"
        if override:
            qcc_name = override.get("qcc_name") or rec_name(top)
            candidate = {
                "key": group_name,
                "name": display + _streak_suffix(_streak(group_name, week, history)),
                "kind": "group",
                "streak": _streak(group_name, week, history),
                "evidence": override["why"],
                "evidence_short": override.get("evidence_short", override["why"]),
                "asset": override["asset"],
                "asset_short": override.get("asset_short", override["asset"]),
                "debt": override["debt"],
                "window": "可触达",
                "action": override["action"] + "（触达前必核程序现状）",
                "signal_date": max(signal_date(r) for r in members),
                "qcc_name": qcc_name,
                "qcc_label": override.get("qcc_label") or short_label(qcc_name),
                "qcc_url": qcc_url(qcc_name),
                "group_affiliation": group_name,
                "note": note,
                "manual_snapshot": True,
            }
            candidates.append((_group_key(members, as_of), candidate))
            override_groups.append(group_name)
            continue

        heavy = [r for r in members if decayed_score(r, as_of) >= 5]
        group_strong = len(heavy) >= 2
        with_asset = [r for r in members if has_asset(r)]
        if group_strong:
            evidence = (
                f"同一集团 {len(heavy)} 家成员集中出现风险记录"
                f"（信号日期 {signal_date(heavy[0])}），代表：{rec_name(top)}"
            )
        else:
            snapshot = tag_snapshot(top)
            if re.search(r"执[1-9]|失[1-9]|限[1-9]|终[1-9]", snapshot):
                evidence = f"母集团/成员带被执行、失信类标签，代表：{rec_name(top)}（{snapshot}）"
            else:
                evidence = f"同一集团 {count} 家成员反查入库，暂无重大司法风险记录"
        evidence_short = (
            f"{len(heavy)} 家成员集中出现风险记录；代表：{rec_name(top)}"
            if group_strong
            else evidence
        )
        if with_asset:
            verified = [r for r in with_asset if "免费口径" in follow(r)]
            asset_record = max(
                verified or with_asset,
                key=lambda r: (tier(r) is not None, estimate_for_sort(r) or 0),
            )
            asset = f"主体企业{rec_name(asset_record)}名下{asset_text(asset_record)}（集团内代表）"
            asset_short = f"主体{short_label(rec_name(asset_record))}：" + short_asset_text(asset_record, prefix="").lstrip()
            debt = _group_portrait(asset_record) if group_strong else "待评"
        else:
            asset_record = None
            asset = "集团资产线索归属深挖中（普通账号权限内暂无公开线索）"
            asset_short = "集团资产线索待查"
            debt = "待评"
        if group_strong:
            candidate = {
                "key": group_name,
                "name": display + _streak_suffix(_streak(group_name, week, history)),
                "kind": "group",
                "streak": _streak(group_name, week, history),
                "evidence": evidence,
                "evidence_short": evidence_short,
                "asset": asset,
                "asset_short": asset_short,
                "debt": debt,
                "window": "可触达",
                "action": "优先触达：谈集团层面预重整合作；成员逐户排产明细见 Base（触达前必核程序现状）",
                "signal_date": max(signal_date(r) for r in members),
                "qcc_name": rec_name(asset_record or top),
                "qcc_label": short_label(rec_name(asset_record or top)),
                "qcc_url": qcc_url(rec_name(asset_record or top)),
                "group_affiliation": group_name,
                "note": note,
                "manual_snapshot": False,
            }
            candidates.append((_group_key(members, as_of), candidate))
            continue

        best = max(with_asset, key=lambda r: estimate_for_sort(r) or 0) if with_asset else None
        estimate = estimate_for_sort(best) if best else None
        estimate_text = (
            f"主体企业{rec_name(best)}名下资产线索规模 {estimate:g} 亿"
            if best is not None and estimate is not None
            else "资产线索待逐批查核"
        )
        observation_text = (
            f"{display}：集团成员暂无重大司法风险记录，暂不主动接触——{estimate_text}，"
            "集团一旦出现司法风险信号即可升级触达（成员明细见 Base）"
        )
        if with_asset and heavy:
            own = max(heavy, key=lambda r: (tier(r) is not None, estimate_for_sort(r) or 0))
            self_signals.append(own)
            self_signal_names.append(rec_name(own))
            observation_text = (
                f"{display}：除{rec_name(own)}自身商票在榜外，集团成员暂无重大司法风险记录，"
                f"暂不主动接触——{estimate_text}，集团一旦出现司法风险信号即可升级触达（成员明细见 Base）"
            )
        group_watch.append(
            {
                "kind": "group_no_signal",
                "name": group_name,
                "label": display,
                "body": observation_text.split("：", 1)[1],
                "text": observation_text,
            }
        )

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    group_candidates = [candidate for _, candidate in candidates]

    # 无线索单条不占推荐行；自身有信号且已查有资产的集团成员回到同一三轴队列。
    single_pool = [r for r in singles if has_asset(r)] + self_signals
    single_pool = sorted(single_pool, key=lambda r: rank_record(r, as_of), reverse=True)
    slots = max(MAX_ROWS - len(group_candidates), 0)
    single_candidates = []
    for record in single_pool[:slots]:
        streak = _streak(rec_name(record), week, history)
        single_candidates.append(_single_candidate(record, as_of, streak))
    all_candidates = group_candidates + single_candidates

    flagged_obs = [
        {
            "kind": "flagged",
            "name": rec_name(r),
            "label": rec_name(r),
            "body": f"{flag_reasons(r)}，核实前视同待评、暂不进名单（见附录F数据口径说明）",
            "text": f"{rec_name(r)}：{flag_reasons(r)}，核实前视同待评、暂不进名单（见附录F数据口径说明）",
        }
        for r in flagged_records
    ]
    no_clue_obs = []
    seen = set()
    for record in sorted(singles, key=lambda r: rank_record(r, as_of), reverse=True):
        name = rec_name(record)
        if has_asset(record) or name in seen:
            continue
        seen.add(name)
        source = text(record.get("信号源"))
        source_text = "上海票据交易所商票逾期名单在榜" if "票交所" in source else SRC_LABEL.get(source, source)
        no_clue_obs.append(
            {
                "kind": "no_clue",
                "name": name,
                "label": name,
                "body": (
                    f"{source_text}，标签快照 {tag_snapshot(record)}，"
                    "普通账号权限内暂无公开财产线索——暂列名单外，待下批查数复核后再评估是否进入名单"
                ),
                "text": (
                    f"{name}：{source_text}，标签快照 {tag_snapshot(record)}，"
                    "普通账号权限内暂无公开财产线索——暂列名单外，待下批查数复核后再评估是否进入名单"
                ),
            }
        )
    observations = (flagged_obs[:3] + group_watch + flagged_obs[3:] + no_clue_obs)[:7]
    reviewed_count = sum(1 for r in records if "复核" in follow(r))
    closed_recent = []
    for record in records:
        checked = parse_date_value(record.get("查核日期"), as_of)
        if (
            "已关闭" in text(record.get("窗口状态"))
            and checked
            and as_of.date() - timedelta(days=6) <= checked <= as_of.date()
        ):
            note = text(record.get("跟进记录") or record.get("历史备注")) or "窗口状态已关闭"
            closed_recent.append(
                {"name": rec_name(record), "date": checked.isoformat(), "note": note[:240]}
            )
    list_keys = [c["key"] for c in all_candidates]
    stale_rows = _compress_stale_rows(all_candidates, evidence_history, week)
    changes = _list_changes(list_keys, history, week)
    report = Report(
        week=week,
        issue_date=issue,
        data_date=as_of.date().isoformat(),
        run_id=run_id,
        stats=stats,
        recent_review_dates=reviews,
        candidates=all_candidates,
        observations=observations,
        flagged=[{"name": rec_name(r), "reason": flag_reasons(r)} for r in flagged_records],
        self_signal_names=self_signal_names,
        override_groups=override_groups,
        reviewed_count=reviewed_count,
        list_keys=list_keys,
        closed_recent=closed_recent,
        list_changes=changes,
        stale_rows=stale_rows,
    )
    report.news_items = _news_items(report)
    previous_news = _history_map(news_history, week - 1)
    report.suppressed_news = {
        key for key, value in report.news_items.items() if previous_news.get(key) == value
    }
    return report


# ───────────────────────────── XML 与私聊摘要（纯渲染） ─────────────────────────────


def x(value: Any) -> str:
    return escape(str(value), {"\r": "", "\n": "<br/>"})


def render_summary(report: Report) -> str:
    """单行摘要：lark-cli 的 --text 含换行会切到 user 身份并要求
    im:message.send_as_user，单行才能稳定走 bot 私聊。"""
    windows = report.stats["win"]
    top_names = "、".join(c["name"].split("（连续第")[0] for c in report.candidates[:3]) or "本期无推荐行"
    parts = [
        f"【濒危企业信号周报 W{report.week}】",
        f"期号日期：{report.issue_date}；数据截至：{report.data_date}。",
        f"在库 {report.stats['total']} 条：可触达 {windows.get('可触达', 0)}｜"
        f"疑似关闭 {windows.get('疑似关闭', 0)}｜待核实 {windows.get('待核实', 0)}｜"
        f"已关闭 {windows.get('已关闭', 0)}。",
        f"本期推荐 {len(report.candidates)} 行，前三：{top_names}。",
    ]
    if report.override_groups:
        parts.append("口径提醒：本期引用 2026-11-18 集团人工快照，非实时事实，须复核。")
    parts.append("周报文档：{document_url}")
    parts.append(f"信号池 Base：{BASE_URL}")
    return " ".join(parts)


def collection_reminder(as_of: datetime) -> str:
    week, issue, _ = make_run_id(as_of)
    return (
        f"【濒危企业信号周报 W{week}｜{issue}】"
        "近7天无查核记录，采集层本周未跑，请检查。本期不生成空正式周报。 "
        f"信号池 Base：{BASE_URL}"
    )


def _xml_cell(tag: str, align: str, content: str) -> str:
    return f'<{tag} vertical-align="{align}"><p>{content}</p></{tag}>'


def _group_label_xml(label: str, *, bold_single: bool = True) -> str:
    match = re.match(r"^([^（]+)(.*)$", label)
    if match and "（成员" in label:
        return f"<b>{x(match.group(1))}</b>{x(match.group(2))}"
    return f"<b>{x(label)}</b>" if bold_single else x(label)


def _table_name_xml(candidate: dict[str, Any]) -> str:
    if candidate["kind"] == "group":
        return _group_label_xml(candidate["name"])
    return x(candidate["name"])


def render_xml(report: Report) -> str:
    """按已核验样板 ZG7fdUyoEow2OwxbTkWciWChnJu revision 37 渲染。"""
    windows = report.stats["win"]
    latest_check = report.recent_review_dates[-1][5:] if report.recent_review_dates else ""
    check_note = f"（{latest_check} 企查查复核确认现存状态）" if latest_check else ""
    closed_note = f"（本周新增关闭 {len(report.closed_recent)} 家，见附录G）" if report.closed_recent else ""
    stats_xml = (
        f"在库 <b>{report.stats['total']}</b> 条：可触达 <b>{windows.get('可触达', 0)}</b> ｜ "
        f"疑似关闭 <b>{windows.get('疑似关闭', 0)}</b> ｜ 待核实 <b>{windows.get('待核实', 0)}</b> ｜ "
        f"已关闭 <b>{windows.get('已关闭', 0)}</b>{closed_note}"
    )
    parts: list[str] = [
        f"<title>濒危企业信号周报 W{report.week}（{report.issue_date}）</title>",
        (
            f"<p>起草：牛宇坤（AI 协助）｜数据截至 {report.data_date}{check_note}｜"
            "全部明细见附录B 信号池 Base</p>"
        ),
        (
            '<callout background-color="rgb(240,244,255)" border-color="rgb(130,167,252)" emoji="📌">'
            "<p><b>本期名单怎么选的</b>：从公开渠道收集企业风险信号（商票逾期名单、司法记录、集团关联排查），"
            "选出\"名下有可查资产、且尚未进入破产程序\"的企业，按信号强弱和新鲜度排序取头部。</p>"
            f"<p><b>可触达</b>＝尚未进入破产程序，可以主动上门谈——下表 {len(report.candidates)} 家均为可触达企业；"
            "有资产但暂无风险信号的见「名单外重点观察」。速览表只看重点；每家的建议动作、完整证据与时机在「名单详情」逐条展开。</p>"
            "</callout>"
        ),
        f'<callout background-color="rgb(240,251,239)" border-color="rgb(142,224,133)" emoji="📊"><p>{stats_xml}</p></callout>',
    ]
    conclusions: list[tuple[str, str]] = []
    conclusions.append(
        (
            "review_scale",
            f"<li seq=\"auto\">近7天查核日期 {len(report.recent_review_dates)} 天（{x('、'.join(d[5:] for d in report.recent_review_dates))}）；"
            f"本期形成 {len(report.candidates)} 行推荐，首行即本期优先关注对象。</li>",
        )
    )
    top_names = "、".join(c["name"] for c in report.candidates[:2]) or "本期无推荐行"
    conclusions.append(
        (
            "",
            f"<li seq=\"auto\">优先关注<b>{x(top_names)}</b>：按信号强度、资产线索和新鲜度排序居前。</li>",
        )
    )
    conclusions.append(
        (
            "exclusion",
            f"<li seq=\"auto\">存疑排除 {len(report.flagged)} 家，名单外重点观察 {len(report.observations)} 条；存疑数据不按表面数字排序。</li>",
        )
    )
    if report.self_signal_names:
        conclusions.append(
            (
                "self_signal",
                f"<li seq=\"auto\">{x('、'.join(report.self_signal_names))}按企业自身在榜信号单列，不随所在集团留在观察段。</li>",
            )
        )
    if report.override_groups:
        conclusions.append(
            (
                "override",
                f"<li seq=\"auto\">{x('、'.join(report.override_groups))}引用 2026-11-18 人工快照，非实时事实，使用前必须复核。</li>",
            )
        )
    changes = report.list_changes or {}
    if changes.get("baseline"):
        new_keys = [str(k) for k in changes.get("new") or []]
        dropped = [str(k) for k in changes.get("dropped") or []]
        if new_keys or dropped:
            detail = []
            if new_keys:
                detail.append("新进 " + x("、".join(new_keys)))
            if dropped:
                detail.append("移出 " + x("、".join(dropped)))
            conclusions.append(
                ("", f"<li seq=\"auto\"><b>名单变动</b>：" + "；".join(detail) + "（常驻行不重复点名）。</li>")
            )
        else:
            conclusions.append(
                ("list_change", "<li seq=\"auto\"><b>名单变动</b>：与上期一致，无新进或移出。</li>")
            )
    parts.extend(["<h2>本周结论</h2>", "<ol>"])
    for key, html in conclusions:
        if key and key in report.suppressed_news:
            continue
        parts.append(html)
    parts.extend(["</ol>", "<h2>本周商机名单（速览）</h2>"])

    headers = ["企业/集团", "违约证据", "负债证据", "有什么产（资产线索）", "企查查"]
    parts.append(
        '<table><colgroup><col width="150"/><col width="235"/><col width="200"/><col width="150"/><col width="85"/></colgroup>'
        "<thead><tr>" + "".join(_xml_cell("th", "top", x(header)) for header in headers) + "</tr></thead><tbody>"
    )
    for candidate in report.candidates:
        cells = [
            _xml_cell("td", "middle", _table_name_xml(candidate)),
            _xml_cell("td", "middle", x(candidate.get("evidence_short") or candidate["evidence"])),
            _xml_cell("td", "middle", x(candidate["debt"])),
            _xml_cell("td", "middle", x(candidate.get("asset_short") or candidate["asset"])),
            _xml_cell(
                "td",
                "middle",
                f"<a href={quoteattr(candidate['qcc_url'])}>{x(candidate.get('qcc_label') or candidate['qcc_name'])}</a>",
            ),
        ]
        parts.append("<tr>" + "".join(cells) + "</tr>")
    if not report.candidates:
        parts.append('<tr><td colspan="5" vertical-align="middle"><p>本期无符合三问标准的推荐行</p></td></tr>')
    parts.append("</tbody></table>")
    group_links = "、".join(
        f"{c['key']}={c.get('qcc_label') or c['qcc_name']}" for c in report.candidates if c["kind"] == "group"
    )
    parts.append(
        f"<p>集团行链接指向主体企业{('（' + x(group_links) + '）') if group_links else ''}；各家<b>建议动作</b>与完整证据、时机见下方「名单详情」逐条展开。</p>"
    )

    parts.append(
        '<callout background-color="rgb(254,255,240)" border-color="rgb(255,242,88)" emoji="👀">'
        "<p><b>名单外重点观察</b>（不占名单行，只述事实）：</p>"
    )
    if report.observations:
        parts.append("<ul>")
        for item in report.observations:
            label = item.get("label") or item["name"]
            body = item.get("body") or item["text"].split("：", 1)[-1]
            parts.append(f"<li>{_group_label_xml(label)}：{x(body)}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p>本期无名单外重点观察条目。</p>")
    parts.append("</callout>")

    parts.append('<h2 folded="true">名单详情（逐家展开）</h2>')
    known_groups = {name for name, _ in GROUP_MARKS}
    for index, candidate in enumerate(report.candidates, 1):
        affiliation = candidate.get("group_affiliation", "")
        suffix = f"（{affiliation}成员）" if candidate["kind"] == "single" and affiliation in known_groups else ""
        parts.append(f'<h3 folded="true">{index}. {x(candidate["name"] + suffix)}</h3>')
        if candidate.get("note"):
            parts.append(f"<p>{x(candidate['note'])}——两家字并存是事实，非笔误。</p>")
        action = candidate["action"].replace("优先触达：", "优先触达——")
        parts.extend(
            [
                "<ul>",
                f"<li><b>信号</b>：{x(candidate['evidence'])}</li>",
                f"<li><b>资产</b>：{x(candidate['asset'])}</li>",
                f"<li><b>负债</b>：{x(candidate['debt'])}</li>",
                f"<li><b>时机</b>：信号日期 {x(candidate['signal_date'] or '待核')}；{x(candidate['window'])}，触达前仍须核程序现状。</li>",
                f"<li><b>建议动作</b>：{x(action)}</li>",
                "</ul>",
            ]
        )
        if candidate["manual_snapshot"]:
            parts.append(
                "<p><b>人工快照提醒：</b>本行行文引用 2026-11-18 人工快照，非实时事实，必须复核后再用于触达。</p>"
            )
    if not report.candidates:
        parts.append("<p>本期无可展开推荐企业。</p>")

    parts.extend(
        [
            '<h2 folded="true">附录</h2>',
            '<h3 folded="true">附录A 方法与口径</h3>',
            (
                "<p>库内每家企业按公开信号打综合分用于排序（商票在榜、被执行、失信等 12 类信号加权，按信号日期衰减重算），"
                "分数明细见 Base 每行「信号明细」；名单排序＝①信号强度 → ②同强度按资产体量（T1→T5，同档比数值；"
                "查核无线索次之，未查核最后——未查核≠无资产）→ ③再同按信号新鲜度。同集团只列一行；"
                "自身有在榜信号且已查有资产的成员按自身事实单列。衰减只影响排序，不写回 Base。</p>"
            ),
            (
                "<p><b>已知局限</b>：① 12 类信号源中目前仅 A 类（票交所名单、被执行类、集团反查联动）在产生数据，"
                "其余信号源接入后排序会变细；② 分数反映当前信号接入深度，不等于企业实际危险程度；"
                f"③ 资产数据为普通账号权限内可查口径，已逐家核实 {report.reviewed_count} 家/在库 {report.stats['total']} 家，覆盖持续扩大。</p>"
            ),
            '<h3 folded="true">附录B 信号池 Base</h3>',
            f"<bookmark name=\"信号池 Base（全部 {report.stats['total']} 条明细、分数构成、信号日期）\" href={quoteattr(BASE_URL)}/>",
            '<h3 folded="true">附录C 查数进度</h3>',
            (
                f"<p>每 3 天 09:30 一批、每次 ≤20 家（普通账号防风控，2026-11-26 用户定版）；累计逐家核实 {report.reviewed_count} 家。"
                "后续以财产线索为主信号逐批查核；中登网不脚本化，周报不依赖特殊账号权限。</p>"
            ),
            '<h3 folded="true">附录D 程序内跟踪</h3>',
            "<p>已进入破产程序的企业文书动态在库跟踪（仅作方法回测，不在商机名单）；触达前必核程序现状。</p>",
            '<h3 folded="true">附录E 经验规律</h3>',
            "<p>此前进入预重整程序的企业，进程序前普遍带被执行与失信记录——支撑本名单“司法记录密集＋尚未进入程序＝接触窗口”的判断；本名单不作企业风险定性。</p>",
            '<h3 folded="true">附录F 数据口径说明</h3>',
            "<ol>",
        ]
    )
    if report.flagged:
        parts.extend(
            f"<li seq=\"auto\">{x(item['name'])}：{x(item['reason'])}，核实前不参与名单排序。</li>"
            for item in report.flagged
        )
    else:
        parts.append("<li seq=\"auto\">本期未命中存疑排除规则。</li>")
    parts.extend(
        [
            (
                "<li seq=\"auto\">财产线索 999+ 条、预估 9999+ 亿均按企查查免费页封顶展示口径披露，不当作准确条数或真实上限；"
                "9999+ 亿在排序同档比较中按 T1 过线值 10 亿保守处理，正文仍保留原始页面口径。</li>"
            ),
            "</ol>",
            '<h3 folded="true">附录G 本周关闭</h3>',
        ]
    )
    if report.closed_recent:
        parts.extend(
            f"<p>{x(item['name'])}（查核日期 {x(item['date'])}）：{x(item['note'])}</p>"
            for item in report.closed_recent
        )
    else:
        parts.append("<p>本周无新增关闭记录。</p>")
    if report.override_groups:
        parts.extend(
            [
                '<h3 folded="true">附录H 人工快照复核</h3>',
                (
                    f"<p>{x('、'.join(report.override_groups))}使用 2026-11-18 人工快照，非实时事实，必须逐字段复核；"
                    "未复核前不得静默当作最新情况。</p>"
                ),
            ]
        )
    xml = "\n".join(parts)
    try:
        ET.fromstring("<root>" + xml + "</root>")
    except ET.ParseError as exc:
        raise WeeklyError(f"内部 XML 校验失败：{exc}") from exc
    return xml


def finalize_report(report: Report) -> Report:
    report.xml = render_xml(report)
    report.summary = render_summary(report)
    return report


# ───────────────────────────── fixture / Base 数据规整 ─────────────────────────────


def _normalize_named_record(raw: dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw.get("fields"), dict):
        record = dict(raw["fields"])
        if raw.get("record_id") is not None:
            record["record_id"] = raw["record_id"]
        return record
    return dict(raw)


def records_from_document(document: Any) -> tuple[list[dict[str, Any]], bool]:
    """兼容 shortcut 信封、旧 raw rows、fixture records 与 NDJSON 行对象。"""
    if isinstance(document, list):
        return [_normalize_named_record(r) for r in document], False
    if not isinstance(document, dict):
        raise WeeklyError("记录输入不是 JSON 对象或数组")
    payload = document.get("data", document)
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict) and "items" not in payload:
        payload = payload["data"]
    if isinstance(payload, list):
        return [_normalize_named_record(r) for r in payload], False
    if not isinstance(payload, dict):
        raise WeeklyError("记录输入缺少有效 data")
    has_more = bool(payload.get("has_more", False))
    fields = payload.get("fields") or payload.get("field_names")
    rows = payload.get("data")
    if isinstance(fields, list) and isinstance(rows, list):
        records = []
        for row in rows:
            if isinstance(row, list):
                if len(row) != len(fields):
                    raise WeeklyError("raw row 与 fields 长度不一致")
                records.append(dict(zip(fields, row)))
            else:
                records.append(_normalize_named_record(row))
        return records, has_more
    for key in ("items", "records"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return [_normalize_named_record(r) for r in rows], has_more
    if isinstance(rows, list):
        return [_normalize_named_record(r) for r in rows], has_more
    if isinstance(document.get("records"), list):
        return [_normalize_named_record(r) for r in document["records"]], False
    raise WeeklyError("无法识别记录输入结构")


def load_fixture(paths: Sequence[Path]) -> list[dict[str, Any]]:
    records = []
    for path in paths:
        raw = path.read_text(encoding="utf-8-sig")
        try:
            document = json.loads(raw)
            page, _ = records_from_document(document)
        except json.JSONDecodeError:
            page = []
            for line in raw.splitlines():
                if line.strip():
                    page.append(_normalize_named_record(json.loads(line)))
        records.extend(page)
    return records


# ───────────────────────────── 中央 lark 策略与执行 ─────────────────────────────


def _flag(args: Sequence[str], name: str) -> str | None:
    try:
        index = list(args).index(name)
    except ValueError:
        return None
    return args[index + 1] if index + 1 < len(args) else None


def validate_lark_args(args: Sequence[str], cfg: Config, *, online_readonly: bool) -> None:
    if len(args) < 2:
        raise LarkPolicyError("lark 命令缺少 service/operation")
    if "--profile" in args:
        raise LarkPolicyError("profile 只能由中央 run_lark 注入")
    command = (args[0], args[1])
    if online_readonly:
        if command[0] in ONLINE_READONLY_DENIED_SERVICES or (
            command[0] == "base" and command not in READ_COMMANDS
        ):
            raise LarkPolicyError(f"在线只读 dry-run 禁止写入：{command[0]} {command[1]}")
        if command not in READ_COMMANDS:
            raise LarkPolicyError(f"在线只读 dry-run 禁止：{command[0]} {command[1]}")
        return
    if command in READ_COMMANDS:
        return
    if command == DOC_COMMAND:
        if _flag(args, "--as") != "bot" or _flag(args, "--content") is None:
            raise LarkPolicyError("建文档仅允许 bot 且必须提供 content")
        return
    if command == DM_COMMAND:
        if (
            _flag(args, "--as") != "bot"
            or _flag(args, "--user-id") != cfg.open_id
            or "--chat-id" in args
            or "--idempotency-key" not in args
            or "--msg-type" in args
        ):
            raise LarkPolicyError("私聊仅允许固定 bot/open_id 与幂等键")
        return
    raise LarkPolicyError(f"非白名单命令：{command[0]} {command[1]}")


def lark_argv(args: Sequence[str], cfg: Config, *, online_readonly: bool) -> list[str]:
    validate_lark_args(args, cfg, online_readonly=online_readonly)
    return [cfg.lark_cli, "--profile", cfg.profile, *args]


def run_lark(
    args: Sequence[str],
    cfg: Config = Config(),
    *,
    online_readonly: bool = False,
    cwd: Path | None = None,
    process_runner: Callable[..., Any] = subprocess.run,
) -> LarkResult:
    """唯一真实 lark 入口：强制 profile，检查 exit code 与 ok==True。"""
    argv = lark_argv(args, cfg, online_readonly=online_readonly)
    env = os.environ.copy()
    env["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
    env["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"
    try:
        completed = process_runner(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            cwd=str(cwd) if cwd else None,
            env=env,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise LarkResultError("lark 调用超时（180 秒）") from exc
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    raw = stdout.strip() or stderr.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        raise LarkResultError(f"lark 返回非 JSON（exit={completed.returncode}）：{raw[:400]}") from exc
    if completed.returncode != 0:
        raise LarkResultError(f"lark exit={completed.returncode}：{raw[:500]}")
    if payload.get("ok") is not True:
        raise LarkResultError(f"lark ok!=true：{raw[:500]}")
    return LarkResult(payload=payload, argv=argv)


def base_args(cfg: Config, offset: int = 0) -> list[str]:
    return [
        "base",
        "+record-list",
        "--base-token",
        cfg.base_token,
        "--table-id",
        cfg.table_id,
        "--limit",
        str(PAGE_SIZE),
        "--offset",
        str(offset),
        "--json",
        "--as",
        "user",
    ]


def doc_args(xml_filename: str) -> list[str]:
    return [
        "docs",
        "+create",
        "--doc-format",
        "xml",
        "--content",
        "@" + xml_filename,
        "--as",
        "bot",
    ]


def dm_args(cfg: Config, message: str, run_id: str) -> list[str]:
    return [
        "im",
        "+messages-send",
        "--user-id",
        cfg.open_id,
        "--text",
        message,
        "--idempotency-key",
        run_id,
        "--as",
        "bot",
    ]


def fetch_pool_online(
    cfg: Config,
    *,
    dry_run: bool,
    process_runner: Callable[..., Any] = subprocess.run,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records = []
    commands = []
    offset = 0
    while True:
        args = base_args(cfg, offset)
        result = run_lark(args, cfg, online_readonly=dry_run, process_runner=process_runner)
        commands.append({"stage": "base_record_list", "executed": True, "argv": result.argv})
        page, has_more = records_from_document(result.payload)
        records.extend(page)
        if not has_more:
            break
        if not page:
            raise WeeklyError("Base has_more=true 但本页无记录，停止避免死循环")
        offset += PAGE_SIZE
        if offset > 100_000:
            raise WeeklyError("Base 分页超过安全上限")
    return records, commands


# ───────────────────────────── dry-run 输出 ─────────────────────────────


def _planned_command(stage: str, args: Sequence[str], cfg: Config) -> dict[str, Any]:
    return {
        "stage": stage,
        "executed": False,
        "argv": lark_argv(args, cfg, online_readonly=False),
    }


def dry_run_report(
    cfg: Config,
    as_of: datetime,
    *,
    fixture_paths: Sequence[Path] | None = None,
    online: bool = False,
    process_runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """不写 state、list_history、ledger、锁或发送状态。"""
    if online and fixture_paths:
        raise WeeklyError("在线 dry-run 与 fixture 互斥")
    if not online and not fixture_paths:
        raise WeeklyError("离线 dry-run 至少需要一个 --fixture")
    if online:
        records, commands = fetch_pool_online(cfg, dry_run=True, process_runner=process_runner)
    else:
        records = load_fixture(fixture_paths or [])
        commands = [{"stage": "base_record_list", "executed": False, "argv": lark_argv(base_args(cfg), cfg, online_readonly=True)}]
    week, issue, run_id = make_run_id(as_of)
    windows = Counter(text(r.get("窗口状态")) or "空" for r in records)
    common: dict[str, Any] = {
        "mode": "online_readonly" if online else "offline_fixture",
        "profile": cfg.profile,
        "run_id": run_id,
        "week": week,
        "issue_date": issue,
        "record_count": len(records),
        "window_distribution": dict(sorted(windows.items())),
        "recent_review_dates": recent_review_dates(records, as_of),
        "commands": commands,
        "intended_identity": {"base": "user", "docs": "bot", "dm": "bot", "open_id": cfg.open_id},
        "state_writes": False,
    }
    if not common["recent_review_dates"]:
        message = collection_reminder(as_of)
        common["report_kind"] = "collection_not_run_reminder"
        common["summary_preview"] = message
        common["commands"].append(_planned_command("dm_planned", dm_args(cfg, message, run_id), cfg))
        return common
    report = finalize_report(
        build_report(
            records,
            as_of,
            _read_only_history(cfg, LIST_HISTORY_FILE),
            _read_only_history(cfg, EVIDENCE_HISTORY_FILE),
            _read_only_history(cfg, NEWS_HISTORY_FILE),
        )
    )
    xml_filename = f"weekly_w{week}_{run_id}.xml"
    common.update(
        {
            "report_kind": "weekly_report",
            "candidate_count": len(report.candidates),
            "observation_count": len(report.observations),
            "manual_snapshot_groups": report.override_groups,
            "stale_rows": report.stale_rows,
            "list_changes": report.list_changes,
            "suppressed_news": sorted(report.suppressed_news),
            "xml_filename": xml_filename,
            "xml": report.xml,
            "summary_preview": report.summary.replace("{document_url}", "<docs +create 返回的 document.url>"),
        }
    )
    common["commands"].append(_planned_command("docs_create_planned", doc_args(xml_filename), cfg))
    common["commands"].append(
        _planned_command(
            "dm_planned",
            dm_args(cfg, common["summary_preview"], run_id),
            cfg,
        )
    )
    return common


# ───────────────────────────── ledger / 锁 / 状态提交 ─────────────────────────────


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _atomic_write_json(path: Path, value: Any) -> None:
    _atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WeeklyError(f"状态文件不可读或损坏：{path}") from exc


def _transition(ledger_path: Path, ledger: dict[str, Any], stage: str, **fields: Any) -> dict[str, Any]:
    allowed = {
        None: {"fetched"},
        "fetched": {"rendered", "dm_sent"},
        "rendered": {"doc_created"},
        "doc_created": {"permission_granted"},
        "permission_granted": {"dm_sent"},
        "dm_sent": set(),
    }
    previous = ledger.get("status")
    if stage not in allowed.get(previous, set()):
        raise WeeklyError(f"非法 ledger 迁移：{previous} → {stage}")
    ledger = dict(ledger)
    ledger.update(fields)
    ledger["status"] = stage
    ledger.setdefault("history", []).append({"stage": stage, "at": now_shanghai().isoformat()})
    _atomic_write_json(ledger_path, ledger)
    return ledger


def _read_only_history(cfg: Config, filename: str) -> Any:
    """dry-run 与 execute 共用的只读历史加载；缺失或损坏视为空，不写盘。"""
    path = cfg.state_dir / filename
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _commit_list_history(cfg: Config, week: int, keys: Sequence[str]) -> None:
    """唯一 list_history 提交点；dry-run 永不调用。"""
    path = cfg.state_dir / LIST_HISTORY_FILE
    history = _load_json(path, {}) or {}
    history[str(week)] = list(keys)
    history = {
        str(w): history[str(w)]
        for w in sorted((int(k) for k in history), reverse=True)
        if w > week - 12
    }
    _atomic_write_json(path, history)


def _commit_evidence_history(cfg: Config, week: int, evidence_map: dict[str, str]) -> None:
    """记录本期每行证据文本，供下期判断「证据是否变化」。dry-run 永不调用。"""
    path = cfg.state_dir / EVIDENCE_HISTORY_FILE
    history = _load_json(path, {}) or {}
    history[str(week)] = {str(k): str(v) for k, v in evidence_map.items()}
    history = {
        str(w): history[str(w)]
        for w in sorted((int(k) for k in history), reverse=True)
        if w > week - 12
    }
    _atomic_write_json(path, history)


def _commit_news_history(cfg: Config, week: int, news_items: dict[str, str]) -> None:
    """记录本期各类结论口径，供下期「只说新事」比较。dry-run 永不调用。"""
    path = cfg.state_dir / NEWS_HISTORY_FILE
    history = _load_json(path, {}) or {}
    history[str(week)] = {str(k): str(v) for k, v in news_items.items()}
    history = {
        str(w): history[str(w)]
        for w in sorted((int(k) for k in history), reverse=True)
        if w > week - 3
    }
    _atomic_write_json(path, history)


def _commit_week_histories(cfg: Config, week: int, ledger: dict[str, Any]) -> None:
    """同一周只提交一次三份历史；重复发送不改写当周的对比口径。"""
    if str(week) in (_read_only_history(cfg, LIST_HISTORY_FILE) or {}):
        return
    _commit_list_history(cfg, week, ledger.get("list_keys", []))
    _commit_evidence_history(cfg, week, ledger.get("evidence_map") or {})
    _commit_news_history(cfg, week, ledger.get("news_items") or {})


class ProcessLock:
    def __init__(self, path: Path):
        self.path = path
        self.handle: Any = None

    def __enter__(self) -> "ProcessLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        if self.handle.tell() == 0:
            self.handle.write(b"0")
            self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as exc:
            self.handle.close()
            self.handle = None
            raise WeeklyError(f"另一周报进程持有锁：{self.path}") from exc
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.handle is None:
            return
        self.handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        self.handle.close()
        self.handle = None


def _document_parts(payload: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    data = payload.get("data", {})
    document = data.get("document", {}) if isinstance(data, dict) else {}
    url = document.get("url")
    token = document.get("document_id") or document.get("token")
    grant = (
        data.get("permission_grant")
        or document.get("permission_grant")
        or payload.get("permission_grant")
        or {}
    )
    if not url or not token:
        raise WeeklyError("docs +create 缺少 document.url/document_id")
    return str(url), str(token), grant


def _message_id(payload: dict[str, Any]) -> str:
    data = payload.get("data", {})
    message_id = data.get("message_id") if isinstance(data, dict) else None
    if not message_id:
        raise WeeklyError("im +messages-send 未返回 message_id")
    return str(message_id)


def _send_dm(
    cfg: Config,
    message: str,
    idempotency_key: str,
    process_runner: Callable[..., Any],
) -> str:
    """私聊必须用本次账本唯一键：计划任务用当周 run_id，一次性运行用每次的账本名。"""
    result = run_lark(dm_args(cfg, message, idempotency_key), cfg, process_runner=process_runner)
    return _message_id(result.payload)


def resolve_trigger(as_of: datetime, mode: str = "auto") -> str:
    """判断本次执行是计划触发还是一次性手动运行。

    DSH 的「立即运行」与计划投递使用同一条 prompt，runner 无法从参数得知来源，
    因此按触发时刻判断：落在周四 16:00 ± 容差内＝计划任务，否则＝一次性运行。
    显式传入 scheduled/adhoc 时以显式值为准。
    """
    if mode in ("scheduled", "adhoc"):
        return mode
    if mode != "auto":
        raise WeeklyError(f"未知触发模式：{mode}")
    local = as_of.astimezone(TZ)
    if local.weekday() != SCHEDULE_WEEKDAY:
        return "adhoc"
    minutes = local.hour * 60 + local.minute
    slot = SCHEDULE_HOUR * 60 + SCHEDULE_MINUTE
    return "scheduled" if abs(minutes - slot) <= SCHEDULE_TOLERANCE_MIN else "adhoc"


def execute_weekly(
    cfg: Config,
    as_of: datetime,
    *,
    mode: str = "auto",
    process_runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """真实执行路径；本实现任务的测试只用假 process_runner。"""
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    artifacts = cfg.state_dir / "artifacts"
    ledgers = cfg.state_dir / "ledger"
    trigger = resolve_trigger(as_of, mode)
    adhoc = trigger == "adhoc"
    with ProcessLock(cfg.state_dir / "weekly_local.lock"):
        week, issue, run_id = make_run_id(as_of)
        # 2026-11-26 定版：本期已发送过也允许重复发送。已完成的账本不再复用——
        # 计划任务顺延 --r2/--r3，一次性运行按秒编号再顺延 -2/-3；
        # 只有未完成（中断）的账本会被恢复，避免半途重来多建文档。
        if adhoc:
            base = f"{run_id}--adhoc-{as_of.astimezone(TZ):%Y%m%d-%H%M%S}.json"
        else:
            base = f"{run_id}.json"
        attempt = 1
        while True:
            if attempt == 1:
                ledger_name = base
            elif adhoc:
                ledger_name = f"{base[: -len('.json')]}-{attempt}.json"
            else:
                ledger_name = f"{run_id}--r{attempt}.json"
            ledger_path = ledgers / ledger_name
            existing = _load_json(ledger_path, None)
            if existing is None or existing.get("status") != "dm_sent":
                break
            attempt += 1
        # 私聊幂等键必须按次唯一，否则同一键会被飞书去重，重复发送实际发不出去。
        # 计划任务首次仍沿用当周 run_id。
        dm_key = ledger_name[: -len(".json")]
        ledger = _load_json(ledger_path, None)
        if ledger and (ledger.get("week") != week or ledger.get("issue_date") != issue):
            raise WeeklyError("ledger 期号不匹配")
        # 账本名选取已保证不会拿到 dm_sent 的账本（重复发送另起一次），
        # 这里只剩未完成的账本用于续跑。
        ledger = ledger or {
            "run_id": run_id,
            "week": week,
            "issue_date": issue,
            "trigger": trigger,
            "profile": cfg.profile,
            "open_id": cfg.open_id,
            "history": [],
        }

        # doc_created 后绝不重建文档；授权失败只能人工处理后恢复。
        if ledger.get("status") == "doc_created":
            grant = ledger.get("permission_grant") or {}
            if grant.get("status") != "granted":
                raise PermissionGrantError(
                    f"文档已创建但 permission_grant={grant.get('status') or 'missing'}；未发送私聊：{ledger.get('document_url')}"
                )
            ledger = _transition(ledger_path, ledger, "permission_granted")

        if ledger.get("status") != "permission_granted":
            if ledger.get("status") == "rendered":
                if ledger.get("doc_create_attempted"):
                    raise WeeklyError(
                        "上次 docs +create 结果未写入 ledger，为避免重复文档已停止；请人工核查既有文档和 ledger"
                    )
                xml_path = artifacts / ledger["xml_filename"]
                if not xml_path.is_file():
                    raise WeeklyError(f"rendered ledger 对应 XML 缺失：{xml_path}")
                summary = ledger["summary"]
                list_keys = ledger.get("list_keys", [])
                report_kind = ledger.get("report_kind", "weekly_report")
            else:
                if ledger.get("status") == "fetched":
                    snapshot = artifacts / ledger["snapshot_filename"]
                    records = load_fixture([snapshot])
                else:
                    records, _ = fetch_pool_online(cfg, dry_run=False, process_runner=process_runner)
                    snapshot_filename = f"records_{dm_key}.json"
                    _atomic_write_json(artifacts / snapshot_filename, {"records": records})
                    ledger = _transition(ledger_path, ledger, "fetched", snapshot_filename=snapshot_filename)
                if not recent_review_dates(records, as_of):
                    message = collection_reminder(as_of)
                    message_id = _send_dm(cfg, message, dm_key, process_runner)
                    ledger = _transition(
                        ledger_path,
                        ledger,
                        "dm_sent",
                        report_kind="collection_not_run_reminder",
                        message_id=message_id,
                        summary=message,
                    )
                    return {
                        "result": "collection_not_run_reminder_sent",
                        "trigger": trigger,
                        "run_id": run_id,
                        "week": week,
                        "message_id": message_id,
                    }
                report = finalize_report(
                    build_report(
                        records,
                        as_of,
                        _read_only_history(cfg, LIST_HISTORY_FILE),
                        _read_only_history(cfg, EVIDENCE_HISTORY_FILE),
                        _read_only_history(cfg, NEWS_HISTORY_FILE),
                    )
                )
                xml_filename = f"weekly_w{week}_{dm_key}.xml"
                _atomic_write_text(artifacts / xml_filename, report.xml + "\n")
                summary = report.summary
                list_keys = report.list_keys
                report_kind = "weekly_report"
                ledger = _transition(
                    ledger_path,
                    ledger,
                    "rendered",
                    report_kind=report_kind,
                    xml_filename=xml_filename,
                    summary=summary,
                    list_keys=list_keys,
                    candidate_count=len(report.candidates),
                    manual_snapshot_groups=report.override_groups,
                    evidence_map={
                        c["key"]: str(c.get("evidence_short") or c.get("evidence") or "")
                        for c in report.candidates
                    },
                    news_items=dict(report.news_items or {}),
                )
            # docs +create 没有幂等键：先落 attempt，崩溃后宁可人工核查也不盲目重建。
            ledger = dict(ledger)
            ledger["doc_create_attempted"] = True
            _atomic_write_json(ledger_path, ledger)
            result = run_lark(
                doc_args(ledger["xml_filename"]),
                cfg,
                cwd=artifacts,
                process_runner=process_runner,
            )
            url, token, grant = _document_parts(result.payload)
            ledger = _transition(
                ledger_path,
                ledger,
                "doc_created",
                document_url=url,
                document_id=token,
                permission_grant=grant,
            )
            if grant.get("status") != "granted":
                raise PermissionGrantError(
                    f"文档已创建但 permission_grant={grant.get('status') or 'missing'}；未发送私聊：{url}"
                )
            ledger = _transition(ledger_path, ledger, "permission_granted")
        else:
            summary = ledger["summary"]

        message = summary.replace("{document_url}", ledger["document_url"])
        message_id = _send_dm(cfg, message, dm_key, process_runner)
        ledger = _transition(ledger_path, ledger, "dm_sent", message_id=message_id)
        # 一次性运行不推进三份历史，避免占用当周、影响随后的计划任务。
        # 计划任务同一周只提交一次：重复发送再建文档、再发私聊，但不改写当周的对比口径。
        if ledger.get("report_kind") == "weekly_report" and not adhoc:
            _commit_week_histories(cfg, week, ledger)
        return {
            "result": "weekly_report_sent",
            "trigger": trigger,
            "run_id": run_id,
            "week": week,
            "document_url": ledger["document_url"],
            "message_id": message_id,
        }


# ───────────────────────────── CLI ─────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="本地 W 系列濒危周报 runner")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--execute", action="store_true", help="真实读取 Base、建文档并私聊；有状态且可恢复")
    mode.add_argument("--dry-run", choices=("offline", "online"), help="离线 fixture 或在线只读")
    parser.add_argument("--fixture", action="append", type=Path, help="离线 JSON/NDJSON，可重复传多页")
    parser.add_argument("--as-of", help="ISO 日期/时间；默认当前 Asia/Shanghai")
    parser.add_argument(
        "--trigger",
        choices=("auto", "scheduled", "adhoc"),
        default="auto",
        help="auto=按时刻判断（周四16:00±30分为计划任务，其余为一次性运行）",
    )
    parser.add_argument("--state-dir", type=Path, default=STATE_DIR, help="真实执行状态目录；dry-run 不使用")
    parser.add_argument("--lark-cli", default=LARK_CLI)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = Config(lark_cli=args.lark_cli, state_dir=args.state_dir)
    try:
        as_of = parse_as_of(args.as_of)
        if args.dry_run:
            result = dry_run_report(
                cfg,
                as_of,
                fixture_paths=args.fixture,
                online=args.dry_run == "online",
            )
        else:
            if args.fixture:
                raise WeeklyError("--execute 不接受 fixture；离线验证请用 --dry-run offline")
            result = execute_weekly(cfg, as_of, mode=args.trigger)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (WeeklyError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
