# Redis 集群通用客户端（本地 Web 版）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `docker/redis/web-client/` 交付一个本地 Web 客户端：支持 TLS 证书（验 CA 链、可跳过 hostname）+ Redis Cluster 真集群感知，可管理多套连接、按 key 查询、SCAN 翻页浏览、五类型编辑，写操作二次确认并本地留痕。

**Architecture:** Node.js 单进程：Express 提供 REST API 和静态页面，ioredis 承担连接（单机 `Redis` / 集群 `Redis.Cluster`），核心逻辑拆成 lib/ 下的小模块（配置存储、客户端工厂、编解码、SCAN 会话、类型读写、留痕），前端原生 HTML/JS 单页无构建链。

**Tech Stack:** Node.js 20+、Express 4、ioredis 5、node:test（内置测试）、原生 HTML/CSS/JS。

**Spec:** `docker/redis/web-client/docs/2026-11-30-redis-web-client-design.md`

## Global Constraints

- 运行时依赖只有 `express` 与 `ioredis`；devDependencies 为零（测试用 `node --test`）；前端无构建链。
- 服务只绑定 `127.0.0.1`，端口默认 `7380`（被占用时向上顺延）。
- TLS 语义：验 CA 链、跳过 hostname 校验（覆盖 `checkServerIdentity` 返回 `undefined`），等价 `redis-cli --no-verify-hostname`；连接配置可关 TLS（本地容器模式）。
- 全链路 `returnBuffers: true`；合法 UTF-8 才可编辑，非 UTF-8 值后端拒绝写并前端禁用编辑。
- 所有写操作必须先写 `data/audit.log`（JSONL，时间/连接/key/命令/参数/旧值快照）；留痕失败不阻断写，但响应必须带 `warning` 字段。
- value 展示截断阈值 64KB；大集合（hash/set/zset）成员用 HSCAN/SSCAN/ZSCAN 游标分页，list 用 LRANGE 区间。
- key 浏览为 SCAN 翻页式：无总数/排序/跳页；模式匹配用 `MATCH`，每批条数默认 50、上限 500。
- 界面与 API 错误文案一律中文；密码只存本地 `data/connections.json`，API 输出脱敏（仅返回 `hasPassword`）。
- 代码与提交信息遵循 Conventional Commits（`feat:` / `test:` / `chore:`）。

## Review Focus

以下 5 类风险 spec 隐含但不会被常规功能测试覆盖，最可能影响使用者，每条都已在对应任务中安排测试：

1. **错误 CA 证书必须连接失败**（若实现把 `rejectUnauthorized` 置 false，链验证被一并跳过，证书安全形同虚设）→ Task 2 测试覆盖。
2. **非 UTF-8 值必须被后端拒绝编辑**（仅前端禁用按钮不够，直接调 API 不能写坏业务序列化数据）→ Task 6/7 测试覆盖。
3. **SCAN 期间 key 重复不能重复展示**（SCAN 语义允许重复返回，翻页聚合必须按 key 去重）→ Task 4 测试覆盖。
4. **集群某 master 不可达时必须显式报错**，不能静默返回部分数据让用户误以为查全了 → Task 4 测试覆盖。
5. **超长 value / 超大 hash 不能拖垮页面或接口**（截断与游标分页必须生效）→ Task 3、Task 5 测试覆盖。

---

## 文件结构

