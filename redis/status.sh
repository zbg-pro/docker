#!/usr/bin/env bash
# 查看 Redis 运行状态和连接信息
set -euo pipefail
cd "$(dirname "$0")"

docker compose ps

# shellcheck disable=SC1091
source .env 2>/dev/null || true
echo
echo "连接信息："
echo "  Host:     127.0.0.1"
echo "  Port:     ${REDIS_PORT:-6379}"
if [[ -n "${REDIS_PASSWORD:-}" ]]; then
  echo "  Password: ${REDIS_PASSWORD}"
else
  echo "  Password: （无密码）"
fi
echo "  客户端:   docker exec -it redis7 redis-cli"
