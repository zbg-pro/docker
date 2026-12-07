#!/usr/bin/env bash
# 重启 Redis（会应用 docker-compose.yml / .env 的最新修改）
set -euo pipefail
cd "$(dirname "$0")"

docker compose stop
docker compose up -d --wait
docker compose ps
