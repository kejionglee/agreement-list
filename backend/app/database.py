"""Database configuration and session. Supports SQLite (local) and PostgreSQL (Cloud SQL)."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# Load backend/.env so you can put shared settings there (optional). A local
# override file keeps this workstation on SQLite without altering an existing
# cloud configuration. An explicit process environment variable remains the
# highest-priority setting for tests and deployments.
BACKEND_DIR = Path(__file__).resolve().parent.parent
_process_database_url = os.environ.get("DATABASE_URL")
load_dotenv(BACKEND_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env.local", override=True)
if _process_database_url is not None:
    os.environ["DATABASE_URL"] = _process_database_url

# Default: SQLite for local dev. Set DATABASE_URL in backend/.env or env for PostgreSQL.
# Treat empty/whitespace env values as "not set" so local dev still works.
_configured_database_url = (os.getenv("DATABASE_URL") or "").strip()
_is_production = bool(os.getenv("K_SERVICE")) or os.getenv("APP_ENV", "").lower() == "production"
if not _configured_database_url and _is_production:
    raise RuntimeError("DATABASE_URL must be configured in production")
DATABASE_URL = _configured_database_url or f"sqlite:///{BACKEND_DIR / 'agreements.db'}"
# Cloud SQL / some providers use postgres:// — SQLAlchemy expects postgresql://
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

# SQLite connections can be used by FastAPI worker threads.
connect_args = {"check_same_thread": False} if "sqlite" in DATABASE_URL else {}
engine_kw: dict = {
    "connect_args": connect_args,
    "echo": os.getenv("DEBUG", "").lower() == "true",
}
if "postgresql" in DATABASE_URL:
    engine_kw["pool_pre_ping"] = True
    engine_kw["pool_size"] = 5
    engine_kw["max_overflow"] = 10
engine = create_engine(DATABASE_URL, **engine_kw)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
