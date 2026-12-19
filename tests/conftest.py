"""Shared pytest fixtures for the contact-list suite.

Backend selection (see README, section "测试"):

* ``CRM_TEST_DATABASE_URL`` unset -> in-memory SQLite, schema built with
  ``Base.metadata.create_all`` (offline fallback, no service needed).
* ``CRM_TEST_DATABASE_URL`` set to a PostgreSQL URL -> PostgreSQL 16 mode:
  ``alembic upgrade head`` runs once per session, then the fixtures assert
  ``server_version`` 16.x, the ``pg_trgm`` extension, ``alembic_version`` at
  head and the ``right(mobile, 4)`` expression index before any test runs.
  Each test starts from empty business tables (``TRUNCATE ... contacts,
  companies``); the schema, indexes and ``alembic_version`` are never dropped.

The URL is read from the environment only and is never printed or asserted on.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.config import normalize_database_url
from app.db import make_engine
from app.main import create_app
from app.models import Base, Company, Contact
from app.phone import normalize_mobile
from app.queries import SUFFIX_INDEX_NAME, TRGM_INDEX_NAME

ROOT = Path(__file__).resolve().parents[1]
PG_URL_ENV = "CRM_TEST_DATABASE_URL"
BUSINESS_TABLES = "contacts, companies"
REQUIRED_SERVER_MAJOR = "16."

ORG_A = uuid.UUID("a1111111-1111-4111-8111-111111111111")
ORG_B = uuid.UUID("b2222222-2222-4222-8222-222222222222")
USER_A = uuid.UUID("c3333333-3333-4333-8333-333333333333")

COMPANY_QA = uuid.UUID("d4444444-4444-4444-8444-444444444441")
COMPANY_OP = uuid.UUID("d4444444-4444-4444-8444-444444444442")
COMPANY_B = uuid.UUID("e5555555-5555-4555-8555-555555555551")

BASE = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


def contact(**overrides) -> Contact:
    data = dict(
        org_id=ORG_A,
        site_id=None,
        name="Sample Contact",
        title=None,
        mobile=None,
        mobile_norm=None,
        email=None,
        company_id=None,
        member_identity="enterprise_member",
        wechat_bind_status="bound",
        merged_into_id=None,
        created_at=BASE,
        created_by=USER_A,
        updated_at=BASE,
    )
    data.update(overrides)
    if data.get("mobile"):
        data["mobile_norm"] = normalize_mobile(data["mobile"])
    return Contact(**data)


def pg_test_url() -> str:
    """PostgreSQL URL from the environment ("" means SQLite fallback)."""
    return normalize_database_url(os.environ.get(PG_URL_ENV, "").strip())


def alembic_heads() -> list[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    return sorted(script.get_heads())


def run_alembic_upgrade(url: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DATABASE_URL"] = url
    env.pop("DB_SCHEMA", None)
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def record_backend(pytestconfig, info: dict) -> None:
    pytestconfig._crm_test_backend = info


@pytest.fixture(scope="session")
def pg_backend(pytestconfig):
    """PostgreSQL 16 session setup; yields None when the env var is unset."""
    url = pg_test_url()
    if not url:
        record_backend(
            pytestconfig,
            {
                "backend": "sqlite (in-memory)",
                "server": "n/a",
                "pg_trgm": "n/a",
                "alembic": "n/a (metadata.create_all)",
                "index": "n/a",
            },
        )
        yield None
        return
    if not url.startswith("postgresql"):
        pytest.fail(f"{PG_URL_ENV} must be a PostgreSQL URL (postgresql:// or postgresql+psycopg://)")

    migration = run_alembic_upgrade(url)
    if migration.returncode != 0:
        pytest.fail(
            "alembic upgrade head failed: " + (migration.stderr or migration.stdout)[-2000:]
        )

    engine = make_engine(url)
    try:
        with engine.connect() as conn:
            server_version = conn.execute(text("SHOW server_version")).scalar_one()
            if not server_version.startswith(REQUIRED_SERVER_MAJOR):
                pytest.fail(f"PostgreSQL {REQUIRED_SERVER_MAJOR}x required, server reports {server_version}")
            extversion = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'pg_trgm'")
            ).scalar_one_or_none()
            if extversion is None:
                pytest.fail("pg_trgm extension is missing; the Alembic migration must create it")
            revisions = sorted(conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all())
            heads = alembic_heads()
            if revisions != heads:
                pytest.fail(f"alembic_version {revisions} is not at head {heads}")
            tables = conn.execute(text("SELECT to_regclass('contacts'), to_regclass('companies')")).one()
            if tables[0] is None or tables[1] is None:
                pytest.fail("contacts/companies tables are missing after alembic upgrade head")
            indexdef = conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE schemaname = current_schema() AND tablename = 'contacts' AND indexname = :name"
                ),
                {"name": SUFFIX_INDEX_NAME},
            ).scalar_one_or_none()
            if indexdef is None or "right" not in indexdef.lower():
                pytest.fail(f"expression index {SUFFIX_INDEX_NAME} on right(mobile, 4) is missing")
            trgm_index = conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE schemaname = current_schema() AND tablename = 'contacts' AND indexname = :name"
                ),
                {"name": TRGM_INDEX_NAME},
            ).scalar_one_or_none()
            if trgm_index is None or "gin_trgm_ops" not in trgm_index:
                pytest.fail(f"pg_trgm index {TRGM_INDEX_NAME} is missing")
    finally:
        engine.dispose()

    record_backend(
        pytestconfig,
        {
            "backend": "PostgreSQL",
            "server": server_version,
            "pg_trgm": extversion,
            "alembic": ",".join(revisions),
            "index": SUFFIX_INDEX_NAME + " (right(mobile, 4))",
        },
    )
    yield {
        "url": url,
        "server_version": server_version,
        "pg_trgm": extversion,
        "alembic": list(revisions),
        "index": indexdef,
    }


def _truncate_business_tables(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {BUSINESS_TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture()
def engine(pg_backend):
    if pg_backend is not None:
        pg_engine = make_engine(pg_backend["url"])
        _truncate_business_tables(pg_engine)
        try:
            yield pg_engine
        finally:
            _truncate_business_tables(pg_engine)
            pg_engine.dispose()
        return
    sqlite_engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(sqlite_engine)
    yield sqlite_engine
    sqlite_engine.dispose()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    info = getattr(config, "_crm_test_backend", None)
    if not info:
        return
    terminalreporter.write_line(
        "[CRM-TEST] backend={backend} server={server} pg_trgm={pg_trgm} alembic={alembic} suffix_index={index}".format(**info)
    )


@pytest.fixture()
def seeded(engine):
    with Session(engine) as session:
        session.add_all(
            [
                Company(id=COMPANY_QA, org_id=ORG_A, name="青禾科技有限公司", created_at=BASE, updated_at=BASE),
                Company(id=COMPANY_OP, org_id=ORG_A, name="澄海运营中心", created_at=BASE, updated_at=BASE),
                Company(id=COMPANY_B, org_id=ORG_B, name="北辰示例企业", created_at=BASE, updated_at=BASE),
            ]
        )
        session.flush()
        alice = contact(
            name="Alice Chen",
            title="招商总监",
            mobile="13800008000",
            email="Alice@Example.com",
            company_id=COMPANY_QA,
            member_identity="enterprise_member",
            wechat_bind_status="bound",
            created_at=BASE + timedelta(days=4),
            updated_at=BASE + timedelta(days=19),
        )
        alicia = contact(
            name="Alicia Gomez",
            title="市场经理",
            mobile="13600002222",
            email="alicia@example.net",
            company_id=COMPANY_QA,
            member_identity="individual_member",
            wechat_bind_status="unbound",
            created_at=BASE + timedelta(days=5),
            updated_at=BASE + timedelta(days=10),
        )
        bob = contact(
            name="Bob Li",
            title="运营经理",
            mobile="13912345678",
            email="bob.li@example.org",
            company_id=COMPANY_OP,
            member_identity="individual_member",
            wechat_bind_status="unbound",
            created_at=BASE + timedelta(days=6),
            updated_at=BASE + timedelta(days=6),
        )
        zhang = contact(
            name="张伟",
            title="技术总监",
            mobile="13100001234",
            email="zhang.wei@example.org",
            company_id=COMPANY_QA,
            member_identity="enterprise_member",
            wechat_bind_status="bound",
            created_at=BASE + timedelta(days=8),
            updated_at=BASE + timedelta(days=8),
        )
        carol = contact(
            name="Carol Wang",
            title="招商专员",
            mobile="13700001111",
            email="carol@example.org",
            company_id=COMPANY_QA,
            created_at=BASE + timedelta(days=1),
            updated_at=BASE + timedelta(days=1),
            merged_into_id=uuid.uuid4(),
        )
        dave = contact(
            name="Dave Zhao",
            title="物业经理",
            mobile="13500009999",
            email="dave@example.org",
            company_id=COMPANY_OP,
            created_at=BASE + timedelta(days=2),
            updated_at=BASE + timedelta(days=2),
            deleted_at=BASE + timedelta(days=3),
        )
        erin = contact(
            org_id=ORG_B,
            name="Erin Sun",
            title="招商总监",
            mobile="13800008000",
            email="erin@example.com",
            company_id=COMPANY_B,
            created_at=BASE + timedelta(days=4),
            updated_at=BASE + timedelta(days=4),
        )
        frank = contact(
            name="Frank Xu",
            title="产品经理",
            mobile=None,
            email=None,
            company_id=None,
            member_identity="guest",
            wechat_bind_status="invited",
            created_at=BASE + timedelta(days=7),
            updated_at=BASE + timedelta(days=7),
        )
        session.add_all([alice, alicia, bob, zhang, carol, dave, erin, frank])
        session.commit()
        return {
            "engine": engine,
            "alice": alice.id,
            "alicia": alicia.id,
            "bob": bob.id,
            "zhang": zhang.id,
            "carol": carol.id,
            "dave": dave.id,
            "erin": erin.id,
            "frank": frank.id,
        }


@pytest.fixture()
def client(seeded):
    app = create_app(engine=seeded["engine"])
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def org_headers():
    return {"X-Org-Id": str(ORG_A), "X-User-Id": str(USER_A), "X-Role": "member"}