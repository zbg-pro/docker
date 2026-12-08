FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models \
    TOKENIZERS_PARALLELISM=false

ARG HTTP_PROXY=""
ARG HTTPS_PROXY=""

RUN pip install --upgrade pip && \
    pip install "torch==2.7.1" sentence-transformers fastapi uvicorn

WORKDIR /app
COPY app.py .

EXPOSE 7997
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "7997"]
