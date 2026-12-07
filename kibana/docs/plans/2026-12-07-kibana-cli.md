# kibana-cli 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 纯标准库 Python CLI 工具，本地命令行查询 Kibana 日志（dev 已知可用，prod 留配置位），方案 A 鉴权：本地 config.json 存账号密码，自动登录换 sid cookie 并缓存，401 自动重登。

**Architecture:** 单文件 `kibana.py`（参照 ktool.py 风格：ANSI 颜色类 C、ask 辅助、交互菜单 + argparse 双形态）。配置层 → HTTP 层（登录/搜索）→ 解析层 → 输出层 → CLI 入口，各层函数化便于 unittest 导入测试。

**Tech Stack:** Python3 纯标准库（urllib.request、http.server 用于 mock、json、argparse、unittest、time、json）。零第三方依赖。

**Spec:** `docs/2026-12-07-kibana-cli-design.md`

## Global Constraints

- Python3 纯标准库，禁止引入任何第三方包
- `config.json` 不入 git（`.gitignore` 注明含密码禁止外传），文件权限 600
- 纯只读：仅 GET/POST 查询类请求，不封装任何写操作
- commit 风格：`<type>: 中文描述`（参照仓库 `chore: 初始化 vfund/docker 运维工具集`）
- 代码风格对齐 ktool.py：中文注释、C 颜色类、`ask()` 输入辅助
- 时间窗 `--last` 语法：`15m`/`2h`/`7d`，默认 `15m`

## Review Focus

1. Kibana 版本差异导致 `/internal/search` payload 不匹配 → 期望：报错文案提示「用浏览器 F12 抓包核对 kibana.py 顶部 SEARCH 常量」，不裸 traceback。测试：Task 3 断言 payload 常量结构。
2. `config.json` 缺失或缺字段 → 期望：提示运行 `kibana.py --init` 引导，不崩溃。测试：Task 1。
3. cookie 失效返回 401 → 期望：自动重登一次后重试；重登后仍 401 则报凭据错误，绝不循环。测试：Task 2。
4. 密码含特殊字符（引号、反斜杠、中文）→ 期望：json 序列化无损往返，config.json 权限 600。测试：Task 1。
5. 网络不可达（未连 VPN/跳板）→ 期望：3 秒连接超时 + 明确文案「检查网络/VPN」，不挂死。测试：Task 2。

---

### Task 1: 项目骨架与配置管理

**Files:**
- Create: `kibana/.gitignore`
- Create: `kibana/config.example.json`
- Create: `kibana/kibana.py`（仅配置层 + `if __name__ == "__main__"` 占位）
- Create: `kibana/tests/test_config.py`

**Interfaces:**
- Produces: `load_config(path: str) -> dict`；`require_env(cfg: dict, env: str) -> dict`（缺环境或缺字段抛 `SystemExit`，文案提示 `--init`）；`save_config(path: str, cfg: dict) -> None`（json.dump 后 `os.chmod(path, 0o600)`）；常量 `DEFAULT_CONFIG: dict`（dev 地址与 dataViewId 已填，prod 留空串）

- [ ] **Step 1: 写失败测试** `tests/test_config.py`：`test_save_load_roundtrip`（含密码特殊字符 `"p@ss'wo\\rd\"中文"` 的 cfg 保存后 load 相等）；`test_file_mode_600`（保存后 `stat` 权限为 0o600）；`test_require_env_missing`（prod 空配置时 `require_env(cfg, "prod")` 抛 SystemExit 且文案含 `--init`）；`test_example_json_valid`（读仓库内 `config.example.json` 能被 load 且键结构与 DEFAULT_CONFIG 一致）

- [ ] **Step 2: 运行确认失败** `python3 -m unittest tests.test_config -v` → FAIL（模块不存在）

- [ ] **Step 3: 实现** kibana.py 配置层四个函数与 DEFAULT_CONFIG 常量（dev 值：`https://zh-kibana.dev.bitv-ex.com`、`51c9e296-d3fc-486d-8dcb-76604202b8c2`）；`.gitignore` 写入 `config.json` 与注释「含密码，禁止外传」；`config.example.json` 为 DEFAULT_CONFIG 落盘的副本

- [ ] **Step 4: 运行确认通过** 同 Step 2 命令 → 全 PASS

- [ ] **Step 5: 提交** `git add kibana/.gitignore kibana/config.example.json kibana/kibana.py kibana/tests/ && git commit -m "feat: kibana-cli 配置管理与 init 引导"`

### Task 2: HTTP 层——登录、cookie 缓存、401 自动重登

**Files:**
- Modify: `kibana/kibana.py`（新增 HTTP 层）
- Create: `kibana/tests/test_auth.py`（`http.server.HTTPServer` 起本地 mock Kibana，线程后台运行）

