#!/usr/bin/env bash
# 启动 Redis（容器不存在则创建，已在运行则跳过）
set -euo pipefail
cd "$(dirname "$0")"

docker compose up -d --wait
docker compose ps
