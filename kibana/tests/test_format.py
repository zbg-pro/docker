# -*- coding: utf-8 -*-
"""输出层单元测试: 表格对齐/ANSI 高亮/JSONL 转义/空结果"""
import json
import sys
import os
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kibana


def _rows():
    return [
        {"ts": "2026-12-07T10:00:00.000Z", "service": "app-alpha",
         "level": "ERROR", "message": "boom happened"},
        {"ts": "2026-12-07T10:01:00.000Z", "service": "b",
         "level": "INFO", "message": "ok"},
    ]


class TestFormat(unittest.TestCase):
    def test_fmt_rows_alignment(self):
        """两行数据各列起始位置对齐"""
        out = kibana.fmt_rows(_rows())
        line1, line2 = out.splitlines()[0], out.splitlines()[1]
        # service 列与 message 列在两行中的起始位置一致
        self.assertEqual(line1.find("app-alpha"), line2.find("b"))
        self.assertEqual(line1.find("boom"), line2.find("ok"))

    def test_highlight_ansi(self):
        """highlight 命中处包红色 ANSI 码"""
        out = kibana.fmt_rows(_rows(), highlight="boom")
        self.assertIn("\033[31;1m", out)
        self.assertIn("boom", out)
        # 不带 highlight 时无 ANSI 码
        plain = kibana.fmt_rows(_rows())
        self.assertNotIn("\033[", plain)

    def test_jsonl_escape(self):
        """消息含引号与换行时 JSONL 无损往返"""
        rows = [{"ts": "t", "service": "s", "level": "L",
                 "message": "he said \"hi\"\nline2 中文"}]
        lines = kibana.fmt_jsonl(rows).strip().splitlines()
        self.assertEqual(len(lines), 1)
        parsed = json.loads(lines[0])
        self.assertEqual(parsed["message"], "he said \"hi\"\nline2 中文")

    def test_empty_rows(self):
        """空结果给提示而非空串"""
        self.assertIn("无匹配日志", kibana.fmt_rows([]))


if __name__ == "__main__":
    unittest.main()
