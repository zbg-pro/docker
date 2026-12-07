# Redis 集群通用客户端（本地 Web 版）设计文档

日期：2026-11-30　作者：张玲 × HighBlock-小叮当
状态：待确认

## 背景与动机

现有 `docker/redis/pnl-flow.sh` 已验证了一条"市面工具走不通"的连接路径：

- 测试环境 Redis Cluster 使用 **TLS 单向认证**（CA 证书：`/tmp/certs/redis/ca.pem`），且证书 **CN-only 无 SAN**，必须跳过 hostname 校验（`--no-verify-hostname`，仅保留 CA 链验证）；
- 集群模式连接（`redis-cli -c`），按 key 算 slot 自动跟随 MOVED；
- 密码从环境变量或 `~/.redis-pwd-test`（chmod 600）读取。

市面上现成客户端（Another Redis Desktop Manager、RedisInsight、Medis 等）的痛点：要么不支持"CA 证书 + 跳过 hostname 校验"组合（CN-only 证书握手直接失败），要么集群支持残缺（只连入口一个节点，SCAN 只扫到 1/3 的 key，跨槽 key 查不到）。因此自建一个本地客户端，把 `pnl-flow.sh` 已验证的连接能力泛化，加上通用 key 浏览/查询/编辑界面。

## 目标

1. **连接配置管理**：可增删改多套连接配置（测试集群 / 本地容器 / 未来 UAT），每套含：名称、host、port、密码（可空）、CA 证书路径、TLS 开关、跳过 hostname 校验开关、集群/单机模式。配置持久化在本地文件，重启后仍在。
2. **按 key 精确查询**：输入完整 key → 显示存在性、类型、TTL、slot 及所属节点（沿用 pnl-flow.sh 的 slot→节点展示习惯）、按类型的值内容；值若为 JSON 则格式化展示。
3. **key 浏览**：SCAN 方式分页拉取全量 key，支持 pattern 过滤（常用 pattern 下拉 + 自定义输入）、每页条数可调、上一页/下一页；集群模式下**聚合所有 master 节点**的 SCAN 结果；列表每行显示 key 名、类型、TTL，点击进入详情。
4. **key 编辑（常规五类型）**：
   - string：查看/修改 value（大 value 截断展示 + 全文查看/编辑）；
   - hash：字段列表 + 增删改 field；
   - list：按区间查看 + 修改指定下标 / 头尾插入 / 删除元素；
   - set：成员列表 + 增删成员；
   - zset：按 score 排序查看 + 增删成员、改 score；
   - TTL：查看 / EXPIRE 设新值 / PERSIST 移除；
   - key 级：DEL（用 UNLINK）、RENAME、新增 key（先选类型）；
   - 所有写操作前端弹窗二次确认。
5. **集群拓扑展示**：连接成功后展示 CLUSTER SLOTS 解析出的 master/replica 列表及负责的 slot 段。

## 非目标（本期不做）

- 不做 pub/sub、慢日志、内存分析、客户端列表等诊断功能；
- 不做 stream 类型编辑、批量删除、FLUSHDB 等高危操作；
- 不做多用户/鉴权（仅本机自用，服务只绑定 127.0.0.1）；
- 不做生产环境直连优化（如读写分离、只读模式锁）；写操作防护仅靠二次确认+留痕；
- 不做 key 浏览的总数统计/排序/任意跳页（SCAN 语义决定，翻页式已够用）；
- 不做跳板/端口转发的地址映射（始终 VPN/内网使用）；
- 不替换 `pnl-flow.sh`，二者独立共存。

## 约束

- 运行环境：用户本机 macOS，Node.js v20 已装，允许 npm 安装依赖；
- 依赖尽量少：后端 `express` + `ioredis` 两个核心依赖；前端原生 HTML/CSS/JS 单页，**无构建链**（不用 React/打包器）；
- 密码以明文存本地配置文件（与现有 `~/.redis-pwd-test` 习惯一致），配置文件不得提交到任何仓库（本目录非 git repo，写进 README 提醒即可）；
- 界面文案中文；
- 连接测试环境集群时证书校验行为必须与 `pnl-flow.sh` 语义一致：**验 CA 链、不验 hostname**。

## 已定决策（用户拍板或沿用现状）

| 决策点 | 结论 | 来源 |
|---|---|---|
| 形态 | 本地 Web 服务 + 自动打开浏览器 | 用户选定 |
| 编辑深度 | 常规五类型（string/hash/list/set/zset）编辑 | 用户选定 |
| 技术栈 | Node.js + Express + ioredis；前端原生单页 | 我的建议，随形态自然推导 |
| 跳过 hostname 校验 | Node 侧用 `tls.checkServerIdentity` 覆盖为仅验 CA 链，对应 redis-cli `--no-verify-hostname` 语义 | 沿用 pnl-flow.sh |
| 密码/CA 路径 | 存连接配置文件；CA 默认 `/tmp/certs/redis/ca.pem` | 沿用 pnl-flow.sh |
| 服务地址 | 固定 127.0.0.1，端口默认 7380（冲突时顺延） | 我的默认 |
| 集群 SCAN | 对所有 master 并行 SCAN，服务端按 cursor 聚合分页 | 需求核心 |
| 存放位置 | `docker/redis/web-client/`（配置文件在 `data/connections.json`） | 我的默认，可调整 |
| key 浏览契约 | 翻页式：上一页/下一页 + pattern 过滤，不提供总数/排序/跳页；集群 SCAN 对所有 master 并行，服务端透传各节点 cursor，近零内存 | 用户选定 |
| 值编码口径 | 全链路 Buffer 读取；合法 UTF-8 文本可编辑，非 UTF-8 值只展示 hex 预览并**禁止编辑**（防写坏业务序列化数据） | 用户选定 |
| 写安全护栏 | 二次确认 + 本地操作留痕（时间/连接/key/命令/旧值快照，追加写 `data/audit.log`） | 用户选定 |
| 网络前提 | 始终公司网络/VPN，集群拓扑内网地址直接可达；不做 NAT/地址映射 | 用户选定 |

## builder 审查已验证的事实（2026-11-30）

- 测试集群 Redis 6.2.21，3 master（10.80.5.34:7004 / 10.80.5.35:7005 / 10.80.5.36:7006）+ 3 replica；入口 `zh-redis-cluster-1.idc-dev.bitv-ex.com:7001` 是副本节点，非本 master 槽位返回 MOVED——必须集群感知客户端；
- 本机 TLS + 密码直连 3 master 全通（与 pnl-flow.sh 环境一致）；
- 集群规模 ≈ 137 万 key / ~300MB，key 名均 UTF-8 文本。

## 留给 builder 的部分

- REST API 的具体路由与响应结构；
- 集群 SCAN cursor 的会话内管理方式（建议内存 map + 过期时间）；
- 前端页面布局与交互细节（三个区域：连接选择/编辑、key 查询/浏览列表、值详情/编辑）；
- 大 value 的截断阈值（建议 64KB 截断，提供"查看原文"二次拉取）；
- 值编码展示（二进制 value 的兜底显示）；
- 错误处理与提示文案。
