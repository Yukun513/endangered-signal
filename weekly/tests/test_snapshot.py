# -*- coding: utf-8 -*-
"""04 分数快照的离线测试。

不连网：全部用固定行数据，验证分数、排名、摘要、字段自检与批次幂等的判定逻辑。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from snapshot import backtest, core, run, writer  # noqa: E402


AS_OF = core.parse_as_of("2026-12-21")


def row(name, *, clues=100, val=10.0, jud="执x2；终x0；失x0；限x0",
        src="票交所·当期在榜", detail="A10(未披露(月榜202611))x0.5^5d/60d=9.4", window="可触达",
        signal="2026-12-01T00:00:00.000+08:00"):
    return {
        "债务人": name,
        "_rid": f"rec{abs(hash(name)) % 10**8:08d}",
        "财产线索数": clues,
        "预估价值(亿)": val,
        "司法标签": jud,
        "信号源": src,
        "信号明细": detail,
        "窗口状态": [window] if window else None,
        "信号日期": signal,
    }


class SnapshotCoreTests(unittest.TestCase):
    def test_parse_as_of_uses_midnight(self):
        got = core.parse_as_of("2026-12-21")
        self.assertEqual((got.hour, got.minute), (0, 0))
        # 取 00:00 才能让「当天查核」等于 0 天
        self.assertEqual(got.date(), dt.date(2026, 12, 21))

    def test_days_in_pool_reads_signal_date(self):
        self.assertEqual(core.days_in_pool(row("甲"), AS_OF), 20)
        self.assertIsNone(core.days_in_pool({"信号日期": None}, AS_OF))

    def test_percentile_interpolates(self):
        vals = [10.0, 20.0, 30.0, 40.0]
        self.assertEqual(core.percentile(vals, 0.0), 10.0)
        self.assertEqual(core.percentile(vals, 1.0), 40.0)
        self.assertEqual(core.percentile(vals, 0.5), 25.0)
        self.assertIsNone(core.percentile([], 0.5))

    def test_missing_opportunity_becomes_zero_and_is_flagged(self):
        """无线索无估值：机会分记 0，但必须在明细里标明，不能静默。"""
        item = core.score_one(row("乙", clues=None, val=None), AS_OF)
        self.assertEqual(item["opp"], 0.0)
        self.assertTrue(item["opp_missing"])
        self.assertIn("无资产线索", item["detail"])

    def test_has_value_is_not_flagged(self):
        item = core.score_one(row("丙"), AS_OF)
        self.assertFalse(item["opp_missing"])
        self.assertGreater(item["opp"], 0)

    def test_rank_is_deterministic_on_ties(self):
        """同分时按企业名稳定排序，保证两次跑结果一致。"""
        rows = [row("乙"), row("甲"), row("丙")]
        scored_a = core.rank_all([core.score_one(r, AS_OF) for r in rows])
        scored_b = core.rank_all([core.score_one(r, AS_OF) for r in reversed(rows)])
        self.assertEqual([x["name"] for x in scored_a], [x["name"] for x in scored_b])

    def test_rank_orders_by_total_desc(self):
        high = core.score_one(row("高", clues=900, val=900.0, jud="执x50；终x20；失x10；限x30"), AS_OF)
        low = core.score_one(row("低", clues=1, val=0.01, jud="执x0；终x0；失x0；限x0"), AS_OF)
        ranked = core.rank_all([low, high])
        self.assertEqual(ranked[0]["name"], "高")
        self.assertEqual(ranked[0]["rank"], 1)

    def test_summarize_counts_zero_opportunity(self):
        items = [
            core.score_one(row("甲"), AS_OF),
            core.score_one(row("乙", clues=None, val=None), AS_OF),
        ]
        stat = core.summarize(items)
        self.assertEqual(stat["count"], 2)
        self.assertEqual(stat["zero"], 1)
        self.assertIsNotNone(stat["median"])

    def test_detail_records_carry_batch_and_flags(self):
        items = core.rank_all([core.score_one(row("甲"), AS_OF)])
        recs = core.build_detail_records(
            items, batch="20261221", as_of=AS_OF,
            lineup_names={"甲"}, watch_names={"甲"},
        )
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertEqual(rec["记录类型"], "明细")
        self.assertEqual(rec["快照批次"], "20261221")
        self.assertTrue(rec["是否进周报名单"])
        self.assertTrue(rec["是否在观察区"])

    def test_summary_record_has_distribution_fields(self):
        items = core.rank_all([core.score_one(row("甲"), AS_OF)])
        rec = core.build_summary_record(items, batch="20261221", as_of=AS_OF)
        self.assertEqual(rec["记录类型"], "摘要")
        self.assertEqual(rec["在池总数"], 1)
        for key in ("分数均值", "分数中位数", "P25", "P75"):
            self.assertIn(key, rec)

    def test_gap_record_only_when_missing(self):
        clean = core.rank_all([core.score_one(row("甲"), AS_OF)])
        self.assertIsNone(core.build_gap_record(clean, batch="b", as_of=AS_OF))
        gapped = core.rank_all([core.score_one(row("乙", clues=None, val=None), AS_OF)])
        rec = core.build_gap_record(gapped, batch="b", as_of=AS_OF)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["记录类型"], "缺口")
        self.assertIn("机会分缺", rec["备注"])

    def test_validate_rejects_non_whitelisted_field(self):
        with self.assertRaises(ValueError):
            core.validate_records([{"记录类型": "明细", "企业名": "x", "乱写": 1}])

    def test_validate_rejects_bad_type(self):
        with self.assertRaises(ValueError):
            core.validate_records([{"记录类型": "明细", "企业名": "x", "风险分": "高"}])

    def test_validate_rejects_unknown_record_type(self):
        with self.assertRaises(ValueError):
            core.validate_records([{"记录类型": "汇总", "企业名": "x"}])

    def test_validate_requires_name_for_detail(self):
        with self.assertRaises(ValueError):
            core.validate_records([{"记录类型": "明细", "风险分": 1.0}])

    def test_validate_accepts_well_formed(self):
        core.validate_records([
            {"记录类型": "明细", "企业名": "甲", "风险分": 12.5, "机会分": 0.0,
             "是否进周报名单": True, "快照批次": "20261221"},
            {"记录类型": "摘要", "在池总数": 386, "零分家数": 9},
        ])

    def test_batch_id_is_yyyymmdd(self):
        self.assertEqual(core.snapshot_batch_id(AS_OF), "20261221")

    def test_column_rows_maps_by_field_name(self):
        """列式返回必须按字段名还原，不能按位置。"""
        env = {
            "data": {
                "data": [["甲", 12.5], ["乙", 8.0]],
                "fields": ["企业名", "风险分"],
                "record_id_list": ["rec1", "rec2"],
            }
        }
        rows = core.column_rows(env)
        self.assertEqual(rows[0]["企业名"], "甲")
        self.assertEqual(rows[1]["风险分"], 8.0)
        self.assertEqual(rows[0]["_rid"], "rec1")


class LineupTests(unittest.TestCase):
    """上榜名单必须从周报账本真实读取，读不到就留空，不猜。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _write(self, name, payload):
        ledger = os.path.join(self.tmp, "ledger")
        os.makedirs(ledger, exist_ok=True)
        with open(os.path.join(ledger, name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)

    def test_picks_latest_issue(self):
        self._write("w1.json", {"issue_date": "2026-12-10", "list_keys": ["甲"]})
        self._write("w2.json", {"issue_date": "2026-12-17", "list_keys": ["乙", "丙"]})
        names, issue = run.latest_lineup(self.tmp)
        self.assertEqual(issue, "2026-12-17")
        self.assertEqual(names, {"乙", "丙"})

    def test_missing_ledger_returns_empty(self):
        names, issue = run.latest_lineup(self.tmp)
        self.assertEqual(names, set())
        self.assertIsNone(issue)

    def test_broken_json_is_skipped(self):
        ledger = os.path.join(self.tmp, "ledger")
        os.makedirs(ledger, exist_ok=True)
        with open(os.path.join(ledger, "bad.json"), "w", encoding="utf-8") as fh:
            fh.write("{不是json")
        self._write("ok.json", {"issue_date": "2026-12-17", "list_keys": ["甲"]})
        names, issue = run.latest_lineup(self.tmp)
        self.assertEqual(issue, "2026-12-17")
        self.assertEqual(names, {"甲"})

    def test_lineup_marks_detail_rows(self):
        items = core.rank_all([
            core.score_one(row("甲"), AS_OF),
            core.score_one(row("乙"), AS_OF),
        ])
        recs = core.build_detail_records(
            items, batch="b", as_of=AS_OF, lineup_names={"甲"}
        )
        marked = {r["企业名"]: r["是否进周报名单"] for r in recs}
        self.assertTrue(marked["甲"])
        self.assertFalse(marked["乙"])


class WriterSpoolTests(unittest.TestCase):
    """请求体落盘位置：必须与 lark-cli 的 cwd 同盘同树。

    2026-12-22 踩坑：原来用 os.getcwd() 建临时目录，从别的目录调用会崩在
    「path is on mount 'C:', start on mount 'D:'」，或被 lark-cli 以
    「must be a relative path within the current directory」拒收。
    """

    def test_spool_dir_is_anchored_to_package_not_cwd(self):
        from snapshot import writer

        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(writer.__file__)))
        self.assertEqual(os.path.normcase(writer._SPOOL_DIR), os.path.normcase(pkg_root))

    def test_relative_body_path_stays_under_spool_dir_from_other_cwd(self):
        """模拟从 C 盘别的目录调用：算出的相对路径不得出现 ..，也不得跨盘报错。"""
        from snapshot import writer

        original = os.getcwd()
        other = tempfile.mkdtemp()
        try:
            os.chdir(other)
            fake = os.path.join(writer._SPOOL_DIR, ".snap-test", "body.json")
            rel = os.path.relpath(fake, writer._SPOOL_DIR)
            self.assertFalse(rel.startswith(".."), f"相对路径跑出了项目目录：{rel}")
            self.assertNotIn(":", rel)  # 不含盘符，lark-cli 才收
        finally:
            os.chdir(original)
            shutil.rmtree(other, ignore_errors=True)