```
docker/redis/web-client/
├── package.json              # deps: express, ioredis; scripts: start/test
├── start.sh                  # 一键启动：npm install（缺省）+ 开浏览器 + node server.js
├── server.js                 # Express 入口：JSON 解析、静态托管、路由挂载、错误处理、127.0.0.1 监听
├── lib/
│   ├── config-store.js       # 连接配置 CRUD（data/connections.json），校验与脱敏
│   ├── redis-client.js       # 建客户端（TLS/密码/单机/集群）、TLS 选项语义、拓扑解析、客户端注册表
│   ├── codec.js              # Buffer 编解码：utf8/hex 判定、64KB 截断、JSON 探测
│   ├── scanner.js            # 多 master 并行 SCAN 会话（内存游标表 + 10min 过期）
│   ├── values.js             # 五类型元信息读取、值读取（游标分页）、写操作
│   └── audit.js              # 写操作留痕追加 JSONL
├── routes/
│   ├── connections.js        # /api/connections*（CRUD + 测试连接）
│   └── keys.js               # /api/keys 浏览、/api/key 详情、/api/key/edit 写入口
├── public/
│   ├── index.html            # 单页骨架：连接栏 / key 列表 / 详情栏 / 弹窗
│   ├── app.js                # 前端逻辑（fetch 封装、渲染、确认弹窗）
│   └── style.css             # 样式
├── test/
│   ├── config-store.test.js
│   ├── redis-client.test.js
│   ├── codec.test.js
│   ├── scanner.test.js
│   ├── values.test.js        # 集成（需 REDIS_IT 环境变量）
│   ├── audit.test.js
│   ├── api.test.js           # 集成（需 REDIS_IT）
│   └── run-integration.sh    # 起临时 redis 容器(6399) → 跑集成测试 → 删容器
├── data/                     # 运行时生成：connections.json、audit.log（.gitignore）
└── README.md
```

任务依赖：Task 1 → 2 → 3/4（可并行）→ 5 → 6 → 7 → 8 → 9。

---

### Task 1: 脚手架与连接配置存储

**Files:**
- Create: `docker/redis/web-client/package.json`
- Create: `docker/redis/web-client/.gitignore`
- Create: `docker/redis/web-client/lib/config-store.js`
- Test: `docker/redis/web-client/test/config-store.test.js`

**Interfaces:**
- Consumes: 无
- Produces:
  - `createConfigStore(filePath)` → `{ list(), get(id), create(data), update(id, data), remove(id) }`，所有方法返回 Promise
  - 连接对象形状：`{ id, name, host, port, password, tls, caCertPath, skipHostnameVerify, cluster, db }`
  - `sanitize(conn)` → 去掉 `password`，加 `hasPassword: boolean`
  - `validateConnection(data)` → 抛出 `ValidationError`（`err.status = 400`），规则：`name/host` 必填、`port` 1-65535、`cluster=true` 时 `db` 必须为 0

- [ ] **Step 1: 初始化目录与 git**

```bash
mkdir -p docker/redis/web-client/{lib,routes,public,test,data}
cd docker/redis/web-client && git init
```

写 `package.json`（name `redis-web-client`，`"type": "commonjs"`，`"scripts": {"start": "node server.js", "test": "node --test test/"}`, `"engines": {"node": ">=20"}`，deps `express ^4.19.2`、`ioredis ^5.4.1`）。写 `.gitignore`：`node_modules/`、`data/`。
运行 `npm install`，确认生成 lockfile。

- [ ] **Step 2: 写失败测试**

`test/config-store.test.js`：用 `node:test` + `node:fs/promises` + `os.tmpdir()` 建每个用例独立临时目录。
覆盖：`create` 返回带 `id`（`crypto.randomUUID()`）且持久化到文件；`list` 返回全部；`update` 局部更新且不动未传字段；`remove` 后 `get` 返回 `undefined`；`sanitize` 移除 `password` 并置 `hasPassword: true`（空密码为 `false`）；`validateConnection` 对缺 name、非法 port、`cluster:true, db:1` 抛 `status===400` 的错误；文件不存在时 `list` 返回 `[]`。

- [ ] **Step 3: 运行测试确认失败**

Run: `cd docker/redis/web-client && node --test test/config-store.test.js`
Expected: FAIL（模块不存在）

- [ ] **Step 4: 实现 `lib/config-store.js`**

实现要点：首次访问读文件，不存在则内存初始化为 `[]` 并惰性建目录；每次变更用 `fs.writeFile` 原子写（先写 `file.tmp` 再 `rename`）；`update` 用展开合并；`validateConnection` 只校验传入字段（`update` 允许局部）；抛错用 `class ValidationError extends Error { status = 400 }`。

- [ ] **Step 5: 运行测试确认通过**

Run: `cd docker/redis/web-client && node --test test/config-store.test.js`
Expected: 全部 PASS

