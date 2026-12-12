"""
Central configuration. Every value can be overridden with an environment
variable (or a line in backend/.env), e.g. SECRET_KEY=... or DATABASE_URL=...

Users, documents and chats live in Supabase Postgres (DATABASE_URL) and uploaded
files live in Supabase Storage (S3_*). DATA_DIR only holds the FAISS index and
logs, and goes away once those move too.
"""
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent
INSECURE_SECRETS = {"", "change-me", "change-me-to-a-long-random-string"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- App ---
    environment: str = "production"  # set to "production" on Render
    log_level: str = "INFO"

    # --- Auth ---
    secret_key: str = "change-me"
    access_token_expire_minutes: int = 60 * 24  # 1 day
    allow_registration: bool = True  # set False later to close sign-ups
    # "Continue with Google": create an OAuth Web client in Google Cloud Console and
    # paste its Client ID here. Leave empty to hide the Google button.
    google_client_id: str = ""

    # --- LLM / Embeddings ---
    google_api_key: str = ""          # Gemini key from aistudio.google.com
    gemini_model: str = "gemini-3.8-flash"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    embedding_dim: int = 384  # bge-small-en-v1.5 output dim

    # --- Storage ---
    data_dir: str = str(BASE_DIR / "storage")
    database_url: str = ""   # Supabase Session pooler connection string

    # --- Supabase Storage (S3-compatible) for uploaded files ---
    s3_endpoint: str = ""          # https://<project-ref>.storage.supabase.co/storage/v1/s3
    s3_region: str = ""            # e.g. ap-south-1, shown on Supabase's S3 Connection page
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_bucket: str = "documents"

    # --- Chunking ---
    parent_chunk_size: int = 1500
    parent_chunk_overlap: int = 100
    child_chunk_size: int = 500
    child_chunk_overlap: int = 50

    # --- Retrieval ---
    vector_top_k: int = 20
    bm25_top_k: int = 20
    rerank_top_k: int = 5

    # --- Guardrails ---
    max_upload_mb: int = 15
    max_pages_per_doc: int = 300
    max_docs_per_user: int = 20
    max_chats_per_user: int = 100
    max_question_chars: int = 1000
    chat_rate_limit_per_minute: int = 15
    auth_rate_limit_per_minute: int = 10

    # --- CORS: comma-separated list of frontend URLs ---
    frontend_origins: str = "https://citewise-three.vercel.app,http://localhost:4200"

    @property
    def faiss_index_path(self) -> str:
        return str(Path(self.data_dir) / "faiss_index" / "index.faiss")

    @property
    def log_dir(self) -> str:
        return str(Path(self.data_dir) / "logs")

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.frontend_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"


settings = Settings()

# Refuse to start in production with a guessable signing key —
# anyone who knows the key can forge login tokens.
if settings.is_production and (settings.secret_key in INSECURE_SECRETS or len(settings.secret_key) < 32):
    raise RuntimeError("SECRET_KEY must be set to a random string of 32+ characters in production.")

# Make sure the log folder exists (on Render the filesystem starts empty).
Path(settings.log_dir).mkdir(parents=True, exist_ok=True)