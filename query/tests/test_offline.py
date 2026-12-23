# -*- coding: utf-8 -*-
"""Offline-only tests. All Base/IM calls use FakeLark; no network is used."""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
# 兼容两种布局：技能包（<pkg>/scripts/spool）与仓库（query/spool）
_CODE_ROOT = next(
    (p for p in (ROOT / "scripts", ROOT) if (p / "spool").is_dir()), ROOT / "scripts"
)
sys.path.insert(0, str(_CODE_ROOT))
FIX = ROOT / "tests" / "fixtures"
TMP = ROOT / "tests" / ".tmp"

from spool.core import (  # noqa: E402
    ARCHIVE_TABLE_ID,
    DONE_RE,
    PENDING,
    T1,
    T2,
    T3,
    T4,
    T5,
    ConflictError,
    PayloadError,
    QccDataError,
    SchemaError,
    VerificationError,
    append_followup,
    archive_gate,
    archive_plan,
    archive_reason,
    out_of_pool_rids,
    build_archive_fields,
    build_create_payload,
    build_delete_payload,
    cancellation_date,
    make_payload,
    normalize_datetime,
    normalize_status,
    parse_count,
    parse_estimate,
    records_from_page,
    select_batch,
    sha256_json,
    split_payload,
    sum_clues,
    validate_archive_schema,
    validate_create_payload,
    validate_delete_payload,
    validate_payload,
    validate_schema,
    value_tier,
)
from spool.executor import (  # noqa: E402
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
    read_json,
    resume_command,
    select_command,
    verify_command,
    write_json,
    write_one_command,
    write_rest_command,
)
from spool.lark_cli import (  # noqa: E402
    LarkEnvelopeError,
    LarkProcessError,
    SafetyError,
    run_lark,
)


def load(path: Path):
    if not path.exists():
        # 公开版不含真实企业数据 fixtures；私有分支补齐后自动恢复
        raise unittest.SkipTest(f"真实数据 fixtures 不在公开版：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def fields_envelope():
    return load(FIX / "fields_raw.json")


def fields_with_tax():
    """在夹具字段表上补一个「欠税公告数」，模拟已迁移的新表。

    不直接改夹具文件：那样旧表场景（字段不存在）就没法测了，
    而「旧表照常跑」正是这次修复的核心约束。
    """
    env = copy.deepcopy(fields_envelope())
    env["data"]["fields"].append(
        {"name": "欠税公告数", "type": "number", "id": "fldOFFLINETAX"}
    )
    return env["data"]["fields"]


def rec_id(n: int) -> str:
    return f"recOFFLINE{n:05d}"


def record(n: int, name: str | None = None, note: str = "", checked: str = ""):
    return {
        "record_id": rec_id(n),
        "fields": {
            "债务人": name or f"离线测试企业{n:03d}有限公司",
            "跟进记录": note,
            "查核日期": checked,
        },
    }


def page(records, has_more=False):
    return {
        "ok": True,
        "identity": "bot",
        "data": {
            "records": copy.deepcopy(records),
            "fields": ["债务人", "跟进记录", "查核日期"],
            "has_more": has_more,
        },
    }


def ok_envelope(data):
    return types.SimpleNamespace(
        returncode=0,
        stdout=json.dumps({"ok": True, "identity": "bot", "data": data}, ensure_ascii=False),
        stderr="",
    )


def archive_fields_envelope():
    """03·归档表（已出池）的真实 12 字段形状，用户 2026-12-21 手动精简后的定版。"""
    return {
        "ok": True,
        "identity": "bot",
        "data": {
            "fields": [
                {"name": "债务人", "type": "text", "id": "fldM5Lhnva"},
                {"name": "案号", "type": "text", "id": "fldPRUN9QK"},
                {"name": "集团归属", "type": "text", "id": "fldCAKD0vn"},
                {"name": "信号日期", "type": "datetime", "id": "fldlO4GOT1"},
                {"name": "信号明细", "type": "text", "id": "fldc9flnz9"},
                {"name": "查核日期", "type": "text", "id": "fldB38GKas"},
                {"name": "跟进记录", "type": "text", "id": "fldOyjhPKr"},
                {"name": "历史备注", "type": "text", "id": "fldpGQYooR"},
                {"name": "文书id", "type": "text", "id": "fldft5tDft"},
                {
                    "name": "窗口状态",
                    "type": "select",
                    "id": "fldjZjTADa",
                    "options": [{"name": n} for n in ("可触达", "待核实", "疑似关闭", "已关闭")],
                },
                {
                    "name": "出池原因",
                    "type": "select",
                    "id": "fldmYJoQRP",
                    "options": [{"name": n} for n in ("注销", "吊销", "已破产", "其他")],
                },
                {"name": "出池说明", "type": "text", "id": "fldmk04Wdm"},
            ]
        },
    }


class FakeLark:
    """In-memory implementation of only the gateway's allowed commands."""

    def __init__(self, records=None, pages=None, corrupt_first_write=False, archive=None):
        self.records = {r["record_id"]: copy.deepcopy(r) for r in (records or [])}
        self.archive = [copy.deepcopy(r) for r in (archive or [])]
        self.pages = pages
        self.calls = []
        self.messages = []
        self.updates = []
        self.creates = []
        self.deletes = []
        self.corrupt_first_write = corrupt_first_write

    def _table(self, args):
        return args[args.index("--table-id") + 1] if "--table-id" in args else None

    def _read_at_file(self, spec):
        """--json @name 是相对 run_dir 的；测试里由 run_dir 属性显式指定。"""
        assert spec.startswith("@"), f"--json should be a file reference, got {spec!r}"
        root = getattr(self, "run_dir", None)
        assert root is not None, "FakeLark.run_dir must be set before using @file arguments"
        path = Path(root) / spec[1:]
        return json.loads(path.read_text(encoding="utf-8"))

    def __call__(self, argv):
        self.calls.append(copy.deepcopy(argv))
        args = argv[1:]
        key = (args[0], args[1])
        assert "--profile" in args and args[args.index("--profile") + 1] == "claude-app"
        assert "--as" in args and args[args.index("--as") + 1] == "bot"
        table = self._table(args)
        if key == ("base", "+field-list"):
            if table == ARCHIVE_TABLE_ID:
                return ok_envelope(archive_fields_envelope()["data"])
            return ok_envelope(fields_envelope()["data"])
        if key == ("base", "+record-list"):
            if table == ARCHIVE_TABLE_ID:
                offset = int(args[args.index("--offset") + 1])
                rows = self.archive[offset:offset + 200]
                return ok_envelope({
                    "records": copy.deepcopy(rows),
                    "fields": ["债务人", "出池原因"],
                    "has_more": offset + 200 < len(self.archive),
                })
            offset = int(args[args.index("--offset") + 1])
            assert self.pages is not None
            selected = self.pages[0 if offset == 0 else 1]
            return ok_envelope(selected["data"])
        if key == ("base", "+record-get"):
            rid = args[args.index("--record-id") + 1]
            pool = self.archive if table == ARCHIVE_TABLE_ID else None
            if pool is not None:
                for row in pool:
                    if row["record_id"] == rid:
                        return ok_envelope({"record": copy.deepcopy(row)})
                return types.SimpleNamespace(returncode=1, stdout="", stderr="missing fake archive row")
            if rid not in self.records:
                return types.SimpleNamespace(returncode=1, stdout="", stderr="missing fake record")
            return ok_envelope({"record": copy.deepcopy(self.records[rid])})
        if key == ("base", "+record-batch-update"):
            payload = json.loads(args[args.index("--json") + 1])
            self.updates.append(copy.deepcopy(payload))
            for rid, fields in payload["update_records"].items():
                self.records[rid]["fields"].update(copy.deepcopy(fields))
                if self.corrupt_first_write and len(self.updates) == 1:
                    self.records[rid]["fields"]["财产线索数"] = 123456
            return ok_envelope({})
        if key == ("base", "+record-batch-create"):
            assert table == ARCHIVE_TABLE_ID
            payload = self._read_at_file(args[args.index("--json") + 1])
            self.creates.append(copy.deepcopy(payload))
            ids = []
            for fields in payload["create_records"]:
                rid = f"recARCHIVE{len(self.archive) + 1:05d}"
                self.archive.append({"record_id": rid, "fields": copy.deepcopy(fields)})
                ids.append(rid)
            return ok_envelope({"record_id_list": ids})
        if key == ("base", "+record-delete"):
            assert "--yes" in args
            payload = self._read_at_file(args[args.index("--json") + 1])
            self.deletes.append(copy.deepcopy(payload))
            for rid in payload["record_id_list"]:
                self.records.pop(rid, None)
            return ok_envelope({"deleted": len(payload["record_id_list"])})
        if key == ("im", "+messages-send"):
            self.messages.append(copy.deepcopy(args))
            return ok_envelope({"message_id": "om_OFFLINE"})
        raise AssertionError(f"unexpected fake command: {key}")


class OfflineCase(unittest.TestCase):
    def setUp(self):
        TMP.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=TMP))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def batch_item(self, n, name, note="历史跟进"):
        return {
            "rid": rec_id(n),
            "idx": n,
            "name": name,
            "existing_followup": note,
            "is_done": False,
            "is_review": False,
        }

    def normalize_one(self, result, n=21, name=None, note="历史跟进"):
        name = name or result["name"]
        return make_payload(
            [self.batch_item(n, name, note)],
            [dict(result, rid=rec_id(n))],
            run_id="spool-test",
            mmdd="11-26",
            schema_fields=fields_envelope()["data"]["fields"],
        )

    def prepare(self, records, results, run_id="spool-test"):
        fields_file = self.tmp / "fields.json"
        records_file = self.tmp / "records.json"
        results_file = self.tmp / "qcc.json"
        write_json(fields_file, fields_envelope())
        write_json(records_file, page(records))
        write_json(results_file, results)
        manifest = select_command(
            self.tmp,
            run_id=run_id,
            date_iso="2026-11-26",
            fields_file=fields_file,
            records_file=records_file,
        )
        normalize_command(self.tmp, run_id, results_file)
        return manifest


