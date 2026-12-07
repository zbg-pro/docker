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


if __name__ == "__main__":
    print("CLI 入口待 Task 5 实现")  # 占位
