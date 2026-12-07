#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kibana-cli —— Kibana 日志查询命令行工具（纯只读）

用法: python3 kibana.py [环境] [查询语句] [--last 15m] [--limit 200] [--json] [--init]
依赖: Python3 标准库 (零第三方依赖)
设计: docs/2026-12-07-kibana-cli-design.md
"""
import argparse
import copy
import getpass
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request

# 脚本同目录下的真实配置 (含密码, .gitignore 排除, 权限 600)
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

# cookie 缓存目录 (测试通过替换此常量重定向)
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "kibana-cli")

# 目标 Kibana 版本 (9.x 用 kbn-version 头做 CSRF 防护, 升级版本时同步改这里)
KBN_VERSION = "9.4.3"

# 默认配置: dev 地址与数据视图已确定 (dataView 存索引模式 title, 非 UUID——
# /internal/search/es 的 index 位置只认 title, UUID 会 0 分片), prod 留空待补
DEFAULT_CONFIG = {
    "dev": {
        "kibana": "https://zh-kibana.dev.bitv-ex.com",
        "dataView": "applog-*",
    },
    "prod": {
        "kibana": "",
        "dataView": "",
    },
}


def load_config(path: str) -> dict:
    """读取配置; 文件不存在返回空 dict (由 require_env 统一引导 --init)"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise SystemExit(
            f"✗ {path} JSON 解析失败 (行 {e.lineno} 列 {e.colno}): {e.msg}\n"
            f"  手编配置易出语法错: 修正该文件, 或删除后重跑 --init 重新引导")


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
    for key in ("kibana", "dataView"):
        if not ecfg.get(key):
            raise SystemExit(f"✗ 环境 '{env}' 缺少 {key}, {hint}")
    return ecfg


# ---------- HTTP 层 ----------

def kbn_request(base: str, path: str, cookie: str = None, body: dict = None,
                timeout: int = 3) -> tuple:
    """单次 Kibana 请求, 返回 (状态码, JSON体或{}, 本次响应Set-Cookie)

    4xx/5xx 返回状态码并尽力携带响应体; 网络不可达/超时/非JSON 200 转明确 SystemExit。
    """
    url = base.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data,
                                 method="POST" if data is not None else "GET")
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.add_header("kbn-version", KBN_VERSION)  # 9.x CSRF 防护
        req.add_header("x-elastic-internal-origin", "Kibana")
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                parsed = json.loads(raw) if raw else {}
            except (json.JSONDecodeError, UnicodeDecodeError):
                snippet = raw[:200].decode(errors="replace")
                raise SystemExit(
                    f"✗ {path} 返回非 JSON 内容 (可能网关/代理拦截), 前 200 字符: {snippet}")
            return resp.status, parsed, resp.headers.get("Set-Cookie")
    except urllib.error.HTTPError as e:
        raw = e.read()  # 错误响应体常含 parsing_exception 等关键线索
        try:
            parsed = json.loads(raw) if raw else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            parsed = {"raw": raw[:300].decode(errors="replace")}
        return e.code, parsed, None
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SystemExit(f"✗ 无法连接 {base}, 请检查网络/VPN ({reason})")


def login(base: str, username: str, password: str) -> str:
    """账号密码换 cookie (Kibana 9.x basic provider 请求体格式)"""
    if not username or not password:
        raise SystemExit("✗ 缺少账号或密码, 运行 kibana.py --init 补充")
    body = {
        "providerType": "basic",
        "providerName": "basic",
        "currentURL": f"{base.rstrip('/')}/login",
        "params": {"username": username, "password": password},
    }
    status, _, set_cookie = kbn_request(base, "/internal/security/login", body=body)
    if status != 200 or not set_cookie:
        raise SystemExit(f"✗ 登录失败 (HTTP {status}), 检查账号密码")
    return set_cookie.split(";")[0].strip()  # 完整 name=value 对, 如 security/sid=xxx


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
# 校准记录(2026-12-07, Kibana 9.4.3 真实环境):
# - 搜索端点 /internal/search/es, body 为 {"params": {"index": <索引模式title>, "body": <ES DSL>}}
#   平铺 ES DSL 会被静默忽略 query/size/sort (默认 match_all size=10), 必须包 params
# - 查询语法: query_string (Lucene), 非 KQL; Kibana 侧 kuery 不经此端点
# - 响应: {"rawResponse": {"hits": {"hits": [{"_source": {...}}]}}}
# - 数据视图列表 GET /api/data_views → 字段名 data_view
SEARCH_PATH = "/internal/search/es"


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
    """组装 /internal/search/es 请求体 (结构契约见 tests/test_search.py)

    输入按 query_string (Lucene 语法: 关键字 / 字段:值 / AND OR) 直传,
    空输入用 match_all; 时间范围固定拼进 bool.filter。
    """
    inner_query = {"query_string": {"query": query}} if query else {"match_all": {}}
    return {
        "params": {
            "index": data_view_id,
            "body": {
                "size": limit,
                "query": {
                    "bool": {
                        "must": [inner_query],
                        "filter": [{"range": {"@timestamp": {
                            "gte": from_ms, "lte": to_ms,
                            "format": "epoch_millis"}}}],
                    },
                },
                "sort": [{"@timestamp": {"order": "desc"}}],
            },
        },
    }


