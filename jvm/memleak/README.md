# memleak —— JVM 内存泄漏自动采集 + 判定工具

把《JVM内存泄漏手动排查手册》的「三步闭环」从人工盯屏，变成「挂机采集 + 确定性判定 + 交给 AI 归因」。

- **高效自动出结果**：给一个 `pid`，挂机采集半天~一天，自动产出 `report.md`（趋势结论 + 嫌疑类 TopN + 真假判定 + AI prompt）。
- **你能自己分析、知道原理**：每步的中间产物都落盘，每句结论都带「判据 + 为什么这么判」，不黑盒。

## 分工（为什么是「工具 + AI」）

| 结论层级 | 谁做 | 手段 |
|---|---|---|
| ① 有没有泄漏（老年代/元空间上涨） | 工具 | jstat 趋势判定 |
| ② 哪个业务类的对象在膨胀 | 工具 | class_histogram 多快照 diff 排行 |
| ③ 真泄漏还是假泄漏 | 工具 | Full GC 前后对比 |
| ④ 谁牵着它不放（关联对象/持有者） | **AI 读源码** | 引用关系推断 / dump + dominator |
| ⑤ 代码位置 + 修复建议 | **AI** | 源码定位 |

工具补 AI 的短板（AI 不能挂一天一直在盯），AI 补工具的短板（「这个增长是不是设计如此」需要业务语义）。

## 环境要求

- 控制端有 `python3`（纯标准库，无第三方依赖）。
- 目标 JVM 是 JDK（含 `jstat` / `jcmd`），且能被控制端执行到：
  - `local`：控制端本机就有这个 JVM 进程；
  - `k8s`：`kubectl exec` 能进 pod，且 **pod 镜像内带 JDK 工具**（slim/JRE 镜像没有 `jcmd`，会自检失败）。

## 快速开始

