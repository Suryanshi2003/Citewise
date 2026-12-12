from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from config import settings

if not settings.database_url:
    raise RuntimeError("DATABASE_URL is not set. Use the Supabase Session pooler connection string.")

# SQLAlchemy 2 only accepts the "postgresql://" scheme; some dashboards show "postgres://".
_db_url = settings.database_url.replace("postgres://", "postgresql://", 1)

# pool_pre_ping: test a connection before using it, so a connection that Supabase or the
#   pooler closed while the app was idle is replaced instead of crashing the request.
# pool_recycle: don't keep any connection longer than 5 minutes.
# Small pool: the free Supabase pooler only allows a limited number of connections.
engine = create_engine(
    _db_url,
    pool_pre_ping=True,
    pool_recycle=300,
    pool_size=5,
    max_overflow=5,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    from db import models  # noqa: F401  (ensure models are registered)
    Base.metadata.create_all(bind=engine)