- [ ] **Step 6: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: scaffold web-client and connection config store"
```

---

### Task 2: Redis 客户端工厂、TLS 语义与拓扑解析

**Files:**
- Create: `docker/redis/web-client/lib/redis-client.js`
- Test: `docker/redis/web-client/test/redis-client.test.js`

**Interfaces:**
- Consumes: Task 1 的连接对象形状
- Produces:
  - `buildTlsOptions(conn, caContent)` → `{ ca: string }` 且 `tls.checkServerIdentity` 恒返回 `undefined`；`conn.tls=false` 时返回 `undefined`
  - `buildRedisOptions(conn, caContent)` → `{ host, port, password?, tls?, returnBuffers: true, connectTimeout: 5000, maxRetriesPerRequest: 1, retryStrategy(t)=>..., lazyConnect: true }`
  - `createClient(conn)` → Promise，单机返回 `ioredis` 实例；`cluster=true` 时 `new Redis.Cluster([{host, port}], { redisOptions: buildRedisOptions(...), clusterRetryStrategy })`；已 `connect()`
  - `getOrCreate(conn)` / `closeClient(connId)` / `closeAll()`：按连接 id 的内存注册表
  - `parseClusterSlots(reply)` → `[{ start, end, master: {host, port, id}, replicas: [{host, port, id}] }]`
  - `findSlotOwner(topology, slot)` → `{ host, port }` 或 `null`
  - `getTopology(client)` → Promise<上述数组>（`client.call('cluster', 'slots')` 后 parse；单机返回 `[]`）

- [ ] **Step 1: 写失败测试**

`test/redis-client.test.js` 覆盖：
- `buildTlsOptions`：`tls:true` 时 `ca` 为传入内容、`checkServerIdentity('x', {})===undefined`、`skipHostnameVerify:false` 时**不覆盖** `checkServerIdentity`（保持 node 默认，即该字段不存在）；`tls:false` 返回 `undefined`
- `buildRedisOptions`：`returnBuffers===true`、`connectTimeout===5000`、`maxRetriesPerRequest===1`、`retryStrategy(3)===null`（重试上限 2 次）；cluster 连接不传 `db`
- `parseClusterSlots`：用真实结构样例 `[[0,5460,["10.80.5.36",7006,"id36"],["10.80.5.33",7003,"id33"]],[5461,10922,["10.80.5.34",7004,"id34"]]]`，断言 master/replicas/slot 段
- `findSlotOwner`：0→7006、5460→7006、5461→7004、16383→null（拓扑未覆盖）

- [ ] **Step 2: 运行测试确认失败**

Run: `cd docker/redis/web-client && node --test test/redis-client.test.js`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `lib/redis-client.js`**

要点：`buildTlsOptions` 只有 `conn.skipHostnameVerify` 为真才注入 `checkServerIdentity: () => undefined`（覆盖 hostname 校验，`rejectUnauthorized` 保持默认 `true` 以保留 CA 链验证——这是 Review Focus 1 的核心）；CA 文件内容由调用方读取（`fs.readFile(conn.caCertPath, 'utf8')`），读不到时抛 `{status:400, message:'CA 证书不可读: <path>'}`；`createClient` 用 `lazyConnect: true` + 显式 `await client.connect()`，集群模式用 `clusterRetryStrategy(times) => times > 2 ? null : 500`；`getOrCreate` 以 `conn.id` 为键，已存在且 `status==='ready'` 直接返回，否则新建。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd docker/redis/web-client && node --test test/redis-client.test.js`
Expected: 全部 PASS

- [ ] **Step 5: 手动验证真实 TLS + 集群连接**

用测试集群入口（`zh-redis-cluster-1.idc-dev.bitv-ex.com:7001`，密码读 `~/.redis-pwd-test`，CA `/tmp/certs/redis/ca.pem`，`skipHostnameVerify: true`）写一次性 node -e 片段：`createClient` 后 `getTopology` 应返回 3 个 master（10.80.5.34:7004 / 35:7005 / 36:7006）。再用**错误 CA** 重复一次，必须连接失败（Review Focus 1 的真实验证）。

