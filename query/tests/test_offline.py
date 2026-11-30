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
    make_payload,
    parse_count,
    parse_estimate,
    records_from_page,
    select_batch,
    sha256_json,
    split_payload,
    sum_clues,
    validate_payload,
    validate_schema,
    value_tier,
)
from spool.executor import (  # noqa: E402
    StateError,
    alert_command,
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
    return json.loads(path.read_text(encoding="utf-8"))


def fields_envelope():
    return load(FIX / "fields_raw.json")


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


class FakeLark:
    """In-memory implementation of only the gateway's allowed commands."""

    def __init__(self, records=None, pages=None, corrupt_first_write=False):
        self.records = {r["record_id"]: copy.deepcopy(r) for r in (records or [])}
        self.pages = pages
        self.calls = []
        self.messages = []
        self.updates = []
        self.corrupt_first_write = corrupt_first_write

    def __call__(self, argv):
        self.calls.append(copy.deepcopy(argv))
        args = argv[1:]
        key = (args[0], args[1])
        assert "--profile" in args and args[args.index("--profile") + 1] == "claude-app"
        assert "--as" in args and args[args.index("--as") + 1] == "bot"
        if key == ("base", "+field-list"):
            return ok_envelope(fields_envelope()["data"])
        if key == ("base", "+record-list"):
            offset = int(args[args.index("--offset") + 1])
            assert self.pages is not None
            selected = self.pages[0 if offset == 0 else 1]
            return ok_envelope(selected["data"])
        if key == ("base", "+record-get"):
            rid = args[args.index("--record-id") + 1]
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

    def test_thresholds_lower_bounds_and_units(self):
        self.assertEqual([value_tier(v) for v in (10, 3, 1, 0.3, 0.299, 0, None)], [T1, T2, T3, T4, T5, T5, PENDING])
        self.assertEqual(parse_estimate("8431万")["value"], 0.8431)
        self.assertEqual(parse_estimate("11亿")["value"], 11.0)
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
    def test_select_full_pagination_reviews_then_fresh_20_and_iso(self):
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
        self.assertEqual([r["idx"] for r in selected[:3]], [203, 241, 257])
        self.assertEqual([r["idx"] for r in selected[-1:]], [274])
        self.assertEqual(manifest["selection"]["selected_review"], 2)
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
        self.assertEqual(message[message.index("--user-id") + 1], "ou_7ab581ba002c795220978c2b5e37f5c1")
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

    def test_notify_and_alert_dry_run_send_nothing(self):
        fake = FakeLark()
        alert = alert_command(self.tmp, "离线异常", dry_run=True, runner=fake)
        self.assertFalse(alert["sent"])
        self.assertEqual(fake.messages, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
