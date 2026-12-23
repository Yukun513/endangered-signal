# -*- coding: utf-8 -*-
"""双分制打分公式 v2 · 定稿版

设计目标
--------
旧系统「综合分」只有 9 种取值、56% 的企业并列 6.7，排名实际由资产档决定。
本公式把它拆成两个正交的分，各自有足够分辨率，再合成排序用综合分。

  风险分（Risk）  0~100  判「它会不会倒」  —— 回测验证用这个
  机会分（Opp）   0~100  判「值不值得碰」  —— 名单排序主要看这个
  综合分（Total） 0~100  两者加权，用于周报排序

三个分各自独立存表（04·分数快照），互不覆盖。

输入字段（全部取自表01，不新增采集）
------------------------------------
风险分：信号源 / 信号明细 / 司法标签 / 财产线索数 / 信号日期 / 窗口状态
机会分：预估价值(亿) / 财产线索数 / 窗口状态

核心设计决策（均有数据依据）
--------------------------
1. 对数压缩，不用线性
   司法加权值 0~2052、预估价值 0.0001~3926 亿，都跨 3~7 个数量级。
   线性加权下 1 家富力（2050亿）压制全池。

2. 几何平均，不用加法
   加法下「票交所在榜」的固定分会把零司法企业顶到前列（实测 4 家零司法
   企业进前 15）。几何平均下任一维度接近 0 即整体压低。

3. 缺失 ≠ 零，严格三态
   司法标签：None=未查 / 0=查过无记录 / >0=有记录
   预估价值：None=未评 / 0=评了为零 / >0=有值
   未查与查过为零在业务上完全不同，公式分别处理，绝不合并。

4. 半衰期按月频对齐
   票交所是月频发布，一期榜单有效窗至少 30 天。原设 45 天导致同批企业
   仅因「月中/月末」差出一倍分数（6天=0.912 vs 38天=0.557），而它们来自
   同一期榜单。改为 120 天，月内波动 <20%。

5. 压缩上限按实测分位定
   司法加权值 P99=441、P100=2052。上限取 441 会让执x235 与执x1058 并列
   （旧系统 9.7 平顶的翻版）。取 3000 让头部保持区分。
"""
import math
import re
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))

# ============================================================
# 一、常量表
# ============================================================

# 司法严重度权重（与破产预重整法定破产原因对齐）：
#   失信(3.0) = 恶意违约/信用破产，金融抽贷加速
#   终本(2.5) = 法院查明无可供执行财产或暂难变现，直接指向「明显缺乏清偿能力」
#   被执行(1.5) = 进入强制执行但尚未完全变现，是预重整最关键的提前介入窗口
#   限高(0.5) = 一案一限高的伴生衍生措施，权重最低避免与执/终重复计分
J_W = {"执": 1.5, "终": 2.5, "失": 3.0, "限": 0.5}

# 来源可信度：信息含量决定基础分
SRC_BASE = {
    "票交所·当期在榜": 1.00,   # 承兑人自己欠票款，最直接的违约证据
    "集团母体风险": 0.85,       # 母体有病≠本体有病，需本体核实
    "票交所·延迟披露": 0.70,   # 信息滞后
    "实体穿透·零命中": 0.15,   # 查过没命中，本身即低风险证据
    "其他": 0.50,
}

# 半衰期（天）：按信号类型的持续性时间设定
HALFLIFE = {
    "票交所·当期在榜": 120,    # 月频发布，一期榜单有效窗≥30天
    "票交所·延迟披露": 150,
    "集团母体风险": 180,        # 被执行/限高是持续状态，非单次事件
    "实体穿透·零命中": 365,
    "其他": 120,
}

# 压缩标尺（按实测分布定，见文档字符串第 5 条）
JUDICIAL_CAP = 3000     # 司法加权值压缩上限
VALUE_CAP = 4000        # 预估价值（亿）压缩上限
CLUE_CAP = 999          # 财产线索数上限（该字段 999 即代表「999+」）

# 综合分权重
W_RISK = 0.6
W_OPP = 0.4


# ============================================================
# 二、解析与归一
# ============================================================

JUDICIAL_KEYS = ("执", "终", "失", "限")


def parse_judicial(text):
    """'执x3；终x45；失x19；限x168' -> {'执':3,'终':45,'失':19,'限':168}
    同时兼容半角 x、大写 X 与全角 ×（与周报层口径一致）。
    无任何计数返回 None（未查），全 0 返回 {'执':0,...}（查过为零）。
    """
    if not text:
        return None
    found = False
    d = {}
    for k in JUDICIAL_KEYS:
        m = re.search(k + r"[xX×](\d+)", str(text))
        if m:
            d[k] = int(m.group(1))
            found = True
    return d if found else None


