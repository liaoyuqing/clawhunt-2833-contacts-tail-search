"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from sqlalchemy.engine import Engine

from .db import make_engine
from .routers import contacts


def create_app(engine: Engine | None = None) -> FastAPI:
    app = FastAPI(
        title="Member Space CRM Contacts API",
        version="1.0.0",
        description="Contact list with four-branch keyword search and masked PII (ticket 2833).",
    )
    app.state.engine = engine or make_engine()
    app.include_router(contacts.router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
