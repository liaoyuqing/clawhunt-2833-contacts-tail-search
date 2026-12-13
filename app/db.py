"""Engine/session plumbing."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from .config import database_url, db_schema


def make_engine(url: str | None = None) -> Engine:
    url = url or database_url()
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if url.startswith("postgresql"):
        schema = db_schema()
        connect_args: dict = {"connect_timeout": 15}
        if schema:
            connect_args["options"] = f"-csearch_path={schema},public"
        kwargs["connect_args"] = connect_args
    elif url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)