- [ ] **Step 6: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: redis client factory with tls chain verification and cluster topology parsing"
```

---

### Task 3: Buffer 编解码

**Files:**
- Create: `docker/redis/web-client/lib/codec.js`
- Test: `docker/redis/web-client/test/codec.test.js`

**Interfaces:**
- Consumes: 无
- Produces:
  - `decode(buf)` → `{ encoding: 'utf8'|'hex', text: string|null, hex: string|null, editable: boolean }`（合法 UTF-8 时 `encoding:'utf8'`、`editable:true`；否则 `encoding:'hex'`、`editable:false`）
  - `truncate(buf, maxBytes = 65536)` → `{ buf, truncated: boolean }`（按字节截断）
  - `isEditable(decoded)` / `tryFormatJson(text)` → 格式化后的字符串或 `null`

- [ ] **Step 1: 写失败测试**

覆盖：全 ASCII / 中文 UTF-8 → `utf8` 且 `editable`；protobuf 样例字节 `Buffer.from([0x0a,0xff,0x08,0x01])` → `hex` 且 `editable:false`；空 Buffer → `utf8`、`text:''`；含控制字符 `\u0000` 的 Buffer 按 `hex`（不可编辑）；`truncate` 对超长 buffer 返回 `truncated:true` 且 `buf.length===maxBytes`，恰好等长时 `truncated:false`；`tryFormatJson('{"b":1,"a":[2,3]}')` 返回带缩进字符串，非法 JSON 返回 `null`。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd docker/redis/web-client && node --test test/codec.test.js`

- [ ] **Step 3: 实现 `lib/codec.js`**

判定方式：`Buffer.toString('utf8')` 后 `Buffer.from(text,'utf8').equals(buf)` 且文本不含 `\u0000` 才视为合法 UTF-8（往返相等判定，避免误判非法字节序列）；`hex` 取 `buf.toString('hex')`。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd docker/redis/web-client && node --test test/codec.test.js`

- [ ] **Step 5: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: buffer codec with utf8/hex detection and truncation"
```

---

### Task 4: 多 master 并行 SCAN 会话

**Files:**
- Create: `docker/redis/web-client/lib/scanner.js`
- Test: `docker/redis/web-client/test/scanner.test.js`

**Interfaces:**
- Consumes: Task 2 的 `getTopology`/`createClient` 形状；节点客户端须有 `scan(cursor, 'MATCH', pattern, 'COUNT', count)`
- Produces:
  - `createScanner({ getNodes, getClient })` → `{ start({ pattern, count }) → { sessionId }, page(sessionId, { count }) → { keys: string[], done: boolean, errors: [{node, message}] } }`
  - `getNodes()` 返回 `[{host, port}]`（master 列表）；`getClient(node)` 返回该节点的已连接客户端
  - 会话内存存储：`Map<sessionId, { cursors: Map<nodeKey,string>, pattern, createdAt }>`；`page` 时对未完成节点各 SCAN 一轮，聚合、**按 key 去重**、过滤空 key；全部游标归 `'0'` 时 `done:true` 并删除会话；超过 10 分钟未访问的会话在下次 `page`/`start` 时清理
  - 某节点 SCAN 抛错时记入 `errors`，不吞掉——`errors` 非空时前端展示提示（Review Focus 4）

- [ ] **Step 1: 写失败测试**

用内存假客户端（`Map<key, true>` + 固定假游标序列）覆盖：
- 3 节点各 2 批游标，翻完后 `page` 返回的 `keys` 数正确、`done:true`
- **同一 key 在两节点返回时去重**（Review Focus 3）
- 一个节点 `scan` 抛错 → 该 page 返回 `errors.length===1` 且其余节点 keys 仍返回
- 会话过期清理：用可注入 `now()`，15 分钟后 `page` 抛 `{status:404, message:'扫描会话已过期，请重新刷新'}`

- [ ] **Step 2: 运行测试确认失败**

Run: `cd docker/redis/web-client && node --test test/scanner.test.js`

- [ ] **Step 3: 实现 `lib/scanner.js`**

要点：`page` 用 `Promise.all` 并行；每节点 `scan(cursor, 'MATCH', pattern || '*', 'COUNT', String(count))`（ioredis 返回 `[nextCursor, keys]`，key 为 Buffer 时 `toString('utf8')`）；去重用 `Set`，跨批次也要用会话级 `seen: Set` 防同一 key 在后续批次重复出现；`cursors` 初始化为每个 master 的 `'0'`。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd docker/redis/web-client && node --test test/scanner.test.js`

- [ ] **Step 5: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: parallel multi-master scan sessions with dedupe and error reporting"
```