class MappingTests(OfflineCase):
    def test_r21_wan_tier_and_no_score_overwrite(self):
        result = load(FIX / "results" / "r21.json")
        payload, preview = self.normalize_one(result)
        fields = payload["update_records"][rec_id(21)]
        self.assertEqual(fields["财产线索数"], 57)
        self.assertEqual(fields["预估价值(亿)"], 0.8431)
        self.assertEqual(fields["价值档"], T4)
        self.assertEqual(fields["司法标签"], "执x0；终x0；失x0；限x0")
        self.assertEqual(fields["查核日期"], "11-26")
        self.assertTrue(fields["跟进记录"].startswith("历史跟进\n11-26查核(DSH)"))
        self.assertIn("企查分506", fields["跟进记录"])
        self.assertNotIn("综合分", fields)
        self.assertNotIn("债务人", fields)
        self.assertNotIn("rid", fields)
        self.assertTrue(preview["rows"][0]["completed"])

    def test_r86_999_and_9999_yi_ceiling(self):
        result = load(FIX / "results" / "r86.json")
        payload, preview = self.normalize_one(result, n=86)
        fields = payload["update_records"][rec_id(86)]
        self.assertEqual(fields["财产线索数"], 999)
        self.assertIsNone(fields["预估价值(亿)"])
        self.assertEqual(fields["价值档"], PENDING)
        self.assertIn("999+条", fields["跟进记录"])
        self.assertIn("9999+亿(页面封顶口径)", fields["跟进记录"])
        self.assertTrue(preview["rows"][0]["completed"])

    def test_r145_null_and_single_element_arrays_are_not_zero_clues(self):
        result = load(FIX / "results" / "r145.json")
        payload, preview = self.normalize_one(result, n=145)
        fields = payload["update_records"][rec_id(145)]
        self.assertIsNone(fields["财产线索数"])
        self.assertIsNone(fields["预估价值(亿)"])
        self.assertEqual(fields["价值档"], PENDING)
        self.assertEqual(fields["司法标签"], "执x0；终x0；失x0；限x0")
        self.assertEqual(fields["存续状态"], "存续")
        self.assertIn("页面未渲染", fields["跟进记录"])
        self.assertNotRegex(fields["跟进记录"].splitlines()[-1], DONE_RE)
        self.assertTrue(preview["rows"][0]["review"])

    def test_missing_judicial_is_not_zero(self):
        result = load(FIX / "results" / "r21.json")
        del result["risk"]["执"]
        result["risk"]["终"] = []
        result["risk"]["失"] = [0, 0]  # ambiguous duplicate array is abnormal
        payload, _ = self.normalize_one(result)
        tag = payload["update_records"][rec_id(21)]["司法标签"]
        self.assertEqual(tag, "执x缺失；终x缺失；失x缺失；限x0")

    # ---- 欠税公告数（2026-12-22 接入）------------------------------------
    # 数据来源是企查查 QSGGCount（抓取脚本的 qian 字段），此前 spool 层丢弃。

    def test_tax_field_skipped_when_table_lacks_it(self):
        """旧表没有「欠税公告数」字段时，不能整批报错，只是不写这一项。

        这条锁住一个真实踩过的坑：把新字段直接塞进 WRITE_TYPES，
        会让 schema 校验变成「必须存在」，实测 25 项测试整片打挂。
        """
        result = load(FIX / "results" / "r21.json")
        result["risk"]["qian"] = 37
        payload, _ = self.normalize_one(result)
        fields = payload["update_records"][rec_id(21)]
        self.assertNotIn("欠税公告数", fields, "夹具表无该字段，应跳过而非报错")
        # 主流程不受影响：其余字段照常写
        self.assertIn("司法标签", fields)
        self.assertIn("跟进记录", fields)
        # 跟进记录里仍应留下文字证据，人看得到
        self.assertIn("欠税公告37条", fields["跟进记录"])

    def test_tax_field_written_when_table_has_it(self):
        """表里有该字段时必须写进去，且三态语义正确。"""
        result = load(FIX / "results" / "r21.json")
        result["risk"]["qian"] = 12
        payload, _ = make_payload(
            [self.batch_item(21, result["name"])],
            [dict(result, rid=rec_id(21))],
            run_id="spool-test",
            mmdd="11-26",
            schema_fields=fields_with_tax(),
        )
        fields = payload["update_records"][rec_id(21)]
        self.assertEqual(fields["欠税公告数"], 12)

    def test_tax_zero_is_written_not_dropped(self):
        """0 = 查过无欠税，必须落库；它和「从没查过（None）」含义完全不同。"""
        result = load(FIX / "results" / "r21.json")
        result["risk"]["qian"] = 0
        payload, _ = make_payload(
            [self.batch_item(21, result["name"])],
            [dict(result, rid=rec_id(21))],
            run_id="spool-test",
            mmdd="11-26",
            schema_fields=fields_with_tax(),
        )
        fields = payload["update_records"][rec_id(21)]
        self.assertEqual(fields["欠税公告数"], 0)
        self.assertNotIn("欠税公告", fields["跟进记录"], "0 条不该占用跟进记录篇幅")

    def test_tax_missing_is_not_written_as_zero(self):
        """抓不到（None）时不能写成 0——那会把「未查」伪装成「查过无欠税」。"""
        result = load(FIX / "results" / "r21.json")
        result["risk"]["qian"] = None
        payload, _ = make_payload(
            [self.batch_item(21, result["name"])],
            [dict(result, rid=rec_id(21))],
            run_id="spool-test",
            mmdd="11-26",
            schema_fields=fields_with_tax(),
        )
        fields = payload["update_records"][rec_id(21)]
        self.assertNotIn("欠税公告数", fields, "None 应保留旧值，不写入")

    def test_extra_optional_fields_written_when_present_and_skipped_when_absent(self):
        """2026-12-23：统一社会信用代码/劳动争议数/经营异常数/动产抵押数按可选列落库。"""
        result = load(FIX / "results" / "r21.json")
        result["uscc"] = "91500000ma6012345x"
        result["risk"]["laowu"] = 5
        result["risk"]["jyyc"] = 0
        result["risk"]["zc"] = 3

        # 旧表未建列时跳过，不报错，但跟进记录留痕
        payload_old, _ = self.normalize_one(result)
        old_fields = payload_old["update_records"][rec_id(21)]
        for col in ("统一社会信用代码", "劳动争议数", "经营异常数", "动产抵押数"):
            self.assertNotIn(col, old_fields)
        self.assertIn("劳动争议5件", old_fields["跟进记录"])
        self.assertIn("动产抵押3条", old_fields["跟进记录"])
        self.assertNotIn("经营异常", old_fields["跟进记录"])

        # 表 01 建列后自动写入，且严格守三态（0 也写入，大小写归一）
        extended_schema = list(fields_with_tax()) + [
            {"field_id": "fldUSCC", "name": "统一社会信用代码", "type": "text"},
            {"field_id": "fldLAOWU", "name": "劳动争议数", "type": "number"},
            {"field_id": "fldJYYC", "name": "经营异常数", "type": "number"},
            {"field_id": "fldZC", "name": "动产抵押数", "type": "number"},
        ]
        payload_new, _ = make_payload(
            [self.batch_item(21, result["name"])],
            [dict(result, rid=rec_id(21))],
            run_id="spool-test",
            mmdd="11-26",
            schema_fields=extended_schema,
        )
        new_fields = payload_new["update_records"][rec_id(21)]
        self.assertEqual(new_fields["统一社会信用代码"], "91500000MA6012345X")
        self.assertEqual(new_fields["劳动争议数"], 5)
        self.assertEqual(new_fields["经营异常数"], 0)
        self.assertEqual(new_fields["动产抵押数"], 3)

    def test_thresholds_lower_bounds_and_units(self):
        self.assertEqual([value_tier(v) for v in (10, 3, 1, 0.3, 0.299, 0, None)], [T1, T2, T3, T4, T5, T5, PENDING])
        self.assertEqual(parse_estimate("8431万")["value"], 0.8431)
        self.assertEqual(parse_estimate("11亿")["value"], 11.0)
        self.assertEqual(parse_estimate("4300元")["value"], 0.000043)
        self.assertEqual(parse_estimate("4300元")["display"], "4300元")
        self.assertEqual(value_tier(parse_estimate("4300元")["value"]), T5)
        self.assertIsNone(parse_estimate("9999+亿")["value"])
        self.assertEqual(sum_clues("999+", "5"), (1004, "1004+", True))
        self.assertEqual(sum_clues(None, 0), (None, "缺失", False))
        self.assertEqual(parse_count([0]), (0, False))

    def test_cancelled_company_keeps_tier_and_closes_window_note(self):
        result = load(FIX / "results" / "r21.json")
        result["status"] = "注销"
        payload, _ = self.normalize_one(result)
        fields = payload["update_records"][rec_id(21)]
        self.assertEqual(fields["存续状态"], "注销")
        # 2026-12-03：注销必须同步关窗口，否则周报「已关闭」永远不涨、可触达虚高
        self.assertEqual(fields["窗口状态"], "已关闭")
        self.assertEqual(fields["价值档"], T4)
        self.assertIn("窗口关闭停止深查", fields["跟进记录"])

    def test_rename_multiple_no_result_and_nonexact_are_review_only(self):
        cases = [
            ({"name": "东方电气集团大件物流有限公司", "review_reason": "renamed", "name_mapping": {"new_name": "中国物流集团重装物流有限公司"}}, "原名是曾用名"),
            ({"name": "同名企业有限公司", "ambiguous": True, "review_reason": "multiple_candidates"}, "多候选"),
            ({"name": "不存在企业有限公司", "review_reason": "no_result"}, "无结果"),
            ({"name": "原企业有限公司", "review_reason": "name_mismatch", "cands": [{"name": "另一个企业有限公司"}]}, "主体未精确绑定"),
        ]
        for i, (result, expected) in enumerate(cases, start=1):
            with self.subTest(expected=expected):
                payload, preview = self.normalize_one(result, n=i)
                fields = payload["update_records"][rec_id(i)]
                self.assertEqual(set(fields), {"查核日期", "跟进记录"})
                self.assertIn(expected, fields["跟进记录"])
                self.assertNotIn("债务人", fields)
                self.assertTrue(preview["rows"][0]["review"])

    def test_append_is_idempotent_per_run_and_conflicts_on_different_content(self):
        entry = "11-26查核(DSH)：测试。 [run:spool-test]"
        self.assertEqual(append_followup("旧", entry, "spool-test"), "旧\n" + entry)
        self.assertEqual(append_followup("旧\n" + entry, entry, "spool-test"), "旧\n" + entry)
        with self.assertRaises(ConflictError):
            append_followup("旧\n" + entry, entry + "不同", "spool-test")

    def test_historical_dry_shapes_and_test_one_is_not_upsert_input(self):
        dry1 = load(FIX / "dry1.json")
        dry2 = load(FIX / "dry2.json")
        test_one = load(FIX / "test_one.json")
        update_plan = load(FIX / "update_plan.json")
        self.assertEqual(list(dry1), ["update_records"])
        self.assertEqual(list(dry2), ["update_records"])
        self.assertIsInstance(update_plan, list)
        with self.assertRaises(PayloadError):
            validate_payload(test_one)
        validate_payload(dry1)
        first, rest = split_payload(dry2)
        self.assertEqual(sha256_json({"update_records": first["update_records"] | rest["update_records"]}), sha256_json(dry2))

    def test_schema_drift_fails(self):
        fields = copy.deepcopy(fields_envelope()["data"]["fields"])
        for field in fields:
            if field["name"] == "价值档":
                field["options"] = [opt for opt in field["options"] if opt["name"] != PENDING]
        with self.assertRaises(SchemaError):
            validate_schema(fields)

    def test_payload_hard_cap(self):
        result = load(FIX / "results" / "r21.json")
        batch = [self.batch_item(i, f"企业{i}有限公司") for i in range(1, 22)]
        results = [dict(result, rid=r["rid"], name=r["name"]) for r in batch]
        with self.assertRaises((PayloadError, QccDataError)):
            make_payload(batch, results, run_id="x", mmdd="11-26", schema_fields=fields_envelope()["data"]["fields"])