def parse_hits(data: dict) -> list:
    """搜索响应 → row 列表 (键: ts/service/level/message), 字段缺失返回空串"""
    hits = data.get("rawResponse", {}).get(
        "hits", {}).get("hits", []) if isinstance(data, dict) else []
    rows = []
    for h in hits:
        f = h.get("_source", {})
        rows.append({
            "ts": str(f.get("@timestamp") or ""),
            "service": str(f.get("app") or f.get("hostname") or ""),
            "level": str(f.get("level") or ""),
            "message": str(f.get("message") or ""),
        })
    return rows


def build_apps_body(data_view: str, window_ms: int, size: int = 200) -> dict:
    """服务列表聚合请求体: app 字段 terms 聚合, 窗口固定(求全)不跟随查询时间窗"""
    to_ms = int(time.time() * 1000)
    return {
        "params": {
            "index": data_view,
            "body": {
                "size": 0,
                "query": {"bool": {"filter": [{"range": {"@timestamp": {
                    "gte": to_ms - window_ms, "lte": to_ms,
                    "format": "epoch_millis"}}}]}},
                "aggs": {"apps": {"terms": {"field": "app.keyword",
                                            "size": size}}},
            },
        },
    }


def parse_apps(data: dict, flt: str = "") -> list:
    """聚合响应 → (app, 日志量) 列表, 降序; flt 本地模糊过滤, 大小写不敏感"""
    buckets = data.get("rawResponse", {}).get(
        "aggregations", {}).get("apps", {}).get("buckets", [])
    apps = [(b.get("key", ""), b.get("doc_count", 0)) for b in buckets
            if b.get("key")]
    if flt:
        low = flt.lower()
        apps = [(a, c) for a, c in apps if low in a.lower()]
    return apps


def list_apps(base: str, cookie: str, data_view: str, window_ms: int,
              flt: str = "", size: int = 200) -> list:
    """时间窗内 app 字段 terms 聚合 → (app, 日志量) 列表, 降序

    build_apps_body + parse_apps 的组合便捷入口(测试/脚本用);
    菜单走 request_with_relogin 时分开用底层两块。
    """
    body = build_apps_body(data_view, window_ms, size)
    status, data, _ = kbn_request(base, SEARCH_PATH, cookie=cookie, body=body)
    if status != 200:
        detail = json.dumps(data, ensure_ascii=False)[:200] if data else ""
        raise SystemExit(f"✗ 服务列表聚合失败 (HTTP {status}) {detail}")
    return parse_apps(data, flt)


def pick_app(fetch) -> str:
    """服务选择: 列表(前20) → 序号选中或过滤词缩小; 回车=不限定服务

    fetch: 无参函数, 返回 (app, 日志量) 列表(菜单注入, 便于走 401 重登与测试)。
    """
    apps = fetch()
    if not apps:
        print("  24h 内无活跃服务, 跳过服务选择")
        return ""
    while True:
        show = apps[:20]
        for i, (app, cnt) in enumerate(show, 1):
            print(f"  {i:>2}. {app:<40} {cnt:>12,} 条")
        if len(apps) > 20:
            print(f"  ...共 {len(apps)} 个, 输过滤词缩小范围")
        pick = ask("服务序号或过滤词(回车=不限定服务): ", "")
        if pick is None or pick == "":
            return ""
        if pick.isdigit() and 0 < int(pick) <= len(show):
            return show[int(pick) - 1][0]
        low = pick.lower()
        apps = [(a, c) for a, c in apps if low in a.lower()]
        if not apps:
            print("  过滤后无匹配, 重置列表")
            apps = fetch()


