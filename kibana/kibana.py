#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kibana-cli —— Kibana 日志查询命令行工具（纯只读）

用法: python3 kibana.py [环境] [KQL查询] [--last 15m] [--limit 200] [--json] [--init]
依赖: Python3 标准库 (零第三方依赖)
设计: docs/2026-12-07-kibana-cli-design.md
"""
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.request

# 脚本同目录下的真实配置 (含密码, .gitignore 排除, 权限 600)
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

# cookie 缓存目录 (测试通过替换此常量重定向)
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "kibana-cli")

# 默认配置: dev 地址与数据视图已确定, prod 留空待补
DEFAULT_CONFIG = {
    "dev": {
        "kibana": "https://zh-kibana.dev.bitv-ex.com",
        "dataViewId": "51c9e296-d3fc-486d-8dcb-76604202b8c2",
    },
    "prod": {
        "kibana": "",
        "dataViewId": "",
    },
}


def load_config(path: str) -> dict:
    """读取配置; 文件不存在返回空 dict (由 require_env 统一引导 --init)"""
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(path: str, cfg: dict) -> None:
    """写配置; 文件创建即 600 权限, 避免明文短暂暴露"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.chmod(path, 0o600)


def require_env(cfg: dict, env: str) -> dict:
    """校验环境配置存在且关键字段非空, 否则提示 --init 引导"""
    hint = f"配置缺失, 运行 kibana.py --init 生成配置"
    if env not in cfg:
        raise SystemExit(f"✗ 未配置环境 '{env}', {hint}")
    ecfg = cfg[env]
    for key in ("kibana", "dataViewId"):
        if not ecfg.get(key):
            raise SystemExit(f"✗ 环境 '{env}' 缺少 {key}, {hint}")
    return ecfg


# ---------- HTTP 层 ----------

def kbn_request(base: str, path: str, cookie: str = None, body: dict = None,
                timeout: int = 10) -> tuple:
    """单次 Kibana 请求, 返回 (状态码, JSON体或{}, 本次响应Set-Cookie)

    HTTP 4xx/5xx 返回状态码不抛错; 网络不可达转 SystemExit 明确提示。
    """
    url = base.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data,
                                 method="POST" if data is not None else "GET")
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.add_header("kbn-xsrf", "true")  # Kibana 写操作类接口要求
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            parsed = json.loads(raw) if raw else {}
            return resp.status, parsed, resp.headers.get("Set-Cookie")
    except urllib.error.HTTPError as e:  # 401/403 等, 读 body 尽力而为
        return e.code, {}, None
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SystemExit(f"✗ 无法连接 {base}, 请检查网络/VPN ({reason})")


def login(base: str, username: str, password: str) -> str:
    """账号密码换 sid cookie"""
    if not username or not password:
        raise SystemExit("✗ 缺少账号或密码, 运行 kibana.py --init 补充")
    status, _, set_cookie = kbn_request(
        base, "/internal/security/login",
        body={"username": username, "password": password})
    if status != 200 or not set_cookie:
        raise SystemExit(f"✗ 登录失败 (HTTP {status}), 检查账号密码")
    m = re.search(r"sid=([^;]+)", set_cookie)
    if not m:
        raise SystemExit("✗ 登录响应未携带 sid cookie")
    return f"sid={m.group(1)}"


def cookie_path(env: str) -> str:
    """某环境的 cookie 缓存文件路径"""
    return os.path.join(CACHE_DIR, f"{env}.cookie")


def ensure_cookie(env: str, cfg: dict, force: bool = False) -> str:
    """取可用 cookie: 缓存探活 → 失效/强制时重新登录并写缓存"""
    cp = cookie_path(env)
    if not force and os.path.exists(cp):
        with open(cp, "r", encoding="utf-8") as f:
            cookie = f.read().strip()
        if cookie:
            status, _, _ = kbn_request(cfg["kibana"], "/api/features", cookie=cookie)
            if status == 200:
                return cookie
    cookie = login(cfg["kibana"], cfg.get("username"), cfg.get("password"))
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(cp, "w", encoding="utf-8") as f:
        f.write(cookie)
    os.chmod(cp, 0o600)
    return cookie


