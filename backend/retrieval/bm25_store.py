"""
BM25 has no persistence layer in LangChain/rank_bm25 — the index lives
in memory and is rebuilt from the source-of-truth (Postgres child_chunks).
We rebuild once at server startup and again after every successful
ingestion or deletion (cheap at portfolio scale — hundreds to low thousands of chunks).
"""
import threading
from rank_bm25 import BM25Okapi
from sqlalchemy.orm import Session

from db import crud


def _tokenize(text: str) -> list[str]:
    return text.lower().split()


class BM25Store:
    def __init__(self):
        self._lock = threading.Lock()
        # (bm25 index, child ids aligned with its corpus). Kept as ONE tuple so a search
        # running during a rebuild can never see an index and an id list that don't match.
        self._state: tuple[BM25Okapi, list[str]] | None = None

    def rebuild(self, db: Session):
        with self._lock:
            rows = crud.get_all_child_texts(db)
            if not rows:
                self._state = None
                return

            corpus = [_tokenize(r.text) for r in rows]
            self._state = (BM25Okapi(corpus), [r.id for r in rows])

    def search(self, query: str, top_k: int,
               allowed_ids: list[str] | None = None) -> list[tuple[str, float]]:
        """Returns [(child_id, score), ...] sorted descending."""
        state = self._state
        if state is None:
            return []
        bm25, child_ids = state

        scores = bm25.get_scores(_tokenize(query))
        allowed_set = set(allowed_ids) if allowed_ids is not None else None

        scored = []
        for child_id, score in zip(child_ids, scores):
            if allowed_set is not None and child_id not in allowed_set:
                continue
            scored.append((child_id, float(score)))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]


bm25_store = BM25Store()