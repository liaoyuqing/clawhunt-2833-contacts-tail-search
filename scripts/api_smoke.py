"""Smoke-run the four q branches through the HTTP endpoint on a temp SQLite DB.

Prints one line per request plus a guard check proving no plaintext PII leaks.
"""

from __future__ import annotations

import json
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.main import create_app
from app.models import Base, Company, Contact
from app.phone import normalize_mobile
from tests.guards import plaintext_hits

ORG = uuid.UUID("a1111111-1111-4111-8111-111111111111")
COMPANY = uuid.UUID("d4444444-4444-4444-8444-444444444441")
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="contacts-smoke-")) / "smoke.db"
    engine = create_engine(f"sqlite+pysqlite:///{tmp}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id=COMPANY, org_id=ORG, name="Fictional Member Company", created_at=BASE, updated_at=BASE))
        session.flush()
        session.add_all(
            [
                Contact(
                    org_id=ORG,
                    name="Alice Chen",
                    title="招商总监",
                    mobile="13800008000",
                    mobile_norm=normalize_mobile("13800008000"),
                    email="Alice@Example.com",
                    company_id=COMPANY,
                    member_identity="enterprise_member",
                    wechat_bind_status="bound",
                    created_at=BASE,
                    updated_at=BASE,
                ),
                Contact(
                    org_id=ORG,
                    name="Alicia Gomez",
                    title="市场经理",
                    mobile="13600002222",
                    mobile_norm=normalize_mobile("13600002222"),
                    email="alicia@example.net",
                    company_id=COMPANY,
                    member_identity="individual_member",
                    wechat_bind_status="unbound",
                    created_at=BASE,
                    updated_at=BASE,
                ),
            ]
        )
        session.commit()

    app = create_app(engine=engine)
    headers = {"X-Org-Id": str(ORG)}
    cases = [
        ("tail-4-digits", {"q": "8000"}),
        ("email", {"q": "ALICE@EXAMPLE.COM"}),
        ("full-mobile", {"q": "+86 138-0000-8000"}),
        ("name", {"q": "Alicia"}),
        ("anti-prefix", {"q": "1380"}),
        ("sort-not-whitelisted", {"sort": "mobile"}),
        ("page-size-too-large", {"page_size": 101}),
    ]
    failures = 0
    leaks = 0
    with TestClient(app) as client:
        for label, params in cases:
            response = client.get("/api/crm/contacts", params=params, headers=headers)
            body = response.json()
            names = [item["name"] for item in body.get("items", [])] if response.status_code == 200 else []
            print(f"CASE={label} STATUS={response.status_code} TOTAL={body.get('total')} NAMES={json.dumps(names, ensure_ascii=False)}")
            if response.status_code == 200:
                if response.text.find("13800008000") >= 0 or response.text.find("alice@example.com") >= 0:
                    leaks += 1
            elif label in {"sort-not-whitelisted", "page-size-too-large"} and response.status_code != 422:
                failures += 1
            if label == "anti-prefix" and body.get("total") != 0:
                failures += 1

        listing = client.get("/api/crm/contacts", params={"page_size": 100}, headers=headers)
        print("SAMPLE_ITEMS=" + json.dumps(listing.json()["items"], ensure_ascii=False))
        regex_hits = plaintext_hits(listing.text)
        if regex_hits:
            failures += len(regex_hits)
            print("REGEX_HITS=" + json.dumps(regex_hits))
        print(f"PLAINTEXT_LEAK_HITS={leaks}")
        print(f"SMOKE_FAILURES={failures}")
    engine.dispose()
    if failures or leaks:
        print("RESULT: FAIL")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