**Interfaces:**
- Consumes: Task 1 `load_config` / `require_env`
- Produces: `kbn_request(base: str, path: str, cookie: str | None, body: dict | None, timeout: int = 10) -> tuple[int, dict, str | None]`（返回 (状态码, JSON体或{}, 本次响应 Set-Cookie)）；`login(base: str, username: str, password: str) -> str`（POST `/internal/security/login`，头 `kbn-xsrf: true`，从 Set-Cookie 提取 `sid=...`）；`cookie_path(env: str) -> str`（`~/.cache/kibana-cli/<env>.cookie`）；`ensure_cookie(env: str, cfg: dict) -> str`（缓存存在先试 `/api/features`，401/缓存缺失则登录并写缓存）；`request_with_relogin(fn, env, cfg) -> tuple[int, dict]`（fn 调用返回 401 时重登一次并重试，再 401 则 SystemExit「凭据无效」）
- mock 细节：mock server 校验 `kbn-xsrf` 头与 `{username, password}` 体，正确则返回 200 + `Set-Cookie: sid=mock_sid; Path=/`，错误返回 401；`/api/features` 按 cookie 值判定 200/401

- [ ] **Step 1: 写失败测试** `tests/test_auth.py` 四个用例：`test_login_ok`（mock 校验请求体与 xsrf 头，返回 sid）；`test_login_bad_password`（401 → SystemExit）；`test_ensure_cookie_cache_roundtrip`（首次登录写缓存文件，二次调用不再触发登录——mock 计数器断言登录端点仅被调一次）；`test_relogin_once_on_401`（fn 恒返回 401 时 `request_with_relogin` 抛 SystemExit 且 mock 登录计数恰好 +1，证明只重登一次）；`test_connection_timeout`（mock server 指向不监听端口 → SystemExit 文案含「网络/VPN」）

- [ ] **Step 2: 运行确认失败** `python3 -m unittest tests.test_auth -v` → FAIL

- [ ] **Step 3: 实现** 五个函数；连接超时用 `urllib.request.urlopen(req, timeout=3)`，`URLError` 捕获转 SystemExit 文案「无法连接 {host}，检查网络/VPN」

- [ ] **Step 4: 运行确认通过** 同 Step 2 → 全 PASS

- [ ] **Step 5: 提交** `git commit -am "feat: Kibana 登录与 cookie 缓存，401 自动重登一次"`

### Task 3: 搜索层——payload 组装、结果解析、数据视图列表

**Files:**
- Modify: `kibana/kibana.py`（新增搜索层；文件顶部集中 SEARCH 常量）
- Create: `kibana/tests/test_search.py`

**Interfaces:**
- Consumes: Task 2 `request_with_relogin`
- Produces: `parse_last(s: str) -> int`（`15m/2h/7d` → 毫秒数，非法格式 SystemExit）；`build_search_body(query: str, from_ms: int, to_ms: int, limit: int) -> dict`（Kibana 8.x `/internal/search` 结构：`{"params": {"index": dataViewId, "body": {"size": limit, "query": {"language": "kuery", "query": query}, "sort": [{"@timestamp": {"order": "desc"}}]}}}`——结构集中一处，注释注明「版本不符时按 F12 抓包调整」）；`parse_hits(data: dict) -> list[dict]`（每条取 `@timestamp`、`log.level`、`kubernetes.pod.name`、`message`（无则回退 `json.message`），容忍字段缺失返回空串）；`list_data_views(base, cookie) -> list[tuple[str, str]]`（GET `/api/data_views` 返回 (id, title) 列表，prod 引导用）
- 风险注记：payload 实际字段以浏览器 F12 抓真实请求为准，Task 6 冒烟时校准；mock 测试只断言本层结构契约

- [ ] **Step 1: 写失败测试** `tests/test_search.py`：`test_parse_last`（`"15m"=900000`、`"2h"`、`"7d"`、`"15x"` 抛 SystemExit、空串回退 15m）；`test_build_search_body`（断言 query.language=="kuery"、size==limit、sort 字段）；`test_parse_hits`（构造含完整字段与字段缺失两种 hit，断言抽取结果与空串回退）；`test_list_data_views`（mock GET 返回 `{"dataView": [...]}` 结构 → (id,title) 列表）

- [ ] **Step 2: 运行确认失败** `python3 -m unittest tests.test_search -v` → FAIL

- [ ] **Step 3: 实现** 四个函数与顶部 SEARCH 常量块

- [ ] **Step 4: 运行确认通过** 同 Step 2 → 全 PASS

- [ ] **Step 5: 提交** `git commit -am "feat: 搜索 payload 组装与结果解析、数据视图列表"`

### Task 4: 输出层——表格、JSONL、关键字高亮

**Files:**
- Modify: `kibana/kibana.py`（新增输出层）
- Create: `kibana/tests/test_format.py`

**Interfaces:**
- Consumes: Task 3 `parse_hits` 产出的 row 结构（键：ts/service/level/message）
- Produces: `fmt_rows(rows: list[dict], highlight: str = "", max_msg: int = 120) -> str`（四列对齐：时间/服务/级别/消息截断，highlight 命中处包 `C.RED`）；`fmt_jsonl(rows) -> str`（每行一个 JSON 对象）；颜色类 `C`（对齐 ktool.py：RESET/BOLD/DIM/RED/GREEN/YELLOW/CYAN）