def judicial_coverage(text):
    """返回司法标签里**可解析出的项数**（0~4）。

    2026-12-23 修复三态漏洞：`parse_judicial` 只要命中任意一项就返回字典，
    调用方按 `j.get(k, 0)` 取缺失项，于是「执x0；终缺失；失缺失；限缺失」
    与「四项全 0」被算成同一个分数、同样通过零司法门槛。两者业务含义完全不同：
    前者是**没查清**，后者是**查清且干净**。任何按零兜底的路径都必须先看这个数。
    """
    return len(parse_judicial(text) or {})


def classify_source(row):
    """从 信号源 + 信号明细 判定来源类型。
    注意「未披露」是票交所月榜当期在榜的标记，不是「查不到」；
    不含「未披露」字样的当期票交所持续逾期/在榜记录同样归入「票交所·当期在榜」。
    """
    s = str(row.get("信号源") or "")
    d = str(row.get("信号明细") or "")
    if "延迟披露" in d or "延迟披露" in s:
        return "票交所·延迟披露"
    if "未披露" in d or "票交所" in s or "票交所" in d:
        return "票交所·当期在榜"
    if "母集团" in d or "族群" in d:
        return "集团母体风险"
    if "Σ=0" in d:
        return "实体穿透·零命中"
    return "其他"


# ============================================================
# 二·五、表内明文字段（2026-12-22 起可读，但**不参与打分**）
# ============================================================
# 背景：SRC_BASE / HALFLIFE 原先完全靠 classify_source() 关键词猜来源，
# 一旦明细写法变了（改一个词、加个括号），分类就静默漂移，全库分数跟着变，
# 而且没有任何报错。表01 已加「基础分」「半衰期天」两个数值字段，
# 由采集端写死、人工可核可改。
#
# 为什么 2026-12-22 定版「只展示、不打分」：
#   表里基础分是 0~14 的**分数制**（A10 / A14，来自 12 类信号源的加分累加），
#   而公式里的 base 是 0~1 的**系数**（SRC_BASE）。两者量纲不同，
#   直接代入 base**0.7 会把 10 算成 5，分数直接爆到几百分。
#   强行归一化（除以 14）会让 385 家的系数同时变化，其中 37 家零命中企业
#   归零、风险分直接变 0——那不是「补字段」，是换公式，会让历史不可比。
#   所以：字段如实落库、供人工核对与后续口径调整；打分继续用 SRC_BASE。
#   将来若要真正接入，必须一次性重算并留旧值对照，不能悄悄换。

BASE_SCORE_FIELD = "基础分"
HALFLIFE_FIELD = "半衰期天"


def _num(row, key):
    """取数值字段：容忍列表包裹与数字字符串；取不到返回 None。
    注意 0 是有效值（查过零命中），不能用 `if not v` 判空。"""
    v = row.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        t = v.strip()
        if not t:
            return None
        try:
            return float(t)
        except ValueError:
            return None
    return None


def declared_base(row):
    """表内明文的「基础分」（0~14 分制）。仅用于展示与核对，不参与打分。"""
    return _num(row, BASE_SCORE_FIELD)


def declared_halflife(row):
    """表内明文的「半衰期天」。仅用于展示与核对，不参与打分。"""
    v = _num(row, HALFLIFE_FIELD)
    return v if (v is not None and v > 0) else None


def field_coverage(rows):
    """统计有多少家的两个明文字段已填——用来看数据补齐进度。"""
    total = len(rows)
    filled = sum(
        1 for r in rows
        if declared_base(r) is not None and declared_halflife(r) is not None
    )
    return {"total": total, "filled": filled, "missing": total - filled}


def declared_mismatch(rows):
    """核对：明细里的 A<n> 与表内「基础分」是否一致，返回对不上的企业名。

    这是字段的真正价值——一旦采集端写错或有人手改，这里会浮出来。
    """
    bad = []
    for r in rows:
        d = r.get("信号明细")
        d = "".join(str(x) for x in d) if isinstance(d, list) else str(d or "")
        m = re.search(r"A(\d+)\(", d)
        want = int(m.group(1)) if m else 0
        have = declared_base(r)
        if have is None or abs(have - want) > 0.5:
            name = r.get("债务人")
            name = "".join(str(x) for x in name) if isinstance(name, list) else str(name or "")
            bad.append({"name": name, "字段": have, "明细": want})
    return bad


