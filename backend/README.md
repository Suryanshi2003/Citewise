# CiteWise Backend

FastAPI + LangChain RAG backend. Answers questions about your uploaded papers and cites the
exact page and sentence. All state lives in Supabase (Postgres + pgvector + Storage), so the
server itself is stateless and safe to redeploy.

## Stack

| Concern | Technology |
|---|---|
| API | FastAPI, JWT auth (email/password + Google sign-in) |
| Users, documents, chats | Supabase Postgres (SQLAlchemy) |
| Vector search | pgvector (`embedding` column on `child_chunks`) |
| Keyword search | BM25, rebuilt in memory from Postgres |
| Uploaded files | Supabase Storage via its S3-compatible API |
| Embeddings / reranker | `BAAI/bge-small-en-v1.5` / `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| LLM | Google Gemini (`GOOGLE_API_KEY`) |

## One-time Supabase setup

1. **Storage:** create a private bucket (default name `documents`).
2. **S3 keys:** Project Settings -> Storage -> S3 Connection. Copy the endpoint and region, and create an access key pair.
3. **Database URL:** Connect -> **Session pooler** string (not the direct connection).
4. **pgvector:** in the SQL Editor run `create extension if not exists vector;`

Tables are created automatically on first start.

## Environment variables

Set these in `backend/.env` locally and in Render's Environment tab when deployed.

| Variable | Required | Notes |
|---|---|---|
| `DATABASE_URL` | yes | Supabase Session pooler URI, starts with `postgresql://` |
| `S3_ENDPOINT` | yes | `https://<project-ref>.storage.supabase.co/storage/v1/s3` |
| `S3_REGION` | yes | e.g. `ap-northeast-1` |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | yes | From Supabase S3 Connection |
| `S3_BUCKET` | no | Defaults to `documents` |
| `SECRET_KEY` | yes (prod) | Random string, 32+ chars. The app refuses to start in production without it |
| `GOOGLE_API_KEY` | yes | Gemini key from aistudio.google.com |
| `GOOGLE_CLIENT_ID` | no | Enables "Continue with Google". Leave empty to hide the button |
| `FRONTEND_ORIGINS` | yes (prod) | Comma-separated frontend URLs for CORS |
| `ENVIRONMENT` | no | `production` (default) or `development` |

Never commit `.env`.

## Run locally

```bash
cd backend
python -m venv venv
venv\Scripts\activate           # Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then fill in the values above
uvicorn main:app --reload --port 8000
```

Set `ENVIRONMENT=development` locally to enable the `/docs` page and relax the production
secret-key check. The first start downloads the embedding model (~130 MB), so it is slow once.

Quick check: `curl http://localhost:8000/health` -> `{"status": "ok"}`. For the full flow
(register, upload, ask, cite), use the frontend or `/docs`.

## Deploy (Render)

- Build: `pip install -r requirements.txt`
- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Add every variable from the table above. No persistent disk is needed.
- Add your Vercel URL to `FRONTEND_ORIGINS`.

## How it works

**Upload:** the file is validated (type, size, magic bytes), streamed to a temp file, uploaded to
Supabase Storage as `<doc_id>.<ext>`, then ingested in a background task: extract text per page ->
parent chunks (per page) -> child chunks -> batch embeddings -> one transaction that saves all
chunks and vectors. The temp file is deleted afterwards.

**Ask:** retrieval runs on the user's own "ready" documents only -> pgvector cosine search + BM25
keyword search -> Reciprocal Rank Fusion -> cross-encoder rerank -> parent chunks go to Gemini as
numbered sources -> the streamed answer's `[n]` markers are resolved to a page and the best
matching sentence.

**View a source:** `GET /documents/{id}/file` checks ownership, then streams the file from
Supabase through the backend, so storage keys never reach the browser.

## Design notes

- **A chunk and its vector are one row.** The metadata and the embedding can never get out of
  sync, and deleting a document removes its vectors automatically (cascade).
- **Parent-child chunking:** small child chunks are searched (precision), the larger parent chunk
  is sent to the LLM (context). Parents never cross a page boundary, so page citations stay exact.
- **Filters are SQL.** Author, year, topic and owner are `WHERE` clauses, not post-filtering.
- **Per-user isolation:** one function (`_apply_visibility` in `db/crud.py`) decides which chunks a
  user may search. Both vector and BM25 search go through it.
- **BM25 lives in memory,** rebuilt from Postgres at startup and after every upload or delete.

## Known limits (portfolio scale, by design)

- Vector search is an exact scan (no ANN index). Fine up to tens of thousands of chunks; add an
  HNSW index on `child_chunks.embedding` beyond that.
- BM25 rebuild is O(corpus size), and each server instance keeps its own copy.
- Ingestion is one document at a time (a lock keeps memory use low on a small server).
- Render's free tier sleeps when idle, so the first request after a pause is slow while the models
  load. Supabase free projects pause after about a week of inactivity (unpause from the dashboard).
- Schema changes: `create_all()` only creates missing tables. For new columns on an existing
  database, run an `ALTER TABLE` in the Supabase SQL Editor (or adopt Alembic).