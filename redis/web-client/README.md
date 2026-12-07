# Redis 集群通用客户端（本地 Web 版）

本地自用的 Redis 客户端，专门解决市面工具的两个缺口：

1. **TLS 证书连接**：支持 CA 证书 + 跳过 hostname 校验（验证 CA 链、不验证 hostname），适配 CN-only 无 SAN 的集群证书（等价 `redis-cli --no-verify-hostname`）；
2. **真集群感知**：只需填入口节点，自动发现拓扑；按 key 精确查询并显示 `slot → master` 映射；SCAN 浏览时聚合所有 master 节点，不会只看到 1/3 的 key。

起家于 `docker/redis/pnl-flow.sh` 已验证的连接方式，把它做成了通用界面。

## 启动

```bash
cd docker/redis/web-client
./start.sh          # 首次自动 npm install，就绪后自动打开浏览器
# 或
npm start           # 手动打开 http://127.0.0.1:7380
```

- 仅监听 `127.0.0.1`，端口默认 7380（被占用自动顺延，`PORT=xxxx ./start.sh` 可指定）；
- 依赖：Node.js 20+，运行时仅 `express` 与 `ioredis`；前端原生 HTML/JS，无构建链。

## 使用

1. 点「＋ 新建连接」，按需填写：
   - **Host / Port**：集群模式填任意入口节点（如 `zh-redis-cluster-1.idc-dev.bitv-ex.com:7001`）；
   - **密码**：测试集群密码，留空表示无密码；
   - **启用 TLS** + **CA 证书路径**（默认 `/tmp/certs/redis/ca.pem`，与 `pnl-flow.sh` 同一张）；
   - **跳过 hostname 校验**：证书无 SAN 时勾选（CN-only 证书必勾）；
   - **集群模式**：测试集群勾选；本地 `127.0.0.1:6399` 容器不勾；
2. 「连接」后顶部展示集群拓扑（master 与 slot 段）；
3. 左侧按 pattern 浏览 key（`pnl:*`、`pnl:netflow:*` 等预设或自定义），翻页式 SCAN；
4. 点击 key 查看详情并按类型编辑：string 编辑框（带 JSON 格式化）、hash/list/set/zset 表格增删改、TTL 改/移除、重命名、删除、新增 key；
5. 所有写操作先弹窗确认，并追加留痕到 `data/audit.log`。

## 数据与安全

| 文件 | 内容 | 说明 |
|---|---|---|
| `data/connections.json` | 连接配置（含明文密码） | 与 `~/.redis-pwd-test` 习惯一致；**不要提交到任何仓库**（已在 .gitignore） |
| 浏览器 localStorage | `redisClient.connections` | 每次保存/加载自动同步一份**含密码的完整连接配置**，可在 DevTools → Application → Local Storage 查看；服务端数据丢失后，下拉为空时会出现「从浏览器缓存恢复连接」按钮，一键恢复 |
| `data/audit.log` | 写操作留痕 JSONL | 时间/连接/key/命令/参数/旧值快照；留痕失败不阻断写，但接口会带 warning |

> **集群 + TLS 必看**：Redis Cluster 返回的节点是 **IP:port**，而证书通常只有域名（CN-only 无 SAN、不含 IP SAN），默认 TLS hostname 校验对节点 IP 必然失败（报 `Failed to refresh slots cache`）。这是 `pnl-flow.sh` 使用 `--no-verify-hostname` 的原因。本工具在勾选 TLS/集群时会默认联动勾选 **「跳过 hostname 校验」**（CA 链验证仍然保留）；若连接失败，按错误提示逐项检查即可。

- 服务只绑定 `127.0.0.1`，不做鉴权，勿暴露到局域网；
- 非 UTF-8 二进制值只读展示 hex（前端禁用编辑 + 后端拒绝未确认覆盖），防止写坏业务序列化数据；
- 集群模式下 RENAME 跨槽会被拒绝并提示（Redis CROSSSLOT 限制）。

## 测试

```bash
npm test                 # 单元测试（集成测试自动跳过）
./test/run-integration.sh  # 起临时 redis 容器(6399) → 全量测试 → 清理
```

集成测试需要本机 Docker 可用。

## 已知限制

- 浏览为 SCAN 翻页式：无总数、无排序、无任意跳页（SCAN 语义决定），每页 50/100/200 条可选；
- 值展示超过 64KB 截断（完整值仍可在浏览器中通过截断提示确认长度）；
- 大 hash/set/zset 用游标「加载更多」分页，list 按段翻页；
- 不做 pub/sub、慢日志、内存分析等诊断功能；
- 不做跳板/端口转发的地址映射（设计为始终在公司网络/VPN 内使用）。

## 与 pnl-flow.sh 的关系

`docker/redis/pnl-flow.sh` 保持不变，仍是 pnl 业务专用查询脚本。本工具复用了它的连接语义（TLS/CA/跳过 hostname 校验/集群），并把 `pnl:netflow:{yyyyMMdd}:{userId}` 这类 key 的查询变成通用能力。
