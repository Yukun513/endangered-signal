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
import math
import os
import re
import shutil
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

try:
    from runtime import runtime_config  # 仓库公开后 token 走 state/runtime.json
except ImportError:  # 允许包内相对导入
    from .runtime import runtime_config  # type: ignore

_RT = runtime_config()

BASE_DIR = Path(__file__).resolve().parent
_LARK_DEFAULT = shutil.which("lark-cli.cmd") or shutil.which("lark-cli") or "lark-cli"
LARK_CLI = _RT.get("lark_cli_cmd") or _LARK_DEFAULT
PROFILE = "claude-app"
BASE_TOKEN = _RT["base_token"]
TABLE_ID = _RT["tbl_pool"]
OPEN_ID = _RT["notify_user_id"]
STATE_DIR = BASE_DIR / "state"
LIST_HISTORY_FILE = "list_history.json"
EVIDENCE_HISTORY_FILE = "evidence_history.json"
NEWS_HISTORY_FILE = "news_history.json"
# 2026-12-09 用户定版：违约证据列每期都写全，不再压成「证据同上期，明细见 Base」。
# 读者拿到的是单独一期文档，看不到"上期"；一句「同上期」等于把该列留空。
# 常量保留仅作历史文案识别，渲染层不再使用。
STALE_EVIDENCE_NOTE = "证据同上期，明细见 Base"
# 2026-12-03 定版：上期对比基线以「上一次真正发给用户的稿件」为准（last_sent.json），
# 不再按周取历史——同周重发（--r2）时历史只提交第一次，会把没人看过的草稿当上期。
LAST_SENT_FILE = "last_sent.json"
# 2026-12-08 新增：项目资料索引（台账项目 + 【1、项目信息】文件夹），由 project_index.py 离线抓取。
# 用它回答「名单里这家公司我们以前是不是做过」，只读缓存、出报告时不打飞书；结果只喂正文那节，不进附录。
PROJECT_INDEX_FILE = "project_index.json"
# 排序第四轴（新鲜度）：把本周真发生的变化推上来，让长期无变化的常驻行沉下去。
# 2026-12-07 定版：总分尺度改为 0–100，bonus 按同比例放大 10 倍（等效强度不变）。
FRESH_SIGNAL_BONUS = 4.0      # 本期新查核且带司法信号
EVIDENCE_CHANGED_BONUS = 3.0  # 本期证据/标签有变化
# 交叉命中：≥2 个独立来源（票交所/欠税/执行/破产网）指向同一家企业。
# 2026-12-22 用户定版。与上面两项不同，它是**持续状态**而非本期事件，故可叠加。
# 取 3.0 与「证据有变化」同量级：足以在名单里被看见，又不至于压过风险分本身。
CROSS_HIT_BONUS = 3.0

# ────────────── 地域闸门（2026-12-22 用户定版：只要川渝）──────────────
# 现实约束：表01 **没有地域字段**，登记信息里也没有省市区。唯一可靠的线索是
# 企业名称里的行政区划（"四川XX" / "成都XX" / "重庆XX" / "奉节县XX"）。
# 这个判断必然是**不完整**的：名称不含地名的（如"朗基地产集团"）无法归类。
#
# 因此策略是「宁可放过、不可错杀」：
#   · 名称命中川渝地名 → 认定在川渝
#   · 名称明确命中外省地名 → 认定在外地
#   · 两者都不命中（无地名）→ **放行**，不因判不出就砍掉
# 判不出的放行是有意的：错杀一个真商机的代价，远大于多留一个外省企业。
TARGET_REGION_MARKS = (
    # 四川：省名 + 地级市/州 + 常见区县
    "四川", "成都", "绵阳", "德阳", "宜宾", "泸州", "南充", "乐山", "眉山",
    "遂宁", "内江", "自贡", "达州", "广安", "巴中", "雅安", "资阳", "广元",
    "攀枝花", "凉山", "阿坝", "甘孜", "简阳", "都江堰", "彭州", "崇州",
    "邛崃", "江油", "什邡", "广汉", "峨眉", "阆中", "射洪", "仁寿",
    "奉节", "万州", "涪陵", "永川", "合川", "江津", "綦江", "大足",
    "璧山", "铜梁", "潼南", "荣昌", "开州", "梁平", "垫江", "忠县",
    # 重庆其余区县（2026-12-22 补：武隆漏列曾误杀一家真实的重庆分公司）
    "武隆", "黔江", "长寿", "南川", "丰都", "城口", "巫溪", "巫山",
    "云阳", "石柱", "秀山", "酉阳", "彭水", "万盛", "双桥",
    # 四川其余区县（高频出现在企业名里的）
    "金堂", "新津", "蒲江", "大邑", "泸县", "合江", "叙永", "古蔺",
    "中江", "罗江", "三台", "盐亭", "梓潼", "北川", "平武",
    "苍溪", "剑阁", "旺苍", "青川", "蓬溪", "大英", "威远", "资中",
    "犍为", "井研", "夹江", "沐川", "峨边", "马边",
    "南部", "营山", "蓬安", "仪陇", "西充", "洪雅", "丹棱", "青神",
    "高县", "珙县", "筠连", "兴文", "屏山", "长宁",
    "岳池", "武胜", "邻水", "宣汉", "开江", "大竹", "渠县",
    "南江", "通江", "平昌", "安岳", "乐至", "石棉", "天全", "芦山", "宝兴",
    # 重庆：直辖市名 + 市辖区县
    "重庆", "渝", "两江新区", "西部科学城",
)
# 明确的外省地名。只列在建企业名里高频出现的，不求全——漏掉的会落到「无地名→放行」。
OTHER_REGION_MARKS = (
    "北京", "上海", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "广西", "海南", "贵州", "云南", "西藏", "陕西", "甘肃", "青海",
    "宁夏", "新疆", "香港", "澳门", "台湾",
    "宁波", "深圳", "广州", "杭州", "南京", "苏州", "武汉", "西安", "郑州",
    "济南", "青岛", "合肥", "长沙", "福州", "厦门", "昆明", "贵阳", "南宁",
    "石家庄", "太原", "沈阳", "大连", "长春", "哈尔滨", "南昌", "兰州",
    "佛山", "东莞", "珠海", "无锡", "常州", "温州", "绍兴", "嘉兴",
)


def _is_group_member(record: dict[str, Any]) -> bool:
    """是否属于某个已知集团（GROUP_MARKS 命中「集团归属」）。

    集团成员不受地域闸门约束：母体注册地常在外省（宁波、深圳、上海），
    它的价值是判断风险，不是拿来接触的。见地域闸门处的说明。
    """
    affiliation = text(record.get("集团归属"))
    return any(mark in affiliation for _, mark in GROUP_MARKS)
STALE_PENALTIES = ((5, 5.0), (3, 3.0))  # 连续在榜且无变化：≥5 期 −5、≥3 期 −3
REVIEW_WINDOW_DAYS = 6        # 本期窗口：含当日回溯 7 天
# 计划触发槽位：周四 16:00（Asia/Shanghai）。落在容差窗口内才视为计划任务；
# 其他时刻执行（例如界面上的「立即运行」）视为一次性手动运行，使用独立账本，
# 不占用当周，也不推进名单/证据/结论三份历史，因而不影响既定的自动化任务。
SCHEDULE_WEEKDAY = 3          # Monday=0 → Thursday
SCHEDULE_HOUR = 16
SCHEDULE_MINUTE = 0
SCHEDULE_TOLERANCE_MIN = 30
BASE_URL = (
    f"https://{_RT['tenant_domain']}/base/{BASE_TOKEN}?table={TABLE_ID}"
)
TZ_NAME = "Asia/Shanghai"
TZ = timezone(timedelta(hours=8), name=TZ_NAME)
ORIGIN = datetime(2026, 10, 24, tzinfo=TZ)
PAGE_SIZE = 200
# 2026-12-07 定版：名单 10 行，由「在跟行 + 本期新面孔」组成，不允许一周一周复读同一批。
MAX_ROWS = 10
NEW_FACE_SLOTS = 3      # 每期至少换进 3 行新面孔
# 冷却期 6 期，不是 2 期。2 期会退化成「同一批人进进出出」：第 N 期落榜的 3 家，
# 第 N+1、N+2 期被冷却挡住，第 N+3 期又能当新面孔回来，于是名单在第 N、N+1、N+2
# 三套之间无限循环——表面上每周都换人，实际读者看到的是同一批面孔来回横跳。
# 顺序模拟 8 期：冷却 2 期只产出 5 种名单组合、累计 16 家企业；冷却 6 期产出 8 种、
# 累计 30 家。冷却期至少要大于「一轮轮换的周数」，否则永远在闭环里打转。
NEW_FACE_COOLDOWN = 6
NEW_FACE_TAG = "（本期新面孔）"
# 2026-12-09 定版（用户要求）：界面上点「立即运行」只是预览，不推进对比基线，
# 所以私聊里必须能一眼看出这不是周四那一版，否则用户会以为本周周报已经发过。
PREVIEW_PREFIX = "【预览·不动名单】"
# 2026-12-07 用户定版「3 集团行 + 7 公司行」：集团行上限 3。集团行是聚合信号，
# 一行代表 20–30 家成员，超过 3 行就会把可联系的单家主体挤出名单。
GROUP_ROW_CAP = 3
# 2026-12-09 定版：观察行上限从 8 提到 10。破产申请这类「直接推翻可触达」的硬事实
# 排在存疑行前面，不能再被前面几条挤掉——一条观察行换来的是一次白跑，宁可多两行。
MAX_OBSERVATIONS = 10
# 2026-12-07 用户定版「零司法信号不进名单」：被执行/终本/失信/限高四项全 0 的候选，
# 光靠资产分＋票交所逾期就能排进前十。但零诉讼不是预重整窗口——商票刚逾期、还没进入
# 司法程序，这时候去谈预重整没有着力点。这类一律转「名单外重点观察」，
# 等真出现司法信号再自动回到名单。门槛按原始司法点数判，不看软饱和后的占比。
JUDICIAL_GATE = 0.0
# 2026-12-09 用户定版「纳入」：查核记录里「破产申请 N 起」且 N>0 的，不再按「可触达」列名。
# 「可触达」的前提是还没进破产程序——破产一旦受理，谈的对手变成管理人、处置节奏由法院和
# 债权人会议决定，这时候按普通债权上门谈是白跑。只报数不下结论：页面写的是「破产申请」，
# 不是「已受理」，所以口径是先核破产审查案号与受理裁定，已受理的转程序内跟踪。
BANKRUPTCY_RE = re.compile(r"破产(?:申请|审查案件|案件|审查)\s*[:：]?\s*(\d+)")
TIERS = ["T1", "T2", "T3", "T4", "T5"]
# 2026-12-07 定版：总分 = 100 × (信号新鲜度×0.30 + 资产体量×0.35 + 司法压力×0.35)。
# 三项各自归一化到 0~1 后加权求和，分数连续可比；旧口径是字典序逐轴 PK，
# 第一轴（衰减分）几乎处处相等，后两轴根本没有机会生效。
TOTAL_WEIGHTS = (0.30, 0.35, 0.35)
TIER_VALUE = {"T1": 1.0, "T2": 0.8, "T3": 0.6, "T4": 0.4, "T5": 0.2}
# 待评档：未查核 ≠ 无资产，但也不能压过任何已核档，故取在 T5(0.2) 与 T4(0.4) 之间。
PENDING_TIER_VALUE = 0.35
# 司法压力软饱和：x/(x+K)。用 x 而非 log10(x) 是因为 log 会把头部全部顶到 1.0，
# 执29终144失29限218 与 执14终68失26限142 就再也分不出高低。
JUDICIAL_K = 100.0
JUDICIAL_WEIGHTS = {"executed": 2.0, "finished": 1.0, "dishonest": 4.0, "limited": 0.3}
# 司法标签的计数写法固定为「执x12／终x3／失x0／限x5」。分隔符可能写成半角 x、大写 X
# 或全角 ×（从企查查页面复制时三种都见过），三种都认。但分隔符必须存在——
# 放开成「执12」会把正文散段里的历史口径（如「执行中案件执25」）误读成当期压力。
JUDICIAL_SEP = "[xX×]"
JUDICIAL_COUNT_KEYS = ("执", "终", "失", "限")
JUDICIAL_ANY_RE = "[执终失限][xX×][0-9]+"
# 「写了数字却对不上标准写法」的嫌疑：用来把「解析失败悄悄变成 0 司法压力」
# 暴露成报告里的一行，而不是无声降分。
JUDICIAL_SUSPICIOUS_RE = "[执终失限][^xX×0-9]{0,3}[0-9]+"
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
    # 2026-12-03 新增：本期变化模型（变化优先，快照其次）
    delta: dict[str, Any] = field(default_factory=dict)
    short_mode: bool = False
    reviewed_this_week: list[dict[str, str]] = field(default_factory=list)
    prior_document_url: str = ""
    digests: dict[str, dict[str, Any]] = field(default_factory=dict)
    evidence_map: dict[str, str] = field(default_factory=dict)
    new_signal_rows: list[dict[str, Any]] = field(default_factory=list)
    # 2026-12-07 新增：司法标签写了数字却解析不出来的企业。它们会被当成 0 司法压力，
    # 属于「无声降分」，必须在报告里露出来，否则没人知道自己的数据格式没被认。
    unparsed_judicial: list[str] = field(default_factory=list)
    # 2026-12-08 新增：名单里此前做过项目的企业（台账登记过、云文档里有旧卷）。
    # 只作为附录提示「不是新客户」，不代表旧项目的债权状态今天仍然成立。
    prior_projects: list[dict[str, Any]] = field(default_factory=list)
    # 2026-12-10 新增：名单里的房企要回答「他爹是谁」「开发过什么」（业务负责人 12-09 要求）。
    # 事实来自企查查实控人/股东/国有土地受让，预先核对进 state/realestate_facts.json。
    realestate: list[dict[str, Any]] = field(default_factory=list)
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


def in_target_region(record: dict[str, Any]) -> bool:
    """企业是否在川渝。判不出（名称无地名）时返回 True，即放行。

    为什么要放行而不是排除：表01 没有地域字段，「只要川渝」只能靠名称里的
    行政区划推断，必然有盲区（"朗基地产集团"这类不含地名的判不出来）。
    错杀一个真商机的损失，大于多留一个外省企业的成本。判不出就留。

    分公司要特殊处理（2026-12-22 修）：名称形如
    「福建中宏达建设发展有限公司武隆分公司」，前面是母体注册地、后面才是
    实际经营地。业务半径看的是**分公司所在地**，不是母体在哪注册。
    所以先剥掉「XX分公司」里的 XX 单独判断，命中川渝就放行。
    """
    name = rec_name(record) or ""

    # 分公司：取「分公司/办事处/项目部」之前的地名作为经营地。武隆属重庆 → 放行。
    # 必须匹配完整「分公司」而非单字「分」，避免「股份有限公司北京分公司」误命中前面的「股份」。
    m = re.search(r"([\u4e00-\u9fa5]{2,8})(?:分公司|办事处|项目部)", name)
    if m:
        branch = m.group(1)
        if any(mark in branch for mark in TARGET_REGION_MARKS):
            return True
        if any(mark in branch for mark in OTHER_REGION_MARKS):
            return False

    if any(mark in name for mark in TARGET_REGION_MARKS):
        return True
    if any(mark in name for mark in OTHER_REGION_MARKS):
        return False
    return True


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


