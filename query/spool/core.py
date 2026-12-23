# -*- coding: utf-8 -*-
"""Pure, deterministic data rules for signal-pool query batches.

This module performs no I/O and starts no processes.  It is intentionally
usable with the copied historical fixtures in fully offline unit tests.
"""
from __future__ import annotations

import copy
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
from typing import Any, Iterable, Optional

from .runtime import runtime_config

_RT = runtime_config()
BASE_TOKEN = _RT["base_token"]
TABLE_ID = _RT["tbl_pool"]
USER_ID = _RT["notify_user_id"]
BASE_URL = f"https://{_RT['tenant_domain']}/base/{BASE_TOKEN}?table={TABLE_ID}"
BATCH_LIMIT = 20

# 03·归档（已出池）。2026-12-21 用户定版：查数过程中查出注销/吊销，主体资格已灭失、
# 窗口关闭不再深查，就从 01 主表移出并归档到本表；01 只留仍在窗口期内可触达的企业。
ARCHIVE_TABLE_ID = _RT["tbl_archive"]
ARCHIVE_REASONS = ("注销", "吊销", "已破产", "其他")
# 只有这两种"主体资格灭失"自动出池；「已破产」由人工按需填写（02 台账口径已取消搬运）。
OUT_POOL_STATUSES = ("注销", "吊销")
WINDOW_OPTIONS = ("可触达", "待核实", "疑似关闭", "已关闭")
ARCHIVE_FIELD_TYPES = {
    "债务人": "text",
    "案号": "text",
    "集团归属": "text",
    "信号日期": "datetime",
    "信号明细": "text",
    "查核日期": "text",
    "跟进记录": "text",
    "历史备注": "text",
    "文书id": "text",
    "窗口状态": "select",
    "出池原因": "select",
    "出池说明": "text",
}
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
    # 2026-12-03：查核判定注销/吊销时同步关窗口，否则周报「已关闭」永远不动
    "窗口状态": "select",
}
WRITE_WHITELIST = frozenset(WRITE_TYPES)

# 2026-12-22：欠税公告数（企查查 QSGGCount）。此前抓到但被 spool 层丢弃，现落库。
#
# 为什么**单独放**、不跟进 WRITE_TYPES：
#   WRITE_TYPES 兼任两件事——「写入白名单」和「必填字段校验」。跟进它就会变成
#   schema 里没有该字段就整批报错（实测把 25 项测试打挂）。
#   而欠税是**增量补强**，不是流程必需：旧表没这个字段时，抓数应该照常跑、
#   只是欠税不落库，而不是整批停机。所以放进白名单、但不强制要求存在。
OPTIONAL_WRITE_TYPES = {
    "欠税公告数": "number",
    # 2026-12-23：以下 4 项为增量补强字段，表 01 建好对应列后自动落库，未建列时自动跳过不报错。
    "统一社会信用代码": "text",
    "劳动争议数": "number",
    "经营异常数": "number",
    "动产抵押数": "number",
}
WRITE_WHITELIST = frozenset(WRITE_TYPES) | frozenset(OPTIONAL_WRITE_TYPES)

# normalize_entry 内部用它判断表里有没有该可选字段
TAX_FIELD_NAME = "欠税公告数"
USCC_FIELD_NAME = "统一社会信用代码"
LABOR_FIELD_NAME = "劳动争议数"
ABNORMAL_FIELD_NAME = "经营异常数"
PLEDGE_FIELD_NAME = "动产抵押数"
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
    # 可选字段：不存在则跳过（旧表照常跑），存在则类型必须对——否则写入会静默失败。
    for name, expected_type in OPTIONAL_WRITE_TYPES.items():
        field = by_name.get(name)
        if field is None:
            continue
        if field.get("type") != expected_type:
            raise SchemaError(
                f"optional field {name} type drift: expected {expected_type}, got {field.get('type')}"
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
    # 注意：空列表是合法结果（03 归档表首次归档时就是 0 行），
    # 不能用 `or` 串联，否则空页会被误判成「没有 records 数组」。
    rows: Any = None
    for key in ("records", "items", "data"):
        candidate = data.get(key)
        if isinstance(candidate, list):
            rows = candidate
            break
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


def record_is_absent(envelope: dict[str, Any], rid: Optional[str] = None) -> bool:
    """record-get 命中已删除行时不报错：ok=true，但 record_not_found 里点名该 rid、
    数据行整行 null。这里只认这个显式信号，避免把「字段全空但真实存在」误判成已删除。"""
    data = envelope_data(envelope)
    missing = data.get("record_not_found")
    if not isinstance(missing, list) or not missing:
        return False
    if rid is None:
        return True
    return rid in {str(x) for x in missing}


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
        # 2026-12-07：回查有数据的老企业时，本次若拿不到估值，用这组旧值兜底，
        # 不能被空值覆盖成「待评」。
        "prev": {
            "clue": cell_scalar(fields.get("财产线索数")),
            "estimate": cell_scalar(fields.get("预估价值(亿)")),
            "tier": cell_text(fields.get("价值档")).strip(),
        },
    }


