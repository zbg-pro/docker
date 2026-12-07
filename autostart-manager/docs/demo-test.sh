#!/bin/bash
# 自测脚本：在「开机自启动管家」里添加本脚本后——
# 1) 点「立即运行」：下面日志文件应立即新增一行
# 2) 开启启用开关并重启电脑：重启后日志应有新的时间戳行
# 注意：UI 日志显示的是本脚本的屏幕输出（stdout/stderr），故用 tee 双写：
# 同时写屏幕（进 UI 日志）和 ~/autostart-demo.log
echo "[$(date '+%Y-%m-%d %H:%M:%S')] demo 运行 ok pid=$$" | tee -a "$HOME/autostart-demo.log"