def decay_date(record: dict[str, Any], as_of: datetime) -> date | None:
    """衰减起点：优先「查核日期」，没有才退回「信号日期」。

    2026-12-07 用户定版：按查核日期算，不按入池时间，也不按信号日期。
    原因：票交所月榜是月更，同一批 236 家企业的信号日期全都写成发布日
    （202610 月榜 → 一律 11-13），衰减速度完全相同、横向差值为零，
    等于每周只做一个无差别折扣；查核日期是我们真正「碰过这家企业」的日子，
    才反映信息的新鲜度。

    两项都没有时返回 None —— 调用方按「无衰减依据」处理，不猜。
    """
    for field in ("查核日期", "信号日期"):
        parsed = parse_date_value(record.get(field), as_of)
        if parsed:
            return parsed
    return None


def decayed_score(record: dict[str, Any], as_of: datetime) -> float:
    stored = record.get("综合分")
    stored = float(stored) if isinstance(stored, (int, float)) else -1.0
    _, base, half_life = decayed_parts(record)
    if base is None or half_life is None:
        return stored
    parsed = decay_date(record, as_of)
    if not parsed:
        return stored
    days = (as_of.date() - parsed).days
    window = text(record.get("窗口状态"))
    coefficient = next((v for key, v in WIN_W.items() if key in window), 1.0)
    return round(min(base * 0.5 ** (max(days, 0) / half_life), 40) * coefficient, 1)


def signal_component(record: dict[str, Any], as_of: datetime) -> float:
    """S 信号新鲜度 0~1：按「查核日期」衰减，只算衰减与窗口状态，不含基础分。

    基础分在全库里几乎恒为 10（380 条里 342 条是 10），把它算进来会让
    「信号强度」这一轴退化成纯时钟，所以这里只保留真正会变的部分。

    衰减起点用查核日期而不是信号日期：月榜信号日期是批量发布的同一个日子，
    用它等于给全库打同一个折扣，排不出先后（见 decay_date 的说明）。
    """
    _, base, half_life = decayed_parts(record)
    if base is None or half_life is None:
        return 0.0
    parsed = decay_date(record, as_of)
    if not parsed:
        return 0.0
    days = max((as_of.date() - parsed).days, 0)
    window = text(record.get("窗口状态"))
    coefficient = next((v for key, v in WIN_W.items() if key in window), 1.0)
    return (0.5 ** (days / half_life)) * coefficient


def asset_component(record: dict[str, Any]) -> float:
    """A 资产体量 0~1：价值档为主（权重 0.75），对数量级做档内微调（权重 0.25）。

    旧口径里「价值档」的 x2.0/x1.6/x1.3/x1.0/x0.5 乘数从未参与过分计算，
    只在同分时当排序标记用；这里把它变成真正的第一序分量。
    """
    current = tier(record)
    if current is None and not estimate_for_sort(record) and not record.get("财产线索数"):
        return 0.0  # 完全没有资产线索：不给分，避免「待评」变成兜底加分项
    rank_value = TIER_VALUE.get(current, PENDING_TIER_VALUE if current is None else 0.0)
    estimate = estimate_for_sort(record) or 0.0
    magnitude = min(math.log10(estimate + 1) / 4.0, 1.0)
    return 0.75 * rank_value + 0.25 * magnitude


def judicial_points(record: dict[str, Any]) -> float:
    """司法压力原始分：失信最重（4.0），限高最轻（0.3，它是结果不是原因）。"""
    counts = judicial_counts(record)
    return sum(JUDICIAL_WEIGHTS[key] * counts.get(key, 0) for key in JUDICIAL_WEIGHTS)


def judicial_component(points: float) -> float:
    """J 司法压力 0~1：软饱和，越往上越难加分，但永不封顶。"""
    return points / (points + JUDICIAL_K) if points > 0 else 0.0


def has_judicial_numbers(record: dict[str, Any]) -> bool:
    """司法标签里是否有可解析的四项计数（执x/终x/失x/限x）。

    缺字段不是 0：只写了「现存无执行中案件」这类定性话术的记录，
    我们并不知道终本/失信/限高是多少，不能当零司法信号处理。
    """
    return bool(re.search(JUDICIAL_ANY_RE, text(record.get("司法标签"))))


def judicial_item_count(record: dict[str, Any]) -> int:
    """司法标签里能解析出**几项**（0~4）。

    2026-12-23 修复：`has_judicial_numbers` 只问「有没有任意一项」，
    于是「执x0；终x缺失；失x缺失；限x缺失」也被视为已核实，
    进而通过零司法门槛被移出主榜——但那家企业其实没查清。
    零司法判定必须要求四项齐全。
    """
    raw = text(record.get("司法标签"))
    return sum(1 for key in JUDICIAL_COUNT_KEYS if re.search(rf"{key}{JUDICIAL_SEP}\d+", raw))


def unparsed_judicial_records(records: Sequence[dict[str, Any]]) -> list[str]:
    """司法标签写了数字、但对不上标准写法，因而被当成 0 司法压力的那些企业。

    这是「无声降分」的守门人：解析失败不会报错，只会让这家企业的司法压力变成 0、
    排名悄悄往后掉。周报把这类记录数量印在「已知局限」里，让数据格式问题浮到纸面上。
    """
    flags: list[str] = []
    for record in records:
        raw = text(record.get("司法标签"))
        if has_judicial_numbers(record):
            continue
        if re.search(JUDICIAL_SUSPICIOUS_RE, raw):
            flags.append(rec_name(record))
    return flags


def is_known_zero_judicial(record: dict[str, Any]) -> bool:
    """已核实且确实零司法信号：**四项计数都齐全**、且加权点数 ≤ JUDICIAL_GATE。

    2026-12-23 修复：旧判据只要求「任意一项可解析」，导致「执x0；终x缺失；
    失x缺失；限x缺失」也被当成已核实的零司法，从主榜移入观察区。
    缺项代表没查清，与「查清且干净」必须分开。
    """
    return (
        judicial_item_count(record) == len(JUDICIAL_COUNT_KEYS)
        and judicial_points(record) <= JUDICIAL_GATE
    )


def score_components(record: dict[str, Any], as_of: datetime) -> tuple[float, float, float]:
    """返回 (S 新鲜度, A 资产, J 司法)，三项都是 0~1。"""
    return (
        signal_component(record, as_of),
        asset_component(record),
        judicial_component(judicial_points(record)),
    )


def weighted_total(signal: float, asset: float, judicial: float) -> float:
    """三项加权求和并放大到 0~100。"""
    return round(
        100.0
        * (
            TOTAL_WEIGHTS[0] * signal
            + TOTAL_WEIGHTS[1] * asset
            + TOTAL_WEIGHTS[2] * judicial
        ),
        1,
    )


def total_score(record: dict[str, Any], as_of: datetime) -> float:
    return weighted_total(*score_components(record, as_of))


# ────────────────── 评分口径切换：双分制（2026-12-22 定版）──────────────────
# 用户原话「直接切换双分制」。切换点是排序用的总分，不是重写全部逻辑：
# 三个入口（rank_record / _group_key / single_order）都经过 total_score，
# 而 bonus 是在外层加的，所以只要把这里换掉，加成逻辑自动保留、无需改动。
#
# 为什么换：实测 386 家，旧公式名义权重 (0.30, 0.35, 0.35)，但 J 司法项
# 用 x/(x+100) 软饱和后均值只有 0.055，**实际仅贡献 1.9 分**——占三成五
# 权重的一项形同虚设。而司法执行记录恰是破产重整最核心的先行指标。
# 双分制的风险分里司法是主项，386 家无一家为 0、93 家超过 50，真的参与了排序。
#
# 旧公式不删：SCORING_MODE 可切回 legacy 做对照，也是回测的对照组。
SCORING_MODE = os.environ.get("WEEKLY_SCORING", "dual")  # dual | legacy

_dual_module = None


def _dual():
    """惰性导入 snapshot.scoring，避免模块级循环依赖。"""
    global _dual_module
    if _dual_module is None:
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        from snapshot import scoring as _s
        _dual_module = _s
    return _dual_module


def dual_total(record: dict[str, Any], as_of: datetime) -> float:
    """双分制综合分 = 0.6×风险 + 0.4×机会（与 04 表完全同一套公式）。

    缺机会分（未评资产）时 snapshot.total_score 按 risk×0.85 处理，
    不归零——「极危险但无资产线索」恰恰是最该核实的对象。
    """
    sc = _dual()
    risk = sc.risk_score(record, as_of)
    opp = sc.opp_score(record, as_of)
    total = sc.total_score(risk, opp)
    return round(float(total or 0.0), 2)


def order_score(record: dict[str, Any], as_of: datetime) -> float:
    """排序用总分。默认双分制，WEEKLY_SCORING=legacy 可切回旧公式。"""
    if SCORING_MODE == "legacy":
        return total_score(record, as_of)
    return dual_total(record, as_of)


# 附录A 口径文案要引用的双分制常量。从 snapshot.scoring 取，保证报告里写的
# 数和实际算的数同源——硬编码在文案里迟早会跟公式漂移。
def _dual_constants() -> dict[str, Any]:
    sc = _dual()
    return {
        "W_RISK": sc.W_RISK,
        "W_OPP": sc.W_OPP,
        "J_W": sc.J_W,
    }


def group_order_score(members: Sequence[dict[str, Any]], as_of: datetime) -> float:
    """集团聚合总分。

    双分制下集团怎么算：成员风险取**最强成员**（集团曝光由最出险的那家代表），
    机会取**求和后软饱和**（集团资产是可累加的整体）。这与旧口径
    「司法求和、其余取最大」的直觉一致，但换成双分制的量纲。
    """
    if SCORING_MODE == "legacy":
        return group_total_score(members, as_of)
    if not members:
        return 0.0
    sc = _dual()
    risk = max(sc.risk_score(m, as_of) for m in members)
    opp_each = [sc.opp_score(m, as_of) for m in members]
    known = [o for o in opp_each if o is not None]
    # 集团资产按成员累加后压回 0~100 量纲：用 1-(1-x) 的补偿式会失真，
    # 这里取「最大成员 + 其余成员的边际贡献打折」，既有累加又不让家数直接乘上去。
    if known:
        known.sort(reverse=True)
        opp = known[0] + sum(known[1:]) * 0.35
        opp = min(100.0, opp)
    else:
        opp = None
    total = sc.total_score(risk, opp)
    return round(float(total or 0.0), 2)


def group_components(
    members: Sequence[dict[str, Any]], as_of: datetime
) -> tuple[float, float, float]:
    """集团聚合：新鲜度与资产取最强成员，司法压力对全组求和后软饱和。

    司法取「求和」而非「取最大」，因为集团风险是成员累加的——
    20 家成员各背 5 条被执行，整体压力远大于 1 家背 100 条。
    """
    if not members:
        return 0.0, 0.0, 0.0
    signal = max(signal_component(r, as_of) for r in members)
    asset = max(asset_component(r) for r in members)
    judicial = judicial_component(sum(judicial_points(r) for r in members))
    return signal, asset, judicial


def group_total_score(members: Sequence[dict[str, Any]], as_of: datetime) -> float:
    return weighted_total(*group_components(members, as_of))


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


def rank_record(record: dict[str, Any], as_of: datetime) -> float:
    """单一浮点总分 0~100：新鲜度、资产体量、司法压力加权求和，连续可比。

    旧口径返回元组 `(decayed_score, value_key, signal_date, -old_rank)` 做字典序比较，
    而 decayed_score 在全库里大面积并列（曾有 234 家同时 7.9），
    于是名单实际由静态字段「重信号序第N」决定，导致连续多期不变。
    """
    return order_score(record, as_of)


def is_flagged(record: dict[str, Any]) -> bool:
    return any(pattern in follow(record) for pattern in FLAG_PATTERNS)


def flag_reasons(record: dict[str, Any]) -> str:
    hits = [p for p in FLAG_PATTERNS if p in follow(record)]
    categories = []
    for pattern in hits:
        if pattern in ("疑似关联方", "构成复核"):
            category = f"页面口径与自有标的对不上（{ownership_short(record)}）"
        else:
            category = {
                "重算分数": "信号分数重算中（需核对历史执行案件金额）",
                "重算完成前": "信号分数重算中（需核对历史执行案件金额）",
            }.get(pattern, pattern)
        if category not in categories:
            categories.append(category)
    return "、".join(categories) or "复核中"


# --- 资产权属口径（2026-12-09 新增）------------------------------------------
# 企查查页面的「财产线索 N 条／预估 X 亿」是聚合展示口径：股东注入的资产、
# 集团关联方、项目公司的财产会被一起算到这家公司名下。原本文案只写
# 「线索规模与体量明显不符」，读者看不出不符在哪、差多少，这里把两侧数字摆出来。

OWN_AMOUNT_LABELS = (
    ("executed", "被执行总金额", "被执行"),
    ("finished", "终本标的总额", "终本"),
    ("dishonest", "失信", "失信"),
    ("limited", "限高", "限高"),
)


def _to_wan(number: str, unit: str) -> float:
    """统一换算成「万元」，便于跨记录比较与求和。"""
    value = float(number)
    return value * 10000.0 if unit == "亿" else value


def _fmt_wan(wan: float) -> str:
    if wan >= 10000:
        return f"{(wan / 10000):.2f}".rstrip("0").rstrip(".") + " 亿"
    return f"{wan:.2f}".rstrip("0").rstrip(".") + " 万"


def _own_amounts(record: dict[str, Any]) -> dict[str, float]:
    """从跟进记录抽取「自有司法标的」金额（万元）。

    只认带金额单位的写法：「被执行总金额965.83万」「限高1066.60万」这类；
    「失信273条」这种只有条数没有金额的跳过，不猜。
    """
    raw = follow(record)
    amounts: dict[str, float] = {}
    for key, label, _ in OWN_AMOUNT_LABELS:
        match = re.search(rf"{label}([\d.]+)\s*(亿|万)", raw)
        if match:
            amounts[key] = _to_wan(match.group(1), match.group(2))
    return amounts


def _shareholders(record: dict[str, Any], limit: int = 2) -> list[str]:
    """抽股东名。城投平台与房企项目公司的资产归属，靠这一条判断。"""
    match = re.search(r"股东：([^。\n]{2,120})", follow(record))
    if not match:
        return []
    names: list[str] = []
    for part in re.split(r"[；;]", match.group(1)):
        name = re.split(r"[（(]", part)[0].strip()
        name = re.sub(r"[\d.]+%.*$", "", name).strip(" ，,、")
        if name and "未渲染" not in name and "页面" not in name and name not in names:
            names.append(name)
    return names[:limit]


def _page_text(note: dict[str, Any]) -> str:
    parts = []
    if note["clues"]:
        parts.append("999+ 条线索" if note["clues"] >= 999 else f"{note['clues']} 条线索")
    if note["value"]:
        suffix = "+" if note["value"] >= 9999 else ""
        parts.append(f"预估 {note['value']:g}{suffix} 亿")
    return "、".join(parts) or "未登记线索"


