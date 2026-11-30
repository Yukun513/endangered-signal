# -*- coding: utf-8 -*-
"""Pure, deterministic data rules for signal-pool query batches.

This module performs no I/O and starts no processes.  It is intentionally
usable with the copied historical fixtures in fully offline unit tests.
"""
from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
from typing import Any, Iterable, Optional

BASE_TOKEN = "NtirbnCCTamOyusWDUJcfR3cnVc"
TABLE_ID = "tblKTZrkVd89qgd6"
USER_ID = "ou_7ab581ba002c795220978c2b5e37f5c1"
BASE_URL = f"https://vzyjg03bu3.feishu.cn/base/{BASE_TOKEN}?table={TABLE_ID}"
BATCH_LIMIT = 20
DONE_RE = re.compile(r"(?<!\d)\d{2}-\d{2}查核\((?:本地CC|DSH)\)")
RUN_RE = re.compile(r"\[run:([A-Za-z0-9_.-]+)\]")

T1 = "T1(≥10亿)x2.0"
T2 = "T2(3~10亿)x1.6"
T3 = "T3(1~3亿)x1.3"
T4 = "T4(0.3~1亿)x1.0"
T5 = "T5(<0.3亿)x0.5"
PENDING = "待评x1.0"
TIER_OPTIONS = (T1, T2, T3, T4, T5, PENDING)
WRITE_TYPES = {
    "财产线索数": "number",
    "预估价值(亿)": "number",
    "价值档": "select",
    "查核日期": "text",
    "司法标签": "text",
    "跟进记录": "text",
    "存续状态": "select",
}
WRITE_WHITELIST = frozenset(WRITE_TYPES)
FORBIDDEN_FIELDS = frozenset({"债务人", "综合分", "record_id", "rid"})
SNAPSHOT_HINT = {"review_indices": [203, 241], "fresh_start_index": 257}


class SpoolError(RuntimeError):
    code = 1


class SchemaError(SpoolError):
    code = 13


class SelectionError(SpoolError):
    code = 14


class QccDataError(SpoolError):
    code = 18


class PayloadError(SpoolError):
    code = 19


class ConflictError(SpoolError):
    code = 16


