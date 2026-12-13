"""Runtime configuration, read from environment variables only."""

from __future__ import annotations

import os

DEFAULT_DATABASE_URL = "sqlite+pysqlite:///./contacts_dev.db"


def normalize_database_url(url: str) -> str:
    """Bind bare postgres URLs to the psycopg 3 driver used by requirements.txt.

    SQLAlchemy would otherwise pick psycopg2 for ``postgresql://`` and fail with
    ModuleNotFoundError, so both ``postgresql://`` and ``postgres://`` are mapped
    to ``postgresql+psycopg://``.
    """
    if url.startswith("postgresql+") or url.startswith("sqlite"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    return url


def database_url() -> str:
    """Database URL. PostgreSQL 16 in production; SQLite is the local/test fallback."""
    return normalize_database_url(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))


def db_schema() -> str | None:
    """Optional PostgreSQL schema; when set, connections use it as first search_path entry."""
    value = os.environ.get("DB_SCHEMA", "").strip()
    return value or None