---

### Task 5: 五类型元信息与值读取（游标分页）

**Files:**
- Create: `docker/redis/web-client/lib/values.js`
- Test: `docker/redis/web-client/test/values.test.js`

**Interfaces:**
- Consumes: Task 2 `findSlotOwner`/`getTopology`、Task 3 `decode`/`truncate`
- Produces:
  - `getKeyMeta(client, key, { topology })` → `{ exists, type, ttl, slot?, ownerNode? }`（集群时算 `CLUSTER KEYSLOT` 并映射 owner）
  - `readKey(client, key, { topology, cursor, count })` → 按类型的统一结构：
    - string: `{ type:'string', value: decode(...) 结构, length }`
    - hash: `{ type:'hash', items:[{field:{...decode}, value:{...decode, truncated}}], cursor, totalType:'hash' }`（HSCAN）
    - list: `{ type:'list', items:[{index, value:{...}}], start, end, cursor: null }`（LRANGE 按页）
    - set: `{ type:'set', items:[{...decode}], cursor }`（SSCAN）
    - zset: `{ type:'zset', items:[{member:{...decode}, score}], cursor }`（ZSCAN）
    - 不存在: `{ exists: false }`
  - `decode` 返回结构复用 Task 3，额外带 `truncated`

- [ ] **Step 1: 写集成测试**

`test/values.test.js` 顶部：`const it = process.env.REDIS_IT ? test : test.skip`，连接 `REDIS_IT` 指定地址（默认 `127.0.0.1:6399`）。每个用例用 `it-` 前缀 key 并在 `after` 清理。覆盖：
- 五类型各建一个 key，`getKeyMeta` 的 type/ttl 正确；cluster 参数为空时 `slot` 为 `undefined`
- string 值读回 decode 为 `utf8`
- hash 50 个字段，`count:20` 翻页 `cursor` 两次能翻完且不重复
- list 10 个元素按 `start:0,end:4` 读 5 个，下标正确
- zset 带 score 排序读回
- 写入二进制 buffer 的 string value 读回 `editable:false`
- 超大 value（100KB）读回 `truncated:true`（Review Focus 5）

- [ ] **Step 2: 起测试容器并运行确认失败**

```bash
docker run -d --rm --name redis-it -p 6399:6379 redis:7 && sleep 1
cd docker/redis/web-client && REDIS_IT=1 node --test test/values.test.js
```
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `lib/values.js` 读取部分**

要点：ioredis 早于 5.x 的 `hscan` 返回扁平数组（`[cursor, [f1,v1,...]]`），需按 `returnBuffers` 的真实返回解析；hash 用 `hscan`，set 用 `sscan`，zset 用 `zscan`，list 用 `lrange` + `llen` 判断翻页；所有 Buffer 过 `truncate` 再 `decode`；`TYPE` 返回 Buffer 时转小写字符串。

- [ ] **Step 4: 运行测试确认通过**

```bash
cd docker/redis/web-client && REDIS_IT=1 node --test test/values.test.js
```

