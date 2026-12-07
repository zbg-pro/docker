# certs-sync 开机不自启问题处理报告

日期：2026-12-04
处理人：张玲
项目：autostart-manager

## 问题现象

预置任务「证书同步 /tmp/certs」注册后开机不会自动执行，每次重启后 /tmp/certs 为空，需要手动在界面点「立即运行」才能同步成功。同批注册的 consul 任务开机自启一直正常。

## 根因

certs-sync 的命令是 `/usr/bin/rsync -av --delete ~/Documents/certs/ /tmp/certs/`，直接由 launchd 在登录瞬间拉起。`~/Documents` 是 macOS TCC 隐私保护目录（受"文件与文件夹"授权管控），登录早期这种无界面后台进程访问被拒绝，同步 0 个文件，任务以退出码 23 结束且不重试（KeepAlive=false）。重启后 /tmp 被 macOS 清空，因此每次重启后证书丢失。

证据（~/Library/Logs/autostart-manager/certs-sync.log）：

```
rsync(97771): error: open /Users/zhangling/Documents/certs/: Operation not permitted
rsync(97771): error: froot_open
Transfer starting: 0 files
total size is 0  speedup is 0.00
rsync(97771): warning: child 97773 exited with status 23
```

consul 正常的原因：它执行 `bash ~/consul/start.sh`，只访问 ~/consul（非 TCC 保护目录），不受隐私机制影响。

工具注册机制本身无问题：plist 在 ~/Library/LaunchAgents/ 下、RunAtLoad=true、launchd 正常加载，手动 kickstart 始终成功，失败只发生在登录瞬间自动运行时。

## 修复内容

把源目录迁出 TCC 保护范围：

1. 数据迁移：`~/Documents/certs` → `~/backup/certs`（mv，数据完整）。
2. 旧位置留软链接 `~/Documents/certs -> ~/backup/certs`，保持原有放文件习惯。
3. `lib/config.js` defaultTasks() 中 certs-sync 源路径改为 `~/backup/certs`（影响新环境首次生成默认配置）。
4. 运行时配置 `~/Library/Application Support/autostart-manager/config.json` 中 certs-sync 的 command 同步更新。
5. 调用工具自身 toggle 逻辑重新注册（重写 plist + bootout + bootstrap）。

## 验证结果

- bootstrap 触发的 RunAtLoad 立即运行成功：`Transfer starting: 42 files`，last exit code = 0。
- /tmp/certs 有 31 个文件。
- plist 源路径已是 /Users/zhangling/backup/certs/。
- npm test：27 个用例全部通过。

## 遗留说明

- 下次重启后确认 /tmp/certs 自动有证书即可完全闭环（本机当前未重启，无法现场验证登录瞬间场景；新路径无 TCC 介入，机制上不再依赖授权时序）。
- 若以后需要访问 Documents/Desktop/Downloads 做开机自启任务，统一走 home 根目录或已授权应用代理，不要让 launchd 直接碰保护目录。
