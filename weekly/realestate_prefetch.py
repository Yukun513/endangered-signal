#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""出周报前用企查查 MCP 官方 API 复核名单上的企业：股权穿透／集团归属／开发项目。

为什么中间要有这道工序（2026-12-14 用户定版：MCP 官方 API，走这条路）：
- 穿透数据只能从 MCP 官方接口拿（get_actual_controller / get_shareholder_info /
  get_land_grant_info），那是 Agent 会话里的能力；weekly_local.py 是确定性 runner，
  既不能调 MCP，也不该在出稿途中联网。
- 于是拆三段：runner 加 --prefetch-realestate 暂停并吐出「本期十家」清单 → Agent
  逐家查 MCP、写一个批次 JSON → 本模块把批次并进 state/realestate_facts.json →
  runner 不带开关再跑一次，从 ledger 的 fetched 快照续点出稿（名单零漂移）。

本模块只做搬运与合并，不猜集团、不猜穿透：批次里一项都没查到的企业不落账，
正文也就不给它出股权行（2026-12-14 用户定版：查到什么写什么，查不到就不填）。

用法：
    python realestate_prefetch.py merge --input batch.json [--dry-run]
    python realestate_prefetch.py check --prefetch state/<run>/realestate_prefetch_*.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import realestate as facts_store  # noqa: E402  同目录模块

# 企查查取数直接覆盖的字段（每次都按最新查询结果落账）
FETCHED_FIELDS = ("faction", "holder", "controller")
# 人工/半人工写的说明字段：批次显式给出才覆盖，不给就保留原值
OPTIONAL_FIELDS = ("caution", "project_note")


def _number(value: Any) -> str:
    """面积／成交价：整数不带小数点，非整数保留原精度（不做四舍五入、不缩位）。"""
    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return text
    if number == int(number):
        return str(int(number))
    return f"{number:.4f}".rstrip("0").rstrip(".")


def normalize_project(record: dict[str, Any]) -> str:
    """把企查查「国有土地受让」一条记录写成事实账的「日期｜地块｜用途｜面积｜成交」。"""
    if not isinstance(record, dict):
        return str(record or "").strip()
    parts = [
        str(record.get("发布/签订日期") or "").strip(),
        str(record.get("土地位置") or "").strip(),
        str(record.get("土地用途") or "").strip(),
    ]
    area = _number(record.get("面积(平方米)"))
    price = _number(record.get("成交价格(万元)"))
    if area:
        parts.append(f"面积 {area} ㎡")
    if price:
        parts.append(f"成交 {price} 万元")
    return "｜".join(part for part in parts if part)


