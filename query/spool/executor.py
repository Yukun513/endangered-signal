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
    build_summary,
    canonical_json,
    compare_record,
    make_payload,
    prewrite_conflicts,
    record_from_get,
    records_from_page,
    schema_from_envelope,
    select_batch,
    sha256_json,
    split_payload,
    validate_payload,
    validate_schema,
)
from .lark_cli import NATIVE_RECORDS_PATH, run_lark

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


LIVE_STATES = ("one_verified", "rest_written", "verified", "notified")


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
    # 企查查防风控纪律是每日 ≤20 家；计划任务每 3 天一批，正好一天一批。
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
        selection = select_batch(records)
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
) -> dict[str, dict[str, Any]]:
    current = {}
    for item in batch:
        envelope = invoke(
            store, get_args(item["rid"]), dry_run=dry_run, runner=runner, executable=executable
        )
        current[item["rid"]] = record_from_get(envelope, expected_rid=item["rid"])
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
        first = batch[:1]
        current = _get_current(store, first, dry_run=False, runner=runner, executable=executable)
        conflicts = prewrite_conflicts(first, current, payload, run_id)
        if conflicts:
            raise ConflictError("; ".join(conflicts))
        rid = first[0]["rid"]
        expected = dry1["update_records"][rid]
        # Idempotent crash recovery: if the exact expected values are already there, do not rewrite.
        if not compare_record(expected, current[rid]["fields"]):
            response = {"ok": True, "data": {"skipped": "already_verified"}}
        else:
            response = invoke(
                store,
                update_args(dry1, store, use_file=runner is None),
                live=True,
                runner=runner,
                executable=executable,
            )
            write_json(store.run_dir / "write_one_response.json", response)
            _check_ignored(response)
        readback = invoke(store, get_args(rid), runner=runner, executable=executable)
        actual = record_from_get(readback, expected_rid=rid)
        mismatches = compare_record(expected, actual["fields"])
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
            item = by_rid[rid]
            current = _get_current(store, [item], dry_run=False, runner=runner, executable=executable)
            conflicts = prewrite_conflicts([item], current, payload, run_id)
            if conflicts:
                store.set_state("rest_partial")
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
                _check_ignored(response)
            readback = invoke(store, get_args(rid), runner=runner, executable=executable)
            actual = record_from_get(readback, expected_rid=rid)
            mismatches = compare_record(expected, actual["fields"])
            entry = {"rid": rid, "ok": not mismatches, "mismatches": mismatches, "response": response}
            ledger["records"].append(entry)
            write_json(ledger_path, ledger)
            if mismatches:
                store.set_state("rest_partial")
                raise VerificationError(f"remaining readback failed for {rid}: {mismatches}")
        store.set_state("rest_written", rest_count=len(rest["update_records"]))
        return {"ok": True, "count": len(rest["update_records"]), "ledger": ledger}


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
            from .core import cell_text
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
        if row.get("selected_keyno") != keyno or not isinstance(row.get("firm"), dict) or row["firm"].get("keyno") != keyno:
            raise QccDataError(f"banner keyNo does not match strict binding for {rid}")
        banner = read_json(banner_file)
        if banner is not None:
            if not isinstance(banner, dict):
                raise QccDataError("banner must be an object or null")
            if banner.get("keyno") not in (None, keyno):
                raise QccDataError("banner page keyNo differs from the bound firm keyNo")
        row["banner"] = banner
        write_json(store.run_dir / "qcc_results.json", results)
        return {"ok": True, "rid": rid, "keyno": keyno, "banner_present": banner is not None}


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
        if manifest["state"] == "no_work":
            message = f"【信号池查数】run={run_id}：实时Base无待查记录，本批未写入。Base：{BASE_URL}"
        else:
            if manifest["state"] not in ("verified", "notified") or not (store.run_dir / "seal.json").exists():
                raise StateError("success notification requires a sealed full readback")
            preview = read_json(store.run_dir / "preview.json")
            message = build_summary(preview, manifest["selection"])
        write_json(store.run_dir / "notification_preview.json", {"to": USER_ID, "text": message})
        if dry_run:
            return {"ok": True, "dry_run": True, "message": message, "sent": False}
        if not live:
            raise StateError("notify requires --live or --dry-run")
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