def last_mark_date(note: str, today: dt.date) -> Optional[dt.date]:
    """最近一次 查核/复核 标记的日期（MM-DD 无年份，跨年按去年处理）。"""
    best: Optional[dt.date] = None
    for mm, dd in re.findall(r"(?<!\d)(\d{2})-(\d{2})(?:查核|复核)\((?:本地CC|DSH)\)", note or ""):
        try:
            cand = dt.date(today.year, int(mm), int(dd))
        except ValueError:
            continue
        if cand > today:
            try:
                cand = dt.date(today.year - 1, int(mm), int(dd))
            except ValueError:
                continue
        if best is None or cand > best:
            best = cand
    return best


def select_batch(
    records: list[dict[str, Any]],
    *,
    limit: int = BATCH_LIMIT,
    today: Optional[dt.date] = None,
) -> dict[str, Any]:
    if limit != BATCH_LIMIT:
        raise SelectionError(f"batch limit is hard-fixed to {BATCH_LIMIT}")
    day = today or dt.date.today()
    normalized = [normalize_record(record, i + 1) for i, record in enumerate(records)]
    rids = [r["rid"] for r in normalized]
    if len(rids) != len(set(rids)):
        raise SelectionError("duplicate record_id in full Base snapshot")
    pending = [r for r in normalized if not r["is_done"]]
    for record in pending:
        if not record["name"]:
            raise SelectionError(f"pending record {record['rid']} has empty 债务人")
    # 2026-12-07 定版：
    # 1) 待复核是终态——首次查数没拿到财产线索/预估价值就标待复核，此后不再重复查。
    # 2) 新记录优先；新记录查完了，就轮转「已完成且有数据」的企业做更新，
    #    按最近一次查核/复核日期从旧到新排队，越久没查越先查。
    review_pool = [r for r in pending if r["is_review"]]
    fresh = [r for r in pending if not r["is_review"]]
    # 只有「上次真的拿到数据」的完成记录才回查：价值档不是待评，或有估值。
    completed_pool = [
        r
        for r in normalized
        if r["is_done"]
        and not r["is_review"]
        and (
            (r.get("prev", {}).get("tier") or "").strip() not in ("", PENDING)
            or r.get("prev", {}).get("estimate") is not None
        )
    ]
    completed_pool.sort(key=lambda r: (last_mark_date(r["existing_followup"], day) or dt.date.min, r["idx"]))
    refresh = [{**r, "is_refresh": True} for r in completed_pool]
    selected = [{**r, "is_refresh": False} for r in fresh][:limit]
    if len(selected) < limit:
        selected.extend(refresh[: limit - len(selected)])
    return {
        "total_records": len(normalized),
        "completed_records": sum(r["is_done"] for r in normalized),
        "pending_records": len(pending),
        "review_candidates": len(review_pool),
        "review_skipped": len(review_pool),
        "fresh_candidates": len(fresh),
        "refresh_candidates": len(refresh),
        "selected_review": 0,
        "selected_fresh": sum(not r["is_refresh"] for r in selected),
        "selected_refresh": sum(r["is_refresh"] for r in selected),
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
    """万 divides by 10000; 元 divides by 1e8; 亿 keeps its numeric value; plus-value is capped."""
    if raw is None or not str(raw).strip():
        return {"value": None, "display": "无估值显示", "capped": False, "missing": True}
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        raw = f"{raw}亿"
    text = str(raw).strip()
    match = re.search(r"(\d+(?:\.\d+)?)\s*(\+)?\s*(万|亿|元)", text)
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
    elif unit == "元":
        value = float(number / Decimal(100000000))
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


# 2026-12-14：企查查对部分主体（含有限公司）只给「开业」，不含存续/在业字样。
# Base「存续状态」枚举里 开业 无对应项，旧逻辑直接判待复核（待复核=永久跳过），
# 一天 20 家里能吃 3 家。开业 = 在业 = 在营，按同义词归到「在业」（无在业时才退存续）。
STATUS_SYNONYMS = (("开业", ("在业", "存续")),)


def normalize_status(value: Any, options: set[str]) -> Optional[str]:
    text = cell_text(value).strip()
    if text in options:
        return text
    for synonym, prefs in STATUS_SYNONYMS:
        if text.startswith(synonym):
            for pref in prefs:
                if pref in options:
                    return pref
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


def _review_only_fields(check_date: str) -> dict[str, Any]:
    # Do not erase previously known clues/value/status on an unresolved identity.
    return {"查核日期": check_date}


def normalize_entry(
    item: dict[str, Any],
    result: dict[str, Any],
    *,
    run_id: str,
    mmdd: str,
    status_options: set[str],
    optional_fields: set[str] | None = None,
    date_iso: Optional[str] = None,
) -> dict[str, Any]:
    if result.get("fatal") or result.get("__batch3Fatal"):
        raise QccDataError(str(result.get("fatal") or result.get("__batch3Fatal")))
    check_date = date_iso or mmdd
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
        fields = _review_only_fields(check_date)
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
        fields = _review_only_fields(check_date)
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

    # 2026-12-07：回查老企业时若本次没取到估值，沿用上次的线索数/估值/价值档，
    # 只刷新四标签与查核日期，避免把已有数据覆盖成「待评」。
    kept_prev = False
    prev = item.get("prev") if isinstance(item.get("prev"), dict) else {}
    if item.get("is_refresh") and estimate["missing"]:
        prev_tier = cell_text(prev.get("tier")).strip()
        prev_clue, _ = parse_count(prev.get("clue"))
        prev_estimate = prev.get("estimate")
        if prev_tier and prev_tier != PENDING:
            if prev_clue is not None:
                clue_value, clue_display, clue_plus = prev_clue, str(prev_clue), False
            estimate = {
                "value": prev_estimate,
                "display": "沿用上次估值",
                "capped": False,
                "missing": False,
            }
            tier = prev_tier
            kept_prev = True

    risk = firm.get("risk") if isinstance(firm.get("risk"), dict) else {}
    zx = risk_count(risk, "zx", ("执", "被执行人"))
    zhong = risk_count(risk, "zhong", ("终", "终本案件"))
    shi = risk_count(risk, "shi", ("失", "失信", "失信被执行人"))
    xian = risk_count(risk, "xian", ("限", "限制高消费"))
    po = risk_count(risk, "po", ("破", "强制清算与破产案件"))
    # 2026-12-22：欠税公告数。此前 qcc_batch3_v2.js 已经抓了 ci.QSGGCount（字段名 qian），
    # 但本函数组装 meta.risk 时只取 zx/zhong/shi/xian/po，qian 被直接丢弃。
    # 实测 262 家：有欠税 62 家（23.7%），其中 15 家司法四标签全零——
    # 这批企业此前在系统里风险信号约等于零，欠税是它们唯一的独立恶化证据。
    qian = risk_count(risk, "qian", ("欠税", "欠税公告"))
    laowu = risk_count(risk, "laowu", ("劳动争议", "劳务"))
    jyyc = risk_count(risk, "jyyc", ("经营异常",))
    zc = risk_count(risk, "zc", ("动产抵押",))
    if zc is None:
        zc = risk_count(risk, "dongjie", ("动产抵押",))
    raw_uscc = cell_text(
        firm.get("uscc") or firm.get("credit_code") or firm.get("CreditCode")
    ).strip().upper()
    uscc = raw_uscc if re.fullmatch(r"[0-9A-Z]{15,20}", raw_uscc) else None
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
            "查核日期": check_date,
            "司法标签": judicial,
        }
    )
    # 欠税公告数：三态语义。None=没抓到（不写，保留旧值），0=查过无欠税（写 0），
    # >0=有欠税。0 必须写进去——它和「从没查过」在周报打分里含义完全不同。
    # 表里若还没这个字段（旧表/未迁移），跳过而不是报错，抓数主流程不受影响。
    if qian is not None and (optional_fields is None or TAX_FIELD_NAME in optional_fields):
        fields[TAX_FIELD_NAME] = qian
    # 2026-12-23：统一社会信用代码与三项风险计数（劳动争议/经营异常/动产抵押），
    # 均按三态语义落库；表 01 建列后自动写入，未建列时静默跳过不阻断查数。
    if uscc is not None and (optional_fields is None or USCC_FIELD_NAME in optional_fields):
        fields[USCC_FIELD_NAME] = uscc
    if laowu is not None and (optional_fields is None or LABOR_FIELD_NAME in optional_fields):
        fields[LABOR_FIELD_NAME] = laowu
    if jyyc is not None and (optional_fields is None or ABNORMAL_FIELD_NAME in optional_fields):
        fields[ABNORMAL_FIELD_NAME] = jyyc
    if zc is not None and (optional_fields is None or PLEDGE_FIELD_NAME in optional_fields):
        fields[PLEDGE_FIELD_NAME] = zc
    if status is not None:
        fields["存续状态"] = status
        # 2026-12-03：主体资格灭失必须同步关窗口。只写「存续状态」时，
        # 周报的「已关闭」永远停在旧值、可触达虚高（实测 12-02/12-03 两家注销未回写）。
        if status in ("注销", "吊销"):
            fields["窗口状态"] = "已关闭"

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
    if qian:
        segments.append(f"欠税公告{qian}条")
    if laowu:
        segments.append(f"劳动争议{laowu}件")
    if jyyc:
        segments.append(f"经营异常{jyyc}条")
    if zc:
        segments.append(f"动产抵押{zc}条")
    if partners_text is not None:
        segments.append("股东：" + partners_text)
    if estimate["capped"]:
        segments.append("封顶估值不作为有效数值，价值档待评")
    if status in ("注销", "吊销"):
        segments.append(f"⚠{status}。窗口关闭停止深查")
    if kept_prev:
        segments.append("本次未取到估值，沿用上次线索数与估值")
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
            "risk": {
                "zx": zx,
                "zhong": zhong,
                "shi": shi,
                "xian": xian,
                "po": po,
                "qian": qian,
                "laowu": laowu,
                "jyyc": jyyc,
                "zc": zc,
            },
            "uscc": uscc,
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
    date_iso: Optional[str] = None,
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
    # 表里实际存在的可选字段。旧表没有「欠税公告数」时这里就是空集，写入自动跳过。
    optional_present = {n for n in OPTIONAL_WRITE_TYPES if n in by_name}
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
            optional_fields=optional_present,
            date_iso=date_iso,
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
        "run_date_iso": date_iso or mmdd,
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