def _parse_dt(value, as_of):
    """容错解析 Base 日期（ISO 含/不含时区、毫秒时间戳、YYYY-MM-DD、MM-DD）。"""
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = value / 1000.0 if abs(value) > 10_000_000_000 else float(value)
        try:
            return datetime.fromtimestamp(secs, tz=CST)
        except (OverflowError, OSError, ValueError):
            return None
    raw = str(value).strip()
    if not raw:
        return None
    m_full = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", raw)
    if m_full:
        try:
            return datetime(int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3)), tzinfo=CST)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=CST)
        return dt
    except ValueError:
        pass
    m_short = re.search(r"(?<!\d)(\d{2})-(\d{2})$", raw)
    if m_short:
        try:
            dt = datetime(as_of.year, int(m_short.group(1)), int(m_short.group(2)), tzinfo=CST)
            if dt > as_of:
                dt = dt.replace(year=as_of.year - 1)
            return dt
        except ValueError:
            return None
    return None


def days_since(row, as_of):
    """距信号日期的天数。优先 信号日期，退化到 查核日期（支持完整 YYYY-MM-DD 与 MM-DD）。"""
    ref_as_of = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=CST)
    for field in ("信号日期", "查核日期"):
        dt = _parse_dt(row.get(field), ref_as_of)
        if dt is not None:
            return max(0, (ref_as_of - dt).days)
    return 365


# ============================================================
# 二·六、交叉验证（2026-12-22 用户定版）
# ============================================================
# 用户原话：「如果和票交所数据源出现重合企业不要重复登记，但是打分可以提高」。
#
# 为什么不重复登记：同一家企业被两个源命中，本质上还是**一家企业**。重复登记会
#   让名单虚胖、集团聚合重复计成员、在池天数失真。所以新源只往已有记录上打标签。
#
# 为什么提高打分：两个**独立**来源指向同一家企业，说明这个信号不是误报。
#   但**不能直接给综合分加常数**——双分制下那会把名单进一步推向「已经出事」的
#   那一端，而业务要的是往前找。所以真正该提的是「这个结论能信多久」和
#   「排序时该不该优先」，不是风险判断本身。
#
# 三条落地：
#   ① 不新建记录，只加「交叉验证源」「交叉命中数」两个字段
#   ② 交叉命中 ≥2 源 → 半衰期延长（120 → 180 天），表达「更可信、衰减更慢」
#   ③ 排序加成 +3（与「证据有更新」同量级），让它在名单里能被看见

CROSS_SOURCE_FIELD = "交叉验证源"
CROSS_COUNT_FIELD = "交叉命中数"

# 参与交叉验证的源标识。写在新字段里，用中文短名便于人工核对。
CROSS_SRC_PIAOJIAO = "票交所"
CROSS_SRC_TAX = "欠税"
CROSS_SRC_EXEC = "执行"
CROSS_SRC_BANKRUPT = "破产网"

# 交叉命中时的半衰期下限：单源 120 天 → 交叉 180 天。
# 取 180 而不是更长：基本面仍需按季复核，无限延长会让老信号永不衰减。
CROSS_HALFLIFE = 180
CROSS_HALFLIFE_MIN_SOURCES = 2

# ============================================================
# 二·六·一、欠税源（2026-12-22 接入）
# ============================================================
# 数据来源：企查查 companyDetail.CountInfo.QSGGCount，抓取脚本
#   query/qcc_batch3_v2.js 的 `qian` 字段。**这条路本来就在跑**，
#   只是 spool/core.py 组装 meta.risk 时把 qian 丢了（已修）。
#   所以欠税不是「新增爬取源」，是「把已经在手上、被丢掉的数据接回来」。
#   不需要碰税务机关官网——重庆市局/区县局是瑞数 WAF（伪造 202），
#   四川省局走电子税务局 JS 单页，信用中国 412，都抓不动也不该抓。
#
# 术语：欠税公告由税务机关按月发布，公告数 = 历史上累计被公告的期数，
#   不是欠税金额。条数多通常意味着长期欠缴，但也可能是历史遗留已结清，
#   所以**只作证据强度用，不当金额用**。
#
# 为什么只作「交叉源」而不动风险分公式：
#   风险分的司法项（执/终/失/限）已经把「已有司法恶化」price 进去了。
#   再给欠税单独加一项，等于对同一件事重复计分，而且会整体重新定价，
#   历史分数不可比。走交叉命中则是「同一个结论多了第二个独立来源」，
#   落地方式是延长半衰期 + 排序加成——这正是 12-22 定下的既有设计。

TAX_FIELD = "欠税公告数"