- [ ] **Step 5: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: typed key metadata and cursored value readers"
```

---

### Task 6: 写操作与审计留痕

**Files:**
- Create: `docker/redis/web-client/lib/audit.js`
- Modify: `docker/redis/web-client/lib/values.js`
- Test: `docker/redis/web-client/test/audit.test.js`
- Test: `docker/redis/web-client/test/values.test.js`（追写操作用例）

**Interfaces:**
- Consumes: Task 5 的 `readKey`（取旧值快照）、Task 1 连接对象（`id/name`）
- Produces:
  - `createAudit(filePath)` → `{ record(entry) }`，`entry = { connId, connName, key, command, args, oldValue }`，追加一行 JSONL；返回 Promise；写失败抛错（由调用方转 warning）
  - `applyEdit(client, key, edit, { conn })` → `{ ok: true, oldValue, warning? }`，`edit = { op, ... }`
  - 支持的 op：`setString {value}`、`hset {field, value}`、`hdel {field}`、`lset {index, value}`、`lpush/rpush {value}`、`lrem {value, count}`、`sadd/srem {member}`、`zadd {member, score}`、`zrem {member}`、`expire {seconds}`、`persist`、`unlink`、`rename {newKey}`、`create {type, value}`
  - 所有 op 前用 `readKey` 取旧值快照（截断 4KB 存入 audit）；`setString/create` 时对值做 UTF-8 合法性检查，**非 UTF-8 输入拒绝**（`status:400`，错误信息“该值不是合法 UTF-8 文本，禁止写入，以免损坏业务数据”）——Review Focus 2 的后端防线
  - `rename` 在集群模式且新旧 key 槽位不同时抛 `{status:400, message:'集群模式下 RENAME 不支持跨槽 key'}`（预先 `CLUSTER KEYSLOT` 比较）

- [ ] **Step 1: 写失败测试**

`test/audit.test.js`：临时目录，`record` 后文件为一行合法 JSON、字段齐全；连续两行追加不覆盖；目录不可写时 `record` 抛错。
`test/values.test.js` 追写（集成）：各 op 生效后读回一致；`applyEdit` 返回 `oldValue` 且 audit 文件新增一行；对二进制 string 发 `setString` 被拒绝且原值未变（Review Focus 2）；`rename` 单机可用；`expire/persist` TTL 变化正确。

- [ ] **Step 2: 运行测试确认失败**

```bash
cd docker/redis/web-client && REDIS_IT=1 node --test test/audit.test.js test/values.test.js
```

- [ ] **Step 3: 实现 `lib/audit.js` 与 `lib/values.js` 写部分**

要点：audit 先 `fs.mkdir(dirname, {recursive:true})` 再 `appendFile`；`applyEdit` 先取旧值→写 audit（try/catch，失败设 warning）→执行命令→返回；`create` 用统一方式（string 用 `SET`，hash 先 `HSET field value`，list `RPUSH`，set `SADD`，zset `ZADD`）；`rename` 用 `RENAME`（新旧槽位不同 → 集群 `RENAMENX` 也会 CROSSSLOT，需报错提示）。

- [ ] **Step 4: 运行测试确认通过**

```bash
cd docker/redis/web-client && REDIS_IT=1 node --test test/audit.test.js test/values.test.js
```

- [ ] **Step 5: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: typed write operations with audit trail and binary-value guard"
```

---

### Task 7: REST API 与服务入口

**Files:**
- Create: `docker/redis/web-client/routes/connections.js`
- Create: `docker/redis/web-client/routes/keys.js`
- Create: `docker/redis/web-client/server.js`
- Create: `docker/redis/web-client/test/run-integration.sh`
- Test: `docker/redis/web-client/test/api.test.js`

**Interfaces:**
- Consumes: Task 1–6 全部模块
- Produces（REST，全部 `application/json`）：
  - `GET /api/connections` → `[sanitize(conn)]`
  - `POST /api/connections` → 新建（`body` 同连接形状，`password` 可空）
  - `PUT /api/connections/:id` → 局部更新（`password` 为 `"__KEEP__"` 时保留原值，供前端“不修改密码”）
  - `DELETE /api/connections/:id` → `{ok:true}` 并 `closeClient(id)`
  - `POST /api/connections/:id/test` → `{ok:true, topology}` 或 `{ok:false, message}`
  - `GET /api/topology?connId=` → `{ masters:[...], slots:parse结果 }`
  - `GET /api/keys?connId=&pattern=&sessionId=&count=` → `{ sessionId, keys:[{key,type,ttl}], done, errors }`（无 sessionId 时新建会话；type/ttl 用 pipeline 批量取，失败降级为 `'?'`）
  - `GET /api/key?connId=&key=&cursor=&count=` → `readKey` 结果 + `meta`
  - `POST /api/key/edit` → `body: { connId, key, edit }` → `applyEdit` 结果
  - `app` 工厂导出（`createApp({ store, scanner, audit, env })`）便于测试注入；`server.js` 只做组装与监听，端口从 `PORT`/默认 7380 开始 `listen` 失败顺延（最多试 10 个）
  - 全局错误处理：`err.status || 500`，`message` 中文；404 未知路由；`express.json({ limit: '2mb' })`

