"""Bounded parsing of observer-grade judge replies (not native decisions)."""
import json
import re

MAX_REPLY_CHARS = 65536

def parse_object(raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_REPLY_CHARS:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", text, flags=re.I)
    try:
        data = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        match = re.search(r"\{[^{}]*\}", text, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group())
        except (TypeError, ValueError, RecursionError):
            return None
    return data if isinstance(data, dict) else None