class DeclaredFieldTests(unittest.TestCase):
    """表01 新增「基础分」「半衰期天」（2026-12-22）——只展示、不打分。

    为什么要专门测这条：表里基础分是 0~14 分数制，公式里的 base 是 0~1 系数。
    两者量纲不同，若有人图省事把 declare 的值直接塞进 risk_score 的 base**0.7，
    分数会爆到几百分而**不报任何错**。这里用红线测试锁住。
    """

    def test_declared_fields_are_read(self):
        from snapshot import scoring

        row = {"基础分": 10, "半衰期天": 180}
        self.assertEqual(scoring.declared_base(row), 10.0)
        self.assertEqual(scoring.declared_halflife(row), 180.0)

    def test_zero_is_a_valid_value_not_missing(self):
        """0 = 查过零命中，是真实结论；不能用 `if not v` 当成缺失。"""
        from snapshot import scoring

        self.assertEqual(scoring.declared_base({"基础分": 0}), 0.0)
        self.assertIsNone(scoring.declared_base({"基础分": None}))
        self.assertIsNone(scoring.declared_base({}))

    def test_list_wrapped_and_string_values_are_tolerated(self):
        """lark 读回的 number 可能被包成列表或字符串。"""
        from snapshot import scoring

        self.assertEqual(scoring.declared_base({"基础分": [14]}), 14.0)
        self.assertEqual(scoring.declared_base({"基础分": "10"}), 10.0)
        self.assertIsNone(scoring.declared_halflife({"半衰期天": 0}))

    def test_declared_fields_do_not_change_risk_score(self):
        """红线：填不填这两个字段，risk_score 必须一模一样。

        2026-12-22 定版：字段只做明文记录与人工核对，打分仍走 SRC_BASE。
        将来若真要接进公式，必须同时改这条测试并重算历史。
        """
        from snapshot import scoring

        base_row = {
            "信号源": "SRC票交所",
            "信号明细": "A10(票交所月榜未披露(月榜202611))x0.5^1d/60d≈9.9",
            "司法标签": "执x3；终x1；失x0；限x2",
            "财产线索数": 120,
            "预估价值(亿)": 8.5,
            "信号日期": "2026-12-01T00:00:00.000+08:00",
            "窗口状态": ["可触达"],
        }
        with_fields = dict(base_row, 基础分=10, 半衰期天=180)
        as_of = core.parse_as_of("2026-12-22")

        self.assertEqual(
            scoring.risk_score(base_row, as_of),
            scoring.risk_score(with_fields, as_of),
        )
        self.assertEqual(
            scoring.opp_score(base_row, as_of),
            scoring.opp_score(with_fields, as_of),
        )

    def test_field_coverage_counts(self):
        from snapshot import scoring

        rows = [
            {"基础分": 10, "半衰期天": 120},
            {"基础分": 0, "半衰期天": 365},
            {"基础分": 10},          # 缺半衰期
            {},                       # 都缺
        ]
        self.assertEqual(
            scoring.field_coverage(rows),
            {"total": 4, "filled": 2, "missing": 2},
        )

    def test_declared_mismatch_flags_wrong_field(self):
        """字段被人手改错时必须报出来，这是它存在的首要理由。"""
        from snapshot import scoring

        rows = [
            {"债务人": "甲", "信号明细": "A10(某信号)x0.5^1d/60d", "基础分": 10},
            {"债务人": "乙", "信号明细": "A14(某信号)x0.5^1d/60d", "基础分": 14},
            {"债务人": "丙", "信号明细": "Σ=0(全干净)", "基础分": 0},
            {"债务人": "丁", "信号明细": "A10(某信号)x0.5^1d/60d", "基础分": 12},
        ]
        bad = scoring.declared_mismatch(rows)
        self.assertEqual([x["name"] for x in bad], ["丁"])
        self.assertEqual(bad[0]["字段"], 12.0)
        self.assertEqual(bad[0]["明细"], 10)

    def test_partial_judicial_counts_are_treated_as_unknown(self):
        """2026-12-23 缺陷回归：四项只填一项且为 0，属「没查清」，不是「查清为零」。

        旧实现按缺失补 0 计算，风险分与四项全 0 完全相同，零司法闸门也照样放行。
        """
        from snapshot import scoring

        as_of = core.parse_as_of("2026-12-23")
        base = {"信号源": "SRC票交所", "信号日期": "2026-12-01", "窗口状态": "可触达"}
        all_zero = dict(base, 司法标签="执x0；终x0；失x0；限x0")
        partial = dict(base, 司法标签="执x0；终缺失；失缺失；限缺失")
        unknown = dict(base, 司法标签=None)

        self.assertEqual(scoring.judicial_coverage(all_zero["司法标签"]), 4)
        self.assertEqual(scoring.judicial_coverage(partial["司法标签"]), 1)
        # 部分缺失必须与「完全未查」同档，且不得等于「查清为零」
        self.assertNotEqual(
            scoring.risk_score(partial, as_of), scoring.risk_score(all_zero, as_of)
        )
        self.assertEqual(
            scoring.risk_score(partial, as_of), scoring.risk_score(unknown, as_of)
        )

    def test_partial_judicial_with_real_counts_keeps_active_risk(self):
        """缺项但已知计数 >0：有司法记录的事实成立，不能因缺项降级为未查。"""
        from snapshot import scoring

        as_of = core.parse_as_of("2026-12-23")
        base = {"信号源": "SRC票交所", "信号日期": "2026-12-01", "窗口状态": "可触达"}
        partial = dict(base, 司法标签="执x8；终缺失；失缺失；限缺失")
        unknown = dict(base, 司法标签=None)
        self.assertGreater(
            scoring.risk_score(partial, as_of), scoring.risk_score(unknown, as_of)
        )

    def test_group_member_is_marked_when_group_key_in_lineup(self):
        member = row("重庆百盐实业有限公司")
        member["集团归属"] = "白盐系"
        other = row("独立企业有限公司")
        other["集团归属"] = "独立企业"
        items = core.rank_all([core.score_one(member, AS_OF), core.score_one(other, AS_OF)])
        recs = core.build_detail_records(items, batch="20261222", as_of=AS_OF, lineup_names={"白盐系"})
        marked = {r["企业名"]: r["是否进周报名单"] for r in recs}
        self.assertTrue(marked["重庆百盐实业有限公司"])
        self.assertFalse(marked["独立企业有限公司"])


