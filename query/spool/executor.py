# -*- coding: utf-8 -*-
"""Run-directory lifecycle and ordered Base write/readback operations."""
from __future__ import annotations

from contextlib import contextmanager
import copy
import datetime as dt
import json
import os
from pathlib import Path
import secrets
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from .core import (
    ARCHIVE_TABLE_ID,
    BASE_TOKEN,
    BASE_URL,
    BATCH_LIMIT,
    TABLE_ID,
    USER_ID,
    ConflictError,
    PayloadError,
    QccDataError,
    SchemaError,
    SelectionError,
    SpoolError,
    VerificationError,
    archive_gate,
    archive_plan,
    out_of_pool_rids,
    build_create_payload,
    build_delete_payload,
    build_summary,
    canonical_json,
    cell_text,
    compare_record,
    make_payload,
    prewrite_conflicts,
    record_from_get,
    record_is_absent,
    records_from_page,
    schema_from_envelope,
    select_batch,
    sha256_json,
    split_payload,
    validate_archive_schema,
    validate_create_payload,
    validate_delete_payload,
    validate_payload,
    validate_schema,
)
from .lark_cli import LarkProcessError, NATIVE_RECORDS_PATH, run_lark

# Semantic alias used throughout the run artifacts.
payload_hash = sha256_json


def schema_hash(fields: list[dict[str, Any]]) -> str:
    """Hash schema semantics, not the API's unstable field ordering."""
    return sha256_json(sorted(fields, key=lambda item: str(item.get("name") or "")))


class StateError(SpoolError):
    code = 15


class LockError(StateError):
    code = 15


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".tmp-{os.getpid()}-{secrets.token_hex(3)}")
    with temp.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(temp, path)


def local_today() -> dt.date:
    return dt.datetime.now(ZoneInfo("Asia/Shanghai")).date()


def new_run_id(day: dt.date) -> str:
    return f"spool-{day.strftime('%Y%m%d')}-{secrets.token_hex(4)}"


def field_args() -> list[str]:
    return ["base", "+field-list", "--base-token", BASE_TOKEN, "--table-id", TABLE_ID]


def list_args(offset: int) -> list[str]:
    return [
        "base", "+record-list", "--base-token", BASE_TOKEN, "--table-id", TABLE_ID,
        "--limit", "200", "--offset", str(offset),
    ]


def native_list_args(page_token: Optional[str]) -> list[str]:
    params: dict[str, Any] = {"page_size": 200}
    if page_token:
        params["page_token"] = page_token
    return ["api", "GET", NATIVE_RECORDS_PATH, "--params", canonical_json(params)]


def get_args(rid: str) -> list[str]:
    return [
        "base", "+record-get", "--base-token", BASE_TOKEN, "--table-id", TABLE_ID,
        "--record-id", rid,
    ]


def update_args(payload: dict[str, Any], store: RunStore, *, use_file: bool = False) -> list[str]:
    validate_payload(payload)
    json_arg = canonical_json(payload)
    if use_file:
        rid = next(iter(payload["update_records"]))
        filename = f"update-{rid}.json"
        write_json(store.run_dir / filename, payload)
        json_arg = "@" + filename
    return [
        "base", "+record-batch-update", "--base-token", BASE_TOKEN, "--table-id", TABLE_ID,
        "--json", json_arg,
    ]


# --- 03 归档表的读写参数（2026-12-21）------------------------------------
# 三条命令都显式带 --table-id，且写操作一律 use_file=True：
# npm 的 lark-cli.cmd 会把 `^` 当转义符吃掉（实测 `x0.5^5d/60d` → `x0.55d`），
# 只有把 JSON 落到文件再传 `@file` 才能保证信号明细原样入库。

def archive_field_args() -> list[str]:
    return ["base", "+field-list", "--base-token", BASE_TOKEN, "--table-id", ARCHIVE_TABLE_ID]


def archive_list_args(offset: int) -> list[str]:
    return [
        "base", "+record-list", "--base-token", BASE_TOKEN, "--table-id", ARCHIVE_TABLE_ID,
        "--limit", "200", "--offset", str(offset),
    ]


def archive_get_args(rid: str) -> list[str]:
    return [
        "base", "+record-get", "--base-token", BASE_TOKEN, "--table-id", ARCHIVE_TABLE_ID,
        "--record-id", rid,
    ]


def archive_create_args(payload: dict[str, Any], store: RunStore) -> list[str]:
    validate_create_payload(payload)
    # lark-cli 的 --json @file 只接受「相对当前目录」的路径，而 run_lark 的 cwd
    # 就是 store.run_dir，所以这里只能传文件名，不能传绝对路径。
    filename = "archive-create.json"
    write_json(store.run_dir / filename, payload)
    return [
        "base", "+record-batch-create", "--base-token", BASE_TOKEN,
        "--table-id", ARCHIVE_TABLE_ID, "--json", "@" + filename,
    ]


def delete_args(payload: dict[str, Any], store: RunStore) -> list[str]:
    validate_delete_payload(payload)
    filename = "archive-delete.json"
    write_json(store.run_dir / filename, payload)
    return [
        "base", "+record-delete", "--base-token", BASE_TOKEN, "--table-id", TABLE_ID,
        "--json", "@" + filename,
    ]


