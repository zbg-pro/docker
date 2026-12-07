#!/usr/bin/env bash
# pnl-flow.sh — 查询测试环境 redis cluster 的 pnl 实时净流入/流出
#
# 用法:
#   ./pnl-flow.sh <userId> [yyyyMMdd]    查某用户当日净流入/流出明细+汇总(默认今天)
#   ./pnl-flow.sh --seen <billId>        查账单幂等标记 pnl:seen:{billId}
#   ./pnl-flow.sh --local <userId>       查本地测试容器 127.0.0.1:6399(无TLS无密码,配合 PnlRedisFlowCodecTest)
#

#  ./pnl-flow.sh 190004228 20261125

# 密码来源(二选一,不写进本脚本):
#   环境变量 REDIS_PWD=xxx 或 密码文件 ~/.redis-pwd-test(chmod 600)
# 证书: 默认 /tmp/certs/redis/ca.pem,可用 REDIS_CA 覆盖(与 pod /tmp/certs/cluster/ca.pem 同一张)
# 依赖: redis-cli (brew install redis)
#
# 数据口径(见 doc/pnl-netflow-redis-invisible-report.md):
#   key   = pnl:netflow:{yyyyMMdd}:{userId}   TTL 48h 滚动
#   field = {accountId}:{coin}:{in|out}       (PnlFlowField 文本协议)
#   value = 金额×1e8 的聪级整数(读侧 ÷1e8 还原);2026-11-25 修复后为 HINCRBY 整数
set -eo pipefail

DEFAULT_HOST="zh-redis-cluster-1.idc-dev.bitv-ex.com"
DEFAULT_PORT="7001"
CA="${REDIS_CA:-/tmp/certs/redis/ca.pem}"
PWD_FILE="${REDIS_PWD_FILE:-$HOME/.redis-pwd-test}"

usage() { grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0; }
[[ $# -lt 1 ]] && usage

MODE=user; LOCAL=0; ARGS=()
for a in "$@"; do
  case "$a" in
    --seen)  MODE=seen ;;
    --local) LOCAL=1 ;;
    *)       ARGS+=("$a") ;;
  esac
done
TARGET="${ARGS[0]:-}"; DAY="${ARGS[1]:-$(date +%Y%m%d)}"
[[ -z "$TARGET" ]] && usage

if [[ $LOCAL == 1 ]]; then
  HOST=127.0.0.1; PORT=6399; TLS=(); AUTH=()
else
  HOST="${REDIS_HOST:-$DEFAULT_HOST}"; PORT="${REDIS_PORT:-$DEFAULT_PORT}"
  TLS=(--tls --cacert "$CA" --no-verify-hostname)  # 集群证书 CN-only 无 SAN,须跳过 hostname 校验(仅验 CA 链)
  if [[ -n "${REDIS_PWD:-}" ]]; then AUTH=(-a "$REDIS_PWD")
  elif [[ -f "$PWD_FILE" ]]; then AUTH=(-a "$(cat "$PWD_FILE")")
  else echo "错误: 未找到密码 — 设环境变量 REDIS_PWD,或写密码到 $PWD_FILE (chmod 600)" >&2; exit 1; fi
fi

rc() { redis-cli -c "${TLS[@]}" -h "$HOST" -p "$PORT" "${AUTH[@]}" --no-auth-warning "$@"; }

if [[ $MODE == seen ]]; then
  KEY="pnl:seen:${TARGET}"
  echo "key: $KEY"
  EXISTS=$(rc EXISTS "$KEY"); TTL=$(rc TTL "$KEY")
  echo "EXISTS=$EXISTS  TTL=${TTL}s"
  if [[ "$EXISTS" == "1" ]]; then
    echo "值: $(rc GET "$KEY")   (TTL 倒推写入时刻 ≈ $((172800 - TTL)) 秒前,与账单产生时刻对得上即消费链路正常)"
  else
    echo "(不存在: 该账单未被消费过,或已过 48h 过期)"
  fi
  exit 0
fi

KEY="pnl:netflow:${DAY}:${TARGET}"
echo "== pnl 净流入查询  user=${TARGET} day=${DAY}"
echo "key: $KEY  @ ${HOST}:${PORT}"
if [[ $LOCAL == 0 ]]; then
  SLOT=$(rc CLUSTER KEYSLOT "$KEY")
  if   (( SLOT <= 5460 ));  then NODE="0-5460→master 10.80.5.35:7005"
  elif (( SLOT <= 10922 )); then NODE="5461-10922→master 10.80.5.36:7006"
  else                           NODE="10923-16383→master 10.80.5.34:7004"
  fi
  echo "slot: $SLOT → $NODE"
fi
EXISTS=$(rc EXISTS "$KEY"); TTL=$(rc TTL "$KEY")
if [[ "$EXISTS" != "1" ]]; then
  echo "EXISTS=0  (key 不存在: 当日该用户无计费事件 / 已过期 / 消费链路未写入 — 可用 --seen 反查具体 billId)"
  exit 0
fi
if [[ "$TTL" -lt 0 ]]; then TTL_DESC="无过期(手造数据或旧版写入未设TTL,值得警惕)"
else TTL_DESC="滚动 48h,倒推最后写入 ≈ $((172800 - TTL)) 秒前"; fi
echo "EXISTS=$EXISTS  TTL=${TTL}s — $TTL_DESC"
echo
rc HGETALL "$KEY" | awk '
  NR%2==1 { f=$0; next }
  {
    sat=$1+0
    if (f ~ /:in$/)  { in_sat+=sat;  printf "  IN   %-38s %16d 聪 = %14.4f USD\n", f, sat, sat/1e8 }
    else             { out_sat+=sat; printf "  OUT  %-38s %16d 聪 = %14.4f USD\n", f, sat, sat/1e8 }
  }
  END {
    net=in_sat-out_sat
    printf "\n  合计  IN %d 聪 (%.4f) | OUT %d 聪 (%.4f) | 净 in-out %d 聪 = (%.4f USD)\n", \
      in_sat, in_sat/1e8, out_sat, out_sat/1e8, net, net/1e8
  }'
