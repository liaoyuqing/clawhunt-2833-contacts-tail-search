"""GET /api/crm/contacts: filtered, paginated, masked contact list."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..iam import Principal, get_principal
from ..masking import mask_email, mask_mobile
from ..models import Contact
from ..queries import (
    DEFAULT_SORT,
    SORT_WHITELIST,
    ContactFilters,
    build_count,
    build_select,
)
from ..schemas import ContactListItem, ContactListResponse

router = APIRouter(prefix="/api/crm", tags=["crm"])


def get_session(request: Request):
    engine = request.app.state.engine
    with Session(engine) as session:
        yield session


@router.get(
    "/contacts",
    response_model=ContactListResponse,
    responses={422: {"description": "Invalid sort, page, or filter value"}},
)
def list_contacts(
    principal: Principal = Depends(get_principal),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    company_id: uuid.UUID | None = Query(default=None),
    member_identity: list[str] | None = Query(default=None),
    wechat_bind_status: list[str] | None = Query(default=None),
    has_wechat: bool | None = Query(default=None),
    title_kw: str | None = Query(default=None),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
    q: str | None = Query(default=None, max_length=254),
    sort: str = Query(default=DEFAULT_SORT),
    session: Session = Depends(get_session),
) -> ContactListResponse:
    if sort not in SORT_WHITELIST:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[
                {
                    "loc": ["query", "sort"],
                    "msg": "sort must be one of: " + ", ".join(SORT_WHITELIST),
                    "type": "value_error.sort",
                }
            ],
        )
    if created_from and created_to and created_from > created_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[{"loc": ["query", "created_to"], "msg": "created_to must be >= created_from", "type": "value_error"}],
        )

    filters = ContactFilters(
        company_id=company_id,
        member_identity=member_identity,
        wechat_bind_status=wechat_bind_status,
        has_wechat=has_wechat,
        title_kw=title_kw,
        created_from=created_from,
        created_to=created_to,
        q=q,
    )
    dialect = session.get_bind().dialect.name
    total = int(session.scalar(build_count(principal.org_id, filters, dialect)) or 0)
    rows = session.execute(build_select(principal.org_id, filters, dialect, sort, page, page_size)).all()

    items = [
        ContactListItem(
            id=contact.id,
            name=contact.name,
            title=contact.title,
            company_id=contact.company_id,
            company_name=company_name,
            member_identity=contact.member_identity,
            wechat_bind_status=contact.wechat_bind_status,
            mobile_masked=mask_mobile(contact.mobile),
            email_masked=mask_email(contact.email),
            updated_at=contact.updated_at,
        )
        for contact, company_name in rows
    ]
    return ContactListResponse(items=items, total=total, page=page, page_size=page_size)
