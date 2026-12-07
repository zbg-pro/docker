#!/usr/bin/env bash
# 查看 Redis 日志，用法：
#   ./logs.sh          查看全部日志
#   ./logs.sh -f       实时跟踪
#   ./logs.sh --tail 100  查看最近 100 行
set -euo pipefail
cd "$(dirname "$0")"

docker compose logs "$@"
