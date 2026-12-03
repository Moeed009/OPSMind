"""Sanitisation helpers for text surfaced to the platform Super Admin (errors, probe details)."""
from __future__ import annotations

import re

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*"), "[redacted-jwt]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-~+/=]{6,}"), "Bearer [redacted]"),
    (re.compile(r"\b(?:sk|pk|rk|whsec)_(?:live|test)?_?[A-Za-z0-9]{8,}"), "[redacted-key]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|token|secret|"
            r"client[_-]?secret|password|passwd|authorization|credentials?)\b(\s*[=:]\s*)\S+"
        ),
        r"\1\2[redacted]",
    ),
    (re.compile(r"[A-Za-z0-9_\-+/=]{40,}"), "[redacted-blob]"),
)


def sanitize_text(value: str | None, *, max_len: int = 300) -> str | None:
    """Redact credential-looking substrings and truncate. Returns None for empty input."""
    if value is None:
        return None
    text = str(value).replace("\x00", "").strip()
    if not text:
        return None
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def escape_like(term: str) -> str:
    """Escape LIKE/ILIKE wildcards so user input is matched literally (use with escape='\\\\')."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