class VerificationError(SpoolError):
    code = 17


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def cell_text(value: Any) -> str:
    """Flatten CLI text/select shapes without turning missing into zero."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, dict):
        for key in ("text", "name", "title", "value"):
            if key in value:
                return cell_text(value[key])
        return ""
    if isinstance(value, list):
        return "".join(cell_text(part) for part in value)
    return str(value)


def cell_scalar(value: Any) -> Any:
    if isinstance(value, list):
        if not value:
            return None
        if len(value) == 1:
            return cell_scalar(value[0])
        return value
    return value


def envelope_data(envelope: dict[str, Any]) -> dict[str, Any]:
    data = envelope.get("data", envelope)
    if not isinstance(data, dict):
        raise SchemaError("lark response data must be an object")
    return data


def schema_from_envelope(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    data = envelope_data(envelope)
    fields = data.get("fields")
    if not isinstance(fields, list) or not fields or not all(isinstance(f, dict) for f in fields):
        raise SchemaError("field-list did not return data.fields objects")
    return fields


def validate_schema(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_name = {f.get("name"): f for f in fields}
    for name, expected_type in WRITE_TYPES.items():
        field = by_name.get(name)
        if field is None:
            raise SchemaError(f"required named field is missing: {name}")
        if field.get("type") != expected_type:
            raise SchemaError(
                f"field {name} type drift: expected {expected_type}, got {field.get('type')}"
            )
    options = {
        opt.get("name")
        for opt in (by_name["价值档"].get("options") or [])
        if isinstance(opt, dict)
    }
    missing = set(TIER_OPTIONS) - options
    if missing:
        raise SchemaError("价值档 options drift; missing: " + ", ".join(sorted(missing)))
    status_options = {
        opt.get("name")
        for opt in (by_name["存续状态"].get("options") or [])
        if isinstance(opt, dict)
    }
    if not {"存续", "注销", "吊销"}.issubset(status_options):
        raise SchemaError("存续状态 options drift; 存续/注销/吊销 are required")
    return by_name


def _row_id(data: dict[str, Any], index: int, row: Any) -> Optional[str]:
    if isinstance(row, dict):
        rid = row.get("record_id") or row.get("recordId") or row.get("id")
        return str(rid) if rid else None
    for key in ("record_ids", "recordIds", "row_ids", "record_id_list"):
        ids = data.get(key)
        if isinstance(ids, list) and index < len(ids) and ids[index]:
            return str(ids[index])
    return None


def records_from_page(envelope: dict[str, Any], *, require_ids: bool = True) -> list[dict[str, Any]]:
    """Accept current record objects and legacy row arrays, never invent rids."""
    data = envelope_data(envelope)
    rows = data.get("records") or data.get("items") or data.get("data")
    if not isinstance(rows, list):
        raise SchemaError("record-list response has no records/items/data array")
    field_defs = data.get("fields") or []
    field_names = [f.get("name") if isinstance(f, dict) else str(f) for f in field_defs]
    out: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        rid = _row_id(data, index, row)
        if isinstance(row, dict) and isinstance(row.get("fields"), dict):
            fields = row["fields"]
        elif isinstance(row, dict) and isinstance(row.get("record"), dict):
            nested = row["record"]
            rid = rid or nested.get("record_id")
            fields = nested.get("fields") or {}
        elif isinstance(row, list) and field_names:
            if len(row) != len(field_names):
                raise SchemaError(f"row {index} length does not match named fields")
            fields = dict(zip(field_names, row))
        else:
            raise SchemaError(f"unsupported record shape at row {index}")
        if require_ids and not rid:
            raise SchemaError(
                f"record-list row {index} has no record_id; stop instead of guessing from old rid/idx"
            )
        out.append({"rid": rid, "idx": index + 1, "fields": fields})
    return out


def record_from_get(envelope: dict[str, Any], *, expected_rid: Optional[str] = None) -> dict[str, Any]:
    data = envelope_data(envelope)
    if isinstance(data.get("data"), list) and isinstance(data.get("record_id_list"), list):
        # Current CLI: record-get returns record_id_list + named fields + rows.
        rows = records_from_page(envelope)
        if expected_rid:
            matches = [row for row in rows if row["rid"] == expected_rid]
            if len(matches) != 1:
                raise VerificationError(
                    f"record-get rid mismatch: expected {expected_rid}, got {[row['rid'] for row in rows]}"
                )
            return matches[0]
        if len(rows) == 1:
            return rows[0]
        raise VerificationError(f"record-get returned {len(rows)} rows without an expected rid")
    record = data.get("record")
    if record is None and isinstance(data.get("data"), dict):
        record = data["data"].get("record") or data["data"]
    if record is None and ("record_id" in data or "fields" in data):
        record = data
    if not isinstance(record, dict) or not isinstance(record.get("fields"), dict):
        raise SchemaError("record-get response has no record.fields object")
    rid = record.get("record_id") or record.get("recordId") or record.get("id")
    if expected_rid and rid != expected_rid:
        raise VerificationError(f"record-get rid mismatch: expected {expected_rid}, got {rid}")
    return {"rid": rid, "fields": record["fields"]}


def normalize_record(record: dict[str, Any], idx: int) -> dict[str, Any]:
    fields = record.get("fields") or {}
    name = cell_text(fields.get("债务人")).strip()
    note = cell_text(fields.get("跟进记录"))
    return {
        "rid": record.get("rid"),
        "idx": idx,
        "name": name,
        "existing_followup": note,
        "is_done": bool(DONE_RE.search(note)),
        "is_review": "待复核" in note or "页面未渲染" in note,
    }


def select_batch(records: list[dict[str, Any]], *, limit: int = BATCH_LIMIT) -> dict[str, Any]:
    if limit != BATCH_LIMIT:
        raise SelectionError(f"batch limit is hard-fixed to {BATCH_LIMIT}")
    normalized = [normalize_record(record, i + 1) for i, record in enumerate(records)]
    rids = [r["rid"] for r in normalized]
    if len(rids) != len(set(rids)):
        raise SelectionError("duplicate record_id in full Base snapshot")
    pending = [r for r in normalized if not r["is_done"]]
    for record in pending:
        if not record["name"]:
            raise SelectionError(f"pending record {record['rid']} has empty 债务人")
    reviews = [r for r in pending if r["is_review"]]
    fresh = [r for r in pending if not r["is_review"]]
    selected = (reviews + fresh)[:limit]
    return {
        "total_records": len(normalized),
        "completed_records": sum(r["is_done"] for r in normalized),
        "pending_records": len(pending),
        "review_candidates": len(reviews),
        "fresh_candidates": len(fresh),
        "selected_review": sum(r["is_review"] for r in selected),
        "selected_fresh": sum(not r["is_review"] for r in selected),
        "snapshot_hint_not_used_as_queue": SNAPSHOT_HINT,
        "records": selected,
    }


def parse_count(value: Any) -> tuple[Optional[int], bool]:
    """Return (lower_bound, has_plus); missing/abnormal is (None, False)."""
    value = cell_scalar(value)
    if value is None or isinstance(value, bool) or isinstance(value, (dict, list)):
        return None, False
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        return None, False
    if isinstance(value, (int, float)):
        number = int(value)
        return (number, False) if number >= 0 else (None, False)
    text = str(value).strip().replace(",", "")
    match = re.fullmatch(r"(\d+)(\+)?", text)
    if not match:
        return None, False
    return int(match.group(1)), bool(match.group(2))


def legacy_count(value: Any) -> tuple[Optional[int], bool]:
    # qcc_fetch grabAll arrays are reliable only for a single numeric entry.
    if isinstance(value, list):
        if len(value) != 1:
            return None, False
        value = value[0]
    return parse_count(value)


def sum_clues(first: Any, second: Any) -> tuple[Optional[int], str, bool]:
    a, plus_a = parse_count(first)
    b, plus_b = parse_count(second)
    if a is None or b is None:
        return None, "缺失", False
    total = a + b
    plus = plus_a or plus_b
    return total, f"{total}{'+' if plus else ''}", plus


def parse_estimate(raw: Any) -> dict[str, Any]:
    """万 divides by 10000; 亿 keeps its numeric value; plus-value is capped."""
    if raw is None or not str(raw).strip():
        return {"value": None, "display": "无估值显示", "capped": False, "missing": True}
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        raw = f"{raw}亿"
    text = str(raw).strip()
    match = re.search(r"(\d+(?:\.\d+)?)\s*(\+)?\s*(万|亿)", text)
    if not match:
        return {"value": None, "display": text, "capped": False, "missing": True}
    number_text, plus, unit = match.groups()
    try:
        number = Decimal(number_text)
    except InvalidOperation:
        return {"value": None, "display": text, "capped": False, "missing": True}
    capped = bool(plus)  # includes the observed 9999+亿 ceiling and equivalent forms
    if capped:
        value = None
    elif unit == "万":
        value = float(number / Decimal(10000))
    else:
        value = float(number)
    display = f"{number_text}{plus or ''}{unit}"
    if capped:
        display += "(页面封顶口径)"
    return {"value": value, "display": display, "capped": capped, "missing": False}


def value_tier(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return PENDING
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return PENDING
    if not number.is_finite() or number < 0:
        return PENDING
    if number >= 10:
        return T1
    if number >= 3:
        return T2
    if number >= 1:
        return T3
    if number >= Decimal("0.3"):
        return T4
    return T5


def risk_count(risk: dict[str, Any], short: str, legacy_names: Iterable[str]) -> Optional[int]:
    if short in risk:
        value, _ = legacy_count(risk.get(short))
        return value
    for name in legacy_names:
        if name in risk:
            value, _ = legacy_count(risk.get(name))
            return value
    return None


def risk_display(value: Optional[int]) -> str:
    return "缺失" if value is None else str(value)


def normalize_status(value: Any, options: set[str]) -> Optional[str]:
    text = cell_text(value).strip()
    if text in options:
        return text
    for prefix in ("注销", "吊销", "存续", "在业", "迁出"):
        if text.startswith(prefix) and prefix in options:
            return prefix
    return None


def format_partners(partners: Any) -> tuple[Optional[str], bool]:
    if partners is None:
        return None, True
    if not isinstance(partners, list):
        return None, True
    lines = []
    for partner in partners[:5]:
        if not isinstance(partner, (list, tuple)) or not partner:
            return None, True
        name = cell_text(partner[0]).strip()
        percent = cell_text(partner[1]).strip() if len(partner) > 1 else "比例缺失"
        tags = cell_text(partner[2]).strip() if len(partner) > 2 else ""
        lines.append(f"{name}{'(' + tags + ')' if tags else ''}{percent}")
    return "；".join(lines) if lines else "无", False


def append_followup(old: str, entry: str, run_id: str) -> str:
    marker = f"[run:{run_id}]"
    existing = [line for line in old.splitlines() if marker in line]
    if existing:
        if entry in old:
            return old
        raise ConflictError(f"same run {run_id} has a different appended follow-up")
    return (old.rstrip() + "\n" if old.strip() else "") + entry


def _review_only_fields(mmdd: str) -> dict[str, Any]:
    # Do not erase previously known clues/value/status on an unresolved identity.
    return {"查核日期": mmdd}


def normalize_entry(
    item: dict[str, Any],
    result: dict[str, Any],
    *,
    run_id: str,
    mmdd: str,
    status_options: set[str],
) -> dict[str, Any]:
    if result.get("fatal") or result.get("__batch3Fatal"):
        raise QccDataError(str(result.get("fatal") or result.get("__batch3Fatal")))
    name = item["name"]
    old_note = item.get("existing_followup") or ""
    reasons: list[str] = []
    fields: dict[str, Any] = {}
    meta: dict[str, Any] = {
        "rid": item["rid"],
        "idx": item["idx"],
        "name": name,
        "completed": False,
        "review": True,
    }

    firm = result.get("firm")
    legacy = False
    if firm is None and "risk" in result and ("clues" in result or "clueSelf" in result):
        firm = result
        legacy = True
    if firm is None:
        reason = result.get("review_reason") or result.get("err")
        if result.get("ambiguous"):
            reason = reason or "multiple_candidates"
        mapping = result.get("name_mapping") or {}
        if reason == "renamed" or mapping:
            new_name = mapping.get("new_name") or (result.get("cands") or [{}])[0].get("name", "未知")
            text = f"更名待人工复核：{name} → {new_name}；原名是曾用名，不自动绑定第一条候选"
            meta["name_mapping"] = {"old_name": name, "new_name": new_name, "status": "pending_human"}
        elif reason in ("multiple_candidates", "ambiguous"):
            text = "多候选且无唯一企业全名+keyNo精确绑定，待人工复核"
        elif reason in ("no_result", "noresult"):
            text = "企查查搜索无结果，待人工复核"
        elif reason:
            text = f"主体未精确绑定（{reason}），待人工复核"
        else:
            text = "无企业全名+keyNo精确绑定，待人工复核"
        fields = _review_only_fields(mmdd)
        entry = f"{mmdd}复核(DSH)：{text}。 [run:{run_id}]"
        fields["跟进记录"] = append_followup(old_note, entry, run_id)
        meta.update({"review_reason": reason or "identity_unresolved", "candidates": result.get("cands")})
        return {"fields": fields, "meta": meta}

    if not isinstance(firm, dict):
        raise QccDataError(f"{name}: firm must be an object")
    firm_name = cell_text(firm.get("name")).strip()
    if firm_name != name:
        mapping = result.get("name_mapping") or {}
        new_name = firm_name or mapping.get("new_name") or "未知"
        fields = _review_only_fields(mmdd)
        entry = (
            f"{mmdd}复核(DSH)：更名/主体不一致待人工复核：{name} → {new_name}；"
            f"原名是曾用名，不自动绑定。 [run:{run_id}]"
        )
        fields["跟进记录"] = append_followup(old_note, entry, run_id)
        meta["name_mapping"] = {"old_name": name, "new_name": new_name, "status": "pending_human"}
        meta["review_reason"] = "renamed"
        return {"fields": fields, "meta": meta}
    if not legacy:
        selected_keyno = result.get("selected_keyno") or firm.get("keyno")
        if not selected_keyno or firm.get("keyno") != selected_keyno:
            raise QccDataError(f"{name}: missing strict keyNo binding")

    # New path: self + related. Legacy path: clues[0] only, as specified.
    if legacy or "clues" in firm:
        clues = firm.get("clues")
        if isinstance(clues, list) and clues:
            clue_value, clue_plus = parse_count(clues[0])
            clue_display = f"{clue_value}{'+' if clue_plus else ''}" if clue_value is not None else "缺失"
            estimate_raw = clues[1] if len(clues) > 1 else None
        else:
            clue_value, clue_display, clue_plus = None, "缺失", False
            estimate_raw = None
    else:
        clue_value, clue_display, clue_plus = sum_clues(
            firm.get("clueSelf", firm.get("PropertyClueCount")),
            firm.get("clueRelated", firm.get("RelatedCount", firm.get("PropertyClueRelatedCount"))),
        )
        banner = result.get("banner", firm.get("banner"))
        if isinstance(banner, dict):
            estimate_raw = banner.get("val")
        else:
            estimate_raw = None
    estimate = parse_estimate(estimate_raw)
    tier = value_tier(estimate["value"])

    risk = firm.get("risk") if isinstance(firm.get("risk"), dict) else {}
    zx = risk_count(risk, "zx", ("执", "被执行人"))
    zhong = risk_count(risk, "zhong", ("终", "终本案件"))
    shi = risk_count(risk, "shi", ("失", "失信", "失信被执行人"))
    xian = risk_count(risk, "xian", ("限", "限制高消费"))
    po = risk_count(risk, "po", ("破", "强制清算与破产案件"))
    judicial = (
        f"执x{risk_display(zx)}；终x{risk_display(zhong)}；"
        f"失x{risk_display(shi)}；限x{risk_display(xian)}"
    )

    if clue_value is None:
        reasons.append("财产线索缺失/页面未渲染")
    if estimate["missing"]:
        reasons.append("估值横幅未渲染或无有效估值")
    if any(v is None for v in (zx, zhong, shi, xian)):
        reasons.append("司法执/终/失/限存在缺失，未按0处理")
    partners_text, partners_missing = format_partners(
        firm.get("partners") if not legacy else firm.get("shareholders")
    )
    if partners_missing:
        reasons.append("股东模块未渲染")

    status = normalize_status(firm.get("status"), status_options)
    if firm.get("status") is not None and status is None:
        reasons.append("存续状态不是field-list中的有效选项")
    score = cell_text(firm.get("score")).strip() or "缺失"
    fields.update(
        {
            "财产线索数": clue_value,
            "预估价值(亿)": estimate["value"],
            "价值档": tier,
            "查核日期": mmdd,
            "司法标签": judicial,
        }
    )
    if status is not None:
        fields["存续状态"] = status

    completed = not reasons
    prefix = f"{mmdd}查核(DSH)" if completed else f"{mmdd}复核(DSH)"
    segments = [
        f"四标签执{risk_display(zx)}/终{risk_display(zhong)}/失{risk_display(shi)}/限{risk_display(xian)}",
        judicial,
        f"线索{clue_display}条/预估{estimate['display']}",
        f"价值档{tier}",
        f"企查分{score}",
    ]
    if po is not None:
        segments.append(f"破产申请{po}")
    if partners_text is not None:
        segments.append("股东：" + partners_text)
    if estimate["capped"]:
        segments.append("封顶估值不作为有效数值，价值档待评")
    if status in ("注销", "吊销"):
        segments.append(f"⚠{status}。窗口关闭停止深查")
    if reasons:
        segments.append("；".join(reasons) + "，待复核")
    entry = f"{prefix}：" + "；".join(segments) + f"。 [run:{run_id}]"
    fields["跟进记录"] = append_followup(old_note, entry, run_id)
    meta.update(
        {
            "completed": completed,
            "review": not completed,
            "review_reason": "；".join(reasons) if reasons else None,
            "clue_lower_bound": clue_value,
            "clue_display": clue_display,
            "estimate": estimate,
            "tier": tier,
            "risk": {"zx": zx, "zhong": zhong, "shi": shi, "xian": xian, "po": po},
            "status": status,
            "keyno": firm.get("keyno"),
        }
    )
    return {"fields": fields, "meta": meta}


def make_payload(
    batch: list[dict[str, Any]],
    results: Any,
    *,
    run_id: str,
    mmdd: str,
    schema_fields: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    by_name = validate_schema(schema_fields)
    if len(batch) > BATCH_LIMIT:
        raise PayloadError("payload exceeds the hard 20-record batch limit")
    if isinstance(results, dict) and isinstance(results.get("results"), list):
        results = results["results"]
    if isinstance(results, dict) and "name" in results and len(batch) == 1:
        results = [results]
    if not isinstance(results, list):
        raise QccDataError("QCC results must be an array or {results: [...]} object")
    if any(isinstance(r, dict) and (r.get("fatal") or r.get("__batch3Fatal")) for r in results):
        raise QccDataError("QCC batch reported fatal state drift/access failure; refusing all writes")
    if len(results) != len(batch):
        raise QccDataError(f"result count {len(results)} != batch count {len(batch)}; no partial silent success")

    used: set[int] = set()
    update_records: dict[str, Any] = {}
    preview_rows = []
    status_options = {
        opt.get("name") for opt in (by_name["存续状态"].get("options") or []) if isinstance(opt, dict)
    }
    for item in batch:
        candidates = [
            (i, r)
            for i, r in enumerate(results)
            if i not in used
            and isinstance(r, dict)
            and ((item["rid"] and r.get("rid") == item["rid"]) or (not r.get("rid") and r.get("name") == item["name"]))
        ]
        if len(candidates) != 1:
            raise QccDataError(f"{item['name']}: expected exactly one matching QCC result")
        index, result = candidates[0]
        used.add(index)
        normalized = normalize_entry(
            item,
            result,
            run_id=run_id,
            mmdd=mmdd,
            status_options=status_options,
        )
        fields = normalized["fields"]
        unknown = set(fields) - WRITE_WHITELIST
        forbidden = set(fields) & FORBIDDEN_FIELDS
        if unknown or forbidden:
            raise PayloadError(f"non-whitelisted write fields for {item['rid']}: {unknown | forbidden}")
        update_records[item["rid"]] = fields
        preview_rows.append(normalized["meta"] | {"fields": copy.deepcopy(fields)})
    payload = {"update_records": update_records}
    preview = {
        "schema_version": 1,
        "run_id": run_id,
        "run_date_mmdd": mmdd,
        "batch_count": len(batch),
        "completed_count": sum(row["completed"] for row in preview_rows),
        "review_count": sum(row["review"] for row in preview_rows),
        "payload_sha256": sha256_json(payload),
        "rows": preview_rows,
    }
    validate_payload(payload)
    return payload, preview


def validate_payload(payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict) or set(payload) != {"update_records"}:
        raise PayloadError("write body must be exactly {update_records: {...}}")
    records = payload["update_records"]
    if not isinstance(records, dict) or len(records) > BATCH_LIMIT:
        raise PayloadError("update_records must be an object containing at most 20 rids")
    for rid, fields in records.items():
        if not isinstance(rid, str) or not rid.startswith("rec"):
            raise PayloadError(f"invalid record_id: {rid!r}")
        if not isinstance(fields, dict) or not fields:
            raise PayloadError(f"empty fields for {rid}")
        if set(fields) - WRITE_WHITELIST or set(fields) & FORBIDDEN_FIELDS:
            raise PayloadError(f"field whitelist violation for {rid}: {list(fields)}")


def split_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    validate_payload(payload)
    items = list(payload["update_records"].items())
    first = {"update_records": dict(items[:1])}
    rest = {"update_records": dict(items[1:])}
    merged = {"update_records": first["update_records"] | rest["update_records"]}
    if sha256_json(merged) != sha256_json(payload):
        raise PayloadError("dry1/dry_rest do not reconstruct the source payload")
    return first, rest


def value_equal(expected: Any, actual: Any) -> bool:
    actual = cell_scalar(actual)
    if expected is None:
        return actual is None or actual == "" or actual == []
    if actual is None:
        return False
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return Decimal(str(expected)) == Decimal(str(actual))
        except (InvalidOperation, ValueError):
            return False
    return cell_text(expected) == cell_text(actual)


def compare_record(expected_fields: dict[str, Any], actual_fields: dict[str, Any]) -> list[str]:
    mismatches = []
    for name, expected in expected_fields.items():
        if name not in actual_fields:
            if expected is not None:
                mismatches.append(f"{name}: missing, expected {expected!r}")
            continue
        actual = actual_fields[name]
        if not value_equal(expected, actual):
            mismatches.append(f"{name}: expected {expected!r}, got {actual!r}")
    return mismatches


def prewrite_conflicts(
    batch: list[dict[str, Any]],
    current: dict[str, dict[str, Any]],
    payload: dict[str, Any],
    run_id: str,
) -> list[str]:
    """Optimistic concurrency check for append-only notes and stable identity."""
    conflicts = []
    marker = f"[run:{run_id}]"
    for item in batch:
        rid = item["rid"]
        record = current.get(rid)
        if record is None:
            conflicts.append(f"{rid}: record-get missing")
            continue
        fields = record["fields"]
        actual_name = cell_text(fields.get("债务人")).strip()
        if actual_name != item["name"]:
            conflicts.append(f"{rid}: 债务人 changed {item['name']!r} -> {actual_name!r}")
        old = item.get("existing_followup") or ""
        now = cell_text(fields.get("跟进记录"))
        if now != old and marker not in now:
            conflicts.append(f"{rid}: 跟进记录 changed after selection; refusing overwrite")
        expected_note = payload["update_records"].get(rid, {}).get("跟进记录")
        if marker in now and expected_note is not None and now != expected_note:
            conflicts.append(f"{rid}: same run marker exists with different follow-up")
    return conflicts


def build_summary(preview: dict[str, Any], selection: dict[str, Any]) -> str:
    rows = preview["rows"]
    risk = [r for r in rows if r.get("risk") and any((r["risk"].get(k) or 0) > 0 for k in ("zx", "zhong", "shi", "xian"))]
    weight = {"xian": 1000, "shi": 500, "zx": 100, "zhong": 10}
    risk.sort(key=lambda r: -sum((r["risk"].get(k) or 0) * w for k, w in weight.items()))
    top = "、".join(r["name"] for r in risk[:3]) or "无"
    closed = sum(r.get("status") in ("注销", "吊销") for r in rows)
    return (
        f"【信号池查数完成】run={preview['run_id']}；本批{preview['batch_count']}家，"
        f"完成标记{preview['completed_count']}家，待复核{preview['review_count']}家，注销/吊销{closed}家。"
        f"风险Top：{top}。全量{selection['total_records']}家，旧完成标记{selection['completed_records']}家，"
        f"运行时重新选批（未使用旧targets/rids/todo）。Base：{BASE_URL}"
    )
