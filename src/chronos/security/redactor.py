"""Conservative redaction at the persistence boundary.

Suspicious strings are masked in full: parsing shell syntax to retain fragments
can expose values hidden behind quoting, multiline arguments, or expansions.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"
_SECRET = re.compile(r"key|token|secret|password|passwd|auth|credential", re.IGNORECASE)
_VALUE = re.compile(
    r"\bbearer\s+\S+|\bbasic\s+[a-z0-9+/=]+|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|ASIA)[a-z0-9_-]+|"
    r"\beyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+|"
    r"[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@|"
    r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|"
    r"(?:^|\s)(?:-p|-u|--user|--pass)(?:\s|=|\S)",
    re.IGNORECASE,
)


def is_secret_key(key: str) -> bool:
    return bool(_SECRET.search(key))


def redact_text(value: str) -> str:
    """Fail closed on credential markers, common token formats and URL auth."""
    return REDACTED if _SECRET.search(value) or _VALUE.search(value) else value


def redact(value: Any) -> Any:
    """Recursively redact structured data, including sensitive mapping values."""
    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if is_secret_key(str(key)) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