def build_summary(preview: dict[str, Any], selection: dict[str, Any], *, archived: int = 0) -> str:
    rows = preview["rows"]
    risk = [r for r in rows if r.get("risk") and any((r["risk"].get(k) or 0) > 0 for k in ("zx", "zhong", "shi", "xian"))]
    # 与双分制司法严重度同口径：失信/终本最重（直接指向无力清偿），被执行次之，限高为伴生衍生措施权重最低。
    weight = {"shi": 3.0, "zhong": 2.5, "zx": 1.5, "xian": 0.5}
    risk.sort(key=lambda r: -sum((r["risk"].get(k) or 0) * w for k, w in weight.items()))
    top = "、".join(r["name"] for r in risk[:3]) or "无"
    closed = sum(r.get("status") in ("注销", "吊销") for r in rows)
    archived_note = f"已归档出池{archived}家，" if archived else ""
    return (
        f"【信号池查数完成】run={preview['run_id']}；本批{preview['batch_count']}家，"
        f"完成标记{preview['completed_count']}家，待复核{preview['review_count']}家，注销/吊销{closed}家。"
        f"{archived_note}风险Top：{top}。全量{selection['total_records']}家，旧完成标记{selection['completed_records']}家，"
        f"运行时重新选批（未使用旧targets/rids/todo）。Base：{BASE_URL}"
    )


