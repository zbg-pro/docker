#!/usr/bin/env bash
# 移除 Redis 容器（数据目录和镜像默认保留，可选择一并删除）
set -euo pipefail
cd "$(dirname "$0")"

docker compose down

read -r -p "是否删除数据目录 ./data ？[y/N] " ans
if [[ "$ans" =~ ^[Yy]$ ]]; then
  rm -rf ./data
  echo "已删除 ./data"
else
  echo "已保留 ./data（下次 ./start.sh 数据恢复）"
fi

read -r -p "是否删除镜像？[y/N] " ans
if [[ "$ans" =~ ^[Yy]$ ]]; then
  docker rmi $(docker compose config --images)
  echo "已删除镜像"
fi

echo "==> 移除完成"
