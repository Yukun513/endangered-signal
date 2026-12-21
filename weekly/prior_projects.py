#!/usr/bin/env python
"""把名单里的企业，对回【项目信息台账】的旧项目与飞书文件夹。

回答的问题只有一个：这期名单上这家公司，我们以前是不是接触过？资料放在哪个文件夹？

为什么单独成模块：匹配规则会反复调，必须能脱离周报 runner 单跑、单测；
weekly_local.py 只负责把结果渲染进附录，不做字符串猜测。

数据来源：project_index.load_index() 产出的 state/project_index.json
（台账 890 行项目 + 【1、项目信息】277 个文件夹，均含飞书超链接）。

用法：
  python -X utf8 weekly/prior_projects.py --probe            # 用池子快照跑一遍，看命中情况
  python -X utf8 weekly/prior_projects.py --probe --verbose  # 打印每条命中细节
  python -X utf8 weekly/prior_projects.py --match 仁寿万达广场置业有限公司
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
INDEX_PATH = STATE_DIR / "project_index.json"

# 行政区划后缀：取索引里 city/region 列时用来削成地名词干
LOC_SUFFIXES = ("自治县", "自治州", "新区", "地区", "市", "区", "县", "州", "旗", "镇")

# 地名种子（索引里没出现的省/直辖市/大城市兜底；索引里出现的地名会自动扩充）
PROVINCES = {
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江", "江苏",
    "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南", "广东", "海南",
    "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾", "内蒙古", "广西", "西藏",
    "宁夏", "新疆", "香港", "澳门",
}
CITY_SEED = {
    "成都", "绵阳", "德阳", "宜宾", "泸州", "南充", "达州", "乐山", "眉山", "内江",
    "自贡", "遂宁", "广元", "巴中", "资阳", "广安", "雅安", "攀枝花", "凉山", "阿坝",
    "甘孜", "贵阳", "遵义", "六盘水", "毕节", "铜仁", "昆明", "曲靖", "玉溪", "大理",
    "丽江", "保山", "昭通", "临沧", "武汉", "宜昌", "襄阳", "荆州", "长沙", "株洲",
    "湘潭", "衡阳", "岳阳", "常德", "郴州", "南昌", "赣州", "九江", "上饶", "合肥",
    "芜湖", "蚌埠", "阜阳", "安庆", "南京", "苏州", "无锡", "常州", "南通", "徐州",
    "扬州", "盐城", "泰州", "镇江", "宿迁", "连云港", "淮安", "杭州", "宁波", "温州",
    "绍兴", "嘉兴", "湖州", "金华", "台州", "丽水", "衢州", "舟山", "福州", "厦门",
    "泉州", "漳州", "莆田", "宁德", "三明", "南平", "龙岩", "广州", "深圳", "珠海",
    "佛山", "东莞", "中山", "惠州", "汕头", "湛江", "茂名", "肇庆", "江门", "清远",
    "韶关", "梅州", "河源", "阳江", "揭阳", "汕尾", "云浮", "潮州", "南宁", "柳州",
    "桂林", "北海", "海口", "三亚", "郑州", "洛阳", "开封", "新乡", "南阳", "许昌",
    "周口", "驻马店", "商丘", "信阳", "平顶山", "安阳", "焦作", "濮阳", "漯河", "三门峡",
    "鹤壁", "济南", "青岛", "烟台", "潍坊", "临沂", "淄博", "济宁", "泰安", "威海",
    "日照", "德州", "聊城", "滨州", "菏泽", "枣庄", "东营", "太原", "大同", "临汾",
    "运城", "长治", "晋城", "晋中", "忻州", "吕梁", "西安", "咸阳", "宝鸡", "渭南",
    "汉中", "榆林", "延安", "安康", "商洛", "铜川", "兰州", "天水", "庆阳", "平凉",
    "白银", "定西", "陇南", "武威", "张掖", "酒泉", "银川", "石嘴山", "吴忠", "固原",
    "中卫", "西宁", "海东", "乌鲁木齐", "喀什", "伊犁", "昌吉", "阿克苏", "克拉玛依",
    "呼和浩特", "包头", "鄂尔多斯", "赤峰", "通辽", "呼伦贝尔", "巴彦淖尔", "乌兰察布",
    "沈阳", "大连", "鞍山", "抚顺", "本溪", "丹东", "锦州", "营口", "盘锦", "葫芦岛",
    "长春", "吉林", "四平", "通化", "延边", "松原", "白城", "哈尔滨", "齐齐哈尔",
    "大庆", "牡丹江", "佳木斯", "绥化", "拉萨", "日喀则", "林芝", "嘉兴", "绍兴",
}

# 省/市级地名：只用于"退而求其次"的地名比对，不作为判定同一地点的硬口径
COARSE_LOCS = PROVINCES | CITY_SEED

# 行业/资产类词：出现在项目名里但没有品牌信息，剥离后不参与匹配
BIZ = {
    # 机构与合作方
    "中国银行", "工商银行", "建设银行", "农业银行", "交通银行", "中信银行", "民生银行",
    "平安银行", "浦发银行", "兴业银行", "招商银行", "光大银行", "华夏银行", "广发银行",
    "平安信托", "中信信托", "万向信托", "百瑞信托", "西藏信托", "华融", "信达", "东方",
    "长城", "华融资产", "信达资产",
    # 资产/业务类型
    "不良", "不良资产", "资产包", "债权", "债权包", "债权包", "预重整", "重整", "破产",
    "破产清算", "清算", "并购", "重组", "化债", "债务", "贷款", "股权", "增信", "抵押",
    "住宅", "商业", "商住", "写字楼", "酒店", "公寓", "别墅", "仓储", "物流", "工业厂房",
    "厂房", "产业园", "产业园区", "工业园", "科技园", "物流园", "综合体", "购物中心",
    "商场", "商铺", "车位", "地下车库", "车库", "土地", "地块", "宗地", "亩", "套",
    "项目", "物业", "基地", "新区", "一期", "二期", "三期", "四期", "首期",
    "城市更新", "老旧改", "旧改", "棚改", "安置房", "保障房", "人才公寓",
    # 主体类后缀
    "有限公司", "有限责任公司", "股份有限公司", "集团公司", "公司", "集团", "控股",
    "置业", "地产", "房地产", "房产", "实业", "投资", "发展", "建设", "开发", "置业",
    "商贸", "贸易", "服务", "管理", "咨询", "文旅", "旅游", "教育", "产业", "科技",
    "电子", "电气", "建材", "机械", "工程", "建筑", "装饰", "能源", "环保", "医药",
    "文化", "传媒", "酒店管理", "供应链", "电子商务",
    # 无信息量词
    "商务", "未来", "中心", "广场", "大厦", "大楼", "园区", "华夏", "国际",
    "暂缓", "排除", "待回顾", "跟进", "重新跟进", "投标", "投标保证金",
}

# 项目名前缀里的流程用语，先剥掉再切段
NOISE_PREFIX = re.compile(r"^[\d０-９]{1,2}[、.．)）]\s*|^【[^】]*】\s*|^[（(]\s*(?:暂缓|排除|重新跟进|拟|二次)\s*[）)]\s*")
SPLIT_RE = re.compile(r"[-—_/\\、·,，;；:：\s\+]+")
BRACKET_RE = re.compile(r"[\[【（(]([^\]】）)]{2,40})[\]】）)]")
KEEP_RE = re.compile(r"^[\u4e00-\u9fa5A-Za-z0-9·]+$")
BRACKET_INLINE_RE = re.compile(r"[\[【（(][^\]】）)]*[\]】）)]")
GENERIC_HEAD = {"教育", "产业", "科技", "商业", "商务", "电子", "工业", "未来", "国际", "华夏", "中心", "广场", "项目", "资产", "债权", "地产", "置业", "建设", "开发",
                # 2026-12-08：这些词开头一律不算品牌，否则「中国建筑第七工程局」会命中「中国五冶」这种项目名
                "中国", "新城"}

# 川渝区县级地名兜底（台账 AD/AE 列没覆盖到的，靠这份名单挡住「乐至=品牌」这类误判）
LOC_EXTRA = {
    "乐至", "安岳", "荣县", "富顺", "威远", "资中", "隆昌", "沪州", "纳溪", "龙马潭",
    "泸县", "合江", "叙永", "古蔺", "江阳", "翠屏", "南溪", "叙州", "江安", "长宁",
    "高县", "珙县", "筠连", "兴文", "屏山", "罗江", "中江", "广汉", "什邡", "绵竹",
    "旌阳", "涪城", "游仙", "安州", "三台", "盐亭", "梓潼", "北川", "平武", "江油",
    "朝天", "昭化", "旺苍", "青川", "剑阁", "苍溪", "船山", "安居", "蓬溪", "射洪",
    "大英", "市中", "东兴", "威远", "资中", "隆昌", "顺庆", "高坪", "嘉陵", "南部",
    "营山", "蓬安", "仪陇", "西充", "阆中", "东坡", "彭山", "仁寿", "洪雅", "丹棱",
    "青神", "通川", "达川", "宣汉", "开江", "大竹", "渠县", "万源", "巴州", "恩阳",
    "通江", "南江", "平昌", "雁江", "安岳", "乐至", "康定", "泸定", "丹巴", "九龙",
    "雅江", "道孚", "炉霍", "甘孜", "新龙", "德格", "白玉", "石渠", "色达", "理塘",
    "巴塘", "乡城", "稻城", "得荣", "西昌", "木里", "盐源", "德昌", "会理", "会东",
    "宁南", "普格", "布拖", "金阳", "昭觉", "喜德", "冕宁", "越西", "甘洛", "美姑",
    "雷波", "都江堰", "彭州", "邛崃", "崇州", "简阳", "金堂", "双流", "温江", "郫都",
    "新都", "青白江", "龙泉驿", "新津", "蒲江", "大邑", "江津", "合川", "永川", "南川",
    "綦江", "大足", "璧山", "铜梁", "潼南", "荣昌", "开州", "梁平", "武隆", "城口",
    "丰都", "垫江", "忠县", "云阳", "奉节", "巫山", "巫溪", "石柱", "秀山", "酉阳",
    "彭水", "万州", "涪陵", "长寿", "巴南", "北碚", "渝北", "沙坪坝", "九龙坡", "大渡口",
    "江北", "南岸", "渝中", "两江", "高新区", "天府新区",
    # 片区名（不是行政区，但同样会冒充品牌：空港兴城 ≠ 品牌「空港」）
    "空港", "临空", "天府", "高新", "经开", "自贸", "东部新区", "科学城", "智慧城",
    "金融城", "国际城", "国际社区", "航空", "龙泉", "温江", "郫都", "新都", "双流",
}


@dataclass
class Hit:
    """一条"以前接触过"的记录。"""

    score: int
    matched_key: str
    rule: str
    project: dict[str, Any] | None = None
    folder: dict[str, Any] | None = None
    # "bracket" = 品牌写在项目名的方括号里（台账自己标的品牌，可信）；
    # "segment" = 品牌是从项目名正文里剥出来的（可能是楼名/通用词，未必是品牌）。
    source: str = "segment"
    # 两侧地名有交集（仁寿万达 ↔ 青白江万达广场 没有交集，青白江 ↔ 彭州+青白江 有）
    loc_ok: bool = False

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "score": self.score,
            "matched_key": self.matched_key,
            "rule": self.rule,
            "source": self.source,
            "loc_ok": self.loc_ok,
        }
        if self.project is not None:
            out["project"] = {
                "name": self.project.get("name", ""),
                "progress": self.project.get("progress", ""),
                "stage": self.project.get("stage", ""),
                "biz": self.project.get("biz", ""),
                "sheet": self.project.get("sheet", ""),
                "row": self.project.get("row", 0),
            }
        if self.folder is not None:
            out["folder"] = {
                "label": self.folder.get("label", ""),
                "url": self.folder.get("url", ""),
                "path": self.folder.get("path", ""),
            }
        return out


@dataclass
class CompanyMatch:
    """一家公司的匹配结果（供附录渲染）。"""

    key: str
    name: str
    hits: list[Hit] = field(default_factory=list)

    @property
    def score(self) -> int:
        return max((h.score for h in self.hits), default=0)

    @property
    def top_rule(self) -> str:
        best = max(self.hits, key=lambda h: h.score, default=None)
        return best.rule if best else ""

    def is_weak(self) -> bool:
        """弱证据：只靠品牌名前 2–3 字撞上，没有任何旁证。

        这种命中要如实标注「宜人工确认」——2 字前缀分不出「财信」和「正东」，
        宁可让读者自己确认，也不能替他下"以前做过这家"的结论。

        2026-12-09 用户指出「仁寿万达被匹配成彭州/青白江万达」之后补两条旁证豁免：
        - 品牌写在项目名方括号里（`[朗基]成都龙泉-331亩`）＝ 台账自己标的品牌，可信；
        - 两侧地名对得上（青白江万达 ↔ `成都彭州+青白江万达广场`），2 字品牌也算实。
        没有旁证的 2 字碰撞仍是弱证据。
        只要有一条命中是硬的，这家整体就不算弱——弱的那种本来也进不了前三条。
        """
        if not self.hits:
            return False
        return not any(hit_is_strong(hit) for hit in self.hits)

    def folders(self) -> list[dict[str, Any]]:
        """按文件夹去重，合并同一文件夹下的多个项目名。"""
        bucket: dict[str, dict[str, Any]] = {}
        for hit in sorted(self.hits, key=lambda h: -h.score):
            if hit.folder is None:
                continue
            url = hit.folder["url"]
            node = bucket.setdefault(url, {"label": hit.folder["label"], "url": url, "projects": [], "score": hit.score})
            name = hit.project.get("name", "") if hit.project else ""
            if name and name not in node["projects"]:
                node["projects"].append(name)
            node["score"] = max(node["score"], hit.score)
        nodes = list(bucket.values())
        nodes.sort(key=lambda n: (-n["score"], n["label"]))
        return nodes

    def project_count(self) -> int:
        return len({(h.project or {}).get("name", "") for h in self.hits if h.project})

    def is_empty(self) -> bool:
        return not self.hits


# --------------------------------------------------------------------------- 词表


def loc_stems(index: dict[str, Any]) -> set[str]:
    """地名词干：索引里 city/region 列出现的值削掉区划后缀，再并上省市种子。"""
    stems: set[str] = set(PROVINCES) | set(CITY_SEED) | set(LOC_EXTRA)
    for row in index.get("projects", []):
        for field_name in ("city", "region"):
            raw = str(row.get(field_name) or "").strip()
            if not raw:
                continue
            stems.add(raw)
            for suffix in LOC_SUFFIXES:
                if raw.endswith(suffix) and len(raw) - len(suffix) >= 2:
                    stems.add(raw[: -len(suffix)])
                    break
    stems.discard("")
    return stems


def _strip_lead(word: str, vocab: set[str], *, floor: int = 2) -> str:
    """反复削掉开头的词表词（取最长匹配），保留至少 floor 个字。"""
    return strip_lead_locs(word, vocab, floor=floor)[0]


def _strip_tail_biz(word: str, *, floor: int = 2) -> str:
    """反复削掉结尾的行业/资产词（`教育产业园二期` → `教育`）。"""
    changed = True
    while changed:
        changed = False
        for length in range(min(len(word) - floor, 8), 1, -1):
            tail = word[-length:]
            if tail in BIZ:
                word = word[:-length]
                changed = True
                break
    return word


def _clean_segment(seg: str, stems: set[str]) -> str:
    seg = seg.strip()
    seg = BRACKET_INLINE_RE.sub("", seg)
    seg = NOISE_PREFIX.sub("", seg)
    seg = re.sub(r"[（(]\s*[）)]", "", seg)
    seg = seg.strip(" .。·-—_、")
    seg = _strip_lead(seg, stems)
    seg = _strip_tail_biz(seg)
    return seg


def project_key_sources(name: str, stems: set[str]) -> list[tuple[str, str]]:
    """同 project_keys，但同时告出每个词的来源。

    来源分两种，判可信度时用得上：
    - `bracket`：词来自方括号（`[朗基]成都龙泉-331亩`）——台账自己标的品牌；
    - `segment`：词来自项目名正文（`成都彭州+青白江万达广场` 里的「万达」）——
      可能是品牌，也可能只是楼名/通用词。
    """
    if not name:
        return []
    raw_segments: list[tuple[str, str]] = [(seg, "segment") for seg in SPLIT_RE.split(name) if seg.strip()]
    raw_segments.extend((m.group(1), "bracket") for m in BRACKET_RE.finditer(name))

    found: list[tuple[str, str]] = []
    for seg, source in raw_segments:
        seg = seg.strip()
        if not seg:
            continue
        candidate = _clean_segment(seg, stems).strip()
        if len(candidate) < 2:
            continue
        if candidate in stems or candidate in BIZ:
            continue
        if candidate[:2] in GENERIC_HEAD:
            continue
        if not KEEP_RE.match(candidate):
            continue
        if candidate.isdigit():
            continue
        if is_admin_noise(candidate):
            continue
        found.append((candidate, source))

    # 去重保序，长词优先；同一个词两种来源都出现过时，取「方括号」——更硬的那个
    best: dict[str, str] = {}
    for key, source in found:
        if key not in best or (best[key] == "segment" and source == "bracket"):
            best[key] = source
    ordered = sorted(best.items(), key=lambda item: (-len(item[0]), item[0]))
    return ordered


def project_keys(name: str, stems: set[str]) -> list[str]:
    """项目名 → 品牌候选词（长词优先）。

    方括号里的内容单独成段：台账里品牌常写在方括号里
    （`[朗基]资阳雁江区-江樾和鸣`、`[金科]宜宾…-翠屏金科城`）。
    """
    return [key for key, _ in project_key_sources(name, stems)]


def company_forms(name: str, stems: set[str]) -> list[tuple[str, str]]:
    """企业侧形态：full（原全称）、brand（削掉地名前缀后的主体）。"""
    name = (name or "").strip()
    if not name:
        return []
    forms: list[tuple[str, str]] = [("full", name)]
    brand = _strip_lead(name, stems)
    if brand != name and len(brand) >= 2:
        forms.append(("brand", brand))
    core = brand
    for suffix in ("有限责任公司", "股份有限公司", "有限公司", "公司"):
        if core.endswith(suffix) and len(core) - len(suffix) >= 2:
            core = core[: -len(suffix)]
            break
    if core not in {value for _, value in forms} and len(core) >= 2:
        forms.append(("core", core))
    return forms


# --------------------------------------------------------------------------- 匹配


# 行政区划字：带这些字的多半是地名碎片（`市巴州区`、`三星镇`），不是品牌
ADMIN_CHARS = "市省区县镇乡村旗"


def is_admin_noise(word: str) -> bool:
    """看起来是行政区划碎片而不是品牌词。"""
    if not word:
        return True
    return any(char in word for char in ADMIN_CHARS)


def _biz_edges(word: str) -> bool:
    """词的开头或结尾是通用行业词（`资发展` 由「投/资发展」拼出来，不是品牌）。"""
    for length in range(min(len(word) - 1, 6), 1, -1):
        if word[:length] in BIZ or word[-length:] in BIZ:
            return True
    return False


# 只靠品牌名头 2–3 字撞上的判定：没有旁证时一律算弱证据
WEAK_RULES = {"lead2", "brandhead2", "brandhead3"}


def strip_lead_locs(word: str, stems: set[str], *, floor: int = 2) -> tuple[str, list[str]]:
    """削掉开头的地名词，同时把削掉的地名留档（判断"这家和那个项目是不是同一个地方"）。"""
    locs: list[str] = []
    changed = True
    while changed:
        changed = False
        for length in range(min(len(word) - floor, 8), 1, -1):
            head = word[:length]
            if head in stems:
                word = word[length:]
                locs.append(head)
                changed = True
                break
    return word, locs


def name_locs(text: str, stems: set[str]) -> set[str]:
    """文本里出现过的地名（含县区级）。

    2026-12-09 修的是「仁寿万达广场置业有限公司」被挂到「成都彭州+青白江万达广场」
    上——两边都是万达广场，但一个是仁寿的项目、一个是彭州/青白江的项目，
    不是同一家公司的旧卷。项目名里的地名能直接捞，公司名的地名靠前缀剥。
    """
    text = text or ""
    if not text:
        return set()
    return {stem for stem in stems if len(stem) >= 2 and stem in text}


def loc_conflict(company_locs: set[str] | None, project_locs: set[str] | None, *, source: str, rule: str) -> bool:
    """两侧地名对不上时否决这条命中。

    只对"品牌名前 2–3 字撞上"这种弱判定生效：
    - 方括号品牌（`[朗基]资阳雁江-江樾和鸣`）是台账自己标的品牌，不受地名限制；
    - 长词命中（全等/包含）本身已经足够独特，也不拦。
    没有地名可比（任一侧为空）时不拦——交给弱证据标注让读者确认。
    """
    if source == "bracket":
        return False
    if rule.split(":")[0] not in WEAK_RULES:
        return False
    if not company_locs or not project_locs:
        return False
    return not loc_agree(company_locs, project_locs)


def loc_agree(company_locs: set[str], project_locs: set[str]) -> bool:
    """两侧是不是同一个地方。

    县区级比市级可信：双方都有县区（青白江 / 彭州 / 仁寿）时就只认县区，
    否则「成都彭州-万达广场」会被"成都"这个市名糊过去，把青白江的项目也算进来。
    只有一方能给出县区时，退回到认市名。
    """
    if not company_locs or not project_locs:
        return False
    company_specific = {loc for loc in company_locs if loc not in COARSE_LOCS}
    project_specific = {loc for loc in project_locs if loc not in COARSE_LOCS}
    if company_specific and project_specific:
        return bool(company_specific & project_specific)
    return bool(company_locs & project_locs)


def hit_is_strong(hit: Hit) -> bool:
    """这条命中是不是"可以据此说「以前做过这家」"的硬证据。"""
    rule = hit.rule.split(":")[0]
    if rule not in WEAK_RULES:
        return True
    if hit.source == "bracket":
        return True
    if rule == "lead2" and hit.loc_ok:
        return True
    return False


def _judge(key: str, forms: list[tuple[str, str]]) -> tuple[int, str, str] | None:
    """返回 (score, rule, 命中的公司形态值)。"""
    best: tuple[int, str, str] | None = None
    fuzzy_ok = not _biz_edges(key)
    for kind, value in forms:
        if kind == "full" and key == value:
            candidate = (100, f"equal:{kind}", value)
        elif kind != "full" and key == value:
            candidate = (96, f"equal:{kind}", value)
        elif len(key) >= 3 and fuzzy_ok and key in value:
            candidate = (80 if kind == "full" else (84 if kind == "brand" else 78), f"contains:{kind}", value)
        elif len(key) >= 5 and fuzzy_ok and key[:4] in value and key[:2] not in GENERIC_HEAD:
            candidate = (70, f"prefix4:{kind}", value)
        elif len(key) >= 5 and fuzzy_ok and key[:3] in value and key[:2] not in GENERIC_HEAD:
            candidate = (62, f"prefix3:{kind}", value)
        elif len(key) == 2 and kind in {"brand", "core"} and value.startswith(key):
            candidate = (54, f"lead2:{kind}", value)
        elif len(key) == 2 and kind == "full" and value.startswith(key):
            candidate = (50, "lead2:full", value)
        elif len(value) >= 2 and len(key) > len(value) and key.startswith(value) and fuzzy_ok:
            # 公司品牌词写在项目名前头：财信沙滨路 / 万达广场
            candidate = (66, f"brandhead:{kind}", value)
        elif kind in {"brand", "core"} and len(value) >= 4 and fuzzy_ok:
            head = next(
                (
                    value[:length]
                    for length in (4, 3, 2)
                    if len(value) > length
                    and key.startswith(value[:length])
                    and value[:length] not in GENERIC_HEAD
                    and value[:length] not in BIZ
                    and not _biz_edges(value[:length])
                ),
                "",
            )
            if not head:
                continue
            # 品牌词的头一段写在项目名前头：财信龙水湖 ↔ 财信沙滨路
            candidate = (60 + (len(head) - 2) * 2, f"brandhead{len(head)}:{kind}", value)
        else:
            continue
        if best is None or candidate[0] > best[0]:
            best = candidate
    return best


def match_company(
    name: str,
    index: dict[str, Any],
    *,
    stems: set[str] | None = None,
    extra_names: Iterable[str] = (),
    min_score: int = 50,
) -> CompanyMatch:
    """单家公司 → 台账项目 / 文件夹命中。

    extra_names：同一行的其他名称（集团行传集团名、代表企业名）。
    """
    stems = stems if stems is not None else loc_stems(index)
    result = CompanyMatch(key=name, name=name)

    names: list[str] = []
    for candidate_name in [name, *extra_names]:
        candidate_name = (candidate_name or "").strip()
        if candidate_name and candidate_name not in names:
            names.append(candidate_name)

    forms: list[tuple[str, str]] = []
    company_locs: set[str] = set()
    for candidate_name in names:
        for form in company_forms(candidate_name, stems):
            if form not in forms:
                forms.append(form)
        # 公司名的地名只认前缀（`仁寿万达广场置业` → 仁寿），不认正文里顺带出现的字，
        # 否则「江北嘴投资集团」会被当成"在江北"而把渝北的项目全否掉
        company_locs |= set(strip_lead_locs(candidate_name, stems)[1])
    if not forms:
        return result

    def _accept(key: str, source: str, project_name: str) -> tuple[int, str, bool] | None:
        verdict = _judge(key, forms)
        if verdict is None or verdict[0] < min_score:
            return None
        project_locs = name_locs(project_name, stems)
        if loc_conflict(company_locs, project_locs, source=source, rule=verdict[1]):
            return None
        return verdict[0], verdict[1], loc_agree(company_locs, project_locs)

    # 项目行：先用项目名切出的 key 匹配；再从项目名本身取 key 与公司形态交叉验证
    seen_projects: set[tuple[str, str]] = set()
    for row in index.get("projects", []):
        project_name = str(row.get("name") or "")
        if not project_name:
            continue
        folder_label = str(row.get("folder_label") or "").strip()
        folder_url = str(row.get("folder_url") or "").strip()
        mark = (project_name, folder_url)
        if mark in seen_projects:
            continue  # 同一项目可能在新基表和备查表各登记一行，附录里只算一条
        for key, source in project_key_sources(project_name, stems):
            accepted = _accept(key, source, project_name)
            if accepted is None:
                continue
            score, rule, loc_ok = accepted
            folder = {"label": folder_label, "url": folder_url, "path": ""} if folder_url else None
            if folder is not None and not folder_label:
                folder["label"] = project_name
            result.hits.append(
                Hit(score=score, matched_key=key, rule=rule, project=row, folder=folder, source=source, loc_ok=loc_ok)
            )
            seen_projects.add(mark)
            break

    # 文件夹行：台账没登记但文件夹存在的旧项目
    covered = {h.folder["url"] for h in result.hits if h.folder is not None}
    for folder in index.get("folders", []):
        url = str(folder.get("url") or "")
        if not url or url in covered:
            continue
        folder_name = str(folder.get("name") or "")
        for key, source in project_key_sources(folder_name, stems):
            accepted = _accept(key, source, folder_name)
            if accepted is None:
                continue
            score, rule, loc_ok = accepted
            result.hits.append(
                Hit(
                    score=score,
                    matched_key=key,
                    rule=rule,
                    folder={"label": folder_name, "url": url, "path": str(folder.get("path") or "")},
                    source=source,
                    loc_ok=loc_ok,
                )
            )
            covered.add(url)
            break

    result.hits.sort(key=lambda h: (-h.score, (h.project or {}).get("name", "")))
    return result


def match_rows(
    rows: Sequence[tuple[str, str, Iterable[str]]],
    index: dict[str, Any],
    *,
    min_score: int = 50,
) -> list[CompanyMatch]:
    """批量匹配。rows: [(key, 主名称, 其他名称)]"""
    stems = loc_stems(index)
    out: list[CompanyMatch] = []
    for key, name, extras in rows:
        matched = match_company(name, index, stems=stems, extra_names=extras, min_score=min_score)
        matched.key = key
        out.append(matched)
    return out


def render_lines(matched: CompanyMatch, *, max_folders: int = 3) -> list[str]:
    """附录里一行一公司的文本片段（weekly_local.py 负责拼 XML）。"""
    if matched.is_empty():
        return []
    folders = matched.folders()
    if not folders:
        return [f"台账有记录（{matched.project_count()} 个项目），未挂文件夹"]
    parts: list[str] = []
    for node in folders[:max_folders]:
        label = node["label"] or "未命名文件夹"
        parts.append(f"{label}|{node['url']}")
    return parts


def load_index(path: Path = INDEX_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="名单企业 → 旧项目/飞书文件夹匹配")
    parser.add_argument("--probe", action="store_true", help="用 state/_pool_probe.json 跑一遍")
    parser.add_argument("--match", action="append", default=[], help="单测一家公司名（可多次）")
    parser.add_argument("--verbose", action="store_true", help="打印命中细节")
    parser.add_argument("--min-score", type=int, default=50)
    parser.add_argument("--index", default=str(INDEX_PATH))
    args = parser.parse_args(argv)

    index = load_index(Path(args.index))
    stems = loc_stems(index)
    print(f"索引 {index.get('built_at')}：项目 {len(index.get('projects', []))} 行、文件夹 {len(index.get('folders', []))} 个、地名词干 {len(stems)}")

    if args.match:
        for name in args.match:
            matched = match_company(name, index, stems=stems, min_score=args.min_score)
            print(f"\n=== {name}  score={matched.score}")
            for hit in matched.hits[:10]:
                project = (hit.project or {}).get("name", "")
                folder = (hit.folder or {}).get("label", "")
                print(f"  [{hit.score:3d}] {hit.rule:16s} key={hit.matched_key}  项目={project}  文件夹={folder}")
        return 0

    if args.probe:
        pool_path = STATE_DIR / "_pool_probe.json"
        pool = json.loads(pool_path.read_text(encoding="utf-8"))
        rows = [(item["name"], item["name"], [item.get("group") or ""]) for item in pool]
        matched_rows = match_rows(rows, index, min_score=args.min_score)
        hit_rows = [m for m in matched_rows if not m.is_empty()]
        with_folder = [m for m in hit_rows if m.folders()]
        print(f"池子 {len(rows)} 条 → 命中 {len(hit_rows)} 条，其中带文件夹 {len(with_folder)} 条")
        for matched in hit_rows:
            folders = matched.folders()
            print(f"  [{matched.score:3d}] {matched.name} 项目{matched.project_count()} 文件夹{len(folders)}")
            if args.verbose:
                for hit in matched.hits[:5]:
                    print(f"       {hit.rule:16s} key={hit.matched_key} 项目={(hit.project or {}).get('name','')} 文件夹={(hit.folder or {}).get('label','')}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