def roster(report, facts: dict[str, Any], aliases: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """本期名单要查的每一家：谁已经查到东西、谁还空着。

    不判断是不是房企（2026-12-14 用户定版：名单十家一律查，查到什么写什么）。
    """
    rows: list[dict[str, Any]] = []
    for candidate in getattr(report, "candidates", []) or []:
        names = facts_store.candidate_names(candidate)
        resolved = facts_store.resolve(facts, aliases, *names)
        entry = resolved[1] if resolved else None
        covered = bool(entry and facts_store.has_content(entry))
        rows.append(
            {
                "name": str(candidate.get("name") or candidate.get("qcc_name") or ""),
                "qcc_name": str(candidate.get("qcc_name") or ""),
                "key": str(candidate.get("key") or ""),
                "kind": str(candidate.get("kind") or "single"),
                "ledger_key": resolved[0] if resolved else "",
                "covered": covered,
                "need": not covered,
                "as_of": str(entry.get("as_of") or "") if entry else "",
                "has_projects": bool(entry and (entry.get("projects") or entry.get("project_note"))),
            }
        )
    return rows


def _default_source(payload: dict[str, Any], as_of: str) -> str:
    methods = payload.get("methods")
    if isinstance(methods, list) and methods:
        listed = "、".join(str(m).strip() for m in methods if str(m).strip())
    else:
        listed = "get_actual_controller、get_shareholder_info、get_land_grant_info"
    suffix = f"（{as_of} 查询）" if as_of else ""
    return f"企查查 {listed}{suffix}"


def merge_batch(batch: dict[str, Any], state_dir: Path | str, *, dry_run: bool = False) -> dict[str, Any]:
    """把一批企查查查询结果并进事实账。只改给出的字段，其余原样保留。"""
    if not isinstance(batch, dict):
        raise ValueError("批次内容不是 JSON 对象")
    incoming = batch.get("companies")
    if not isinstance(incoming, dict) or not incoming:
        raise ValueError("批次里没有 companies（应为 {企业全名: {字段...}}）")

    path = Path(state_dir) / facts_store.FACTS_FILE
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"事实账不是合法 JSON，先修文件再合并：{path}（{exc}）") from exc
        if isinstance(loaded, dict):
            data = loaded
    companies = data.get("companies")
    if not isinstance(companies, dict):
        companies = {}
    batch_as_of = str(batch.get("as_of") or "").strip()

    updated: list[dict[str, Any]] = []
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for raw_name, payload in incoming.items():
        name = str(raw_name or "").strip()
        if not name:
            continue
        if not isinstance(payload, dict):
            skipped.append({"name": name, "reason": "payload 不是对象"})
            continue
        current = companies.get(name) if isinstance(companies.get(name), dict) else None
        entry: dict[str, Any] = dict(current or {})
        touched: list[str] = []

        for key in FETCHED_FIELDS + OPTIONAL_FIELDS:
            value = payload.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if not text:
                continue
            if entry.get(key) != text:
                touched.append(key)
            entry[key] = text

        if "projects" in payload:
            projects: list[str] = []
            for item in payload.get("projects") or []:
                if isinstance(item, dict):
                    text = normalize_project(item)
                else:
                    text = str(item or "").strip()
                if text:
                    projects.append(text)
            if entry.get("projects") != projects:
                touched.append("projects")
            entry["projects"] = projects

        if not facts_store.has_content(entry):
            skipped.append({"name": name, "reason": "系属／股东／实控人／项目一项都没查到，不落账"})
            continue

        entry_as_of = str(payload.get("as_of") or batch_as_of).strip()
        if entry_as_of and entry.get("as_of") != entry_as_of:
            entry["as_of"] = entry_as_of
            touched.append("as_of")
        entry["source"] = str(payload.get("source") or "").strip() or _default_source(payload, entry_as_of)

        companies[name] = entry
        (created if current is None else updated).append({"name": name, "fields": touched})

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "state_file": str(path),
        "updated": updated,
        "created": created,
        "skipped": skipped,
    }
    if dry_run:
        return result

    data["version"] = int(data.get("version") or 1)
    data["companies"] = companies
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp", delete=False
    )
    try:
        with handle as stream:
            stream.write(text + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise
    return result


def check(prefetch: dict[str, Any], state_dir: Path | str) -> dict[str, Any]:
    """合并之后回看：清单上还有谁一项都没查到（这些人正文里不会出现股权行）。"""
    facts, aliases = facts_store.load_facts(state_dir)
    rows = prefetch.get("rows") if isinstance(prefetch, dict) else None
    if not isinstance(rows, list):
        raise ValueError("快照里没有 rows，先跑 weekly_local.py --execute --prefetch-realestate")
    covered: list[str] = []
    missing: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        resolved = facts_store.resolve(facts, aliases, row.get("qcc_name"), row.get("key"), name)
        entry = resolved[1] if resolved else None
        if entry and facts_store.has_content(entry):
            covered.append(name)
        else:
            missing.append({"name": name, "qcc_name": str(row.get("qcc_name") or "")})
    return {"ok": True, "total": len(rows), "covered": covered, "missing": missing}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="把企查查 MCP 查到的股权穿透／系属／项目并进事实账")
    sub = parser.add_subparsers(dest="cmd", required=True)

    merge = sub.add_parser("merge", help="合并批次 JSON 进 state/realestate_facts.json")
    merge.add_argument("--input", type=Path, required=True, help="Agent 写的批次 JSON")
    merge.add_argument("--state-dir", type=Path, default=BASE_DIR / "state")
    merge.add_argument("--dry-run", action="store_true", help="只报告将要改什么，不写盘")

    check_cmd = sub.add_parser("check", help="核对本期名单还有谁没核定")
    check_cmd.add_argument("--prefetch", type=Path, required=True, help="runner 吐出的 realestate_prefetch_*.json")
    check_cmd.add_argument("--state-dir", type=Path, default=BASE_DIR / "state")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "merge":
            batch = json.loads(args.input.read_text(encoding="utf-8"))
            result = merge_batch(batch, args.state_dir, dry_run=args.dry_run)
        else:
            prefetch = json.loads(args.prefetch.read_text(encoding="utf-8"))
            result = check(prefetch, args.state_dir)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
