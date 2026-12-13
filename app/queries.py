"""Contact list query building: filters, q keyword routing and sort whitelist."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, and_, false, func, or_, select

from .models import Company, Contact
from .phone import is_mobile_like, normalize_mobile

SORT_WHITELIST = ("name", "-updated_at", "company_name")
DEFAULT_SORT = "-updated_at"
SUFFIX_INDEX_NAME = "ix_contacts_mobile_right4"
TRGM_INDEX_NAME = "ix_contacts_name_trgm"
TRGM_SIMILARITY_FLOOR = 0.25


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def is_tail4(value: str) -> bool:
    return re.fullmatch(r"\d{4}", value.strip()) is not None


def is_email_keyword(value: str) -> bool:
    return "@" in value


def mobile_tail_expression(dialect: str):
    """right(mobile, 4) on PostgreSQL (the expression index target); substr on SQLite.

    SQLite has no right(); substr(mobile, -4) is the same value, which keeps the
    pytest suite runnable without PostgreSQL. The PostgreSQL path is what the
    expression index in the Alembic migration covers.
    """
    if dialect == "postgresql":
        return func.right(Contact.mobile, 4)
    return func.substr(Contact.mobile, -4)


def q_condition(keyword: str, dialect: str):
    """Route the keyword through the four documented branches.

    1. exactly 4 digits            -> mobile tail match (suffix only, never a prefix scan)
    2. contains @                  -> lowercase email exact match
    3. starts with + or a digit,
       length >= 11                -> normalize, then exact mobile match
    4. anything else               -> pg_trgm similarity on name (ILIKE fallback on SQLite)
    """
    value = keyword.strip()
    if not value:
        return None
    if is_tail4(value):
        return mobile_tail_expression(dialect) == value
    if is_email_keyword(value):
        return func.lower(Contact.email) == value.lower()
    if is_mobile_like(value):
        normalized = normalize_mobile(value)
        if not normalized:
            return None
        return Contact.mobile_norm == normalized
    escaped = _escape_like(value)
    pattern = f"%{escaped}%"
    if dialect == "postgresql":
        return or_(
            Contact.name.op("%")(value),
            func.similarity(Contact.name, value) >= TRGM_SIMILARITY_FLOOR,
            Contact.name.ilike(pattern, escape="\\"),
        )
    return Contact.name.ilike(pattern, escape="\\")


@dataclass
class ContactFilters:
    company_id: uuid.UUID | None = None
    member_identity: list[str] | None = None
    wechat_bind_status: list[str] | None = None
    has_wechat: bool | None = None
    title_kw: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    q: str | None = None

    def conditions(self, org_id: uuid.UUID, dialect: str) -> list:
        clauses = [
            Contact.org_id == org_id,
            Contact.deleted_at.is_(None),
            Contact.merged_into_id.is_(None),
        ]
        if self.company_id is not None:
            clauses.append(Contact.company_id == self.company_id)
        if self.member_identity:
            clauses.append(Contact.member_identity.in_(self.member_identity))
        statuses = list(self.wechat_bind_status or [])
        if self.has_wechat is True:
            # has_wechat=true is equivalent to wechat_bind_status=bound; an explicit
            # status list intersects with it instead of widening it.
            statuses = [s for s in statuses if s == "bound"] if statuses else ["bound"]
            if not statuses:
                clauses.append(false())
        if statuses:
            clauses.append(Contact.wechat_bind_status.in_(statuses))
        if self.has_wechat is False:
            clauses.append(or_(Contact.wechat_bind_status.is_(None), Contact.wechat_bind_status != "bound"))
        if self.title_kw:
            clauses.append(Contact.title.ilike(f"%{_escape_like(self.title_kw.strip())}%", escape="\\"))
        if self.created_from is not None:
            clauses.append(Contact.created_at >= self.created_from)
        if self.created_to is not None:
            clauses.append(Contact.created_at <= self.created_to)
        if self.q:
            clause = q_condition(self.q, dialect)
            if clause is not None:
                clauses.append(clause)
        return clauses


def build_count(org_id: uuid.UUID, filters: ContactFilters, dialect: str) -> Select:
    return select(func.count(Contact.id)).where(*filters.conditions(org_id, dialect))


def apply_sort(stmt: Select, sort: str) -> Select:
    if sort == "name":
        return stmt.order_by(Contact.name.asc(), Contact.id.asc())
    if sort == "company_name":
        return stmt.order_by(Company.name.asc(), Contact.id.asc())
    return stmt.order_by(Contact.updated_at.desc(), Contact.id.asc())


def build_select(
    org_id: uuid.UUID,
    filters: ContactFilters,
    dialect: str,
    sort: str = DEFAULT_SORT,
    page: int = 1,
    page_size: int = 20,
) -> Select:
    stmt = (
        select(Contact, Company.name.label("company_name"))
        .outerjoin(
            Company,
            and_(Contact.company_id == Company.id, Company.org_id == Contact.org_id),
        )
        .where(*filters.conditions(org_id, dialect))
    )
    stmt = apply_sort(stmt, sort)
    return stmt.offset((page - 1) * page_size).limit(page_size)
