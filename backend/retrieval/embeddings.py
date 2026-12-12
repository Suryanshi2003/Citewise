"""
Embedding model wrapper, using FastEmbed (ONNX Runtime) instead of PyTorch.
Same model as before (bge-small-en-v1.5, 384 dimensions), so vectors already
stored in Postgres stay compatible. The model loads on first use, not at import,
so server startup stays light.
"""
import threading

from fastembed import TextEmbedding

from config import settings

_model: TextEmbedding | None = None
_lock = threading.Lock()


def _get_model() -> TextEmbedding:
    global _model
    if _model is None:
        with _lock:  # ingestion (background thread) and a chat request could both arrive first
            if _model is None:
                _model = TextEmbedding(model_name=settings.embedding_model)
    return _model


def embed_texts(texts: list[str]) -> list[list[float]]:
    # Small batches keep peak memory low on a small server.
    return [v.tolist() for v in _get_model().embed(texts, batch_size=32)]


def embed_query(text: str) -> list[float]:
    return next(iter(_get_model().embed([text]))).tolist()