# 自动推导交叉源时，「票交所」由信号源识别，「欠税」由欠税公告数识别。
# 司法/破产不进自动推导：它们已经在风险公式的 js 项里计过，
# 再当交叉源会让「有一项司法记录」凭空变成两源命中，属重复计分。
AUTO_SRC_RULES = (
    (CROSS_SRC_PIAOJIAO, ("票交所",)),
    (CROSS_SRC_TAX, ("欠税",)),
)


def tax_notices(row):
    """欠税公告条数。三态语义与司法一致：None=未查 / 0=查过无欠税 / >0=有欠税。

    容忍三种落库形态：数值字段、列表包裹、以及串在「司法标签」里写成「欠x12」。
    最后一种是为了在「欠税公告数」字段尚未建好时也能工作（迁移期）。
    注意 0 是有效值，判空不能用 `if not v`。
    """
    v = _num(row, TAX_FIELD)
    if v is not None:
        return int(v)
    m = re.search(r"欠x(\d+)", str(row.get("司法标签") or ""))
    if m:
        return int(m.group(1))
    return None


def has_tax(row):
    """是否有欠税证据（查过且条数 > 0）。"""
    n = tax_notices(row)
    return n is not None and n > 0


def derived_cross_sources(row):
    """从原始字段自动推导出的交叉源集合。

    用途：不必依赖人工填「交叉验证源」。采集端只要把信号源和欠税公告数写对，
    交叉命中就自动成立，避免字段漏填导致提分静默失效。
    """
    out = set()
    src_text = str(row.get("信号源") or "") + " " + str(row.get("信号明细") or "")
    for marker, keywords in AUTO_SRC_RULES:
        if marker == CROSS_SRC_TAX:
            if has_tax(row):
                out.add(marker)
        elif any(k in src_text for k in keywords):
            out.add(marker)
    return out


def cross_sources(row):
    """读「交叉验证源」字段，返回去重后的源标识集合。

    容忍多选字段的两种返回形态：列表 / 逗号或顿号分隔的字符串。
    空值返回空集合（不是 None）——没有交叉命中是正常的，不需要区分「没填」。
    与 derived_cross_sources 取并集：字段是人工声明，推导是数据事实，
    两者都不该被对方覆盖。
    """
    v = row.get(CROSS_SOURCE_FIELD)
    out = set()
    if v is not None:
        if isinstance(v, list):
            items = v
        else:
            items = re.split(r"[,，、;；\s]+", str(v))
        for it in items:
            t = str(it).strip()
            if t:
                out.add(t)
    out |= derived_cross_sources(row)
    return out


def cross_count(row):
    """交叉命中数：优先读字段，字段缺失时按 cross_sources 的个数推算。

    为什么不完全信字段：字段是人工/采集端写的，可能漏填。源集合是更硬的证据，
    两者不一致时取**较大值**，宁可认「有多源命中」也不漏判。
    """
    declared = _num(row, CROSS_COUNT_FIELD)
    actual = len(cross_sources(row))
    if declared is None:
        return actual
    return max(int(declared), actual)


def is_cross_hit(row):
    """是否构成交叉命中（≥2 个独立来源）。"""
    return cross_count(row) >= CROSS_HALFLIFE_MIN_SOURCES


def halflife_for(row, src):
    """半衰期（天）：交叉命中时延长到 CROSS_HALFLIFE，否则按来源分档。

    这是「提高打分」的落点——不是加常数，而是让可信的结论衰减更慢。
    """
    if is_cross_hit(row):
        return max(CROSS_HALFLIFE, HALFLIFE.get(src, 120))
    return HALFLIFE.get(src, 120)


def _log_norm(x, cap):
    """对数归一到 0~1；x<=0 返回 0，x>=cap 返回 1。"""
    if x <= 0:
        return 0.0
    return min(1.0, math.log1p(x) / math.log1p(cap))


# 司法三态映射地板：保证「查过全0(0.12) < 未查(0.18) < 任意有司法记录(0.25+0.75·js)」严格单调，
# 彻底消除旧公式中「未查(0.627) > 查过全0(0.557) > 执x5终x2(0.612)」的业务倒挂。
JUDICIAL_FLOOR_ZERO = 0.12
JUDICIAL_FLOOR_UNKNOWN = 0.18
JUDICIAL_ACTIVE_FLOOR = 0.25


def _effective_estimate(row):
    """取用于机会分计算的预估价值(亿)。
    对历史遗留的免费页封顶值（>=1000 亿且备注含页面/9999）按 T1 过线值 10 亿保守处理，
    与 weekly_local.estimate_for_sort 及附录F 口径完全一致。
    """
    val = _num(row, "预估价值(亿)")
    if val is None or val < 0:
        return None
    if val >= 1000:
        notes = str(row.get("历史备注") or "") + str(row.get("跟进记录") or "")
        if "页面" in notes or "9999" in notes:
            return 10.0
    return val


