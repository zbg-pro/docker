#!/usr/bin/env bash
# 首次安装：拉取镜像、启动容器并等待健康检查通过
set -euo pipefail
cd "$(dirname "$0")"

echo "==> 拉取镜像..."
docker compose pull

echo "==> 启动容器并等待就绪..."
docker compose up -d --wait

echo "==> 安装完成"
docker compose ps
