#!/usr/bin/env bash
# =====================================================================
# 用途: dubbo-admin(Go 版 v0.7.0-pre) + zookeeper 本地管理脚本
#       需在 docker/docker-compose.yml 同级目录使用, 也可在任意目录调用(自动定位)
# 用法: ./dubbo-admin.sh start     # 启动 zookeeper + dubbo-admin
#       ./dubbo-admin.sh stop      # 停止服务(保留容器)
#       ./dubbo-admin.sh restart   # 重启服务
#       ./dubbo-admin.sh status    # 查看运行状态
#       ./dubbo-admin.sh logs      # 跟踪 dubbo-admin 日志
#       ./dubbo-admin.sh build     # (重新)构建 dubbo-admin 镜像, 源码或配置变更后执行
# 说明: 1. 首次使用必须先 build(官方未发布 Go 版镜像)
#       2. Web 界面 http://localhost:38080, 账号密码 admin/admin
#       3. 配置文件: ./dubbo-admin/dubbo-admin.yaml(注册中心指向 zookeeper:2181)
# =====================================================================
set -euo pipefail

# ==================== 颜色定义 ====================
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

# ==================== 工具函数 ====================
log_info()    { echo -e "${CYAN}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[OK]${NC} $1"; }
log_warn()    { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error()   { echo -e "${RED}[ERROR]${NC} $1"; }

# ==================== 路径定位 ====================
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

COMPOSE="docker compose"

[ -f docker-compose.yml ] || { log_error "docker-compose.yml 不存在: ${SCRIPT_DIR}"; exit 1; }

# ==================== 动作 ====================
do_build() {
    log_info "构建 dubbo-admin:0.7.0-pre 镜像(首次约几分钟, 取决于网络)..."
    $COMPOSE build dubbo-admin
    log_success "镜像构建完成"
}

do_start() {
    # 镜像不存在时自动构建, 避免首次 start 直接失败
    if ! docker image inspect dubbo-admin:0.7.0-pre > /dev/null 2>&1; then
        log_warn "本地无 dubbo-admin 镜像, 自动构建..."
        do_build
    fi
    log_info "启动 zookeeper + dubbo-admin ..."
    $COMPOSE up -d zookeeper dubbo-admin
    log_success "已启动, Web 界面: http://localhost:38080 (admin/admin)"
}

do_stop() {
    log_info "停止 zookeeper + dubbo-admin ..."
    $COMPOSE stop dubbo-admin zookeeper
    log_success "已停止"
}

do_restart() {
    do_stop
    do_start
}

do_status() {
    $COMPOSE ps dubbo-admin zookeeper
}

do_logs() {
    $COMPOSE logs -f dubbo-admin
}

usage() {
    grep '^#       ' "$0" | sed 's/^#       //'
    exit 1
}

case "${1:-}" in
    build)   do_build ;;
    start)   do_start ;;
    stop)    do_stop ;;
    restart) do_restart ;;
    status)  do_status ;;
    logs)    do_logs ;;
    *)       usage ;;
esac
