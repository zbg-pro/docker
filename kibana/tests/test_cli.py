# -*- coding: utf-8 -*-
"""CLI 层单元测试: 参数解析与入口校验"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kibana


class TestCli(unittest.TestCase):
    def test_parse_args_defaults(self):
        """无位置参数 → env=None 进菜单形态, 默认 15m/200"""
        a = kibana.parse_args([])
        self.assertIsNone(a.env)
        self.assertIsNone(a.query)
        self.assertEqual(a.last, "15m")
        self.assertEqual(a.limit, 200)
        self.assertFalse(a.json)
        self.assertFalse(a.init)

    def test_parse_args_full(self):
        """全参数解析正确"""
        a = kibana.parse_args(["dev", "error", "--last", "2h",
                               "--limit", "50", "--json"])
        self.assertEqual(a.env, "dev")
        self.assertEqual(a.query, "error")
        self.assertEqual(a.last, "2h")
        self.assertEqual(a.limit, 50)
        self.assertTrue(a.json)

    def test_parse_args_last_invalid(self):
        """--last 15x → run_query 开头即报时间窗非法 (先于配置校验)"""
        with self.assertRaises(SystemExit) as ctx:
            kibana.run_query(["dev", "x", "--last", "15x", "--limit", "10", "--json"])
        self.assertIn("时间窗", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
