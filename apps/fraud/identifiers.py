"""Identifier conventions for the supported fraud dataset."""

from __future__ import annotations

import re

_CUSTOMER_ID = re.compile(r"\bC\d{4}\b", re.IGNORECASE)
_IDENTIFIER_TOKEN = re.compile(r"\b(?:[A-Z]{1,2}\d+)\b", re.IGNORECASE)


def extract_customer_ids(query: str, supplied: str | None = None) -> list[str]:
    """Return supported customer IDs in request order, without duplicates."""
    identifiers = [match.upper() for match in _CUSTOMER_ID.findall(query)]
    if supplied and _CUSTOMER_ID.fullmatch(supplied.strip()):
        identifiers.insert(0, supplied.strip().upper())
    return list(dict.fromkeys(identifiers))


def extract_unsupported_identifiers(
    query: str,
    supplied: str | None = None,
) -> list[str]:
    """Return identifier-shaped tokens that are not customer IDs."""
    tokens = [match.upper() for match in _IDENTIFIER_TOKEN.findall(query)]
    if supplied and _IDENTIFIER_TOKEN.fullmatch(supplied.strip()):
        tokens.insert(0, supplied.strip().upper())
    return list(dict.fromkeys(
        token for token in tokens if _CUSTOMER_ID.fullmatch(token) is None
    ))


def is_customer_id(value: str) -> bool:
    """Check the supported customer identifier format."""
    return bool(_CUSTOMER_ID.fullmatch(value.strip()))
