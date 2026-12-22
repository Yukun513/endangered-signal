#!/usr/bin/env python
"""项目资料索引（离线缓存）。

把飞书【项目信息台账】sheet 的「项目名称 / 进度 / 内部阶段 / 业务类型 / 飞书文件夹（主）」
以及【1、项目信息】文件夹树抓成本地 JSON，供 weekly_local.py 在周报附录里回答
「这家公司我们之前是不是接触过、资料在哪个文件夹」。

为什么离线缓存：周报 runner 要确定性、要能在网络抖动时跑完；匹配是纯本地字符串比对，
不该在出报告时临时打飞书接口。

用法：
  python -X utf8 weekly/project_index.py --refresh        # 重建 state/project_index.json
  python -X utf8 weekly/project_index.py --status         # 只打印当前缓存摘要
  python -X utf8 weekly/project_index.py --refresh --print-matches 四川直接以虚构名「天益国际」指代大厦开发有限公司

写盘目标：weekly/state/project_index.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
INDEX_PATH = STATE_DIR / "project_index.json"

try:
    from runtime import runtime_config
except ImportError:  # 兼容包导入
    from .runtime import runtime_config  # type: ignore

_RT = runtime_config()
LARK_CLI = _RT.get("lark_cli_cmd") or shutil.which("lark-cli.cmd") or shutil.which("lark-cli") or "lark-cli"
PROFILE = "claude-app"
SPREADSHEET_TOKEN = _RT.get("ledger_sheet_token", "")
FOLDER_ROOT = _RT.get("project_folder_root", "")  # 【1、项目信息】
DRIVE_PREFIX = f"https://{_RT['tenant_domain']}/drive/folder/"

# 台账 sheet：只扫这两张有人维护的（原始总表无文件夹列，项目统计/人效是衍生表）
SHEETS: list[dict[str, Any]] = [
    {"sheet_id": "2CYRCV", "name": "新基表", "rows": 400},
    {"sheet_id": "4HdwBf", "name": "24年前备查基础信息表", "rows": 760},
]

COLUMNS = {
    "name": "A",
    "progress": "B",
    "stage": "D",
    "biz": "K",
    "city": "AD",
    "region": "AE",
    "folder": "BG",
    "alt": "BH",
}
TZ = timezone(timedelta(hours=8))


class IndexError_(RuntimeError):
    pass


def _lark(args: Sequence[str]) -> dict[str, Any]:
    argv = [LARK_CLI, "--profile", PROFILE, *args]
    env = os.environ.copy()
    env["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
    env["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"
    completed = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env=env,
        shell=False,
    )
    raw = (completed.stdout or "").strip() or (completed.stderr or "").strip()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise IndexError_(f"lark 返回非 JSON（exit={completed.returncode}）：{raw[:300]}") from exc
    if completed.returncode != 0 or payload.get("ok") is not True:
        raise IndexError_(f"lark 调用失败（exit={completed.returncode}）：{raw[:300]}")
    return payload


def _cell_text(cell: dict[str, Any]) -> str:
    value = cell.get("value")
    return "" if value is None else str(value).strip()


def _cell_links(cell: dict[str, Any]) -> list[dict[str, str]]:
    links: list[dict[str, str]] = []
    for seg in cell.get("rich_text") or []:
        link = seg.get("link")
        if link:
            links.append({"url": str(link).strip(), "text": str(seg.get("text") or "").strip()})
    return links


def _col_letter(index: int) -> str:
    letters = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def fetch_column(sheet_id: str, col: str, rows: int) -> dict[int, dict[str, Any]]:
    """读单列，返回 {行号: {"text":..., "links":[...]}}。分块避免响应过大。"""
    out: dict[int, dict[str, Any]] = {}
    chunk = 260
    start = 1
    while start <= rows:
        end = min(start + chunk - 1, rows)
        payload = _lark(
            [
                "sheets",
                "+cells-get",
                "--spreadsheet-token",
                SPREADSHEET_TOKEN,
                "--sheet-id",
                sheet_id,
                "--range",
                f"{col}{start}:{col}{end}",
                "--include",
                "value",
                "--as",
                "bot",
            ]
        )
        ranges = ((payload.get("data") or {}).get("ranges") or [])
        if not ranges:
            raise IndexError_(f"cells-get 无 ranges：{col}{start}:{col}{end}")
        rng = ranges[0]
        row_indices = rng.get("row_indices") or []
        cells = rng.get("cells") or []
        for pos, row_no in enumerate(row_indices):
            row = cells[pos] if pos < len(cells) else []
            cell = row[0] if row else {}
            text = _cell_text(cell)
            links = _cell_links(cell)
            if text or links:
                out[int(row_no)] = {"text": text, "links": links}
        start = end + 1
    return out


def build_sheet_projects() -> tuple[list[dict[str, Any]], list[str]]:
    projects: list[dict[str, Any]] = []
    notes: list[str] = []
    for sheet in SHEETS:
        cols = {key: fetch_column(sheet["sheet_id"], letter, sheet["rows"]) for key, letter in COLUMNS.items()}
        notes.append(
            f"{sheet['name']}: " + "，".join(f"{key}={len(val)}行" for key, val in cols.items())
        )
        rows = sorted({row for val in cols.values() for row in val})
        for row in rows:
            name = (cols["name"].get(row) or {}).get("text", "")
            if not name or name == "项目名称":
                continue
            folder = cols["folder"].get(row) or {}
            folder_links = [link for link in folder.get("links") or [] if "/folder/" in link["url"]]
            alt_links: list[dict[str, str]] = []
            for link in (cols["alt"].get(row) or {}).get("links") or []:
                if link["url"] not in {item["url"] for item in folder_links}:
                    alt_links.append(link)
            projects.append(
                {
                    "name": name,
                    "progress": (cols["progress"].get(row) or {}).get("text", ""),
                    "stage": (cols["stage"].get(row) or {}).get("text", ""),
                    "biz": (cols["biz"].get(row) or {}).get("text", ""),
                    "city": (cols["city"].get(row) or {}).get("text", ""),
                    "region": (cols["region"].get(row) or {}).get("text", ""),
                    "folder_label": folder.get("text", ""),
                    "folder_url": folder_links[0]["url"] if folder_links else "",
                    "alt_urls": [link["url"] for link in alt_links],
                    "alt_labels": [link["text"] for link in alt_links],
                    "sheet": sheet["name"],
                    "row": row,
                }
            )
    return projects, notes


def _descend(name: str) -> bool:
    """只往下钻归档目录（0、【2025年前】、排除&暂缓项目存档），普通项目文件夹不再展开。"""
    return bool(re.search(r"^(0、|\d、?【)", name)) or "存档" in name or "整理区" in name


def crawl_folders(root: str = FOLDER_ROOT) -> list[dict[str, Any]]:
    folders: list[dict[str, Any]] = []
    queue: list[tuple[str, str, int]] = [(root, "【1、项目信息】", 0)]
    seen: set[str] = set()
    while queue:
        token, path, depth = queue.pop(0)
        if token in seen:
            continue
        seen.add(token)
        page_token = ""
        while True:
            args = [
                "drive",
                "files",
                "list",
                "--folder-token",
                token,
                "--as",
                "user",
                "--page-size",
                "200",
            ]
            if page_token:
                args += ["--page-token", page_token]
            payload = _lark(args)
            data = payload.get("data") or {}
            for item in data.get("files") or []:
                if item.get("type") != "folder":
                    continue
                name = str(item.get("name") or "").strip()
                url = str(item.get("url") or (DRIVE_PREFIX + str(item.get("token") or ""))).strip()
                sub_path = f"{path}/{name}"
                folders.append({"name": name, "path": sub_path, "url": url, "depth": depth + 1})
                if depth < 2 and _descend(name) and item.get("token"):
                    queue.append((str(item["token"]), sub_path, depth + 1))
            page_token = str(data.get("next_page_token") or data.get("page_token") or "")
            if not data.get("has_more") or not page_token:
                break
    return folders


def build_index(*, skip_folders: bool = False) -> dict[str, Any]:
    projects, notes = build_sheet_projects()
    folders = [] if skip_folders else crawl_folders()
    return {
        "built_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "spreadsheet_token": SPREADSHEET_TOKEN,
        "folder_root": FOLDER_ROOT,
        "sheet_notes": notes,
        "projects": projects,
        "folders": folders,
    }


def write_index(index: dict[str, Any], path: Path = INDEX_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_index(path: Path = INDEX_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def summarize(index: dict[str, Any]) -> str:
    if not index:
        return "索引未建立：先跑 python -X utf8 weekly/project_index.py --refresh"
    projects = index.get("projects") or []
    folders = index.get("folders") or []
    linked = sum(1 for item in projects if item.get("folder_url"))
    lines = [
        f"建立时间：{index.get('built_at', '?')}",
        f"台账项目：{len(projects)} 行（其中 {linked} 行带文件夹链接）",
        f"文件夹：{len(folders)} 个（【1、项目信息】树，含归档子目录）",
        "来源：" + "；".join(index.get("sheet_notes") or []),
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="飞书项目台账/文件夹 -> 本地项目资料索引")
    parser.add_argument("--refresh", action="store_true", help="重建索引并写盘")
    parser.add_argument("--status", action="store_true", help="打印当前索引摘要")
    parser.add_argument("--skip-folders", action="store_true", help="只扫 sheet，不爬文件夹树")
    parser.add_argument("--path", type=Path, default=INDEX_PATH)
    parser.add_argument("--print-matches", nargs="*", help="对给定企业名试跑匹配")
    args = parser.parse_args(argv)

    if args.refresh:
        index = build_index(skip_folders=args.skip_folders)
        write_index(index, args.path)
        print(summarize(index))
        return 0
    index = load_index(args.path)
    if args.print_matches is not None:
        from weekly_local import match_project_assets  # 延迟导入，避免循环依赖

        for name in args.print_matches:
            hits = match_project_assets(name, index)
            print(f"—— {name}：{len(hits)} 条")
            for hit in hits:
                print(f"   · {hit['project']}｜{hit['status']}｜{hit['url']}")
        return 0
    print(summarize(index))
    return 0


if __name__ == "__main__":
    sys.exit(main())
