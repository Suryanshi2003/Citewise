import os
import tempfile
from pathlib import Path
from urllib.parse import quote

from botocore.exceptions import ClientError
from fastapi import APIRouter, UploadFile, File, Form, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

import S3 as file_store
from config import settings
from db import crud, models
from db.database import get_db, SessionLocal
from ingestion.pipeline import ingest_document
from logger import get_logger
from retrieval.bm25_store import bm25_store
from security import get_current_user

logger = get_logger(__name__)
router = APIRouter()

# Allowed extensions -> the first bytes a real file of that type starts with.
# (Checking the content, not just the name, stops "virus.exe" renamed to "x.pdf".)
ALLOWED_TYPES = {".pdf": b"%PDF", ".docx": b"PK"}
MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _key(doc: models.Document) -> str:
    # Object key in the Supabase bucket: <doc_id>.<ext>. The user's filename never
    # becomes part of the storage path.
    return file_store.make_key(doc.id, doc.filename)


def _run_ingestion_in_new_session(doc_id: str, file_path: str, filename: str):
    """BackgroundTasks run after the request's own DB session is closed,
    so ingestion opens its own session rather than reusing the request's.
    The temp file is only needed for text extraction, so it is always removed after."""
    try:
        with SessionLocal() as db:
            ingest_document(db, doc_id, file_path, filename)
    finally:
        try:
            os.remove(file_path)
        except FileNotFoundError:
            pass


@router.post("/upload", status_code=201)
async def upload_document(
        background_tasks: BackgroundTasks,
        file: UploadFile = File(...),
        author: str | None = Form(None, max_length=100),
        year: int | None = Form(None, ge=1900, le=2100),
        topic: str | None = Form(None, max_length=100),
        db: Session = Depends(get_db),
        user: models.User = Depends(get_current_user),
):
    safe_name = Path(file.filename or "").name[:200]
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_TYPES:
        raise HTTPException(400, "Only PDF and DOCX files are supported.")

    if crud.count_documents(db, user.id) >= settings.max_docs_per_user:
        raise HTTPException(400, f"Document limit reached ({settings.max_docs_per_user}). Delete one to upload more.")

    doc_id = models.gen_id()
    max_bytes = settings.max_upload_mb * 1024 * 1024

    # Stream to a TEMP file in 1 MB pieces so a huge upload can't fill memory, and stop
    # at the limit. The temp file is needed because PyMuPDF / python-docx read from a path.
    fd, tmp_path = tempfile.mkstemp(suffix=ext)
    os.close(fd)

    size = 0
    first_bytes = b""
    try:
        with open(tmp_path, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                if not first_bytes:
                    first_bytes = chunk[:8]
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(413, f"File too large (max {settings.max_upload_mb} MB).")
                out.write(chunk)
        if size == 0 or not first_bytes.startswith(ALLOWED_TYPES[ext]):
            raise HTTPException(400, "File content doesn't match its type. Is it a real PDF/DOCX?")
    except HTTPException:
        os.remove(tmp_path)
        raise
    except Exception:
        os.remove(tmp_path)
        logger.exception("Upload failed for user=%s", user.id)
        raise HTTPException(500, "Could not read the file. Please try again.")

    # Upload the validated file to Supabase Storage. boto3 is blocking, so run it in a
    # thread to keep the event loop free for other requests.
    key = file_store.make_key(doc_id, safe_name)
    try:
        await run_in_threadpool(file_store.upload_file, tmp_path, key, MEDIA_TYPES[ext])
    except Exception:
        os.remove(tmp_path)
        logger.exception("Supabase upload failed for user=%s key=%s", user.id, key)
        raise HTTPException(502, "Could not store the file. Please try again.")

    try:
        doc = crud.create_document(
            db, doc_id=doc_id, owner_id=user.id, filename=safe_name,
            author=(author or "").strip() or None, year=year, topic=(topic or "").strip() or None,
        )
    except Exception:
        # DB insert failed after the file was stored -> don't leave an orphan in the bucket.
        os.remove(tmp_path)
        try:
            await run_in_threadpool(file_store.delete_file, key)
        except Exception:
            logger.exception("Could not clean up orphan object key=%s", key)
        raise

    logger.info("Upload accepted: doc=%s user=%s size=%dKB", doc.id, user.id, size // 1024)
    background_tasks.add_task(_run_ingestion_in_new_session, doc.id, tmp_path, safe_name)

    return {"id": doc.id, "filename": doc.filename, "status": doc.status}


@router.get("")
def get_documents(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    docs = crud.list_documents(db, user.id)
    return [
        {
            "id": d.id, "filename": d.filename, "author": d.author,
            "year": d.year, "topic": d.topic, "status": d.status,
            "num_pages": d.num_pages, "uploaded_at": d.uploaded_at.isoformat(),
        }
        for d in docs
    ]


@router.get("/{doc_id}/file")
def get_document_file(doc_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """Streams the original file from Supabase so the frontend citation viewer can open it.
    It goes through the backend (not a public bucket URL) so ownership is checked first."""
    doc = crud.get_document(db, doc_id, user.id)
    if not doc:
        raise HTTPException(404, "Document not found")

    try:
        obj = file_store.get_object(_key(doc))
    except ClientError:
        raise HTTPException(404, "File not found in storage")

    ext = Path(doc.filename).suffix.lower()
    return StreamingResponse(
        obj["Body"].iter_chunks(chunk_size=64 * 1024),
        media_type=MEDIA_TYPES[ext],
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(doc.filename)}"},
    )


@router.delete("/{doc_id}")
def delete_document(doc_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    doc = crud.get_document(db, doc_id, user.id)
    if not doc:
        raise HTTPException(404, "Document not found")

    key = _key(doc)

    crud.delete_document(db, doc)  # cascades chunks (and their vectors) in Postgres
    try:
        file_store.delete_file(key)
    except Exception:
        # DB is already clean; a leftover object shouldn't fail the request.
        logger.exception("Could not delete storage object key=%s", key)
    bm25_store.rebuild(db)

    logger.info("Document deleted: doc=%s user=%s", doc_id, user.id)
    return {"deleted": doc_id}