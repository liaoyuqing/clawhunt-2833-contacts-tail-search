"""AC3 benchmark against PostgreSQL 16.

What this script proves, in order:

1. the Alembic migration builds the schema and the right(mobile, 4) expression
   index, and a second `upgrade head` is a no-op (migration is idempotent);
2. 50,000 fictional contacts load through COPY (tests/load_5w_contacts.py);
3. EXPLAIN (ANALYZE, BUFFERS) for the 4-digit tail query uses
   ix_contacts_mobile_right4;
4. the same EXPLAIN after dropping the index does *not* use it (reverse
   control), and uses it again after the index is restored;
5. the server-side query Execution Time p95 over 200 runs stays below 150 ms.

HTTP numbers are printed for information only: this run talks to a PostgreSQL
instance over a network tunnel, so the in-process HTTP p95 carries several
tunnel round trips (connection pre-ping, count query, page query). The AC3 p95
gate is the server-side query Execution Time.

Connection string comes from CONTACTS_PG_URL and is never printed. The random
schema (BENCH_SCHEMA, default s2833) is dropped and recreated on every run.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.config import normalize_database_url
from app.main import create_app
from app.queries import SUFFIX_INDEX_NAME, ContactFilters, build_select
from tests.load_5w_contacts import ORG_A, seed

SCHEMA = os.environ.get("BENCH_SCHEMA", "s2833")
ROWS = int(os.environ.get("BENCH_ROWS", "50000"))
TAIL = os.environ.get("BENCH_TAIL", "0428")
SAMPLES = int(os.environ.get("BENCH_SAMPLES", "200"))
THRESHOLD_MS = 150.0
REPORT = ROOT / "tests" / "reports" / "ac3-tail-index-perf.txt"


def fail(message: str) -> None:
    print(f"RESULT: FAIL {message}")
    raise SystemExit(1)


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(p * len(ordered)) - 1))
    return ordered[index]


def run_explain(session: Session, sql: str) -> tuple[str, bool]:
    rows = session.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + sql)).all()
    plan = "\n".join(str(row[0]) for row in rows)
    hit = SUFFIX_INDEX_NAME in plan and ("Index Scan" in plan or "Bitmap Index Scan" in plan)
    return plan, hit


def execution_time(plan: str) -> float:
    for line in plan.splitlines():
        if line.startswith("Execution Time:"):
            return float(line.split(":", 1)[1].strip().split(" ")[0])
    fail("EXPLAIN output had no Execution Time line")
    raise AssertionError("unreachable")


def migrate(url: str) -> None:
    env = dict(os.environ, DATABASE_URL=url, DB_SCHEMA=SCHEMA)
    first = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    print("ALEMBIC_STDOUT=" + " | ".join(line.strip() for line in first.stdout.splitlines() if line.strip()))
    print(f"ALEMBIC_EXIT={first.returncode}")
    if first.returncode != 0:
        print("ALEMBIC_STDERR=" + " | ".join(line.strip() for line in first.stderr.splitlines() if line.strip()))
        fail("alembic upgrade failed")
    second = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    print(f"ALEMBIC_SECOND_RUN_EXIT={second.returncode}")
    if second.returncode != 0 or "Running upgrade" in second.stdout:
        fail("second alembic upgrade was not a no-op (migration is not idempotent)")


def main() -> int:
    url = normalize_database_url(os.environ.get("CONTACTS_PG_URL", ""))
    if not url:
        print("CONTACTS_PG_URL is not set; the benchmark needs PostgreSQL 16.")
        return 2
    if not url.startswith("postgresql"):
        print("CONTACTS_PG_URL must be a PostgreSQL URL.")
        return 2

    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        version = conn.execute(text("SELECT version()")).scalar_one()
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    admin.dispose()
    print(f"PG_VERSION={version.split(',')[0]}")
    print(f"SCHEMA={SCHEMA}")

    migrate(url)

    engine = create_engine(url, connect_args={"options": f"-csearch_path={SCHEMA},public"})
    with engine.connect() as conn:
        indexes = [
            row[0]
            for row in conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = :schema AND tablename = 'contacts' ORDER BY indexname"
                ),
                {"schema": SCHEMA},
            )
        ]
        extension = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'pg_trgm'")).scalar()
    print("EXTENSION_PG_TRGM=" + str(extension))
    print("INDEXES=" + ",".join(indexes))
    if SUFFIX_INDEX_NAME not in indexes:
        fail(f"missing expression index {SUFFIX_INDEX_NAME}")

    stats = seed(engine, ROWS)
    print(f"SEED_ROWS={stats['contacts']} SEED_SECONDS={stats['seconds']:.1f}")

    with engine.connect() as conn:
        conn.execute(text("ANALYZE contacts"))
        conn.execute(text("ANALYZE companies"))
        conn.commit()
        total_rows = conn.execute(text("SELECT count(*) FROM contacts")).scalar_one()
        org_a_rows = conn.execute(
            text("SELECT count(*) FROM contacts WHERE org_id = :org"), {"org": str(ORG_A)}
        ).scalar_one()
        tail_rows = conn.execute(
            text("SELECT count(*) FROM contacts WHERE org_id = :org AND right(mobile, 4) = :tail"),
            {"org": str(ORG_A), "tail": TAIL},
        ).scalar_one()
        index_def = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE schemaname = :schema AND indexname = :name"),
            {"schema": SCHEMA, "name": SUFFIX_INDEX_NAME},
        ).scalar_one()
    print(f"CONTACTS_TOTAL={total_rows} ORG_A={org_a_rows}")
    if total_rows != ROWS:
        fail(f"expected {ROWS} contacts, found {total_rows}")
    if tail_rows == 0:
        fail("tail query matched no rows; pick a tail that exists")

    select_sql = str(
        build_select(ORG_A, ContactFilters(q=TAIL), "postgresql").compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    with Session(engine) as session:
        plan, index_hit = run_explain(session, select_sql)
    print("EXPLAIN_PLAN_BEGIN")
    print(plan)
    print("EXPLAIN_PLAN_END")
    print(f"TAIL_QUERY={TAIL} MATCHED_ROWS={tail_rows}")
    print(f"EXPLAIN_INDEX_HIT={'true' if index_hit else 'false'}")
    if not index_hit:
        fail("EXPLAIN did not use the expression index")

    # Reverse control: without the index the same EXPLAIN must fall back to a scan
    # of the table, which proves the index-hit assertion above can fail.
    with engine.connect() as conn:
        conn.execute(text(f"DROP INDEX {SUFFIX_INDEX_NAME}"))
        conn.commit()
    with Session(engine) as session:
        missing_plan, missing_hit = run_explain(session, select_sql)
    seq_scan = "Seq Scan" in missing_plan
    print(f"REVERSE_CONTROL_NO_INDEX_INDEX_HIT={'true' if missing_hit else 'false'} SEQ_SCAN={'true' if seq_scan else 'false'}")
    if missing_hit or not seq_scan:
        fail("reverse control: the tail query still used an index after it was dropped")
    with engine.connect() as conn:
        conn.execute(text(index_def))
        conn.execute(text("ANALYZE contacts"))
        conn.commit()
    with Session(engine) as session:
        restored_plan, restored_hit = run_explain(session, select_sql)
    print(f"REVERSE_CONTROL_RESTORED_INDEX_HIT={'true' if restored_hit else 'false'}")
    if not restored_hit:
        fail("index hit did not return after the index was recreated")

    db_times: list[float] = []
    with Session(engine) as session:
        for _ in range(SAMPLES):
            rows = session.execute(text("EXPLAIN (ANALYZE) " + select_sql)).all()
            db_times.append(execution_time("\n".join(str(row[0]) for row in rows)))
    db_p95 = percentile(db_times, 0.95)
    print(
        f"DB_SAMPLES={len(db_times)} DB_P50_MS={percentile(db_times, 0.50):.3f} "
        f"DB_P95_MS={db_p95:.3f} DB_MAX_MS={max(db_times):.3f} THRESHOLD_MS={THRESHOLD_MS:.0f}"
    )
    if db_p95 >= THRESHOLD_MS:
        fail(f"database query p95 {db_p95:.3f} ms is not below {THRESHOLD_MS:.0f} ms")

    app = create_app(engine=engine)
    headers = {"X-Org-Id": str(ORG_A)}
    latencies: list[float] = []
    with TestClient(app) as client:
        for _ in range(20):
            warm = client.get("/api/crm/contacts", params={"q": TAIL}, headers=headers)
            if warm.status_code != 200:
                fail(f"warmup request returned {warm.status_code}")
        for _ in range(SAMPLES):
            started = time.perf_counter()
            response = client.get("/api/crm/contacts", params={"q": TAIL}, headers=headers)
            latencies.append((time.perf_counter() - started) * 1000.0)
            if response.status_code != 200:
                fail(f"request returned {response.status_code}")
            if response.json()["total"] != tail_rows:
                fail("HTTP total does not match the direct SQL count")
            if response.json()["items"][0]["mobile_masked"].find("*") < 0:
                fail("HTTP item was not masked")
    http_p95 = percentile(latencies, 0.95)
    print(
        f"HTTP_SAMPLES={len(latencies)} HTTP_INFO_P50_MS={percentile(latencies, 0.50):.2f} "
        f"HTTP_INFO_P95_MS={http_p95:.2f} HTTP_INFO_MAX_MS={max(latencies):.2f} "
        "NOTE=http-numbers-include-tunnel-round-trips"
    )

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(
        "\n".join(
            [
                "ORDER=2833 AC=AC3",
                f"PG_VERSION={version.split(',')[0]}",
                f"SCHEMA={SCHEMA}",
                f"ALEMBIC_SECOND_RUN_EXIT=0",
                f"ROWS={total_rows}",
                f"TAIL_QUERY={TAIL} MATCHED_ROWS={tail_rows}",
                f"EXPLAIN_INDEX_HIT={'true' if restored_hit else 'false'}",
                f"REVERSE_CONTROL_NO_INDEX_INDEX_HIT={'true' if missing_hit else 'false'}",
                f"QUERY_SAMPLES={len(db_times)} QUERY_P95_MS={db_p95:.3f} QUERY_THRESHOLD_MS={THRESHOLD_MS:.0f}",
                f"HTTP_INFO_P95_MS={http_p95:.2f}",
                "RESULT=PASS",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"REPORT_PATH={REPORT.relative_to(ROOT)}")
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())