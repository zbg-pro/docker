# -*- coding: utf-8 -*-
"""配置层单元测试"""
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kibana


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg_path = os.path.join(self.tmp, "config.json")

    def test_save_load_roundtrip(self):
        """密码含引号/反斜杠/中文时 json 无损往返"""
        cfg = {"dev": {"kibana": "https://x.example.com", "dataView": "id-1",
                       "username": "u", "password": "p@ss'wo\\rd\"中文"},
               "prod": {"kibana": "", "dataView": ""}}
        kibana.save_config(self.cfg_path, cfg)
        self.assertEqual(kibana.load_config(self.cfg_path), cfg)

    def test_file_mode_600(self):
        """config.json 落盘权限必须 600"""
        kibana.save_config(self.cfg_path, kibana.DEFAULT_CONFIG)
        mode = stat.S_IMODE(os.stat(self.cfg_path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_load_config_bad_json(self):
        """config.json 手编出语法错 → SystemExit 提示行号与 --init, 不裸 traceback"""
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write('{"dev": {"kibana": "https://x",}}')  # 多逗号, 语法错
        with self.assertRaises(SystemExit) as ctx:
            kibana.load_config(bad)
        self.assertIn("--init", str(ctx.exception))

    def test_require_env_missing_field(self):
        """字段为空时提示 --init 引导"""
        cfg = {"prod": {"kibana": "", "dataView": ""}}
        with self.assertRaises(SystemExit) as ctx:
            kibana.require_env(cfg, "prod")
        self.assertIn("--init", str(ctx.exception))

    def test_require_env_no_such_env(self):
        """环境不存在时同样提示 --init"""
        cfg = {"dev": {"kibana": "https://x", "dataView": "d"}}
        with self.assertRaises(SystemExit) as ctx:
            kibana.require_env(cfg, "prod")
        self.assertIn("--init", str(ctx.exception))

    def test_example_json_valid(self):
        """仓库内 config.example.json 可被解析且键结构与 DEFAULT_CONFIG 一致"""
        example = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "config.example.json")
        loaded = kibana.load_config(example)
        self.assertEqual(sorted(loaded.keys()), sorted(kibana.DEFAULT_CONFIG.keys()))
        for env in loaded:
            self.assertEqual(sorted(loaded[env].keys()),
                             sorted(kibana.DEFAULT_CONFIG[env].keys()))


if __name__ == "__main__":
    unittest.main()
