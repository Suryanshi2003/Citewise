import threading

from sqlalchemy.orm import Session

from config import settings
from db import crud, models
from ingestion.extractor import extract
from ingestion.chunker import chunk_pages
from logger import get_logger
from retrieval.embeddings import embed_texts
from retrieval.bm25_store import bm25_store

logger = get_logger(__name__)

# Embedding a document is heavy on a small server. This lock makes ingestion
# one-at-a-time so two uploads can't compete for memory/CPU (fine at this scale).
_ingest_lock = threading.Lock()


def ingest_document(db: Session, doc_id: str, file_path: str, filename: str):
    """
    Runs the full ingestion pipeline for one uploaded document.
    Designed to be called as a FastAPI BackgroundTask so upload responds
    immediately while processing happens after. Never raises: on any
    problem the document is marked "failed" and the error is logged.
    """
    with _ingest_lock:
        try:
            logger.info("Ingestion started: doc=%s", doc_id)
            pages = extract(file_path, filename)

            if len(pages) > settings.max_pages_per_doc:
                logger.warning("Doc %s rejected: %d pages (limit %d)", doc_id, len(pages), settings.max_pages_per_doc)
                crud.set_document_status(db, doc_id, status="failed", num_pages=len(pages))
                return

            chunked = chunk_pages(pages)

            parents: list[dict] = []
            child_texts: list[str] = []
            child_meta: list[dict] = []  # parent_id, page_num — aligned with child_texts

            for entry in chunked:
                parent_id = models.gen_id()  # we make the id ourselves so children can point to it
                parents.append({"id": parent_id, "page_num": entry["page_num"], "text": entry["parent_text"]})
                for child_text in entry["children"]:
                    child_texts.append(child_text)
                    child_meta.append({"parent_id": parent_id, "page_num": entry["page_num"]})

            if not child_texts:
                # e.g. a scanned PDF with no selectable text
                logger.warning("Doc %s has no extractable text", doc_id)
                crud.set_document_status(db, doc_id, status="failed", num_pages=len(pages))
                return

            # Embed all child chunks in one batch call (far faster than one-by-one)
            vectors = embed_texts(child_texts)

            children = [
                {"parent_id": m["parent_id"], "page_num": m["page_num"], "text": t, "embedding": v}
                for t, m, v in zip(child_texts, child_meta, vectors)
            ]

            # One transaction: either every chunk (with its vector) is saved, or none.
            crud.create_chunks(db, doc_id, parents, children)

            crud.set_document_status(db, doc_id, status="ready", num_pages=len(pages))

            # Cheap at this scale — keeps the in-memory BM25 corpus in sync with the database.
            bm25_store.rebuild(db)
            logger.info("Ingestion finished: doc=%s pages=%d chunks=%d", doc_id, len(pages), len(child_texts))

        except Exception:
            logger.exception("Ingestion failed: doc=%s", doc_id)
            db.rollback()
            crud.set_document_status(db, doc_id, status="failed")