class BacktestAndPointInTimeTests(unittest.TestCase):
    """04 表历史回测与防未来信息泄漏测试。"""

    def test_latest_lineup_excludes_future_ledger_when_as_of_given(self):
        """2026-12-23 缺陷回归：回补历史快照不得读取未来的上榜名单。

        旧实现恒取 issue_date 最新的一期，等于把未来标签写进历史快照，
        回测的提前预警因此被高估。
        """
        tmp = tempfile.mkdtemp(prefix="ledger-")
        try:
            ledger_dir = os.path.join(tmp, "ledger")
            os.makedirs(ledger_dir)
            for name, issue, keys in (
                ("a.json", "2026-11-26", ["历史甲"]),
                ("b.json", "2026-12-17", ["未来乙"]),
            ):
                with open(os.path.join(ledger_dir, name), "w", encoding="utf-8") as fh:
                    json.dump(
                        {"issue_date": issue, "list_keys": keys, "watch_keys": keys},
                        fh,
                        ensure_ascii=False,
                    )
            names, issue = run.latest_lineup(tmp, as_of="2026-11-26")
            self.assertEqual(issue, "2026-11-26")
            self.assertEqual(names, {"历史甲"})

            # 不传 as_of 时仍取最新（原有行为不变）
            names_all, issue_all = run.latest_lineup(tmp)
            self.assertEqual(issue_all, "2026-12-17")
            self.assertEqual(names_all, {"未来乙"})

            # 回补日期早于任何账本 → 空集，宁缺勿假
            empty, none_issue = run.latest_lineup(tmp, as_of="2026-01-01")
            self.assertEqual(empty, set())
            self.assertIsNone(none_issue)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_latest_watch_respects_as_of_limit(self):
        tmp = tempfile.mkdtemp(prefix="ledger-w-")
        try:
            ledger_dir = os.path.join(tmp, "ledger")
            os.makedirs(ledger_dir)
            with open(os.path.join(ledger_dir, "x.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {"issue_date": "2026-12-17", "list_keys": [], "watch_keys": ["观察甲"]},
                    fh,
                    ensure_ascii=False,
                )
            self.assertEqual(run.latest_watch(tmp, as_of="2026-12-01"), set())
            self.assertEqual(run.latest_watch(tmp, as_of="2026-12-17"), {"观察甲"})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_score_one_freezes_point_in_time_fields_and_roundtrips(self):
        r = row(
            "成都甲公司",
            clues=120,
            val=15.0,
            jud="执x8；终x3；失x1；限x4",
            signal="2026-11-10T00:00:00.000+08:00",
        )
        r["统一社会信用代码"] = "91510100MA61234567"
        r["查核日期"] = "2026-12-15"
        r["欠税公告数"] = 4
        r["跟进记录"] = "12-15查核(DSH)：破产申请0。"
        item = core.score_one(r, AS_OF)
        recs = core.build_detail_records(
            core.rank_all([item]), batch="20261221", as_of=AS_OF, watch_names={"成都甲公司"}
        )
        rec = recs[0]
        self.assertEqual(rec["统一社会信用代码"], "91510100MA61234567")
        self.assertTrue(rec["是否在观察区"])
        parsed = core.parse_detail_snapshot(rec["构成明细"])
        self.assertEqual(parsed["signal_date"], "2026-11-10")
        self.assertEqual(parsed["check_date"], "2026-12-15")
        self.assertEqual(parsed["window"], "可触达")
        self.assertEqual(parsed["bankruptcy_count"], 0)
        self.assertEqual(parsed["tax_count"], 4)
        self.assertEqual(parsed["cross_count"], 2)
        self.assertAlmostEqual(parsed["total"], item["total"], places=2)

    def test_backtest_distinguishes_early_warning_post_hoc_leakage_and_missed(self):
        from snapshot import backtest

        snapshots = [
            # 正样本 A（真正提前预警）：2026-11-01 风险分 68，破产申请 0；2026-12-20 破产审查 → 提前 49 天
            {
                "记录类型": "明细",
                "快照日期": "2026-11-01T00:00:00+08:00",
                "企业名": "正样本提前公司",
                "统一社会信用代码": "91510100AAA",
                "风险分": 68.0,
                "排名": 5,
                "是否进周报名单": True,
                "构成明细": "综合65；窗口[可触达]；信号日2026-10-15；查核日2026-10-30；破产申请0",
            },
            # 正样本 B（事后信息匹配）：破产前快照未达阈值，破产审查后或已有破产申请才命中
            {
                "记录类型": "明细",
                "快照日期": "2026-11-01T00:00:00+08:00",
                "企业名": "事后匹配公司",
                "风险分": 30.0,
                "排名": 150,
                "是否进周报名单": False,
                "构成明细": "综合30；窗口[可触达]；信号日2026-10-15；破产申请0",
            },
            {
                "记录类型": "明细",
                "快照日期": "2026-12-01T00:00:00+08:00",
                "企业名": "事后匹配公司",
                "风险分": 75.0,
                "排名": 3,
                "是否进周报名单": False,
                "构成明细": "综合70；窗口[可触达]；信号日2026-10-15；破产申请1",
            },
            # 正样本 C（未来信息泄漏）：快照日期 2026-11-01 但信号日竟是 2026-12-01（未来时间戳）
            {
                "记录类型": "明细",
                "快照日期": "2026-11-01T00:00:00+08:00",
                "企业名": "泄漏样本公司",
                "风险分": 82.0,
                "排名": 1,
                "是否进周报名单": True,
                "构成明细": "综合80；窗口[可触达]；信号日2026-12-01；破产申请0",
            },
            # 负样本（对照组在池企业，未破产且未误报）
            {
                "记录类型": "明细",
                "快照日期": "2026-11-01T00:00:00+08:00",
                "企业名": "正常存续负样本",
                "风险分": 22.0,
                "排名": 200,
                "是否进周报名单": False,
                "构成明细": "综合20；窗口[可触达]；信号日2026-10-01；破产申请0",
            },
        ]
        events = [
            {"企业名": "更名后的提前公司", "统一社会信用代码": "91510100AAA", "破产事件日期": "2026-12-20", "事件类型": "预重整"},
            {"企业名": "事后匹配公司", "破产事件日期": "2026-12-15", "事件类型": "破产审查"},
            {"企业名": "泄漏样本公司", "破产事件日期": "2026-12-25", "事件类型": "破产清算"},
            {"企业名": "全程未进池公司", "破产事件日期": "2026-12-10", "事件类型": "破产重整"},
        ]

        report = backtest.run_backtest(snapshots, events, risk_threshold=60.0, top_k=20)
        by_name = {e["name"]: e for e in report["events"]}
        self.assertEqual(by_name["更名后的提前公司"]["outcome"], "true_early_warning")
        self.assertEqual(by_name["更名后的提前公司"]["lead_days"], 49)
        self.assertEqual(by_name["更名后的提前公司"]["trajectory"]["T-30d"], 68.0)
        self.assertEqual(by_name["事后匹配公司"]["outcome"], "post_hoc_match")
        self.assertEqual(by_name["泄漏样本公司"]["outcome"], "leakage_suspect")
        self.assertEqual(by_name["全程未进池公司"]["outcome"], "missed")
        self.assertEqual(report["counts"]["true_early_warning"], 1)
        self.assertEqual(report["counts"]["post_hoc_match"], 1)
        self.assertEqual(report["counts"]["leakage_suspect"], 1)
        self.assertEqual(report["counts"]["missed"], 1)
        self.assertEqual(report["cohort"]["negatives"], 1)
        self.assertEqual(report["metrics"]["early_recall"], 0.25)
        self.assertEqual(report["metrics"]["median_lead_days"], 49.0)

    def test_positive_with_uscc_is_not_counted_as_negative_by_name(self):
        """2026-12-23 缺陷回归：事件有 USCC、快照只有名称时，同一家企业曾被算两次。

        evaluate_event 能正确判 true_early_warning，但正样本键只有 USCC，
        该企业又以 NAME: 落进负样本池被当成误报，精确率被系统性低估。
        """
        snapshots = [
            {
                "记录类型": "明细",
                "企业名": "单键错配公司",
                "快照日期": "2026-12-01",
                "风险分": 90.0,
                "排名": 1,
                "是否进周报名单": False,
                "构成明细": "综合90；窗口[可触达]；信号日2026-11-01；查核日2026-12-01",
            },
            {
                "记录类型": "明细",
                "企业名": "真正干净公司",
                "快照日期": "2026-12-01",
                "风险分": 10.0,
                "排名": 2,
                "是否进周报名单": False,
                "构成明细": "综合10；窗口[可触达]；信号日2026-11-01；查核日2026-12-01",
            },
        ]
        events = [
            {
                "企业名": "单键错配公司",
                "统一社会信用代码": "91500000TEST000001",
                "破产事件日期": "2026-12-20",
                "事件类型": "破产审查",
            }
        ]
        report = backtest.run_backtest(snapshots, events, top_k=1)
        self.assertEqual(report["counts"]["true_early_warning"], 1)
        self.assertEqual(report["cohort"]["negatives"], 1)
        self.assertEqual(report["metrics"]["early_precision"], 1.0)

    def test_same_entity_appearing_with_and_without_uscc_is_not_double_counted(self):
        """同一企业两期快照（一期有 USCC、一期只有名称）在分母里只算一家。"""
        snapshots = [
            {
                "记录类型": "明细",
                "企业名": "跨期公司",
                "统一社会信用代码": "91500000CROSS001",
                "快照日期": "2026-11-24",
                "风险分": 30.0,
                "排名": 8,
                "是否进周报名单": False,
                "构成明细": "综合30；窗口[可触达]；信号日2026-11-01；查核日2026-11-24",
            },
            {
                "记录类型": "明细",
                "企业名": "跨期公司",
                "快照日期": "2026-12-01",
                "风险分": 35.0,
                "排名": 7,
                "是否进周报名单": False,
                "构成明细": "综合35；窗口[可触达]；信号日2026-11-01；查核日2026-12-01",
            },
        ]
        report = backtest.run_backtest(snapshots, [], top_k=20)
        self.assertEqual(report["cohort"]["universe_entities"], 1)

    def test_renamed_entity_is_merged_using_event_name_uscc_pair(self):
        """2026-12-23：旧快照只有旧名、新快照为新名+USCC、事件给出旧名+USCC → 只算一家。"""
        detail = "综合75；窗口[可触达]；信号日2026-10-01；查核日2026-11-01"
        snapshots = [
            {"记录类型": "明细", "企业名": "旧名公司", "快照日期": "2026-11-01",
             "风险分": 75.0, "排名": 1, "是否进周报名单": True, "构成明细": detail},
            {"记录类型": "明细", "企业名": "新名公司", "统一社会信用代码": "915000001",
             "快照日期": "2026-11-15", "风险分": 80.0, "排名": 1, "是否进周报名单": True,
             "构成明细": detail.replace("2026-11-01", "2026-11-15")},
        ]
        events = [{"企业名": "旧名公司", "统一社会信用代码": "915000001",
                   "破产事件日期": "2026-12-20", "事件类型": "破产审查"}]
        report = backtest.run_backtest(snapshots, events, top_k=1)
        self.assertEqual(report["cohort"]["universe_entities"], 1)
        self.assertEqual(report["cohort"]["negatives"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
