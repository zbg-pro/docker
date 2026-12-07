# Redis 常用命令（测试环境 cluster + pnl 净流入查询）

> 2026-11 pnl 排查沉淀。完整案情见 `vgateway/doc/pnl-netflow-redis-invisible-report.md`。

## 环境速览

- **集群**: `zh-redis-cluster-1..6.idc-dev.bitv-ex.com:7001-7006`，3 主 3 从，TLS
- **密码**: `{ASM}test.redis-cluster.password` 的**解析值**（Apollo 下发；客户端工具必须填明文，DBX/redis-cli 不会解析占位符）
- **证书**: 本地 `/tmp/certs/redis/ca.pem`（源自 k8s Secret，与 pod `/tmp/certs/cluster/ca.pem` 同一张，SHA256 `46:06:48:EB…`）
- **节点拓扑**（slot 分布，`CLUSTER SLOTS` 实测）:

| 节点 | 角色 | slot 区间 |
|---|---|---|
| 10.80.5.35:7005 | **master** | 0-5460 |
| 10.80.5.31:7001 | replica(7005) | — |
| 10.80.5.36:7006 | **master** | 5461-10922 |
| 10.80.5.32:7002 | replica(7006) | — |
| 10.80.5.34:7004 | **master** | 10923-16383 |
| 10.80.5.33:7003 | replica(7004) | — |

## 连接

```bash
# 密码放环境变量或文件，别进 shell 历史
export REDIS_PWD='<ASM解析值>'
redis-cli --tls --cacert /tmp/certs/redis/ca.pem --no-verify-hostname \
  -h zh-redis-cluster-1.idc-dev.bitv-ex.com -p 7001 -a "$REDIS_PWD" -c
```

`-c` = cluster 模式，读写自动跟随 MOVED 重定向。**`--no-verify-hostname` 必带**（8.12 默认严格校验 SAN，集群证书 CN-only 无 SAN，不跳过直接 hostname mismatch；跳过的只是主机名匹配，CA 链仍用 cacert 验证）。报错速判：`NOAUTH`=TLS 已过只差密码；`UnknownIssuer`=CA 没对；`hostname mismatch`=少了 `--no-verify-hostname`。

## 通用命令速查

| 目标 | 命令 |
|---|---|
| key 是否存在 | `EXISTS key` |
| 剩余存活 | `TTL key`（-1 无过期 / -2 不存在） |
| 类型 | `TYPE key` |
| hash 全量 | `HGETALL key`（原始字节看 `--raw HGETALL key`） |
| hash 全部 field | `HKEYS key` |
| 单 field | `HGET key field` |
| 落在哪个节点 | `CLUSTER KEYSLOT key` → 对照上表 |
| 集群健康 | `CLUSTER INFO` / `CLUSTER SLOTS` |
| 库规模 | `DBSIZE` |

## ⚠️ 专项纪律

1. **大库禁止 `KEYS *` / 全库 `--scan`**（2000 万级 keyspace 必超时）——先 `DBSIZE` 评估，再从业务库反推 key 全名**定点探测**（long 主键防精度丢失要 `CAST(id AS CHAR)`）；
2. **SCAN 不跨节点**（无 MOVED 重定向）：要全库扫必须逐节点各扫一遍；
3. **standalone 直连只能看到该节点的分片**（replica 只镜像其 master，约为全库 1/3）——看全库必须 cluster 模式；
4. **TTL 倒推写入时刻**：`write_time ≈ now - (设置值L - 当前TTL')`，秒级吻合业务事件时间即证明写入链路活着。

## pnl 实时净流入（本项目）

数据协议（`PnlFlowField` 文本协议）：

```
key   = pnl:netflow:{yyyyMMdd}:{userId}      hash，TTL 48h 滚动
field = {accountId}:{coin}:{in|out}
value = 金额 × 1e8 的聪级整数（读侧 ÷1e8 还原；2026-11-25 修复后 HINCRBY 精确累加）
幂等  = pnl:seen:{billId}  string "1"，TTL 48h（kafka at-least-once 重复投递防线）
```

### 一键脚本（推荐）

```bash
cd ~/IdeaProjects/vfund/docker/redis
export REDIS_PWD='<ASM解析值>'        # 或写 ~/.redis-pwd-test (chmod 600)

./pnl-flow.sh 190004670               # 某用户今日净流入/流出明细+聪换算+汇总
./pnl-flow.sh 190004670 20261125      # 指定日期
./pnl-flow.sh --seen 7531166219387478160   # 反查某笔账单是否被消费过
./pnl-flow.sh --local 860001          # 本地测试容器(127.0.0.1:6399, 配合 PnlRedisFlowCodecTest)
```

### 手工命令

```bash
R='redis-cli --tls --cacert /tmp/certs/redis/ca.pem -h zh-redis-cluster-1.idc-dev.bitv-ex.com -p 7001 -a '"$REDIS_PWD"' --no-auth-warning -c'
KEY="pnl:netflow:$(date +%Y%m%d):190004670"

$R CLUSTER KEYSLOT $KEY        # slot 落点 → 对照拓扑表定位节点
$R EXISTS $KEY; $R TTL $KEY    # 存在性 + 倒推最后写入时刻
$R HGETALL $KEY                # 全部明细

# in/out 汇总(一行版,聪→币)
$R HGETALL $KEY | awk 'NR%2==1{f=$0;next}{if(f~/:in$/)i+=$1+0;else o+=$1+0}END{printf "IN=%.4f OUT=%.4f NET=%.4f\n",i/1e8,o/1e8,(i-o)/1e8}'

# 反查账单消费标记
$R EXISTS pnl:seen:7531166219387478160
```

### 口径备注

- 仅 `BillPnlRule.flowDirection ≠ NEUTRAL` 的事件入实时净流入（买卖双腿/换汇/费用/划转账际互抵不入）；查询侧按账号 scope 过滤 + 缺价币剔除；
- 读侧（`PnlRealtimeService.readNetFlow`）失败自动降级 bill 当日直查（warn 日志 `[pnl] Redis 净流入读取失败,降级 bill 直查`），L3 次日重算兜底；
- 相关代码：`PnlBillFlowConsumer`（消费写入）/ `PnlRealtimeConfig`（三 bean + codec）/ `PnlFlowField`（field 协议）/ `PnlRealtimeService`（读侧与公式）。

## 本地测试容器

`pnl-codec-it-redis`（redis:7，`127.0.0.1:6399`）——`PnlRedisFlowCodecTest` 协议守卫测试专用：

```bash
docker run -d --name pnl-codec-it-redis -p 127.0.0.1:6399:6379 redis:7   # 丢失时重建
mvn test -Dtest=PnlRedisFlowCodecTest   # 无该容器时测试自动 skip
```
