# -*- coding: utf-8 -*-
"""Command-line surface.  No command performs browser collection implicitly."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Optional

from .core import (
    ConflictError,
    PayloadError,
    QccDataError,
    SchemaError,
    SelectionError,
    SpoolError,
    VerificationError,
)
from .executor import (
    StateError,
    alert_command,
    archive_plan_command,
    archive_purge_command,
    archive_write_command,
    banner_pending_command,
    dry_run_command,
    merge_banner_command,
    normalize_command,
    notify_command,
    resume_command,
    select_command,
    verify_command,
    write_one_command,
    write_rest_command,
)
from .lark_cli import LarkEnvelopeError, LarkProcessError, SafetyError

DEFAULT_WORKDIR = Path(r"D:\qcc-work\signal-automation\query")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="signal_pool",
        description="Deterministic signal-pool Base/QCC batch executor (20-record hard cap)",
    )
    p.add_argument("--workdir", type=Path, default=DEFAULT_WORKDIR, help="artifact root; runs/ is created below it")
    sub = p.add_subparsers(dest="command", required=True)

    def run_id_arg(sp: argparse.ArgumentParser, required: bool = True) -> None:
        sp.add_argument("--run-id", required=required)

    sp = sub.add_parser("select", help="read live Base with full pagination and select review+fresh <=20")
    run_id_arg(sp, required=False)
    sp.add_argument("--date", dest="date_iso", help="YYYY-MM-DD; default Asia/Shanghai today")
    sp.add_argument("--fields-file", type=Path, help="offline field-list envelope; requires --records-file")
    sp.add_argument("--records-file", type=Path, help="offline record-list envelope or page array")
    sp.add_argument(
        "--allow-second-batch",
        action="store_true",
        help="允许在当天已有写回批次时再开一批（默认拒绝，守每日 ≤20 家风控）",
    )

    sp = sub.add_parser("merge-banner", help="attach one saved DOM banner by strict rid+keyNo binding")
    run_id_arg(sp)
    sp.add_argument("--rid", required=True)
    sp.add_argument("--keyno", required=True)
    sp.add_argument("--banner-file", type=Path, required=True)

    sp = sub.add_parser("banner-pending", help="read-only list of bound firms still needing a banner")
    run_id_arg(sp)

    sp = sub.add_parser("normalize", help="build one source payload/preview/hash from saved QCC results")
    run_id_arg(sp)
    sp.add_argument("--qcc-results", type=Path, required=True)

    sp = sub.add_parser("dry-run", help="write dry1/dry_rest and run read-only schema/concurrency preflight")
    run_id_arg(sp)

    sp = sub.add_parser("write-one", help="write dry1 with batch-update and immediately verify every field")
    run_id_arg(sp)
    sp.add_argument("--live", action="store_true")

    sp = sub.add_parser("write-rest", help="serially write at most 19 remaining rids with per-rid readback")
    run_id_arg(sp)
    sp.add_argument("--live", action="store_true")

    sp = sub.add_parser("verify", help="record-get every rid and seal only when every expected field matches")
    run_id_arg(sp)

    sp = sub.add_parser("resume", help="read-only recovery decision from per-rid live readback")
    run_id_arg(sp)

    sp = sub.add_parser(
        "archive-plan",
        help="read-only: plan which 注销/吊销 rows move out of 01 into 03 (已出池)",
    )
    run_id_arg(sp)

    sp = sub.add_parser("archive-write", help="create the planned rows in 03 and read every field back")
    run_id_arg(sp)
    sp.add_argument("--live", action="store_true")

    sp = sub.add_parser("archive-purge", help="delete the archived rows from 01 only after 03 readback passed")
    run_id_arg(sp)
    sp.add_argument("--live", action="store_true")

    sp = sub.add_parser("notify", help="private success summary to the fixed user only; never a group")
    run_id_arg(sp)
    mode = sp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--dry-run", action="store_true")

    sp = sub.add_parser("alert", help="private failure alert to the fixed user; usable before a run exists")
    sp.add_argument("--run-id", required=False)
    sp.add_argument("--message", required=True)
    mode = sp.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    return p


def emit(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv: Optional[list[str]] = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "select":
            result = select_command(
                args.workdir,
                run_id=args.run_id,
                date_iso=args.date_iso,
                fields_file=args.fields_file,
                records_file=args.records_file,
                allow_second_batch=args.allow_second_batch,
            )
        elif args.command == "merge-banner":
            result = merge_banner_command(
                args.workdir,
                args.run_id,
                rid=args.rid,
                keyno=args.keyno,
                banner_file=args.banner_file,
            )
        elif args.command == "banner-pending":
            result = banner_pending_command(args.workdir, args.run_id)
        elif args.command == "normalize":
            result = normalize_command(args.workdir, args.run_id, args.qcc_results)
        elif args.command == "dry-run":
            result = dry_run_command(args.workdir, args.run_id)
        elif args.command == "write-one":
            result = write_one_command(args.workdir, args.run_id, live=args.live)
        elif args.command == "write-rest":
            result = write_rest_command(args.workdir, args.run_id, live=args.live)
        elif args.command == "verify":
            result = verify_command(args.workdir, args.run_id)
        elif args.command == "resume":
            result = resume_command(args.workdir, args.run_id)
        elif args.command == "archive-plan":
            result = archive_plan_command(args.workdir, args.run_id)
        elif args.command == "archive-write":
            result = archive_write_command(args.workdir, args.run_id, live=args.live)
        elif args.command == "archive-purge":
            result = archive_purge_command(args.workdir, args.run_id, live=args.live)
        elif args.command == "notify":
            result = notify_command(args.workdir, args.run_id, live=args.live, dry_run=args.dry_run)
        elif args.command == "alert":
            result = alert_command(
                args.workdir,
                args.message,
                run_id=args.run_id,
                live=args.live,
                dry_run=args.dry_run,
            )
        else:  # argparse makes this unreachable
            raise StateError(f"unknown command {args.command}")
        emit(result)
        return 0
    except Exception as exc:  # fail closed with a nonzero and preserve the real error
        if isinstance(exc, SafetyError):
            code = 10
        elif isinstance(exc, LarkProcessError):
            code = 11
        elif isinstance(exc, LarkEnvelopeError):
            code = 12
        elif isinstance(exc, SchemaError):
            code = 13
        elif isinstance(exc, SelectionError):
            code = 14
        elif isinstance(exc, StateError):
            code = 15
        elif isinstance(exc, ConflictError):
            code = 16
        elif isinstance(exc, VerificationError):
            code = 17
        elif isinstance(exc, QccDataError):
            code = 18
        elif isinstance(exc, PayloadError):
            code = 19
        elif isinstance(exc, SpoolError):
            code = exc.code
        else:
            code = 70
        print(
            json.dumps(
                {"ok": False, "exit_code": code, "error_type": type(exc).__name__, "error": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return code