class ExecutorTests(OfflineCase):
    def test_select_full_pagination_skips_review_then_fresh_20_and_iso(self):
        records = []
        for i in range(1, 281):
            note = "11-01查核(本地CC)：完成" if i <= 256 else ""
            records.append(record(i, note=note))
        records[202]["fields"]["跟进记录"] = "11-01复核(DSH)：更名待复核"  # idx 203
        records[240]["fields"]["跟进记录"] = "页面未渲染，待复核"  # idx 241
        fake = FakeLark(records=records, pages=[page(records[:200], True), page(records[200:])])
        manifest = select_command(self.tmp, run_id="select-20", date_iso="2026-11-26", runner=fake)
        selected = manifest["selection"]["records"]
        self.assertEqual(len(selected), 20)
        # 待复核是终态：idx 203/241 永不回队，名额全部让给新记录
        self.assertEqual([r["idx"] for r in selected[:3]], [257, 258, 259])
        self.assertEqual([r["idx"] for r in selected[-1:]], [276])
        self.assertEqual(manifest["selection"]["selected_review"], 0)
        self.assertEqual(manifest["selection"]["review_skipped"], 2)
        self.assertEqual(manifest["run_date_iso"], "2026-11-26")
        self.assertEqual(manifest["run_date_mmdd"], "11-26")
        offsets = [c[c.index("--offset") + 1] for c in fake.calls if c[2] == "+record-list"]
        self.assertEqual(offsets, ["0", "200"])

    def test_date_alone_is_not_completion_and_missing_rid_fails(self):
        rows = [record(1, note="", checked="11-26")]
        selection = select_batch(rows)
        self.assertEqual(len(selection["records"]), 1)
        legacy = {"data": {"fields": ["债务人", "跟进记录"], "data": [["无rid企业", ""]]}}
        with self.assertRaises(SchemaError):
            records_from_page(legacy)

    def test_dry_run_only_reads_and_central_denylists(self):
        source = load(FIX / "results" / "r21.json")
        rid = rec_id(21)
        source["rid"] = rid
        records = [record(21, source["name"], note="原始")]
        self.prepare(records, [source])
        fake = FakeLark(records=records)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            result = dry_run_command(self.tmp, "spool-test", runner=fake)
        self.assertTrue(result["ok"])
        self.assertEqual([c[2] for c in fake.calls], ["+field-list", "+record-get"])
        for argv in fake.calls:
            self.assertEqual(argv[argv.index("--profile") + 1], "claude-app")
            self.assertEqual(argv[argv.index("--as") + 1], "bot")
        self.assertIn("LARK_ARGV", stdout.getvalue())
        before = len(fake.calls)
        for args in (
            ["base", "+record-batch-update", "--json", "{}"],
            ["docs", "+create", "--name", "x"],
            ["im", "+messages-send", "--user-id", "ou_x", "--text", "x"],
        ):
            with self.subTest(args=args):
                with self.assertRaises(SafetyError):
                    run_lark(args, dry_run=True, runner=fake)
        self.assertEqual(len(fake.calls), before)
        dry1 = read_json(self.tmp / "runs" / "spool-test" / "dry1.json")
        self.assertEqual(list(dry1), ["update_records"])
        self.assertFalse((self.tmp / "runs" / "spool-test" / "test_one.json").exists())

    def test_gateway_requires_exit_zero_and_ok_true(self):
        bad_code = lambda argv: types.SimpleNamespace(returncode=1, stdout='{"ok":true}', stderr="denied")
        with self.assertRaises(LarkProcessError):
            run_lark(["base", "+field-list"], runner=bad_code)
        bad_ok = lambda argv: types.SimpleNamespace(returncode=0, stdout='{"ok":false}', stderr="")
        with self.assertRaises(LarkEnvelopeError):
            run_lark(["base", "+field-list"], runner=bad_ok)
        with self.assertRaises(SafetyError):
            run_lark(["base", "+field-list", "--profile", "other"], runner=bad_ok)

    def test_full_20_serial_write_readback_seal_and_private_notify(self):
        template = load(FIX / "results" / "r21.json")
        records = [record(i, note=f"旧{i}") for i in range(1, 21)]
        results = []
        for r in records:
            item = copy.deepcopy(template)
            item["rid"] = r["record_id"]
            item["name"] = r["fields"]["债务人"]
            results.append(item)
        self.prepare(records, results, run_id="full-20")
        fake = FakeLark(records=records)
        dry_run_command(self.tmp, "full-20", runner=fake)
        write_one_command(self.tmp, "full-20", live=True, runner=fake)
        self.assertEqual(len(fake.updates), 1)
        self.assertEqual(len(fake.updates[0]["update_records"]), 1)
        write_rest_command(self.tmp, "full-20", live=True, runner=fake)
        self.assertEqual(len(fake.updates), 20)
        self.assertTrue(all(len(p["update_records"]) == 1 for p in fake.updates))
        verification = verify_command(self.tmp, "full-20", runner=fake)
        self.assertTrue(verification["all_ok"])
        self.assertEqual(verification["readback_count"], 20)
        self.assertTrue((self.tmp / "runs" / "full-20" / "seal.json").is_file())
        notified = notify_command(self.tmp, "full-20", live=True, runner=fake)
        self.assertTrue(notified["sent"])
        self.assertEqual(len(fake.messages), 1)
        message = fake.messages[0]
        from spool import core as _core
        self.assertEqual(message[message.index("--user-id") + 1], _core.USER_ID)
        self.assertNotIn("--chat-id", message)
        self.assertNotIn("--as=user", message)

    def test_readback_failure_stops_before_rest(self):
        source = load(FIX / "results" / "r21.json")
        records = [record(21, source["name"]), record(22, "第二家离线有限公司")]
        second = copy.deepcopy(source)
        second["name"] = "第二家离线有限公司"
        source["rid"] = records[0]["record_id"]
        second["rid"] = records[1]["record_id"]
        self.prepare(records, [source, second], run_id="bad-readback")
        fake = FakeLark(records=records, corrupt_first_write=True)
        dry_run_command(self.tmp, "bad-readback", runner=fake)
        with self.assertRaises(VerificationError):
            write_one_command(self.tmp, "bad-readback", live=True, runner=fake)
        self.assertEqual(len(fake.updates), 1)
        with self.assertRaises(StateError):
            write_rest_command(self.tmp, "bad-readback", live=True, runner=fake)

    def test_resume_after_single_write_recommends_rest(self):
        source = load(FIX / "results" / "r21.json")
        records = [record(21, source["name"]), record(22, "第二家离线有限公司")]
        second = copy.deepcopy(source)
        second["name"] = records[1]["fields"]["债务人"]
        source["rid"] = records[0]["record_id"]
        second["rid"] = records[1]["record_id"]
        self.prepare(records, [source, second], run_id="resume-case")
        fake = FakeLark(records=records)
        dry_run_command(self.tmp, "resume-case", runner=fake)
        write_one_command(self.tmp, "resume-case", live=True, runner=fake)
        result = resume_command(self.tmp, "resume-case", runner=fake)
        self.assertEqual(result["next"], "write-rest")
        writes_before = len(fake.updates)
        resume_command(self.tmp, "resume-case", runner=fake)
        self.assertEqual(len(fake.updates), writes_before)  # resume is read-only
        write_rest_command(self.tmp, "resume-case", live=True, runner=fake)
        recovered = resume_command(self.tmp, "resume-case", runner=fake)
        self.assertEqual(recovered["next"], "notify")
        self.assertTrue((self.tmp / "runs" / "resume-case" / "seal.json").is_file())
        writes_before = len(fake.updates)
        notify_command(self.tmp, "resume-case", dry_run=True, runner=fake)
        self.assertEqual(len(fake.updates), writes_before)
        self.assertEqual(fake.messages, [])

    def test_banner_merge_rechecks_rid_and_keyno(self):
        name = "精确绑定离线有限公司"
        records = [record(1, name)]
        fields_file = self.tmp / "fields.json"
        records_file = self.tmp / "records.json"
        write_json(fields_file, fields_envelope())
        write_json(records_file, page(records))
        select_command(
            self.tmp, run_id="merge-banner", date_iso="2026-11-26",
            fields_file=fields_file, records_file=records_file,
        )
        row = {
            "rid": rec_id(1), "idx": 1, "name": name, "selected_keyno": "key-1",
            "firm": {"keyno": "key-1", "name": name},
        }
        write_json(self.tmp / "runs" / "merge-banner" / "qcc_state.json", [row])
        banner_file = self.tmp / "banner.json"
        write_json(banner_file, {"n": "57", "val": "8431万", "keyno": "key-1"})
        result = merge_banner_command(
            self.tmp, "merge-banner", rid=rec_id(1), keyno="key-1", banner_file=banner_file,
        )
        self.assertTrue(result["banner_present"])
        merged = read_json(self.tmp / "runs" / "merge-banner" / "qcc_results.json")
        self.assertEqual(merged[0]["banner"]["val"], "8431万")
        write_json(banner_file, {"n": "57", "val": "8431万", "keyno": "wrong"})
        with self.assertRaises(QccDataError):
            merge_banner_command(
                self.tmp, "merge-banner", rid=rec_id(1), keyno="key-1", banner_file=banner_file,
            )

    def test_banner_merge_accepts_page_capture_firm_and_null_banner(self):
        """2026-12-10 两请求模式：页面捕获文件同时带 firm 时补全公司数据；n 为 null 表示无横幅。"""
        name = "页面捕获离线有限公司"
        records = [record(1, name)]
        fields_file = self.tmp / "fields.json"
        records_file = self.tmp / "records.json"
        write_json(fields_file, fields_envelope())
        write_json(records_file, page(records))
        select_command(
            self.tmp, run_id="page-capture", date_iso="2026-12-10",
            fields_file=fields_file, records_file=records_file,
        )
        # searchOnly 采集：只有 keyno，没有 firm
        row = {"rid": rec_id(1), "idx": 1, "name": name, "selected_keyno": "key-1"}
        write_json(self.tmp / "runs" / "page-capture" / "qcc_state.json", [row])
        banner_file = self.tmp / "page.json"
        page_row = {
            "n": "999+", "val": "69亿", "keyno": "key-1",
            "firm": {"keyno": "key-1", "name": name, "clueSelf": 1074, "clueRelated": 1665},
        }
        write_json(banner_file, page_row)
        result = merge_banner_command(
            self.tmp, "page-capture", rid=rec_id(1), keyno="key-1", banner_file=banner_file,
        )
        self.assertTrue(result["banner_present"])
        self.assertTrue(result["firm_from_page"])
        merged = read_json(self.tmp / "runs" / "page-capture" / "qcc_results.json")
        self.assertEqual(merged[0]["firm"]["clueSelf"], 1074)
        self.assertEqual(merged[0]["banner"], {"n": "999+", "val": "69亿", "keyno": "key-1"})

        # n 为 null：页面确实没有估值，banner 记为 None 而不是空壳对象
        write_json(banner_file, {"n": None, "val": None, "keyno": "key-1", "firm": {"keyno": "key-1", "name": name}})
        result = merge_banner_command(
            self.tmp, "page-capture", rid=rec_id(1), keyno="key-1", banner_file=banner_file,
        )
        self.assertFalse(result["banner_present"])
        merged = read_json(self.tmp / "runs" / "page-capture" / "qcc_results.json")
        self.assertIsNone(merged[0]["banner"])

        # 页面捕获的 keyno 与绑定不一致时必须拒绝
        write_json(banner_file, {"n": "1", "val": "1万", "keyno": "wrong", "firm": {"keyno": "wrong", "name": name}})
        with self.assertRaises(QccDataError):
            merge_banner_command(
                self.tmp, "page-capture", rid=rec_id(1), keyno="key-1", banner_file=banner_file,
            )

    def test_banner_pending_lists_only_unmerged_bound_rows(self):
        """2026-12-09 限频续点：已 merge（含 null）算查过，未 merge 的精确绑定才待补。"""
        name = "精确绑定离线有限公司"
        records = [record(1, name)]
        fields_file = self.tmp / "fields.json"
        records_file = self.tmp / "records.json"
        write_json(fields_file, fields_envelope())
        write_json(records_file, page(records))
        select_command(
            self.tmp, run_id="banner-resume", date_iso="2026-11-26",
            fields_file=fields_file, records_file=records_file,
        )
        run_dir = self.tmp / "runs" / "banner-resume"
        rows = [
            {"rid": rec_id(1), "idx": 1, "name": name, "selected_keyno": "key-1",
             "firm": {"keyno": "key-1", "name": name}},
            {"rid": rec_id(2), "idx": 2, "name": name, "selected_keyno": "key-2",
             "firm": {"keyno": "key-2", "name": name}, "banner": None},
            {"rid": rec_id(3), "idx": 3, "name": name, "review_reason": "no_result"},
        ]
        write_json(run_dir / "qcc_state.json", rows)

        pending = banner_pending_command(self.tmp, "banner-resume")
        self.assertEqual(pending["pending_count"], 1)
        self.assertEqual(pending["pending"][0]["rid"], rec_id(1))
        self.assertEqual(pending["merged_count"], 1)      # banner:null 也是查过
        self.assertEqual(pending["not_bound_count"], 1)   # 未精确绑定不补横幅
        self.assertEqual(pending["next"], "collect pending banners then merge-banner each")
        self.assertTrue((run_dir / "banner-pending.json").is_file())

        banner_file = self.tmp / "banner.json"
        write_json(banner_file, {"n": "9", "val": "4300元", "keyno": "key-1"})
        merge_banner_command(
            self.tmp, "banner-resume", rid=rec_id(1), keyno="key-1", banner_file=banner_file,
        )
        done = banner_pending_command(self.tmp, "banner-resume")
        self.assertEqual(done["pending_count"], 0)
        self.assertEqual(done["next"], "normalize")

    def test_banner_pending_refuses_after_write_started(self):
        from spool.executor import StateError
        run_dir = self.tmp / "runs" / "banner-late"
        run_dir.mkdir(parents=True)
        write_json(run_dir / "manifest.json", {"run_id": "banner-late", "state": "rest_written"})
        with self.assertRaises(StateError):
            banner_pending_command(self.tmp, "banner-late")

    def test_notify_and_alert_dry_run_send_nothing(self):
        fake = FakeLark()
        alert = alert_command(self.tmp, "离线异常", dry_run=True, runner=fake)
        self.assertFalse(alert["sent"])
        self.assertEqual(fake.messages, [])

    def test_normalize_status_maps_kaiye_to_zaiye(self):
        # 2026-12-14：企查查只给「开业」时，旧逻辑判待复核=永久跳过，一天吃 3 家。
        opts = {"存续", "在业", "吊销", "注销", "迁出"}
        self.assertEqual(normalize_status("开业", opts), "在业")
        self.assertEqual(normalize_status("开业", {"存续", "注销"}), "存续")
        self.assertEqual(normalize_status("开业", {"注销", "吊销"}), None)
        # 既有前缀规则不受影响
        self.assertEqual(normalize_status("存续（在营、开业、在册）", opts), "存续")
        self.assertEqual(normalize_status("注销", opts), "注销")
        self.assertEqual(normalize_status("吊销，未注销", opts), "吊销")


