# 开机自启动管家 使用说明

管理 macOS launchd 开机自启动任务的桌面工具（Electron）。添加 shell 脚本即注册为 launchd 任务，开机自动运行；内置 consul 与证书同步两个预置任务。

## 添加自己的脚本（两步）

1. 点「添加脚本」，在文件选择框中选中你的 `.sh` / `.command` 脚本（取消选择则无操作）。
2. 任务立即生效：plist 写入 `~/Library/LaunchAgents/com.vfund.autostart.<脚本名>.plist` 并注册到 launchd，默认启用、开机运行一次。

脚本名取自文件名（去掉扩展名），仅支持字母、数字、`_`、`-`；与现有任务重名会报错。

## 任务卡片的四个动作

| 动作 | 行为 |
|------|------|
| 立即运行 | `launchctl kickstart` 立刻执行一次（任务被禁用时提示先启用） |
| 启用/启用开关 | 开：写 plist 并注册到 launchd；关：从 launchd 卸载（开机不再运行） |
| 查看日志 | 显示该任务日志文件尾部 50 行 |
| 删除 | 仅用户脚本可删（同时卸载并删除 plist）；内置任务不可删除 |

## 内置任务（可禁用/不可删除）

- **Consul 服务注册中心**：执行 `~/consul/start.sh`（工作目录 `~/consul`），日志在 `~/Library/Logs/autostart-manager/consul.log`。
- **证书同步 /tmp/certs**：`rsync -a --delete ~/Documents/certs/ /tmp/certs/`，把证书目录镜像到 `/tmp/certs`（重启后 /tmp 清空，故每次开机同步）。

## 验证：docs/demo-test.sh

1. 在应用里「添加脚本」选中 `docs/demo-test.sh`。
2. 点「立即运行」→ `~/autostart-demo.log` 应立即新增一行。
3. 保持启用并重启电脑 → 重启后该日志应再有新的时间戳行，即开机自启生效。

## 日志说明

- UI 里的「查看日志」显示的是脚本的标准输出/标准错误（launchd 捕获写入日志文件）。
- 如果脚本自己把输出重定向进自己的文件（如 `>> ~/xxx.log`），UI 日志会是空的，请到对应文件查看。
- `docs/demo-test.sh` 已用 `tee` 双写：屏幕输出（进 UI 日志）和 `~/autostart-demo.log` 两者兼看。

## 打包

```bash
npm run dist
```

产物在 `dist/` 目录（dmg 与 zip）。开发调试直接 `npm start`。

## 本工具不需常驻

本工具只负责注册/管理 launchd 任务；改完配置即可退出，开机运行的是 launchd 拉起的任务本身，与管家进程无关。
