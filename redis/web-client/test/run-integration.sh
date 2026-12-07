#!/usr/bin/env bash
# 起临时 redis 容器(127.0.0.1:6399) → 跑全量测试（含集成）→ 清理
set -euo pipefail
cd "$(dirname "$0")/.."

PORT=6399
CONTAINER=redis-it
started=0

cleanup() {
  if [ "$started" = 1 ]; then
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

if docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  echo "复用已运行的容器 $CONTAINER"
else
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  docker run -d --rm --name "$CONTAINER" -p "$PORT:6379" redis:7 >/dev/null
  started=1
  echo "等待 redis 就绪..."
  ready=0
  for _ in $(seq 1 30); do
    if docker exec "$CONTAINER" redis-cli ping 2>/dev/null | grep -q PONG; then
      ready=1
      break
    fi
    sleep 0.5
  done
  if [ "$ready" != 1 ]; then
    echo "redis 容器启动超时" >&2
    exit 1
  fi
fi

REDIS_IT=1 node --test test/