- [ ] **Step 1: 写失败测试**

`test/api.test.js`（集成，`REDIS_IT` 控制）：起 `createApp` 于 `port 0`，用 `fetch` 断言：
- 连接 CRUD 全流程 + `sanitize` 不含 password + `__KEEP__` 密码保持
- `POST /api/connections/:id/test` 连本地 redis 返回 `ok:true`
- `GET /api/keys` 首次返回 `sessionId` 与 keys，二次带 `sessionId` 翻页 `done:true`
- `GET /api/key` 返回 hash 结构
- `POST /api/key/edit` 改 string 成功且 audit 文件有新行
- 非 UTF-8 setString 返回 `400` 且提示中文（Review Focus 2）
- 未知路由 404、缺 `connId` 返回 400

- [ ] **Step 2: 运行测试确认失败**

```bash
cd docker/redis/web-client && REDIS_IT=1 node --test test/api.test.js
```

- [ ] **Step 3: 实现路由与 `server.js`**

要点：所有路由用 `async (req,res,next)` + `try/catch(next)`；`connId` 统一经 `store.get` 校验并 `createClient`；`/api/keys` 的 `getNodes` 从 `getTopology` 取 master 列表（单机模式返回 `[最简{host,port}]`）；审计写入 `data/audit.log`（`AUDIT_PATH` 环境变量可覆盖，测试用临时文件）；服务端把 `URLSearchParams` 的 `count` 夹在 `1..500`。

- [ ] **Step 4: 运行测试确认通过**

```bash
cd docker/redis/web-client && REDIS_IT=1 node --test test/api.test.js
```

- [ ] **Step 5: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: rest api for connections, key browsing, detail and edits"
```

---

### Task 8: 前端单页

**Files:**
- Create: `docker/redis/web-client/public/index.html`
- Create: `docker/redis/web-client/public/app.js`
- Create: `docker/redis/web-client/public/style.css`

**Interfaces:**
- Consumes: Task 7 的 REST API
- Produces: 浏览器可用界面；无构建步骤，`server.js` 静态托管 `public/`

- [ ] **Step 1: 写页面骨架 `index.html`**

结构：顶部栏（连接下拉 + 连接/断开 + 状态徽标 + “新建连接”/“编辑连接”按钮）、拓扑条（master 列表与 slot 段）、左栏（pattern 下拉 + 自定义输入 + 刷新 + key 表格 + 上一页/下一页）、右栏（key 名、slot→节点、类型徽标、TTL 与改/移除按钮、类型对应的表格或编辑框、添加/删除/重命名/删除 key 按钮）、模态框容器（连接编辑表单、写操作确认）。`style.css` 用 CSS 变量，桌面两栏、窄屏单栏。

- [ ] **Step 2: 实现 `app.js`**

要点：
- `api(path, opts)` 封装 `fetch` + JSON + 错误 toast（中文）
- 连接列表加载/切换存 `localStorage.lastConnId`；新建/编辑表单提交 `PUT/POST`；表单密码留空时提交 `"__KEEP__"`（编辑态）
- 浏览：首次 `GET /api/keys?connId&pattern`，记住 `sessionId`，翻页带 `sessionId`；`done` 时禁用下一页；`errors` 非空时 toast 提示“部分节点扫描失败：…”
- 详情：按 `type` 渲染（string→textarea + “JSON 格式化”开关；hash/set/zset→表格；list→行内编辑）；`editable:false` 时 value 只读展示 hex 并禁用保存按钮，显示“非 UTF-8 值，仅可查看”（Review Focus 2 前端防线）
- 所有写操作先弹确认（显示连接名、命令、key，危险操作用红色按钮），确认后 POST `/api/key/edit`，成功后刷新详情
- TTL 显示人性化（`47h 12m` / `无过期`）

- [ ] **Step 3: 手动验证清单（浏览器）**

起服务（Task 9 的 start.sh 或 `node server.js`）连本地 redis7（127.0.0.1:6379）手工验证：
1. 新建/编辑/删除连接；错误密码 `test` 连接显示中文错误
2. 浏览 `it-*` key 翻页、pattern 过滤、done 后按钮禁用
3. string 编辑保存；hash 增删改字段；list 改下标；set/zset 增删；TTL 修改与移除
4. 写入二进制值后用 `redis-cli` 造一个，页面显示 hex 且保存按钮禁用
5. 删除 key 前确认弹窗出现，取消不删除
6. 刷新页面后连接仍在下拉中（持久化）

- [ ] **Step 4: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: single-page frontend for browsing and editing keys"
```

