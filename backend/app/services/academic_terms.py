"""Canonical academic-term normalization shared by admin and retrieval flows."""

import re

MONTH_YEAR_PATTERN = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\s+(\d{4})\b",
    re.IGNORECASE,
)

_MONTH_NAMES = {
    "jan": "January",
    "feb": "February",
    "mar": "March",
    "apr": "April",
    "may": "May",
    "jun": "June",
    "jul": "July",
    "aug": "August",
    "sep": "September",
    "oct": "October",
    "nov": "November",
    "dec": "December",
}


def normalize_academic_term(value: str) -> str:
    """Collapse whitespace and canonicalize General and recognized month-year terms."""
    normalized = re.sub(r"\s+", " ", value.strip())
    if normalized.casefold() == "general":
        return "General"

    match = MONTH_YEAR_PATTERN.fullmatch(normalized)
    if match:
        month = _MONTH_NAMES[match.group(1)[:3].lower()]
        return f"{month} {match.group(2)}"
    return normalized