class ArchiveTests(OfflineCase):
    """03·归档（已出池）：注销/吊销 出池，01 只留仍在窗口期内的企业。"""

    def archive_setup(self, name="退市离线有限公司", status="注销", run_id="archive-case"):
        source = load(FIX / "results" / "r21.json")
        source["name"] = name
        source["status"] = status
        records = [record(21, name, note="旧跟进\n注销(2025-05-21)")]
        source["rid"] = records[0]["record_id"]
        self.prepare(records, [source], run_id=run_id)
        fake = FakeLark(records=records)
        fake.run_dir = self.tmp / "runs" / run_id
        dry_run_command(self.tmp, run_id, runner=fake)
        write_one_command(self.tmp, run_id, live=True, runner=fake)
        write_rest_command(self.tmp, run_id, live=True, runner=fake)
        verify_command(self.tmp, run_id, runner=fake)
        return fake, records[0]["record_id"]

    def test_reason_gate_only_accepts_out_of_pool_statuses(self):
        self.assertEqual(archive_reason("注销"), "注销")
        self.assertEqual(archive_reason(["吊销"]), "吊销")
        self.assertIsNone(archive_reason("存续"))
        self.assertIsNone(archive_reason(""))
        with self.assertRaises(PayloadError):
            build_archive_fields({"债务人": "x"}, reason="存续", mmdd="12-21")

    def test_archive_fields_projection_keeps_twelve_columns(self):
        source = {
            "债务人": "退市离线有限公司",
            "案号": "票交所202610-91510107MA67BHU79A",
            "集团归属": "朗基地产集团",
            "信号明细": "A10(母集团重风险)x0.5^5d/60d=9.4 ×W0.5",
            "信号日期": "2026-11-06T00:00:00.000+08:00",
            "跟进记录": "旧\n⚠注销(2025-05-21)。窗口关闭停止深查",
            "窗口状态": ["已关闭"],
            "存续状态": ["注销"],
            "预估价值(亿)": 1.73,
            "价值档": ["T3(1~3亿)x1.3"],
        }
        fields = build_archive_fields(source, reason="注销", mmdd="12-21")
        self.assertEqual(set(fields), set(archive_fields_envelope_names()))
        self.assertEqual(fields["窗口状态"], "已关闭")
        self.assertEqual(fields["出池原因"], "注销")
        self.assertEqual(fields["信号日期"], "2026-11-06 00:00:00")
        self.assertIn("2025-05-21", fields["出池说明"])
        self.assertIn("x0.5^5d/60d", fields["信号明细"])  # ^ 不得被吞掉
        self.assertNotIn("预估价值(亿)", fields)
        self.assertNotIn("价值档", fields)

    def test_datetime_and_cancellation_helpers(self):
        self.assertEqual(normalize_datetime("2026-11-06T00:00:00.000+08:00"), "2026-11-06 00:00:00")
        self.assertEqual(normalize_datetime("2026-11-06"), "2026-11-06 00:00:00")
        self.assertIsNone(normalize_datetime(None))
        self.assertEqual(cancellation_date("⚠注销(2025-05-21)"), "2025-05-21")
        self.assertIsNone(cancellation_date("⚠吊销，未注销"))

    def test_delete_payload_is_strictly_bounded(self):
        validate_delete_payload({"record_id_list": ["recA", "recB"]})
        with self.assertRaises(PayloadError):
            validate_delete_payload({"record_id_list": []})
        with self.assertRaises(PayloadError):
            validate_delete_payload({"record_id_list": ["recA"], "extra": 1})
        with self.assertRaises(PayloadError):
            validate_delete_payload({"record_id_list": ["bad-id"]})
        with self.assertRaises(PayloadError):
            validate_delete_payload({"record_id_list": ["recA", "recA"]})
        with self.assertRaises(PayloadError):
            validate_delete_payload({"record_id_list": [f"rec{i}" for i in range(21)]})

    def test_create_payload_rejects_wrapped_fields(self):
        with self.assertRaises(PayloadError):
            validate_create_payload({"create_records": [{"fields": {"债务人": "x"}}]})
        with self.assertRaises(PayloadError):
            validate_create_payload({"create_records": [{"债务人": "x", "综合分": 1}]})
        with self.assertRaises(PayloadError):
            validate_create_payload({"create_records": [{"债务人": "  "}]})

    def test_archive_schema_detects_drifted_field(self):
        envelope = archive_fields_envelope()
        validate_archive_schema(envelope["data"]["fields"])
        broken = copy.deepcopy(envelope)
        for field in broken["data"]["fields"]:
            if field["name"] == "出池原因":
                field["options"] = [{"name": "注销"}]
        with self.assertRaises(SchemaError):
            validate_archive_schema(broken["data"]["fields"])

    def test_full_archive_cycle_creates_then_deletes(self):
        fake, rid = self.archive_setup()
        plan = archive_plan_command(self.tmp, "archive-case", runner=fake)
        self.assertEqual(plan["count"], 1)
        with self.assertRaises(StateError):
            archive_write_command(self.tmp, "archive-case", runner=fake)  # 必须 --live
        written = archive_write_command(self.tmp, "archive-case", live=True, runner=fake)
        self.assertEqual(written["created"], 1)
        self.assertTrue(all(row["ok"] for row in written["rows"]))
        self.assertEqual(len(fake.archive), 1)
        created = fake.archive[0]["fields"]
        self.assertEqual(created["出池原因"], "注销")
        self.assertEqual(created["债务人"], "退市离线有限公司")
        self.assertEqual(created["窗口状态"], "已关闭")
        purged = archive_purge_command(self.tmp, "archive-case", live=True, runner=fake)
        self.assertEqual(purged["deleted"], 1)
        self.assertNotIn(rid, fake.records)
        self.assertEqual(list(fake.deletes[0]), ["record_id_list"])
        manifest = read_json(self.tmp / "runs" / "archive-case" / "manifest.json")
        self.assertEqual(manifest["state"], "archive_done")

    def test_archive_skips_firms_already_in_archive(self):
        fake, rid = self.archive_setup()
        fake.archive.append({"record_id": "recARCHIVEOLD01", "fields": {
            "债务人": "退市离线有限公司", "出池原因": "注销"}})
        plan = archive_plan_command(self.tmp, "archive-case", runner=fake)
        self.assertEqual(plan["count"], 0)
        self.assertEqual(plan["plan"]["skipped"][0]["reason"], "already_in_archive")

    def test_archive_refuses_when_live_readback_disagrees(self):
        fake, rid = self.archive_setup()
        # 回读时把存续状态改回存续：说明写回值没生效，不能归档、更不能删
        fake.records[rid]["fields"]["存续状态"] = ["存续"]
        with self.assertRaises(ConflictError):
            archive_plan_command(self.tmp, "archive-case", runner=fake)
        self.assertEqual(fake.deletes, [])
        self.assertEqual(fake.creates, [])

    def test_archive_requires_a_sealed_run(self):
        records = [record(1, "未封存离线有限公司")]
        fields_file = self.tmp / "fields.json"
        records_file = self.tmp / "records.json"
        write_json(fields_file, fields_envelope())
        write_json(records_file, page(records))
        select_command(
            self.tmp, run_id="no-seal", date_iso="2026-11-26",
            fields_file=fields_file, records_file=records_file,
        )
        fake = FakeLark(records=records)
        with self.assertRaises(StateError):
            archive_plan_command(self.tmp, "no-seal", runner=fake)

    def test_purge_refuses_before_archive_write(self):
        fake, rid = self.archive_setup(run_id="purge-early")
        with self.assertRaises(StateError):
            archive_purge_command(self.tmp, "purge-early", live=True, runner=fake)
        self.assertEqual(fake.deletes, [])

    def test_out_of_pool_rids_picks_only_cancelled_and_revoked(self):
        payload = {
            "update_records": {
                "recA": {"存续状态": "注销"},
                "recB": {"存续状态": "吊销"},
                "recC": {"存续状态": "存续"},
                "recD": {"存续状态": ["注销"]},
                "recE": {},
            }
        }
        self.assertEqual(sorted(out_of_pool_rids(payload)), ["recA", "recB", "recD"])
        self.assertEqual(out_of_pool_rids({"update_records": {}}), [])
        self.assertEqual(out_of_pool_rids({}), [])

    def test_archive_gate_blocks_until_plan_is_closed(self):
        # 没有计划文件：本批无注销 → clean
        self.assertEqual(archive_gate(None)["status"], "pending")
        self.assertEqual(archive_gate({"creates": [], "skipped": []})["status"], "clean")
        # 有待建记录 → pending，且要报出企业名
        pending = archive_gate(
            {"creates": [{"rid": "recA", "name": "甲公司"}], "skipped": []}
        )
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["pending"], 1)
        self.assertIn("甲公司", pending["message"])
        # 全部已在 03 → done
        done = archive_gate(
            {"creates": [], "skipped": [{"rid": "recA", "name": None, "reason": "gone_from_pool"}]}
        )
        self.assertEqual(done["status"], "done")

    def test_notify_refuses_when_archive_pending(self):
        """本批查出注销却没归档，notify --live 必须拒绝，且一条消息都不发。"""
        fake, rid = self.archive_setup(run_id="gate-block")
        # 此时只做到 verify，还没跑 archive-plan；本批确实有一家注销
        fake.messages = []
        with self.assertRaises(StateError) as ctx:
            notify_command(self.tmp, "gate-block", live=True, runner=fake)
        self.assertIn("归档", str(ctx.exception))
        self.assertEqual(fake.messages, [], "归档未完成时不得发出成功通知")

    def test_notify_allows_after_archive_closed(self):
        """归档闭环后 notify 才放行。"""
        fake, rid = self.archive_setup(run_id="gate-pass")
        archive_plan_command(self.tmp, "gate-pass", runner=fake)
        archive_write_command(self.tmp, "gate-pass", live=True, runner=fake)
        archive_purge_command(self.tmp, "gate-pass", live=True, runner=fake)
        result = notify_command(self.tmp, "gate-pass", live=True, runner=fake)
        self.assertTrue(result["sent"])
        self.assertEqual(result.get("archive_gate", {}).get("status", "done"), "done")

    def test_reused_archive_full_flow_deletes_pool_row_and_rerun_notify_is_clean(self):
        """2026-12-23：企业已在 03 时，plan→write→purge 必须删掉 01，且通知重跑不误拦。"""
        fake, rid = self.archive_setup(run_id="reuse-flow")
        fake.archive.append({"record_id": "recARCHIVEOLD02", "fields": {
            "债务人": "退市离线有限公司", "出池原因": "注销"}})
        plan = archive_plan_command(self.tmp, "reuse-flow", runner=fake)
        self.assertEqual(plan["next"], "archive-write")
        archive_write_command(self.tmp, "reuse-flow", live=True, runner=fake)
        purged = archive_purge_command(self.tmp, "reuse-flow", live=True, runner=fake)
        self.assertEqual(purged["deleted"], 1)
        self.assertEqual(fake.creates, [], "已在 03 的企业不得重复建档")
        self.assertTrue(notify_command(self.tmp, "reuse-flow", live=True, runner=fake)["sent"])
        again = notify_command(self.tmp, "reuse-flow", dry_run=True, runner=fake)
        self.assertEqual(again["archive_gate"]["status"], "done")

    def test_purge_is_noop_after_archive_done(self):
        fake, rid = self.archive_setup(run_id="purge-twice")
        archive_plan_command(self.tmp, "purge-twice", runner=fake)
        archive_write_command(self.tmp, "purge-twice", live=True, runner=fake)
        archive_purge_command(self.tmp, "purge-twice", live=True, runner=fake)
        second = archive_purge_command(self.tmp, "purge-twice", live=True, runner=fake)
        self.assertTrue(second["ok"])
        self.assertEqual(second["deleted"], 0)

    def test_archive_gate_counts_union_of_creates_and_reused_deletes(self):
        plan = {
            "creates": [{"rid": "rec1", "name": "新建甲"}],
            "deletes": [
                {"rid": "rec1", "name": "新建甲"},
                {"rid": "rec2", "name": "复用乙", "reused_archive": True},
            ],
            "skipped": [{"rid": "rec2", "name": "复用乙", "reason": "already_in_archive"}],
        }
        gate = archive_gate(plan)
        self.assertEqual(gate["pending"], 2)
        self.assertIn("复用乙", gate["message"])