```bash
cd jvm/memleak

# 本机直连，采集 1 小时
python3 memleak.py watch --pid 12345 --duration 1h --service custody

# k8s：进 pod 内执行
python3 memleak.py watch --pid 1 --provider k8s --pod custody-xxx --ns kr-local \
    --duration 1h --service custody

# 90 秒快速试跑看效果
python3 memleak.py watch --pid 12345 --duration 90s --histo-interval 20s --skip-gc
```

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--pid` | 与 --auto-pid 二选一 | 目标 JVM 进程 ID（固定值） |
| `--auto-pid` | 关 | 配合 `--pod-selector`：每次采集前用 `jps` 动态探测 java PID（发版后 pid 变也不怕） |
| `--service` | 空 | 服务名，写进报告抬头 |
| `--duration` | `1h` | 采集时长（`30s` / `10m` / `24h` / `2d`） |
| `--stat-interval` | `1.0` | jstat 采样间隔（秒） |
| `--histo-interval` | `15m` | 对象快照间隔（live 模式默认 15m，让采样触发的 Full GC 无感） |
| `--histo-all` | 关 | 采样用 `-all`（不触发 Full GC，适合高频；默认 live，判泄漏更准） |
| `--business-pkg` | `com.vfund` | 业务包前缀，可多次 `--business-pkg` |
| `--topn` | `20` | 嫌疑类 TOP N |
| `--out` | 自动 | 输出目录（默认 `reports/<时间戳>`） |
| `--project` | `.` | 源码仓库路径（写进报告供 AI 用） |
| `--provider` | `local` | `local` / `k8s` |
| `--pod` | 空 | k8s 固定 pod 名（发版后 pod 名变，需重跑） |
| `--pod-selector` | 空 | k8s pod label 选择器（如 `app=vgateway`，**发版自动跟随，推荐**） |
| `--ns` | `kr-local` | k8s 命名空间 |
| `--skip-gc` | 关 | 跳过结束时强制 Full GC 验证 |

## 输出物（都能自己看）

```
reports/<时间戳>/
├── report.md         # 结论 + 判据 + 原理 + AI prompt（先看这个）
├── jstat.csv         # 原始 GC 曲线（所有趋势判据的出处）
├── histo/xxx.tsv     # 每张对象构成快照，可任意两两对比
├── after_gc.tsv      # Full GC 后快照（真假验证用）
├── suspects.json     # 嫌疑类机读结论
└── verdict.json      # 真假判定机读结论
```

## 判定原理（对应每个判据背后的「为什么」）

### 1. 老年代台阶信号（最可靠）

每次 Full GC 后 O%（老年代使用率）都会瞬间下降。若**每次 GC 后的谷底逐阶抬高**且累计 ≥15pp，说明每一轮都有一批对象收不掉——这就是真泄漏的特征：强引用牵着对象，GC 无能为力。

### 2. 线性漂移信号（辅助）

找一段没有 Full GC 打断的连续采样，若 O% 在其中稳定线性上升（R²≥0.9），说明对象持续涌入老年代。单独出现只给「关注」，避免把正常业务增长误判成泄漏。

### 3. 元空间信号

M% 只涨不落 → 动态生成类持续加载却不卸载（动态代理 / cglib / groovy 生成的类）→ 类加载泄漏。

### 4. 嫌疑类排行

对每张 `class_histogram` 快照做 diff，按「字节增量 × 一路上涨占比」排序。只看业务包、只保留实例数在涨的类；JDK 基础类型（`[C`、`java.lang.String` 等）默认排除。

### 5. 真假验证

强制 Full GC 后，嫌疑类实例数：
- 回落到初值附近 → 可回收（假泄漏 / 缓存 / 软引用）；
- 仍保持高位 → 真泄漏（强引用一直牵着）。

## 和 AI 配合（傻瓜式）

1. 工具挂一天：`python3 memleak.py watch --pid 12345 --duration 24h --service custody --project ~/IdeaProjects/vfund`
2. 到点看 `reports/<ts>/report.md`，把「四、交给 AI 归因」里那段 prompt 整段复制丢给 AI。
3. AI 读源码定位持有者、代码位置、修复建议。

## k8s 发版自动跟随（长期挂机推荐）

如果目标服务会频繁发版（pod 重建、pod 名和 java PID 都变），用 `--pod-selector` + `--auto-pid`，采集会自动跟随：

```bash
python3 memleak.py watch --provider k8s --pod-selector app=vgateway --auto-pid \
    --ns kr-local --business-pkg org.api --duration 12h --histo-interval 15m --service vgateway
```

机制：
- 每次执行 `kubectl exec` 前，按 label（`app=vgateway`）**动态解析当前 Running 的 pod**；
- 每次抓快照前，用 `jps -l` **动态探测 java PID**；
- jstat 曲线线程在 pod 切换导致中断时，等 5 秒用新 pod + 新 pid **自动重连**；
- 快照采样失败自动重试（最多 1 分钟），容忍发版切换窗口。

所以发版期间采集只会断几秒~几十秒，之后自动接上，**不用重跑**。

## live vs -all（什么时候用哪个）

- **live（默认，`GC.class_histogram`）**：先 Full GC 再统计存活对象。**判泄漏的正解**（泄漏对象是被强引用牵着的 live）。代价是每次采样触发一次 Full GC，所以 `--histo-interval` 要设长（默认 15m）。
- **-all（`--histo-all`）**：统计堆内全部对象（含未回收 dead），**不触发 Full GC**，不污染 GC 曲线。适合高频采样/演示，但实例数含 dead、随 GC 频率波动，**不能直接判泄漏**。

一句话：**正式长采集用 live + 15m 间隔；跑短演示/高频看趋势用 `--histo-all`。**

## 已知局限

- series 只到「嫌疑类」，到不了「持有者引用链」——那一步要么 AI 读源码推，要么确认疑似后再 `jcmd <pid> GC.heap_dump` 一次交给 MAT（对应《设计方案》第 8 节渐进策略）。
- `GC.class_histogram` / `GC.run` 在大堆上会触发安全点停顿，**生产高峰慎用**；测试环境可随意。
- 本工具全程只读观测，不 kill / 不改 JVM 参数。
