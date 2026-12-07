# -*- coding: utf-8 -*-
"""HTTP 层单元测试: 登录/cookie 缓存/401 重登/连接失败"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import kibana


class MockKbn(BaseHTTPRequestHandler):
    """本地 mock Kibana: 校验 xsrf 头与登录体, 按 cookie 判定鉴权"""
    login_count = 0  # 登录端点被调用次数, 测试间重置

    def log_message(self, *args):  # 静默访问日志
        pass

    def _read_body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def _reply(self, code, obj=b"{}"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(obj)

    def do_POST(self):
        if self.path == "/internal/security/login":
            MockKbn.login_count += 1
            if not self.headers.get("kbn-version"):
                self._reply(400)  # 9.x 要求 kbn-version 头做 CSRF 防护
                return
            body = self._read_body()
            params = body.get("params", {})
            if (body.get("providerType") == "basic"
                    and params.get("username") == "u"
                    and params.get("password") == "p"):
                self.send_response(200)
                self.send_header("Set-Cookie", "security/sid=mock_sid; Path=/; HttpOnly")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")
            else:
                self._reply(401)
        else:
            self._reply(404)

    def do_GET(self):
        if self.path == "/api/features":
            if "sid=mock_sid" in self.headers.get("Cookie", ""):
                self._reply(200)
            else:
                self._reply(401)
        else:
            self._reply(404)


class TestAuth(unittest.TestCase):
    def setUp(self):
        MockKbn.login_count = 0
        self.tmp = tempfile.mkdtemp()
        self._orig_cache = kibana.CACHE_DIR
        kibana.CACHE_DIR = self.tmp  # 缓存路径重定向到临时目录
        self.server = HTTPServer(("127.0.0.1", 0), MockKbn)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.cfg = {"kibana": self.base, "dataView": "d",
                    "username": "u", "password": "p"}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        kibana.CACHE_DIR = self._orig_cache

    def test_login_ok(self):
        """登录返回完整 cookie 名值对且请求体/xsrf 头正确送达"""
        cookie = kibana.login(self.base, "u", "p")
        self.assertEqual(cookie, "security/sid=mock_sid")
        self.assertEqual(MockKbn.login_count, 1)

    def test_login_bad_password(self):
        """密码错误返回 401 → SystemExit"""
        with self.assertRaises(SystemExit):
            kibana.login(self.base, "u", "wrong")

    def test_ensure_cookie_cache_roundtrip(self):
        """首次登录写缓存; 二次调用走缓存不再触发登录"""
        c1 = kibana.ensure_cookie("dev", self.cfg)
        self.assertEqual(c1, "security/sid=mock_sid")
        self.assertTrue(os.path.exists(
            os.path.join(self.tmp, "dev.cookie")))
        c2 = kibana.ensure_cookie("dev", self.cfg)
        self.assertEqual(c2, "security/sid=mock_sid")
        self.assertEqual(MockKbn.login_count, 1)  # 仅首次登录一次

    def test_relogin_once_on_401(self):
        """fn 恒 401 → 只重登一次后报凭据无效, 不循环"""
        kibana.ensure_cookie("dev", self.cfg)  # 预置有效缓存, 计数=1
        MockKbn.login_count = 0  # 归零, 只统计重登
        calls = []

        def fn(cookie):
            calls.append(cookie)
            return 401, {}

        with self.assertRaises(SystemExit):
            kibana.request_with_relogin(fn, "dev", self.cfg)
        self.assertEqual(len(calls), 2)  # 原始调用 + 重登后重试
        self.assertEqual(MockKbn.login_count, 1)  # 恰好重登一次

    def test_real_read_timeout(self):
        """真实挂起场景(连接成功但服务端不响应): 3 秒内报网络错误, 不挂死"""
        import socket
        import time as _t
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)  # backlog 完成 TCP 握手, 但永不 accept/响应
        port = sock.getsockname()[1]
        try:
            cfg = dict(self.cfg, kibana=f"http://127.0.0.1:{port}")
            t0 = _t.time()
            with self.assertRaises(SystemExit) as ctx:
                kibana.ensure_cookie("dev", cfg)
            elapsed = _t.time() - t0
            self.assertIn("网络", str(ctx.exception))
            self.assertLess(elapsed, 6)  # 证明是 3 秒级超时, 不是默认 10 秒
        finally:
            sock.close()

    def test_non_json_200_body(self):
        """200 但 body 非 JSON(网关拦截页) → SystemExit 不裸 traceback"""
        from http.server import BaseHTTPRequestHandler as B
        import threading as _th

        class HtmlSrv(B):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>gateway error</html>")

        srv = HTTPServer(("127.0.0.1", 0), HtmlSrv)
        _th.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(SystemExit) as ctx:
                kibana.kbn_request(
                    f"http://127.0.0.1:{srv.server_address[1]}", "/api/features",
                    cookie="sid=x")
            self.assertIn("JSON", str(ctx.exception))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_connection_timeout(self):
        """连接不可达 → SystemExit 文案含网络/VPN 提示, 不挂死"""
        dead = HTTPServer(("127.0.0.1", 0), MockKbn)
        port = dead.server_address[1]
        dead.server_close()  # 拿到端口即关闭, 保证连接被拒
        cfg = dict(self.cfg, kibana=f"http://127.0.0.1:{port}")
        with self.assertRaises(SystemExit) as ctx:
            kibana.ensure_cookie("dev", cfg)
        self.assertIn("网络", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
