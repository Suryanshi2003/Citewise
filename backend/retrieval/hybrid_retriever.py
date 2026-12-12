"""
Hybrid retrieval = pgvector (semantic) + BM25 (keyword), merged with
Reciprocal Rank Fusion (RRF). RRF is used instead of raw score averaging
because vector distances and BM25 scores live on incomparable scales —
RRF only needs each list's *rank order*, which sidesteps that problem.
This is the same principle LangChain's EnsembleRetriever uses internally.
"""
from sqlalchemy.orm import Session

from config import settings
from db import crud, models
from retrieval.embeddings import embed_query
from retrieval.bm25_store import bm25_store

RRF_K = 60  # standard smoothing constant for RRF


def _reciprocal_rank_fusion(
        vector_results: list[tuple[str, float]],
        bm25_results: list[tuple[str, float]],
) -> list[str]:
    """Takes two ranked (child_id, score) lists, returns the fused child_id ranking."""
    scores: dict[str, float] = {}
    for rank, (child_id, _) in enumerate(vector_results):
        scores[child_id] = scores.get(child_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    for rank, (child_id, _) in enumerate(bm25_results):
        scores[child_id] = scores.get(child_id, 0.0) + 1.0 / (RRF_K + rank + 1)

    return [cid for cid, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True)]


def hybrid_retrieve(
        db: Session,
        query: str,
        owner_id: str,
        author: str | None = None,
        year: int | None = None,
        topic: str | None = None,
) -> list[models.ChildChunk]:
    """
    Runs owner + metadata filter -> hybrid (vector + BM25) retrieval -> RRF fusion.
    Only chunks belonging to `owner_id` can ever be returned.
    Returns ChildChunk ORM rows ready for reranking.
    """
    # 1. Which chunks may this user see? (their own, "ready", matching filters)
    allowed_ids = crud.get_allowed_child_ids(db, owner_id, author, year, topic)
    if not allowed_ids:
        return []

    # 2. Vector search (done inside Postgres, with the same filters)
    query_vec = embed_query(query)
    vector_results = crud.vector_search(db, query_vec, owner_id, settings.vector_top_k, author, year, topic)

    # 3. BM25 search (in memory, restricted to the allowed chunks)
    bm25_results = bm25_store.search(query, settings.bm25_top_k, allowed_ids)

    # 4. Fuse
    fused_ids = _reciprocal_rank_fusion(vector_results, bm25_results)
    if not fused_ids:
        return []

    # 5. Resolve ids -> ChildChunk rows, preserving fused order
    chunk_map = crud.get_child_chunks_by_ids(db, fused_ids)
    return [chunk_map[cid] for cid in fused_ids if cid in chunk_map]