def ownership_note(record: dict[str, Any]) -> dict[str, Any]:
    """拆开「页面口径」与「自有口径」，供存疑文案与附录F共用。"""
    clues = record.get("财产线索数")
    value = record.get("预估价值(亿)")
    counts = judicial_counts(record)
    amounts = _own_amounts(record)
    own_wan = sum(amounts.values()) if amounts else None
    page_wan = float(value) * 10000.0 if isinstance(value, (int, float)) and value else None
    gap_orders = None
    if page_wan and own_wan:
        ratio = page_wan / own_wan
        if ratio >= 10:
            gap_orders = int(math.floor(math.log10(ratio)))
    capital = re.search(r"注册资本([\d.]+)\s*(亿|万)", follow(record))
    staff = re.search(r"(?:员工|参保)(\d+)\s*人", follow(record))
    return {
        "clues": int(clues) if isinstance(clues, (int, float)) and clues else None,
        "value": float(value) if isinstance(value, (int, float)) and value else None,
        "marks": "/".join(f"{label}{counts.get(key, 0)}" for key, _, label in OWN_AMOUNT_LABELS),
        "any_judicial": any(counts.values()),
        "own_wan": own_wan,
        "own_text": _fmt_wan(own_wan) if own_wan else None,
        "own_fields": "、".join(label for key, _, label in OWN_AMOUNT_LABELS if key in amounts),
        "gap_orders": gap_orders,
        "capital": f"{capital.group(1)} {capital.group(2)}" if capital else None,
        "staff": int(staff.group(1)) if staff else None,
        "owners": _shareholders(record),
    }


def ownership_short(record: dict[str, Any]) -> str:
    """观察行用：页面那个数 vs 它自己名下查得到的数，两者并排。"""
    note = ownership_note(record)
    if note["own_wan"]:
        own = f"自有{note['own_fields']}合计 {note['own_text']}"
    else:
        own = f"自有司法标的 {note['marks']}"
    return f"页面 {_page_text(note)}；{own}"


def ownership_detail(record: dict[str, Any]) -> str:
    """附录F 用：把两侧数字、差多少、股东是谁一次写全。"""
    note = ownership_note(record)
    page = _page_text(note)
    if note["own_wan"]:
        detail = f"页面 {page}，自有{note['own_fields']}合计 {note['own_text']}（{note['marks']}）"
        if note["gap_orders"]:
            detail += f"，差 {note['gap_orders']} 个数量级"
    else:
        if note["any_judicial"]:
            detail = f"页面 {page}，自有司法标的 {note['marks']}（有记录，但页面未给金额）"
        else:
            detail = f"页面 {page}，自有司法标的 {note['marks']}——一份可执行的记录都没有"
    extras = []
    if note["capital"]:
        extras.append(f"注册资本 {note['capital']}")
    if note["staff"] is not None:
        extras.append(f"员工 {note['staff']} 人")
    if note["owners"]:
        extras.append(f"股东 {'、'.join(note['owners'])}")
    if extras:
        detail += "；" + "，".join(extras)
    return detail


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


_CN_NUM = {2: "两", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}


def _piaojiao_months(record: dict[str, Any]) -> list[str]:
    """票交所月榜在榜月份（YYYYMM 升序）：案号首月 + 备注里的连续在榜/上期在榜/更名在榜记录。"""
    notes = follow(record)
    months: set[str] = set()
    match = re.search(r"票交所(\d{6})", text(record.get("案号")))
    if match:
        months.add(match.group(1))
    months.update(re.findall(r"(?<!\d)(\d{6})月榜连续在榜", notes))
    months.update(re.findall(r"上期\((\d{6})\)月榜在榜", notes))
    months.update(re.findall(r"(?<!\d)(\d{6})\s*曾以「", notes))
    return sorted(months)


def _piaojiao_streak(record: dict[str, Any]) -> int:
    """票交所月榜连续在榜期数；旧的「连续在榜」备注没有月份时按两期。"""
    months = _piaojiao_months(record)
    if len(months) >= 2:
        return len(months)
    return 2 if "连续在榜" in follow(record) else 1


def _month_label(ym: str) -> str:
    return f"{ym[:4]} 年 {int(ym[4:])} 月"


def _piaojiao_month_text(months: list[str]) -> str:
    years = {m[:4] for m in months}
    if len(years) == 1:
        return f"{months[0][:4]} 年 " + "、".join(f"{int(m[4:])} 月" for m in months)
    return "、".join(_month_label(m) for m in months)


def _piaojiao_phrase(record: dict[str, Any], prefix: str = "票交所逾期") -> str:
    streak = _piaojiao_streak(record)
    if streak >= 2:
        return f"{prefix}连续{_CN_NUM.get(streak, str(streak))}期在榜"
    months = _piaojiao_months(record)
    if months:
        return f"{prefix}在榜（{_month_label(months[-1])}期）"
    return f"{prefix}在榜"


def short_signal_text(record: dict[str, Any]) -> str:
    source = text(record.get("信号源"))
    if "票交所" in source or "延迟披露" in source:
        return _piaojiao_phrase(record)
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


def judicial_debt_text(record: dict[str, Any]) -> str:
    """负债列：这家企业现在背着什么执行案件。

    以结构化「司法标签」（执x/终x/失x/限x）为准——它才是查核写回的原始字段；
    只有该字段缺失时才回退到跟进记录散文里逐段找。

    2026-12-07 用户提问「为什么待复核的都上榜了」的根因：旧实现只读**最后一段**
    跟进记录、且只认「执29/终144」这种斜杠写法，于是
      ① 写成「执x29；终x144」（带 x）的记录解析失败；
      ② 最后一段只写了资产复核结论（如富力「预估值≥1000亿为免费口径」）的压根没有四标签；
    两类都落到「标签待复核」，读者以为这家没查过数据。实际上它们的司法标签齐全
    （华姿 执29/终144/失29/限218），分数也确实由真实数据支撑，只是这一列渲染错了。
    """
    if has_judicial_numbers(record):
        # 2026-12-23：四项不齐时缺项显示「缺失」，不得把没查清渲染成 0 或「无案件」。
        if judicial_item_count(record) == len(JUDICIAL_COUNT_KEYS):
            counts = judicial_counts(record)
            if not any(counts.values()):
                return "现存无执行中案件"
            return (
                f"现存：被执行{counts['executed']}/终本{counts['finished']}"
                f"/失信{counts['dishonest']}/限高{counts['limited']}"
            )
        raw = text(record.get("司法标签"))
        parts = []
        for label, key in (("被执行", "执"), ("终本", "终"), ("失信", "失"), ("限高", "限")):
            match = re.search(rf"{key}{JUDICIAL_SEP}(\d+)", raw)
            parts.append(f"{label}{match.group(1) if match else '缺失'}")
        return "现存：" + "/".join(parts) + "（部分待复核）"
    for segment in reversed(re.split(r"[｜|]", text(record.get("跟进记录")))):
        match = re.search(r"执(\d+)/终(\d+)/失(\d+)/限(\d+)", segment)
        if match:
            executed, finished, dishonest, limited = (int(x) for x in match.groups())
            if not any((executed, finished, dishonest, limited)):
                return "现存无执行中案件"
            return (
                f"现存：被执行{executed}/终本{finished}"
                f"/失信{dishonest}/限高{limited}"
            )
        snapshot = tag_snapshot({"历史备注": "", "跟进记录": segment})
        if snapshot.startswith("现存"):
            return snapshot
    return "标签待复核"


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


# ─────────────────────── 变化检测（2026-12-03 新增） ───────────────────────


def judicial_counts(record: dict[str, Any]) -> dict[str, int]:
    """从「司法标签」解析 被执行/终本/失信/限高 计数；解析不到按 0。"""
    raw = text(record.get("司法标签"))
    counts: dict[str, int] = {}
    for field_name, label in (
        ("executed", "执"),
        ("finished", "终"),
        ("dishonest", "失"),
        ("limited", "限"),
    ):
        match = re.search(rf"{label}{JUDICIAL_SEP}(\d+)", raw)
        counts[field_name] = int(match.group(1)) if match else 0
    return counts


def has_judicial_signal(record: dict[str, Any]) -> bool:
    return any(value > 0 for value in judicial_counts(record).values())


# ─────────────────────── 破产申请（2026-12-09 用户定版「纳入」） ───────────────────────


def bankruptcy_count(record: dict[str, Any]) -> int | None:
    """查核写回的「破产申请 N 起」，以最新一次追加记录为准。

    None＝这条记录压根没查过破产这一项（早期记录）；0＝查过、确实为零。两者不能混：
    把「没查」当「为零」会让老记录白拿「无破产」的信任，把「为零」当「没查」又会天天重报。
    跟进记录按时间追加在末尾，必须取最后一次命中——否则早期「破产申请0」会遮蔽后期新增的破产申请。
    """
    matches = BANKRUPTCY_RE.findall(follow(record))
    return int(matches[-1]) if matches else None


def bankruptcy_open(record: dict[str, Any]) -> bool:
    """有破产申请记录（>0），足以推翻「可触达」这个前提。"""
    count = bankruptcy_count(record)
    return bool(count and count > 0)


def bankruptcy_body(record: dict[str, Any]) -> str:
    """观察行正文：给数字、给为什么不能直接谈、给下一步核什么。"""
    count = bankruptcy_count(record) or 0
    return (
        f"破产申请 {count} 起（页面有这个字段，是否已裁定受理未核）。"
        "破产一旦受理，谈的对手就变成管理人、处置节奏由法院和债权人会议决定，"
        "不能按「可触达」直接上门谈——先查破产审查案号与受理裁定："
        "已受理的转程序内跟踪（找管理人）；未受理或已撤回的，回到名单按普通债权谈。"
        f"现状 {tag_snapshot(record)}，核实前不进名单"
    )


def record_digest(record: dict[str, Any], as_of: datetime) -> dict[str, Any]:
    """期末快照摘要：只记会触发「有变化」的实质字段，不记会自然衰减的综合分。

    综合分每周统一衰减 0.1，若把它算进变化判定，全库每周都会「变」。
    """
    counts = judicial_counts(record)
    checked = parse_date_value(record.get("查核日期"), as_of)
    clues = record.get("财产线索数")
    return {
        "tags": text(record.get("司法标签")),
        "clues": int(clues) if isinstance(clues, (int, float)) else None,
        "tier": tier(record),
        "estimate": estimate_for_sort(record),
        "check": checked.isoformat() if checked else "",
        "signal": signal_date(record),
        "window": text(record.get("窗口状态")),
        **counts,
    }


def digest_map(records: Sequence[dict[str, Any]], as_of: datetime) -> dict[str, dict[str, Any]]:
    return {rec_name(record): record_digest(record, as_of) for record in records}


def _digest_signal(digest: dict[str, Any] | None) -> bool:
    if not isinstance(digest, dict):
        return False
    return any(int(digest.get(key) or 0) > 0 for key in ("executed", "finished", "dishonest", "limited"))


def _digest_facts(digest: dict[str, Any] | None) -> tuple[Any, ...]:
    if not isinstance(digest, dict):
        return ()
    return (
        digest.get("tags"),
        digest.get("clues"),
        digest.get("tier"),
        digest.get("estimate"),
        digest.get("window"),
    )


def build_change_model(
    records: Sequence[dict[str, Any]],
    as_of: datetime,
    last_sent: dict[str, Any] | None,
) -> dict[str, Any]:
    """本期到底发生了什么：新查核、新信号、事实变化。

    只跟「上一次真正发出的稿」比；基线缺失时返回 baseline=False，正文降级为首次基线口径。
    """
    last_sent = last_sent or {}
    previous = {
        str(name): digest
        for name, digest in (last_sent.get("digests") or {}).items()
        if isinstance(digest, dict)
    }
    baseline = bool(previous or last_sent.get("list_keys"))
    start = as_of.date() - timedelta(days=REVIEW_WINDOW_DAYS)
    reviewed: list[dict[str, str]] = []
    new_signals: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    for record in records:
        name = rec_name(record)
        window = text(record.get("窗口状态"))
        if "可触达" not in window:
            continue
        if is_flagged(record):
            continue
        current = record_digest(record, as_of)
        prev = previous.get(name)
        checked = parse_date_value(record.get("查核日期"), as_of)
        in_window = bool(checked and start <= checked <= as_of.date())
        if in_window:
            counts = judicial_counts(record)
            reviewed.append(
                {
                    "name": name,
                    "date": checked.isoformat() if checked else "",
                    "tags": text(record.get("司法标签")) or "待核",
                    "asset": asset_text(record),
                    "signal": "有信号" if any(counts.values()) else "无信号",
                }
            )
        if not baseline:
            continue
        if _digest_signal(current) and not _digest_signal(prev):
            new_signals.append(
                {
                    "name": name,
                    "tags": text(record.get("司法标签")),
                    "asset": short_asset_text(record),
                    "date": checked.isoformat() if checked else "",
                    "why": "首次出现司法信号" if isinstance(prev, dict) else "新入池且带司法信号",
                }
            )
        elif isinstance(prev, dict) and _digest_facts(current) != _digest_facts(prev):
            changed.append(
                {
                    "name": name,
                    "before": text(prev.get("tags")) or "无标签",
                    "after": text(current.get("tags")) or "无标签",
                    "clues_before": prev.get("clues"),
                    "clues_after": current.get("clues"),
                    "kind": "tags" if prev.get("tags") != current.get("tags") else "facts",
                }
            )
    return {
        "baseline": baseline,
        "reviewed": reviewed,
        "new_signals": new_signals,
        "changed": changed,
        "fresh": {item["name"] for item in new_signals},
        "changed_names": {item["name"] for item in changed},
    }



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


def _list_changes(
    list_keys: Sequence[str],
    previous: set[str],
) -> dict[str, Any]:
    """对比上一份实际发出的稿的在榜行键，点名新进/移出；常驻行不点。"""
    current = {str(key) for key in list_keys}
    if not previous:
        return {"new": [], "dropped": [], "baseline": False}
    return {
        "new": sorted(current - previous),
        "dropped": sorted(previous - current),
        "baseline": True,
    }


def _news_items(report: "Report") -> dict[str, str]:
    delta = report.delta or {}
    return {
        "review_scale": f"{len(report.recent_review_dates)}|{len(report.candidates)}",
        "exclusion": f"{len(report.flagged)}|{len(report.observations)}",
        "self_signal": "|".join(report.self_signal_names),
        "override": "|".join(report.override_groups),
        "first_row": str((report.candidates[0]["key"] if report.candidates else "")),
        "new_signal": "|".join(item["name"] for item in delta.get("new_signals") or []),
        "reviewed": "|".join(item["name"] for item in delta.get("reviewed") or []),
        "evidence_changed": "|".join(item["name"] for item in delta.get("changed") or []),
    }


def _row_bonus(
    members: Sequence[dict[str, Any]],
    streak: int,
    evidence_unchanged: bool,
    change: dict[str, Any],
) -> float:
    """排序第四轴：本周真有变化的行上前，长期无变化的常驻行下沉。

    交叉命中（2026-12-22 用户定版）：≥2 个独立来源指向同一家企业时 +3。
    这一项与「本期变化」性质不同——变化是**事件**（这周发生了事），交叉命中是
    **状态**（这家的结论一直更可信）。所以它不是互斥分支，而是叠加项：
    本周新查核 +4 与交叉命中 +3 可以同时拿到。
    """
    fresh = change.get("fresh") or set()
    changed = change.get("changed_names") or set()
    names = [rec_name(record) for record in members]
    bonus = 0.0
    if any(name in fresh for name in names):
        bonus = FRESH_SIGNAL_BONUS
    elif any(name in changed for name in names):
        bonus = EVIDENCE_CHANGED_BONUS
    elif streak >= 3 and evidence_unchanged:
        for threshold, penalty in STALE_PENALTIES:
            if streak >= threshold:
                bonus = -penalty
                break
    # 交叉命中是持续状态，不参与上面的互斥判断，直接叠加。
    if any(_dual().is_cross_hit(m) for m in members):
        bonus += CROSS_HIT_BONUS
    return bonus


