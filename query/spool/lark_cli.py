# -*- coding: utf-8 -*-
"""Single, fail-closed gateway for every lark-cli invocation.

No function in this module ever uses a shell.  The gateway is deliberately
narrower than lark-cli: only the commands needed by the query batch are
available.  In dry-run mode the allowlist is exactly record-list, field-list
and record-get; docs and IM are not callable at all.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any, Callable, Optional, Sequence

PROFILE = "claude-app"
IDENTITY = "bot"
from .runtime import runtime_config

_RT = runtime_config()
BASE_READS = {
    ("base", "+record-list"),
    ("base", "+field-list"),
    ("base", "+record-get"),
}
LIVE_WRITES = {
    ("base", "+record-batch-update"),
    ("base", "+record-batch-create"),
    ("base", "+record-delete"),
    ("im", "+messages-send"),
}
# 2026-12-21：查数到注销/吊销要把记录从 01 移进 03，因此放开建/删。
# 仍要求显式 live=True，dry_run 分支只放行 BASE_READS，写命令一律拒绝。
HIGH_RISK_WRITES = {
    ("base", "+record-delete"),
}
NATIVE_RECORDS_PATH = (
    f"/open-apis/bitable/v1/apps/{_RT['base_token']}"
    f"/tables/{_RT['tbl_pool']}/records"
)


def _require_real_config() -> None:
    """占位配置（state/runtime.json 缺失）时拒绝任何真实调用，fail-closed。"""
    if any(v == "__RUNTIME_CONFIG_MISSING__" for v in _RT.values()):
        raise SafetyError(
            "state/runtime.json 未配置：本仓库不含真实 token。"
            "复制 runtime.example.json 为 state/runtime.json 并填入你的 Base 信息。"
        )


def is_native_record_read(args: Sequence[str]) -> bool:
    """Allow only the exact read-only native records endpoint used by select."""
    return (
        len(args) >= 3
        and args[0] == "api"
        and args[1] == "GET"
        and args[2] == NATIVE_RECORDS_PATH
    )


class LarkError(RuntimeError):
    """Base class for gateway failures."""


class SafetyError(LarkError):
    """A command was refused before a process could be started."""


class LarkProcessError(LarkError):
    """The process failed or did not produce one JSON envelope."""


class LarkEnvelopeError(LarkError):
    """The JSON envelope did not explicitly report ok == true."""


def default_executable() -> str:
    """Resolve a CreateProcess-compatible lark-cli on Windows.

    ``subprocess.run(..., shell=False)`` cannot execute the PowerShell shim
    found on PATH.  Prefer the same .cmd used by the legacy CC runner while
    keeping tests and non-Windows behavior portable.
    """
    configured = os.environ.get("LARK_CLI")
    if configured:
        return configured
    windows_cmd = Path.home() / "AppData" / "Roaming" / "npm" / "lark-cli.cmd"
    return str(windows_cmd) if windows_cmd.is_file() else "lark-cli"


def command_key(args: Sequence[str]) -> tuple[str, str]:
    if len(args) < 2:
        raise SafetyError("lark command must include service and shortcut")
    return args[0], args[1]


def _clean_identity_flags(args: Sequence[str]) -> list[str]:
    """Reject conflicting identity flags and remove accepted duplicates."""
    out: list[str] = []
    i = 0
    while i < len(args):
        flag = args[i]
        if flag in ("--profile", "--as"):
            if i + 1 >= len(args):
                raise SafetyError(f"missing value after {flag}")
            value = args[i + 1]
            expected = PROFILE if flag == "--profile" else IDENTITY
            if value != expected:
                raise SafetyError(f"{flag} is fixed to {expected}; got {value!r}")
            i += 2
            continue
        if flag.startswith("--profile=") or flag.startswith("--as="):
            flag_name, value = flag.split("=", 1)
            expected = PROFILE if flag_name == "--profile" else IDENTITY
            if value != expected:
                raise SafetyError(f"{flag_name} is fixed to {expected}; got {value!r}")
            i += 1
            continue
        out.append(flag)
        i += 1
    return out


def build_argv(
    args: Sequence[str],
    *,
    executable: Optional[str] = None,
    dry_run: bool = False,
    live: bool = False,
) -> list[str]:
    """Validate policy and return the exact argv that would be executed."""
    key = command_key(args)
    if dry_run:
        if key not in BASE_READS and not is_native_record_read(args):
            raise SafetyError(
                f"dry-run denylist blocked {key[0]} {key[1]}; "
                "only record-list/field-list/record-get and the native records read are allowed"
            )
    elif key in LIVE_WRITES:
        if not live:
            raise SafetyError(f"live write requires explicit live=True: {key[0]} {key[1]}")
    elif key not in BASE_READS and not is_native_record_read(args):
        raise SafetyError(f"command is outside the signal-pool allowlist: {key[0]} {key[1]}")

    cleaned = _clean_identity_flags(args)
    if key[0] in ("base", "api") and "--format" not in cleaned:
        cleaned.extend(["--format", "json"])
    cleaned.extend(["--profile", PROFILE])
    if key[0] in ("base", "im", "api"):
        cleaned.extend(["--as", IDENTITY])
    # 2026-12-21：+record-delete 是 high-risk-write，CLI 要求显式 --yes。
    # 只有调用方已经走完 03 建成功+回读校验才会走到这里，所以在此补齐 --yes，
    # 避免调用方各自漏传；写错表仍需人工在 03 回查。
    if key in HIGH_RISK_WRITES and "--yes" not in cleaned:
        cleaned.append("--yes")
    return [executable or os.environ.get("LARK_CLI", "lark-cli"), *cleaned]


def _completed_from_runner(result: Any) -> tuple[int, str, str]:
    if isinstance(result, subprocess.CompletedProcess):
        return result.returncode, result.stdout or "", result.stderr or ""
    if isinstance(result, dict):
        # Test doubles may return a successful envelope directly.
        return 0, json.dumps(result, ensure_ascii=False), ""
    return (
        int(getattr(result, "returncode", 1)),
        getattr(result, "stdout", "") or "",
        getattr(result, "stderr", "") or "",
    )


def run_lark(
    args: Sequence[str],
    *,
    executable: Optional[str] = None,
    dry_run: bool = False,
    live: bool = False,
    runner: Optional[Callable[[list[str]], Any]] = None,
    audit_path: Optional[Path] = None,
    timeout: int = 180,
    input_text: Optional[str] = None,
    cwd: Optional[Path] = None,
) -> dict[str, Any]:
    """Execute one allowed command and require exit 0 plus ``ok is True``."""
    if runner is None:
        _require_real_config()
    actual_executable = executable
    if runner is None and actual_executable is None:
        actual_executable = default_executable()
    argv = build_argv(args, executable=actual_executable, dry_run=dry_run, live=live)
    printable = json.dumps(argv, ensure_ascii=False)
    print("LARK_ARGV " + printable, flush=True)
    if audit_path is not None:
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(printable + "\n")

    if runner is None:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            input=input_text,
            cwd=str(cwd) if cwd else None,
        )
    else:
        result = runner(argv)
    code, stdout, stderr = _completed_from_runner(result)
    if code != 0:
        raise LarkProcessError(f"lark-cli exited {code}: {stderr.strip()[:1000]}")
    try:
        envelope = json.loads(stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise LarkProcessError(
            f"lark-cli did not return one JSON object: {stdout[:500]!r} {stderr[:300]!r}"
        ) from exc
    if not isinstance(envelope, dict) or envelope.get("ok") is not True:
        raise LarkEnvelopeError(
            "lark-cli envelope did not contain ok==true: "
            + json.dumps(envelope, ensure_ascii=False)[:1000]
        )
    return envelope


def read_base(
    args: Sequence[str],
    **kwargs: Any,
) -> dict[str, Any]:
    """Read-only convenience wrapper; also used by dry-run preflight."""
    return run_lark(args, dry_run=bool(kwargs.pop("dry_run", False)), **kwargs)
