"""SQLAlchemy engine / session setup.

SQLite is the default (zero setup). Set DATABASE_URL to a Supabase / Postgres connection string to use Postgres instead:
  postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres
The URL is rewritten to the psycopg (v3) driver automatically.
"""
from __future__ import annotations

from urllib.parse import quote, unquote

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from app.core.config import get_settings

Base = declarative_base()


def normalize_db_url(url: str) -> str:
    """postgres:// and postgresql:// -> postgresql+psycopg:// (psycopg 3).

    Passwords containing @ : / # ? are tolerated: the LAST '@' separates credentials from the host, and the password
    is percent-encoded for you. Other URLs (sqlite) are returned unchanged.
    """
    url = (url or "").strip().strip('"').strip("'")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            rest = url[len(prefix):]
            at = rest.rfind("@")
            if at != -1 and ":" in rest[:at]:
                user, pw = rest[:at].split(":", 1)
                rest = f"{user}:{quote(unquote(pw), safe='')}@{rest[at + 1:]}"
            return "postgresql+psycopg://" + rest
    return url


def is_postgres(url: str) -> bool:
    return normalize_db_url(url).startswith("postgresql")


def _build_engine(raw_url: str):
    url = normalize_db_url(raw_url)
    if url.startswith("postgresql"):
        kwargs: dict = {"pool_pre_ping": True}
        if ":6543" in url:
            # Supabase transaction pooler (pgbouncer): no server-side prepared statements, and let the pooler own the pool.
            kwargs["connect_args"] = {"prepare_threshold": None}
            kwargs["poolclass"] = NullPool
        else:
            kwargs.update(pool_size=5, max_overflow=5)
        return create_engine(url, **kwargs)
    kwargs = {"connect_args": {"check_same_thread": False}}
    if ":memory:" in url or url in ("sqlite://", "sqlite:///"):
        kwargs["poolclass"] = StaticPool  # single shared in-memory connection (used by tests)
    return create_engine(url, **kwargs)


_url = get_settings().database_url
engine = _build_engine(_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _add_missing_columns(bind=None) -> None:
    """create_all() never alters a table that already exists, so a database created before a column was added
    would fail on every query. Add any missing columns here (works on SQLite and Postgres; all are nullable)."""
    bind = bind or engine
    wanted = {"trucks": [("company", "VARCHAR(60)"), ("model", "VARCHAR(60)")]}
    insp = inspect(bind)
    for table, columns in wanted.items():
        if not insp.has_table(table):
            continue
        have = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in columns:
            if name not in have:
                with bind.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db() -> None:
    from app.models import entities  # noqa: F401  (registers tables)

    Base.metadata.create_all(bind=engine)
    _add_missing_columns()


def drop_all() -> None:
    from app.models import entities  # noqa: F401

    Base.metadata.drop_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
