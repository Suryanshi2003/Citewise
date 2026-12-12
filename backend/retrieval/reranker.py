"""
Cross-encoder reranking, using FastEmbed (ONNX Runtime) instead of PyTorch.
A cross-encoder scores the (query, document) pair jointly: slower than the
bi-encoder used for retrieval, so it only runs on the ~20-40 candidates that hybrid
retrieval already narrowed down, not the whole corpus.
"""
import threading

from fastembed.rerank.cross_encoder import TextCrossEncoder

from config import settings
from db import models

_reranker: TextCrossEncoder | None = None
_lock = threading.Lock()


def _get_reranker() -> TextCrossEncoder:
    global _reranker
    if _reranker is None:
        with _lock:
            if _reranker is None:
                _reranker = TextCrossEncoder(model_name=settings.reranker_model)
    return _reranker


def rerank(query: str, chunks: list[models.ChildChunk], top_k: int | None = None) -> list[models.ChildChunk]:
    if not chunks:
        return []
    top_k = top_k or settings.rerank_top_k

    scores = list(_get_reranker().rerank(query, [c.text for c in chunks], batch_size=16))

    ranked = sorted(zip(chunks, scores), key=lambda x: x[1], reverse=True)
    return [chunk for chunk, _ in ranked[:top_k]]