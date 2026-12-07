#!/usr/bin/env bash
# ============================================================
# memleak 一键采集脚本
# 用法:
#   ./run.sh k8s   <pod-selector> <business-pkg> <duration> [service] [histo-interval]
#   ./run.sh local <pid>          <business-pkg> <duration> [service] [histo-interval]
#
# 示例:
#   # k8s：按 label 自动跟随发版（推荐，pod 重建/PID 变都能自动接上）
#   ./run.sh k8s app=vgateway org.api 8h vgateway
#   # k8s：固定 pod 名（会尝试自动探测 java PID；发版后需重跑）
#   ./run.sh k8s vgateway-xxxx-yyyy org.api 2h vgateway
#   # 物理机：指定 java pid
#   ./run.sh local 12345 com.vfund 4h myservice
#
# 可选环境变量:
#   NS=kr-local                 k8s 命名空间
#   PROJECT=/path/to/repo       源码仓库路径（写进报告供 AI 用，默认本仓库根）
# ============================================================
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# 兼容两种调用：
#   旧: ./run.sh k8s|local <target> <pkg> <duration> [service] [histo]
#   新: ./run.sh <target或pid> <pkg> <duration> [service] [histo]   (自动判断 k8s/local)
#       纯数字视为物理机 pid，其余视为 k8s pod 名/label
if [[ "${1:-}" == "k8s" || "${1:-}" == "local" ]]; then
  MODE="$1"; TARGET="${2:-}"; PKG="${3:-}"; DURATION="${4:-}"; SERVICE="${5:-}"; HISTO="${6:-15m}"
else
  TARGET="${1:-}"; PKG="${2:-}"; DURATION="${3:-}"; SERVICE="${4:-}"; HISTO="${5:-15m}"
  if [[ "$TARGET" =~ ^[0-9]+$ ]]; then MODE="local"; else MODE="k8s"; fi
fi
NS="${NS:-kr-local}"
PROJECT="${PROJECT:-$(cd "$DIR/../../.." 2>/dev/null && pwd || echo "$DIR")}"

usage() {
  cat <<'EOF'
用法（推荐，自动判断 k8s / 物理机）:
  ./run.sh <pod或pid> <业务包> <时长> [服务名] [快照间隔]

  # pod 名含字母 → k8s；纯数字 → 物理机 pid
  ./run.sh app=vgateway org.api 8h            # k8s，按 label 自动跟随发版
  ./run.sh vgateway-xxxx-yyyy org.api 2h      # k8s，固定 pod 名
  ./run.sh 12345 com.vfund 4h myservice       # 物理机（myservice 是可选服务名，只写报告抬头）

  # 第 4 位「服务名」可省略；快照间隔默认 15m
  # 旧写法也兼容：./run.sh k8s <pod> <业务包> <时长>

可选环境变量:
  NS=kr-local            k8s 命名空间
  PROJECT=/path/to/repo  源码仓库路径（默认本仓库根）
EOF
}

if [[ -z "$MODE" || -z "$TARGET" || -z "$PKG" || -z "$DURATION" ]]; then
  usage
  exit 1
fi

OUT="$DIR/reports/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT"
LOG="$OUT/run.log"

if [[ "$MODE" == "k8s" ]]; then
  if [[ "$TARGET" == *"="* ]]; then
    # 含 '=' 视为 label selector → 自动跟随发版
    ARGS=(--provider k8s --pod-selector "$TARGET" --auto-pid --ns "$NS")
    echo "[run.sh] 模式=k8s(自动跟随) selector=$TARGET ns=$NS"
  else
    # 视为固定 pod 名 → 自动探测 java PID
    echo "[run.sh] 模式=k8s(固定pod) pod=$TARGET，自动探测 java PID ..."
    PID="$(kubectl exec "$TARGET" -n "$NS" -- jps -l 2>/dev/null | grep '\.jar' | awk '{print $1}' | head -1 || true)"
    if [[ -z "$PID" ]]; then
      echo "[run.sh][错误] 无法探测 java PID（pod 内无 jps？镜像非完整JDK？）"
      exit 1
    fi
    echo "[run.sh] 探测到 java PID=$PID"
    ARGS=(--provider k8s --pod "$TARGET" --pid "$PID" --ns "$NS")
  fi
elif [[ "$MODE" == "local" ]]; then
  ARGS=(--provider local --pid "$TARGET")
  echo "[run.sh] 模式=local pid=$TARGET"
else
  echo "[run.sh][错误] 模式只能是 k8s 或 local"
  usage
  exit 1
fi

echo "[run.sh] 采集时长=$DURATION 业务包=$PKG 快照间隔=$HISTO"
echo "[run.sh] 输出目录=$OUT"
echo "[run.sh] 源码路径=$PROJECT"
echo "[run.sh] 等价命令: python3 memleak.py watch ${ARGS[*]} --business-pkg $PKG --duration $DURATION --histo-interval $HISTO --service $SERVICE --out $OUT --project $PROJECT"
echo "------------------------------------------------------------"

python3 memleak.py watch "${ARGS[@]}" \
  --business-pkg "$PKG" \
  --duration "$DURATION" \
  --histo-interval "$HISTO" \
  --service "$SERVICE" \
  --out "$OUT" \
  --project "$PROJECT" 2>&1 | tee "$LOG"

echo "------------------------------------------------------------"
echo "[run.sh] 完成，报告：$OUT/report.md"