def request_with_relogin(fn, env: str, cfg: dict) -> tuple:
    """fn(cookie) 调用; 遇 401 强制重登一次再试, 仍 401 则报凭据无效"""
    cookie = ensure_cookie(env, cfg)
    status, data = fn(cookie)
    if status == 401:
        cookie = ensure_cookie(env, cfg, force=True)  # 只重登一次
        status, data = fn(cookie)
        if status == 401:
            raise SystemExit("✗ 重登后仍 401, 凭据无效或账号无权限")
    return status, data


# ---------- 搜索层 ----------
# ⚠ 校准点: /internal/search 的 payload 随 Kibana 版本有差异。
# 下方结构为 Kibana 8.x 骨架假设, Task 6 冒烟时按浏览器 F12 抓包的真实请求调整,
# 同步修改 tests/test_search.py::test_build_search_body 的结构断言。
SEARCH_PATH = "/internal/search"


def parse_last(s: str) -> int:
    """时间窗语法 15m/2h/7d → 毫秒数; 空串回退 15m; 非法格式报错"""
    if not s:
        return 15 * 60 * 1000
    import re as _re
    m = _re.fullmatch(r"(\d+)([mhd])", s.strip())
    if not m:
        raise SystemExit(f"✗ 时间窗格式非法: '{s}', 支持 15m/2h/7d")
    unit_ms = {"m": 60 * 1000, "h": 3600 * 1000, "d": 86400 * 1000}
    return int(m.group(1)) * unit_ms[m.group(2)]


def build_search_body(query: str, from_ms: int, to_ms: int, limit: int,
                      data_view_id: str) -> dict:
    """组装 /internal/search 请求体 (结构契约见 tests/test_search.py)"""
    return {
        "params": {
            "index": data_view_id,
            "body": {
                "size": limit,
                "query": {"language": "kuery", "query": query or ""},
                "sort": [{"@timestamp": {"order": "desc"}}],
                "range": {"@timestamp": {"gte": from_ms, "lte": to_ms}},
            },
        },
    }


def _first(v):
    """Kibana 字段值可能是数组取首个, 也可能是裸值"""
    if isinstance(v, list):
        return v[0] if v else ""
    return v


def parse_hits(data: dict) -> list:
    """搜索响应 → row 列表 (键: ts/service/level/message), 字段缺失返回空串"""
    hits = data.get("hits", {}).get("hits", []) if isinstance(data, dict) else []
    rows = []
    for h in hits:
        f = h.get("fields") or h.get("_source") or {}
        msg = _first(f.get("message")) or _first(f.get("json.message")) or ""
        rows.append({
            "ts": str(_first(f.get("@timestamp")) or ""),
            "service": str(_first(f.get("kubernetes.pod.name")) or ""),
            "level": str(_first(f.get("log.level")) or ""),
            "message": str(msg),
        })
    return rows


def list_data_views(base: str, cookie: str) -> list:
    """GET /api/data_views → (id, title) 列表, prod 环境首次配置引导用"""
    status, data, _ = kbn_request(base, "/api/data_views", cookie=cookie)
    if status != 200:
        raise SystemExit(f"✗ 获取数据视图失败 (HTTP {status})")
    return [(v.get("id", ""), v.get("title", "")) for v in data.get("dataView", [])]


# ---------- 输出层 ----------

class C:
    """ANSI 颜色 (对齐 ktool.py)"""
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[31;1m"
    GREEN = "\033[32;1m"
    YELLOW = "\033[33;1m"
    CYAN = "\033[36;1m"


def fmt_rows(rows: list, highlight: str = "", max_msg: int = 120) -> str:
    """row 列表 → 对齐四列文本; highlight 命中包红色; 空结果给提示"""
    if not rows:
        return f"{C.DIM}无匹配日志{C.RESET}"
    ts_w = max(len(r["ts"]) for r in rows)
    sv_w = max(len(r["service"]) for r in rows)
    lv_w = max(len(r["level"]) for r in rows)
    out = []
    for r in rows:
        msg = r["message"][:max_msg]
        if highlight:
            msg = msg.replace(highlight, f"{C.RED}{highlight}{C.RESET}")
        out.append(f"{r['ts']:<{ts_w}}  {r['service']:<{sv_w}}  "
                   f"{r['level']:<{lv_w}}  {msg}")
    return "\n".join(out)


def fmt_jsonl(rows: list) -> str:
    """row 列表 → 每行一个 JSON 对象, 便于管道 jq 处理"""
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)


if __name__ == "__main__":
    print("CLI 入口待 Task 5 实现")  # 占位