- [ ] **Step 1: 写失败测试** `tests/test_format.py`：`test_fmt_rows_alignment`（两行数据列首字符对齐）；`test_highlight_ansi`（传入 highlight 时消息列含 `\033[31;1m`）；`test_jsonl_escape`（消息含引号与换行时 json.dumps 无损）；`test_empty_rows`（空列表输出提示「无匹配日志」而非空串）

- [ ] **Step 2: 运行确认失败** `python3 -m unittest tests.test_format -v` → FAIL

- [ ] **Step 3: 实现** `C` 类与两个格式化函数

- [ ] **Step 4: 运行确认通过** 同 Step 2 → 全 PASS

- [ ] **Step 5: 提交** `git commit -am "feat: 日志表格/JSONL 输出与关键字高亮"`

### Task 5: CLI 入口——argparse 与交互菜单

**Files:**
- Modify: `kibana/kibana.py`（新增 CLI 层，替换 `__main__` 占位）
- Create: `kibana/tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1–4 全部函数
- Produces: `parse_args(argv: list[str]) -> argparse.Namespace`（位置参数 `env` 可选、`query` 可选；`--last` 默认 `"15m"`、`--limit` 默认 200、`--json` 开关、`--init` 开关）；`run_query(args) -> int`（编排：load_config → require_env → ensure_cookie → request_with_relogin(build_search_body) → parse_hits → fmt）；`menu_loop()`（无参数入口：选环境 → 输 KQL（可空）→ 选时间窗（预设 15m/1h/4h/24h/7d）→ 展示 → 回车刷新/q 退出；所选环境 `kibana` 或 `dataViewId` 为空时调 `list_data_views` 列表供选择，选中写回 config.json（复用 save_config，权限保持 600），复用 ktool.py 的 `ask()` 风格）；`main(argv)`（有 `--init` 走 cmd_init，否则 args 齐走 run_query，否则 menu_loop）

- [ ] **Step 1: 写失败测试** `tests/test_cli.py`：`test_parse_args_defaults`（无参数时 env=None、last="15m"、limit=200）；`test_parse_args_full`（`["dev", "error", "--last", "2h", "--limit", "50", "--json"]` 全字段）；`test_parse_args_last_invalid`（`--last 15x` SystemExit）

- [ ] **Step 2: 运行确认失败** `python3 -m unittest tests.test_cli -v` → FAIL

- [ ] **Step 3: 实现** parse_args / run_query / menu_loop / main；menu_loop 标注「手动验收」注释（菜单交互不自动化）

- [ ] **Step 4: 运行确认通过** 全部 5 个测试模块一起跑：`python3 -m unittest discover -s tests -v` → 全 PASS

- [ ] **Step 5: 提交** `git commit -am "feat: CLI 双形态入口（命令行查询 + 交互菜单）"`

### Task 6: 安装脚本、README 与真实环境冒烟验收

**Files:**
- Create: `kibana/install-kibana.sh`（参照 install-ktool.sh：python3 依赖检查 → cp 到 `~/bin` → alias `kb="python3 $HOME/bin/kibana.py"` 幂等写入 RC）
- Create: `kibana/README.md`（用法、配置说明、F12 抓包校准指引、故障排查）

**Interfaces:**
- Consumes: Task 1–5 全部交付物

- [ ] **Step 1: 写 install-kibana.sh**（对齐 install-ktool.sh 结构，依赖仅 python3；alias 行 `alias kb="python3 $HOME/bin/kibana.py"`；幂等判断 grep `kibana.py`）

- [ ] **Step 2: 冒烟前校准**：请用户在浏览器 Discover 页 F12 → Network 里搜一次日志，把 `/internal/search` 请求体贴出来（或授权我从会话环境试连真实接口自校准）；对照 `build_search_body` 常量，不符则调整并跑 `tests.test_search` 确认 PASS 后提交 `fix: 搜索 payload 按真实抓包校准`

- [ ] **Step 3: 真实冒烟**：`bash install-kibana.sh` → 新窗口 `kb --init`（用户在终端交互输入 dev 账号密码，凭据不经聊天）→ `kb dev "" --last 15m` 应列出最近日志 → `kb dev "error" --last 1h --limit 20` 带过滤可用 → `kb` 无参数进菜单

- [ ] **Step 4: 凭据安全验证**：`git -C ~/IdeaProjects/vfund/docker ls-files | grep -c kibana/config.json` 输出 `0`；`ls -l config.json` 权限 `-rw-------`

- [ ] **Step 5: 写 README**（含：安装、init、两种用法示例、prod 接入步骤——填地址 + 菜单里选数据视图、cookie 缓存位置、F12 校准指引）

- [ ] **Step 6: 提交** `git add kibana/install-kibana.sh kibana/README.md && git commit -m "docs: kibana-cli 安装脚本与使用说明"`
