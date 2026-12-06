"""Bounded, conservative parsing of observer-grade judge replies."""
import json
import re

MAX_REPLY_CHARS = 65536


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("non-finite JSON number")


def parse_object(raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_REPLY_CHARS:
        return None
    text = raw.strip()
    if text.startswith("\x60\x60\x60"):
        text = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", text, flags=re.I)
    decoder = json.JSONDecoder(object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    try:
        data = decoder.decode(text)
    except (TypeError, ValueError, RecursionError):
        # A single object may be surrounded by prose. Start at the FIRST
        # opening brace, never an inner verdict in a broken outer document.
        start = text.find("{")
        if start <= 0 or text.lstrip().startswith("["):
            return None
        try:
            data, end = decoder.raw_decode(text, start)
        except (TypeError, ValueError, RecursionError):
            return None
        if "{" in text[end:] or "}" in text[end:]:
            return None
    return data if isinstance(data, dict) else None
