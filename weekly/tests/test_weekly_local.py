# -*- coding: utf-8 -*-
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import weekly_local as wl  # noqa: E402


AS_OF = wl.parse_as_of("2026-11-26T16:00:00+08:00")
FIXTURE = ROOT / "fixtures" / "synthetic_pool.json"


def fixture_records():
    return wl.load_fixture([FIXTURE])


def _state_fingerprint(root: Path):
    """目录内所有文件的相对路径+大小+mtime，用于证明 dry-run 未触碰状态。"""
    if not root.exists():
        return None
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size, int(p.stat().st_mtime_ns))
        for p in root.rglob("*")
        if p.is_file()
    )


class FakeLark:
    """只模拟进程返回，不访问网络，不写 Base、文档或消息。"""

    def __init__(self, records, grant="granted"):
        self.records = records
        self.grant = grant
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        service, operation = argv[3], argv[4]
        if (service, operation) == ("base", "+record-list"):
            payload = {
                "ok": True,
                "identity": "user",
                "data": {
                    "items": [
                        {"record_id": r.get("record_id", f"rec_{i}"), "fields": r}
                        for i, r in enumerate(self.records)
                    ],
                    "has_more": False,
                },
            }
        elif (service, operation) == ("docs", "+create"):
            content_arg = argv[argv.index("--content") + 1]
            self.created_xml = (Path(kwargs["cwd"]) / content_arg[1:]).read_text(encoding="utf-8")
            payload = {
                "ok": True,
                "identity": "bot",
                "data": {
                    "document": {
                        "document_id": "docx_fake",
                        "revision_id": 1,
                        "url": "https://example.feishu.cn/docx/docx_fake",
                    },
                    "permission_grant": {"status": self.grant, "perm": "full_access"},
                },
            }
        elif (service, operation) == ("im", "+messages-send"):
            payload = {
                "ok": True,
                "identity": "bot",
                "data": {"message_id": "om_fake", "chat_id": "oc_fake_p2p"},
            }
        else:
            raise AssertionError(f"unexpected command: {argv}")
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload, ensure_ascii=False), stderr="")