# ---------------------------------------------------------------------------
# 03·归档（已出池）
#
# 2026-12-21 用户定版流程：查数 → 写回 01 → 回读封存 → 若该批有企业查出
# 「注销」/「吊销」，则把它从 01 移出、原样归档进 03，并注明出池原因。
# 破产不进 02（用户已取消该口径），需要时人工在 03 手填「已破产」。
# ---------------------------------------------------------------------------

ARCHIVE_CHAIN = ("create", "delete")
OUT_POOL_RE = re.compile(r"注销\((\d{4}-\d{2}-\d{2})\)")


def archive_reason(status: Any) -> Optional[str]:
    """只有主体资格灭失才自动出池；其余状态返回 None 表示留在 01。"""
    text = cell_text(status).strip()
    if text in OUT_POOL_STATUSES:
        return text
    return None


def out_of_pool_rids(payload: dict[str, Any]) -> list[str]:
    """本批写回内容里，存续状态为注销/吊销的 rid 列表（只读，不碰网络）。

    2026-12-21 修复：历史 9 个批次查出 17 家注销/吊销却全部漏归档，原因是
    定时任务跑到 notify 就收尾，归档三步从未被调用。这里提供「本批是否该归档」
    的确定性判据，供 notify 前设闸。
    """
    records = (payload or {}).get("update_records") or {}
    if not isinstance(records, dict):
        return []
    return [rid for rid, fields in records.items() if archive_reason((fields or {}).get("存续状态"))]