class RunStore:
    def __init__(self, workdir: Path, run_id: str):
        self.workdir = Path(workdir)
        self.run_id = run_id
        self.run_dir = self.workdir / "runs" / run_id

    @property
    def manifest_path(self) -> Path:
        return self.run_dir / "manifest.json"

    @property
    def audit_path(self) -> Path:
        return self.run_dir / "lark-argv.jsonl"

    def create(self, manifest: dict[str, Any]) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=False)
        write_json(self.manifest_path, manifest)
        write_json(
            self.run_dir / "lock.json",
            {"run_id": self.run_id, "state": manifest["state"], "batch_lock": True},
        )

    def open(self) -> None:
        if not self.manifest_path.is_file():
            raise StateError(f"run manifest not found: {self.manifest_path}")

    def manifest(self) -> dict[str, Any]:
        self.open()
        return read_json(self.manifest_path)

    def save_manifest(self, manifest: dict[str, Any]) -> None:
        write_json(self.manifest_path, manifest)

    def set_state(self, state: str, **updates: Any) -> dict[str, Any]:
        manifest = self.manifest()
        manifest["state"] = state
        manifest.update(updates)
        manifest.setdefault("steps", []).append(
            {"state": state, "at": dt.datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()}
        )
        self.save_manifest(manifest)
        write_json(
            self.run_dir / "lock.json",
            {
                "run_id": self.run_id,
                "state": state,
                "batch_lock": state not in ("verified", "notified", "no_work"),
                "payload_sha256": manifest.get("payload_sha256"),
            },
        )
        return manifest

    @contextmanager
    def operation(self):
        """Short process-level lock; lock.json remains as the durable batch lock."""
        self.open()
        path = self.run_dir / ".operation.lock"
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            raise LockError(f"another operation holds {path}; inspect before retrying") from exc
        try:
            os.write(fd, f"pid={os.getpid()} run_id={self.run_id}\n".encode("ascii"))
            os.close(fd)
            yield
        finally:
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def invoke(
    store: RunStore,
    args: list[str],
    *,
    dry_run: bool = False,
    live: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
    input_text: Optional[str] = None,
) -> dict[str, Any]:
    return run_lark(
        args,
        executable=executable,
        dry_run=dry_run,
        live=live,
        runner=runner,
        audit_path=store.audit_path,
        input_text=input_text,
        cwd=store.run_dir,
    )


def _load_pages(path: Path) -> list[dict[str, Any]]:
    value = read_json(path)
    if isinstance(value, list):
        return value
    return [value]


LIVE_STATES = (
    "one_verified", "rest_written", "verified", "notified",
    # 归档发生在 verify 之后；这些状态同样代表「当天已真实写回 Base」。
    "archiving", "archived", "archive_partial", "archive_done",
)


def _live_batches_today(workdir: Path, day: dt.date, exclude: str) -> list[str]:
    """当天已真正写回 Base 的批次（用于日内 ≤20 家风控闸门）。"""
    runs = Path(workdir) / "runs"
    if not runs.is_dir():
        return []
    found: list[str] = []
    for manifest_path in runs.glob("*/manifest.json"):
        if manifest_path.parent.name == exclude:
            continue
        try:
            manifest = read_json(manifest_path)
        except (OSError, ValueError):
            continue
        if manifest.get("run_date_iso") != day.isoformat():
            continue
        if manifest.get("state") in LIVE_STATES:
            found.append(str(manifest.get("run_id") or manifest_path.parent.name))
    return sorted(found)


def select_command(
    workdir: Path,
    *,
    run_id: Optional[str] = None,
    date_iso: Optional[str] = None,
    fields_file: Optional[Path] = None,
    records_file: Optional[Path] = None,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
    allow_second_batch: bool = False,
) -> dict[str, Any]:
    day = dt.date.fromisoformat(date_iso) if date_iso else local_today()
    run_id = run_id or new_run_id(day)
    # 企查查防风控纪律是每日 ≤20 家；计划任务每天一批，正好一天一批。
    # 界面「立即运行」若当天已有一批真实写回，则本日批次视为已完成——
    # 返回既成事实供上层报“跳过”，既不重复烧额度，也不让计划任务报失败。
    if fields_file is None and not allow_second_batch:
        existing = _live_batches_today(workdir, day, run_id)
        if existing:
            return {
                "run_id": run_id,
                "state": "already_ran_today",
                "skipped": True,
                "date": day.isoformat(),
                "existing_batches": existing,
                "note": (
                    f"{day.isoformat()} 已有写回批次 {', '.join(existing)}；"
                    "按“每日 ≤20 家”防风控纪律，本日批次视为已完成，不再开第二批。"
                    "如需补跑，显式加 --allow-second-batch。"
                ),
            }
    store = RunStore(workdir, run_id)
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "run_date_iso": day.isoformat(),
        "run_date_mmdd": day.strftime("%m-%d"),
        "created_at": dt.datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "base_token": BASE_TOKEN,
        "table_id": TABLE_ID,
        "profile": "claude-app",
        "identity": "bot",
        "batch_limit": BATCH_LIMIT,
        "state": "selecting",
        "payload_sha256": None,
        "steps": [],
    }
    store.create(manifest)
    with store.operation():
        if (fields_file is None) != (records_file is None):
            raise SelectionError("offline selection requires both --fields-file and --records-file")
        if fields_file is not None and records_file is not None:
            fields_envelope = read_json(fields_file)
            pages = _load_pages(records_file)
        else:
            fields_envelope = invoke(store, field_args(), runner=runner, executable=executable)
            pages = []
            if runner is None:
                # The live CLI's +record-list shortcut omits record_id.  Use
                # the exact native read endpoint, which returns both record_id
                # and an opaque page_token without guessing old rid mappings.
                page_token = None
                for page_number in range(1, 10001):
                    page = invoke(store, native_list_args(page_token), runner=runner, executable=executable)
                    pages.append(page)
                    data = page.get("data") or {}
                    raw_rows = data.get("records") or data.get("items") or data.get("data") or []
                    if not data.get("has_more"):
                        break
                    if not raw_rows:
                        raise SchemaError("has_more=true with an empty page; refusing truncated selection")
                    page_token = data.get("page_token")
                    if not page_token:
                        raise SchemaError("has_more=true without a native page_token")
                else:
                    raise SchemaError("pagination exceeded 10000 pages")
            else:
                # Offline fixtures exercise the legacy two-page shortcut shape.
                offset = 0
                for page_number in range(1, 10001):
                    page = invoke(store, list_args(offset), runner=runner, executable=executable)
                    pages.append(page)
                    data = page.get("data") or {}
                    raw_rows = data.get("records") or data.get("items") or data.get("data") or []
                    if not data.get("has_more"):
                        break
                    if not raw_rows:
                        raise SchemaError("has_more=true with an empty page; refusing truncated selection")
                    offset += len(raw_rows)
                else:
                    raise SchemaError("pagination exceeded 10000 pages")
        schema_fields = schema_from_envelope(fields_envelope)
        validate_schema(schema_fields)
        records: list[dict[str, Any]] = []
        for page in pages:
            records.extend(records_from_page(page))
        selection = select_batch(records, today=day)
        write_json(store.run_dir / "fields.json", fields_envelope)
        write_json(store.run_dir / "base_pages.json", pages)
        write_json(store.run_dir / "base_records.json", records)
        write_json(store.run_dir / "batch.json", selection["records"])
        write_json(store.run_dir / "selection.json", selection)
        write_json(
            store.run_dir / "record_snapshot.json",
            {
                r["rid"]: {
                    "name": r["name"],
                    "followup_sha256": sha256_json(r.get("existing_followup") or ""),
                }
                for r in selection["records"]
            },
        )
        state = "selected" if selection["records"] else "no_work"
        store.set_state(state, selection=selection, field_schema_sha256=schema_hash(schema_fields))
        return store.manifest()


