# bge-reranker-v2-m3 本地服务

把 BAAI/bge-reranker-v2-m3 包装成一个 HTTP 重排服务，给 RAG 检索结果做相关性排序。CPU 推理，不依赖 GPU。

## 启动

```bash
cd docker/reranker
docker compose up -d --build
```

首次启动会下载模型（约 2.2G）到 `./models`，之后离线可用。模型加载完成约需 1~2 分钟。

## 验证

```bash
curl -s http://localhost:7997/health
```

```bash
curl -s http://localhost:7997/rerank \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "紫微斗数如何排盘",
    "documents": [
      "六爻起卦需要三枚铜钱摇六次。",
      "紫微斗数以出生年月日时定命宫，再排十二宫。",
      "八字按四柱干支推算五行旺衰。"
    ],
    "top_n": 2
  }'
```

返回按分数降序的结果：

```json
{"model":"BAAI/bge-reranker-v2-m3",
 "results":[{"index":1,"score":0.98,"document":"..."},
            {"index":2,"score":0.31,"document":"..."}]}
```

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查，`status=ok` 表示模型已加载 |
| POST | `/rerank` | body: `query`、`documents`（字符串数组）、可选 `top_n` |

## 说明

- 端口 `7997`，容器名 `bge-reranker`，`restart: unless-stopped`。
- 首次下载模型走镜像站 `hf-mirror.com`，并通过 `host.docker.internal:7890` 走本机 Clash；模型已缓存后可删除这两个代理环境变量。
- 想要更快的检索/重排组合，可把 `MAX_LENGTH` 调小（默认 512），长文档先切块再重排。
- 接 Open WebUI：管理面板 → 文档 → 重排模型，填外部队列地址 `http://host.docker.internal:7997/rerank`（Open WebUI 以容器运行时用 host.docker.internal，本机 curl 用 localhost）。