def build_query_string(app: str, keyword: str) -> str:
    """选中服务与关键字组合成 query_string 语句; app 用短语引号防分词"""
    parts = []
    if app:
        parts.append(f'app:"{app}"')
    if keyword:
        parts.append(keyword)
    return " AND ".join(parts)


def list_data_views(base: str, cookie: str) -> list:
    """GET /api/data_views → (id, title) 列表, prod 环境首次配置引导用"""
    status, data, _ = kbn_request(base, "/api/data_views", cookie=cookie)
    if status != 200:
        raise SystemExit(f"✗ 获取数据视图失败 (HTTP {status})")
    return [(v.get("id", ""), v.get("title", "")) for v in data.get("data_view", [])]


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


# ---------- CLI 层 ----------

def ask(prompt, default=None):
    """读取输入; Ctrl+C/D 返回 None 取消, 空输入返回 default"""
    try:
        s = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    return s if s else (default if default is not None else "")


def parse_args(argv: list) -> argparse.Namespace:
    """命令行解析; 查询语句为 Lucene query_string 语法, 多词需引号包裹 (位置参数限制)"""
    p = argparse.ArgumentParser(
        prog="kibana.py",
        description="Kibana 日志查询命令行工具 (纯只读)。无参数进交互菜单。")
    p.add_argument("env", nargs="?", help="环境名: dev / prod (见 config.json)")
    p.add_argument("query", nargs="?", help="查询语句(Lucene语法: 关键字 / 字段:值 / AND OR), 可空表示全部")
    p.add_argument("--last", default="15m", help="时间窗: 15m/2h/7d, 默认 15m")
    p.add_argument("--limit", type=int, default=200, help="返回条数, 默认 200")
    p.add_argument("--json", action="store_true", help="JSONL 输出便于管道")
    p.add_argument("--init", action="store_true", help="交互式生成/更新配置")
    return p.parse_args(argv)


def cmd_init() -> int:
    """交互式生成/更新 config.json, 回车保留现值, 密码用 getpass 不回显"""
    cfg = load_config(CONFIG_PATH)
    if not cfg:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
    for env in ("dev", "prod"):
        cur = cfg.setdefault(env, {})
        print(f"{C.BOLD}—— {env} ——{C.RESET}")
        cur["kibana"] = ask(f"Kibana地址[{cur.get('kibana', '')}]: ",
                            cur.get("kibana", ""))
        cur["dataView"] = ask(f"数据视图[{cur.get('dataView', '')}]: ",
                              cur.get("dataView", ""))
        cur["username"] = ask(f"账号[{cur.get('username', '')}]: ",
                              cur.get("username", ""))
        pw = getpass.getpass("密码[回车保留]: ")
        if pw:
            cur["password"] = pw
    save_config(CONFIG_PATH, cfg)
    print(f"✓ 配置已写入 {CONFIG_PATH} (权限 600, 已被 .gitignore 排除)")
    return 0


def setup_env_config(cfg: dict, env: str) -> dict:
    """环境未配齐时引导补全: 列数据视图选择并写回 config.json"""
    changed = False
    if env not in cfg:
        cfg[env] = {}
    ecfg = cfg[env]
    if not ecfg.get("kibana"):
        ecfg["kibana"] = ask(f"{env} Kibana地址: ")
        changed = True
    if not ecfg.get("dataView"):
        cookie = login(ecfg["kibana"], ecfg.get("username"), ecfg.get("password"))
        views = list_data_views(ecfg["kibana"], cookie)
        for i, (vid, title) in enumerate(views, 1):
            print(f"  {i}. {title}  ({vid})")
        pick = ask("选择数据视图序号: ")
        idx = int(pick) - 1 if pick.isdigit() and 0 < int(pick) <= len(views) else 0
        ecfg["dataView"] = views[idx][1] if views else ""  # title 非 UUID: UUID 会 0 分片
        changed = True
    if changed:
        save_config(CONFIG_PATH, cfg)
    return ecfg


