# docker

vfund 本地运维环境编排与排障工具集。

## 目录

| 路径 | 说明 |
| --- | --- |
| `jvm/` | JVM 内存泄漏排查手册、自动化采集工具（`memleak/` 支持 k8s 与本地进程采集，`analyzer.py` 生成报告，`mcp_server.py` 供 AI 调用） |
| `autostart-manager/` | 基于 Electron 的「开机自启动管家」桌面工具（macOS） |
| `reranker/` | BAAI/bge-reranker-v2-m3 重排服务（CPU 推理，`POST /rerank`，端口 7997） |
| `redis/` | Redis 单机容器编排脚本（`docker-compose.yml` + `install/start/stop/restart/status/remove`）及 `web-client` 运维前端 |
| `dubbo-admin.sh` | 启停 dubbo-admin 容器（镜像自 `dubbo-admin/` 目录构建，该目录不随仓库分发） |
| `install-ktool.sh` | 安装 `kubectl` 快捷封装脚本 |
| `ktool.py` | kubectl 增强工具：pod/日志/配置检索、Secret 解码、Apollo 配置查询等 |
| `update-kubeconfig.sh` | 按环境下载并合并 kubeconfig（单集群单条记录，避免 UAT/DEV 串号） |

## 说明

- 仓库只保留源码与脚本。`node_modules`、`dist`、`mysql/`（真实库文件）、`jvm/memleak/reports`（采集产物）、`jvm/memleak/backup`（含线上凭据的 deployment 备份）均不入库。
- 各子目录的运行方式见其自身 `README.md` / `docs/`。
