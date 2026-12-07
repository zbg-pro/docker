#!/usr/bin/env bash
# 一键启动：缺依赖自动安装 → 起服务 → 就绪后自动打开浏览器
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v node >/dev/null 2>&1; then
  echo "错误：需要 Node.js 20+（brew install node）" >&2
  exit 1
fi

if [ ! -d node_modules ]; then
  echo "首次运行，安装依赖…"
  npm install --no-audit --no-fund
fi

PORT="${PORT:-7380}"
LOG="$(mktemp -t redis-web-client.XXXXXX)"
node server.js > "$LOG" 2>&1 &
SERVER_PID=$!

cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  rm -f "$LOG"
}
trap cleanup EXIT INT TERM

URL=""
for _ in $(seq 1 60); do
  URL=$(grep -o 'http://127\.0\.0\.1:[0-9]*' "$LOG" 2>/dev/null | head -1 || true)
  [ -n "$URL" ] && break
  sleep 0.25
done

if [ -z "$URL" ]; then
  echo "启动失败：" >&2
  cat "$LOG" >&2
  exit 1
fi

echo "Redis Web Client: $URL  （Ctrl+C 退出）"
if command -v open >/dev/null 2>&1; then
  open "$URL" >/dev/null 2>&1 || true
fi

wait "$SERVER_PID"