class AuditRegressionTests(OfflineCase):
    def test_archive_table_id_is_distinct_and_from_runtime(self):
        from spool import core as _core

        self.assertNotEqual(_core.ARCHIVE_TABLE_ID, "__TABLE_ARCHIVE_REMOVED__")
        self.assertNotEqual(_core.ARCHIVE_TABLE_ID, _core.TABLE_ID)

    def test_normalize_command_writes_full_iso_check_date_and_mmdd_note(self):
        source = load(FIX / "results" / "r21.json")
        rid = rec_id(21)
        source["rid"] = rid
        records = [record(21, source["name"], note="旧备注")]
        self.prepare(records, [source], run_id="iso-date-case")
        payload = read_json(self.tmp / "runs" / "iso-date-case" / "payload.json")
        fields = payload["update_records"][rid]
        self.assertEqual(fields["查核日期"], "2026-11-26")
        self.assertIn("11-26查核(DSH)", fields["跟进记录"])

    def test_build_summary_weights_dishonest_and_terminated_above_limited(self):
        from spool.core import build_summary

        preview = {
            "run_id": "r-rank",
            "batch_count": 2,
            "completed_count": 2,
            "review_count": 0,
            "rows": [
                {"name": "只限高公司", "status": "存续", "risk": {"zx": 0, "zhong": 0, "shi": 0, "xian": 4}},
                {"name": "失信终本公司", "status": "存续", "risk": {"zx": 0, "zhong": 2, "shi": 2, "xian": 0}},
            ],
        }
        summary = build_summary(preview, {"total_records": 2, "completed_records": 2})
        self.assertIn("风险Top：失信终本公司、只限高公司", summary)

    def test_get_current_tolerate_missing_catches_lark_process_error(self):
        from spool.executor import RunStore, _get_current

        store = RunStore(self.tmp, "missing-proc")
        store.run_dir.mkdir(parents=True, exist_ok=True)
        failing = lambda argv: types.SimpleNamespace(returncode=1, stdout="", stderr="record deleted")
        got = _get_current(
            store,
            [{"rid": rec_id(1), "name": "已删企业"}],
            dry_run=False,
            runner=failing,
            executable=None,
            tolerate_missing=True,
        )
        self.assertIsNone(got[rec_id(1)])

    def test_archive_plan_still_deletes_pool_row_when_already_in_archive(self):
        """2026-12-23 缺陷回归：同名企业已在 03 时，01 也必须进删除计划。

        旧实现只记 skipped、不产出 deletes，archive_gate 还判 done，
        于是主表记录永远删不掉，而日志显示归档已完成。
        """
        from spool.core import archive_gate, archive_plan

        schema = archive_fields_envelope()["data"]["fields"]
        payload = {"update_records": {"recA": {"存续状态": "注销"}}}
        current = {
            "recA": {
                "rid": "recA",
                "fields": {"债务人": "重复归档有限公司", "存续状态": "注销", "查核日期": "2026-12-23"},
            }
        }
        plan = archive_plan(
            payload, current, mmdd="12-23", archive_schema=schema,
            existing_names={"重复归档有限公司"},
        )
        self.assertEqual(plan["creates"], [])
        self.assertEqual([d["rid"] for d in plan["deletes"]], ["recA"])
        self.assertTrue(plan["deletes"][0]["reused_archive"])
        self.assertEqual(archive_gate(plan)["status"], "pending")

    def test_archive_gate_pending_until_purge_has_run(self):
        """03 建好但 01 未删时，闸门不得判 done。"""
        from spool.core import archive_gate

        plan = {"creates": [{"rid": "recA", "name": "甲"}], "deletes": [{"rid": "recA", "name": "甲"}]}
        self.assertEqual(archive_gate(plan)["status"], "pending")
        self.assertEqual(archive_gate({"creates": [], "deletes": [], "skipped": []})["status"], "clean")


def archive_fields_envelope_names():
    return [f["name"] for f in archive_fields_envelope()["data"]["fields"]]


if __name__ == "__main__":
    unittest.main(verbosity=2)
