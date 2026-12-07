# -*- coding: utf-8 -*-
"""CLI 层单元测试: 参数解析与入口校验"""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kibana


class TestCli(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self._orig_cache = kibana.CACHE_DIR
        kibana.CACHE_DIR = self.tmp

    def tearDown(self):
        kibana.CACHE_DIR = self._orig_cache

    def test_parse_args_defaults(self):
        """无位置参数 → env=None 进菜单形态, 默认 15m/200; 文案不含误导性 KQL"""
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


    def test_run_query_end_to_end(self):
        """完整链路: config → 登录 → 搜索 → 输出; fn 契约 2 元组不被 3 元组击穿"""
        import io
        import contextlib
        import threading
        from http.server import BaseHTTPRequestHandler as B, HTTPServer
        self._orig_cfg = kibana.CONFIG_PATH
        kibana.CONFIG_PATH = os.path.join(self.tmp, "config.json")

        class MockSearch(B):
            def log_message(self, *a):
                pass

            def handle_one_request(self):
                try:
                    return super().handle_one_request()
                except Exception:
                    import traceback
                    traceback.print_exc(file=sys.stderr)
                    raise

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                if self.path == "/internal/security/login":
                    self.send_response(200)
                    self.send_header("Set-Cookie", "security/sid=mock_sid")
                    self.end_headers()
                    self.wfile.write(b"{}")
                elif self.path == "/internal/search/es":
                    es = body.get("params", {}).get("body", {})
                    assert es.get("size") == 3, "size 应透传到 ES DSL"
                    resp = {"rawResponse": {"hits": {"hits": [
                        {"_source": {"@timestamp": "t1", "level": "ERROR",
                                     "app": "a1", "message": "boom"}}]}}}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode())
                elif self.path == "/api/features":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), MockSearch)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            # base 换成本 mock
            kibana.save_config(kibana.CONFIG_PATH, {
                "e1": {"kibana": f"http://127.0.0.1:{srv.server_address[1]}",
                       "dataView": "dv-x", "username": "u", "password": "p"}})
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = kibana.run_query(["e1", "error", "--last", "1h",
                                       "--limit", "3", "--json"])
            out = buf.getvalue()
            self.assertEqual(rc, 0)
            self.assertIn("boom", out)
        finally:
            srv.shutdown()
            srv.server_close()
            kibana.CONFIG_PATH = self._orig_cfg


    def test_search_error_surfaced(self):
        """搜索返回 400+parsing_exception → SystemExit 文案含错误详情与 F12 指引,
        绝不静默变成「无匹配日志」(评审 Critical 发现 1)"""
        import io
        import contextlib
        import threading
        from http.server import BaseHTTPRequestHandler as B, HTTPServer

        class Mock400(B):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                self.rfile.read(n) if n else None
                if self.path == "/internal/security/login":
                    self.send_response(200)
                    self.send_header("Set-Cookie", "security/sid=mock_sid")
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    body = json.dumps({"statusCode": 400, "message":
                                       "parsing_exception: [language] query malformed"}).encode()
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), Mock400)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self._orig_cfg = kibana.CONFIG_PATH
        kibana.CONFIG_PATH = os.path.join(self.tmp, "config.json")
        try:
            kibana.save_config(kibana.CONFIG_PATH, {
                "e1": {"kibana": f"http://127.0.0.1:{srv.server_address[1]}",
                       "dataView": "dv-x", "username": "u", "password": "p"}})
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as ctx:
                    kibana.run_query(["e1", "error", "--last", "1h", "--json"])
            self.assertIn("parsing_exception", str(ctx.exception))
            self.assertIn("F12", str(ctx.exception))
            self.assertNotIn("无匹配日志", out.getvalue())
        finally:
            srv.shutdown()
            srv.server_close()
            kibana.CONFIG_PATH = self._orig_cfg

    def test_setup_env_config_writes_title(self):
        """引导选择数据视图后写回的必须是 title(索引模式), 不是 UUID(复审 Critical)"""
        import io
        import contextlib
        import threading
        from http.server import BaseHTTPRequestHandler as B, HTTPServer

        class MockDv(B):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/api/data_views":
                    body = json.dumps({"data_view": [
                        {"id": "uuid-xyz", "title": "logs-*"}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/api/features":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                self.rfile.read(n) if n else None
                self.send_response(200)
                self.send_header("Set-Cookie", "security/sid=mock_sid")
                self.end_headers()
                self.wfile.write(b"{}")

        srv = HTTPServer(("127.0.0.1", 0), MockDv)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self._orig_cfg = kibana.CONFIG_PATH
        kibana.CONFIG_PATH = os.path.join(self.tmp, "config.json")
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            cfg = {"prod": {"kibana": base, "dataView": "",
                            "username": "u", "password": "p"}}
            kibana.save_config(kibana.CONFIG_PATH, cfg)
            with contextlib.redirect_stdout(io.StringIO()):
                with unittest.mock.patch("builtins.input",
                                         side_effect=lambda *a: "1"):
                    ecfg = kibana.setup_env_config(cfg, "prod")
            self.assertEqual(ecfg["dataView"], "logs-*")  # title 而非 uuid
        finally:
            srv.shutdown()
            srv.server_close()
            kibana.CONFIG_PATH = self._orig_cfg

    def test_run_query_empty_result_jsonl(self):
        """空结果 + --json: stdout 无输出(管道安全), 提示走 stderr"""
        import io
        import contextlib
        import threading
        from http.server import BaseHTTPRequestHandler as B, HTTPServer

        class MockEmpty(B):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                self.rfile.read(n) if n else None
                if self.path == "/internal/security/login":
                    self.send_response(200)
                    self.send_header("Set-Cookie", "security/sid=mock_sid")
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    resp = {"rawResponse": {"hits": {"hits": []}}}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode())

        srv = HTTPServer(("127.0.0.1", 0), MockEmpty)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self._orig_cfg = kibana.CONFIG_PATH
        kibana.CONFIG_PATH = os.path.join(self.tmp, "config.json")
        try:
            kibana.save_config(kibana.CONFIG_PATH, {
                "e1": {"kibana": f"http://127.0.0.1:{srv.server_address[1]}",
                       "dataView": "dv-x", "username": "u", "password": "p"}})
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = kibana.run_query(["e1", "nomatch", "--last", "1h",
                                       "--limit", "3", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(out.getvalue().strip(), "")  # stdout 纯净
            self.assertIn("无匹配日志", err.getvalue())
        finally:
            srv.shutdown()
            srv.server_close()
            kibana.CONFIG_PATH = self._orig_cfg


if __name__ == "__main__":
    unittest.main()
