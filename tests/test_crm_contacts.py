"""Acceptance tests for GET /api/crm/contacts (order #2833).

AC1 - the four q branches (mobile tail, e-mail, full mobile, name) each have cases.
AC2 - no plaintext mobile number or e-mail address appears anywhere in the response.
AC3 - covered by scripts/bench_pg.py against PostgreSQL 16 (50,000 rows,
      expression index EXPLAIN hit and p95 gate); tests/reports/ac3-tail-index-perf.txt
      holds the machine summary of that run.

By default the suite runs on an in-memory SQLite database, so `pytest` needs no
service. Setting `CRM_TEST_DATABASE_URL` to a PostgreSQL URL switches the
fixtures (tests/conftest.py) to PostgreSQL 16: `alembic upgrade head` runs
first, then the suite asserts server_version 16.x, pg_trgm, alembic head and
the `right(mobile, 4)` expression index before executing the same cases.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import BASE, COMPANY_OP, COMPANY_QA, ORG_A, ORG_B, USER_A
from tests.guards import EMAIL_RE, plaintext_hits

LIST_URL = "/api/crm/contacts"

ITEM_FIELDS = {
    "id",
    "name",
    "title",
    "company_id",
    "company_name",
    "member_identity",
    "wechat_bind_status",
    "mobile_masked",
    "email_masked",
    "updated_at",
}
MOBILE_MASK_RE = re.compile(r"^\d{3}\*{4}\d{4}$")
EMAIL_MASK_RE = re.compile(r"^[^@*]\*{4}@[a-z0-9.-]+\.[a-z]{2,}$")


def get(client: TestClient, headers, **params):
    response = client.get(LIST_URL, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def names(body) -> list[str]:
    return [item["name"] for item in body["items"]]


# ---------------------------------------------------------------------------
# AC1: q branch 1 - 4-digit mobile tail
# ---------------------------------------------------------------------------


def test_branch_tail4_matches_suffix_only(client, org_headers):
    body = get(client, org_headers, q="8000")
    assert names(body) == ["Alice Chen"]
    assert body["total"] == 1


def test_branch_tail4_never_scans_the_prefix(client, org_headers):
    # "1380" is the head of Alice's number: the tail branch must not match it.
    assert get(client, org_headers, q="1380")["total"] == 0


def test_branch_tail4_is_scoped_to_the_calling_org(client, org_headers, seeded):
    # Erin Sun holds the same tail in another org and must not leak into ORG_A.
    assert names(get(client, org_headers, q="8000")) == ["Alice Chen"]
    other = {"X-Org-Id": str(ORG_B), "X-User-Id": str(USER_A), "X-Role": "member"}
    assert names(get(client, other, q="8000")) == ["Erin Sun"]


# ---------------------------------------------------------------------------
# AC1: q branch 2 - e-mail exact match, case folded
# ---------------------------------------------------------------------------


def test_branch_email_is_case_insensitive_exact(client, org_headers):
    body = get(client, org_headers, q="ALICE@EXAMPLE.COM")
    assert names(body) == ["Alice Chen"]


def test_branch_email_requires_the_whole_address(client, org_headers):
    assert get(client, org_headers, q="alice@example")["total"] == 0
    assert get(client, org_headers, q="@example.com")["total"] == 0


# ---------------------------------------------------------------------------
# AC1: q branch 3 - full mobile number, normalized before the exact match
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "keyword",
    ["13800008000", "+86 138-0000-8000", "138 0000 8000", " 13800008000 "],
)
def test_branch_full_mobile_is_normalized_then_matched(client, org_headers, keyword):
    body = get(client, org_headers, q=keyword)
    assert names(body) == ["Alice Chen"]
    assert body["total"] == 1


def test_branch_full_mobile_unknown_number_returns_nothing(client, org_headers):
    assert get(client, org_headers, q="13900000000")["total"] == 0


def test_branch_ten_digit_keyword_falls_to_the_name_branch(client, org_headers):
    # 10 digits is below the >= 11 full-mobile threshold, so it is a name keyword.
    assert get(client, org_headers, q="1380000800")["total"] == 0


def test_branch_five_digit_keyword_does_not_scan_mobiles(client, org_headers):
    assert get(client, org_headers, q="08000")["total"] == 0


# ---------------------------------------------------------------------------
# AC1: q branch 4 - name similarity (pg_trgm on PostgreSQL, ILIKE fallback here)
# ---------------------------------------------------------------------------


def test_branch_name_similarity_latin(client, org_headers, pg_backend):
    matched = names(get(client, org_headers, q="Alicia"))
    assert "Alicia Gomez" in matched
    # pg_trgm scores "Alice Chen" 0.286 against "Alicia" (>= the 0.25 floor), so PostgreSQL
    # also returns it; the SQLite ILIKE fallback only returns the substring match.
    assert set(matched) <= {"Alice Chen", "Alicia Gomez"}
    if pg_backend is not None:
        assert matched == ["Alice Chen", "Alicia Gomez"]
    else:
        assert matched == ["Alicia Gomez"]


def test_branch_name_similarity_chinese(client, org_headers):
    assert names(get(client, org_headers, q="张伟")) == ["张伟"]
    assert names(get(client, org_headers, q="张")) == ["张伟"]


def test_branch_blank_keyword_returns_the_unfiltered_list(client, org_headers):
    body = get(client, org_headers, q="   ")
    assert body["total"] == 5
    assert len(body["items"]) == 5


# ---------------------------------------------------------------------------
# AC2: masking - no plaintext mobile number or e-mail in any response item
# ---------------------------------------------------------------------------


def test_every_list_item_is_masked(client, org_headers):
    body = get(client, org_headers, page_size=100)
    assert len(body["items"]) == 5
    for item in body["items"]:
        assert set(item) == ITEM_FIELDS
        if item["mobile_masked"] is not None:
            assert MOBILE_MASK_RE.match(item["mobile_masked"]), item
        if item["email_masked"] is not None:
            assert EMAIL_MASK_RE.match(item["email_masked"]), item
    payload = json.dumps(body, ensure_ascii=False)
    assert plaintext_hits(payload) == [], payload


def test_known_plaintext_values_are_absent_from_the_payload(client, org_headers):
    payload = json.dumps(get(client, org_headers, page_size=100), ensure_ascii=False).lower()
    for raw in (
        "13800008000",
        "13600002222",
        "13100001234",
        "alice@example.com",
        "alicia@example.net",
        "zhang.wei@example.org",
    ):
        assert raw not in payload, raw


def test_seed_really_contains_the_plaintext_values(client, org_headers, seeded):
    # Reverse control: the payload is empty of plaintext only because masking ran,
    # not because the fixture happened to be empty.
    from sqlalchemy import select
    from sqlalchemy.orm import Session as OrmSession

    from app.models import Contact

    with OrmSession(seeded["engine"]) as session:
        mobiles = [row for row in session.scalars(select(Contact.mobile)) if row]
        emails = [row for row in session.scalars(select(Contact.email)) if row]
    assert "13800008000" in mobiles and "13100001234" in mobiles
    assert "Alice@Example.com" in emails


def test_missing_contact_values_stay_null(client, org_headers):
    body = get(client, org_headers, q="Frank")
    item = body["items"][0]
    assert item["mobile_masked"] is None and item["email_masked"] is None


@pytest.mark.parametrize("role", ["member", "admin", "owner", "guest"])
def test_every_role_receives_only_masked_values(seeded, role):
    headers = {"X-Org-Id": str(ORG_A), "X-User-Id": str(USER_A), "X-Role": role}
    with TestClient(create_app(engine=seeded["engine"])) as role_client:
        payload = json.dumps(get(role_client, headers, page_size=100), ensure_ascii=False)
    assert plaintext_hits(payload) == [], payload


def test_guard_flags_plaintext_reverse_control():
    # The regex guard must be able to fail; otherwise the AC2 assertion is vacuous.
    leaky = json.dumps({"mobile": "13800008000", "email": "alice@example.com"})
    hits = plaintext_hits(leaky)
    assert "13800008000" in hits
    assert "alice@example.com" in hits


def test_guard_accepts_the_masked_forms():
    masked = json.dumps({"mobile": "138****8000", "email": "A****@example.com"})
    assert plaintext_hits(masked) == []
    assert EMAIL_RE.findall(masked) == []


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


def test_filter_company_id(client, org_headers):
    body = get(client, org_headers, company_id=str(COMPANY_QA))
    assert set(names(body)) == {"Alice Chen", "Alicia Gomez", "张伟"}


def test_filter_member_identity_accepts_multiple_values(client, org_headers):
    body = get(
        client,
        org_headers,
        member_identity=["guest", "enterprise_member"],
    )
    assert set(names(body)) == {"Alice Chen", "Frank Xu", "张伟"}


def test_filter_wechat_bind_status_accepts_multiple_values(client, org_headers):
    body = get(client, org_headers, wechat_bind_status=["unbound", "invited"])
    assert set(names(body)) == {"Alicia Gomez", "Bob Li", "Frank Xu"}


def test_filter_has_wechat_true_equals_bound(client, org_headers):
    bound = get(client, org_headers, wechat_bind_status="bound")
    flag = get(client, org_headers, has_wechat="true")
    assert set(names(flag)) == set(names(bound)) == {"Alice Chen", "张伟"}


def test_filter_has_wechat_false_excludes_bound(client, org_headers):
    body = get(client, org_headers, has_wechat="false")
    assert set(names(body)) == {"Alicia Gomez", "Bob Li", "Frank Xu"}


def test_filter_title_keyword(client, org_headers):
    assert names(get(client, org_headers, title_kw="招商")) == ["Alice Chen"]


def test_filter_created_range_includes_both_endpoints(client, org_headers):
    body = get(
        client,
        org_headers,
        created_from=(BASE + timedelta(days=4)).isoformat(),
        created_to=(BASE + timedelta(days=5)).isoformat(),
    )
    assert set(names(body)) == {"Alice Chen", "Alicia Gomez"}


def test_filter_created_range_inverted_is_422(client, org_headers):
    response = client.get(
        LIST_URL,
        params={
            "created_from": (BASE + timedelta(days=5)).isoformat(),
            "created_to": (BASE + timedelta(days=4)).isoformat(),
        },
        headers=org_headers,
    )
    assert response.status_code == 422


def test_soft_deleted_and_merged_contacts_never_appear(client, org_headers):
    body = get(client, org_headers, page_size=100)
    listed = set(names(body))
    assert "Carol Wang" not in listed  # merged_into_id set
    assert "Dave Zhao" not in listed  # deleted_at set
    assert body["total"] == 5


def test_other_org_contacts_never_appear(client, org_headers):
    assert "Erin Sun" not in set(names(get(client, org_headers, page_size=100)))


def test_keyword_and_company_filter_combine_with_and(client, org_headers):
    hit = get(client, org_headers, q="8000", company_id=str(COMPANY_QA))
    miss = get(client, org_headers, q="8000", company_id=str(COMPANY_OP))
    assert names(hit) == ["Alice Chen"]
    assert miss["total"] == 0


# ---------------------------------------------------------------------------
# Sort whitelist
# ---------------------------------------------------------------------------


def test_default_sort_is_updated_at_desc(client, org_headers):
    body = get(client, org_headers, page_size=100)
    assert names(body)[0] == "Alice Chen"
    stamps = [item["updated_at"] for item in body["items"]]
    assert stamps == sorted(stamps, reverse=True)


def test_sort_by_name(client, org_headers):
    body = get(client, org_headers, sort="name", page_size=100)
    assert names(body)[:4] == ["Alice Chen", "Alicia Gomez", "Bob Li", "Frank Xu"]
    assert "张伟" in names(body)


def test_sort_by_company_name(client, org_headers):
    body = get(client, org_headers, sort="company_name", page_size=100)
    joined = [item["company_name"] for item in body["items"] if item["company_name"]]
    assert joined == sorted(joined)
    assert set(joined) == {"澄海运营中心", "青禾科技有限公司"}


def test_sort_outside_the_whitelist_is_422(client, org_headers):
    response = client.get(LIST_URL, params={"sort": "created_at"}, headers=org_headers)
    assert response.status_code == 422


def test_company_name_is_joined_into_the_item(client, org_headers):
    item = get(client, org_headers, q="8000")["items"][0]
    assert item["company_id"] == str(COMPANY_QA)
    assert item["company_name"] == "青禾科技有限公司"


# ---------------------------------------------------------------------------
# Pagination and the IAM stub boundary
# ---------------------------------------------------------------------------


def test_default_page_size_is_20(client, org_headers):
    body = get(client, org_headers)
    assert body["page"] == 1 and body["page_size"] == 20
    assert body["total"] == 5 and len(body["items"]) == 5


def test_page_size_is_applied_and_pages_do_not_overlap(client, org_headers):
    first = get(client, org_headers, page=1, page_size=2)
    second = get(client, org_headers, page=2, page_size=2)
    assert len(first["items"]) == 2 and len(second["items"]) == 2
    assert first["total"] == second["total"] == 5
    assert {item["id"] for item in first["items"]}.isdisjoint({item["id"] for item in second["items"]})


def test_page_beyond_the_last_returns_no_items_but_keeps_total(client, org_headers):
    body = get(client, org_headers, page=9, page_size=20)
    assert body["items"] == [] and body["total"] == 5


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 0}, {"page_size": 101}])
def test_page_and_page_size_bounds_are_422(client, org_headers, params):
    assert client.get(LIST_URL, params=params, headers=org_headers).status_code == 422


def test_missing_org_header_is_401(seeded):
    with TestClient(create_app(engine=seeded["engine"])) as bare:
        assert bare.get(LIST_URL).status_code == 401


def test_malformed_org_header_is_401(seeded):
    headers = {"X-Org-Id": "not-a-uuid", "X-User-Id": str(USER_A), "X-Role": "member"}
    with TestClient(create_app(engine=seeded["engine"])) as bare:
        assert bare.get(LIST_URL, headers=headers).status_code == 401


def test_healthz(client, org_headers):
    assert client.get("/healthz").json()["status"] == "ok"


def test_postgres_trgm_similarity_and_tail_expression_index(client, org_headers, seeded, pg_backend):
    """PostgreSQL 16 only: a typo is matched by pg_trgm (not by ILIKE), and the
    tail-number predicate is served by the right(mobile, 4) expression index."""
    if pg_backend is None:
        pytest.skip("PostgreSQL 16 backend only (set CRM_TEST_DATABASE_URL)")
    body = get(client, org_headers, q="Alicia Gomze")
    assert "Alicia Gomez" in names(body)
    # "Alicia Gomze" is not a substring of "Alicia Gomez", so ILIKE alone cannot match it.
    assert "Alicia Gomze" not in "Alicia Gomez"

    from sqlalchemy import text
    from sqlalchemy.dialects import postgresql

    from app.queries import ContactFilters, build_select

    with seeded["engine"].connect() as conn:
        similarity, ilike_hit = conn.execute(
            text("SELECT similarity('Alicia Gomez', 'Alicia Gomze'), ('Alicia Gomez' ILIKE '%Alicia Gomze%')")
        ).one()
    assert similarity >= 0.25
    assert ilike_hit is False

    # A near-empty table makes the planner pick any cheap index; seed the same
    # fictional contacts the benchmark uses so the planner chooses the expression
    # index on cost, without forcing enable_seqscan/enable_indexscan off.
    from tests.load_5w_contacts import seed as seed_fictional

    stats = seed_fictional(seeded["engine"], 8000)
    assert stats["contacts"] == 8000
    with seeded["engine"].begin() as conn:
        conn.execute(text("ANALYZE contacts"))
        conn.execute(text("ANALYZE companies"))

    sql = str(
        build_select(ORG_A, ContactFilters(q="8000"), "postgresql").compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    with seeded["engine"].connect() as conn:
        plan = "\n".join(str(row[0]) for row in conn.execute(text("EXPLAIN " + sql)).all())
    assert "Index Scan using ix_contacts_mobile_right4" in plan
    assert "Index Cond" in plan
    assert "'8000'" in plan and "right" in plan.lower()
