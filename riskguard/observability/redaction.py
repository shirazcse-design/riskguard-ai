"""Redaction applied before anything is logged, traced or audited."""

from __future__ import annotations

import hashlib
import re
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_KEY = re.compile(
    r"(secret|password|passwd|token|api[_-]?key|authorization|credential|private[_-]?key|"
    r"connection[_-]?string|account[_-]?key)",
    re.IGNORECASE,
)

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b[sp]k-lf-[A-Za-z0-9\-]{8,}"),  # Langfuse keys
    re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),  # JWT
    re.compile(r"AccountKey=[^;\s]+", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(secret|password|token|api[_-]?key)\b(\s*[:=]\s*)(['\"]?)[^\s'\",;]{4,}\3"),
    # Personal data. Phone numbers need separators, so IDs, dates and hashes are left alone.
    re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<![\w-])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])"),
    re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])"),  # US SSN format
)


def redact_text(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


# Numeric usage metrics whose key happens to contain "token". Other numbers under
# sensitive keys (e.g. a numeric password) are still redacted.
_USAGE_METRIC_KEY = re.compile(r"(tokens|_count|_ms|_seconds)$", re.IGNORECASE)


def _is_sensitive(key: Any, item: Any) -> bool:
    if not (isinstance(key, str) and _SENSITIVE_KEY.search(key)):
        return False
    if isinstance(item, bool) or item is None:
        return False  # cannot carry a secret
    if isinstance(item, int | float):
        return not _USAGE_METRIC_KEY.search(key)
    return True  # strings and containers are redacted whole


def redact(value: Any) -> Any:
    """Recursively redact strings and secret-capable values stored under sensitive keys."""
    if isinstance(value, dict):
        return {
            key: REDACTED if _is_sensitive(key, item) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return type(value)(redact(item) for item in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


def content_ref(text: str) -> dict[str, Any]:
    """Reference to untrusted or bulky content for traces: hash and size, never the text."""
    return {"sha256": hashlib.sha256(text.encode()).hexdigest(), "chars": len(text)}
