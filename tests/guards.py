"""Regex guards used by the masking tests.

Kept in one place so the tests assert on the same patterns that the
reverse-control test proves are able to fail.
"""

from __future__ import annotations

import re

# Mainland-China mobile in plaintext form (optionally with +86).
CN_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86)?1[3-9]\d{9}(?!\d)")
# Ordinary e-mail address with a non-empty local part.
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def plaintext_hits(payload: str) -> list[str]:
    return CN_MOBILE_RE.findall(payload) + EMAIL_RE.findall(payload)