def normalize_command(
    workdir: Path,
    run_id: str,
    qcc_results_file: Path,
) -> dict[str, Any]:
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("selected", "normalized", "dry_run"):
            raise StateError(f"normalize is not valid after state {manifest['state']}")
        batch = read_json(store.run_dir / "batch.json")
        schema_fields = schema_from_envelope(read_json(store.run_dir / "fields.json"))
        results = read_json(qcc_results_file)
        payload, preview = make_payload(
            batch,
            results,
            run_id=run_id,
            mmdd=manifest["run_date_mmdd"],
            schema_fields=schema_fields,
            date_iso=manifest.get("run_date_iso"),
        )
        digest = payload_hash(payload)
        write_json(store.run_dir / "qcc_results.normalized-input.json", results)
        write_json(store.run_dir / "payload.json", payload)
        write_json(store.run_dir / "preview.json", preview)
        (store.run_dir / "payload.sha256").write_text(digest + "\n", encoding="utf-8")
        store.set_state("normalized", payload_sha256=digest, preview_sha256=sha256_json(preview))
        return {"run_id": run_id, "payload_sha256": digest, "preview": preview}


def _verified_payload(store: RunStore) -> dict[str, Any]:
    manifest = store.manifest()
    payload = read_json(store.run_dir / "payload.json")
    validate_payload(payload)
    digest = payload_hash(payload)
    if not manifest.get("payload_sha256") or digest != manifest["payload_sha256"]:
        raise PayloadError("payload hash differs from manifest; refusing to continue")
    if (store.run_dir / "payload.sha256").read_text(encoding="utf-8").strip() != digest:
        raise PayloadError("payload.sha256 sidecar mismatch")
    return payload


def _get_current(
    store: RunStore,
    batch: list[dict[str, Any]],
    *,
    dry_run: bool,
    runner: Optional[Callable[[list[str]], Any]],
    executable: Optional[str],
    tolerate_missing: bool = False,
) -> dict[str, dict[str, Any]]:
    current = {}
    for item in batch:
        try:
            envelope = invoke(
                store, get_args(item["rid"]), dry_run=dry_run, runner=runner, executable=executable
            )
        except LarkProcessError:
            if not tolerate_missing:
                raise
            # 只读归档计划时容忍「这行已被删」：run_lark 把 exit!=0 一律当失败，
            # 这里按 rid 记空，由 archive_plan 记成 gone_from_pool。
            current[item["rid"]] = None  # type: ignore[assignment]
            continue
        current[item["rid"]] = (
            None
            if tolerate_missing and record_is_absent(envelope, item["rid"])
            else record_from_get(envelope, expected_rid=item["rid"])
        )
    return current


