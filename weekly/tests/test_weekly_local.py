# -*- coding: utf-8 -*-
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import weekly_local as wl  # noqa: E402


AS_OF = wl.parse_as_of("2026-11-26T16:00:00+08:00")
FIXTURE = ROOT / "fixtures" / "synthetic_pool.json"


class OfflineSnapshotWriter:
    """04 快照通道的纯内存替身：离线测试绝不允许触达真实 lark-cli。

    2026-12-23 修复：此前 `_snapshot_after_send` 直接 import `snapshot.writer`
    并调用它，测试注入的 fake process_runner 只覆盖了周报主链路。结果部分
    `execute_weekly` 用例会真的去调本机 `lark-cli`：在本机只是拿到 NOTEXIST，
    但若在配置完整的生产机上跑同一套测试，会读真实 04 表、甚至写入。

    这里既作为可注入的替身，也用于模块级兜底（见 `_install_offline_guard`）。
    """

    def __init__(self):
        self.created: list[dict] = []
        self.batches: set[str] = set()

    def fetch_all(self, *args, **kwargs):
        return []

    def existing_batches(self, *args, **kwargs):
        return set(self.batches)

    def create_records(self, records, *, live=False, **kwargs):
        self.created.extend(records)
        self.batches |= {str(r.get("快照批次")) for r in records if r.get("快照批次")}
        return [f"recSNAP{i:05d}" for i in range(len(records))]

    def verify_sample(self, created, records, **kwargs):
        return [{"rid": rid, "ok": True, "problems": []} for rid in created]


def _install_offline_guard() -> None:
    """把默认快照通道换成离线替身，任何用例都无法绕过。

    只做「默认值替换」：显式传入 writer_module 的用例仍可用自己的替身。
    """
    original = wl._snapshot_after_send

    def guarded(as_of, ledger, *, adhoc, records=None, writer_module=None):
        return original(
            as_of,
            ledger,
            adhoc=adhoc,
            records=records,
            writer_module=writer_module or OfflineSnapshotWriter(),
        )

    wl._snapshot_after_send = guarded


_install_offline_guard()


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
        older["查核日期"] = "2026-11-01"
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
        self.assertIn("2026-11-18", report.xml if report.xml else wl.render_xml(report))
        self.assertIn("手工抄录", report.xml if report.xml else wl.render_xml(report))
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
        # 2026-12-10 定版：房企的集团归属与开发项目并进「名单详情」，正文只剩 📌/📊/👀 三个 callout
        emojis = [c.get("emoji") for c in root.findall("callout")]
        self.assertEqual(emojis, ["📌", "📊", "👀"])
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
        self.assertIn("2026-11-18 照企查查页面手工合并抄录", report.xml)

    def test_realestate_details_fold_into_company_sections(self):
        """2026-12-10 定版：集团归属／直接股东／实际控制人／开发项目并进「名单详情」，
        不再单列正文一节，也不出现业务负责人的口语标题。"""
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        self.assertTrue(report.candidates)
        candidate = report.candidates[0]
        report.realestate = [
            {
                "name": candidate["name"],
                "qcc_name": candidate.get("qcc_name") or "",
                "key": candidate["key"],
                "kind": "single",
                "faction": "某集团系（实际控制人为张三）",
                "holder": "某某控股有限公司 持股 100%（认缴 5000 万元）",
                "controller": "张三（总持股比例 16.4419%，表决权比例 100%）",
                "projects": ["2019-06-11 受让 某地块（城镇住宅，面积 100 ㎡，成交 200 万元）"],
                "caution": "交易对价以最新工商登记及司法材料为准。",
                "as_of": "2026-12-10",
            }
        ]
        xml = wl.render_xml(report)
        self.assertIn("<b>股权</b>：集团归属 某集团系", xml)
        self.assertIn("直接股东 某某控股有限公司 持股 100%", xml)
        self.assertIn("实际控制人 张三（总持股比例 16.4419%，表决权比例 100%）", xml)
        self.assertIn("<b>开发项目</b>：2019-06-11 受让 某地块", xml)
        self.assertIn("来源 企查查", xml)
        detail_start = xml.index("名单详情（逐家展开）")
        self.assertGreater(xml.index("<b>股权</b>"), detail_start)
        self.assertLess(xml.index("<b>股权</b>"), xml.index('<h2 folded="true">附录</h2>'))
        # 只有登记过的那一家出现，其余候选不多写一行
        self.assertEqual(xml.count("<b>股权</b>"), 1)
        self.assertNotIn("房企两问", xml)
        self.assertNotIn("他爹", xml)

    def test_reference_revision37_structure_contract(self):
        """2026-12-09 业务负责人改版后的正文骨架（老样板 revision 37 只比对开头）。

        改版把 🔁「以前接触过、现在又出险的」提到「本周结论」之前；
        2026-12-10 又把房企的集团归属／开发项目并进「名单详情」，正文不再单列一节，
        所以正文序列又回到 revision 37 的形状（多出的是 🔁，只在有旧卷时出现）。
        """
        reference_path = ROOT / "fixtures" / "reference_weekly.json"
        if not reference_path.exists():
            # 公开版不含真实周报样板；私有分支补齐后自动恢复
            raise unittest.SkipTest("真实周报样板不在公开版")
        reference_doc = json.loads(reference_path.read_text(encoding="utf-8"))
        self.assertEqual(reference_doc["data"]["document"]["revision_id"], 37)
        reference = wl.ET.fromstring("<root>" + reference_doc["data"]["document"]["content"] + "</root>")
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        generated = wl.ET.fromstring("<root>" + report.xml + "</root>")
        head = ["title", "p", "callout", "callout"]
        self.assertEqual([e.tag for e in list(reference)[:4]], head)
        self.assertEqual([e.tag for e in list(generated)[:4]], head)
        expected_prefix = [
            "title", "p", "callout", "callout", "h2", "ol", "h2", "table", "p",
            "callout", "h2",
        ]
        self.assertEqual([e.tag for e in list(generated)[: len(expected_prefix)]], expected_prefix)
        self.assertEqual(
            [h.text for h in generated.findall("h2")][:3],
            ["本周结论", "本周商机名单（速览）", "名单详情（逐家展开）"],
        )
        # 2026-12-10 用户定版：房企的集团归属与开发项目并进详情，不再单列正文一节
        self.assertNotIn("房企两问", report.xml)
        self.assertNotIn("他爹", report.xml)
        self.assertEqual([c.get("emoji") for c in generated.findall("callout")], ["📌", "📊", "👀"])
        seen = {c.get("emoji"): c for c in generated.findall("callout")}
        expected_callouts = {
            "📌": ("rgb(240,244,255)", "rgb(130,167,252)"),
            "📊": ("rgb(240,251,239)", "rgb(142,224,133)"),
            "👀": ("rgb(254,255,240)", "rgb(255,242,88)"),
        }
        for emoji, (background, border) in expected_callouts.items():
            self.assertEqual((seen[emoji].get("background-color"), seen[emoji].get("border-color")), (background, border))
        self.assertEqual([c.get("width") for c in generated.findall("table/colgroup/col")], ["150", "235", "200", "150", "85"])
        self.assertTrue(all(th.get("vertical-align") == "top" and th.find("p") is not None for th in generated.findall("table/thead/tr/th")))
        self.assertTrue(all(td.get("vertical-align") == "middle" and td.find("p") is not None for td in generated.findall("table/tbody/tr/td")))
        details = next(h for h in generated.findall("h2") if h.text == "名单详情（逐家展开）")
        self.assertEqual(details.get("folded"), "true")
        appendix = next(h for h in generated.findall("h2") if h.text == "附录")
        self.assertEqual(appendix.get("folded"), "true")
        for heading in generated.findall("h3"):
            self.assertEqual(heading.get("folded"), "true")
        self.assertIsNotNone(seen["👀"].find("ul"))
        self.assertEqual(len(seen["📊"].findall("p/b")), 5)
        # 业务负责人 12-09：以前接触过的企业又出险「不要列在附录里边，要放在这里面，把它提到前面去」
        prior_index = {
            "projects": [
                {
                    "name": "[朗基]成都龙泉-达悦331亩",
                    "city": "成都",
                    "region": "龙泉驿",
                    "folder_label": "[朗基]龙泉",
                    "folder_url": "https://example.invalid/f",
                    "sheet": "新基表",
                    "row": 1,
                }
            ]
        }
        with_prior = wl.finalize_report(wl.build_report(fixture_records(), AS_OF, project_index=prior_index))
        self.assertTrue(with_prior.prior_projects)
        prior_root = wl.ET.fromstring("<root>" + with_prior.xml + "</root>")
        prior_headings = [h.text for h in prior_root.findall("h2")]
        self.assertEqual(prior_headings[0], "🔁 存量接洽主体再度出险（优先复盘）")
        self.assertLess(prior_headings.index("🔁 存量接洽主体再度出险（优先复盘）"), prior_headings.index("本周结论"))
        # 2026-12-10 用户定版：这一节只留一个书面标题＋逐家条目，说明框整块删掉
        self.assertNotIn("生气曲线", with_prior.xml)
        self.assertEqual([c.get("emoji") for c in prior_root.findall("callout")], ["📌", "📊", "👀"])
        self.assertIn("（11-24 企查查复核确认现存状态）", generated.find("p").text)
        self.assertIn("<b>朗基系</b>（成员2家）", report.xml)
        self.assertIn(">朗基恒兴</a>", report.xml)
        # 2026-12-07 起集团行与单条行按同一总分混排，首位由分数决定而不是「集团优先」。
        # 2026-12-22 切换双分制后首位变成「朗基系」——这里验的是**混排契约**本身：
        # 首位的分数必须确实是最高的，而不是靠「集团优先」或固定顺序占位。
        # 所以不断言具体企业名（那会随口径变化），改为验「首位=分数最高者」。
        first_key = report.candidates[0]["key"]
        self.assertIn(f"1. {first_key}", report.xml)
        # 复算必须用**原始记录**：report.candidates 是渲染用的精简结构，
        # 不含 信号源/信号明细/司法标签/财产线索数 等打分字段，直接喂给
        # order_score 会全部得 0（曾如此，排序退化成 key 字典序，属于假通过）。
        # 集团行按 GROUP_MARKS 反查成员（与 build_report 的归类同一套规则）。
        recs = fixture_records()

        def _members_of(cand):
            if cand.get("kind") == "group":
                for group_name, mark in wl.GROUP_MARKS:
                    if group_name == cand["key"]:
                        return [r for r in recs if mark in str(r.get("集团归属") or "")]
                return []
            return [r for r in recs if wl.rec_name(r) == cand["key"]]

        scored = {}
        for c in report.candidates:
            members = _members_of(c)
            if not members:
                continue
            scored[c["key"]] = (
                wl.group_order_score(members, AS_OF)
                if c.get("kind") == "group"
                else wl.order_score(members[0], AS_OF)
            )
        self.assertGreater(max(scored.values()), 0, "复算全为 0——打分字段没取到")
        self.assertEqual(
            first_key,
            max(scored, key=lambda k: (scored[k], k)),
            f"首位 {first_key} 不是分数最高的，混排契约被破坏",
        )
        # 集团行与单条行确实混在同一池里：既有 kind=group 也有单条
        kinds = {c.get("kind") for c in report.candidates}
        self.assertIn("group", kinds)
        self.assertTrue(kinds - {"group"}, "池里应同时存在单条行")
        self.assertIn('<h3 folded="true">附录H 手工抄录的数据（谈之前核对）</h3>', report.xml)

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

    def test_repeated_rows_still_write_full_evidence(self):
        """2026-12-09 用户定版：违约证据列每期都写全，不许出现「证据同上期」。"""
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
        self.assertEqual(langji2["evidence_short"], evidence)
        self.assertEqual(second.stale_rows, 0)
        xml = wl.render_xml(second)
        self.assertNotIn("证据同上期", xml)
        self.assertNotIn("同上期", xml)
        self.assertIn(evidence, xml)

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

    def test_adhoc_inside_schedule_window_flags_pending_second_send(self):
        """adhoc 落在周四 16:00±容差内要回报 schedule_pending：计划任务随后还会再发一份。

        2026-12-10 教训：15:50 手动出稿、16:00 计划任务又自己跑一次，结果两份文档、两条私聊。
        """
        inside = AS_OF
        self.assertTrue(wl._inside_schedule_window(inside))
        fake = FakeLark(fixture_records())
        result = wl.execute_weekly(self.cfg, inside, mode="adhoc", process_runner=fake)
        self.assertTrue(result["schedule_pending"])
        self.assertIn("计划任务", result["schedule_note"])

        outside = wl.parse_as_of("2026-11-26T19:30:00+08:00")
        self.assertFalse(wl._inside_schedule_window(outside))
        other = wl.Config(state_dir=self.tmp / "state_outside")
        fake2 = FakeLark(fixture_records())
        result2 = wl.execute_weekly(other, outside, mode="adhoc", process_runner=fake2)
        self.assertFalse(result2["schedule_pending"])
        self.assertNotIn("schedule_note", result2)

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

    def test_preview_run_does_not_advance_the_sent_baseline(self):
        """「立即运行」= 预览：照常建文档、发私聊，但不推进 last_sent.json。

        2026-12-09 用户口径：只有每周四 16:00 那一版自动周报才换 3 行新面孔。
        旧行为是「只要发出去就当基线」，于是点一次预览就把预览稿变成下期基线，
        再点又换 3 行——连点两次等于连推两个轮换周期，用户在跟的企业被顶掉。
        """
        scheduled_at = wl.parse_as_of("2026-11-26T16:00:00+08:00")
        wl.execute_weekly(self.cfg, scheduled_at, process_runner=FakeLark(fixture_records()))
        baseline_path = self.state / "last_sent.json"
        scheduled_ledger_path = self.state / "ledger" / "signal-w5-2026-11-26.json"
        scheduled_ledger = json.loads(scheduled_ledger_path.read_text(encoding="utf-8"))
        self.assertTrue(scheduled_ledger["baseline_updated"])
        self.assertFalse(scheduled_ledger["preview"])
        before = baseline_path.read_bytes()

        adhoc_at = wl.parse_as_of("2026-11-27T10:15:00+08:00")
        self.assertEqual(wl.resolve_trigger(adhoc_at), "adhoc")
        fake = FakeLark(fixture_records())
        result = wl.execute_weekly(self.cfg, adhoc_at, process_runner=fake)
        self.assertEqual(result["result"], "weekly_report_sent")
        # 基线一个字节都不许动
        self.assertEqual(baseline_path.read_bytes(), before)
        preview_ledger_path = next(
            p for p in (self.state / "ledger").glob("*.json") if "--adhoc-" in p.name
        )
        preview_ledger = json.loads(preview_ledger_path.read_text(encoding="utf-8"))
        self.assertTrue(preview_ledger["preview"])
        self.assertFalse(preview_ledger["baseline_updated"])
        self.assertEqual(preview_ledger["status"], "dm_sent")
        # 预览稿的名单与周四那版一致（没有因为「又发了一次」就换人）
        self.assertEqual(preview_ledger["list_keys"], scheduled_ledger["list_keys"])
        # 私聊要能一眼看出这是预览，不是本周正式稿
        dm = next(c for c in fake.calls if c[3] == "im")
        self.assertTrue(dm[dm.index("--text") + 1].startswith(wl.PREVIEW_PREFIX))

    def test_repeated_previews_never_rotate_the_list(self):
        """连点两次预览，两次名单必须完全一致——这是用户提的核心症状。"""
        adhoc_at = wl.parse_as_of("2026-11-26T14:51:00+08:00")
        fake = FakeLark(fixture_records())
        wl.execute_weekly(self.cfg, adhoc_at, process_runner=fake)
        first_at = wl.parse_as_of("2026-11-26T14:58:00+08:00")
        wl.execute_weekly(self.cfg, first_at, process_runner=fake)
        ledgers = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted((self.state / "ledger").glob("*.json"))
        ]
        self.assertEqual(len(ledgers), 2, ledgers)
        self.assertEqual(ledgers[0]["list_keys"], ledgers[1]["list_keys"])
        self.assertFalse((self.state / "last_sent.json").exists())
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
        paths = [ROOT / "fixtures" / "legacy_full_p1.json", ROOT / "fixtures" / "legacy_full_p2.json"]
        if not all(p.exists() for p in paths):
            # 公开版不含真实企业数据快照；私有分支补齐后自动恢复
            raise unittest.SkipTest("真实数据快照不在公开版")
        records = wl.load_fixture(paths)
        self.assertEqual(len(records), 380)
        self.assertIn("债务人", records[0])
        self.assertIn("查核日期", records[0])
        self.assertIn("窗口状态", records[0])