def window_delta(current: dict[str, int], previous: Any) -> dict[str, int]:
    """四个窗口桶的周环比；上期口径缺失时返回空（不编造 0）。"""
    if not isinstance(previous, dict) or not previous:
        return {}
    delta: dict[str, int] = {}
    for key in ("可触达", "疑似关闭", "待核实", "已关闭"):
        before = int(previous.get(key) or 0)
        after = int(current.get(key) or 0)
        if before != after:
            delta[key] = after - before
    return delta


def _window_stats_xml(report: "Report") -> str:
    """在库统计行：只显示非零窗口；与上期比有变化才标增减，没变化就明说一致。"""
    windows = report.stats["win"]
    delta = (report.delta or {}).get("window_delta") or {}
    baseline = bool((report.delta or {}).get("window_baseline"))
    total = int(report.stats["total"])
    total_delta = (report.delta or {}).get("total_delta")
    total_suffix = f"（{'+' if total_delta > 0 else '−'}{abs(total_delta)}）" if isinstance(total_delta, int) and total_delta else ""
    pieces = []
    for key in ("可触达", "疑似关闭", "待核实", "已关闭"):
        count = int(windows.get(key, 0))
        change = delta.get(key)
        suffix = ""
        if isinstance(change, int) and change:
            suffix = f"（{'+' if change > 0 else '−'}{abs(change)}）"
        pieces.append(f"{key} <b>{count}</b>{suffix}")
    tail = ""
    if baseline and not delta and not total_delta:
        tail = "（与上期一致）"
    stale = (report.delta or {}).get("pending_stale") or {}
    if stale.get("days"):
        tail += f"；待核实最近一次查核 {stale.get('since', '')}，已挂 {stale['days']} 天"
    pending_close = (report.delta or {}).get("pending_close") or []
    if pending_close:
        tail += f"；另有 {len(pending_close)} 家查核已判定注销/吊销、窗口状态待回写（仍计入可触达，见附录G）"
    return f"在库 <b>{total}</b> 条{total_suffix}：" + " ｜ ".join(pieces) + tail




def _single_candidate(
    record: dict[str, Any], as_of: datetime, streak: int = 1, new_face: bool = False
) -> dict[str, Any]:
    source = text(record.get("信号源"))
    notes = follow(record)
    if "票交所" in source or "延迟披露" in source:
        monthly_streak = _piaojiao_streak(record)
        months = _piaojiao_months(record)
        if monthly_streak >= 2:
            evidence = (
                f"上海票据交易所逾期月榜连续{_CN_NUM.get(monthly_streak, str(monthly_streak))}期在榜"
                f"（{_piaojiao_month_text(months)}）"
            )
        else:
            evidence = "上海票据交易所逾期月榜在榜"
            if months:
                evidence += f"（{_month_label(months[-1])}期）"
    else:
        evidence = SRC_LABEL.get(source, source or "公开风险信号")
    review = latest_review(record)
    if review and "已全部了结" in review:
        evidence += "；历史执行记录已全部了结"
    if not review:
        evidence += f"；{tag_snapshot(record)}"
    debt = judicial_debt_text(record)
    name = rec_name(record) + (NEW_FACE_TAG if new_face else _streak_suffix(streak))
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


def _group_key(members: Sequence[dict[str, Any]], as_of: datetime, bonus: float = 0.0) -> float:
    """集团总分（单一浮点）+ 本期变化加成。

    旧口径把 bonus 放在元组第三位，只有前两轴完全相同时才生效，
    而前两轴又几乎处处相等，结果 bonus 形同虚设；现在它直接加减在连续分数上。
    """
    return group_order_score(members, as_of) + bonus


def load_project_index(cfg: Config | None = None) -> dict[str, Any] | None:
    """读项目资料索引缓存；没有或读不了就当没这功能（正文那节自动不出现）。"""
    path = (cfg.state_dir if cfg is not None else STATE_DIR) / PROJECT_INDEX_FILE
    try:
        with path.open("r", encoding="utf-8") as handle:
            index = json.load(handle)
    except (OSError, ValueError):
        return None
    return index if isinstance(index, dict) and index.get("projects") is not None else None


def attach_prior_projects(report: Report, project_index: dict[str, Any] | None) -> None:
    """把名单每行对回台账旧项目与飞书文件夹，写进 report.prior_projects（正文「存量接洽主体再度出险」用）。

    只做字符串比对：索引是离线快照，错了也不该阻断出稿。
    """
    if not project_index:
        return
    sys.path.insert(0, str(BASE_DIR))
    try:
        import prior_projects as prior  # 同目录模块
    except Exception:  # pragma: no cover - 缺模块时静默降级
        return
    if not hasattr(prior, "match_rows"):
        return

    rows: list[tuple[str, str, list[str]]] = []
    for candidate in report.candidates:
        key = str(candidate.get("key") or "")
        if not key:
            continue
        name = str(candidate.get("qcc_name") or "") or key
        extras: list[str] = [key]
        group = str(candidate.get("group_affiliation") or "").strip()
        if group:
            extras.append(group)
        rows.append((key, name, extras))
    if not rows:
        return

    try:
        matches = prior.match_rows(rows, project_index)
    except Exception:  # pragma: no cover - 匹配异常不该毁掉整期周报
        return

    entries: list[dict[str, Any]] = []
    for matched in matches:
        if matched.is_empty():
            continue
        folders = matched.folders()
        entries.append(
            {
                "key": matched.key,
                "name": str(matched.name or matched.key),
                "score": int(matched.score),
                # 2 字品牌头这类弱证据要如实标出来，宁可让读者自己确认，不能替他下结论
                "weak": bool(matched.is_weak()) if hasattr(matched, "is_weak") else int(matched.score) < 62,
                "project_count": int(matched.project_count()),
                "folders": [
                    {
                        "label": str(node.get("label") or ""),
                        "url": str(node.get("url") or ""),
                        "projects": [str(item) for item in node.get("projects") or []],
                    }
                    for node in folders
                    if node.get("url")
                ],
            }
        )
    report.prior_projects = entries


def attach_realestate(report: Report, cfg: Config | None = None) -> None:
    """把名单里查到的东西对到事实账（派系/实控股东/开发过的地块），写进 report.realestate。

    只读本地快照，出报告时不联网；缺模块或缺事实账就静默降级，不阻断出稿。
    """
    sys.path.insert(0, str(BASE_DIR))
    try:
        import realestate as re_facts  # 同目录模块
    except Exception:  # pragma: no cover - 缺模块时静默降级
        return
    state_dir = cfg.state_dir if cfg is not None else STATE_DIR
    facts, aliases = re_facts.load_facts(state_dir)
    if not facts:
        return
    try:
        re_facts.attach(report, facts, aliases)
    except Exception:  # pragma: no cover - 事实账格式异常不该毁掉整期周报
        return


def compose_report(cfg: Config, records: Sequence[dict[str, Any]], as_of: datetime) -> Report:
    """把一批记录编成本期报告。只读历史、不落盘，暂停前预编一次是安全的。"""
    return finalize_report(
        build_report(
            records,
            as_of,
            _read_only_history(cfg, LIST_HISTORY_FILE),
            _read_only_history(cfg, EVIDENCE_HISTORY_FILE),
            _read_only_history(cfg, NEWS_HISTORY_FILE),
            _read_only_history(cfg, LAST_SENT_FILE),
            load_project_index(cfg),
        )
    )


def _realestate_roster(report: Report, cfg: Config | None = None) -> list[dict[str, Any]]:
    """清单里还要用企查查复核的每一家；缺模块就返回空，不许挡住出稿。"""
    sys.path.insert(0, str(BASE_DIR))
    try:
        import realestate as re_facts  # 同目录模块
        import realestate_prefetch as re_prefetch
    except Exception:  # pragma: no cover - 缺模块时静默降级
        return []
    state_dir = cfg.state_dir if cfg is not None else STATE_DIR
    facts, aliases = re_facts.load_facts(state_dir)
    try:
        return re_prefetch.roster(report, facts, aliases)
    except Exception:  # pragma: no cover - 事实账异常不该毁掉整期周报
        return []


def _select_lineup(
    pool: Sequence[tuple[float, str, str, Any]],
    history: dict[Any, Any],
    prior_list: set[str],
    week: int,
) -> tuple[list[int], set[str]]:
    """从按当期总分降序排列的混排候选池中选出至多 MAX_ROWS 行。

    规则：
    1. on_last_list（上一期在榜）进在跟队，其余进新面孔队；
    2. recent（近 NEW_FACE_COOLDOWN 期上过榜）决定谁配挂「本期新面孔」标签；
    3. 7 行在跟 + 3 行新面孔，允许 1 个更高分新面孔顶掉最弱在跟行（6+4）；
    4. 集团行上限 GROUP_ROW_CAP（上限非下限），超出则以最高分单家补位。
    """
    on_last_list: set[str] = {str(k) for k in (prior_list or [])}
    recent: set[str] = set(on_last_list)
    for back in range(1, NEW_FACE_COOLDOWN + 1):
        recent |= _history_keys(history, week - back)

    order = list(range(len(pool)))
    incumbents = [i for i in order if pool[i][1] in on_last_list]
    newcomers = [i for i in order if pool[i][1] not in on_last_list]

    last_listed: dict[str, int] = {}
    for week_key, listed in history.items():
        try:
            listed_week = int(week_key)
        except (TypeError, ValueError):
            continue
        if listed_week >= week:
            continue
        for name in listed:
            if last_listed.get(name) is None or last_listed[name] < listed_week:
                last_listed[name] = listed_week

    def _newcomer_rank(index: int) -> tuple[int, int, float]:
        name = pool[index][1]
        gap = last_listed.get(name)
        if gap is None:
            return (0, -1, -pool[index][0])
        # 冷却期内的排在最后，但仍可用——宁可请回两周前下榜的，也不让名单冻住。
        rank_tier = 2 if week - gap <= NEW_FACE_COOLDOWN else 1
        return (rank_tier, gap, -pool[index][0])

    newcomers.sort(key=_newcomer_rank)

    keep_slots = MAX_ROWS - NEW_FACE_SLOTS
    picked = incumbents[:keep_slots] + newcomers[:NEW_FACE_SLOTS]
    # 2026-12-09 业务负责人补充：3 家新企业是下限，另允许 1 个严格更高分的新面孔顶掉最弱在跟行（6+4）。
    if len(incumbents) >= keep_slots and len(newcomers) > NEW_FACE_SLOTS:
        floor = min(incumbents[:keep_slots], key=lambda i: pool[i][0])
        challenger = newcomers[NEW_FACE_SLOTS]
        if pool[challenger][0] > pool[floor][0]:
            picked = [i for i in picked if i != floor] + [challenger]
    if len(picked) < MAX_ROWS:
        taken = set(picked)
        rest = [i for i in order if i not in taken]
        picked = picked + rest[: MAX_ROWS - len(picked)]
    picked = sorted(picked)

    group_picked = [i for i in picked if pool[i][2] == "group"]
    if len(group_picked) > GROUP_ROW_CAP:
        keep = set(sorted(group_picked, key=lambda i: pool[i][0], reverse=True)[:GROUP_ROW_CAP])
        dropped = {i for i in group_picked if i not in keep}
        picked = [i for i in picked if i not in dropped]
        taken = set(picked)
        # 被裁掉的集团行若是新面孔，优先从非集团新面孔里补位，守住「每期至少 NEW_FACE_SLOTS 行新面孔」契约。
        refill_order = newcomers + [i for i in order if i not in set(newcomers)]
        for i in refill_order:
            if len(picked) >= MAX_ROWS:
                break
            if i in taken or pool[i][2] == "group":
                continue
            picked.append(i)
            taken.add(i)
        picked = sorted(picked)
    return picked, recent


