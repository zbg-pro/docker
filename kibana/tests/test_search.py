# -*- coding: utf-8 -*-
"""搜索层单元测试: 时间窗解析/payload 结构/hit 解析/数据视图列表"""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, __import__("os").path.join(
    __import__("os").path.dirname(__import__("os").path.abspath(__file__)), ".."))
import kibana


class MockDataViews(BaseHTTPRequestHandler):
    """承接 GET /api/data_views 的最小 mock"""

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/api/data_views":
            body = json.dumps({"data_view": [  # 9.x 实测字段名 data_view
                {"id": "id-a", "title": "logs-a"},
                {"id": "id-b", "title": "logs-b"},
            ]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


class MockAgg(BaseHTTPRequestHandler):
    """承接 POST 搜索聚合的最小 mock"""

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        self.rfile.read(n) if n else None
        body = json.dumps({"rawResponse": {"aggregations": {"apps": {"buckets": [
            {"key": "bitex-uc-gateway", "doc_count": 21703629},
            {"key": "vgateway", "doc_count": 89494},
            {"key": "UC-Pay-Provider", "doc_count": 30},
        ]}}}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


class TestSearch(unittest.TestCase):
    def test_parse_last(self):
        self.assertEqual(kibana.parse_last("15m"), 15 * 60 * 1000)
        self.assertEqual(kibana.parse_last("2h"), 2 * 3600 * 1000)
        self.assertEqual(kibana.parse_last("7d"), 7 * 86400 * 1000)
        with self.assertRaises(SystemExit):
            kibana.parse_last("15x")
        self.assertEqual(kibana.parse_last(""), 15 * 60 * 1000)  # 空串回退 15m

    def test_build_search_body(self):
        """payload 结构契约: params.body 装 ES DSL, Lucene 输入按 query_string 透传"""
        body = kibana.build_search_body("error", 1000, 2000, 50, "dv-1")
        p = body["params"]
        self.assertEqual(p["index"], "dv-1")
        inner = p["body"]
        self.assertEqual(inner["size"], 50)
        # 非空输入 → query_string(Lucene 语法); range 固定拼进 filter
        q = inner["query"]["bool"]
        self.assertEqual(q["must"], [{"query_string": {"query": "error"}}])
        self.assertEqual(q["filter"], [{"range": {"@timestamp": {
            "gte": 1000, "lte": 2000, "format": "epoch_millis"}}}])
        self.assertEqual(inner["sort"], [{"@timestamp": {"order": "desc"}}])
        # 空输入 → match_all
        body2 = kibana.build_search_body("", 1000, 2000, 50, "dv-1")
        self.assertEqual(body2["params"]["body"]["query"],
                         {"bool": {"must": [{"match_all": {}}],
                                   "filter": [{"range": {"@timestamp": {
                                       "gte": 1000, "lte": 2000,
                                       "format": "epoch_millis"}}}]}})

    def test_parse_hits(self):
        """/internal/search/es 响应: rawResponse.hits.hits 的 _source 直接字段"""
        data = {"rawResponse": {"hits": {"hits": [
            {"_source": {"@timestamp": "2026-12-04T19:41:22.195Z",
                         "level": "ERROR", "app": "bitex-uc-gateway",
                         "hostname": "pod-abc-123", "message": "boom"}},
            {"_source": {"@timestamp": "2026-12-04T19:41:23.195Z",
                         "level": "INFO", "message": "no-app-field"}},  # 无 app 回退 hostname? 无 → 空串
            {"_source": {"level": "WARN", "app": "x"}},  # 缺 ts/message → 空串
        ]}}}
        rows = kibana.parse_hits(data)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], {"ts": "2026-12-04T19:41:22.195Z",
                                   "service": "bitex-uc-gateway",
                                   "level": "ERROR",
                                   "message": "boom"})
        self.assertEqual(rows[1]["service"], "")  # app 缺失且无 hostname → 空串
        self.assertEqual(rows[2]["ts"], "")
        self.assertEqual(rows[2]["message"], "")

    def test_list_apps(self):
        """terms 聚合响应 → (app, 日志量) 列表"""
        srv = HTTPServer(("127.0.0.1", 0), MockAgg)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            apps = kibana.list_apps(base, "sid=x", "applog-*", 86400000)
            self.assertEqual(apps, [("bitex-uc-gateway", 21703629),
                                    ("vgateway", 89494),
                                    ("UC-Pay-Provider", 30)])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_list_apps_fuzzy(self):
        """模糊过滤: 子串命中 app 名, 大小写不敏感"""
        srv = HTTPServer(("127.0.0.1", 0), MockAgg)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            apps = kibana.list_apps(base, "sid=x", "applog-*", 86400000, flt="uc")
            self.assertEqual(apps, [("bitex-uc-gateway", 21703629),
                                    ("UC-Pay-Provider", 30)])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_build_query_string(self):
        """app 条件(短语引号防分词)与关键字 AND 组合"""
        self.assertEqual(kibana.build_query_string("app-a", "error"),
                         'app:"app-a" AND error')
        self.assertEqual(kibana.build_query_string("app-a", ""),
                         'app:"app-a"')
        self.assertEqual(kibana.build_query_string("", "error"), "error")
        self.assertEqual(kibana.build_query_string("", ""), "")

    def test_list_data_views(self):
        server = HTTPServer(("127.0.0.1", 0), MockDataViews)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            views = kibana.list_data_views(base, "sid=x")
            self.assertEqual(views, [("id-a", "logs-a"), ("id-b", "logs-b")])
        finally:
            server.shutdown()
            server.server_close()

    def test_pick_app_by_index(self):
        """输序号 → 返回对应服务"""
        import unittest.mock
        apps = [("bitex-uc-gateway", 100), ("vgateway", 50),
                ("dawn-broker-pro", 30)]
        with unittest.mock.patch("builtins.input",
                                 side_effect=lambda *a: "2"):
            self.assertEqual(kibana.pick_app(lambda: apps), "vgateway")

    def test_pick_app_fuzzy_then_pick(self):
        """输过滤词缩小列表 → 再选序号"""
        import unittest.mock
        apps = [("bitex-uc-gateway", 100), ("vgateway", 50)]
        with unittest.mock.patch("builtins.input",
                                 side_effect=["uc", "1"]):
            self.assertEqual(kibana.pick_app(lambda: apps),
                             "bitex-uc-gateway")

    def test_pick_app_skip(self):
        """直接回车 → 不限定服务(空串)"""
        import unittest.mock
        with unittest.mock.patch("builtins.input", side_effect=[""]):
            self.assertEqual(kibana.pick_app(lambda: [("a", 1)]), "")

    def test_pick_app_empty_list(self):
        """无活跃服务 → 跳过选择, 返回空串"""
        self.assertEqual(kibana.pick_app(lambda: []), "")


if __name__ == "__main__":
    unittest.main()
