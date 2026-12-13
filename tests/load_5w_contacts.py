"""Load 50,000 fictional contacts into PostgreSQL 16 for the AC3 benchmark.

Every row is generated from its index: companies are named "Fictional Company
000".."099", contacts "Fictional Contact 00000".."Fictional Contact 49999",
mobiles run from 13900000000 upwards and e-mails are userNNNNN@example.com.
Nothing in this file is real data.

The tables must exist first (DB_SCHEMA=<schema> alembic upgrade head).

Standalone use:

    CONTACTS_PG_URL=postgresql://... BENCH_SCHEMA=s2833 \
        python tests/load_5w_contacts.py

scripts/bench_pg.py imports the builders below, so the loader and the benchmark
always seed identical rows.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text

from app.config import normalize_database_url
from app.phone import normalize_mobile

ORG_A = uuid.UUID("a1111111-1111-4111-8111-111111111111")
ORG_B = uuid.UUID("b2222222-2222-4222-8222-222222222222")
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEFAULT_ROWS = 50000
TITLES = ["招商总监", "运营经理", "市场经理", "产品经理", None]
IDENTITIES = ["enterprise_member", "individual_member", "guest"]
STATUSES = ["bound", "unbound", "invited"]

COMPANY_COLUMNS = ["id", "org_id", "site_id", "name", "created_at", "created_by", "updated_at", "deleted_at"]
CONTACT_COLUMNS = [
    "id",
    "org_id",
    "site_id",
    "name",
    "title",
    "mobile",
    "mobile_norm",
    "email",
    "company_id",
    "member_identity",
    "wechat_bind_status",
    "merged_into_id",
    "created_at",
    "created_by",
    "updated_at",
    "deleted_at",
]


def build_companies(count: int = 100):
    """Return (company rows, {org: [company ids]})."""
    companies: list[dict] = []
    company_ids: dict[uuid.UUID, list[uuid.UUID]] = {ORG_A: [], ORG_B: []}
    for i in range(count):
        org = ORG_A if i % 2 == 0 else ORG_B
        company_id = uuid.uuid4()
        company_ids[org].append(company_id)
        companies.append(
            {
                "id": company_id,
                "org_id": org,
                "site_id": None,
                "name": f"Fictional Company {i:03d}",
                "created_at": BASE,
                "created_by": None,
                "updated_at": BASE,
                "deleted_at": None,
            }
        )
    return companies, company_ids


def build_contacts(rows: int, company_ids: dict[uuid.UUID, list[uuid.UUID]]) -> list[dict]:
    """Return `rows` fictional contacts, split evenly over the two orgs."""
    contacts: list[dict] = []
    for i in range(rows):
        org = ORG_A if i % 2 == 0 else ORG_B
        org_companies = company_ids[org]
        mobile = f"139{i:08d}"
        created = BASE + timedelta(minutes=i)
        contacts.append(
            {
                "id": uuid.uuid4(),
                "org_id": org,
                "site_id": None,
                "name": f"Fictional Contact {i:05d}",
                "title": TITLES[i % len(TITLES)],
                "mobile": mobile,
                "mobile_norm": normalize_mobile(mobile),
                "email": f"user{i:05d}@example.com",
                "company_id": org_companies[i % len(org_companies)],
                "member_identity": IDENTITIES[i % len(IDENTITIES)],
                "wechat_bind_status": STATUSES[i % len(STATUSES)],
                "merged_into_id": None,
                "created_at": created,
                "created_by": None,
                "updated_at": created,
                "deleted_at": None,
            }
        )
    return contacts


def copy_rows(engine, table: str, columns: list[str], rows: list[dict]) -> None:
    """Bulk load with PostgreSQL COPY (a row-at-a-time insert would take minutes)."""
    raw = engine.raw_connection()
    try:
        with raw.cursor() as cursor:
            with cursor.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(tuple(row[column] for column in columns))
        raw.commit()
    finally:
        raw.close()


def seed(engine, rows: int = DEFAULT_ROWS) -> dict:
    """Create the benchmark rows and return their counts."""
    started = time.perf_counter()
    companies, company_ids = build_companies()
    copy_rows(engine, "companies", COMPANY_COLUMNS, companies)
    contacts = build_contacts(rows, company_ids)
    copy_rows(engine, "contacts", CONTACT_COLUMNS, contacts)
    return {
        "companies": len(companies),
        "contacts": len(contacts),
        "seconds": time.perf_counter() - started,
    }


def main() -> int:
    url = normalize_database_url(os.environ.get("CONTACTS_PG_URL", ""))
    if not url.startswith("postgresql"):
        print("CONTACTS_PG_URL must be a PostgreSQL URL (tables must already exist).")
        return 2
    schema = os.environ.get("BENCH_SCHEMA", "s2833")
    rows = int(os.environ.get("BENCH_ROWS", str(DEFAULT_ROWS)))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
    try:
        with engine.connect() as conn:
            exists = conn.execute(text("SELECT to_regclass(:name)"), {"name": "contacts"}).scalar()
        if exists is None:
            print(f"contacts table is missing from schema {schema}; run the Alembic migration first.")
            return 2
        stats = seed(engine, rows)
        print(
            f"SEED_COMPANIES={stats['companies']} SEED_CONTACTS={stats['contacts']} "
            f"SEED_SECONDS={stats['seconds']:.1f}"
        )
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())