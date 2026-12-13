"""Shared fixtures: in-memory SQLite schema, deterministic fictional seed data."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.models import Base, Company, Contact
from app.phone import normalize_mobile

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


@pytest.fixture()
def engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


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