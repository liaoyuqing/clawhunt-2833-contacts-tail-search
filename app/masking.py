"""Masking helpers. Plaintext contact values never leave the list endpoint."""

from __future__ import annotations

import re

from .phone import normalize_mobile

MOBILE_MASK = "****"
EMAIL_MASK = "****"


def mask_mobile(raw: str | None) -> str | None:
    """Keep the first 3 and last 4 digits, mask the middle four with ****."""
    if not raw:
        return None
    normalized = normalize_mobile(raw)
    digits = re.sub(r"\D", "", normalized or "")
    if len(digits) < 7:
        return MOBILE_MASK
    return f"{digits[:3]}{MOBILE_MASK}{digits[-4:]}"


def mask_email(raw: str | None) -> str | None:
    """Keep only the first local-part character and the domain after @."""
    if not raw:
        return None
    value = raw.strip()
    if "@" not in value:
        return MOBILE_MASK
    local, _, domain = value.partition("@")
    first = local[:1]
    if not first:
        return f"{EMAIL_MASK}@{domain.lower()}"
    return f"{first}{EMAIL_MASK}@{domain.lower()}"
