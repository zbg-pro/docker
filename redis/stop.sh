#!/usr/bin/env bash
# 停止 Redis（保留容器和数据）
set -euo pipefail
cd "$(dirname "$0")"

docker compose stop
