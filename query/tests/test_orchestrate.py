# -*- coding: utf-8 -*-
"""编排器（orchestrate.py）的离线测试：步骤序列、JSON 提取、归档闸门判定。

只测纯函数，不跑子进程、不触网。
"""
from __future__ import annotations

import os
import sys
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
