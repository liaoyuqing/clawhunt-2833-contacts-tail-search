"""S2-IAM integration stub.

Replace get_principal with the real S2-IAM token verification when that ticket lands.
The endpoint only trusts the org_id resolved here; a client-supplied org_id is never used.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Header, HTTPException, status


@dataclass(frozen=True)
class Principal:
    org_id: uuid.UUID
    user_id: uuid.UUID | None
    role: str


def get_principal(
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    x_role: str = Header(default="member", alias="X-Role"),
) -> Principal:
    if not x_org_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing X-Org-Id (S2-IAM stub)")
    try:
        org_id = uuid.UUID(x_org_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid X-Org-Id") from exc
    user_id: uuid.UUID | None = None
    if x_user_id:
        try:
            user_id = uuid.UUID(x_user_id)
        except ValueError:
            user_id = None
    return Principal(org_id=org_id, user_id=user_id, role=x_role)
