# -*- coding: utf-8 -*-
"""04·分数快照的读写通道。

设计要点
--------
1. 分页读取：lark-cli 的 --limit 上限是 200，386 家必须翻页，且要按字段名
   索引（列式返回），不能按位置。
2. 分批写入：+record-batch-create 单次不超过 200 条，这里按 100 条切，
   留出余量，避免命令体过大被 cmd.exe 截断。
3. 幂等：写前先查该 快照批次 是否已存在，存在则默认拒绝，除非 --replace。
4. 回读校验：写完抽样 record-get，确认分数真的落库，不信任 ok=true。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any, Optional

from .core import TABLE_04, column_rows, validate_records

try:
    from ..runtime import runtime_config
except ImportError:  # 兼容 sys.path 注入式导入（snapshot 当顶层包）
    from runtime import runtime_config  # type: ignore

_RT = runtime_config()
BASE_TOKEN = _RT["base_token"]
DEFAULT_LARK = _RT.get("lark_cli_cmd") or shutil.which("lark-cli.cmd") or shutil.which("lark-cli") or "lark-cli"
PROFILE = "claude-app"
IDENTITY = "bot"
PAGE_LIMIT = 200
WRITE_CHUNK = 100

# 临时请求体必须落在 lark-cli 能算出相对路径的位置。项目根在 D 盘，
# 系统 temp 常在 C 盘，跨盘 os.path.relpath 会直接抛 ValueError。
# 这里锚定到本文件所在目录（weekly/snapshot → weekly），不依赖调用时的 cwd：
# 2026-12-22 实测，从别的目录调用 os.getcwd() 版本会崩在这一步。
_SPOOL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SnapshotError(RuntimeError):
    """快照流程的可读错误，供 CLI 直接展示。"""


def _lark_bin() -> str:
    return os.environ.get("LARK_CLI") or DEFAULT_LARK


def _invoke(args: list[str]) -> dict[str, Any]:
    """调用 lark-cli 并解析 JSON。显式 utf-8 解码，避开 Windows 管道 GBK。"""
    proc = subprocess.run([_lark_bin()] + args, capture_output=True)
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if not out:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise SnapshotError(f"lark-cli 无输出：{err[:400]}")
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        raise SnapshotError(f"lark-cli 输出非 JSON：{out[:400]}")
    if not payload.get("ok"):
        err = payload.get("error") or {}
        raise SnapshotError(f"lark-cli 失败：{err.get('message') or payload}")
    return payload


def _invoke_with_body(args: list[str], body: dict[str, Any]) -> dict[str, Any]:
    """带请求体的调用：把 JSON 落盘再用 @相对路径 传，绝不内联进命令行。

    两个 Windows 坑（都实测踩过）：
    1. 内联 --json：100 条明细会触发「命令行太长」（cmd 上限 8191 字符）。
    2. @绝对路径：lark-cli 明确拒绝，要求「relative path within current directory」。
    所以临时文件必须建在**当前盘**下（系统 temp 常在 C 盘，项目在 D 盘，
    跨盘算不出相对路径），再用相对路径引用。
    """
    tmp = tempfile.mkdtemp(prefix=".snap-", dir=_SPOOL_DIR)
    try:
        path = os.path.join(tmp, "body.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(body, fh, ensure_ascii=False)
        # 相对路径要相对**子进程的 cwd** 来算，所以下面 subprocess 也把 cwd 钉到 _SPOOL_DIR。
        # 只改临时目录不改 cwd 是没用的：cwd 若在别处，relpath 会算出 ../..，
        # lark-cli 同样拒收（要求 relative path within current directory）。
        rel = "@" + os.path.relpath(path, _SPOOL_DIR).replace(os.sep, "/")
        full = list(args) + ["--json", rel]
        proc = subprocess.run([_lark_bin()] + full, capture_output=True, cwd=_SPOOL_DIR)
        out = proc.stdout.decode("utf-8", errors="replace").strip()
        if not out:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise SnapshotError(f"lark-cli 无输出：{err[:400]}")
        try:
            payload = json.loads(out)
        except json.JSONDecodeError:
            raise SnapshotError(f"lark-cli 输出非 JSON：{out[:400]}")
        if not payload.get("ok"):
            err = payload.get("error") or {}
            raise SnapshotError(f"lark-cli 失败：{err.get('message') or payload}")
        return payload
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def fetch_all(table_id: str = TABLE_04) -> list[dict[str, Any]]:
    """分页拉全表，还原成 [{字段名: 值}]。"""
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        env = _invoke(
            [
                "base", "+record-list", "--base-token", BASE_TOKEN,
                "--table-id", table_id, "--limit", str(PAGE_LIMIT),
                "--offset", str(offset), "--format", "json",
                "--profile", PROFILE, "--as", IDENTITY,
            ]
        )
        page = column_rows(env)
        if not page:
            break
        rows.extend(page)
        offset += len(page)
        if not ((env.get("data") or {}).get("has_more")):
            break
    return rows


def existing_batches(table_id: str = TABLE_04) -> set[str]:
    """已存在哪些快照批次；用于幂等判断。"""
    batches: set[str] = set()
    for row in fetch_all(table_id):
        name = row.get("快照批次")
        if isinstance(name, list):
            name = "".join(str(x) for x in name)
        if name:
            batches.add(str(name).strip())
    return batches


def delete_batch(batch: str, *, live: bool = False, table_id: str = TABLE_04) -> int:
    """删掉某一批次的全部记录（仅在 --replace 时调用）。

    单次删除上限 200 条（实测报 "record selection exceeds maximum limit of 200"），
    而一期的行数 = 在池家数 + 摘要 + 缺口，可能超过 200，故按 200 一批。
    """
    targets = []
    for row in fetch_all(table_id):
        name = row.get("快照批次")
        if isinstance(name, list):
            name = "".join(str(x) for x in name)
        if str(name or "").strip() == batch and row.get("_rid"):
            targets.append(row["_rid"])
    if not targets:
        return 0
    if not live:
        return len(targets)
    for start in range(0, len(targets), PAGE_LIMIT):
        chunk = targets[start : start + PAGE_LIMIT]
        _invoke_with_body(
            [
                "base", "+record-delete", "--base-token", BASE_TOKEN,
                "--table-id", table_id, "--profile", PROFILE, "--as", IDENTITY,
                "--yes",
            ],
            {"record_id_list": chunk},
        )
    return len(targets)


def create_records(
    records: list[dict[str, Any]], *, live: bool = False, table_id: str = TABLE_04
) -> list[str]:
    """分批建记录，返回新建的 rid 列表。"""
    if not records:
        return []
    validate_records(records)
    if not live:
        return []
    created: list[str] = []
    for start in range(0, len(records), WRITE_CHUNK):
        chunk = records[start : start + WRITE_CHUNK]
        body = {"create_records": chunk}
        env = _invoke_with_body(
            [
                "base", "+record-batch-create", "--base-token", BASE_TOKEN,
                "--table-id", table_id, "--profile", PROFILE, "--as", IDENTITY,
            ],
            body,
        )
        data = env.get("data") or {}
        ids = data.get("record_id_list") or data.get("record_ids") or []
        if not isinstance(ids, list) or len(ids) != len(chunk):
            raise SnapshotError(
                f"建记录返回 {len(ids) if isinstance(ids, list) else '?'} 个 id，"
                f"期望 {len(chunk)} 个；已中止，请检查 04 表当前内容"
            )
        created.extend(ids)
    return created


def verify_sample(
    created: list[str], records: list[dict[str, Any]], *, table_id: str = TABLE_04, n: int = 3
) -> list[dict[str, Any]]:
    """抽样回读：确认分数确实落库，不依赖 ok=true。"""
    if not created:
        return []
    by_index = list(range(len(created)))
    step = max(1, len(by_index) // n)
    checks = []
    for idx in by_index[::step][:n]:
        rid = created[idx]
        env = _invoke(
            [
                "base", "+record-get", "--base-token", BASE_TOKEN, "--table-id", table_id,
                "--record-id", rid, "--format", "json",
                "--profile", PROFILE, "--as", IDENTITY,
            ]
        )
        got = column_rows(env)
        actual = got[0] if got else {}
        expected = records[idx]
        problems = []
        for key in ("风险分", "机会分", "排名", "快照批次", "记录类型"):
            if key not in expected:
                continue
            want = expected[key]
            have = actual.get(key)
            if isinstance(have, list):
                have = "".join(str(x) for x in have)
            if isinstance(want, float) and isinstance(have, (int, float)):
                if abs(float(have) - want) > 0.02:
                    problems.append(f"{key}: 期望{want} 实际{have}")
            elif str(have).strip() != str(want).strip():
                problems.append(f"{key}: 期望{want} 实际{have}")
        checks.append({"rid": rid, "ok": not problems, "problems": problems})
    return checks
