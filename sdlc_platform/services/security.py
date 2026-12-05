"""Sensitive-data guards.

`redact_sensitive` runs on everything that is indexed into knowledge or
stored from uploads, so real customer identifiers never reach the vector
store or an LLM prompt. `scrub_secrets` runs on log messages.
"""
import re
from typing import Tuple

_PATTERNS = [
    ("PAN", re.compile(r"\b[A-Z]{3}[ABCFGHLJPTK][A-Z]\d{4}[A-Z]\b")),
    ("AADHAAR", re.compile(r"\b[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}\b")),
    ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")),
    ("SECRET", re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token)\b\s*[:=]\s*\S+")),
    ("AWS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("API_TOKEN", re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,}|ghp_[A-Za-z0-9]{30,}|ATATT[A-Za-z0-9_\-=]{20,})\b")),
]
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_BANK_ACCOUNT = re.compile(r"(?i)\b(?:a/?c|account)(?:\s*(?:no|number|#))?\s*[:.-]?\s*\d{9,18}\b")


def _luhn_ok(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact_sensitive(text: str) -> Tuple[str, int]:
    """Returns (redacted_text, number_of_redactions)."""
    if not text:
        return text, 0
    count = 0

    def sub(label):
        def _replace(_match):
            nonlocal count
            count += 1
            return f"[REDACTED:{label}]"
        return _replace

    text = _BANK_ACCOUNT.sub(sub("BANK_ACCOUNT"), text)

    def card(match):
        nonlocal count
        if _luhn_ok(match.group(0)):
            count += 1
            return "[REDACTED:CARD]"
        return match.group(0)

    text = _CARD.sub(card, text)
    for label, pattern in _PATTERNS:
        text = pattern.sub(sub(label), text)
    return text, count


def scrub_secrets(text: str) -> str:
    if not text:
        return text
    for label in ("SECRET", "AWS_KEY", "API_TOKEN"):
        pattern = dict(_PATTERNS)[label]
        text = pattern.sub(f"[REDACTED:{label}]", text)
    return text