def archive_gate(plan: Optional[dict[str, Any]]) -> dict[str, Any]:
    """判断本批归档是否已闭环。返回 {status, pending, message}。

    status:
      clean     该批没有注销/吊销，可直接收尾
      pending   有应归档记录但归档还没做完，禁止收尾
      done      有应归档记录且已全部处理（建成功或已跳过）

    2026-12-23 修复：`already_in_archive` 的跳过项现在**同时**带 deletes，
    所以「跳过」不再等于「已闭环」——只有 01 上也确实没有待删记录才算 done。
    """
    if not plan:
        return {"status": "pending", "pending": 0, "message": "归档计划未生成"}
    creates = plan.get("creates") or []
    deletes = plan.get("deletes") or []
    skipped = plan.get("skipped") or []
    if not creates and not skipped and not deletes:
        return {"status": "clean", "pending": 0, "message": "本批无注销/吊销"}
    if creates or deletes:
        # 2026-12-23：按 rid 并集去重计数，混合「新建 + 复用已归档」时不漏算。
        merged: dict[str, dict[str, Any]] = {}
        for c in list(creates) + list(deletes):
            merged.setdefault(str(c.get("rid") or c.get("name")), c)
        items = list(merged.values())
        names = "、".join((c.get("name") or c.get("rid", "?")) for c in items[:5])
        total = len(items)
        more = f" 等{total}家" if total > 5 else ""
        return {
            "status": "pending",
            "pending": total,
            "message": f"本批有{total}家待归档出池：{names}{more}",
        }
    return {"status": "done", "pending": 0, "message": f"{len(skipped)}家已在03归档且01无待删记录"}


def normalize_datetime(value: Any) -> Optional[str]:
    """01 的 datetime 是 ISO 串，03 写入用 'YYYY-MM-DD HH:MM:SS'。"""
    text = cell_text(value).strip()
    if not text:
        return None
    match = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}:\d{2}))?", text)
    if not match:
        return None
    day, clock = match.group(1), match.group(2) or "00:00:00"
    return f"{day} {clock}"


def cancellation_date(followup: Any) -> Optional[str]:
    match = OUT_POOL_RE.search(cell_text(followup))
    return match.group(1) if match else None


