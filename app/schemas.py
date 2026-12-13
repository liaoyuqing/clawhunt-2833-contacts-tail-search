"""Response models. Only masked contact values are exposed."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ContactListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    title: str | None = None
    company_id: uuid.UUID | None = None
    company_name: str | None = None
    member_identity: str | None = None
    wechat_bind_status: str | None = None
    mobile_masked: str | None = None
    email_masked: str | None = None
    updated_at: datetime


class ContactListResponse(BaseModel):
    items: list[ContactListItem]
    total: int
    page: int
    page_size: int
