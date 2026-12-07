# kibana-cli 设计文档（2026-12-07）

## 意图与动机

排障时在终端直接查 Kibana 日志，不开网页 Discover。测试环境（zh-kibana.dev.bitv-ex.com）与线上环境一套工具多配置切换。参照本机 ktool.py 的形态与风格。

## 目标

- 多环境：dev（地址与 dataViewId 已知）、prod（地址待补，配置留位）
- 鉴权方案 A：账号密码存本项目 config.json（权限 600，gitignore 不入库），脚本自动登录换 sid cookie，缓存复用，401 自动重登
- 两种用法：无参数进交互菜单（参照 ktool.py）；带参数直接查询，输出可接 jq/grep 管道
- 过滤：KQL + 时间窗 + limit，命中关键字高亮
- 纯只读，只做日志查询

## 非目标

- 不做聚合分析图表（网页 Kibana 强项）
- 不做写操作
- 不做后台常驻服务

## 反目标

- 真实凭据进 git
- 日志内容写进仓库

## 方案取舍

- 方案 A（本地存密码自动登录）：**选定**。今天就能用，不需要运维配合。
- 方案 B（ES API Key，30 天过期 token）：留接口位。将来运维批了 Key，配置加 `authType: "apiKey"` 字段即可切换，不改代码结构。
- 方案 C（手动粘浏览器 cookie）：不做。cookie 过期时间由服务端决定，维护体验差。

## 目录结构

```
vfund/docker/kibana/
├── kibana.py               # 主脚本：交互菜单 + 命令行查询，纯标准库
├── install-kibana.sh       # 安装到 ~/bin（参照 install-ktool.sh）
├── config.example.json     # 配置模板（无真实凭据，入库）
├── config.json             # 真实配置含密码（.gitignore，不入库，权限 600）
├── .gitignore
├── README.md               # 使用说明
└── docs/
    ├── 2026-12-07-kibana-cli-design.md   # 本文档
    └── plans/2026-12-07-kibana-cli.md    # 实施计划
```

## 配置文件

```json
{
  "dev":  { "kibana": "https://zh-kibana.dev.bitv-ex.com",
            "dataViewId": "51c9e296-d3fc-486d-8dcb-76604202b8c2" },
  "prod": { "kibana": "", "dataViewId": "" }
}
```

用户名密码由用户首次运行 `kibana.py --init` 时交互输入（凭据不经聊天），与地址合并写入 config.json。

## 技术要点

- 登录：`POST /internal/security/login`，头 `kbn-xsrf: true`，体 `{username, password}`，成功后 Set-Cookie 拿 `sid`
- cookie 缓存：`~/.cache/kibana-cli/<env>.cookie`
- 搜索：`POST /internal/search` 系列（具体路径与请求体以浏览器 F12 抓包为基准校准），参数：dataViewId、KQL query、时间范围、limit、排序 @timestamp desc
- prod 接入：登录后 `GET /api/data_views` 列出数据视图，选中写回配置
- 语言与依赖：Python3 纯标准库（urllib + json + argparse），与 ktool.py 同风格，零第三方依赖

## 功能面

1. 鉴权（上述方案 A）
2. 交互菜单（无参数）：选环境 → 输 KQL → 选时间窗 → 结果列表（时间/服务/级别/消息列，命中高亮 ANSI）→ 单条详情
3. 命令行（带参数）：`kibana.py dev "error AND pod名" --last 30m --limit 100`
4. prod 引导：自动列数据视图选择

## 约束

- 位置：`~/IdeaProjects/vfund/docker/kibana/`（vfund/docker 独立 git 仓库）
- 遵循仓库惯例：docs/ 设计文档、install-*.sh 安装脚本、含凭据文件不入库（.gitignore 注明「含线上凭据禁止外传」）
- config.json 权限 600

## 风险与对策

- `/internal/search` 请求体随 Kibana 版本可能不同 → 开发第一步抓真实请求做基准，payload 结构集中为常量便于日后调整
- prod 地址未知 → 配置留位，不影响 dev 先跑
- cookie 有效期未知 → 401 即自动重登，不依赖有效期限

## 验收标准

- `kibana.py` 无参数进菜单，能查出 dev 最近日志
- cookie 过期自动重登，使用无感
- 补上 prod 地址与账号后同样可用
- config.json 不入 git（git ls-files 验证）
