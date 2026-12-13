"""Phone normalization shared by writes, query matching and masking."""

from __future__ import annotations

import re


def normalize_mobile(raw: str | None) -> str | None:
    """Strip separators and the +86 country code, keep other country prefixes.

    Examples: "+86 138-0000-8000" -> "13800008000"; "+1 415 555 0100" -> "+14155550100".
    """
    if not raw:
        return None
    value = raw.strip()
    has_plus = value.startswith("+")
    digits = re.sub(r"\D", "", value)
    if not digits:
        return None
    if has_plus and digits.startswith("86") and len(digits) == 13:
        return digits[2:]
    return ("+" if has_plus else "") + digits


def is_mobile_like(value: str) -> bool:
    """True when the keyword is meant as a full mobile number (>= 11 chars, + or digit lead)."""
    stripped = value.strip()
    if len(stripped) < 11 or not stripped:
        return False
    return stripped[:1].isdigit() or stripped.startswith("+")
