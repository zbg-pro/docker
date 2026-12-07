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


def _hit(fields):
    return {"fields": fields}


class MockDataViews(BaseHTTPRequestHandler):
    """承接 GET /api/data_views 的最小 mock"""

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/api/data_views":
            body = json.dumps({"dataView": [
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


class TestSearch(unittest.TestCase):
    def test_parse_last(self):
        self.assertEqual(kibana.parse_last("15m"), 15 * 60 * 1000)
        self.assertEqual(kibana.parse_last("2h"), 2 * 3600 * 1000)
        self.assertEqual(kibana.parse_last("7d"), 7 * 86400 * 1000)
        with self.assertRaises(SystemExit):
            kibana.parse_last("15x")
        self.assertEqual(kibana.parse_last(""), 15 * 60 * 1000)  # 空串回退 15m

    def test_build_search_body(self):
        """payload 结构契约: index/kuery/size/sort/range 集中一处"""
        body = kibana.build_search_body("error", 1000, 2000, 50, "dv-1")
        p = body["params"]
        self.assertEqual(p["index"], "dv-1")
        inner = p["body"]
        self.assertEqual(inner["query"]["language"], "kuery")
        self.assertEqual(inner["query"]["query"], "error")
        self.assertEqual(inner["size"], 50)
        self.assertEqual(inner["sort"], [{"@timestamp": {"order": "desc"}}])
        self.assertEqual(inner["range"], {"@timestamp": {"gte": 1000, "lte": 2000}})

    def test_parse_hits(self):
        data = {"hits": {"hits": [
            _hit({"@timestamp": ["2026-12-07T10:00:00.000Z"],
                  "log.level": ["ERROR"],
                  "kubernetes.pod.name": ["app-abc"],
                  "message": ["boom"]}),
            _hit({"@timestamp": "2026-12-07T10:01:00.000Z",  # 裸字符串值
                  "log.level": "INFO",
                  "kubernetes.pod.name": "app-xyz",
                  "json.message": "from-json-msg"}),  # message 缺失回退 json.message
            _hit({}),  # 全缺失 → 空串
        ]}}
        rows = kibana.parse_hits(data)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], {"ts": "2026-12-07T10:00:00.000Z",
                                   "service": "app-abc",
                                   "level": "ERROR",
                                   "message": "boom"})
        self.assertEqual(rows[1]["message"], "from-json-msg")
        self.assertEqual(rows[2], {"ts": "", "service": "", "level": "", "message": ""})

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


if __name__ == "__main__":
    unittest.main()
