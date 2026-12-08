"""BGE Reranker v2-m3 本地服务：POST /rerank 返回按相关性排序的文档得分。"""
import os
import time

import torch
from fastapi import FastAPI
from pydantic import BaseModel, Field
from sentence_transformers import CrossEncoder

MODEL_ID = os.getenv("MODEL_ID", "BAAI/bge-reranker-v2-m3")
MAX_LENGTH = int(os.getenv("MAX_LENGTH", "512"))
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "8"))

app = FastAPI(title="bge-reranker-v2-m3")
model = None


@app.on_event("startup")
def load_model():
    global model
    t0 = time.time()
    model = CrossEncoder(
        MODEL_ID,
        max_length=MAX_LENGTH,
        activation_fn=torch.nn.Sigmoid(),
        device=os.getenv("DEVICE", "cpu"),
    )
    print(f"[reranker] {MODEL_ID} loaded in {time.time() - t0:.1f}s", flush=True)


class RerankRequest(BaseModel):
    query: str
    documents: list[str] = Field(..., min_length=1)
    top_n: int | None = None


@app.get("/health")
def health():
    return {"status": "ok" if model is not None else "loading", "model": MODEL_ID}


@app.post("/rerank")
def rerank(req: RerankRequest):
    pairs = [[req.query, doc] for doc in req.documents]
    scores = model.predict(pairs, batch_size=BATCH_SIZE, show_progress_bar=False)
    results = [
        {"index": i, "score": float(s), "document": doc}
        for i, (s, doc) in enumerate(zip(scores, req.documents))
    ]
    results.sort(key=lambda r: r["score"], reverse=True)
    if req.top_n:
        results = results[: req.top_n]
    return {"model": MODEL_ID, "results": results}
