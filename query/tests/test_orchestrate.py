# -*- coding: utf-8 -*-
"""编排器（orchestrate.py）的离线测试：步骤序列、JSON 提取、归档闸门判定。

只测纯函数，不跑子进程、不触网。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT))

import orchestrate as orch  # noqa: E402


class FinishPlanTests(unittest.TestCase):
    def test_finish_steps_are_ordered_and_templated(self):
        plan = orch.build_finish_steps()
        self.assertEqual([s for s, _ in plan], ["dry-run", "write-one", "write-rest", "verify", "notify"])
        for _, template in plan:
            self.assertIn("{run}", template)
            self.assertIn("--run-id", template)
        # 写类步骤必须显式 --live，读类步骤不得带 --live
        live = {"write-one", "write-rest", "notify"}
        for stage, template in plan:
            self.assertEqual("--live" in template, stage in live, stage)

    def test_archive_steps_cover_full_loop_and_retry_notify(self):
        plan = orch.build_archive_steps()
        self.assertEqual([s for s, _ in plan], ["archive-plan", "archive-write", "archive-purge", "notify-retry"])
        for stage, template in plan:
            if stage != "archive-plan":
                self.assertIn("--live", template, stage)

    def test_run_id_substitution(self):
        plan = orch.build_finish_steps()
        argv = [a.replace("{run}", "spool-20261222-x") for a in plan[1][1]]
        self.assertEqual(argv, ["write-one", "--run-id", "spool-20261222-x", "--live"])


class ExtractJsonTests(unittest.TestCase):
    def test_picks_last_json_among_noise(self):
        text = 'LARK_ARGV ["im","+messages-send"]\n{"ok":true,"run_id":"a"}\n{"ok":true,"sent":true}'
        self.assertEqual(orch.extract_json(text)["sent"], True)

    def test_none_when_no_json(self):
        self.assertIsNone(orch.extract_json("panic: boom"))

    def test_nested_payload_returns_outer_object_not_inner(self):
        """2026-12-23 缺陷回归：select 输出含嵌套 selection 时必须返回外层。

        旧实现逐个左花括号覆盖 best，最终留下最内层子对象，
        表现为 select 成功却报「解析 run_id 失败」。
        """
        text = '{"run_id":"spool-20261223-x","state":"selected","selection":{"fresh_candidates":1,"records":[]}}'
        got = orch.extract_json(text)
        self.assertEqual(got.get("run_id"), "spool-20261223-x")
        self.assertEqual(got.get("state"), "selected")
        self.assertIn("selection", got)

    def test_later_flat_json_still_wins(self):
        """多个平级对象时取最后一个——保持既有约定，不被本次修复改变。"""
        text = '{"run_id":"r1","selection":{"fresh_candidates":2}}\nnoise\n{"note":"tail"}'
        got = orch.extract_json(text)
        self.assertEqual(got.get("note"), "tail")


class StartCommandTests(unittest.TestCase):
    """start 必须区分「正常跳过」与「失败」。"""

    def setUp(self):
        self._orig_run_step = orch.run_step
        self._orig_state = orch.STATE_FILE
        self.tmpdir = Path(tempfile.mkdtemp(prefix="orch-"))
        orch.STATE_FILE = self.tmpdir / "state" / "_orchestrate.json"

    def tearDown(self):
        orch.run_step = self._orig_run_step
        orch.STATE_FILE = self._orig_state
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_already_ran_today_is_not_a_failure(self):
        """当日已有批次时应报「跳过」并退出 0，而不是解析失败退出 1。"""
        orch.run_step = lambda argv: (
            0,
            '{"run_id":"spool-20261223-y","state":"already_ran_today",'
            '"skipped":true,"existing_batches":["spool-20261223-x"]}',
        )
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = orch.cmd_start(None)
        self.assertEqual(code, 0)
        self.assertIn("跳过", out.getvalue())
        # 不得写入当前批次，避免 finish 去找一个不存在的 run
        self.assertFalse(orch.STATE_FILE.exists())

    def test_selected_writes_run_id(self):
        orch.run_step = lambda argv: (
            0,
            '{"run_id":"spool-20261223-z","state":"selected","selection":{"fresh_candidates":3}}',
        )
        with contextlib.redirect_stdout(io.StringIO()):
            code = orch.cmd_start(None)
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(orch.STATE_FILE.read_text(encoding="utf-8"))["run_id"], "spool-20261223-z"
        )

    def test_missing_run_id_still_fails(self):
        orch.run_step = lambda argv: (0, '{"ok":true}')
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            code = orch.cmd_start(None)
        self.assertEqual(code, 1)


class ArchiveGateTests(unittest.TestCase):
    def test_notify_archive_block_is_recognized(self):
        self.assertTrue(orch.is_archive_gate_block("notify", "请先执行 archive-plan → archive-write --live → archive-purge --live，归档闭环后才允许 notify"))
        self.assertTrue(orch.is_archive_gate_block("notify", "本批查出注销/吊销未归档"))

    def test_other_stages_do_not_trigger_archive_retry(self):
        self.assertFalse(orch.is_archive_gate_block("write-rest", "归档 失败了也照样直接 fail"))
        self.assertFalse(orch.is_archive_gate_block("notify", "lark 非零退出"))
        self.assertFalse(orch.is_archive_gate_block("notify", "发送超时：本批注销/吊销0家"))


if __name__ == "__main__":
    unittest.main()
