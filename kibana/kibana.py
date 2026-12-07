#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kibana-cli —— Kibana 日志查询命令行工具（纯只读）

用法: python3 kibana.py [环境] [KQL查询] [--last 15m] [--limit 200] [--json] [--init]
依赖: Python3 标准库 (零第三方依赖)
设计: docs/2026-12-07-kibana-cli-design.md
"""
import json
import os
import sys

# 脚本同目录下的真实配置 (含密码, .gitignore 排除, 权限 600)
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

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


if __name__ == "__main__":
    print("CLI 入口待 Task 5 实现")  # 占位
