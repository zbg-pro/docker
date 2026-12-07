# kibana-cli —— Kibana 日志查询命令行工具

纯只读的 Kibana 日志命令行查询工具，Python3 标准库实现（零第三方依赖），支持测试/线上多环境切换。设计文档见 `docs/2026-12-07-kibana-cli-design.md`。

## 安装

```bash
bash install-kibana.sh
source ~/.zshrc   # 或重开终端
```

## 首次配置（必须）

账号密码只落本机 `config.json`（权限 600，已被 `.gitignore` 排除），不进 git：

```bash
kb --init        # 交互式输入地址/数据视图/账号/密码，回车保留现值
```

`config.json` 结构（`dataView` 存索引模式 title，**不是**数据视图 UUID）：

```json
{
  "dev":  { "kibana": "https://zh-kibana.dev.bitv-ex.com",
            "dataView": "applog-*", "username": "...", "password": "..." },
  "prod": { "kibana": "", "dataView": "", "username": "", "password": "" }
}
```

## 用法

```bash
kb                          # 交互菜单：选环境 → 选服务(可模糊过滤/回车跳过) → 关键字 → 时间窗 → 展示
kb dev login_log --last 1h  # 单次查询：最近1小时含 login_log
kb dev "app:xxx AND error" --last 7d --limit 50
kb dev error --json | jq .  # JSONL 输出接管道；空结果提示走 stderr，stdout 纯净
```

- 查询语法：Lucene `query_string`（关键字、`字段:值`、`AND/OR`），非 KQL
- 菜单选服务：列出最近 24h 有日志的服务（按日志量排序），输过滤词缩小范围、输序号选中、直接回车不限服务；选中后查询自动带 `app:"服务名"`，循环内 `回车=刷新 / a=换服务 / n=新条件 / q=退出`
- 时间窗：`15m` / `2h` / `7d`，默认 15m
- 默认按 `@timestamp` 倒序，返回前 N 条（`--limit`，默认 200）

## prod 环境接入

1. `kb --init` 填 prod Kibana 地址与账号，数据视图可留空；
2. 首次 `kb` 进菜单选 prod 时，自动列出该环境全部数据视图（`GET /api/data_views`），按序号选择后自动写回 `config.json`。

## cookie 与登录

- 登录走 `POST /internal/security/login`（Kibana 9.x basic provider 格式，`kbn-version` 头 CSRF 防护），cookie 缓存在 `~/.cache/kibana-cli/<env>.cookie`；
- cookie 失效（401）自动重登一次，无感续期；重登仍 401 会提示凭据无效。

## 已知校准事实（Kibana 9.4.3 实测）

- 搜索端点：`POST /internal/search/es`，body 为 `{"params": {"index": <索引模式>, "body": <ES DSL>}}`——**index 必须填数据视图的 title（如 `applog-*`），填 UUID 会 0 分片空结果**；
- 该端点直通 ES：`params.body` 是纯 ES DSL，Kibana 特有结构（`language: kuery`）会报 parsing_exception；
- 平铺 DSL（不包 `params`）会被静默忽略 query/size/sort（默认 match_all size=10），务必包 `params`；
- 日志常用字段：`@timestamp` / `level` / `app`（服务名）/ `hostname`（pod 名）/ `message` / `traceId` / `logger_name`。

## 故障排查

| 现象 | 原因与处置 |
|---|---|
| 无法连接 xxx，请检查网络/VPN | 测试环境需在内网/VPN 下 |
| 登录失败 (HTTP 401) | 账号密码错，重跑 `kb --init` |
| 查询 total=0 但 Discover 有数据 | `dataView` 填的是 UUID 或错的模式，改成数据视图的 title |
| Kibana 升级后报 parsing_exception | 对照浏览器 F12 抓包核对 `kibana.py` 搜索层注释块与 `tests/test_search.py` 契约 |
