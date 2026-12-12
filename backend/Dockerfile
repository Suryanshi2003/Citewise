FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed

WORKDIR /app

# 1) Install dependencies first (Docker caches this layer, so rebuilds are fast).
#    No PyTorch: embeddings and reranking run on ONNX Runtime via FastEmbed.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 2) Download the AI models at BUILD time, so the server starts fast and
#    never has to download 100s of MB on its first request.
#    These names must match embedding_model / reranker_model in config.py.
RUN python -c "from fastembed import TextEmbedding; \
from fastembed.rerank.cross_encoder import TextCrossEncoder; \
TextEmbedding('BAAI/bge-small-en-v1.5'); \
TextCrossEncoder('Xenova/ms-marco-MiniLM-L-6-v2')"

# 3) Copy the app code
COPY . .

# ONE worker on purpose: the BM25 index lives in this process's memory.
# --proxy-headers lets rate limiting see the real user IP behind Render's proxy.
EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --no-access-log"]