def build_archive_fields(
    source_fields: dict[str, Any],
    *,
    reason: str,
    mmdd: str,
) -> dict[str, Any]:
    """把 01 的一条记录投影成 03 的 12 个字段，不做任何估值/评分搬运。"""
    if reason not in OUT_POOL_STATUSES:
        raise PayloadError(f"refusing to archive with non-out-of-pool reason: {reason!r}")
    followup = cell_text(source_fields.get("跟进记录"))
    cancelled = cancellation_date(followup)
    detail = f"窗口关闭出池：登记状态={reason}"
    detail += f"（{reason}日期 {cancelled}）" if cancelled else ""
    detail += f"；查核 {cell_text(source_fields.get('查核日期')) or mmdd}；原窗口状态={cell_text(source_fields.get('窗口状态')) or '已关闭'}"
    fields: dict[str, Any] = {
        "债务人": cell_text(source_fields.get("债务人")).strip(),
        "案号": cell_text(source_fields.get("案号")) or None,
        "集团归属": cell_text(source_fields.get("集团归属")) or None,
        "信号明细": cell_text(source_fields.get("信号明细")) or None,
        # 以 01 上真实写过的查核日期为准，缺失时退回本批 mmdd。
        "查核日期": cell_text(source_fields.get("查核日期")) or mmdd,
        "跟进记录": followup or None,
        "历史备注": cell_text(source_fields.get("历史备注")) or None,
        "文书id": cell_text(source_fields.get("文书id")) or None,
        "窗口状态": "已关闭",
        "出池原因": reason,
        "出池说明": detail,
    }
    signal_date = normalize_datetime(source_fields.get("信号日期"))
    if signal_date:
        fields["信号日期"] = signal_date
    if not fields["债务人"]:
        raise PayloadError("archiving a record without 债务人 is refused")
    unknown = set(fields) - set(ARCHIVE_FIELD_TYPES)
    if unknown:
        raise PayloadError(f"non-whitelisted archive fields: {unknown}")
    return fields


def validate_delete_payload(payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict) or set(payload) != {"record_id_list"}:
        raise PayloadError("delete body must be exactly {record_id_list: [...]}")
    ids = payload["record_id_list"]
    if not isinstance(ids, list) or not ids:
        raise PayloadError("record_id_list must be a non-empty array")
    if len(ids) > BATCH_LIMIT:
        raise PayloadError("record_id_list exceeds the 20-record batch limit")
    for rid in ids:
        if not isinstance(rid, str) or not rid.startswith("rec"):
            raise PayloadError(f"invalid record_id for delete: {rid!r}")
    if len(set(ids)) != len(ids):
        raise PayloadError("duplicate record_id in delete payload")


