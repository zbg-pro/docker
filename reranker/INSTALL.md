# bge-reranker-v2-m3 安装步骤

本机实测环境：macOS arm64（Apple Silicon）、Docker Desktop 29.2.1、Docker Compose v5.0.2。
模型 `BAAI/bge-reranker-v2-m3`，CPU 推理，HTTP 端口 `7997`。

> 目录说明：服务目录是 `docker/reranker/`（本文件所在目录），文中 `bge-reranker` 是容器名。

## 0. 前置检查

```bash
uname -m                 # 应为 arm64（Intel 机器同样适用，镜像自动匹配平台）
docker version --format '{{.Server.Version}}'
docker compose version
lsof -i :7997            # 无输出表示端口空闲
df -h /                  # 预留 ≥ 8G：镜像约 3.4G + 模型 2.1G
```

## 1. 进入目录

```bash
cd ~/IdeaProjects/vfund/docker/reranker
```

## 2. 构建镜像

```bash
docker compose build --progress=plain
```

首次构建约 3~8 分钟，主要耗时在 pip 下载 `torch==2.7.1`（arm64 CPU 轮子约 90MB）。
成品：`reranker-reranker:latest`，约 3.4G。

## 3. 启动

```bash
docker compose up -d
docker ps --format '{{.Names}}\t{{.Status}}' | grep bge-reranker
```

首次启动会下载模型（约 2.1G）到 `./models`，受网络影响通常 3~10 分钟，期间 `/health` 返回 `loading`：

```bash
docker logs -f bge-reranker
```

看到 `[reranker] BAAI/bge-reranker-v2-m3 loaded in xx.xs` 即加载完成。

## 4. 验证

```bash
curl -s http://localhost:7997/health
# {"status":"ok","model":"BAAI/bge-reranker-v2-m3"}
```

```bash
curl -s http://localhost:7997/rerank \
  -H 'Content-Type: application/json' \
  -d '{"query":"紫微斗数如何排盘","documents":["六爻起卦需要三枚铜钱摇六次。","紫微斗数以出生年月日时定命宫，再排十二宫。","八字按四柱干支推算五行旺衰。"],"top_n":2}'
```

本机实测输出（3 条文档，预热后单次 0.7~0.8s）：

```json
{"model":"BAAI/bge-reranker-v2-m3","results":[
 {"index":1,"score":0.988,"document":"紫微斗数以出生年月日时定命宫，再排十二宫。"},
 {"index":0,"score":0.012,"document":"六爻起卦需要三枚铜钱摇六次。"}]}
```

## 5. 常用运维命令

```bash
docker compose restart          # 重启
docker compose logs -f --tail=50
docker compose down             # 停止并删除容器（models 目录保留）
docker compose up -d --build    # 改代码后重建
```

## 6. 换机器 / 离线部署

模型已缓存在 `./models`，体积 2.1G，可直接拷贝：

```bash
# 源机器：打包镜像与模型
docker save reranker-reranker:latest -o reranker-image.tar
tar -czf reranker-models.tgz reranker/models

# 目标机器：解压后加载
docker load -i reranker-image.tar
tar -xzf reranker-models.tgz -C <docker/reranker 目录>
cd docker/reranker && docker compose up -d
```

离线机器上建议把 compose 中的 `HF_ENDPOINT`、`HTTPS_PROXY`、`HTTP_PROXY` 三个环境变量删掉，并加 `TRANSFORMERS_OFFLINE=1`，避免启动时联网校验。

## 7. 接入 Open WebUI（本机 3080）

管理面板 → 设置 → 文档 → 重排模型：

- 地址填 `http://host.docker.internal:7997/rerank`（Open WebUI 也跑在容器里，不能用 localhost）
- 宿主机 curl 调试用 `http://localhost:7997/rerank`

## 8. 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 构建卡在 `Downloading torch-...aarch64.whl` 很久 | 默认装最新 torch，会连带 `nvidia_cudnn` 等 595MB×N 的 CUDA 依赖 | Dockerfile 里已固定 `torch==2.7.1`，勿改回 `pip install torch` |
| `failed to fetch anonymous token` / 拉基础镜像 connection reset | Docker Hub 网络抖动 | 重试 `docker pull python:3.11-slim`，成功后再 build |
| 模型下载极慢或 403 | 直连 HuggingFace 不稳定 | compose 已用 `hf-mirror.com` + `host.docker.internal:7890` 走本机 Clash；代理端口不同就改这两个变量 |
| 日志反复重启、`Connection refused 7890` | Clash 未启动或未开「允许局域网连接」 | 启动 ClashX，或临时删掉 compose 里的代理变量 |
| `/health` 一直 `loading` | 模型下载未完成 | `du -sh models` 看是否到 2.1G，`docker logs` 看进度 |
| 首次请求 3~5 秒 | 首次前向预热 | 正常，第二次起 0.7s 左右 |
| 内存吃紧 | 512 长度 × 大 batch | 调小 `MAX_LENGTH`（如 256）或 `BATCH_SIZE`（如 4） |

## 9. 卸载

```bash
cd ~/IdeaProjects/vfund/docker/reranker
docker compose down
docker rmi reranker-reranker:latest
rm -rf models        # 2.1G，确认不再需要再删
```