class WeeklyLocalTests(unittest.TestCase):
    def setUp(self):
        self.test_root = (ROOT / "tests" / ".tmp").resolve()
        self.tmp = (self.test_root / self._testMethodName).resolve()
        if self.tmp.exists():
            if self.test_root not in self.tmp.parents:
                raise RuntimeError("unsafe test cleanup target")
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True)
        self.state = self.tmp / "state"
        self.cfg = wl.Config(state_dir=self.state)

    def tearDown(self):
        if self.tmp.exists():
            if self.test_root not in self.tmp.parents:
                raise RuntimeError("unsafe test cleanup target")
            shutil.rmtree(self.tmp)

    def test_week_number_and_same_week_run_id_do_not_increment(self):
        self.assertEqual(wl.week_no(wl.parse_as_of("2026-10-24T00:00:00+08:00")), 1)
        self.assertEqual(wl.week_no(wl.parse_as_of("2026-10-30T23:59:00+08:00")), 1)
        self.assertEqual(wl.week_no(wl.parse_as_of("2026-10-31T00:00:00+08:00")), 2)
        self.assertEqual(wl.week_no(wl.parse_as_of("2026-12-03T16:00:00+08:00")), 6)
        first = wl.make_run_id(wl.parse_as_of("2026-11-26T16:00:00+08:00"))
        refresh = wl.make_run_id(wl.parse_as_of("2026-11-27T10:00:00+08:00"))
        self.assertEqual(first, refresh)
        self.assertEqual(first[2], "signal-w5-2026-11-26")
        self.assertLessEqual(len(first[2]), 50)

    def test_decay_and_three_axis_sort(self):
        records = fixture_records()
        by_id = {r["record_id"]: r for r in records}
        alpha = by_id["rec_alpha"]
        self.assertEqual(wl.decayed_score(alpha, AS_OF), 9.8)
        ordered = sorted(
            [by_id["rec_beta"], by_id["rec_alpha"]],
            key=lambda r: wl.rank_record(r, AS_OF),
            reverse=True,
        )
        self.assertEqual([r["record_id"] for r in ordered], ["rec_alpha", "rec_beta"])
        older = copy.deepcopy(alpha)
        older["信号日期"] = "2026-11-01"
        self.assertLess(wl.decayed_score(older, AS_OF), wl.decayed_score(alpha, AS_OF))

    def test_flagged_excluded_and_put_in_observation(self):
        report = wl.build_report(fixture_records(), AS_OF)
        self.assertNotIn("成都存疑投资有限公司", [c["qcc_name"] for c in report.candidates])
        self.assertIn("成都存疑投资有限公司", [o["name"] for o in report.observations])
        self.assertEqual(report.flagged[0]["name"], "成都存疑投资有限公司")

    def test_group_merge_override_and_own_signal_priority(self):
        report = wl.build_report(fixture_records(), AS_OF)
        langji = next(c for c in report.candidates if c["key"] == "朗基系")
        self.assertTrue(langji["manual_snapshot"])
        self.assertIn("2026-11-18 人工快照", report.xml if report.xml else wl.render_xml(report))
        own = next(c for c in report.candidates if c["key"] == "成都空港一心湖建设有限公司")
        self.assertEqual(own["kind"], "single")
        airport_watch = next(o for o in report.observations if o["name"] == "空港系")
        self.assertIn("除成都空港一心湖建设有限公司自身商票在榜外", airport_watch["text"])
        self.assertNotIn("成都空港城市服务有限公司", [c["qcc_name"] for c in report.candidates])

    def test_caps_display_and_conservative_sort_value(self):
        record = next(r for r in fixture_records() if r["record_id"] == "rec_cap")
        self.assertEqual(wl.estimate_for_sort(record), 10.0)
        self.assertIn("财产线索999+条", wl.asset_text(record))
        self.assertIn("预估9999+亿", wl.asset_text(record))
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        self.assertIn("9999+ 亿均按企查查免费页封顶展示口径", report.xml)

    def test_no_clue_and_ingest_do_not_take_recommendation_rows(self):
        report = wl.build_report(fixture_records(), AS_OF)
        names = [c["qcc_name"] for c in report.candidates]
        self.assertNotIn("成都无线索商贸有限公司", names)
        self.assertNotIn("成都新入池未查核有限公司", names)
        self.assertIn("成都无线索商贸有限公司", [o["name"] for o in report.observations])

    def test_xml_layout_five_columns_links_details_and_folded_appendix(self):
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        root = wl.ET.fromstring("<root>" + report.xml + "</root>")
        self.assertEqual(len(root.findall("callout")), 3)
        self.assertEqual(len(root.findall("table/thead/tr/th")), 5)
        self.assertEqual(len(root.findall("table/tbody/tr")), len(report.candidates))
        self.assertEqual(len(root.findall("table/tbody/tr/td/p/a")), len(report.candidates))
        self.assertTrue(all(a.get("href", "").startswith("https://www.qcc.com/") for a in root.findall("table/tbody/tr/td/p/a")))
        self.assertIn("名单详情（逐家展开）", report.xml)
        self.assertIn('<h2 folded="true">附录</h2>', report.xml)
        appendix = report.xml.split('<h2 folded="true">附录</h2>', 1)[1]
        self.assertNotIn("<h3>", appendix)
        self.assertIn("<bookmark", appendix)
        self.assertNotIn("<h1>", report.xml)
        self.assertIn("2026-11-18 人工快照，非实时事实，必须复核", report.xml)

    def test_reference_revision37_structure_contract(self):
        reference_doc = json.loads((ROOT / "fixtures" / "reference_weekly.json").read_text(encoding="utf-8"))
        self.assertEqual(reference_doc["data"]["document"]["revision_id"], 37)
        reference = wl.ET.fromstring("<root>" + reference_doc["data"]["document"]["content"] + "</root>")
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        generated = wl.ET.fromstring("<root>" + report.xml + "</root>")
        expected_prefix = ["title", "p", "callout", "callout", "h2", "ol", "h2", "table", "p", "callout", "h2"]
        self.assertEqual([e.tag for e in list(reference)[:11]], expected_prefix)
        self.assertEqual([e.tag for e in list(generated)[:11]], expected_prefix)
        expected_callouts = [
            ("📌", "rgb(240,244,255)", "rgb(130,167,252)"),
            ("📊", "rgb(240,251,239)", "rgb(142,224,133)"),
            ("👀", "rgb(254,255,240)", "rgb(255,242,88)"),
        ]
        for root in (reference, generated):
            self.assertEqual(
                [(c.get("emoji"), c.get("background-color"), c.get("border-color")) for c in root.findall("callout")],
                expected_callouts,
            )
            self.assertEqual([c.get("width") for c in root.findall("table/colgroup/col")], ["150", "235", "200", "150", "85"])
            self.assertTrue(all(th.get("vertical-align") == "top" and th.find("p") is not None for th in root.findall("table/thead/tr/th")))
            self.assertTrue(all(td.get("vertical-align") == "middle" and td.find("p") is not None for td in root.findall("table/tbody/tr/td")))
            details = next(h for h in root.findall("h2") if h.text == "名单详情（逐家展开）")
            self.assertEqual(details.get("folded"), "true")
            appendix = next(h for h in root.findall("h2") if h.text == "附录")
            self.assertEqual(appendix.get("folded"), "true")
            for heading in root.findall("h3"):
                self.assertEqual(heading.get("folded"), "true")
            self.assertIsNotNone(root.findall("callout")[2].find("ul"))
            self.assertEqual(len(root.findall("callout")[1].findall("p/b")), 5)
        self.assertIn("（11-24 企查查复核确认现存状态）", generated.find("p").text)
        self.assertIn("<b>朗基系</b>（成员2家）", report.xml)
        self.assertIn(">朗基恒兴</a>", report.xml)
        self.assertIn("1. 朗基系", report.xml)
        self.assertIn("（空港系成员）", report.xml)
        self.assertIn('<h3 folded="true">附录H 人工快照复核</h3>', report.xml)

    def test_list_changes_names_new_and_dropped_but_not_resident(self):
        report = wl.finalize_report(
            wl.build_report(
                fixture_records(),
                AS_OF,
                history={"4": ["朗基系", "已退出企业甲"]},
            )
        )
        changes = report.list_changes
        self.assertTrue(changes["baseline"])
        self.assertNotIn("朗基系", changes["new"])
        self.assertIn("已退出企业甲", changes["dropped"])
        self.assertIn("名单变动", report.xml)
        self.assertIn("移出 已退出企业甲", report.xml)
        self.assertIn("常驻行不重复点名", report.xml)

    def test_unchanged_news_items_are_suppressed_next_week(self):
        first = wl.build_report(fixture_records(), AS_OF)
        self.assertTrue(first.news_items)
        second = wl.finalize_report(
            wl.build_report(
                fixture_records(),
                AS_OF,
                history={"4": ["朗基系"]},
                news_history={"4": dict(first.news_items)},
            )
        )
        self.assertIn("review_scale", second.suppressed_news)
        self.assertIn("exclusion", second.suppressed_news)
        self.assertNotIn("近7天查核日期", second.xml)
        self.assertNotIn("存疑排除", second.xml)
        # 优先关注与名单变动属于必报项，不因重复而省略。
        self.assertIn("优先关注", second.xml)
        self.assertIn("名单变动", second.xml)

    def test_stale_evidence_compressed_when_consecutive_and_unchanged(self):
        first = wl.build_report(fixture_records(), AS_OF)
        langji = next(c for c in first.candidates if c["key"] == "朗基系")
        evidence = langji["evidence_short"]
        second = wl.build_report(
            fixture_records(),
            AS_OF,
            history={"4": ["朗基系"]},
            evidence_history={"4": {"朗基系": evidence}},
        )
        langji2 = next(c for c in second.candidates if c["key"] == "朗基系")
        self.assertEqual(int(langji2["streak"]), 2)
        self.assertEqual(langji2["evidence_short"], wl.STALE_EVIDENCE_NOTE)
        self.assertEqual(second.stale_rows, 1)
        self.assertIn("证据同上期", wl.render_xml(second))

    def test_changed_evidence_is_not_compressed(self):
        first = wl.build_report(fixture_records(), AS_OF)
        langji = next(c for c in first.candidates if c["key"] == "朗基系")
        second = wl.build_report(
            fixture_records(),
            AS_OF,
            history={"4": ["朗基系"]},
            evidence_history={"4": {"朗基系": "上期完全不同的证据文本"}},
        )
        langji2 = next(c for c in second.candidates if c["key"] == "朗基系")
        self.assertEqual(langji2["evidence_short"], langji["evidence_short"])
        self.assertEqual(second.stale_rows, 0)

    def test_recent_seven_days_and_no_empty_report_preview(self):
        records = fixture_records()
        for record in records:
            record["查核日期"] = "11-19"  # 与 11-26 相隔 7 天，不在当天+此前6天窗口内。
        self.assertEqual(wl.recent_review_dates(records, AS_OF), [])
        result = wl.dry_run_report(self.cfg, AS_OF, fixture_paths=[FIXTURE])
        self.assertEqual(result["report_kind"], "weekly_report")
        stale_fixture = self.tmp / "stale.json"
        stale_fixture.write_text(json.dumps({"records": records}, ensure_ascii=False), encoding="utf-8")
        state = self.tmp / "must_not_exist"
        result = wl.dry_run_report(wl.Config(state_dir=state), AS_OF, fixture_paths=[stale_fixture])
        self.assertEqual(result["report_kind"], "collection_not_run_reminder")
        self.assertIn("采集层本周未跑", result["summary_preview"])
        self.assertNotIn("xml", result)
        self.assertFalse(any(c["stage"] == "docs_create_planned" for c in result["commands"]))
        self.assertFalse(state.exists())

    def test_offline_dry_run_has_no_process_or_state_writes(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("offline fixture 不得调用 lark 子进程")

        state = self.tmp / "must_not_exist"
        # 真实运行后生产 state 会合法存在：断言“dry-run 不改变它”，
        # 而不是断言“它不存在”，否则测试依赖机器历史状态。
        prod_state = ROOT / "state"
        before = _state_fingerprint(prod_state)
        result = wl.dry_run_report(
            wl.Config(state_dir=state),
            AS_OF,
            fixture_paths=[FIXTURE],
            process_runner=forbidden,
        )
        self.assertEqual(result["mode"], "offline_fixture")
        self.assertIn("<title>", result["xml"])
        self.assertTrue(result["summary_preview"])
        self.assertEqual(result["intended_identity"]["dm"], "bot")
        self.assertEqual(result["intended_identity"]["open_id"], wl.OPEN_ID)
        self.assertFalse(state.exists())
        self.assertEqual(before, _state_fingerprint(prod_state))

    def test_online_dry_run_allows_only_reads_and_prints_actual_argv(self):
        fake = FakeLark(fixture_records())
        state = self.tmp / "must_not_exist"
        result = wl.dry_run_report(
            wl.Config(state_dir=state),
            AS_OF,
            online=True,
            process_runner=fake,
        )
        base_commands = [c for c in result["commands"] if c["stage"] == "base_record_list"]
        self.assertTrue(base_commands[0]["executed"])
        self.assertEqual(base_commands[0]["argv"][1:3], ["--profile", "claude-app"])
        self.assertIn("--as", base_commands[0]["argv"])
        self.assertEqual(base_commands[0]["argv"][base_commands[0]["argv"].index("--as") + 1], "user")
        self.assertFalse(state.exists())
        for forbidden in (
            ["docs", "+create", "--content", "@x.xml", "--as", "bot"],
            ["im", "+messages-send", "--user-id", wl.OPEN_ID, "--text", "x", "--as", "bot", "--idempotency-key", "x"],
            ["base", "+record-batch-update", "--json", "{}", "--as", "user"],
        ):
            with self.assertRaises(wl.LarkPolicyError):
                wl.run_lark(forbidden, self.cfg, online_readonly=True, process_runner=fake)

    def test_run_lark_checks_exit_code_ok_and_profile(self):
        def bad_exit(*args, **kwargs):
            return SimpleNamespace(returncode=1, stdout='{"ok":true}', stderr="")

        def bad_ok(*args, **kwargs):
            return SimpleNamespace(returncode=0, stdout='{"ok":false}', stderr="")

        for runner in (bad_exit, bad_ok):
            with self.assertRaises(wl.LarkResultError):
                wl.run_lark(wl.base_args(self.cfg), self.cfg, online_readonly=True, process_runner=runner)
        with self.assertRaises(wl.LarkPolicyError):
            wl.run_lark([*wl.base_args(self.cfg), "--profile", "other"], self.cfg, online_readonly=True)

    def test_execute_repeat_sends_again_but_history_committed_once(self):
        """本期已发送过也可重复发送：再建文档、再发私聊，但三份历史只认第一次。"""
        fake = FakeLark(fixture_records())
        first = wl.execute_weekly(self.cfg, AS_OF, process_runner=fake)
        self.assertEqual(first["result"], "weekly_report_sent")
        second = wl.execute_weekly(self.cfg, AS_OF, process_runner=fake)
        self.assertEqual(second["result"], "weekly_report_sent")
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "docs"), 2)
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "im"), 2)
        keys = [c[c.index("--idempotency-key") + 1] for c in fake.calls if c[3] == "im"]
        self.assertEqual(keys[0], "signal-w5-2026-11-26")
        self.assertNotEqual(keys[0], keys[1])
        ledgers = sorted(p.name for p in (self.state / "ledger").glob("*.json"))
        self.assertEqual(ledgers, ["signal-w5-2026-11-26--r2.json", "signal-w5-2026-11-26.json"])
        ledger = json.loads((self.state / "ledger" / "signal-w5-2026-11-26.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [h["stage"] for h in ledger["history"]],
            ["fetched", "rendered", "doc_created", "permission_granted", "dm_sent"],
        )
        history = json.loads((self.state / "list_history.json").read_text(encoding="utf-8"))
        self.assertEqual(list(history), ["5"])
        dm = next(c for c in fake.calls if c[3] == "im")
        self.assertEqual(dm[dm.index("--idempotency-key") + 1], "signal-w5-2026-11-26")
        self.assertIn("--user-id", dm)
        self.assertNotIn("--chat-id", dm)
        self.assertNotIn("--msg-type", dm)

    def test_adhoc_run_does_not_consume_the_scheduled_week(self):
        """界面上的「立即运行」是一过性动作：独立账本、不写三份历史、不占用当周。"""
        adhoc_at = wl.parse_as_of("2026-11-26T14:51:00+08:00")
        self.assertEqual(wl.resolve_trigger(adhoc_at), "adhoc")
        fake = FakeLark(fixture_records())
        first = wl.execute_weekly(self.cfg, adhoc_at, process_runner=fake)
        self.assertEqual(first["result"], "weekly_report_sent")
        self.assertEqual(first["trigger"], "adhoc")
        # 独立账本存在，计划账本不存在，三份历史均未生成
        ledgers = sorted(p.name for p in (self.state / "ledger").glob("*.json"))
        self.assertTrue(any("--adhoc-" in name for name in ledgers), ledgers)
        self.assertNotIn("signal-w5-2026-11-26.json", ledgers)
        self.assertFalse((self.state / "list_history.json").exists())
        self.assertFalse((self.state / "evidence_history.json").exists())
        self.assertFalse((self.state / "news_history.json").exists())

        # 计划时点（周四 16:00）随后仍会正常发送，不被一次性运行顶掉
        scheduled_at = wl.parse_as_of("2026-11-26T16:00:00+08:00")
        self.assertEqual(wl.resolve_trigger(scheduled_at), "scheduled")
        fake2 = FakeLark(fixture_records())
        second = wl.execute_weekly(self.cfg, scheduled_at, process_runner=fake2)
        self.assertEqual(second["result"], "weekly_report_sent")
        self.assertEqual(second["trigger"], "scheduled")
        self.assertTrue((self.state / "ledger" / "signal-w5-2026-11-26.json").exists())
        self.assertTrue((self.state / "list_history.json").exists())

    def test_adhoc_repeat_always_produces_a_new_report(self):
        """同一时刻连点「立即运行」也必须各出一次稿：账本与私聊幂等键都不同。"""
        adhoc_at = wl.parse_as_of("2026-11-26T14:51:00+08:00")
        fake = FakeLark(fixture_records())
        first = wl.execute_weekly(self.cfg, adhoc_at, process_runner=fake)
        second = wl.execute_weekly(self.cfg, adhoc_at, process_runner=fake)
        self.assertEqual(first["result"], "weekly_report_sent")
        self.assertEqual(second["result"], "weekly_report_sent")
        self.assertEqual(len([c for c in fake.calls if c[3] == "docs"]), 2)
        keys = [
            c[c.index("--idempotency-key") + 1] for c in fake.calls if c[3] == "im"
        ]
        self.assertEqual(len(keys), 2)
        self.assertNotEqual(keys[0], keys[1])
        ledgers = sorted(p.name for p in (self.state / "ledger").glob("*.json"))
        self.assertEqual(len(ledgers), 2, ledgers)
        self.assertNotIn("signal-w5-2026-11-26.json", ledgers)
        self.assertFalse((self.state / "list_history.json").exists())

    def test_trigger_can_be_forced_but_defaults_by_clock(self):
        self.assertEqual(wl.resolve_trigger(wl.parse_as_of("2026-11-26T16:00:00+08:00")), "scheduled")
        self.assertEqual(wl.resolve_trigger(wl.parse_as_of("2026-11-26T15:45:00+08:00")), "scheduled")
        self.assertEqual(wl.resolve_trigger(wl.parse_as_of("2026-11-26T14:51:00+08:00")), "adhoc")
        self.assertEqual(wl.resolve_trigger(wl.parse_as_of("2026-12-03T17:30:00+08:00")), "adhoc")
        self.assertEqual(
            wl.resolve_trigger(wl.parse_as_of("2026-11-26T14:51:00+08:00"), "scheduled"), "scheduled"
        )
        self.assertEqual(
            wl.resolve_trigger(wl.parse_as_of("2026-11-26T16:00:00+08:00"), "adhoc"), "adhoc"
        )

    def test_resume_from_rendered_does_not_refetch_or_rerender(self):
        fake = FakeLark(fixture_records())
        wl.execute_weekly(self.cfg, AS_OF, process_runner=fake)
        # 单独构造 permission_granted 状态，验证恢复只补发同一 run_id 的私聊。
        fake2 = FakeLark(fixture_records())
        ledger_path = self.state / "ledger" / "signal-w5-2026-11-26.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        ledger["status"] = "permission_granted"
        ledger["history"] = ledger["history"][:-1]
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
        wl.execute_weekly(self.cfg, AS_OF, process_runner=fake2)
        self.assertEqual([c[3] for c in fake2.calls], ["im"])

    def test_permission_grant_failure_stops_and_resume_never_recreates(self):
        fake = FakeLark(fixture_records(), grant="failed")
        with self.assertRaises(wl.PermissionGrantError) as caught:
            wl.execute_weekly(self.cfg, AS_OF, process_runner=fake)
        self.assertNotIn("可查看", str(caught.exception))
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "docs"), 1)
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "im"), 0)
        ledger = json.loads((self.state / "ledger" / "signal-w5-2026-11-26.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["status"], "doc_created")
        with self.assertRaises(wl.PermissionGrantError):
            wl.execute_weekly(self.cfg, AS_OF, process_runner=fake)
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "docs"), 1)
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "im"), 0)

    def test_no_review_execute_only_dm_reminder(self):
        records = fixture_records()
        for record in records:
            record["查核日期"] = "11-01"
        fake = FakeLark(records)
        result = wl.execute_weekly(self.cfg, AS_OF, process_runner=fake)
        self.assertEqual(result["result"], "collection_not_run_reminder_sent")
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "docs"), 0)
        self.assertEqual(sum(1 for c in fake.calls if c[3] == "im"), 1)
        self.assertFalse(list((self.state / "artifacts").glob("*.xml")))
        ledger = json.loads((self.state / "ledger" / "signal-w5-2026-11-26.json").read_text(encoding="utf-8"))
        self.assertEqual([h["stage"] for h in ledger["history"]], ["fetched", "dm_sent"])

    def test_uncertain_doc_create_result_never_blindly_recreates(self):
        normal = FakeLark(fixture_records())

        def interrupted(argv, **kwargs):
            if argv[3] == "docs":
                normal.calls.append(list(argv))
                return SimpleNamespace(returncode=0, stdout="not-json", stderr="")
            return normal(argv, **kwargs)

        with self.assertRaises(wl.LarkResultError):
            wl.execute_weekly(self.cfg, AS_OF, process_runner=interrupted)
        self.assertEqual(sum(1 for c in normal.calls if c[3] == "docs"), 1)
        ledger = json.loads((self.state / "ledger" / "signal-w5-2026-11-26.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["status"], "rendered")
        self.assertTrue(ledger["doc_create_attempted"])
        with self.assertRaisesRegex(wl.WeeklyError, "避免重复文档"):
            wl.execute_weekly(self.cfg, AS_OF, process_runner=interrupted)
        self.assertEqual(sum(1 for c in normal.calls if c[3] == "docs"), 1)
        self.assertEqual(sum(1 for c in normal.calls if c[3] == "im"), 0)

    def test_resume_doc_created_with_granted_permission_only_sends_dm(self):
        failed = FakeLark(fixture_records(), grant="failed")
        with self.assertRaises(wl.PermissionGrantError):
            wl.execute_weekly(self.cfg, AS_OF, process_runner=failed)
        ledger_path = self.state / "ledger" / "signal-w5-2026-11-26.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(ledger["status"], "doc_created")
        # 模拟人工确认授权已补好；runner 只能沿用既有 document_id，不能再建文档。
        ledger["permission_grant"]["status"] = "granted"
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
        resumed = FakeLark(fixture_records())
        result = wl.execute_weekly(self.cfg, AS_OF, process_runner=resumed)
        self.assertEqual(result["result"], "weekly_report_sent")
        self.assertEqual([c[3] for c in resumed.calls], ["im"])
        self.assertEqual(sum(1 for c in failed.calls if c[3] == "docs"), 1)

    def test_dry_run_preserves_preexisting_state_byte_for_byte(self):
        ledger_dir = self.state / "ledger"
        ledger_dir.mkdir(parents=True)
        files = {
            self.state / "list_history.json": b'{"4":["old"]}\n',
            ledger_dir / "old.json": b'{"status":"dm_sent"}\n',
            self.state / "send_status.json": b'{"last":"old"}\n',
        }
        for path, content in files.items():
            path.write_bytes(content)
        wl.dry_run_report(self.cfg, AS_OF, fixture_paths=[FIXTURE])
        wl.dry_run_report(self.cfg, AS_OF, online=True, process_runner=FakeLark(fixture_records()))
        for path, expected in files.items():
            self.assertEqual(path.read_bytes(), expected)

    def test_process_lock_blocks_second_runner(self):
        with wl.ProcessLock(self.state / "weekly_local.lock"):
            with self.assertRaises(wl.WeeklyError):
                with wl.ProcessLock(self.state / "weekly_local.lock"):
                    pass

    def test_existing_380_row_snapshots_are_supported(self):
        records = wl.load_fixture(
            [ROOT / "fixtures" / "legacy_full_p1.json", ROOT / "fixtures" / "legacy_full_p2.json"]
        )
        self.assertEqual(len(records), 380)
        self.assertIn("债务人", records[0])
        self.assertIn("查核日期", records[0])
        self.assertIn("窗口状态", records[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