def build_report(
    records: Sequence[dict[str, Any]],
    as_of: datetime,
    history: dict[Any, Any] | None = None,
    evidence_history: dict[Any, Any] | None = None,
    news_history: dict[Any, Any] | None = None,
    last_sent: dict[str, Any] | None = None,
    project_index: dict[str, Any] | None = None,
) -> Report:
    """纯函数：不读/写历史文件，不执行 lark，不提交任何状态。

    上期对比基线优先取 last_sent（上一次真正发给用户的稿）；
    没有 last_sent 时回退到按周的历史文件，保证老数据仍可跑。
    """
    history = history or {}
    week, issue, run_id = make_run_id(as_of)
    last_sent = last_sent or {}
    has_last_sent = bool(last_sent.get("list_keys") or last_sent.get("digests"))
    if has_last_sent:
        prior_list = {str(key) for key in last_sent.get("list_keys") or []}
        prior_evidence = {
            str(k): str(v) for k, v in (last_sent.get("evidence_map") or {}).items()
        }
        prior_news = {
            str(k): str(v) for k, v in (last_sent.get("news_items") or {}).items()
        }
    else:
        prior_list = _history_keys(history, week - 1)
        prior_evidence = _history_map(evidence_history, week - 1)
        prior_news = _history_map(news_history, week - 1)
    if has_last_sent:
        # 连续在榜期数也以「上一次发出的稿」为上期，避免历史文件滞后导致 streak 判断失真。
        history = dict(history)
        history[week - 1] = sorted(prior_list)
    change = build_change_model(records, as_of, last_sent)
    stats_windows = Counter(text(r.get("窗口状态")) or "空" for r in records)
    stats = {"total": len(records), "win": dict(sorted(stats_windows.items()))}
    reviews = recent_review_dates(records, as_of)
    reach = [r for r in records if "可触达" in text(r.get("窗口状态"))]
    flagged_records = [r for r in reach if is_flagged(r)]
    # 主体资格已灭失（存续状态=注销/吊销）的不进推荐与观察，即使窗口状态还没回写。
    closed_by_status = {
        rec_name(r) for r in records if any(k in text(r.get("存续状态")) for k in ("注销", "吊销"))
    }
    reach_ok = [r for r in reach if not is_flagged(r) and rec_name(r) not in closed_by_status]

    # 地域闸门（2026-12-22 用户定版）：「只要川渝的」。
    # 但要分清两件事，否则会切断集团穿透链：
    #   · **被推荐/被触达的主体** 限川渝——这是业务半径，谈客户要在能到的范围内；
    #   · **集团母体/关联平台** 不受地域限制——母体注册在宁波、深圳、上海很常见，
    #     它的作用是判断「这家人有没有病」，不是拿来接触的。砍掉母体就看不出风险。
    # 所以闸门只作用于「独立企业」单条行，集团成员一律放行（由集团聚合统一处理）。
    out_of_region = [r for r in reach_ok if not in_target_region(r) and not _is_group_member(r)]
    stats["out_of_region"] = len(out_of_region)
    reach_ok = [r for r in reach_ok if in_target_region(r) or _is_group_member(r)]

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
            re.search(r"票交所\d{6}", text(r.get("案号")))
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
        group_streak = _streak(group_name, week, history)
        # 集团聚合只出一行，成员页不单列；组内若有成员带破产申请，必须挂在这一行上，
        # 否则「一行代表 28 家」会把「这家已经进程序了」这类硬事实整个吞掉。
        bank_members = [rec_name(r) for r in members if bankruptcy_open(r)]
        bank_clause = (
            f"；集团内 {'、'.join(bank_members)} 有破产申请，先核是否已受理（已受理转管理人）"
            if bank_members
            else ""
        )
        if override:
            qcc_name = override.get("qcc_name") or rec_name(top)
            override_short = override.get("evidence_short", override["why"])
            bonus = _row_bonus(
                members,
                group_streak,
                bool(prior_evidence)
                and _evidence_fingerprint(prior_evidence.get(group_name)) == _evidence_fingerprint(override_short),
                change,
            )
            candidate = {
                "key": group_name,
                "name": display + _streak_suffix(group_streak),
                "kind": "group",
                "streak": group_streak,
                "evidence": override["why"],
                "evidence_short": override_short,
                "asset": override["asset"],
                "asset_short": override.get("asset_short", override["asset"]),
                "debt": override["debt"],
                "window": "可触达",
                "action": override["action"] + bank_clause + "（触达前必核程序现状）",
                "signal_date": max(signal_date(r) for r in members),
                "qcc_name": qcc_name,
                "qcc_label": override.get("qcc_label") or short_label(qcc_name),
                "qcc_url": qcc_url(qcc_name),
                "group_affiliation": group_name,
                "note": note,
                "manual_snapshot": True,
                "_judicial": sum(judicial_points(r) for r in members),
                "_judicial_known": all(
                    judicial_item_count(r) == len(JUDICIAL_COUNT_KEYS) for r in members
                ),
            }
            candidates.append((_group_key(members, as_of, bonus), candidate))
            override_groups.append(group_name)
            continue

        # 集团强信号准入：双分制下兼认「确有司法信号且风险分达标」的成员（既避免旧 60 天半衰期
        # 让持续出险集团过两月静默掉出名单，也不让全员未查的安静集团被误抬进名单）。
        heavy = [
            r for r in members
            if decayed_score(r, as_of) >= 5
            or (SCORING_MODE != "legacy" and has_judicial_signal(r) and _dual().risk_score(r, as_of) >= 40.0)
        ]
        group_strong = len(heavy) >= 2
        with_asset = [r for r in members if has_asset(r)]
        if group_strong:
            evidence = (
                f"同一集团 {len(heavy)} 家成员已有风险记录（集团共 {count} 家）"
                f"（信号日期 {signal_date(heavy[0])}），代表：{rec_name(top)}"
            )
        else:
            snapshot = tag_snapshot(top)
            if re.search(r"执[1-9]|失[1-9]|限[1-9]|终[1-9]", snapshot):
                evidence = f"母集团/成员带被执行、失信类标签，代表：{rec_name(top)}（{snapshot}）"
            else:
                evidence = f"同一集团 {count} 家成员反查入库，暂无重大司法风险记录"
        evidence_short = (
            f"{len(heavy)} 家成员已有风险记录（集团共 {count} 家）；代表：{rec_name(top)}"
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
            bonus = _row_bonus(
                members,
                group_streak,
                bool(prior_evidence)
                and _evidence_fingerprint(prior_evidence.get(group_name)) == _evidence_fingerprint(evidence_short),
                change,
            )
            candidate = {
                "key": group_name,
                "name": display + _streak_suffix(group_streak),
                "kind": "group",
                "streak": group_streak,
                "evidence": evidence,
                "evidence_short": evidence_short,
                "asset": asset,
                "asset_short": asset_short,
                "debt": debt,
                "window": "可触达",
                "action": "优先触达：谈集团层面预重整合作；成员逐户排产明细见 Base（触达前必核程序现状）"
                + bank_clause,
                "signal_date": max(signal_date(r) for r in members),
                "qcc_name": rec_name(asset_record or top),
                "qcc_label": short_label(rec_name(asset_record or top)),
                "qcc_url": qcc_url(rec_name(asset_record or top)),
                "group_affiliation": group_name,
                "note": note,
                "manual_snapshot": False,
                "_judicial": sum(judicial_points(r) for r in members),
                "_judicial_known": all(
                    judicial_item_count(r) == len(JUDICIAL_COUNT_KEYS) for r in members
                ),
            }
            candidates.append((_group_key(members, as_of, bonus), candidate))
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

    # 零司法信号门槛（2026-12-07 用户定版）：执/终/失/限 四项全 0 的候选不进名单，
    # 转「名单外重点观察」。集团行按全组成员司法点数之和判，单条行按自身判。
    zero_judicial_obs: list[dict[str, str]] = []
    bankruptcy_obs: list[dict[str, str]] = []

    def _gate_zero_judicial(label: str, reason_source: str) -> dict[str, str]:
        body = (
            f"{reason_source}，被执行/终本/失信/限高四项全 0——尚无司法程序可对接，"
            "本期只做名单外重点观察；一旦出现任一司法信号自动回到名单"
        )
        return {"kind": "zero_judicial", "name": label, "label": label, "body": body, "text": f"{label}：{body}"}

    kept_candidates = []
    for score, candidate in candidates:
        points = float(candidate.pop("_judicial", 0.0))
        known = bool(candidate.pop("_judicial_known", False))
        if known and points <= JUDICIAL_GATE:
            src = "票交所在榜（商票逾期）" if "票交所" in text(candidate.get("evidence")) else "仅资产/规模信号"
            zero_judicial_obs.append(_gate_zero_judicial(candidate["key"], src))
            continue
        kept_candidates.append((score, candidate))
    candidates = kept_candidates
    group_candidates = [candidate for _, candidate in candidates]

    # 无线索单条不占推荐行；自身有信号且已查有资产的集团成员回到同一三轴队列。
    single_pool = [r for r in singles if has_asset(r)] + self_signals
    single_pool = sorted(single_pool, key=lambda r: rank_record(r, as_of), reverse=True)
    gated_singles = []
    for record in single_pool:
        if is_known_zero_judicial(record):
            src = "票交所在榜（商票逾期）" if "票交所" in text(record.get("信号源")) else "仅资产/规模信号"
            zero_judicial_obs.append(_gate_zero_judicial(rec_name(record), src))
            continue
        if bankruptcy_open(record):
            name = rec_name(record)
            body = bankruptcy_body(record)
            bankruptcy_obs.append(
                {"kind": "bankruptcy", "name": name, "label": name, "body": body, "text": f"{name}：{body}"}
            )
            continue
        gated_singles.append(record)
    single_pool = gated_singles

    def single_order(record: dict[str, Any]) -> float:
        """单一浮点总分 + 新鲜度加成；加分直接作用于连续分数，不再当同分兜底。"""
        streak = _streak(rec_name(record), week, history)
        evidence_short = short_signal_text(record)
        bonus = _row_bonus(
            [record],
            streak,
            bool(prior_evidence)
            and _evidence_fingerprint(prior_evidence.get(rec_name(record)))
            == _evidence_fingerprint(evidence_short),
            change,
        )
        return order_score(record, as_of) + bonus

    single_pool = sorted(single_pool, key=single_order, reverse=True)

    # 榜单必须让集团行与单条行按同一个总分混排。旧写法是「先排好集团、再接上单条」，
    # 于是只要集团数不足 10，所有集团行就会无条件霸占前排，全局排序根本没生效。
    pool: list[tuple[float, str, str, Any]] = [
        (score, candidate["key"], "group", candidate) for score, candidate in candidates
    ]
    pool += [(single_order(r), rec_name(r), "single", r) for r in single_pool]
    pool.sort(key=lambda item: item[0], reverse=True)

    picked, recent = _select_lineup(pool, history, prior_list, week)

    all_candidates = []
    for index in picked:
        _, key, kind, item = pool[index]
        new_face = key not in recent
        if kind == "group":
            candidate = dict(item)
            if new_face and int(candidate.get("streak") or 1) < 2:
                candidate["name"] = str(candidate["name"]) + NEW_FACE_TAG
        else:
            streak = _streak(rec_name(item), week, history)
            candidate = _single_candidate(item, as_of, streak, new_face)
        candidate["new_face"] = new_face
        all_candidates.append(candidate)
    new_face_keys = [c["key"] for c in all_candidates if c.get("new_face")]

    flagged_obs = [
        {
            "kind": "flagged",
            "name": rec_name(r),
            "label": rec_name(r),
            "body": f"{flag_reasons(r)}；权属核清前视同待评、暂不进名单（判读方法见附录F）",
            "text": f"{rec_name(r)}：{flag_reasons(r)}；权属核清前视同待评、暂不进名单（判读方法见附录F）",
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
    observations = (
        bankruptcy_obs + flagged_obs[:3] + zero_judicial_obs + group_watch + flagged_obs[3:] + no_clue_obs
    )[:MAX_OBSERVATIONS]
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
    # 2026-12-09 用户定版：违约证据列每期都写全，不再有「同上期」占位。
    rendered_evidence = {
        c["key"]: str(c.get("evidence_short") or c.get("evidence") or "") for c in all_candidates
    }
    stale_rows = 0  # 保留字段供 ledger 兼容；压缩口径已废止。
    changes = _list_changes(list_keys, prior_list)
    previous_windows = (last_sent.get("window_stats") or {}).get("win")
    previous_total = (last_sent.get("window_stats") or {}).get("total")
    pending = [r for r in records if "待核实" in text(r.get("窗口状态"))]
    pending_dates = [
        d for d in (parse_date_value(r.get("查核日期"), as_of) for r in pending) if d is not None
    ]
    pending_stale: dict[str, Any] = {}
    if pending_dates:
        oldest = min(pending_dates)
        days = (as_of.date() - oldest).days
        if days >= 14:
            pending_stale = {"count": len(pending), "since": oldest.isoformat(), "days": days}
    delta = dict(change)
    delta.update(
        {
            "entered": [str(k) for k in changes.get("new") or []],
            "new_faces": new_face_keys,
            # 只算「在跟行」的进出：轮换进来的新面孔是机制，不该把空转周伪装成有变化。
            "entered_incumbent": [str(k) for k in changes.get("new") or [] if str(k) not in new_face_keys],
            "left": [str(k) for k in changes.get("dropped") or []],
            "closed": [item["name"] for item in closed_recent],
            "prior_first_row": str((last_sent.get("list_keys") or [""])[0]) if last_sent.get("list_keys") else "",
            "window_baseline": bool(previous_windows),
            "window_delta": window_delta(stats["win"], previous_windows),
            "total_delta": (
                int(stats["total"]) - int(previous_total)
                if isinstance(previous_total, int) and previous_total
                else None
            ),
            "pending_stale": pending_stale,
            # 查核已判定注销/吊销、但窗口状态还没回写成「已关闭」：仍挂在可触达计数里。
            "pending_close": [
                rec_name(r)
                for r in records
                if any(k in text(r.get("存续状态")) for k in ("注销", "吊销"))
                and "已关闭" not in text(r.get("窗口状态"))
            ],
            "evidence_changed": [
                {"key": key, "before": str(prior_evidence.get(key)), "after": after}
                for key, after in rendered_evidence.items()
                if prior_evidence.get(key)
                and _evidence_fingerprint(prior_evidence.get(key)) != _evidence_fingerprint(after)
            ],
        }
    )
    # 短稿判定只看「实打实的新事」：新信号／在做跟的行换人／证据变化／新增关闭。
    # 轮换进来的新面孔和它们顶掉的队尾行属于机制，不算新事——否则短稿再也不会出现。
    short_mode = bool(
        delta.get("baseline")
        and not delta.get("new_signals")
        and not delta.get("entered_incumbent")
        and not delta.get("evidence_changed")
        and not delta.get("closed")
    )
    report = Report(
        week=week,
        issue_date=issue,
        data_date=as_of.date().isoformat(),
        run_id=run_id,
        stats=stats,
        recent_review_dates=reviews,
        candidates=all_candidates,
        observations=observations,
        flagged=[
            {"name": rec_name(r), "reason": flag_reasons(r), "detail": ownership_detail(r)}
            for r in flagged_records
        ],
        self_signal_names=self_signal_names,
        override_groups=override_groups,
        reviewed_count=reviewed_count,
        list_keys=list_keys,
        unparsed_judicial=unparsed_judicial_records(reach),
        closed_recent=closed_recent,
        list_changes=changes,
        stale_rows=stale_rows,
        delta=delta,
        short_mode=short_mode,
        reviewed_this_week=delta.get("reviewed") or [],
        prior_document_url=str(last_sent.get("document_url") or ""),
        digests=digest_map(records, as_of),
        # 基线存的就是本期实际渲染的证据文本（取压缩前原文，无占位符）。
        evidence_map=dict(rendered_evidence),
    )
    report.news_items = _news_items(report)
    attach_prior_projects(report, project_index)
    attach_realestate(report)
    report.suppressed_news = {
        key for key, value in report.news_items.items() if prior_news.get(key) == value
    }
    # 2026-12-03 用户定版：新信号不挤名单（名单按三轴稳定排序），一律进附录单列。
    record_by_name = {rec_name(r): r for r in records}
    listed = set(list_keys)
    rows = []
    for item in delta.get("new_signals") or []:
        record = record_by_name.get(item["name"])
        if record is None:
            continue
        bundle = _single_candidate(record, as_of, 1)
        rows.append(
            {
                "name": bundle["key"],
                "on_list": bundle["key"] in listed,
                "evidence": bundle["evidence"],
                "debt": bundle["debt"],
                "asset": bundle["asset"],
                "signal_date": bundle["signal_date"],
                "action": "先核财产线索权属与执行案件现状，再决定是否跟进（触达前必核程序现状）",
                "qcc_url": bundle["qcc_url"],
                "qcc_label": bundle["qcc_label"],
                "why": item.get("why") or "",
            }
        )
    report.new_signal_rows = rows
    return report


# ───────────────────────────── XML 与私聊摘要（纯渲染） ─────────────────────────────


def x(value: Any) -> str:
    return escape(str(value), {"\r": "", "\n": "<br/>"})


def _brief_evidence(value: Any, limit: int = 34) -> str:
    """结论段里的证据对比只留主干，避免整段上周原话塞进一条 li。"""
    raw = str(value or "").split("；")[0].strip()
    return raw[:limit] + ("…" if len(raw) > limit else "")


def _evidence_fingerprint(value: Any) -> str:
    """判断「证据是否变化」时忽略措辞调整，只比事实。

    行文从「22 家成员集中出现风险记录」改为「21 家成员已有风险记录（集团共 22 家）」
    属表述统一，不算本期新变化；成员数从 22 变 21 才算。
    """
    raw = str(value or "")
    raw = re.sub(r"（集团共\s*\d+\s*家）", "", raw)
    raw = raw.replace("集中出现风险记录", "出现风险记录").replace("已有风险记录", "出现风险记录")
    return raw.strip()


def _head_names(names: list[str], limit: int = 3) -> str:
    """摘要里点名前几个，超出要报真实总数。

    2026-12-10 定版：这期名单 6 在跟＋4 新面孔（高分补位顶掉一行），旧写法
    `entered[:3]` 只列 3 家、又不说第 4 家，读起来像只有 3 家新进——
    与留档的 4 家对不上，属于少报。
    """
    head = "、".join(str(n) for n in names[:limit])
    if len(names) > limit:
        return f"{head} 等 {len(names)} 家"
    return head


def render_summary(report: Report) -> str:
    """单行摘要：lark-cli 的 --text 含换行会切到 user 身份并要求
    im:message.send_as_user，单行才能稳定走 bot 私聊。"""
    windows = report.stats["win"]
    shown = [
        f"{key} {windows.get(key, 0)}"
        for key in ("可触达", "疑似关闭", "待核实", "已关闭")
    ]
    window_line = f"在库 {report.stats['total']} 条：" + "｜".join(shown)
    if (report.delta or {}).get("window_baseline") and not (report.delta or {}).get("window_delta"):
        window_line += "（与上期一致）"
    top_names = (
        "、".join(
            c["name"].split("（连续第")[0].split(NEW_FACE_TAG)[0] for c in report.candidates[:3]
        )
        or "本期无推荐行"
    )
    delta = report.delta or {}
    if not delta.get("baseline"):
        change_line = "本期建立对比基线，下周起只报变化。"
    elif report.short_mode:
        fresh_names = [str(k) for k in delta.get("new_faces") or []]
        change_line = (
            f"本期无新信号（复核 {len(report.reviewed_this_week)} 家），"
            + (
                f"名单换进 {len(fresh_names)} 行新面孔：{_head_names(fresh_names)}。"
                if fresh_names
                else "名单与上期一致。"
            )
        )
    else:
        bits = []
        new_signals = delta.get("new_signals") or []
        if new_signals:
            bits.append("新信号：" + _head_names([item["name"] for item in new_signals]))
        if delta.get("entered"):
            bits.append("新进：" + _head_names(list(delta["entered"])))
        if delta.get("left"):
            bits.append("移出：" + _head_names(list(delta["left"])))
        change_line = ("本期变化：" + "；".join(bits) + "。") if bits else "本期无名单变动。"
    parts = [
        f"【濒危企业信号周报 W{report.week}】",
        f"期号日期：{report.issue_date}；数据截至：{report.data_date}。",
        window_line + "。",
        change_line,
        f"本期推荐 {len(report.candidates)} 行，前三：{top_names}。",
    ]
    if report.override_groups:
        parts.append(
            f"口径提醒：{'、'.join(report.override_groups)} 那行的数字是 2026-11-18 照企查查页面手工抄的，"
            "不是系统现查，谈之前请核对。"
        )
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


def _prior_xml(report: Report) -> list[str]:
    """存量接洽主体再度出险——放在正文最前面（业务负责人 2026-12-09 要求）。

    原话：「曾经我谈过的某一个项目，它有可能要破产了……意味着我们有机会去介入了，
    就重新把这个事情又捡起来了」「不要列在附录里边，要放在这里面，把它提到前面去」。
    所以这一段排在「本周结论」之前。这是旧卷信息唯一的呈现处——2026-12-10 用户说
    「附录J可以去掉了」，原来挂在附录里的那张全量旧卷索引已整节删除，别再加回来。

    2026-12-10 用户定版：只留一个书面标题＋逐家条目，原来那段橙色说明框（为什么排最前、
    生气曲线、旧卷需重核）整块删掉——道理读者已经知道，文档里不重复讲。
    """
    if not report.prior_projects:
        return []
    by_name = {str(c.get("qcc_name") or c["key"]): c for c in report.candidates}
    rows = []
    for item in report.prior_projects:
        candidate = by_name.get(str(item.get("name") or "")) or by_name.get(str(item.get("key") or ""))
        folders = item.get("folders") or []
        links = "；".join(
            f'<a href={quoteattr(folder["url"])}>{x(folder["label"] or "旧卷")}</a>' for folder in folders[:2]
        )
        samples = [name for folder in folders[:1] for name in (folder.get("projects") or [])[:2] if name]
        bits = [f"台账登记 {int(item.get('project_count') or 0)} 个项目"]
        if samples:
            bits.append(f"旧项目 {'、'.join(samples)}")
        if links:
            bits.append(f"旧卷 {links}")
        if candidate is not None:
            bits.append(f"现在 {candidate.get('debt') or ''}")
            window = str(candidate.get("window") or "")
            if window:
                bits.append(window)
        rows.append(f"<li><b>{x(item['name'])}</b>：" + "；".join(b for b in bits if b) + "</li>")
    if not rows:
        return []
    parts = [
        "<h2>🔁 存量接洽主体再度出险（优先复盘）</h2>",
        "<ul>",
        *rows[:10],
        "</ul>",
    ]
    if len(rows) > 10:
        parts.append(f"<p>另有 {len(rows) - 10} 家同样有旧卷，需要时按项目名在【1、项目信息】台账里翻。</p>")
    return parts


def _equity_lines(report: Report, candidate: dict[str, Any]) -> list[str]:
    """名单详情里的一到两条：这家归谁、做过哪些项目。

    数据来自企查查实控人/股东/国有土地受让，核对后存在 state/realestate_facts.json。

    2026-12-10 用户定版：不再单列一节、也不用业务负责人的口语标题，直接并进每家的详情里。
    2026-12-14 用户定版：查到什么写什么——系属那部分没有就不出「股权」行，
    项目那部分没有就不出「开发项目」行，两样都没有这条详情干脆不出现。
    """
    entries = [item for item in (getattr(report, "realestate", None) or []) if item]
    if not entries:
        return []
    want = {
        str(candidate.get("key") or ""),
        str(candidate.get("name") or ""),
        str(candidate.get("qcc_name") or ""),
    }
    want.discard("")
    hit = None
    for item in entries:
        have = {
            str(item.get("key") or ""),
            str(item.get("name") or ""),
            str(item.get("qcc_name") or ""),
        }
        have.discard("")
        if want & have:
            hit = item
            break
    if hit is None:
        return []
    lines: list[str] = []
    bits = []
    if hit.get("faction"):
        bits.append(f"集团归属 {x(hit['faction'])}")
    if hit.get("holder"):
        bits.append(f"直接股东 {x(hit['holder'])}")
    if hit.get("controller"):
        bits.append(f"实际控制人 {x(hit['controller'])}")
    if bits:
        lines.append(f"<li><b>股权</b>：{'；'.join(bits)}</li>")
    projects = hit.get("projects") or []
    if projects:
        detail = "；".join(x(project) for project in projects)
    elif hit.get("project_note"):
        detail = x(hit["project_note"])
    else:
        detail = ""
    if detail:
        # 括号紧接在正文后面，先剥掉正文与括号内容各自尾部的句号，避免「核查。（…为准。）」这种叠标点。
        if hit.get("caution"):
            detail = detail.rstrip("。") + f"（{x(hit['caution']).rstrip('。')}）"
        if hit.get("as_of"):
            detail += f"；核对于 {x(hit['as_of'])}，来源 企查查"
        lines.append(f"<li><b>开发项目</b>：{detail}</li>")
    return lines


def render_xml(report: Report) -> str:
    """按已核验样板 ZG7fdUyoEow2OwxbTkWciWChnJu revision 37 渲染。"""
    windows = report.stats["win"]
    latest_check = report.recent_review_dates[-1][5:] if report.recent_review_dates else ""
    check_note = f"（{latest_check} 企查查复核确认现存状态）" if latest_check else ""
    closed_note = f"（本周新增关闭 {len(report.closed_recent)} 家，见附录G）" if report.closed_recent else ""
    stats_xml = _window_stats_xml(report) + closed_note
    parts: list[str] = [
        f"<title>濒危企业信号周报 W{report.week}（{report.issue_date}）</title>",
        (
            f"<p>起草：项目维护者（AI 协助）｜数据截至 {report.data_date}{check_note}｜"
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
    delta = report.delta or {}
    baseline = bool(delta.get("baseline"))
    reviewed = report.reviewed_this_week
    new_signals = delta.get("new_signals") or []
    entered = [str(k) for k in delta.get("entered") or []]
    left = [str(k) for k in delta.get("left") or []]
    evidence_changed = delta.get("evidence_changed") or []
    closed_now = delta.get("closed") or []
    review_days = len(report.recent_review_dates)
    conclusions: list[tuple[str, str]] = []

    # 1. 本期发生了什么（变化优先）：这一条不一定出现，但出现就说人话。
    if not baseline:
        opening = (
            f"<li seq=\"auto\">本期建立对比基线：近7天查核 {review_days} 天、复核 {len(reviewed)} 家，"
            f"名单 {len(report.candidates)} 家；下周起只报与本期相比的变化。</li>"
        )
    elif report.short_mode:
        fresh_names = [str(k) for k in delta.get("new_faces") or []]
        opening = (
            f"<li seq=\"auto\"><b>本期无新信号</b>：近7天查核 {review_days} 天、复核 {len(reviewed)} 家；"
            + (
                f"名单按新面孔规则换进 {len(fresh_names)} 行——{x('、'.join(fresh_names))}"
                f"（近 {NEW_FACE_COOLDOWN} 期未在榜），其余 {len(report.candidates) - len(fresh_names)} 行与上期一致、证据未变。"
                if fresh_names
                else f"名单 {len(report.candidates)} 家与上期一致，证据未变——名单不需要重新看，本周可不动。"
            )
            + "</li>"
        )
    else:
        pieces = []
        if new_signals:
            pieces.append(f"新增信号 {len(new_signals)} 家")
        if entered:
            pieces.append(f"新进 {len(entered)} 行")
        if left:
            pieces.append(f"移出 {len(left)} 行")
        if evidence_changed:
            pieces.append(f"证据变化 {len(evidence_changed)} 行")
        if closed_now:
            pieces.append(f"新增关闭 {len(closed_now)} 家")
        # 数据面变化也放进第一条：名单没动但库里的数动了，同样是「看得出的变化」。
        window_delta_map = delta.get("window_delta") or {}
        for bucket in ("可触达", "已关闭", "待核实", "疑似关闭"):
            change = window_delta_map.get(bucket)
            if isinstance(change, int) and change:
                pieces.append(f"{bucket} {'+' if change > 0 else '−'}{abs(change)}")
        total_delta = delta.get("total_delta")
        if isinstance(total_delta, int) and total_delta:
            pieces.append(f"在库 {'+' if total_delta > 0 else '−'}{abs(total_delta)}")
        opening = (
            f"<li seq=\"auto\">近7天查核 {review_days} 天、复核 {len(reviewed)} 家；<b>本期变化</b>："
            + (x("、".join(pieces)) if pieces else "名单与数据面均无变化")
            + "。</li>"
        )
    conclusions.append(("", opening))

    # 2. 新信号点名：本周真正的新闻，排第一优先级。
    if new_signals:
        named = []
        for item in new_signals[:4]:
            asset = f"，{item['asset']}" if item.get("asset") else ""
            named.append(f"<b>{x(item['name'])}</b>（{x(item['tags'])}{x(asset)}）")
        more = f"（其余 {len(new_signals) - 4} 家同列附录I）" if len(new_signals) > 4 else ""
        with_asset = sum(1 for item in new_signals if "暂无公开线索" not in str(item.get("asset") or ""))
        notes = []
        if with_asset < len(new_signals):
            notes.append(f"{len(new_signals) - with_asset} 家普通账号权限内暂无公开线索")
        in_list = [item["name"] for item in new_signals if item["name"] in {c["key"] for c in report.candidates}]
        tail = (
            (
                f"——其中 {'、'.join(in_list)} 走「新面孔」位进了名单"
                if in_list
                else "——都不动名单（在跟行按信号强度→资产体量稳定排序，只有队尾的新面孔位换人）"
            )
            + ("；" + "；".join(notes) if notes else "")
            + "；逐家明细见附录I"
        )
        conclusions.append(
            ("new_signal", "<li seq=\"auto\"><b>本期新信号</b>：" + "；".join(named) + x(more) + tail + "</li>")
        )

    # 3. 名单变动（必报）：与上一次实际发出的稿比。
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
            fresh_count = sum(1 for c in report.candidates if c.get("new_face"))
            conclusions.append(
                (
                    "",
                    "<li seq=\"auto\"><b>名单变动</b>："
                    f"本期 {len(report.candidates)} 行＝{len(report.candidates) - fresh_count} 行在跟"
                    f"＋{fresh_count} 行本期新面孔；"
                    + "；".join(detail)
                    + "（常驻行不重复点名）。</li>",
                )
            )
        else:
            conclusions.append(
                ("list_change", "<li seq=\"auto\"><b>名单变动</b>：与上期一致，无新进或移出。</li>")
            )

    # 4. 在榜行证据变化：只在真变了的时候点名，且写清 before→after。
    if evidence_changed:
        named = []
        for item in evidence_changed[:4]:
            named.append(
                f"<b>{x(item['key'])}</b>（{x(_brief_evidence(item['before']))} → {x(_brief_evidence(item['after']))}）"
            )
        more = f"；另有 {len(evidence_changed) - 4} 行变化见 Base" if len(evidence_changed) > 4 else ""
        conclusions.append(
            ("evidence_changed", "<li seq=\"auto\"><b>证据变化</b>：" + "；".join(named) + x(more) + "。</li>")
        )

    # 5. 优先关注（必报项：必给「该看谁」，但首行没换时明确说没换，不装作新发现）。
    if report.candidates:
        top_names = "、".join(c["name"] for c in report.candidates[:2])
        prior_top = str((report.delta.get("prior_first_row") or "")).split("（连续第")[0]
        current_top = str(report.candidates[0]["key"])
        if baseline and prior_top:
            if prior_top == current_top:
                lead = f"优先关注仍是<b>{x(top_names)}</b>：与上期一致，首行无需重新评估。"
            else:
                lead = f"首行换成<b>{x(top_names)}</b>（上期首位 {x(prior_top)}）：按信号强度、资产线索和新鲜度排序居前。"
        else:
            lead = f"优先关注<b>{x(top_names)}</b>：按信号强度、资产线索和新鲜度排序居前。"
        conclusions.append(("", f"<li seq=\"auto\">{lead}</li>"))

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
    # 2026-12-09 业务负责人要求：以前接触过、现在又出险的企业提到正文靠前（2026-12-10 起附录那节已删）。
    parts.extend(_prior_xml(report))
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
    if report.short_mode and report.candidates:
        prior_html = (
            f'<a href={quoteattr(report.prior_document_url)}>上期文档</a>'
            if report.prior_document_url
            else "上期文档"
        )
        fresh_count = sum(1 for c in report.candidates if c.get("new_face"))
        keep = len(report.candidates) - fresh_count
        parts.append(
            f"<p>本期 {fresh_count} 行新面孔（下方展开）；其余 {keep} 行与上期一致，"
            f"不再重复展开——逐家明细见{prior_html}或附录B 信号池 Base。</p>"
        )
    expanded_rows = [
        (index, candidate)
        for index, candidate in enumerate(report.candidates, 1)
        if not report.short_mode or candidate.get("new_face")
    ]
    for index, candidate in expanded_rows:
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
                # 2026-12-10 用户定版：这家是谁的、做过哪些项目，并进详情，不单列一节。
                *_equity_lines(report, candidate),
                f"<li><b>时机</b>：信号日期 {x(candidate['signal_date'] or '待核')}；{x(candidate['window'])}，触达前仍须核程序现状。</li>",
                f"<li><b>建议动作</b>：{x(action)}</li>",
                "</ul>",
            ]
        )
        if candidate["manual_snapshot"]:
            parts.append(
                "<p><b>数据来源提醒：</b>本行数字是 2026-11-18 照企查查页面手工抄录的，不是系统现查；"
                "谈之前请回页面逐项核对。</p>"
            )
    if not report.candidates:
        parts.append("<p>本期无可展开推荐企业。</p>")

    # 附录A 要引用的双分制常量，从 snapshot.scoring 取，保证文案与公式同源。
    _dc = _dual_constants()
    _w_risk, _w_opp, _j_w = _dc["W_RISK"], _dc["W_OPP"], _dc["J_W"]

    parts.extend(
        [
            '<h2 folded="true">附录</h2>',
            '<h3 folded="true">附录A 方法与口径</h3>',
            (
                # 2026-12-22 切换双分制后，这段必须跟着改：报告里写的算法不能和
                # 实际排序不一致，否则读者按口径复算会对不上数。
                f"<p><b>排序口径</b>（2026-12-22 定版，双分制）：每家企业算两个正交的 0–100 分，"
                f"<b>综合分＝风险分×{_w_risk:.1f} ＋ 机会分×{_w_opp:.1f}</b>，用它排序，"
                "外加本期变化加成（本周新查核且出现司法信号 +"
                f"{FRESH_SIGNAL_BONUS:g}，证据有更新 +{EVIDENCE_CHANGED_BONUS:g}，"
                f"连续 ≥3 期无变化 −{STALE_PENALTIES[1][1]:g}，≥5 期 −{STALE_PENALTIES[0][1]:g}）。</p>"
                "<p><b>为什么拆成两个分</b>：旧口径把三样东西压成一个数，其中"
                "「司法压力」名义占 0.35 权重，但它用软饱和 x/(x+100) 之后，"
                "全库均值只有 0.055——实际只贡献约 2 分，等于三成五的权重形同虚设。"
                "而司法执行记录恰恰是预重整最该看的先行指标。"
                "拆开后风险分里司法是主项，386 家里没有一家是 0，它真的参与排序。</p>"
                f"<p><b>① 风险分（判「会不会倒」，回测看这个）</b>＝100 × (基础分^0.60 × 司法强度^0.40) × 新鲜度（与机会分严格正交，不重复计入财产线索数）。"
                "司法三态统一映射到严格单调的司法强度轴："
                "查过为零＝0.12（保留票交所在榜违约证据地板，压在有司法之下）；"
                "未查＝0.18（未核实不确定性）；"
                "有记录＝0.25 ＋ 0.75 × log归一(加权司法数, 3000) ∈ (0.25, 1.0]。"
                f"司法加权＝被执行×{_j_w['执']:g} ＋终本×{_j_w['终']:g} ＋失信×{_j_w['失']:g} "
                f"＋限高×{_j_w['限']:g}（失信/终本直指无力清偿，权重最高；限高为伴生衍生措施权重最低）。</p>"
                f"<p><b>② 机会分（判「值不值得碰」）</b>＝100 × 资产规模^0.6 × 线索丰富度^0.3 × 可触达^0.1，"
                "各项对数压缩。1亿=0.12／10亿=0.29／100亿=0.56／1000亿=0.83。"
                "注意「预估价值」是名下财产线索的评估值，不是净资产、更不是可回收金额，"
                "只做相对比较，不可当债权保障；历史免费页 9999+ 亿封顶口径按 T1 过线值 10 亿保守参与计算。</p>"
                "<p><b>③ 新鲜度与基础分</b>：新鲜度按 0.5 的半衰期衰减，半衰期按来源分档"
                "（票交所当期在榜 120 天／延迟披露 150 天／集团母体风险 180 天／实体穿透零命中 365 天）——"
                "月频榜单的一期有效窗至少 30 天，用 45 天会让同一批企业仅因「月中/月末」差出一倍分。"
                "基础分按来源定（当期在榜 1.00／集团母体风险 0.85／延迟披露 0.70／零命中 0.15），"
                "表达的是「这条线索有多硬」：承兑人自己欠票款最直接，母体有病不等于本体有病。</p>"
                "<p><b>集团聚合</b>：风险取最强成员（集团曝光由最出险的那家代表），"
                "机会按成员累加后打折（最大成员全额 + 其余成员合计×0.35，封顶 100）——"
                "集团资产是可累加的整体，但不能让家数直接乘上去。同集团只列一行；"
                "自身有在榜信号且已查有资产的成员按自身事实单列。衰减只影响排序，不写回 Base。</p>"
                "<p><b>旧口径对照</b>（已停用，留作回测对照组）："
                f"综合分＝100 ×（信号新鲜度×{TOTAL_WEIGHTS[0]:.2f} ＋ 资产体量×{TOTAL_WEIGHTS[1]:.2f} "
                f"＋ 司法压力×{TOTAL_WEIGHTS[2]:.2f}）。"
                f"资产体量＝{TIER_VALUE['T1']:.1f}/{TIER_VALUE['T2']:.1f}/{TIER_VALUE['T3']:.1f}/"
                f"{TIER_VALUE['T4']:.1f}/{TIER_VALUE['T5']:.1f}（T1→T5）为主，"
                f"未查核但已有线索按 {PENDING_TIER_VALUE:.2f} 计。"
                f"司法压力软饱和 x/(x+{JUDICIAL_K:g})。"
                "预估 ≥1000 亿凡属企查查免费页口径（疑关联方资产混入）一律压到 10 亿参与排序，"
                "不当真实体量引用。</p>"
                "<p><b>地域口径</b>（2026-12-22 定版）：被推荐与被触达的主体限川渝"
                "（四川、重庆）；<b>集团母体与关联平台不受地域限制</b>——母体注册在宁波、深圳、上海很常见，"
                "它的作用是判断「这家人有没有病」，不是拿来接触的，砍掉母体就看不出风险。"
                "分公司按分公司所在地判，不按母体注册地（「福建X公司武隆分公司」算重庆）。"
                "表01 无地域字段，只能按名称里的行政区划推断；<b>名称判不出的放行</b>，"
                "不因判不出就砍掉——错杀一个真商机的代价大于多留一个外省企业。</p>"
                "<p><b>交叉验证</b>（2026-12-22 定版）：同一家企业被多个独立来源命中时<b>不重复登记</b>，"
                "只记「交叉验证源」与「交叉命中数」。两个独立来源指向同一家，说明这不是误报，"
                "所以<b>延长半衰期</b>（120→180 天）并在排序上加 "
                f"{CROSS_HIT_BONUS:g} 分。这里特意<b>不给综合分加常数</b>——那会把名单进一步推向"
                "「已经出事」的一端，而要找的是还没出事的。延长半衰期的含义是「这个结论能信得更久」，"
                "对新信号几乎无影响，对三个月前的老信号影响最大。</p>"
                "<p><b>欠税源口径</b>（2026-12-22 接入）：欠税公告数取自企查查累计公告期数"
                "（非欠税金额，条数多说明长期欠缴，也可能是历史遗留已结清，只作证据强度不作金额引用）。"
                "<b>三态不可合并</b>：空=未查、0=查过无欠税、&gt;0=有欠税。"
                "它与票交所同时命中即构成交叉验证，自动延长半衰期——"
                "这是<b>唯一一条不需要人工填字段的交叉来源</b>。"
                "查过无欠税（0）<b>不构成</b>第二个源，否则「没问题」会被当成证据提分。"
                "司法与破产不进此列：它们已在风险分的司法项里计过，再当交叉源是重复计分。</p>"
                "<p><b>在榜期数口径</b>：「连续第 N 期在榜」按本地名单留档逐周计数（留档含 W4 及以后，W4 名单按当周实际发出的稿回填；"
                "W1–W3 未留档不计入，故该数字是下限而不是绝对期数）。</p>"
                f"<p><b>名单构成口径</b>（2026-12-09 定版）：共 {MAX_ROWS} 行＝至多 {MAX_ROWS - NEW_FACE_SLOTS} 行在跟"
                f"（上期已在榜、继续跟进）＋至少 {NEW_FACE_SLOTS} 行「本期新面孔」（近 {NEW_FACE_COOLDOWN} 期未上过榜、"
                "按同一套排序从候补里取头部）。目的是不让名单一周一周复读同一批：每期至少有 "
                f"{NEW_FACE_SLOTS} 行是新出现的，换出去的行在本期「名单变动」里照常报移出。"
                "另有<b>一个高分补位</b>：候补里排在后面但本期总分严格高于最弱一行在跟的新面孔，"
                "可以顶掉那一行——此时名单变成本期 6 行在跟 ＋ 4 行新面孔（业务负责人 12-09 原话「这期应该是 4 个」）。"
                "只顶一行，新面孔不整批替换在跟行，既有在跟行的排序与判断不动。</p>"
                f"<p><b>集团行与公司行配比</b>（2026-12-07 定版）：集团行至多 {GROUP_ROW_CAP} 行，"
                f"其余 {MAX_ROWS - GROUP_ROW_CAP} 行留给单家主体。集团行是聚合信号，一行代表 20–30 家成员，"
                "占满名单会让读者通篇看到「某某系」却拿不到可联系的具体主体；反过来这是上限不是下限——"
                "某周有信号的集团不足 3 个时，由公司行补满，不为了凑数把「无新信号」的集团行拉进来。</p>"
                "<p><b>零司法信号不进名单</b>（2026-12-07 定版）：被执行/终本/失信/限高四项"
                "**都已有计数且全为 0** 的企业，不进名单，转「名单外重点观察」。理由是零诉讼不是预重整窗口——"
                "商票刚逾期、还没进司法程序，这时候去谈预重整没有着力点；等真出现任一司法信号会自动回到名单。"
                "集团行按全组成员司法点数之和判。**缺字段不等于 0**：司法标签里只有「现存无执行中案件」"
                "这类定性话术、没有四项计数的记录，视为「未核实」，照常参与排序，不适用本门槛。</p>"
                "<p><b>有破产申请的不按可触达列名</b>（2026-12-09 定版）：查核记录里写「破产申请 N 起」"
                "且 N>0 的企业，即使 Base 窗口状态仍是「可触达」，也不进名单，转「名单外重点观察」并逐步写明。"
                "理由是「可触达」的前提是还没进破产程序——破产一旦受理，谈的对手变成管理人、"
                "处置节奏由法院和债权人会议决定，这时候按普通债权上门谈是白跑；"
                "而能从预重整里拿到的东西，也只有程序内的债权人才谈得上。"
                "**只报数不下结论**：页面写的是「破产申请」不是「已受理」，所以口径是先核破产审查案号与受理裁定："
                "已受理的转程序内跟踪（附录D，找管理人）；未受理或已撤回的，回到名单按普通债权谈。"
                "破产申请为 0、或记录里根本没有这一项（早期记录没查过）的，照常参与排序——"
                "「没查」不等于「没有」。集团行不因单个成员被摘出，改为在该行动作里点出是哪家成员、核什么。</p>"
            ),
            (
                "<p><b>已知局限</b>：① 12 类信号源中目前仅 A 类（票交所名单、被执行类、集团反查联动）在产生数据，"
                "其余信号源接入后排序会变细；② 分数反映当前信号接入深度，不等于企业实际危险程度；"
                f"③ 资产数据为普通账号权限内可查口径，已逐家核实 {report.reviewed_count} 家/在库 {report.stats['total']} 家，覆盖持续扩大。"
                + (
                    f"④ 司法标签有 {len(report.unparsed_judicial)} 家写了数字但不是「执x/终x/失x/限x」写法，"
                    "解析不到、当期按 0 司法压力计，排序偏低："
                    + "、".join(report.unparsed_judicial[:5])
                    + ("等" if len(report.unparsed_judicial) > 5 else "")
                    + "。</p>"
                    if report.unparsed_judicial
                    else "</p>"
                )
            ),
            '<h3 folded="true">附录B 信号池 Base</h3>',
            f"<bookmark name=\"信号池 Base（全部 {report.stats['total']} 条明细、分数构成、信号日期）\" href={quoteattr(BASE_URL)}/>",
            '<h3 folded="true">附录C 查数进度</h3>',
            (
                f"<p>每天 09:30 一批、每次 ≤20 家（普通账号防风控；2026-12-01 起每天跑）；累计逐家核实 {report.reviewed_count} 家。"
                "后续以财产线索为主信号逐批查核；中登网不脚本化，周报不依赖特殊账号权限。</p>"
            ),
            (
                "<p><b>本期复核点名</b>："
                + (
                    x(
                        "；".join(
                            f"{item['name']}（{item['tags']}，{item['asset']}）"
                            for item in report.reviewed_this_week[:12]
                        )
                    )
                    + (f"；另有 {len(report.reviewed_this_week) - 12} 家见 Base" if len(report.reviewed_this_week) > 12 else "")
                    if report.reviewed_this_week
                    else "近7天无复核记录"
                )
                + "</p>"
            ),
            '<h3 folded="true">附录D 程序内跟踪</h3>',
            "<p>已进入破产程序的企业文书动态在库跟踪（仅作方法回测，不在商机名单）；触达前必核程序现状。</p>",
            '<h3 folded="true">附录E 经验规律</h3>',
            "<p>此前进入预重整程序的企业，进程序前普遍带被执行与失信记录——支撑本名单“司法记录密集＋尚未进入程序＝接触窗口”的判断；本名单不作企业风险定性。</p>",
            '<h3 folded="true">附录F 数据口径说明</h3>',
            "<ol>",
        ]
    )
    parts.append(
        "<li seq=\"auto\">「财产线索 N 条／预估 X 亿」是企查查页面的聚合展示口径：它把股东注入的资产、"
        "集团关联方、项目公司的财产一起算到这家公司名下，不等于这家公司自己名下能被债权人处置的财产。"
        "核这个数能不能当资产用，只看两样——自有司法标的（被执行、终本、失信、限高的金额）"
        "和自有资产（司法拍卖、询价评估标的）。</li>"
    )
    parts.append(
        "<li seq=\"auto\">页面数远大于自有标的，通常落在三种情形："
        "①资产在股东或集团名下——项目公司是空壳、员工个位数，被执行人其实是母公司，房企项目公司最常见；"
        "②资产是政府注入的公益性资产——城投、国企子公司名下有路桥管网在建工程，法律上不能查封拍卖；"
        "③线索混入关联方——同一实控人、同一集团的财产被一起挂到这家公司名下。"
        "三种情形下，那个「预估 X 亿」都不是能拿来谈对价的数。</li>"
    )
    if report.flagged:
        parts.extend(
            f"<li seq=\"auto\">{x(item['name'])}：{x(item.get('detail') or item['reason'])}。"
            "按自有口径重估后不进名单、不参与排序。</li>"
            for item in report.flagged
        )
        parts.append(
            "<li seq=\"auto\">这几家要谈就直接找真正的资产持有人（母公司或项目公司），"
            "并先查资产是否已被其他债权人查封、是否属于不能处置的公益性资产；"
            "对着空壳主体谈，谈不出结果。</li>"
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
    pending_close = (report.delta or {}).get("pending_close") or []
    if pending_close:
        parts.append(
            "<p><b>待回写</b>：以下企业在最近查核中已判定注销/吊销，但 Base 的窗口状态仍是原值，"
            "所以仍计入上方的「可触达」，也不在商机名单内——"
            + x("、".join(pending_close))
            + f"（共 {len(pending_close)} 家）。查数端回写窗口状态后会自动归位到「已关闭」。</p>"
        )
    if report.override_groups:
        parts.extend(
            [
                '<h3 folded="true">附录H 手工抄录的数据（谈之前核对）</h3>',
                (
                    f"<p>{x('、'.join(report.override_groups))}这一行不是从信号池查出来的，是 2026-11-18 "
                    "照企查查页面手工合并抄录的——集团成员几十家、Base 里口径不一，只能人工并成一行。"
                    "因此三件事要说清：①这一行的数字是 11-18 那天的，今天可能已经变了；"
                    "②成员家数、执行标的、财产线索金额，谈之前都要回企查查逐项核对；"
                    "③本报告只能保证「那天页面上是这么写的」，不能保证现在还是。"
                    "等这一行并入信号池实时口径，本附录会自动消失。</p>"
                ),
            ]
        )
    if report.new_signal_rows:
        parts.append('<h3 folded="true">附录I 本期新信号（未进名单）</h3>')
        parts.append(
            "<p>本期查核才出现的司法记录。名单仍按「信号强度 → 资产体量」稳定排序，"
            "不因新信号换人；这里单列给判断用，是否跟进由你定（触达前必核程序现状）。</p>"
        )
        parts.append("<ul>")
        for row in report.new_signal_rows[:20]:
            mark = "（本期已进名单）" if row["on_list"] else ""
            parts.append(
                f"<li><b>{x(row['name'])}</b>{x(mark)}：{x(row['evidence'])}；"
                f"负债 {x(row['debt'])}；{x(row['asset'])}；信号日期 {x(row['signal_date'] or '待核')}；"
                f"建议 {x(row['action'])}"
                f"（<a href={quoteattr(row['qcc_url'])}>{x(row['qcc_label'])}</a>）</li>"
            )
        if len(report.new_signal_rows) > 20:
            parts.append(f"<li>另有 {len(report.new_signal_rows) - 20} 家见附录B 信号池 Base。</li>")
        parts.append("</ul>")
    # 2026-12-10 用户：「附录J可以去掉了」。旧卷信息已在正文「存量接洽主体再度出险」逐家给出，
    # 附录不再重复一遍全量索引。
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
            _read_only_history(cfg, LAST_SENT_FILE),
            load_project_index(cfg),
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
            "short_mode": report.short_mode,
            "change_summary": {
                "baseline": bool(report.delta.get("baseline")),
                "reviewed": len(report.reviewed_this_week),
                "new_signals": [item["name"] for item in report.delta.get("new_signals") or []],
                "changed": [item["name"] for item in report.delta.get("changed") or []],
                "entered": report.delta.get("entered") or [],
                "left": report.delta.get("left") or [],
                "evidence_changed": [item["key"] for item in report.delta.get("evidence_changed") or []],
                "prior_document_url": report.prior_document_url,
            },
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


def _write_last_sent(cfg: Config, ledger: dict[str, Any]) -> None:
    """记录「周四 16:00 那一版周报」，作为下期对比基线。

    2026-12-09 用户定版：只有计划任务那一版推进基线。界面上点「立即运行」是预览，
    不写这个文件——否则预览稿会被当成下期基线，点一次换掉 3 行在跟企业，再点又换 3 行。
    同周重发（--r2）仍覆盖：它在周四 16:00±30 分窗口内，属于正式稿的重发。
    """
    payload = {
        "week": ledger.get("week"),
        "issue_date": ledger.get("issue_date"),
        "run_id": ledger.get("run_id"),
        "document_url": ledger.get("document_url") or "",
        "sent_at": now_shanghai().isoformat(timespec="seconds"),
        "list_keys": list(ledger.get("list_keys") or []),
        "evidence_map": dict(ledger.get("evidence_map") or {}),
        "news_items": dict(ledger.get("news_items") or {}),
        "digests": dict(ledger.get("digests") or {}),
        "window_stats": dict(ledger.get("window_stats") or {}),
        "short_mode": bool(ledger.get("short_mode")),
    }
    _atomic_write_json(cfg.state_dir / LAST_SENT_FILE, payload)


def _commit_week_histories(cfg: Config, week: int, ledger: dict[str, Any]) -> None:
    """周历史留档：同一周以最后一次发送为准（早先的草稿不得成为当周口径）。"""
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


def _frozen_report_input(artifacts: Path, ledger: dict[str, Any]) -> list[dict[str, Any]] | None:
    """从账本登记的冻结快照文件恢复本期输入；取不到返回 None（由调用方退回实时表）。

    2026-12-23：周报从 `fetched` 起就把输入落盘为 records_*.json，续跑与首次运行
    都应以该文件为准。快照若重读实时表，一旦出稿后 01 被改动，04 记录的就是
    另一批数据，与已发出的周报对不上，回测的 Point-in-Time 前提也被破坏。
    """
    name = ledger.get("snapshot_filename")
    if not name:
        return None
    path = artifacts / name
    if not path.is_file():
        return None
    try:
        rows = load_fixture([path])
    except Exception:
        return None
    return rows or None


def _snapshot_after_send(
    as_of: datetime,
    ledger: dict[str, Any],
    *,
    adhoc: bool,
    records: Sequence[dict[str, Any]] | None = None,
    writer_module: Any = None,
) -> dict[str, Any]:
    """周报发完后追加一期 04 分数快照。

    2026-12-22 定版：01→04 此前没有任何自动触发，04 表建好却永远只有一期，
    回测永远凑不够 4~8 期。这里在 dm_sent 之后追加一次快照。

    绝不能影响周报本身：
    - 失败只记录、不抛错，周报已经发出去了，不能因为快照失败让整个流程看起来失败。
    - 一次性运行（adhoc）不写快照，避免同一天点两次「立即运行」产生两个批次。
      与 last_sent.json 只有周四 16:00 才推进基线的口径一致。

    adhoc 由调用点显式传入，**不读 ledger["preview"]**：核查 9 个历史 adhoc 账本，
    preview 有 7 个是 None、1 个是 False，只有 1 个是 True。靠账本字段判断，
    真实点「立即运行」时会写出一堆同日的杂批次。调用点本来就握着 adhoc 布尔值，
    那个才是准的。

    2026-12-23 修复：
    - `records` 传入本期报告实际使用的冻结快照（state/artifacts/records_*.json），
      不再重读实时 01 表。此前若周报出稿后表内数据变化，04 快照与当期周报对不上，
      回测会拿一份「没发过的分数」当历史。
    - 写入后补 `verify_sample()` 回读校验，失败如实回报（此前自动路径只建不验）。

    `writer_module` 是测试隔离用的注入点：离线测试必须能替换掉真实 `lark-cli`
    调用，否则在配置完整的生产机上跑测试会读真实 04 表、甚至写入。
    None 时按原逻辑导入 `snapshot.writer`。
    """
    if adhoc or ledger.get("report_kind") != "weekly_report":
        return {"ok": True, "skipped": "非计划任务周报，不写快照"}
    try:
        # snapshot 是 weekly 的子包，但本函数可能被别处的调度直接调用，
        # 不能假设 cwd/脚本目录已经在 sys.path 里，这里显式补一次。
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        from snapshot import core as snap_core

        snap_writer = writer_module
        if snap_writer is None:
            from snapshot import writer as snap_writer

        batch = snap_core.snapshot_batch_id(as_of)
        if batch in snap_writer.existing_batches():
            return {"ok": True, "skipped": f"批次 {batch} 已存在", "batch": batch}
        source = "frozen_report_input"
        rows = list(records or [])
        if not rows:
            source = "live_table_01"
            rows = snap_writer.fetch_all(TABLE_ID)
        if not rows:
            return {"ok": False, "error": "01 表为空且无冻结输入"}
        lineup, issue = _lineup_from_ledger(ledger)
        watch = _watch_from_ledger(ledger)
        # 2026-12-23：与 snapshot/run.py 统一取当天 00:00 CST，避免自动快照比手动回补多衰减一天。
        as_of = snap_core.parse_as_of(as_of.date().isoformat())
        scored = snap_core.rank_all([snap_core.score_one(r, as_of) for r in rows])
        records_out = (
            snap_core.build_detail_records(
                scored, batch=batch, as_of=as_of, lineup_names=lineup, watch_names=watch
            )
            + [snap_core.build_summary_record(scored, batch=batch, as_of=as_of)]
        )
        gap = snap_core.build_gap_record(scored, batch=batch, as_of=as_of)
        if gap:
            records_out.append(gap)
        snap_core.validate_records(records_out)
        created = snap_writer.create_records(records_out, live=True)
        checks = snap_writer.verify_sample(created, records_out)
        bad = [c for c in checks if not c.get("ok")]
        result = {
            "ok": not bad,
            "batch": batch,
            "written": len(created),
            "source": source,
            "rows_in": len(rows),
            "lineup_from": issue,
            "lineup_size": len(lineup),
            "watch_size": len(watch),
            "verify": checks,
        }
        if bad:
            result["error"] = f"04 回读校验失败 {len(bad)} 条"
        return result
    except Exception as exc:  # 快照是附加动作，任何异常都不得拖垮周报
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _lineup_from_ledger(ledger: dict[str, Any]) -> tuple[set[str], str | None]:
    """本期上榜名单直接取当次账本，比读目录里「最新一期」更准。"""
    keys = ledger.get("list_keys") or []
    names = {str(k).strip() for k in keys if str(k).strip()}
    return names, str(ledger.get("issue_date") or "") or None


def _watch_from_ledger(ledger: dict[str, Any]) -> set[str]:
    """本期观察区名单直接取当次账本（含破产申请/零司法/存疑观察行）。"""
    keys = ledger.get("watch_keys") or []
    return {str(k).strip() for k in keys if str(k).strip()}


def _send_dm(
    cfg: Config,
    message: str,
    idempotency_key: str,
    process_runner: Callable[..., Any],
) -> str:
    """私聊必须用本次账本唯一键：计划任务用当周 run_id，一次性运行用每次的账本名。"""
    result = run_lark(dm_args(cfg, message, idempotency_key), cfg, process_runner=process_runner)
    return _message_id(result.payload)


def _inside_schedule_window(as_of: datetime) -> bool:
    """当前时刻是否落在周四 16:00 ± 容差窗口内（=计划任务马上也会跑）。"""
    local = as_of.astimezone(TZ)
    if local.weekday() != SCHEDULE_WEEKDAY:
        return False
    minutes = local.hour * 60 + local.minute
    slot = SCHEDULE_HOUR * 60 + SCHEDULE_MINUTE
    return abs(minutes - slot) <= SCHEDULE_TOLERANCE_MIN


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
    prefetch_realestate: bool = False,
    snapshot_writer: Any = None,
) -> dict[str, Any]:
    """真实执行路径；本实现任务的测试只用假 process_runner。

    `snapshot_writer` 供离线测试注入假的 04 写入通道。不注入时快照会走真实
    `lark-cli`——这正是此前「离线测试实际打到真实表」的入口。
    """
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
                report = compose_report(cfg, records, as_of)
                if prefetch_realestate:
                    # 2026-12-14 用户定版：出周报前先用企查查 MCP 官方接口复核名单上的十家
                    # （股权穿透／集团归属／开发项目）。runner 不能调 MCP，所以在此暂停：
                    # 名单已冻结在 fetched 快照里，Agent 补完事实账再不带开关续跑，零漂移。
                    rows = _realestate_roster(report, cfg)
                    prefetch_name = f"realestate_prefetch_{dm_key}.json"
                    payload = {
                        "kind": "realestate_prefetch",
                        "run_id": run_id,
                        "week": week,
                        "as_of": as_of.date().isoformat(),
                        "ledger": ledger_name,
                        "snapshot_filename": ledger.get("snapshot_filename"),
                        "rows": rows,
                        "need": [row["name"] for row in rows if row.get("need")],
                        "howto": (
                            "逐家调企查查 MCP（get_actual_controller / get_shareholder_info / "
                            "get_land_grant_info），写批次 JSON 后执行 "
                            "python realestate_prefetch.py merge --input <批次>，"
                            "再跑 weekly_local.py --execute（不带 --prefetch-realestate）续点出稿。"
                        ),
                    }
                    _atomic_write_json(artifacts / prefetch_name, payload)
                    return {
                        "result": "realestate_prefetch_required",
                        "trigger": trigger,
                        "run_id": run_id,
                        "week": week,
                        "issue_date": issue,
                        "as_of": as_of.date().isoformat(),
                        "candidate_count": len(report.candidates),
                        "prefetch_file": str(artifacts / prefetch_name),
                        "need": payload["need"],
                        "rows": rows,
                    }
                xml_filename = f"weekly_w{week}_{dm_key}.xml"
                _atomic_write_text(artifacts / xml_filename, report.xml + "\n")
                summary = report.summary
                list_keys = report.list_keys
                watch_keys = [
                    str(obs.get("name") or "").strip()
                    for obs in (report.observations or [])
                    if str(obs.get("name") or "").strip()
                ]
                report_kind = "weekly_report"
                ledger = _transition(
                    ledger_path,
                    ledger,
                    "rendered",
                    report_kind=report_kind,
                    xml_filename=xml_filename,
                    summary=summary,
                    list_keys=list_keys,
                    watch_keys=watch_keys,
                    candidate_count=len(report.candidates),
                    manual_snapshot_groups=report.override_groups,
                    short_mode=report.short_mode,
                    digests=report.digests,
                    window_stats={"total": report.stats["total"], "win": report.stats["win"]},
                    evidence_map=dict(report.evidence_map or {}),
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
        if adhoc:
            message = PREVIEW_PREFIX + message
        message_id = _send_dm(cfg, message, dm_key, process_runner)
        # 2026-12-09 定版（用户要求）：只有周四 16:00 那一版计划任务推进对比基线。
        # 界面上点「立即运行」只是预览，照常建文档、发私聊，但不动 last_sent.json——
        # 否则预览稿会被当成下期基线，点一次就换掉 3 行在跟企业，再点一次又换 3 行，
        # 名单被连推若干个轮换周期（2026-12-09 连点两次即是如此）。
        baseline_updated = bool(ledger.get("report_kind") == "weekly_report" and not adhoc)
        ledger = _transition(
            ledger_path,
            ledger,
            "dm_sent",
            message_id=message_id,
            preview=bool(adhoc),
            baseline_updated=baseline_updated,
        )
        if baseline_updated:
            _write_last_sent(cfg, ledger)
        # 周历史只做留档（按最后一次发送覆盖当周），一次性运行不写，避免占用当周。
        if ledger.get("report_kind") == "weekly_report" and not adhoc:
            _commit_week_histories(cfg, week, ledger)
        # 2026-12-22：周报发出后追加 04 分数快照。失败不影响本函数结果，
        # 只在返回值里如实回报，供调用方和调度方看到。
        # 2026-12-23：显式传入本期报告实际使用的冻结输入，避免重读实时表后
        # 快照与已发出的周报不一致（回测会拿没发过的分数当历史）。
        # records 只在首次抓取分支存在；续跑（fetched/rendered）从落盘快照恢复。
        frozen = locals().get("records")
        if not frozen:
            frozen = _frozen_report_input(artifacts, ledger)
        snapshot_result = _snapshot_after_send(
            as_of, ledger, adhoc=adhoc, records=frozen, writer_module=snapshot_writer
        )
        if not snapshot_result.get("ok", True):
            print(
                f"[snapshot] 快照写入失败（周报已发出，不受影响）：{snapshot_result.get('error')}",
                file=sys.stderr,
            )
        # 2026-12-10 教训：adhoc 与计划任务会各发一条。当天 15:50 手动出稿、16:00 计划任务
        # 又自己跑了一次，结果两份文档、两条私聊、一周名单推了两轮。这里不拦（重发是正当需求），
        # 但把「计划任务随后还会再发一份」这件事显式回报给调用方，别让模型以为已经收工。
        pending = bool(adhoc and _inside_schedule_window(as_of))
        return {
            "result": "weekly_report_sent",
            "trigger": trigger,
            "run_id": run_id,
            "week": week,
            "document_url": ledger["document_url"],
            "message_id": message_id,
            "schedule_pending": pending,
            "snapshot": snapshot_result,
            **(
                {
                    "schedule_note": (
                        "本次是一次性运行，但正落在周四 16:00±"
                        f"{SCHEDULE_TOLERANCE_MIN} 分窗口内：计划任务稍后还会再发一份，"
                        "会另建文档、另发私聊；要么等它出最终稿，要么先跟用户说清再手动出。"
                    )
                }
                if pending
                else {}
            ),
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
    parser.add_argument(
        "--prefetch-realestate",
        action="store_true",
        help="只冻结本期名单并吐出「十家待复核清单」（含穿透/系属/项目缺口），不渲染、不发私聊；"
        "补完 state/realestate_facts.json 后去掉本开关再跑 --execute 续点出稿",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = Config(lark_cli=args.lark_cli, state_dir=args.state_dir)
    try:
        as_of = parse_as_of(args.as_of)
        if args.prefetch_realestate and not args.execute:
            raise WeeklyError("--prefetch-realestate 只能和 --execute 一起用；dry-run 不取真实名单")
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
            result = execute_weekly(
                cfg,
                as_of,
                mode=args.trigger,
                prefetch_realestate=args.prefetch_realestate,
            )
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