# ============================================================
# 三、风险分
# ============================================================

def risk_score(row, as_of):
    """风险分 0~100 —— 判「它会不会倒」（与机会分严格正交，不混入财产线索数）

    结构：风险分 = 100 × (base^0.60 × js_eff^0.40) × 新鲜度

    司法三态统一映射到 js_eff（保证严格单调、无倒挂）：
      司法=0（查过无记录）: js_eff = 0.12（保留票交所在榜违约证据地板，压在有司法之下）
      司法=None（未查）   : js_eff = 0.18（未核实不确定性，高于已证实无诉讼、低于任意有司法）
      司法>0（有记录）    : js_eff = 0.25 + 0.75 × log_norm(raw_j, 3000) ∈ (0.25, 1.0]
    """
    src = classify_source(row)
    base = SRC_BASE.get(src, 0.5)

    j = parse_judicial(row.get("司法标签"))
    raw_j = sum(j.get(k, 0) * w for k, w in J_W.items()) if j else 0
    # 2026-12-23 修复：只有「四项计数齐全且全 0」才算查过为零。缺项时若已有计数 >0，
    # 有司法记录这件事本身已成立（按已知计数取下界，不因缺项而降级）；
    # 缺项且已知计数全 0，则属于「没查清」，必须归入未查，不能按零司法算。
    if j is None or (raw_j == 0 and len(j) < len(JUDICIAL_KEYS)):
        js = None
    else:
        js = _log_norm(raw_j, JUDICIAL_CAP)

    if js is None:
        js_eff = JUDICIAL_FLOOR_UNKNOWN
    elif js == 0.0:
        js_eff = JUDICIAL_FLOOR_ZERO
    else:
        js_eff = JUDICIAL_ACTIVE_FLOOR + (1.0 - JUDICIAL_ACTIVE_FLOOR) * js

    core = (base ** 0.60) * (js_eff ** 0.40)

    # 半衰期：交叉命中时延长（见二·六节），否则按来源分档。
    fresh = 0.5 ** (days_since(row, as_of) / halflife_for(row, src))
    if "待核实" in str(row.get("窗口状态")):
        fresh *= 0.80

    return round(100 * core * fresh, 2)


# ============================================================
# 四、机会分
# ============================================================

def opp_score(row, as_of):
    """机会分 0~100 —— 判「值不值得碰」

    结构：机会分 = 100 × 资产规模^0.6 × 线索丰富度^0.3 × 可触达^0.1

    资产规模对数压缩：1亿=0.12 / 10亿=0.29 / 100亿=0.56 / 1000亿=0.83
    口径说明：预估价值是「名下财产线索的评估值」，不是净资产，
             更不是可回收金额，只做相对比较，不可当债权保障；
             免费页 9999+ 亿等封顶口径保守压到 10 亿参与计算。
    """
    val = _effective_estimate(row)
    if val is not None and val > 0:
        av = _log_norm(val, VALUE_CAP)
    elif val == 0:
        av = 0.0
    else:
        av = None

    clues = _num(row, "财产线索数")
    if clues is not None and clues > 0:
        cv = _log_norm(min(clues, CLUE_CAP), CLUE_CAP)
    elif clues == 0:
        cv = 0.0
    else:
        cv = None

    reach = 1.0 if "可触达" in str(row.get("窗口状态")) else 0.5

    if av is None and cv is None:
        return None
    if av is None:
        core = (cv ** 0.85) * (reach ** 0.15) * 0.60
    elif cv is None:
        core = (av ** 0.85) * (reach ** 0.15) * 0.85
    else:
        core = (av ** 0.6) * (cv ** 0.3) * (reach ** 0.1)

    return round(100 * min(1.0, core), 2)


# ============================================================
# 五、综合分
# ============================================================

def total_score(risk, opp):
    """综合分 = 0.6×风险 + 0.4×机会 —— 仅用于周报排序

    为什么加权而非几何：几何下任一分为 0 会让综合分归零，
    「极危险但无资产线索」的企业会被彻底排除，而这恰恰是最该核实的对象。
    为什么风险权重更高：本金安全优先于单户收益。
    """
    if risk is None:
        return None
    if opp is None:
        return round(risk * 0.85, 2)   # 缺机会分打 0.85 折，不按 0 处理
    return round(W_RISK * risk + W_OPP * opp, 2)