def _baseline_from(report, records):
    """模拟 _write_last_sent 落盘的内容，作为下期对比基线。"""
    return {
        "week": report.week,
        "issue_date": report.issue_date,
        "run_id": report.run_id,
        "document_url": "https://example.invalid/docx/baseline",
        "list_keys": list(report.list_keys),
        "evidence_map": {
            c["key"]: str(c.get("evidence_short") or c.get("evidence") or "") for c in report.candidates
        },
        "news_items": dict(report.news_items),
        "digests": report.digests or wl.digest_map(records, AS_OF),
    }


def _retag(records, name, tags):
    out = copy.deepcopy(records)
    for record in out:
        if wl.rec_name(record) == name:
            record["司法标签"] = tags
    return out


class ChangeModelTests(unittest.TestCase):
    """2026-12-03 新版生成逻辑：变化优先、基线取上一次发出的稿、无变化出短稿。"""

    def test_last_sent_baseline_prevents_phantom_list_change(self):
        first = wl.build_report(fixture_records(), AS_OF)
        baseline = _baseline_from(first, fixture_records())
        second = wl.finalize_report(
            wl.build_report(fixture_records(), AS_OF, last_sent=baseline)
        )
        self.assertTrue(second.delta["baseline"])
        self.assertEqual(second.delta["entered"], [])
        self.assertEqual(second.delta["left"], [])
        self.assertIn("与上期一致", second.xml)
        self.assertNotIn("新进 ", second.xml)

    def test_short_mode_when_nothing_changed(self):
        first = wl.build_report(fixture_records(), AS_OF)
        baseline = _baseline_from(first, fixture_records())
        second = wl.finalize_report(
            wl.build_report(fixture_records(), AS_OF, last_sent=baseline)
        )
        self.assertTrue(second.short_mode)
        self.assertIn("本期无新信号", second.xml)
        self.assertIn("不再重复展开", second.xml)
        self.assertIn(baseline["document_url"], second.xml)
        self.assertNotIn('<h3 folded="true">1. ', second.xml)
        self.assertIn("本期无新信号", second.summary)

    def test_new_signal_is_detected_and_named(self):
        records = _retag(fixture_records(), "成都甲一资产管理有限公司", "执x2；终x0；失x1；限x0")
        first = wl.build_report(fixture_records(), AS_OF)
        baseline = _baseline_from(first, fixture_records())
        report = wl.finalize_report(wl.build_report(records, AS_OF, last_sent=baseline))
        names = [item["name"] for item in report.delta["new_signals"]]
        self.assertIn("成都甲一资产管理有限公司", names)
        self.assertIn("本期新信号", report.xml)
        self.assertFalse(report.short_mode)

    def test_score_decay_alone_is_not_a_change(self):
        """综合分每周统一降 0.1 属自然衰减，不能因此判定「有变化」。"""
        records = fixture_records()
        later = wl.parse_as_of("2026-12-03T16:00:00+08:00")
        self.assertNotIn("score", wl.record_digest(records[0], AS_OF))
        baseline = {
            "list_keys": [],
            "evidence_map": {},
            "news_items": {},
            "digests": wl.digest_map(records, AS_OF),
        }
        model = wl.build_change_model(records, later, baseline)
        self.assertEqual(model["new_signals"], [])
        self.assertEqual(model["changed"], [])

    def test_freshness_bonus_and_stale_penalty(self):
        base = {"fresh": {"甲"}, "changed_names": {"乙"}}
        record_a = {"债务人": "甲"}
        record_b = {"债务人": "乙"}
        record_c = {"债务人": "丙"}
        self.assertAlmostEqual(wl._row_bonus([record_a], 1, True, base), wl.FRESH_SIGNAL_BONUS)
        self.assertAlmostEqual(wl._row_bonus([record_b], 1, True, base), wl.EVIDENCE_CHANGED_BONUS)
        # 2026-12-07 起总分尺度是 0–100，罚分随之放大到 −3/−5（等效强度不变）。
        self.assertAlmostEqual(wl._row_bonus([record_c], 3, True, base), -wl.STALE_PENALTIES[1][1])
        self.assertAlmostEqual(wl._row_bonus([record_c], 5, True, base), -wl.STALE_PENALTIES[0][1])
        self.assertEqual(wl._row_bonus([record_c], 3, True, base), -3.0)
        self.assertEqual(wl._row_bonus([record_c], 5, True, base), -5.0)
        # 证据变了就不再罚，避免把真变化当成老面孔压下去
        self.assertAlmostEqual(wl._row_bonus([record_c], 5, False, base), 0.0)

    def test_new_signals_go_to_appendix_not_into_the_list(self):
        """2026-12-03 用户定版：新信号不挤名单，一律进附录I 单列。"""
        first = wl.build_report(fixture_records(), AS_OF)
        baseline = _baseline_from(first, fixture_records())
        target = "成都甲一资产管理有限公司"
        records = _retag(fixture_records(), target, "执x2；终x1；失x1；限x1")
        report = wl.finalize_report(wl.build_report(records, AS_OF, last_sent=baseline))
        names = [row["name"] for row in report.new_signal_rows]
        self.assertIn(target, names)
        self.assertIn("附录I 本期新信号", report.xml)
        self.assertIn(target, report.xml)
        self.assertIn("未进名单", report.xml)
        # 名单行数不因新信号增加
        self.assertEqual(len(report.candidates), len(first.candidates))

    def test_repeated_rows_keep_real_evidence_in_baseline(self):
        """每期都写全证据；基线存的也是同一份真文本，不存在占位符污染。"""
        first = wl.build_report(fixture_records(), AS_OF)
        baseline = _baseline_from(first, fixture_records())
        second = wl.build_report(fixture_records(), AS_OF, last_sent=baseline)
        self.assertEqual(second.stale_rows, 0)
        self.assertNotIn(wl.STALE_EVIDENCE_NOTE, second.evidence_map.values())
        langji = next(c for c in second.candidates if c["key"] == "朗基系")
        self.assertNotEqual(langji["evidence_short"], wl.STALE_EVIDENCE_NOTE)
        self.assertEqual(second.evidence_map["朗基系"], baseline["evidence_map"]["朗基系"])

    def test_window_stats_show_delta_and_agree(self):
        records = fixture_records()
        first = wl.build_report(records, AS_OF)
        baseline = _baseline_from(first, records)
        baseline["window_stats"] = {"total": len(records), "win": first.stats["win"]}
        same = wl.finalize_report(wl.build_report(records, AS_OF, last_sent=baseline))
        self.assertEqual(same.delta["window_delta"], {})
        self.assertIn("与上期一致", same.xml)
        moved = copy.deepcopy(records)
        for record in moved:
            if "可触达" in wl.text(record.get("窗口状态")):
                record["窗口状态"] = "已关闭"
                break
        changed = wl.finalize_report(wl.build_report(moved, AS_OF, last_sent=baseline))
        self.assertEqual(changed.delta["window_delta"].get("已关闭"), 1)
        self.assertEqual(changed.delta["window_delta"].get("可触达"), -1)
        self.assertIn("（+1）", changed.xml)
        # 数据面变化也要出现在结论第一条，不能只在统计行里
        self.assertIn("本期变化", changed.xml)
        self.assertIn("已关闭 +1", changed.xml)

    def test_weekly_history_overwrites_earlier_draft(self):
        """同周重发时历史按最后一次发送覆盖，草稿不得成为当周口径。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = wl.Config(state_dir=Path(tmp))
            wl._commit_week_histories(cfg, 5, {"list_keys": ["草稿行"], "evidence_map": {"草稿行": "证据A"}, "news_items": {"k": "v1"}})
            wl._commit_week_histories(cfg, 5, {"list_keys": ["定稿行"], "evidence_map": {"定稿行": "证据B"}, "news_items": {"k": "v2"}})
            self.assertEqual(wl._read_only_history(cfg, wl.LIST_HISTORY_FILE)["5"], ["定稿行"])
            self.assertEqual(wl._read_only_history(cfg, wl.EVIDENCE_HISTORY_FILE)["5"], {"定稿行": "证据B"})
            self.assertEqual(wl._read_only_history(cfg, wl.NEWS_HISTORY_FILE)["5"], {"k": "v2"})


class ListRotationTests(unittest.TestCase):
    """2026-12-07 定版：名单 10 行 = 在跟行 + 每期至少 3 行新面孔，不允许一周一周复读。"""

    def _legacy_records(self):
        paths = [ROOT / "fixtures" / "legacy_full_p1.json", ROOT / "fixtures" / "legacy_full_p2.json"]
        if not all(p.exists() for p in paths):
            # 公开版不含真实企业数据快照；私有分支补齐后自动恢复
            raise unittest.SkipTest("真实数据快照不在公开版")
        return wl.load_fixture(paths)

    def _two_weeks(self):
        records = self._legacy_records()
        as_of = wl.parse_as_of("2026-12-10T16:00:00+08:00")
        first = wl.finalize_report(wl.build_report(records, as_of))
        baseline = _baseline_from(first, records)
        second = wl.finalize_report(wl.build_report(records, as_of, last_sent=baseline))
        return records, first, baseline, second

    def test_list_is_ten_rows(self):
        records = self._legacy_records()
        report = wl.finalize_report(wl.build_report(records, wl.parse_as_of("2026-12-10T16:00:00+08:00")))
        self.assertEqual(wl.MAX_ROWS, 10)
        self.assertEqual(len(report.candidates), 10)

    def test_each_week_swaps_in_three_new_faces(self):
        _, first, baseline, second = self._two_weeks()
        fresh = [c["key"] for c in second.candidates if c.get("new_face")]
        self.assertEqual(len(fresh), wl.NEW_FACE_SLOTS)
        # 新面孔必须是近 2 期没上过榜的，不能拿上期在榜的行充数
        self.assertFalse(set(fresh) & set(baseline["list_keys"]))
        # 名单确实换了人：至少 3 行进、3 行出
        self.assertEqual(len(set(second.list_keys) - set(baseline["list_keys"])), wl.NEW_FACE_SLOTS)
        self.assertEqual(len(set(baseline["list_keys"]) - set(second.list_keys)), wl.NEW_FACE_SLOTS)

    def test_repeated_weeks_do_not_bounce_the_same_faces(self):
        """连续多期必须持续换新人，不能退化成「同一批人进进出出」。

        冷却期设成 2 期、且「谁算新面孔」与「谁算在跟行」共用一个集合时，真实故障是
        名单在 3 套之间无限闭环（W+1 与 W+4 完全相同、W+2 与 W+5 完全相同），表面上
        每期都在换人，读者看到的却是同一批面孔来回横跳。

        这里连跑 8 期，要求：
        ① 前 4 期名单互不相同——2 周期或 3 周期的闭环会在这里暴露；
        ② 每期换进的新面孔里，至少有几个是从没露过面的；
        ③ 累计上榜企业数明显超过「10 行固定阵容」。

        注：测试用的是 380 条固定快照，过完零司法门槛只剩 19 个可选单元，
        扣掉 10 行在榜后只有 9 个候补，所以轮换周期大约 4 期就会回到起点——
        「8 期全不重复」在这个池子规模下物理上做不到，真实池子（55 个单元）才有那空间。
        """
        records = self._legacy_records()
        as_of = wl.parse_as_of("2026-12-10T16:00:00+08:00")
        first = wl.finalize_report(wl.build_report(records, as_of))
        last_sent = _baseline_from(first, records)
        history = {str(wl.week_no(as_of)): list(first.list_keys)}
        seen_lists: list[tuple[str, ...]] = [tuple(first.list_keys)]
        fresh_counts: list[int] = []
        for weeks in range(1, 8):
            later = as_of + wl.timedelta(days=7 * weeks)
            report = wl.finalize_report(
                wl.build_report(records, later, history=history, last_sent=last_sent)
            )
            history[str(wl.week_no(later))] = list(report.list_keys)
            last_sent = _baseline_from(report, records)
            seen_lists.append(tuple(report.list_keys))
            fresh_counts.append(len([c for c in report.candidates if c.get("new_face")]))
        # ① 前 4 期互不相同：闭环周期再短也会被抓到
        self.assertEqual(len(set(seen_lists[:4])), 4)
        # ② 换血确实持续发生，不是只在头一期换过就冻住
        self.assertGreaterEqual(sum(1 for n in fresh_counts if n > 0), 3)
        # ③ 累计露脸的企业远多于固定阵容
        ever_listed = {name for item in seen_lists for name in item}
        self.assertGreaterEqual(len(ever_listed), 16)

    def test_new_face_rows_are_tagged_and_named_in_conclusions(self):
        _, _, _, second = self._two_weeks()
        fresh = [c["key"] for c in second.candidates if c.get("new_face")]
        for name in fresh:
            self.assertIn(name + wl.NEW_FACE_TAG, second.xml)
        self.assertIn("本期新面孔", second.xml)
        self.assertIn("行在跟", second.xml)
        # 结论里点名换进来的是谁，且移出的也在名单变动里报出来
        for name in fresh:
            self.assertIn(name, second.xml)
        self.assertIn("移出 ", second.xml)

    def test_rotation_only_week_still_runs_short_draft(self):
        """只换人、没有新信号时仍出短稿：点名新面孔，其余在跟行不复读。"""
        _, _, _, second = self._two_weeks()
        self.assertTrue(second.short_mode)
        self.assertIn("本期无新信号", second.xml)
        self.assertIn("新面孔规则换进 3 行", second.xml)
        self.assertIn("不再重复展开", second.xml)
        self.assertIn("新面孔", second.summary)

    def test_listed_rows_are_not_new_faces_next_week(self):
        records = self._legacy_records()
        as_of = wl.parse_as_of("2026-12-10T16:00:00+08:00")
        first = wl.finalize_report(wl.build_report(records, as_of))
        baseline = _baseline_from(first, records)
        history = {"7": list(first.list_keys)}
        second = wl.finalize_report(
            wl.build_report(records, as_of + wl.timedelta(days=7), history, last_sent=baseline)
        )
        fresh = [c["key"] for c in second.candidates if c.get("new_face")]
        self.assertFalse(set(fresh) & set(first.list_keys))

    def test_group_rows_are_capped(self):
        """集团行至多 GROUP_ROW_CAP 行，其余补公司行——超出的集团行让位，不挤掉公司主体。"""
        records = self._legacy_records()
        as_of = wl.parse_as_of("2026-12-10T16:00:00+08:00")
        original = wl.GROUP_ROW_CAP
        try:
            for cap in (3, 2, 1):
                wl.GROUP_ROW_CAP = cap
                report = wl.finalize_report(wl.build_report(records, as_of))
                groups = [c for c in report.candidates if c["kind"] == "group"]
                self.assertLessEqual(len(groups), cap)
                self.assertEqual(len(report.candidates), wl.MAX_ROWS)
        finally:
            wl.GROUP_ROW_CAP = original

    def test_group_cap_is_a_ceiling_not_a_floor(self):
        """集团不足时由公司行补满，不许为了凑数把无信号的集团拉进来。"""
        records = self._legacy_records()
        as_of = wl.parse_as_of("2026-12-10T16:00:00+08:00")
        original = wl.GROUP_ROW_CAP
        try:
            wl.GROUP_ROW_CAP = 1
            report = wl.finalize_report(wl.build_report(records, as_of))
            groups = [c for c in report.candidates if c["kind"] == "group"]
            self.assertEqual(len(groups), 1)
            self.assertEqual(len([c for c in report.candidates if c["kind"] == "single"]), wl.MAX_ROWS - 1)
        finally:
            wl.GROUP_ROW_CAP = original


class ScoreFormulaTests(unittest.TestCase):
    """2026-12-07 定版公式：总分 = 100×(新鲜度×.30 + 资产×.35 + 司法×.35)。"""

    @staticmethod
    def _record(**kwargs):
        record = {
            "债务人": "测试企业",
            "信号明细": "A10(/60d)",
            "信号日期": "2026-11-13",
            "窗口状态": "可触达",
        }
        record.update(kwargs)
        return record

    def test_value_tier_actually_affects_score(self):
        """旧口径里 T1 与 T5 分数完全一样，价值档只是同分标记；现在必须拉得开。"""
        top = self._record(价值档="T1(≥10亿)x2.0", **{"预估价值(亿)": 500})
        bottom = self._record(价值档="T5(<0.3亿)x0.5", **{"预估价值(亿)": 0.2})
        self.assertGreater(wl.asset_component(top), wl.asset_component(bottom))
        self.assertGreater(
            wl.total_score(top, AS_OF) - wl.total_score(bottom, AS_OF), 10.0
        )

    def test_pending_tier_sits_between_t5_and_t4(self):
        """未查核≠无资产：待评要高于 T5、低于 T4。"""
        pending = self._record(财产线索数=40, **{"预估价值(亿)": 30})
        t5 = self._record(价值档="T5(<0.3亿)x0.5", **{"预估价值(亿)": 30})
        t4 = self._record(价值档="T4(0.3~1亿)x1.0", **{"预估价值(亿)": 30})
        self.assertGreater(wl.asset_component(pending), wl.asset_component(t5))
        self.assertLess(wl.asset_component(pending), wl.asset_component(t4))

    def test_no_asset_clue_gets_zero_not_pending_value(self):
        blank = self._record()
        self.assertEqual(wl.asset_component(blank), 0.0)

    def test_judicial_component_is_soft_saturated(self):
        """软饱和：单调递增、永不封顶到 1，且头部能分出高低。"""
        small = wl.judicial_component(50.0)
        heavy = wl.judicial_component(500.0)
        heavier = wl.judicial_component(2000.0)
        self.assertLess(small, heavy)
        self.assertLess(heavy, heavier)
        self.assertGreater(heavier, 0.9)
        self.assertLess(heavier, 1.0)

    def test_judicial_points_weights_dishonest_heaviest(self):
        dishonest = wl.judicial_points(self._record(司法标签="失x1"))
        limited = wl.judicial_points(self._record(司法标签="限x1"))
        self.assertGreater(dishonest, limited)

    def test_ranking_is_not_a_tie_any_more(self):
        """同一批信号日期下，靠资产与司法仍能排出截然不同的分数。"""
        records = [
            self._record(**{"债务人": f"企业{i}", "价值档": f"T{1 + i % 5}(x)x1.0",
                            "预估价值(亿)": float(10 * (i + 1)),
                            "司法标签": f"执x{i * 3}终x{i * 2}失x{i % 4}限x{i * 5}"})
            for i in range(20)
        ]
        scores = {wl.total_score(record, AS_OF) for record in records}
        self.assertGreater(len(scores), 10)

    def test_group_aggregates_judicial_by_sum(self):
        """集团司法取全组求和：成员多、人均轻，整体压力也要高于单家重灾户。"""
        single = self._record(**{"债务人": "甲", "司法标签": "执x20"})
        members = [
            self._record(**{"债务人": f"成员{i}", "司法标签": "执x5"}) for i in range(6)
        ]
        _, _, judicial_one = wl.group_components([single], AS_OF)
        _, _, judicial_group = wl.group_components(members, AS_OF)
        self.assertGreater(judicial_group, judicial_one)

    def test_group_freshness_and_asset_take_max(self):
        weak = self._record(**{"债务人": "弱", "预估价值(亿)": 5,
                              "司法标签": "", "价值档": "T5(x)x0.5"})
        strong = self._record(**{"债务人": "强", "预估价值(亿)": 900,
                                "司法标签": "", "价值档": "T1(x)x2.0"})
        signal, asset, _ = wl.group_components([weak, strong], AS_OF)
        self.assertEqual(signal, wl.signal_component(strong, AS_OF))
        self.assertEqual(asset, wl.asset_component(strong))


class ZeroJudicialGateTests(unittest.TestCase):
    """2026-12-07 定版：零司法信号的候选不进名单，转「名单外重点观察」。

    关键边界：**缺字段不是 0**。只写了「现存无执行中案件」这类定性话术、
    没有四项计数的记录，不能当零司法信号处理，否则会误伤没查过的企业。
    """

    def _record(self, name, **kwargs):
        record = {
            "债务人": name,
            "信号明细": "A10(/60d)",
            "信号日期": "2026-11-13",
            "窗口状态": "可触达",
            "信号源": "上海票据交易所",
            "财产线索数": 800,
            "预估价值(亿)": 300,
            "价值档": "T1(≥10亿)x2.0",
        }
        record.update(kwargs)
        return record

    def test_all_zero_numbers_counts_as_zero_judicial(self):
        rec = self._record("零司法有限公司", 司法标签="执x0；终x0；失x0；限x0")
        self.assertTrue(wl.has_judicial_numbers(rec))
        self.assertTrue(wl.is_known_zero_judicial(rec))

    def test_missing_counts_is_not_treated_as_zero(self):
        """缺字段不是 0：定性话术没有四项计数，不得判为零司法。"""
        rec = self._record("待查有限公司", 司法标签="现存无执行中案件")
        self.assertFalse(wl.has_judicial_numbers(rec))
        self.assertFalse(wl.is_known_zero_judicial(rec))

    def test_partial_counts_are_not_zero_judicial(self):
        """2026-12-23 缺陷回归：四项只填了一项（且为 0）时，属于没查清而非干净。

        旧判据 has_judicial_numbers 只问「有没有任意一项」，于是
        「执x0；终缺失；失缺失；限缺失」也通过零司法门槛被移出主榜。
        """
        rec = self._record("半查有限公司", 司法标签="执x0；终缺失；失缺失；限缺失")
        self.assertEqual(wl.judicial_item_count(rec), 1)
        self.assertTrue(wl.has_judicial_numbers(rec))  # 确实解析出了一项
        self.assertFalse(wl.is_known_zero_judicial(rec), "缺项不得判为零司法")

    def test_partial_counts_do_not_produce_all_zero_observation(self):
        rec = self._record("半查有限公司", 司法标签="执x0；终缺失；失缺失；限缺失")
        report = wl.finalize_report(wl.build_report([rec], AS_OF))
        zero_obs = [o for o in report.observations if o["kind"] == "zero_judicial"]
        self.assertNotIn("半查有限公司", [o["name"] for o in zero_obs])

    def test_partial_counts_with_real_signal_still_keeps_risk(self):
        """缺项但已知计数 >0：有司法记录这件事成立，不能因缺项降级成未查。"""
        rec = self._record("半查有案有限公司", 司法标签="执x8；终缺失；失缺失；限缺失")
        self.assertEqual(wl.judicial_item_count(rec), 1)
        self.assertTrue(wl.has_judicial_signal(rec))
        self.assertFalse(wl.is_known_zero_judicial(rec))

    def test_debt_column_shows_missing_items_instead_of_zero(self):
        """2026-12-23：周报负债列不得把没查清的项显示成 0 或「无案件」。"""
        zero_part = self._record("半查有限公司", 司法标签="执x0；终缺失；失缺失；限缺失")
        self.assertNotEqual(wl.judicial_debt_text(zero_part), "现存无执行中案件")
        self.assertIn("终本缺失", wl.judicial_debt_text(zero_part))
        some = self._record("半查有案有限公司", 司法标签="执x8；终缺失；失缺失；限缺失")
        self.assertIn("被执行8", wl.judicial_debt_text(some))
        self.assertIn("失信缺失", wl.judicial_debt_text(some))
        full = self._record("全零有限公司", 司法标签="执x0；终x0；失x0；限x0")
        self.assertEqual(wl.judicial_debt_text(full), "现存无执行中案件")

    def test_any_judicial_signal_passes_the_gate(self):
        for tags in ("执x1；终x0；失x0；限x0", "执x0；终x0；失x1；限x0", "执x0；终x0；失x0；限x1"):
            rec = self._record("有司法有限公司", 司法标签=tags)
            self.assertFalse(wl.is_known_zero_judicial(rec), tags)

    def test_gated_candidate_goes_to_observation_not_the_list(self):
        gated = self._record("零司法有限公司", 司法标签="执x0；终x0；失x0；限x0")
        kept = self._record("有司法有限公司", 司法标签="执x9；终x5；失x2；限x20")
        report = wl.finalize_report(wl.build_report([gated, kept], AS_OF))
        keys = [c["key"] for c in report.candidates]
        self.assertNotIn("零司法有限公司", keys)
        self.assertIn("有司法有限公司", keys)
        zero_obs = [o for o in report.observations if o["kind"] == "zero_judicial"]
        self.assertEqual([o["name"] for o in zero_obs], ["零司法有限公司"])
        self.assertIn("四项全 0", zero_obs[0]["body"])

    def test_gate_does_not_fire_when_judicial_column_is_absent(self):
        """整列没填数字时不门槛，否则没查过的企业会被成批误杀。"""
        unknown = self._record("待查有限公司", 司法标签="")
        report = wl.finalize_report(wl.build_report([unknown], AS_OF))
        self.assertIn("待查有限公司", [c["key"] for c in report.candidates])
        self.assertFalse([o for o in report.observations if o["kind"] == "zero_judicial"])

    def test_judicial_separator_variants_are_parsed(self):
        """x / X / × 三种分隔符都要能解析：从企查查页面复制时三种都出现过。"""
        for separator in ("x", "X", "×"):
            record = self._record(
                f"分隔符{separator}有限公司",
                司法标签=f"执{separator}30；终{separator}2；失{separator}1；限{separator}5",
            )
            self.assertTrue(wl.has_judicial_numbers(record), separator)
            self.assertGreater(wl.judicial_points(record), 0, separator)
        # 没有分隔符的「执30」不认：正文散段里的历史口径不能被当成当期压力
        bare = self._record("无分隔有限公司", 司法标签="四标签执30；终2")
        self.assertFalse(wl.has_judicial_numbers(bare))

    def test_unparsed_judicial_is_surfaced_not_silently_zeroed(self):
        """格式写错不能静悄悄降分：必须进「已知局限」，让人看见。"""
        broken = self._record("格式错有限公司", 司法标签="四标签执99；终99")
        normal = self._record("正常有限公司", 司法标签="执x1；终x0")
        report = wl.finalize_report(wl.build_report([broken, normal], AS_OF))
        self.assertEqual(report.unparsed_judicial, ["格式错有限公司"])
        self.assertIn("④ 司法标签有 1 家", report.xml)
        self.assertIn("格式错有限公司", report.xml)
        # 正常记录不该被误报
        clean = wl.finalize_report(wl.build_report([normal], AS_OF))
        self.assertEqual(clean.unparsed_judicial, [])
        self.assertNotIn("④ 司法标签有", clean.xml)

    def test_decay_uses_check_date_not_signal_date(self):
        """2026-12-07 定版：衰减起点是查核日期，改信号日期不该动分数。

        票交所月榜是月更，236 家的信号日期是同一个发布日，用它等于全库同折。
        """
        fresh = self._record("查核新鲜有限公司", 信号日期="2026-11-01", 查核日期="2026-12-05")
        stale = self._record("查核陈旧有限公司", 信号日期="2026-12-05", 查核日期="2026-09-01")
        self.assertGreater(
            wl.signal_component(fresh, AS_OF),
            wl.signal_component(stale, AS_OF),
        )
        # 只改信号日期：查核日期在，分数一分不动
        moved = self._record("查核新鲜有限公司", 信号日期="2026-01-01", 查核日期="2026-12-05")
        self.assertEqual(wl.total_score(fresh, AS_OF), wl.total_score(moved, AS_OF))

    def test_decay_falls_back_to_signal_date_when_check_date_missing(self):
        """没查核过的企业不能因此拿满分，退回信号日期继续衰减。"""
        unverified = self._record("未查核有限公司", 信号日期="2026-10-01", 查核日期="")
        older = self._record("未查核他例有限公司", 信号日期="2026-12-05", 查核日期="")
        self.assertGreater(
            wl.signal_component(older, AS_OF),
            wl.signal_component(unverified, AS_OF),
        )
        self.assertIsNotNone(wl.decay_date(unverified, AS_OF))
        self.assertIsNone(wl.decay_date(self._record("全空有限公司", 信号日期="", 查核日期=""), AS_OF))


class BankruptcyGateTests(unittest.TestCase):
    """2026-12-09 用户定版「纳入」：有破产申请的不按「可触达」列名。

    背景：W7 名单里「重庆海博建设有限公司」跟进记录写着「破产申请8」，四标签
    执15/终334/失93/限410，窗口却仍是「可触达」。破产一旦受理，交易对手变成
    管理人，按普通债权上门谈就是白跑。关键边界：**「没查」不等于「为零」**——
    早期记录根本没有破产字段，不能当成「无破产」处理，也不能因此被踢出名单。
    """

    def _record(self, name, **kwargs):
        record = {
            "债务人": name,
            "信号明细": "A10(/60d)",
            "信号日期": "2026-11-13",
            "窗口状态": "可触达",
            "信号源": "上海票据交易所",
            "财产线索数": 800,
            "预估价值(亿)": 300,
            "价值档": "T1(≥10亿)x2.0",
            "司法标签": "执x15；终x334；失x93；限x410",
            "跟进记录": "",
        }
        record.update(kwargs)
        return record

    def test_count_parses_application_variants(self):
        cases = {
            "破产申请8": 8,
            "破产申请 0": 0,
            "破产审查案件2": 2,
            "破产案件12": 12,
            "破产申请：3": 3,
        }
        for text, expected in cases.items():
            rec = self._record("破产计数有限公司", 跟进记录=f"12-08查核(DSH)：{text}；执x1；终x0；失x0；限x0")
            self.assertEqual(wl.bankruptcy_count(rec), expected, text)

    def test_missing_field_is_none_not_zero(self):
        """早期记录没有这一项：返回 None，绝不返回 0。"""
        rec = self._record("老记录有限公司", 跟进记录="11-24复核：执x1/终x0/失x0/限x0")
        self.assertIsNone(wl.bankruptcy_count(rec))
        self.assertFalse(wl.bankruptcy_open(rec))

    def test_zero_application_does_not_block_the_list(self):
        rec = self._record("查过无破产有限公司", 跟进记录="12-09查核(DSH)：破产申请0；执x15")
        report = wl.finalize_report(wl.build_report([rec], AS_OF))
        self.assertEqual(wl.bankruptcy_count(rec), 0)
        self.assertIn("查过无破产有限公司", [c["key"] for c in report.candidates])
        self.assertFalse([o for o in report.observations if o["kind"] == "bankruptcy"])

    def test_application_keeps_company_out_of_list_and_states_the_number(self):
        rec = self._record(
            "重庆海博建设有限公司",
            跟进记录="12-09查核(DSH)：四标签执15/终334/失93/限410；破产申请8",
        )
        report = wl.finalize_report(wl.build_report([rec], AS_OF))
        self.assertNotIn("重庆海博建设有限公司", [c["key"] for c in report.candidates])
        bids = [o for o in report.observations if o["kind"] == "bankruptcy"]
        self.assertEqual([o["name"] for o in bids], ["重庆海博建设有限公司"])
        body = bids[0]["body"]
        self.assertIn("破产申请 8 起", body)
        # 只报数不下结论：不能替读者断言「已进入破产程序」
        self.assertNotIn("已进入破产程序", body)
        self.assertIn("受理", body)
        self.assertIn("管理人", body)

    def test_observation_shows_in_document_footer(self):
        rec = self._record("重庆海博建设有限公司", 跟进记录="12-09查核(DSH)：破产申请8")
        report = wl.finalize_report(wl.build_report([rec], AS_OF))
        self.assertIn("破产申请 8 起", report.xml)
        self.assertIn("名单外重点观察", report.xml)

    def test_group_member_bankruptcy_is_named_on_group_row(self):
        """集团只出一行，成员页不单列；成员破产必须挂到集团行动作上，不能被聚合吞掉。"""
        parent = self._record(
            "某集团母公司有限公司",
            集团归属="朗基系(成员)",
            跟进记录="12-09查核(DSH)：破产申请5",
        )
        healthy = self._record(
            "某集团成员有限公司",
            集团归属="朗基系(成员)",
            跟进记录="12-09查核(DSH)：破产申请0",
        )
        report = wl.finalize_report(wl.build_report([parent, healthy], AS_OF))
        group = next(c for c in report.candidates if c["kind"] == "group")
        self.assertIn("某集团母公司有限公司", group["action"])
        self.assertIn("破产申请", group["action"])
        self.assertIn("管理人", group["action"])


class DebtColumnTests(unittest.TestCase):
    """负债列必须读结构化「司法标签」，不能靠跟进记录散文里碰运气。

    2026-12-07 用户提问「为什么周报里那么多待复核的都上榜了，没查到数据分数
    不该高吧」——查下来不是数据缺失，而是这一列渲染错了：旧实现只读最后一段
    跟进记录、且只认「执29/终144」斜杠写法，于是
      ① 写成「执x29；终x144」的解析失败；
      ② 最后一段只写资产复核结论的压根没有四标签；
    两类都落到「标签待复核」，读者以为这几家没查过。
    """

    def _record(self, name, **kwargs):
        record = {
            "债务人": name,
            "信号明细": "A10(/60d)",
            "信号日期": "2026-11-13",
            "查核日期": "2026-11-19",
            "窗口状态": "可触达",
            "信号源": "上海票据交易所",
            "财产线索数": 999,
            "预估价值(亿)": 12,
            "价值档": "T1(≥10亿)x2.0",
        }
        record.update(kwargs)
        return record

    def test_debt_reads_structured_tags_with_x_separator(self):
        """「执x29；终x144」这种带 x 的写法也必须解析（华姿原样）。"""
        rec = self._record(
            "华姿建设集团有限公司",
            司法标签="执x29；终x144；失x29；限x218",
            跟进记录="202610批11-19查核(本地CC)：四标签执x29；终x144；失x29；限x218；线索999条/预估12亿",
        )
        self.assertEqual(wl.judicial_debt_text(rec), "现存：被执行29/终本144/失信29/限高218")

    def test_debt_ignores_last_paragraph_that_lacks_labels(self):
        """最后一段只写了资产复核结论，也不能把负债列变成「标签待复核」（富力原样）。"""
        rec = self._record(
            "广州直接以虚构名「富力地产」指代（重庆）有限公司",
            司法标签="执x14；终x68；失x26；限x142",
            跟进记录="11-24查核(本地CC)：四标签执14/终68/失26/限142"
            "｜11-24复核(服务器CC)：预估值≥1000亿为企查查免费页面口径（疑关联方资产混入）",
        )
        self.assertEqual(wl.judicial_debt_text(rec), "现存：被执行14/终本68/失信26/限高142")

    def test_debt_says_none_running_when_all_four_are_zero(self):
        rec = self._record("清零有限公司", 司法标签="执x0；终x0；失x0；限x0")
        self.assertEqual(wl.judicial_debt_text(rec), "现存无执行中案件")

    def test_debt_falls_back_to_prose_when_field_missing(self):
        """结构化字段缺失时，才去散文里找，且要扫全部段落而不是最后一段。"""
        rec = self._record(
            "老记录有限公司",
            司法标签="现存无执行中案件",
            跟进记录="11-12复核(本地CC)：执3/终9/失1/限7/破0"
            "｜11-20复核(本地CC)：线索归属待深挖",
        )
        self.assertEqual(wl.judicial_debt_text(rec), "现存：被执行3/终本9/失信1/限高7")

    def test_debt_flags_pending_review_only_when_truly_no_numbers(self):
        rec = self._record("真没查有限公司", 司法标签="", 跟进记录="11-17入库：待第一批标签补全")
        self.assertEqual(wl.judicial_debt_text(rec), "标签待复核")


class PriorProjectTests(unittest.TestCase):
    """附录J：名单里的公司 → 台账旧项目/飞书文件夹。

    2026-12-08 用户要求：写周报时如果发现这家公司以前接触过、云盘里有旧卷，
    就在附录记一笔并挂文件夹链接，别当新客户重新摸底。匹配只做离线字符串比对
    （索引 state/project_index.json 由 project_index.py 抓），所以这里全用内存索引。
    """

    INDEX = {
        "projects": [
            {
                "name": "[朗基]成都龙泉-达悦331亩",
                "city": "成都",
                "region": "龙泉驿",
                "folder_label": "[朗基]成都龙泉-331亩（樊羽）",
                "folder_url": "https://tenant.example.feishu.cn/drive/folder/LANGJI1",
                "sheet": "24年前备查基础信息表",
                "row": 12,
            },
            {
                "name": "重庆沙坪坝-财信沙滨路43亩【业主盘活】",
                "city": "重庆",
                "region": "沙坪坝",
                "folder_label": "",
                "folder_url": "",
                "sheet": "新基表",
                "row": 88,
            },
            {
                "name": "巴中市巴州区-巴中置信公司252.3亩[破产重整]",
                "city": "巴中",
                "region": "巴州区",
                "folder_label": "巴中置信",
                "folder_url": "https://tenant.example.feishu.cn/drive/folder/BAZHONG1",
                "sheet": "新基表",
                "row": 90,
            },
            {
                "name": "[金科]宜宾三江新区-翠屏金科城[平安信托]",
                "city": "宜宾",
                "region": "翠屏",
                "folder_label": "[金科]宜宾翠屏-金科城",
                "folder_url": "https://tenant.example.feishu.cn/drive/folder/JINKE1",
                "sheet": "新基表",
                "row": 7,
            },
            {
                # 2026-12-09 用户指出：仁寿万达不能被这条命中（彭州是彭州，仁寿是仁寿）
                "name": "成都彭州-万达广场[中国银行]",
                "city": "成都",
                "region": "彭州",
                "folder_label": "成都彭州-万达广场[中行不良]",
                "folder_url": "https://tenant.example.feishu.cn/drive/folder/WANDA_PENGZHOU",
                "sheet": "新基表",
                "row": 210,
            },
        ],
        "folders": [
            {
                "name": "成都武侯-科华路58号资产（吴妍）",
                "path": "【1、项目信息】/0、【2025年前】/成都武侯-科华路58号资产（吴妍）",
                "url": "https://tenant.example.feishu.cn/drive/folder/KEHUA1",
                "depth": 2,
            },
            {
                # 一个文件夹同时覆盖彭州和青白江两处万达广场，只有青白江那家能挂上
                "name": "成都彭州+青白江万达广场[中行不良]",
                "path": "【1、项目信息】/0、【2025年前】/成都彭州+青白江万达广场[中行不良]",
                "url": "https://tenant.example.feishu.cn/drive/folder/WANDA_PZQBJ",
                "depth": 2,
            },
        ],
    }

    def _match(self, name, **kwargs):
        import prior_projects

        return prior_projects.match_company(name, self.INDEX, **kwargs)

    def test_two_char_brand_leading_company_name_hits(self):
        """朗基地产集团 → [朗基]… 这种方括号品牌必须命中，且不算弱证据。"""
        matched = self._match("成都朗基恒兴建设集团有限公司")
        self.assertFalse(matched.is_empty())
        self.assertFalse(matched.is_weak())
        self.assertIn("LANGJI1", matched.folders()[0]["url"])

    def test_brand_written_before_project_name_is_weak_evidence(self):
        """财信龙水湖 ↔ 财信沙滨路：只靠品牌名前 2 字撞上，必须标「宜人工确认」。"""
        matched = self._match("重庆财信龙水湖旅游文化发展有限公司")
        self.assertFalse(matched.is_empty())
        self.assertTrue(matched.is_weak())
        self.assertTrue(any("财信沙滨路" in (hit.project or {}).get("name", "") for hit in matched.hits))

    def test_admin_district_fragment_is_not_a_brand(self):
        """巴中市巴城优选供应链不能被「市巴州区」这种地名碎片命中。"""
        self.assertTrue(self._match("巴中市巴城优选供应链管理有限公司").is_empty())

    def test_jingbaijiang_wanda_not_confused_with_rensou_wanda(self):
        """仁寿万达广场置业 ≠ 彭州/青白江万达广场：两边地名对不上，一条都不该挂。"""
        matched = self._match("仁寿万达广场置业有限公司")
        self.assertTrue(matched.is_empty(), [h.as_dict() for h in matched.hits])

    def test_qingbaijiang_wanda_only_gets_qingbaijiang_folder(self):
        """青白江万达只能挂到同时含青白江的那个文件夹，不能顺手挂彭州那条。"""
        matched = self._match("成都青白江万达广场置业有限公司")
        urls = [node["url"] for node in matched.folders()]
        self.assertTrue(all("PZQBJ" in url for url in urls), urls)
        self.assertTrue(urls)
        # 地名对得上，2 字品牌也算硬证据，不该再标「疑似同品牌」
        self.assertFalse(matched.is_weak())

    def test_same_brand_other_district_is_rejected_even_with_shared_city(self):
        """成都彭州-万达广场 与 青白江万达 只共有「成都」这个市名，不能算同一个项目。"""
        matched = self._match("成都青白江万达广场置业有限公司")
        names = [(hit.project or {}).get("name", "") for hit in matched.hits]
        self.assertNotIn("成都彭州-万达广场[中国银行]", names)

    def test_folder_only_project_is_found_without_sheet_row(self):
        """台账没登记、只有文件夹的旧项目也要能挂上链接。"""
        matched = self._match("成都科华路资产管理有限公司")
        labels = [node["label"] for node in matched.folders()]
        self.assertTrue(any("科华路58号" in label for label in labels))

    def test_unrelated_company_matches_nothing(self):
        self.assertTrue(self._match("重庆直接以虚构名「港雅置业」指代有限公司").is_empty())

    def test_prior_contacts_render_links_in_body_and_appendix_j_is_gone(self):
        """旧卷链接进正文那节；2026-12-10 用户要求「附录J可以去掉了」，附录不再重复。"""
        records = fixture_records() + [
            {
                "债务人": "成都朗基恒兴建设集团有限公司",
                "信号明细": "A10(/60d)",
                "信号日期": "2026-11-13",
                "查核日期": "2026-11-19",
                "窗口状态": "可触达",
                "信号源": "上海票据交易所",
                "财产线索数": 999,
                "预估价值(亿)": 93,
                "价值档": "T1(≥10亿)x2.0",
                "司法标签": "执x2；终x1；失x0；限x3",
            }
        ]
        report = wl.finalize_report(wl.build_report(records, AS_OF, project_index=self.INDEX))
        self.assertTrue(report.prior_projects)
        self.assertIn("存量接洽主体再度出险", report.xml)
        self.assertIn("LANGJI1", report.xml)
        self.assertNotIn("附录J", report.xml)
        self.assertNotIn("不得直接引用旧结论", report.xml)

    def test_appendix_j_absent_without_index(self):
        """没索引就整段不出现，绝不阻断出稿。"""
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        self.assertEqual(report.prior_projects, [])
        self.assertNotIn("附录J", report.xml)
        self.assertNotIn("存量接洽主体再度出险", report.xml)


class OwnershipNoteTests(unittest.TestCase):
    """2026-12-09 用户质问「线索规模与体量明显不符是什么意思、附录F 只是复述」。

    原文案只有一句成因不明的结论，读者看不出不符在哪、差多少。现在要求：
    页面口径与自有口径两个数都摆出来，且说清是「没有可执行记录」还是
    「有记录但页面没给金额」——后者绝不能说成前者。
    """

    def _record(self, name, follow_text, clues=957, value=56, tags="执x0；终x0；失x0；限x0"):
        return {
            "债务人": name,
            "信号明细": "A10(/60d)",
            "信号日期": "2026-11-13",
            "窗口状态": "可触达",
            "财产线索数": clues,
            "预估价值(亿)": value,
            "价值档": "T1(≥10亿)x2.0",
            "司法标签": tags,
            "跟进记录": follow_text,
        }

    def test_zero_judicial_says_no_executable_record(self):
        rec = self._record(
            "内江鑫恩建设有限公司",
            "11-26查核(DSH)：四标签执0/终0/失0/限0；线索957条/预估56亿；"
            "股东：内江市市中区财政局(实际控制人/大股东)80.00%；内江汉安农村基础设施建设有限公司(国有企业)20.00%。",
        )
        detail = wl.ownership_detail(rec)
        self.assertIn("页面 957 条线索、预估 56 亿", detail)
        self.assertIn("一份可执行的记录都没有", detail)
        self.assertIn("内江市市中区财政局", detail)
        # 股东比例后缀必须剥掉，否则读起来像公司名的一部分
        self.assertNotIn("80.00%", detail)
        self.assertNotIn("20.00%", detail)

    def test_judicial_counts_without_amount_is_not_called_empty(self):
        """巴中那家：有 2 笔被执行但页面没给金额，不能说成「一份都没有」。"""
        rec = self._record(
            "巴中中企中誉科技发展有限公司",
            "11-24查核(本地CC)：四标签执2/终0/失0/限0；线索32条/预估21亿。",
            clues=32,
            value=21,
            tags="执x2；终x0；失x0；限x0",
        )
        detail = wl.ownership_detail(rec)
        self.assertNotIn("一份可执行的记录都没有", detail)
        self.assertIn("页面未给金额", detail)
        self.assertIn("被执行2", detail)

    def test_amount_gap_reports_order_of_magnitude(self):
        rec = self._record(
            "成都融创仁源房地产开发有限公司",
            "11-26复核(本地CC)：被执行总金额965.83万(4条)/终本标的总额728.27万(24条)/"
            "失信148.35万/限高1066.60万；注册资本5000万/员工18人；股东：融创西南房地产开发（集团）有限公司100%。",
            clues=999,
            value=787,
            tags="执x5；终x24；失x2；限x64",
        )
        detail = wl.ownership_detail(rec)
        self.assertIn("999+ 条线索", detail)
        self.assertIn("差 3 个数量级", detail)
        self.assertIn("注册资本 5000 万", detail)
        self.assertIn("员工 18 人", detail)
        self.assertIn("融创西南房地产开发", detail)
        self.assertNotIn("100%", detail)

    def test_short_puts_both_sides_side_by_side(self):
        rec = self._record("测试有限公司", "", clues=957, value=56)
        short = wl.ownership_short(rec)
        self.assertIn("957 条线索", short)
        self.assertIn("预估 56 亿", short)
        self.assertIn("被执行0/终本0/失信0/限高0", short)

    def test_flagged_observation_carries_numbers_not_just_verdict(self):
        """观察行正文必须带两侧数字，不能只剩下「对不上」三个字。"""
        rec = self._record("测试有限公司", "⚠疑似关联方资产混入")
        reason = wl.flag_reasons(rec)
        self.assertIn("957 条线索", reason)
        self.assertIn("被执行0", reason)


class RealestatePrefetchTests(unittest.TestCase):
    """出周报前用企查查 MCP 官方接口复核名单十家的取数闸门（2026-12-14 用户定版）。"""

    def setUp(self):
        import realestate_prefetch as rp

        self.rp = rp
        self.test_root = (ROOT / "tests" / ".tmp").resolve()
        self.tmp = (self.test_root / self._testMethodName).resolve()
        if self.tmp.exists():
            if self.test_root not in self.tmp.parents:
                raise RuntimeError("unsafe test cleanup target")
            shutil.rmtree(self.tmp)
        self.state = (self.tmp / "state").resolve()
        self.state.mkdir(parents=True)
        self.cfg = wl.Config(state_dir=self.state)

    def tearDown(self):
        if self.tmp.exists():
            if self.test_root not in self.tmp.parents:
                raise RuntimeError("unsafe test cleanup target")
            shutil.rmtree(self.tmp)

    def _write_facts(self, companies, aliases=None):
        payload = {"version": 1, "companies": companies}
        if aliases is not None:
            payload["aliases"] = aliases
        (self.state / "realestate_facts.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )

    def test_roster_flags_every_candidate_until_penetration_is_known(self):
        """十家里没核定穿透的一律点名要查，核定过的（有 faction/controller）不再要。"""
        report = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        rows = self.rp.roster(report, {}, {})
        self.assertEqual(len(rows), len(report.candidates))
        self.assertTrue(all(row["need"] for row in rows))
        first = report.candidates[0]
        facts = {first["qcc_name"]: {"controller": "张三", "faction": "某集团系"}}
        rows = self.rp.roster(report, facts, {})
        hit = next(row for row in rows if row["qcc_name"] == first["qcc_name"])
        self.assertFalse(hit["need"])
        self.assertTrue(hit["covered"])

    def test_merge_overwrites_fetched_fields_and_keeps_human_notes(self):
        self._write_facts(
            {"成都朗基恒兴建设集团有限公司": {"faction": "朗基系", "caution": "人工写的提醒", "as_of": "2026-11-19"}},
            aliases={"朗基系": "朗基地产集团有限公司"},
        )
        batch = {
            "as_of": "2026-12-03",
            "companies": {
                "成都朗基恒兴建设集团有限公司": {
                    "faction": "朗基系（更新）",
                    "controller": "李某（总持股比例 47.6955%，表决权比例 51.0011%）",
                    "projects": [
                        {
                            "发布/签订日期": "2019-06-24",
                            "土地位置": "成都青白江区青江中路以南",
                            "土地用途": "零售商业用地",
                            "面积(平方米)": 52813.83,
                            "成交价格(万元)": 13625.9681,
                        }
                    ],
                }
            },
        }
        result = self.rp.merge_batch(batch, self.state)
        self.assertEqual([item["name"] for item in result["updated"]], ["成都朗基恒兴建设集团有限公司"])
        data = json.loads((self.state / "realestate_facts.json").read_text(encoding="utf-8"))
        entry = data["companies"]["成都朗基恒兴建设集团有限公司"]
        self.assertEqual(entry["faction"], "朗基系（更新）")
        self.assertIn("47.6955%", entry["controller"])
        # 批次没给的说明字段保留人工原值，不被空值冲掉
        self.assertEqual(entry["caution"], "人工写的提醒")
        self.assertEqual(entry["as_of"], "2026-12-03")
        self.assertEqual(
            entry["projects"],
            ["2019-06-24｜成都青白江区青江中路以南｜零售商业用地｜面积 52813.83 ㎡｜成交 13625.9681 万元"],
        )
        self.assertIn("企查查", entry["source"])
        # 别名表不许在合并时丢掉
        self.assertEqual(data["aliases"], {"朗基系": "朗基地产集团有限公司"})

    def test_merge_refuses_to_guess_and_dry_run_writes_nothing(self):
        """只给了一句说明、没有任何系属/股东/实控人/项目的跳过；dry-run 不落盘。"""
        batch = {"as_of": "2026-12-03", "companies": {"某置业有限公司": {"caution": "还没查到"}}}
        result = self.rp.merge_batch(batch, self.state, dry_run=True)
        self.assertTrue(result["ok"])
        self.assertEqual([item["name"] for item in result["skipped"]], ["某置业有限公司"])
        self.assertFalse((self.state / "realestate_facts.json").exists())

    def test_only_what_was_found_is_written_and_nothing_else(self):
        """查到股东就只出股权行、不硬凑开发项目；一项没查到的企业正文里不出现。"""
        rs = wl.finalize_report(wl.build_report(fixture_records(), AS_OF))
        target, blank = rs.candidates[0], rs.candidates[1]
        facts = {
            target["qcc_name"]: {"holder": "某某控股 100%", "as_of": "2026-12-03"},
            blank["qcc_name"]: {"caution": "只写了句提醒，没有任何数据"},
        }
        wl_core = self.rp.facts_store
        wl_core.attach(rs, facts, {})
        self.assertEqual([item["qcc_name"] for item in rs.realestate], [target["qcc_name"]])
        lines = wl._equity_lines(rs, target)
        self.assertEqual(len(lines), 1)
        self.assertIn("<b>股权</b>", lines[0])
        self.assertIn("某某控股 100%", lines[0])
        self.assertEqual(wl._equity_lines(rs, blank), [])

    def test_prefetch_flag_pauses_then_resume_sends_without_duplicating(self):
        """带开关只冻结名单取数；不带开关续跑，名单不变、照常出稿。"""
        fake = FakeLark(fixture_records())
        result = wl.execute_weekly(self.cfg, AS_OF, process_runner=fake, prefetch_realestate=True)
        self.assertEqual(result["result"], "realestate_prefetch_required")
        self.assertEqual([c[3] for c in fake.calls if c[3] in ("docs", "im")], [])
        ledger = json.loads((self.state / "ledger" / "signal-w5-2026-11-26.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["status"], "fetched")
        prefetch = json.loads(Path(result["prefetch_file"]).read_text(encoding="utf-8"))
        self.assertEqual(len(prefetch["rows"]), result["candidate_count"])
        self.assertEqual(prefetch["need"], [row["name"] for row in prefetch["rows"]])
        self.assertEqual(prefetch["snapshot_filename"], ledger["snapshot_filename"])

        resume = FakeLark(fixture_records())
        done = wl.execute_weekly(self.cfg, AS_OF, process_runner=resume)
        self.assertEqual(done["result"], "weekly_report_sent")
        self.assertEqual([c[3] for c in resume.calls], ["docs", "im"])
        self.assertEqual(done["run_id"], result["run_id"])


class PiaojiaoMonthlyTests(unittest.TestCase):
    """2026-12-17 用户定版：票交所月榜连着两期的写「票交所逾期连续两期在榜」，不要只写单月。"""

    def _rec(self, **kw):
        base = {
            "信号源": "SRC票交所",
            "案号": "票交所202610-91511902MAEPBM4B05",
            "信号日期": "2026-11-13T00:00:00.000+08:00",
            "债务人": "测试置业有限公司",
            "历史备注": "",
            "跟进记录": "",
            "司法标签": "执x1；终x1；失x0；限x1",
        }
        base.update(kw)
        return base

    def test_consecutive_two_periods(self):
        rec = self._rec(
            历史备注="202610月榜入库(11-17)：本月在榜，上期(202609)未在池。\n"
            "12-16：202611月榜连续在榜（信号刷新见202611批，本条分数不动）"
        )
        self.assertEqual(wl.short_signal_text(rec), "票交所逾期连续两期在榜")
        candidate = wl._single_candidate(rec, AS_OF)
        self.assertEqual(candidate["evidence_short"], "票交所逾期连续两期在榜")
        self.assertTrue(
            candidate["evidence"].startswith("上海票据交易所逾期月榜连续两期在榜（2026 年 10 月、11 月）")
        )

    def test_consecutive_three_periods_counts_all(self):
        rec = self._rec(
            案号="票交所202609-91510106MA65LWBK8A",
            历史备注="｜11-17：202610月榜连续在榜（信号刷新见202610批，本条分数不动）"
            "｜12-16：202611月榜连续在榜（信号刷新见202611批，本条分数不动）",
        )
        self.assertEqual(wl.short_signal_text(rec), "票交所逾期连续三期在榜")
        self.assertTrue(
            wl._single_candidate(rec, AS_OF)["evidence"].startswith(
                "上海票据交易所逾期月榜连续三期在榜（2026 年 9 月、10 月、11 月）"
            )
        )

    def test_single_period_uses_list_month(self):
        rec = self._rec(
            案号="票交所202611-91510100MACMWD0335",
            历史备注="202611月榜入库(12-16)：本月在榜，上期(202610)未在池。",
        )
        self.assertEqual(wl.short_signal_text(rec), "票交所逾期在榜（2026 年 11 月期）")
        self.assertTrue(
            wl._single_candidate(rec, AS_OF)["evidence"].startswith(
                "上海票据交易所逾期月榜在榜（2026 年 11 月期）"
            )
        )

    def test_prior_list_not_in_pool_and_renamed_still_counted(self):
        prior = self._rec(
            案号="票交所202611-91511322MAC0CF3D06",
            历史备注="202611月榜入库(12-16)：本月在榜，上期(202610)月榜在榜但未入库。",
        )
        renamed = self._rec(
            案号="票交所202611-91510922MA635P7E56",
            历史备注="202611月榜入库(12-16)：本月在榜，202610 曾以「射洪市筑垒建设有限责任公司」入库、"
            "12-07 移出，本期名单已更新为现名。",
        )
        self.assertEqual(wl.short_signal_text(prior), "票交所逾期连续两期在榜")
        self.assertEqual(wl.short_signal_text(renamed), "票交所逾期连续两期在榜")


class SnapshotHookTests(unittest.TestCase):
    """周报发出后追加 04 快照：三条保障必须成立。

    1. 一次性运行不写（避免同一天点两次产生两个批次）
    2. 批次已存在不重写（幂等）
    3. 任何故障不抛异常（周报已发出，不能被快照拖垮）
    """

    def test_adhoc_and_preview_are_skipped(self):
        import datetime as dt

        for ledger in (
            {"report_kind": "weekly_report", "preview": True},
            {"report_kind": "other_report"},
            {},
        ):
            with self.subTest(ledger=ledger):
                got = wl._snapshot_after_send(
                    dt.datetime(2026, 12, 24, 16, 0), ledger, adhoc=True
                )
                self.assertTrue(got.get("ok"))
                self.assertIn("skipped", got)

    def test_adhoc_flag_wins_over_ledger_preview_field(self):
        """2026-12-22 实测教训：账本里的 preview 字段不可靠。

        查 9 个历史 adhoc 账本，preview 有 7 个是 None、1 个是 False、
        只有 1 个是 True。若按 ledger["preview"] 判断，真实点「立即运行」时
        会写出一堆同日杂批次。所以 adhoc 必须由调用点显式传入。
        """
        import datetime as dt

        # 账本写着 preview=False（12-10 那个真实 adhoc 账本就是如此），
        # 但调用点说是 adhoc → 必须跳过，绝不能去写表。
        for preview in (False, None, True):
            with self.subTest(preview=preview):
                got = wl._snapshot_after_send(
                    dt.datetime(2026, 12, 10, 16, 0),
                    {"report_kind": "weekly_report", "preview": preview},
                    adhoc=True,
                )
                self.assertTrue(got.get("ok"))
                self.assertIn("skipped", got)

    def test_execute_weekly_passes_adhoc_flag_to_snapshot(self):
        """接线契约：execute_weekly 必须把 adhoc 传给快照，不能只传账本。"""
        import inspect

        src = inspect.getsource(wl.execute_weekly)
        # 2026-12-23：签名扩展为带 frozen 输入与 writer 注入，断言收窄到关键契约。
        self.assertIn("_snapshot_after_send(", src)
        self.assertIn("adhoc=adhoc", src)

    def test_existing_batch_is_not_rewritten(self):
        """批次 20261221 已写过：应跳过而不是重建。"""
        import datetime as dt

        from snapshot import writer as _snap_writer  # noqa: F401  保留导入以验证模块可加载
        # 2026-12-23：改为注入「已含该批次」的离线替身。原先依赖真实表 04，
        # 在配有 runtime.json 的生产机/CI 上会被离线守卫替换成空替身而必挂。
        fake = OfflineSnapshotWriter()
        fake.batches.add("20261221")
        ledger = {"report_kind": "weekly_report", "issue_date": "2026-12-21", "list_keys": ["甲"]}
        got = wl._snapshot_after_send(
            dt.datetime(2026, 12, 21, 16, 0), ledger, adhoc=False, writer_module=fake
        )
        self.assertTrue(got.get("ok"))
        self.assertEqual(got.get("batch"), "20261221")
        self.assertIn("已存在", got.get("skipped", ""))
        self.assertEqual(fake.created, [])

    def test_failure_never_raises(self):
        """模拟读表故障：必须返回 ok=False，而不是把异常抛给周报。"""
        import datetime as dt

        class BrokenWriter(OfflineSnapshotWriter):
            def existing_batches(self, *args, **kwargs):
                raise RuntimeError("模拟网络故障")

        got = wl._snapshot_after_send(
            dt.datetime(2026, 12, 24, 16, 0),
            {"report_kind": "weekly_report", "issue_date": "2026-12-24", "list_keys": []},
            adhoc=False,
            writer_module=BrokenWriter(),
        )
        self.assertFalse(got.get("ok"))
        self.assertIn("模拟网络故障", got.get("error", ""))

    def test_lineup_taken_from_ledger(self):
        names, issue = wl._lineup_from_ledger(
            {"issue_date": "2026-12-17", "list_keys": ["甲", "乙", " 丙 "]}
        )
        self.assertEqual(issue, "2026-12-17")
        self.assertEqual(names, {"甲", "乙", "丙"})

    def test_lineup_handles_missing_keys(self):
        names, issue = wl._lineup_from_ledger({})
        self.assertEqual(names, set())
        self.assertIsNone(issue)


class ScoringSwitchTests(unittest.TestCase):
    """2026-12-22 定版：周报排序从旧公式切换到双分制。

    用户原话「直接切换双分制」。切换点是排序总分，不是重写全部逻辑：
    三个入口（rank_record / _group_key / single_order）都经过 order_score，
    bonus 在外层加，所以加成逻辑自动保留。

    这里锁两件事：① 默认就是双分制；② legacy 能回到旧值（对照组不能丢）。
    """

    def test_default_mode_is_dual(self):
        """未设 WEEKLY_SCORING 时默认 dual。

        必须在**没有该环境变量**的子进程里验：本进程的 SCORING_MODE 在导入时
        就定死了，若外部恰好设了 WEEKLY_SCORING=legacy（正是回测对照组的用法），
        直接断言本进程的值会把「正确行为」判成失败。
        """
        env = {k: v for k, v in os.environ.items() if k != "WEEKLY_SCORING"}
        out = subprocess.run(
            [sys.executable, "-X", "utf8", "-c",
             "import weekly_local as w; print(w.SCORING_MODE)"],
            cwd=str(Path(wl.__file__).parent),
            env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-800:])
        self.assertEqual(out.stdout.strip(), "dual")

    def test_dual_and_legacy_give_different_scores(self):
        """两套公式必须不同——若相等说明切换没生效，等于没改。"""
        rec = {
            "债务人": "测试企业",
            "信号源": "SRC票交所",
            "信号明细": "A10(票交所月榜未披露(月榜202611))x0.5^1d/60d≈9.9",
            "司法标签": "执x30；终x5；失x2；限x8",
            "财产线索数": 200,
            "预估价值(亿)": 12.0,
            "信号日期": "2026-12-20T00:00:00.000+08:00",
            "窗口状态": ["可触达"],
        }
        as_of = dt.datetime(2026, 12, 22, tzinfo=wl.TZ)
        dual = wl.dual_total(rec, as_of)
        legacy = wl.total_score(rec, as_of)
        self.assertNotEqual(dual, legacy)
        self.assertGreater(dual, 0)
        self.assertGreater(legacy, 0)

    def test_legacy_mode_restores_old_formula(self):
        rec = {
            "债务人": "测试企业",
            "信号源": "SRC票交所",
            "信号明细": "A10(票交所月榜未披露(月榜202611))x0.5^1d/60d≈9.9",
            "司法标签": "执x3；终x0；失x0；限x0",
            "财产线索数": 50,
            "预估价值(亿)": 2.0,
            "信号日期": "2026-12-20T00:00:00.000+08:00",
            "窗口状态": ["可触达"],
        }
        as_of = dt.datetime(2026, 12, 22, tzinfo=wl.TZ)
        original = wl.SCORING_MODE
        try:
            wl.SCORING_MODE = "legacy"
            self.assertEqual(wl.order_score(rec, as_of), wl.total_score(rec, as_of))
        finally:
            wl.SCORING_MODE = original

    def test_group_score_uses_strongest_risk_and_summed_opportunity(self):
        """集团：风险取最强成员（曝光由最出险的represent），机会按成员累加后打折。"""
        as_of = dt.datetime(2026, 12, 22, tzinfo=wl.TZ)
        strong = {
            "债务人": "强", "信号源": "SRC票交所",
            "信号明细": "A10(票交所月榜未披露)x0.5^1d/60d",
            "司法标签": "执x80；终x20；失x5；限x30",
            "财产线索数": 500, "预估价值(亿)": 60.0,
            "信号日期": "2026-12-20T00:00:00.000+08:00", "窗口状态": ["可触达"],
        }
        weak = {
            "债务人": "弱", "信号源": "SRC集团反查",
            "信号明细": "Σ=0(执行类全干净)", "司法标签": "执x0；终x0；失x0；限x0",
            "财产线索数": 10, "预估价值(亿)": 0.5,
            "信号日期": "2026-12-20T00:00:00.000+08:00", "窗口状态": ["可触达"],
        }
        only_strong = wl.group_order_score([strong], as_of)
        both = wl.group_order_score([strong, weak], as_of)
        # 加入一个弱成员，集团分不应下降（机会可累加、风险取最大）
        self.assertGreaterEqual(both, only_strong - 0.01)


class CrossValidationTests(unittest.TestCase):
    """2026-12-22 用户定版：交叉验证与川渝地域闸门。

    用户原话：「只要川渝的」+「和票交所重合的企业不要重复登记，但打分可以提高」。

    这里锁三件事：
      ① 地域闸门只拦「明确在外省」的，判不出就放行（不砍真商机）
      ② 集团成员不受地域限制（母体在外省也要参与风险判断）
      ③ 交叉命中靠**延长半衰期**提分，不是直接加常数
    """

    def setUp(self):
        sys.path.insert(0, str(ROOT))
        from snapshot import scoring as sc
        self.sc = sc
        self.as_of = dt.datetime(2026, 12, 22, 16, 0, tzinfo=sc.CST)

    def _rec(self, name="测试企业", **over):
        rec = {
            "债务人": name,
            "信号源": "SRC票交所",
            "信号明细": "A10(票交所月榜未披露(月榜202611))x0.5^1d/60d≈9.9",
            "司法标签": "执x20；终x5；失x2；限x8",
            "财产线索数": 200,
            "预估价值(亿)": 12.0,
            "信号日期": "2026-12-20T00:00:00.000+08:00",
            "窗口状态": ["可触达"],
        }
        rec.update(over)
        return rec

    def test_region_gate_blocks_only_known_other_provinces(self):
        """地域：川渝放行、外省拦截、无地名放行（判不出不砍）。"""
        for name in ("成都空港一心湖建设有限公司", "重庆百盐乡村建设有限公司",
                     "四川中科达信建设发展有限公司", "奉节县白盐工程勘察设计有限公司"):
            self.assertTrue(wl.in_target_region({"债务人": name}), f"{name} 应判在川渝")
        for name in ("宁波远懿昌邦投资管理合伙企业（有限合伙）", "西安百益实业有限公司",
                     "上海协信小镇建设发展有限公司", "北京某某科技有限公司"):
            self.assertFalse(wl.in_target_region({"债务人": name}), f"{name} 应判在外省")
        # 无地名 → 放行。这条是特意留的口子，改动前先想清楚误杀代价。
        for name in ("朗基地产集团有限公司", "某某无名企业有限公司"):
            self.assertTrue(wl.in_target_region({"债务人": name}), f"{name} 判不出，应放行")

    def test_branch_office_uses_its_own_location(self):
        """分公司按「分公司所在地」判，不按母体注册地（2026-12-22 修的真实误杀）。

        「福建中宏达建设发展有限公司武隆分公司」：母体在福建，经营地在重庆武隆。
        业务半径看的是能上门的那个地址，第一版按母体地名拦掉了它，是错的。
        """
        branch = {"债务人": "福建中宏达建设发展有限公司武隆分公司"}
        self.assertTrue(wl.in_target_region(branch), "武隆属重庆，应放行")
        # 反向：母体在川渝、分公司在外省 → 应拦
        reverse = {"债务人": "成都某某建设有限公司宁波分公司"}
        self.assertFalse(wl.in_target_region(reverse), "宁波分公司应拦")

    def test_group_member_bypasses_region_gate(self):
        """集团成员不受地域限制——母体注册在外省也要参与风险判断。"""
        member = {"债务人": "宁波远吉朗融投资管理合伙企业", "集团归属": "朗基系"}
        self.assertTrue(wl._is_group_member(member))
        self.assertFalse(wl.in_target_region(member), "该名称本身判在外省")
        solo = {"债务人": "宁波远吉朗融投资管理合伙企业", "集团归属": "独立企业(待核)"}
        self.assertFalse(wl._is_group_member(solo))

    def test_cross_hit_extends_halflife_not_base_score(self):
        """交叉命中提分靠延长半衰期，不是加常数。"""
        single = self._rec()
        cross = self._rec(**{"交叉验证源": ["票交所", "欠税"], "交叉命中数": 2})
        self.assertFalse(self.sc.is_cross_hit(single))
        self.assertTrue(self.sc.is_cross_hit(cross))
        self.assertEqual(self.sc.halflife_for(single, "票交所·当期在榜"), 120)
        self.assertEqual(self.sc.halflife_for(cross, "票交所·当期在榜"), 180)

    def test_cross_hit_matters_most_for_old_signals(self):
        """越老的信号，交叉命中拉开的差距越大——这正是设计意图。

        新信号刚发生，本来就该高分，不该因「更可信」再抬高；
        老信号靠单源会快速衰减，交叉命中让它衰减得慢一点。
        """
        day0 = self._rec()
        day0_cross = self._rec(**{"交叉验证源": ["票交所", "欠税"], "交叉命中数": 2})
        near_gap = self.sc.risk_score(day0_cross, self.as_of) - self.sc.risk_score(day0, self.as_of)

        old = self._rec(**{"信号日期": "2026-06-25T00:00:00.000+08:00"})
        old_cross = self._rec(**{"信号日期": "2026-06-25T00:00:00.000+08:00",
                                 "交叉验证源": ["票交所", "欠税"], "交叉命中数": 2})
        old_gap = self.sc.risk_score(old_cross, self.as_of) - self.sc.risk_score(old, self.as_of)

        self.assertGreaterEqual(near_gap, -0.01)
        self.assertGreater(old_gap, near_gap, "老信号的交叉命中收益应更大")

    def test_cross_count_tolerates_string_and_missing(self):
        """交叉命中数容忍字符串/多选列表；字段缺失时按源个数推算，取较大值。"""
        sc = self.sc
        self.assertEqual(sc.cross_count({"交叉验证源": "票交所,欠税"}), 2)
        self.assertEqual(sc.cross_count({"交叉验证源": ["票交所", "欠税", "执行"]}), 3)
        self.assertEqual(sc.cross_count({}), 0)
        # 字段写 3、实际只填 2 源 → 取较大值，宁可认多源也不错判
        self.assertEqual(sc.cross_count({"交叉命中数": 3, "交叉验证源": ["票交所", "欠税"]}), 3)

    def test_cross_hit_bonus_is_additive_not_exclusive(self):
        """交叉命中是「状态」，与「本期变化」这个「事件」可叠加。"""
        rec = self._rec(**{"交叉验证源": ["票交所", "欠税"], "交叉命中数": 2})
        plain = self._rec()
        no_change = {"fresh": set(), "changed_names": set()}
        self.assertEqual(wl._row_bonus([plain], 0, False, no_change), 0.0)
        self.assertEqual(wl._row_bonus([rec], 0, False, no_change), wl.CROSS_HIT_BONUS)
        # 本周新查核 +4 与交叉命中 +3 同时命中 → 7
        fresh = {"fresh": {"测试企业"}, "changed_names": set()}
        self.assertEqual(
            wl._row_bonus([rec], 0, False, fresh),
            wl.FRESH_SIGNAL_BONUS + wl.CROSS_HIT_BONUS,
        )


class TaxSourceTests(unittest.TestCase):
    """欠税源（2026-12-22 接入）。

    数据来自企查查 QSGGCount，抓取脚本早就在抓，只是 spool 层丢弃了 qian。
    这一组测试锁住三件事：三态语义、自动推导交叉源、不重复计分。
    """

    def setUp(self):
        sys.path.insert(0, str(ROOT))
        from snapshot import scoring
        self.sc = scoring

    def test_tax_three_states_not_merged(self):
        """None=未查 / 0=查过无欠税 / >0=有欠税。三者绝不能合并。"""
        sc = self.sc
        self.assertIsNone(sc.tax_notices({}))
        self.assertEqual(sc.tax_notices({"欠税公告数": 0}), 0)
        self.assertEqual(sc.tax_notices({"欠税公告数": 37}), 37)
        self.assertFalse(sc.has_tax({"欠税公告数": 0}), "0 不算有欠税")
        self.assertFalse(sc.has_tax({}), "未查不算有欠税")
        self.assertTrue(sc.has_tax({"欠税公告数": 1}))

    def test_tax_zero_is_valid_value_not_falsy(self):
        """0 是有效值。用 `if not v` 判空会把「查过没欠税」误判成「没查」。"""
        row = {"欠税公告数": 0}
        self.assertIsNotNone(self.sc.tax_notices(row))
        # 列表包裹也要能读
        self.assertEqual(self.sc.tax_notices({"欠税公告数": [12]}), 12)
        # 迁移期兼容：字段未建时串在司法标签里
        self.assertEqual(self.sc.tax_notices({"司法标签": "执x3；终x1；失x0；限x2；欠x9"}), 9)

    def test_tax_plus_piaojiao_derives_cross_hit(self):
        """票交所 + 有欠税 → 自动构成交叉命中，不依赖人工填字段。"""
        sc = self.sc
        row = {"信号源": "SRC票交所", "信号明细": "未披露", "欠税公告数": 5}
        self.assertEqual(sc.derived_cross_sources(row), {"票交所", "欠税"})
        self.assertTrue(sc.is_cross_hit(row))
        self.assertEqual(sc.halflife_for(row, "票交所·当期在榜"), 180)

    def test_tax_zero_does_not_create_cross_hit(self):
        """查过无欠税不构成第二个源——否则「没问题」会被当成证据提分。"""
        sc = self.sc
        row = {"信号源": "SRC票交所", "信号明细": "未披露", "欠税公告数": 0}
        self.assertEqual(sc.derived_cross_sources(row), {"票交所"})
        self.assertFalse(sc.is_cross_hit(row))
        self.assertEqual(sc.halflife_for(row, "票交所·当期在榜"), 120)

    def test_tax_only_is_not_cross_hit(self):
        """只有欠税、没有其他源 → 单源，不构成交叉命中。"""
        sc = self.sc
        row = {"欠税公告数": 50}
        self.assertEqual(sc.derived_cross_sources(row), {"欠税"})
        self.assertFalse(sc.is_cross_hit(row))

    def test_judicial_not_auto_counted_as_cross_source(self):
        """司法/破产不进自动推导——它们已在风险公式 js 项里计过，再当源是重复计分。"""
        sc = self.sc
        row = {"信号源": "SRC票交所", "信号明细": "未披露",
               "司法标签": "执x20；终x5；失x3；限x9", "破产申请": 1}
        derived = sc.derived_cross_sources(row)
        self.assertNotIn("执行", derived)
        self.assertNotIn("破产网", derived)

    def test_declared_and_derived_union(self):
        """人工声明的源与数据推导的源取并集，互不覆盖。"""
        sc = self.sc
        row = {"交叉验证源": ["执行"], "欠税公告数": 3}
        self.assertEqual(sc.cross_sources(row), {"执行", "欠税"})
        self.assertEqual(sc.cross_count(row), 2)

    def test_tax_raises_score_for_old_signal(self):
        """欠税作为第二源，让老信号衰减更慢（分更高），且不改风险分公式。"""
        sc = self.sc
        base = {"信号日期": "2026-06-25T00:00:00.000+08:00",
                "信号源": "SRC票交所", "信号明细": "未披露",
                "司法标签": "执x5；终x2；失x0；限x3", "财产线索数": 100,
                "预估价值(亿)": 3.0, "窗口状态": "可触达"}
        with_tax = dict(base, 欠税公告数=12)
        with_zero = dict(base, 欠税公告数=0)
        as_of = dt.datetime(2026, 12, 22, tzinfo=sc.CST)
        s_tax = sc.risk_score(with_tax, as_of)
        s_zero = sc.risk_score(with_zero, as_of)
        self.assertGreater(s_tax, s_zero, "有欠税应更高——因为半衰期延长")
        # 交叉命中只改半衰期，不该动 base/core：新鲜度之比应恰为 180/120 的指数比
        import math
        expect = 0.5 ** (180 / 180) / (0.5 ** (180 / 120))
        self.assertAlmostEqual(s_tax / s_zero, expect, places=2)


class BusinessAuditRegressionTests(unittest.TestCase):
    """破产预重整业务与评分审计回归测试。"""

    def setUp(self):
        sys.path.insert(0, str(ROOT))
        from snapshot import scoring
        self.sc = scoring
        self.as_of = dt.datetime(2026, 12, 22, 0, 0, tzinfo=scoring.CST)

    def _rec(self, **over):
        base = {
            "债务人": "成都测试实业有限公司",
            "信号源": "SRC票交所",
            "信号明细": "A10(票交所在榜)x0.5^2d/60d=9.7",
            "司法标签": "执x1；终x0；失x0；限x0",
            "财产线索数": 100,
            "预估价值(亿)": 10.0,
            "信号日期": "2026-12-20T00:00:00.000+08:00",
            "窗口状态": ["可触达"],
        }
        base.update(over)
        return base

    def test_risk_score_monotonic_across_judicial_states_and_orthogonal_to_clues(self):
        """查过全0 < 未查 < 轻度司法(执x1) < 中度司法(执x5终x2)，且财产线索数不污染风险分。"""
        zero = self.sc.risk_score(self._rec(司法标签="执x0；终x0；失x0；限x0"), self.as_of)
        unknown = self.sc.risk_score(self._rec(司法标签=""), self.as_of)
        light = self.sc.risk_score(self._rec(司法标签="执x1；终x0；失x0；限x0"), self.as_of)
        medium = self.sc.risk_score(self._rec(司法标签="执x5；终x2；失x0；限x0"), self.as_of)
        self.assertLess(zero, unknown)
        self.assertLess(unknown, light)
        self.assertLess(light, medium)
        # 正交性：改财产线索数不应改变风险分
        high_clue = self.sc.risk_score(self._rec(财产线索数=999), self.as_of)
        low_clue = self.sc.risk_score(self._rec(财产线索数=0), self.as_of)
        self.assertEqual(high_clue, low_clue)

    def test_parse_judicial_supports_separator_variants_and_classify_source_handles_piaojiao(self):
        self.assertEqual(self.sc.parse_judicial("执×3；终X2；失x1；限×4"), {"执": 3, "终": 2, "失": 1, "限": 4})
        self.assertEqual(self.sc.classify_source(self._rec()), "票交所·当期在榜")
        self.assertEqual(
            self.sc.classify_source(self._rec(信号源="SRC票交所(202609延迟披露)", 信号明细="延迟披露")),
            "票交所·延迟披露",
        )

    def test_opp_score_caps_free_page_9999_ceiling(self):
        capped = self._rec(**{"预估价值(亿)": 9999, "历史备注": "企查查免费页面封顶9999+亿"})
        normal_10 = self._rec(**{"预估价值(亿)": 10.0, "历史备注": ""})
        self.assertEqual(
            self.sc.opp_score(capped, self.as_of),
            self.sc.opp_score(normal_10, self.as_of),
        )

    def test_days_since_handles_iso_date_and_full_year_check_date(self):
        jan_as_of = dt.datetime(2027, 1, 5, 0, 0, tzinfo=self.sc.CST)
        rec = {"信号日期": None, "查核日期": "2026-12-20"}
        self.assertEqual(self.sc.days_since(rec, jan_as_of), 16)

    def test_bankruptcy_count_reads_latest_followup_not_oldest(self):
        rec = {
            "历史备注": "11-20查核(DSH)：破产申请0。",
            "跟进记录": "12-22查核(DSH)：破产申请2。",
        }
        self.assertEqual(wl.bankruptcy_count(rec), 2)
        self.assertTrue(wl.bankruptcy_open(rec))

    def test_region_gate_joint_stock_company_with_out_of_region_branch(self):
        """「股份有限公司北京分公司」不能被前面的「股份」误截断成重庆本地。"""
        rec = {"债务人": "重庆某某股份有限公司北京分公司"}
        self.assertFalse(wl.in_target_region(rec))


if __name__ == "__main__":
    unittest.main(verbosity=2)