def run_query(argv: list) -> int:
    """命令行查询编排: 校验时间窗 → 配置 → cookie → 搜索 → 输出"""
    args = parse_args(argv)
    window = parse_last(args.last)  # 参数合法性最先校验
    cfg = load_config(CONFIG_PATH)
    ecfg = require_env(cfg, args.env)
    to_ms = int(time.time() * 1000)
    body = build_search_body(args.query, to_ms - window, to_ms,
                             args.limit, ecfg["dataView"])
    fn = lambda ck: kbn_request(ecfg["kibana"], SEARCH_PATH,
                                cookie=ck, body=body)[:2]
    status, data = request_with_relogin(fn, args.env, ecfg)
    if status != 200:
        detail = json.dumps(data, ensure_ascii=False)[:300] if data else ""
        raise SystemExit(
            f"✗ 查询失败 (HTTP {status}) {detail}\n"
            f"  若为 parsing_exception/版本漂移: 按浏览器 F12 抓包核对 "
            f"kibana.py 搜索层 SEARCH 常量与 tests/test_search.py 契约")
    rows = parse_hits(data)
    if args.json:
        if rows:
            print(fmt_jsonl(rows))
        else:
            print("无匹配日志", file=sys.stderr)  # stdout 保持纯净便于管道
    else:
        print(fmt_rows(rows, highlight=args.query or ""))
    return 0


def menu_loop() -> int:
    """交互菜单: 选环境 → 选服务 → 关键字/时间窗 → 展示 → 回车刷新/a换服务/n新条件/q退出"""
    cfg = load_config(CONFIG_PATH)
    if not cfg:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
    envs = [e for e, v in cfg.items() if v.get("kibana")]
    if not envs:
        raise SystemExit("✗ 尚无可用环境, 先运行 kibana.py --init")
    for i, e in enumerate(envs, 1):
        print(f"  {i}. {e}  ({cfg[e]['kibana']})")
    pick = ask("选择环境序号[1]: ", "1")
    idx = int(pick) - 1 if pick.isdigit() and 0 < int(pick) <= len(envs) else 0
    env = envs[idx]
    ecfg = setup_env_config(cfg, env)

    def fetch_apps():
        body = build_apps_body(ecfg["dataView"], 24 * 3600 * 1000)
        fn = lambda ck: kbn_request(ecfg["kibana"], SEARCH_PATH,
                                    cookie=ck, body=body)[:2]
        status, data = request_with_relogin(fn, env, ecfg)
        if status != 200:
            raise SystemExit(f"✗ 服务列表聚合失败 (HTTP {status})")
        return parse_apps(data)

    app = None  # None=尚未选, ""=不限定服务
    kql = None  # None=尚未问过
    last = None
    while True:
        if app is None:
            app = pick_app(fetch_apps)
        if kql is None:
            kql = ask("查询关键字(可空): ", "")
            last = ask("时间窗[15m]: ", "15m")
        try:
            window = parse_last(last)  # 非法值提示重输, 不炸出菜单
            qs = build_query_string(app, kql)
            to_ms = int(time.time() * 1000)
            body = build_search_body(qs, to_ms - window, to_ms, 200,
                                     ecfg["dataView"])
            fn = lambda ck: kbn_request(ecfg["kibana"], SEARCH_PATH,
                                        cookie=ck, body=body)[:2]
            status, data = request_with_relogin(fn, env, ecfg)
            if status != 200:
                detail = json.dumps(data, ensure_ascii=False)[:300] if data else ""
                raise SystemExit(
                    f"✗ 查询失败 (HTTP {status}) {detail}\n"
                    f"  若为 parsing_exception/版本漂移: 按 F12 抓包核对搜索层常量")
            print(f"{C.BOLD}—— {env} · {app or '不限服务'} · "
                  f"[{kql or '全部日志'}] · {last} ——{C.RESET}")
            print(fmt_rows(parse_hits(data), highlight=kql))
        except SystemExit as e:
            print(e)
        act = ask("回车=刷新 / a=换服务 / n=新条件 / q=退出: ", "")
        if act is None or act == "q":
            return 0
        if act == "a":
            app = None
        elif act == "n":
            kql = ask("查询关键字(可空): ", kql)
            last = ask("时间窗[15m]: ", last)


def main(argv: list) -> int:
    """入口分发: --init 走引导, 带 env 走单次查询, 否则进交互菜单"""
    args = parse_args(argv)
    if args.init:
        return cmd_init()
    if args.env:
        return run_query(argv)
    return menu_loop()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