def validate_archive_schema(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_name = {f.get("name"): f for f in fields}
    for name, expected_type in ARCHIVE_FIELD_TYPES.items():
        field = by_name.get(name)
        if field is None:
            raise SchemaError(f"archive table is missing required field: {name}")
        if field.get("type") != expected_type:
            raise SchemaError(
                f"archive field {name} type drift: expected {expected_type}, got {field.get('type')}"
            )
    reasons = {o.get("name") for o in (by_name["出池原因"].get("options") or []) if isinstance(o, dict)}
    missing = set(OUT_POOL_STATUSES) - reasons
    if missing:
        raise SchemaError("出池原因 options drift; missing: " + ", ".join(sorted(missing)))
    return by_name


def archive_plan(
    payload: dict[str, Any],
    current: dict[str, dict[str, Any]],
    *,
    mmdd: str,
    archive_schema: list[dict[str, Any]],
    existing_names: Optional[set[str]] = None,
    absent_rids: Optional[set[str]] = None,
) -> dict[str, Any]:
    """从本批写回内容里挑出注销/吊销，生成 03 待建 + 01 待删清单。"""
    validate_archive_schema(archive_schema)
    validate_payload(payload)
    seen_names = {n.strip() for n in (existing_names or set()) if n and n.strip()}
    absent = set(absent_rids or set())
    creates: list[dict[str, Any]] = []
    deletes: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for rid, expected in payload["update_records"].items():
        reason = archive_reason(expected.get("存续状态"))
        if reason is None:
            continue
        if rid in absent:
            # 批次跑完后该行已被人工删除（或已手工归档）：01 已无可删之物，
            # 不重建、也不报错，只留痕。
            skipped.append({"rid": rid, "name": None, "reason": "gone_from_pool"})
            continue
        record = current.get(rid)
        if record is None:
            raise VerificationError(f"{rid}: 待归档记录回读缺失，拒绝只删不建")
        source = record["fields"]
        actual_status = archive_reason(source.get("存续状态"))
        if actual_status != reason:
            raise ConflictError(
                f"{rid}: 存续状态 {actual_status!r} != 写回值 {reason!r}；拒绝归档"
            )
        fields = build_archive_fields(source, reason=reason, mmdd=mmdd)
        name = fields["债务人"]
        if name in seen_names:
            # 2026-12-23 修复：同名企业已在 03，不再重建记录是对的；但 01 上的这条
            # 记录同样必须删掉，否则历史批次会永远留在主表里参与排序与占位。
            # 旧实现只记 skipped、不产出 deletes，闸门还判 done，于是「已归档」的
            # 企业天天被重查、主表越积越脏，而日志显示一切正常。
            skipped.append(
                {"rid": rid, "name": name, "reason": "already_in_archive", "delete": True}
            )
            deletes.append({"rid": rid, "name": name, "reason": reason, "reused_archive": True})
            continue
        creates.append({"rid": rid, "name": name, "reason": reason, "fields": fields})
        deletes.append({"rid": rid, "name": name, "reason": reason})
    return {
        "creates": creates,
        "deletes": deletes,
        "skipped": skipped,
        "mmdd": mmdd,
        "count": len(creates),
    }


def validate_create_payload(payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict) or set(payload) != {"create_records"}:
        raise PayloadError("create body must be exactly {create_records: [...]}")
    records = payload["create_records"]
    if not isinstance(records, list) or not records:
        raise PayloadError("create_records must be a non-empty array")
    if len(records) > 200:
        raise PayloadError("create_records exceeds the 200-record hard limit")
    for record in records:
        if not isinstance(record, dict):
            raise PayloadError("each create_records entry must be an object")
        if "fields" in record:
            # lark-cli 会把 {fields:{...}} 原样透传，不会展平；这里提前拦下。
            raise PayloadError("create_records entries must be flat field maps, not {fields:{...}}")
        unknown = set(record) - set(ARCHIVE_FIELD_TYPES)
        if unknown:
            raise PayloadError(f"non-whitelisted archive fields: {sorted(unknown)}")
        if not cell_text(record.get("债务人")).strip():
            raise PayloadError("create_records entry without 债务人 is refused")


def build_create_payload(plan: dict[str, Any]) -> dict[str, Any]:
    """03 的建记录请求体。lark-cli 的 +record-batch-create 接受 {create_records:[{...字段...}]}。"""
    creates = plan.get("creates") or []
    if not creates:
        raise PayloadError("archive plan has nothing to create")
    if len(creates) > 200:
        raise PayloadError("archive create exceeds the 200-record hard limit")
    records = []
    for entry in creates:
        fields = entry["fields"]
        unknown = set(fields) - set(ARCHIVE_FIELD_TYPES)
        if unknown:
            raise PayloadError(f"non-whitelisted archive fields for {entry['rid']}: {unknown}")
        records.append(dict(fields))
    validate_create_payload({"create_records": records})
    return {"create_records": records}


def build_delete_payload(plan: dict[str, Any]) -> dict[str, Any]:
    """01 的删记录请求体，只允许删除已在 03 建成功的 rid。"""
    entries = plan.get("deletes") or []
    if not entries:
        raise PayloadError("archive plan has nothing to delete")
    ids = [str(e["rid"]) for e in entries]
    for rid in ids:
        if not rid.startswith("rec"):
            raise PayloadError(f"invalid record_id for archive delete: {rid!r}")
    if len(set(ids)) != len(ids):
        raise PayloadError("duplicate record_id in archive delete payload")
    validate_delete_payload({"record_id_list": ids})
    return {"record_id_list": ids}
