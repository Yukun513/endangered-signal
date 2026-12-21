"""房企的股权归属与开发项目：这家是谁的（集团/股东/实控人）、做过哪些项目。

2026-12-09 余总在周报研讨会上提的要求：筛出来的名单几乎全是房地产企业，
报告必须回答两件事——开发了哪些项目、归属哪个集团/实际控制人，否则不知道该找谁谈。
（余总当时的原话很口语，正式文档里一律换成「集团归属／直接股东／实际控制人／开发项目」。）

数据口径：
- 集团归属／实控人／直接股东来自企查查（get_actual_controller / get_shareholder_info）；
- 开发项目优先用企查查「国有土地受让」记录（自然资源部口径，地块位置+面积+成交价+用途），
  比楼盘广告可靠；名下查不到受让记录的如实写「无记录」，并指出该往哪个母公司去核。
- 逐条核对后写入 state/realestate_facts.json，出报告时只读本地事实账，不联网、不推断。

2026-12-14 用户定版：不再判断「是不是房企」——名单十家一律查，查到什么写什么，
一项都没查到的就不写（正文不出现股权行，也不用「本期未核定」占位）。

2026-12-10 用户定版：不再单列一节，改成「名单详情（逐家展开）」里每家的一条。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

FACTS_FILE = "realestate_facts.json"

# 事实账里算「查到了东西」的字段：有任意一项才在正文里出条目，全空就不写。
CONTENT_FIELDS = ("faction", "holder", "controller", "projects", "project_note")


def has_content(fact: dict[str, Any] | None) -> bool:
    """这家到底查到没有：系属／股东／实控人／项目，占一样就算查到。"""
    if not isinstance(fact, dict):
        return False
    for key in CONTENT_FIELDS:
        value = fact.get(key)
        if isinstance(value, (list, tuple, set)):
            if any(str(item).strip() for item in value):
                return True
        elif str(value or "").strip():
            return True
    return False



def load_facts(state_dir: Path | str) -> tuple[dict[str, Any], dict[str, str]]:
    """读房企事实账；没有或读不了就当没这功能（正文自动不出这一节）。

    返回 (companies, aliases)。aliases 是人工登记的别名表（集团行「朗基系」→ 集团主体全名），
    只做显式映射，不做模糊联想。
    """
    try:
        with (Path(state_dir) / FACTS_FILE).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(data, dict):
        return {}, {}
    rows = data.get("companies") if isinstance(data.get("companies"), dict) else {}
    aliases = data.get("aliases") if isinstance(data.get("aliases"), dict) else {}
    return rows, {str(k): str(v) for k, v in aliases.items()}


def _norm(name: str | None) -> str:
    return "".join(str(name or "").split())


def resolve(
    facts: dict[str, Any],
    aliases: dict[str, str] | None,
    *names: Iterable[str | None],
) -> tuple[str, dict[str, Any]] | None:
    """同 lookup，但同时把事实账里登记的**全名**带出来（点名、写回都靠它对齐）。"""
    if not facts:
        return None
    index: dict[str, tuple[str, dict[str, Any]]] = {}
    for key, value in facts.items():
        if isinstance(value, dict):
            index[_norm(key)] = (str(key), value)
    alias_index = {_norm(k): _norm(v) for k, v in (aliases or {}).items()}
    for name in names:
        key = _norm(name)
        if key in index:
            return index[key]
        target = alias_index.get(key)
        if target and target in index:
            return index[target]
    return None


def lookup(facts: dict[str, Any], aliases: dict[str, str] | None, *names: Iterable[str | None]) -> dict[str, Any] | None:
    """按全名精确匹配（去空白），别名走人工登记表——不做模糊联想，派系猜错比不写更糟。"""
    hit = resolve(facts, aliases, *names)
    return hit[1] if hit else None


def candidate_names(candidate: dict[str, Any]) -> list[str | None]:
    """一家企业在名单里可能出现的所有写法，匹配事实账时按这组依次去试。"""
    return [
        candidate.get("qcc_name"),
        candidate.get("key"),
        candidate.get("name"),
        candidate.get("group_affiliation"),
    ]


def _readable(project: str) -> str:
    """把「日期｜地块｜用途｜面积｜成交」这种账本写法读成一句话，正文里好念。"""
    parts = [part.strip() for part in str(project).split("｜") if part.strip()]
    if len(parts) < 4:
        return str(project)
    return f"{parts[0]} 受让 {parts[1]}（{'，'.join(parts[2:])}）"


def attach(report, facts: dict[str, Any], aliases: dict[str, str] | None = None) -> None:
    """把本期名单里核对到的股权归属与开发项目写进 report.realestate。

    2026-12-14 用户定版：不按名字判房企，只要事实账里查到东西（系属／股东／实控人／项目）
    就并进这一家的详情；一项都没有的整条不建，正文里也不会出现空行。
    """
    entries: list[dict[str, Any]] = []
    for candidate in getattr(report, "candidates", []) or []:
        names = candidate_names(candidate)
        fact = lookup(facts, aliases, *names)
        if not has_content(fact):
            continue
        fallback = str(
            candidate.get("qcc_name")
            or candidate.get("key")
            or candidate.get("name")
            or ""
        )
        entry: dict[str, Any] = {
            "name": str(candidate.get("name") or fallback),
            "qcc_name": str(candidate.get("qcc_name") or fallback),
            "key": str(candidate.get("key") or ""),
            "kind": str(candidate.get("kind") or "single"),
            "fallback_name": fallback,
        }
        entry.update({k: fact.get(k) for k in ("faction", "holder", "controller", "as_of", "source")})
        projects = fact.get("projects") or []
        entry["projects"] = [_readable(p) for p in projects if str(p).strip()]
        entry["project_note"] = str(fact.get("project_note") or "")
        entry["caution"] = str(fact.get("caution") or "")
        entries.append(entry)
    report.realestate = entries



def to_json(companies: dict[str, Any]) -> str:
    return json.dumps({"version": 1, "companies": companies}, ensure_ascii=False, indent=2, sort_keys=True)