def dry_run_command(
    workdir: Path,
    run_id: str,
    *,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("normalized", "dry_run"):
            raise StateError(f"dry-run requires normalized state, got {manifest['state']}")
        payload = _verified_payload(store)
        dry1, dry_rest = split_payload(payload)
        write_json(store.run_dir / "dry1.json", dry1)
        write_json(store.run_dir / "dry_rest.json", dry_rest)
        write_json(
            store.run_dir / "dry_run_hashes.json",
            {
                "source_payload_sha256": payload_hash(payload),
                "dry1_sha256": payload_hash(dry1),
                "dry_rest_sha256": payload_hash(dry_rest),
            },
        )
        fields_envelope = invoke(store, field_args(), dry_run=True, runner=runner, executable=executable)
        current_fields = schema_from_envelope(fields_envelope)
        validate_schema(current_fields)
        if schema_hash(current_fields) != manifest["field_schema_sha256"]:
            raise SchemaError("runtime field-list differs from selection schema; stop for review")
        batch = read_json(store.run_dir / "batch.json")
        current = _get_current(
            store, batch, dry_run=True, runner=runner, executable=executable
        )
        write_json(store.run_dir / "dry_run_records.json", current)
        conflicts = prewrite_conflicts(batch, current, payload, run_id)
        if conflicts:
            raise ConflictError("; ".join(conflicts))
        store.set_state("dry_run", dry_run_only_reads=True)
        return {
            "run_id": run_id,
            "ok": True,
            "only_read_commands": ["record-list", "field-list", "record-get"],
            "dry1": dry1,
            "dry_rest_count": len(dry_rest["update_records"]),
        }


def _check_ignored(envelope: dict[str, Any]) -> None:
    data = envelope.get("data") or {}
    ignored = data.get("ignored_fields") if isinstance(data, dict) else None
    if ignored:
        raise VerificationError("Base returned ignored_fields: " + canonical_json(ignored))


def _write_and_verify_one(
    store: RunStore,
    item: dict[str, Any],
    expected: dict[str, Any],
    payload: dict[str, Any],
    run_id: str,
    *,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
    on_conflict: Optional[Callable[[], None]] = None,
    response_artifact: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """单条记录写回的标准闭环：读前冲突检查 → 幂等跳过或写入 → 校验 ignored → 立即逐字段回读。"""
    rid = item["rid"]
    current = _get_current(store, [item], dry_run=False, runner=runner, executable=executable)
    conflicts = prewrite_conflicts([item], current, payload, run_id)
    if conflicts:
        if on_conflict:
            on_conflict()
        raise ConflictError("; ".join(conflicts))
    if not compare_record(expected, current[rid]["fields"]):
        response = {"ok": True, "data": {"skipped": "already_verified"}}
    else:
        one = {"update_records": {rid: expected}}
        response = invoke(
            store,
            update_args(one, store, use_file=runner is None),
            live=True,
            runner=runner,
            executable=executable,
        )
        if response_artifact:
            write_json(store.run_dir / response_artifact, response)
        _check_ignored(response)
    readback = invoke(store, get_args(rid), runner=runner, executable=executable)
    actual = record_from_get(readback, expected_rid=rid)
    mismatches = compare_record(expected, actual["fields"])
    return response, actual, mismatches


def write_one_command(
    workdir: Path,
    run_id: str,
    *,
    live: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    if not live:
        raise StateError("write-one requires --live after the scheduled task's standing authorization")
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("dry_run", "write_one_failed"):
            raise StateError(f"write-one requires dry_run state, got {manifest['state']}")
        payload = _verified_payload(store)
        dry1, _ = split_payload(payload)
        if not dry1["update_records"]:
            raise PayloadError("empty dry1")
        batch = read_json(store.run_dir / "batch.json")
        item = batch[0]
        rid = item["rid"]
        expected = dry1["update_records"][rid]
        _, actual, mismatches = _write_and_verify_one(
            store,
            item,
            expected,
            payload,
            run_id,
            runner=runner,
            executable=executable,
            response_artifact="write_one_response.json",
        )
        verification = {"rid": rid, "ok": not mismatches, "mismatches": mismatches, "record": actual}
        write_json(store.run_dir / "write_one_verification.json", verification)
        if mismatches:
            store.set_state("write_one_failed")
            raise VerificationError("single-record readback failed: " + "; ".join(mismatches))
        store.set_state("one_verified", first_rid=rid)
        return verification


def write_rest_command(
    workdir: Path,
    run_id: str,
    *,
    live: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    if not live:
        raise StateError("write-rest requires --live after the scheduled task's standing authorization")
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("one_verified", "rest_partial"):
            raise StateError(f"write-rest requires one_verified state, got {manifest['state']}")
        payload = _verified_payload(store)
        _, rest = split_payload(payload)
        if len(rest["update_records"]) > 19:
            raise PayloadError("remaining batch exceeds 19")
        batch = read_json(store.run_dir / "batch.json")
        by_rid = {r["rid"]: r for r in batch}
        ledger_path = store.run_dir / "rest_ledger.json"
        ledger = read_json(ledger_path) if ledger_path.exists() else {"records": []}
        done = {r["rid"] for r in ledger["records"] if r.get("ok")}
        for rid, expected in rest["update_records"].items():
            if rid in done:
                continue
            response, _, mismatches = _write_and_verify_one(
                store,
                by_rid[rid],
                expected,
                payload,
                run_id,
                runner=runner,
                executable=executable,
                on_conflict=lambda: store.set_state("rest_partial"),
            )
            entry = {"rid": rid, "ok": not mismatches, "mismatches": mismatches, "response": response}
            ledger["records"].append(entry)
            write_json(ledger_path, ledger)
            if mismatches:
                store.set_state("rest_partial")
                raise VerificationError(f"remaining readback failed for {rid}: {mismatches}")
        store.set_state("rest_written", rest_count=len(rest["update_records"]))
        return {"ok": True, "count": len(rest["update_records"]), "ledger": ledger}


def _archive_names(store: RunStore, *, runner: Optional[Callable[[list[str]], Any]], executable: Optional[str]) -> set[str]:
    """03 现有债务人名单，用于「已在归档就不重复建」。"""
    names: set[str] = set()
    offset = 0
    while True:
        envelope = invoke(
            store, archive_list_args(offset), dry_run=True, runner=runner, executable=executable
        )
        rows = records_from_page(envelope, require_ids=False)
        for row in rows:
            name = cell_text(row["fields"].get("债务人")).strip()
            if name:
                names.add(name)
        if len(rows) < 200:
            return names
        offset += 200


def archive_plan_command(
    workdir: Path,
    run_id: str,
    *,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    """只读：算出本批该移入 03 的注销/吊销清单，并落盘计划。"""
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("verified", "notified"):
            raise StateError(f"archive-plan requires a sealed run, got {manifest['state']}")
        if not (store.run_dir / "seal.json").exists():
            raise StateError("archive-plan requires seal.json from a full readback")
        payload = _verified_payload(store)
        batch = read_json(store.run_dir / "batch.json")
        current = _get_current(
            store, batch, dry_run=False, runner=runner, executable=executable, tolerate_missing=True
        )
        absent = {rid for rid, row in current.items() if row is None}
        current = {rid: row for rid, row in current.items() if row is not None}
        schema_envelope = invoke(
            store, archive_field_args(), dry_run=True, runner=runner, executable=executable
        )
        archive_schema = schema_from_envelope(schema_envelope)
        existing = _archive_names(store, runner=runner, executable=executable)
        plan = archive_plan(
            payload,
            current,
            mmdd=manifest["run_date_mmdd"],
            archive_schema=archive_schema,
            existing_names=existing,
            absent_rids=absent,
        )
        write_json(store.run_dir / "archive_plan.json", plan)
        if not plan["creates"]:
            # 2026-12-23：企业已在 03 但 01 仍需删除时，下一步仍是 archive-write（推进状态）→ purge。
            return {
                "ok": True,
                "count": 0,
                "plan": plan,
                "next": "archive-write" if plan.get("deletes") else None,
            }
        return {"ok": True, "count": plan["count"], "plan": plan, "next": "archive-write"}


def archive_write_command(
    workdir: Path,
    run_id: str,
    *,
    live: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    """把注销/吊销建进 03（建成功并回读一致后，才允许 archive-purge 删 01）。"""
    if not live:
        raise StateError("archive-write requires --live after the scheduled task's standing authorization")
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("verified", "notified", "archiving"):
            raise StateError(f"archive-write requires a sealed run, got {manifest['state']}")
        plan_path = store.run_dir / "archive_plan.json"
        if not plan_path.exists():
            raise StateError("archive_plan.json missing; run archive-plan first")
        plan = read_json(plan_path)
        if not plan.get("creates"):
            # 2026-12-23 修复：本批注销/吊销企业在 03 里已存在（同名跳过创建），
            # 此时仍必须推进到 archived 状态，否则 archive-purge 会因状态不符而拒绝，
            # 01 主表里的记录永远删不掉。无所建记录 → archive_count 记 0。
            if plan.get("deletes"):
                store.set_state("archived", archive_count=0)
                return {
                    "ok": True,
                    "created": 0,
                    "skipped": len(plan.get("skipped") or []),
                    "next": "archive-purge",
                }
            # 2026-12-23：既无新建也无待删（如 01 记录已被人工删除）→ 归档已无事可做，
            # 直接标记 archive_done，避免编排器随后调用 archive-purge 因状态不符报错。
            store.set_state("archive_done", archived=0)
            return {
                "ok": True,
                "created": 0,
                "skipped": len(plan.get("skipped") or []),
                "next": None,
            }
        store.set_state("archiving")
        payload = build_create_payload(plan)
        response = invoke(
            store, archive_create_args(payload, store), live=True, runner=runner, executable=executable
        )
        _check_ignored(response)
        write_json(store.run_dir / "archive_create_response.json", response)
        created = _extract_created_ids(response)
        if len(created) != len(plan["creates"]):
            raise VerificationError(
                f"archive create returned {len(created)} ids for {len(plan['creates'])} records"
            )
        rows = []
        for entry, new_rid in zip(plan["creates"], created):
            readback = invoke(
                store, archive_get_args(new_rid), dry_run=True, runner=runner, executable=executable
            )
            actual = record_from_get(readback, expected_rid=new_rid)
            mismatches = compare_record(entry["fields"], actual["fields"])
            rows.append(
                {"rid01": entry["rid"], "rid03": new_rid, "name": entry["name"],
                 "reason": entry["reason"], "ok": not mismatches, "mismatches": mismatches}
            )
        write_json(store.run_dir / "archive_verification.json", {"rows": rows})
        if not all(r["ok"] for r in rows):
            store.set_state("archive_partial")
            raise VerificationError("archive readback mismatch; 01 未删除，见 archive_verification.json")
        store.set_state("archived", archive_count=len(rows))
        return {"ok": True, "created": len(rows), "rows": rows}


def _extract_created_ids(envelope: dict[str, Any]) -> list[str]:
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise SchemaError("batch-create response has no data object")
    for key in ("record_id_list", "record_ids", "ids"):
        ids = data.get(key)
        if isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids):
            return ids
    api = data.get("api")
    if isinstance(api, list):
        for step in api:
            body = step.get("body") if isinstance(step, dict) else None
            if isinstance(body, dict):
                records = body.get("records")
                if isinstance(records, list):
                    got = [
                        r.get("record_id") or r.get("id")
                        for r in records if isinstance(r, dict)
                    ]
                    if got and all(got):
                        return got
    records = data.get("records")
    if isinstance(records, list):
        got = [r.get("record_id") or r.get("id") for r in records if isinstance(r, dict)]
        if got and all(got):
            return got
    raise SchemaError("batch-create response did not expose created record ids")


def archive_purge_command(
    workdir: Path,
    run_id: str,
    *,
    live: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    """删掉 01 里已被 03 成功归档的记录；前置条件全部不满足就拒绝。"""
    if not live:
        raise StateError("archive-purge requires --live after the scheduled task's standing authorization")
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] == "archive_done":
            # 2026-12-23：已闭环（含无事可删）时重复调用为无操作，不报错。
            return {"ok": True, "deleted": 0, "names": [], "note": "归档已完成，无需删除"}
        if manifest["state"] != "archived":
            raise StateError(f"archive-purge requires archived state, got {manifest['state']}")
        plan = read_json(store.run_dir / "archive_plan.json")
        verification_path = store.run_dir / "archive_verification.json"
        # 2026-12-23：creates 为空（全部已在 03）时 archive-write 不产生回读文件，
        # 旧实现会让 purge 在这里抛 FileNotFoundError，把「本来能删」的路径变成崩溃。
        verification = (
            read_json(verification_path) if verification_path.exists() else {"rows": []}
        )
        ok_rows = [r for r in verification.get("rows") or [] if r.get("ok")]
        if len(ok_rows) != len(plan.get("creates") or []):
            raise StateError("03 未全部建成功，拒绝删 01")
        by_rid = {r["rid01"]: r for r in ok_rows}
        # 2026-12-23：03 中已存在同名记录（reused_archive）的条目没有新建回读行，
        # 但归档事实在 archive-plan 阶段已核对过（03 同名记录存在），允许一并删除。
        reused = {e["rid"] for e in plan.get("deletes") or [] if e.get("reused_archive")}
        entries = [
            {"rid": e["rid"], "name": e["name"]}
            for e in plan["deletes"]
            if e["rid"] in by_rid or e["rid"] in reused
        ]
        if not entries:
            raise StateError("no deletable records in archive plan")
        # 删前逐条确认 01 仍是注销/吊销，避免删掉已被他人改回存续的记录
        for entry in entries:
            envelope = invoke(
                store, get_args(entry["rid"]), dry_run=True, runner=runner, executable=executable
            )
            actual = record_from_get(envelope, expected_rid=entry["rid"])
            status = cell_text(actual["fields"].get("存续状态")).strip()
            if status not in ("注销", "吊销"):
                raise ConflictError(f"{entry['name']}({entry['rid']}) 存续状态已变为 {status!r}，拒绝删除")
        payload = build_delete_payload({"deletes": entries})
        response = invoke(
            store, delete_args(payload, store), live=True, runner=runner, executable=executable
        )
        write_json(store.run_dir / "archive_delete_response.json", response)
        store.set_state("archive_done", archived=len(entries))
        return {"ok": True, "deleted": len(entries), "names": [e["name"] for e in entries]}


def verify_command(
    workdir: Path,
    run_id: str,
    *,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] not in ("rest_written", "verified", "notified"):
            raise StateError(f"verify requires rest_written/verified state, got {manifest['state']}")
        payload = _verified_payload(store)
        batch = read_json(store.run_dir / "batch.json")
        current = _get_current(store, batch, dry_run=False, runner=runner, executable=executable)
        rows = []
        for item in batch:
            rid = item["rid"]
            mismatches = compare_record(payload["update_records"][rid], current[rid]["fields"])
            rows.append({"rid": rid, "ok": not mismatches, "mismatches": mismatches})
        verification = {
            "run_id": run_id,
            "payload_sha256": payload_hash(payload),
            "all_ok": all(r["ok"] for r in rows),
            "readback_count": len(rows),
            "rows": rows,
        }
        write_json(store.run_dir / "verification.json", verification)
        if not verification["all_ok"]:
            store.set_state("verification_failed")
            raise VerificationError("full rid readback mismatch; see verification.json")
        seal = {
            "run_id": run_id,
            "sealed_at": dt.datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
            "payload_sha256": payload_hash(payload),
            "verification_sha256": sha256_json(verification),
            "readback_count": len(rows),
        }
        write_json(store.run_dir / "seal.json", seal)
        store.set_state("verified", sealed=True)
        return verification


def resume_command(
    workdir: Path,
    run_id: str,
    *,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    """Read-only crash recovery decision; never issues a write or selects old idx queues."""
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        payload = _verified_payload(store)
        batch = read_json(store.run_dir / "batch.json")
        current = _get_current(store, batch, dry_run=False, runner=runner, executable=executable)
        rows = []
        for item in batch:
            rid = item["rid"]
            fields = current[rid]["fields"]
            expected = payload["update_records"][rid]
            matches = not compare_record(expected, fields)
            old_note = item.get("existing_followup") or ""
            unchanged = cell_text(fields.get("跟进记录")) == old_note
            rows.append({"rid": rid, "matches_payload": matches, "unchanged": unchanged})
        conflicts = [r["rid"] for r in rows if not r["matches_payload"] and not r["unchanged"]]
        if conflicts:
            result = {"ok": False, "next": "stop_conflict", "conflicts": conflicts, "rows": rows}
            write_json(store.run_dir / "resume.json", result)
            raise ConflictError("resume found records neither original nor expected: " + ", ".join(conflicts))
        matched = [r["rid"] for r in rows if r["matches_payload"]]
        if len(matched) == len(batch):
            next_action = "notify"
            verification = {
                "run_id": run_id,
                "payload_sha256": payload_hash(payload),
                "all_ok": True,
                "readback_count": len(rows),
                "rows": [{"rid": r["rid"], "ok": True, "mismatches": []} for r in rows],
                "recovered": True,
            }
            write_json(store.run_dir / "verification.json", verification)
            write_json(
                store.run_dir / "seal.json",
                {
                    "run_id": run_id,
                    "sealed_at": dt.datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                    "payload_sha256": payload_hash(payload),
                    "verification_sha256": sha256_json(verification),
                    "readback_count": len(rows),
                    "recovered": True,
                },
            )
            if manifest["state"] != "verified":
                store.set_state("verified", sealed=True, recovered=True)
        elif matched and matched[0] == batch[0]["rid"]:
            next_action = "write-rest"
        elif not matched:
            next_action = "write-one"
        else:
            result = {"ok": False, "next": "stop_partial_order", "rows": rows}
            write_json(store.run_dir / "resume.json", result)
            raise ConflictError("unexpected partial write order; manual inspection required")
        result = {
            "ok": True,
            "next": next_action,
            "matched": matched,
            "rows": rows,
            "checkpoint_rule": "after seal run select again against live Base; do not reuse idx/rids as a queue",
        }
        write_json(store.run_dir / "resume.json", result)
        return result


def merge_banner_command(
    workdir: Path,
    run_id: str,
    *,
    rid: str,
    keyno: str,
    banner_file: Path,
) -> dict[str, Any]:
    """Attach one browser banner without changing identity or field rules."""
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        if manifest["state"] != "selected":
            raise StateError(f"banner merge requires selected state, got {manifest['state']}")
        source = store.run_dir / "qcc_results.json"
        if not source.exists():
            source = store.run_dir / "qcc_state.json"
        results = read_json(source)
        if isinstance(results, dict) and isinstance(results.get("results"), list):
            results = results["results"]
        if not isinstance(results, list):
            raise QccDataError("qcc_state.json must contain a result array")
        matches = [r for r in results if isinstance(r, dict) and r.get("rid") == rid]
        if len(matches) != 1:
            raise QccDataError(f"expected one QCC result for {rid}")
        row = matches[0]
        banner = read_json(banner_file)
        # 2026-12-10 合并采集：页面捕获文件可以同时带 `firm`（本页面 __INITIAL_STATE__ 抽出的
        # 公司数据）。带 firm 时用它补全/覆盖行内 firm，省掉单独一次 firm fetch 请求。
        page_firm = banner.get("firm") if isinstance(banner, dict) else None
        if isinstance(page_firm, dict):
            if page_firm.get("keyno") != keyno:
                raise QccDataError(f"page capture keyNo does not match strict binding for {rid}")
        else:
            page_firm = None
        bound = row.get("firm") if isinstance(row.get("firm"), dict) else page_firm
        if row.get("selected_keyno") != keyno or not isinstance(bound, dict) or bound.get("keyno") != keyno:
            raise QccDataError(f"banner keyNo does not match strict binding for {rid}")
        if page_firm is not None:
            if bound is not page_firm and bound.get("name") != page_firm.get("name"):
                raise QccDataError(f"page capture name differs from the bound firm for {rid}")
            row["firm"] = page_firm
        if isinstance(banner, dict) and "firm" in banner:
            banner = {k: v for k, v in banner.items() if k != "firm"}
            if banner.get("n") is None:
                banner = None
        if banner is not None:
            if not isinstance(banner, dict):
                raise QccDataError("banner must be an object or null")
            if banner.get("keyno") not in (None, keyno):
                raise QccDataError("banner page keyNo differs from the bound firm keyNo")
        row["banner"] = banner
        write_json(store.run_dir / "qcc_results.json", results)
        return {
            "ok": True,
            "rid": rid,
            "keyno": keyno,
            "banner_present": banner is not None,
            "firm_from_page": page_firm is not None,
        }


def banner_pending_command(workdir: Path, run_id: str) -> dict[str, Any]:
    """Read-only resume list: which bound firms still need a banner round-trip.

    2026-12-09 限频事故的续点来源。已 merge 过的行一定有 `banner` 键（哪怕值是 null，
    表示「页面确实没有估值」），所以键是否存在能区分「查过没有估值」与「还没查」。
    """
    store = RunStore(workdir, run_id)
    manifest = store.manifest()
    if manifest["state"] != "selected":
        raise StateError(f"banner resume requires selected state, got {manifest['state']}")
    source = store.run_dir / "qcc_results.json"
    if not source.exists():
        source = store.run_dir / "qcc_state.json"
    results = read_json(source) if source.exists() else []
    if isinstance(results, dict) and isinstance(results.get("results"), list):
        results = results["results"]
    if not isinstance(results, list):
        raise QccDataError("qcc_results.json must contain a result array")
    pending: list[dict[str, Any]] = []
    merged = 0
    not_bound: list[dict[str, Any]] = []
    for row in results:
        if not isinstance(row, dict):
            continue
        rid = row.get("rid")
        keyno = row.get("selected_keyno")
        firm = row.get("firm")
        if "banner" in row:
            merged += 1
            continue
        # 2026-12-10 两请求模式：searchOnly 采集的行还没有 firm，只要有 selected_keyno
        # 就算「已绑定、待页面捕获」；老模式仍要求 firm.keyno 与绑定一致。
        firm_ok = isinstance(firm, dict) and firm.get("keyno") == keyno if firm is not None else row.get("needs_page") is True
        if rid and keyno and firm_ok:
            pending.append({"idx": row.get("idx"), "rid": rid, "name": row.get("name"), "keyno": keyno})
        else:
            not_bound.append({"idx": row.get("idx"), "rid": rid, "reason": row.get("review_reason") or "not_bound"})
    result = {
        "ok": True,
        "run_id": run_id,
        "state": manifest["state"],
        "pending_count": len(pending),
        "merged_count": merged,
        "not_bound_count": len(not_bound),
        "pending": pending,
        "not_bound": not_bound,
        "next": "collect pending banners then merge-banner each" if pending else "normalize",
    }
    write_json(store.run_dir / "banner-pending.json", result)
    return result


def _archive_gate_for(store: RunStore) -> dict[str, Any]:
    """notify 前的归档闸门。只读本地文件，不发任何网络请求。

    判据优先级：
      1. archive_plan.json 存在但没建完 → pending
      2. archive_verification.json 全部 ok 且 01 已删 → done
      3. 没有 plan 时按 payload 里的存续状态兜底判断 → 有注销/吊销即 pending
    """
    state = store.manifest()["state"]
    if state == "archive_done":
        return {"status": "done", "pending": 0, "message": "归档已完成"}
    # 2026-12-23：notify 成功后状态会变为 notified；此后重跑时，只要 01 删除已真实执行过
    # （本地有删除响应），就应判 done，不能回落到 plan 误判 pending。
    if (store.run_dir / "archive_delete_response.json").exists():
        return {"status": "done", "pending": 0, "message": "归档已完成"}
    if state == "archived":
        # 2026-12-23 修复：archived 只代表「03 已建好」，01 尚未删除。
        # 旧实现把它当 done，于是 archive-purge 被跳过、01 残留却在通知里报成功。
        # 判据全部落在本地文件：只有真的产生了删除响应才算闭环。
        if (store.run_dir / "archive_delete_response.json").exists():
            return {"status": "done", "pending": 0, "message": "归档已完成"}
        plan_path = store.run_dir / "archive_plan.json"
        plan = read_json(plan_path) if plan_path.exists() else {}
        if plan.get("deletes"):
            return {
                "status": "pending",
                "pending": len(plan["deletes"]),
                "message": f"03 已建好，但 01 还有{len(plan['deletes'])}家未删除，请执行 archive-purge",
            }
        return {"status": "done", "pending": 0, "message": "归档已完成"}

    plan_path = store.run_dir / "archive_plan.json"
    if plan_path.exists():
        try:
            return archive_gate(read_json(plan_path))
        except Exception:  # 计划文件损坏时按未完成处理，宁可拦下也不放过
            return {"status": "pending", "pending": 0, "message": "归档计划读取失败"}

    # 还没生成计划：直接从 payload 看本批有没有该出池的
    try:
        payload_path = store.run_dir / "payload.json"
        if not payload_path.exists():
            return {"status": "clean", "pending": 0, "message": "无 payload"}
        rids = out_of_pool_rids(read_json(payload_path))
    except Exception:
        return {"status": "clean", "pending": 0, "message": "payload 读取失败"}
    if not rids:
        return {"status": "clean", "pending": 0, "message": "本批无注销/吊销"}
    return {
        "status": "pending",
        "pending": len(rids),
        "message": f"本批查出{len(rids)}家注销/吊销但未生成归档计划",
    }


def notify_command(
    workdir: Path,
    run_id: str,
    *,
    live: bool = False,
    dry_run: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    store = RunStore(workdir, run_id)
    with store.operation():
        manifest = store.manifest()
        gate = {"status": "clean", "pending": 0, "message": ""}
        if manifest["state"] == "no_work":
            selection = manifest.get("selection") or {}
            skipped = selection.get("review_skipped") or 0
            tail = f"另有 {skipped} 家已标待复核，按规则不再重复查询。" if skipped else ""
            message = f"【信号池查数】run={run_id}：实时Base无待查记录，本批未写入。{tail}Base：{BASE_URL}"
        else:
            # 归档（archive-plan/write/purge）会在 verify 之后推进状态，
            # 因此这里认的是「seal.json 仍在」而不是某个单点状态名。
            sealed_states = (
                "verified", "notified", "archiving", "archived",
                "archive_partial", "archive_done",
            )
            if manifest["state"] not in sealed_states or not (store.run_dir / "seal.json").exists():
                raise StateError("success notification requires a sealed full readback")
            # 2026-12-21 闸门：本批查出注销/吊销却没把归档三步跑完，就不许收尾。
            # 历史上 9 个批次 17 家就是在这一步被静默漏掉的（跑到 notify 就结束）。
            gate = _archive_gate_for(store)
            preview = read_json(store.run_dir / "preview.json")
            message = build_summary(
                preview, manifest["selection"], archived=int(manifest.get("archived") or 0)
            )
            if gate["status"] == "pending":
                message += f"　⚠️{gate['message']}（归档未完成）"
        write_json(store.run_dir / "notification_preview.json", {"to": USER_ID, "text": message})
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "message": message,
                "sent": False,
                "archive_gate": gate,
            }
        if not live:
            raise StateError("notify requires --live or --dry-run")
        # 未跑完归档就发成功通知 = 把「查出注销却没出池」这件事藏起来。
        # 这里硬拦，并明确告诉调度方下一步该跑什么。
        if manifest["state"] != "no_work" and gate["status"] == "pending":
            raise StateError(
                f"{gate['message']}；请先执行 archive-plan → archive-write --live → archive-purge --live，"
                "归档闭环后才允许 notify"
            )
        response = invoke(
            store,
            ["im", "+messages-send", "--user-id", USER_ID, "--text", message],
            live=True,
            runner=runner,
            executable=executable,
        )
        write_json(store.run_dir / "notification_response.json", response)
        store.set_state("notified", notified=True)
        return {"ok": True, "sent": True, "to": USER_ID, "message": message}


def alert_command(
    workdir: Path,
    message: str,
    *,
    run_id: Optional[str] = None,
    live: bool = False,
    dry_run: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    executable: Optional[str] = None,
) -> dict[str, Any]:
    text = f"【信号池查数异常】{message}；已停止，未宣称成功。Base：{BASE_URL}"
    store = RunStore(workdir, run_id or "alerts")
    store.run_dir.mkdir(parents=True, exist_ok=True)
    write_json(store.run_dir / f"alert-{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(2)}.json", {"text": text})
    if dry_run:
        return {"ok": True, "dry_run": True, "message": text, "sent": False}
    if not live:
        raise StateError("alert requires --live or --dry-run")
    response = invoke(
        store,
        ["im", "+messages-send", "--user-id", USER_ID, "--text", text],
        live=True,
        runner=runner,
        executable=executable,
    )
    return {"ok": True, "sent": True, "to": USER_ID, "response": response}