---

### Task 9: 启动脚本、文档与真实环境冒烟

**Files:**
- Create: `docker/redis/web-client/start.sh`
- Create: `docker/redis/web-client/README.md`
- Create: `docker/redis/web-client/test/run-integration.sh`（若 Task 7 未建）

**Interfaces:**
- Consumes: Task 7 `server.js`
- Produces: `./start.sh` 一键启动

- [ ] **Step 1: 写 `start.sh` 与 `run-integration.sh`**

`start.sh`：`cd "$(dirname "$0")"`、`[ -d node_modules ] || npm install --no-audit --no-fund`、`PORT=${PORT:-7380}`、后台 `node server.js` 后轮询 HTTP 就绪再 `open "http://127.0.0.1:$PORT"`，`exec` 保持前台。`run-integration.sh`：检查 6399 未占用→`docker run -d --rm --name redis-it -p 6399:6379 redis:7`→`REDIS_IT=1 node --test test/`→`docker rm -f redis-it`（trap 清理）。

- [ ] **Step 2: 写 `README.md`**

内容：用途与差异化（TLS CN-only + 集群）、启动方式、连接配置字段说明（TLS/CA/跳过 hostname/集群/密码）、数据文件位置（`data/connections.json` 明文密码警告、`data/audit.log` 留痕）、测试命令（`npm test`、`./test/run-integration.sh`）、与 `pnl-flow.sh` 的关系、已知限制（翻页式无总数、二进制只读、仅本机）。

- [ ] **Step 3: 全量测试**

```bash
cd docker/redis/web-client && npm test && ./test/run-integration.sh
```
Expected: 全部 PASS

- [ ] **Step 4: 真实集群冒烟（手动）**

`./start.sh`，新建连接指向测试集群（TLS、CA `/tmp/certs/redis/ca.pem`、跳过 hostname、密码文件内容、集群模式）：
1. 连接成功，拓扑条显示 3 master 与 slot 段
2. pattern `pnl:netflow:20261125:*` 翻页浏览，能看到跨 3 个 master 的数据（对比 `redis-cli --scan` 抽样）
3. 打开 `pnl:netflow:20261125:190004228`，slot→节点显示正确、hash 字段可读
4. 临时写一个 `it-smoke` key，编辑、改 TTL、删除，确认弹窗与 `data/audit.log` 留痕
5. 用错误 CA 建连接，`test` 必须失败（Review Focus 1 端到端）

- [ ] **Step 5: 提交**

```bash
cd docker/redis/web-client && git add -A && git commit -m "feat: launcher, docs and integration runner"
```

---

## 自检记录

- **Spec 覆盖**：连接管理→Task 1/7/8；TLS 语义→Task 2；拓扑展示→Task 2/8；按 key 查询与 slot 展示→Task 5/7/8；SCAN 翻页浏览→Task 4/7/8；五类型编辑+TTL+rename/unlink+create→Task 6/7/8；确认弹窗→Task 8；留痕→Task 6；非 UTF-8 只读→Task 3/6/7/8；64KB 截断与大集合分页→Task 3/5；启动脚本与文档→Task 9。无遗漏。
- **类型一致性**：`sanitize`、`createClient`、`parseClusterSlots`、`findSlotOwner`、`createScanner/start/page`、`readKey`、`applyEdit`、`createAudit`、`createApp` 在定义处与消费处的签名一致。
- **Review Focus 落点**：1→Task 2 Step 1/5；2→Task 6/7（后端拒绝）+ Task 8（前端禁用）；3→Task 4 Step 1；4→Task 4 Step 1；5→Task 3（截断）+ Task 5（HSCAN 分页）。
