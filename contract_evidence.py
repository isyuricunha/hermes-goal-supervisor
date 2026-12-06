"""Conservative, project-agnostic contract-reference correlation.

A reference match is NOT a semantic verification. We deliberately extract only
explicit identifiers (code spans, paths, files, URLs and qualified names).
All persistent identifiers are SHA-256 digests, never raw source text.
"""

from __future__ import annotations

import re
from hashlib import sha256
from typing import Any

FIELDS = ("outcome", "verification", "constraints", "boundaries", "stop_when")
# Explicit artifact-like references only. Ordinary natural-language words and
# progress numbers are not evidence anchors.
_ARTIFACT = re.compile(
    r"(?<![\w])(?:https?://[^\s\x60\x22<>]{8,180}"
    r"|(?:[\w.-]+[/\\]){1,8}[\w.\\/-]{2,120}"
    r"|[\w-]{2,80}\.[A-Za-z][A-Za-z0-9_-]{1,15})"
)
_CODE = re.compile(r"\x60([^\x60\n]{5,120})\x60")
MAX_REFS = 64


def digest(value: str) -> str:
    return sha256(value.encode("utf-8", "replace")).hexdigest()


def anchors(text: Any) -> set[str]:
    if not isinstance(text, str):
        return set()
    data = text[:32768]
    found: set[str] = set()
    for match in _CODE.finditer(data):
        reference = " ".join(match.group(1).strip().split())
        if reference and len(reference) >= 5:
            found.add(digest(reference))
            if len(found) >= MAX_REFS:
                return found
    for match in _ARTIFACT.finditer(data):
        reference = match.group(0).rstrip(".,;:)]}")
        if len(reference) >= 5:
            found.add(digest(reference))
            if len(found) >= MAX_REFS:
                break
    return found


def _bounded_text(value: Any, limit: int) -> str:
    """Collect bounded primitive strings without serializing an entire payload."""
    pieces: list[str] = []
    budget = limit
    nodes = 512

    def visit(item, depth=0):
        nonlocal budget, nodes
        if budget <= 0 or nodes <= 0 or depth > 16:
            return
        nodes -= 1
        if isinstance(item, str):
            piece = item[:budget]
            pieces.append(piece)
            budget -= len(piece) + 1
        elif isinstance(item, dict):
            for key, child in item.items():
                if budget <= 0 or nodes <= 0:
                    break
                visit(key, depth + 1)
                visit(child, depth + 1)
        elif isinstance(item, (list, tuple)):
            for child in item:
                if budget <= 0 or nodes <= 0:
                    break
                visit(child, depth + 1)

    visit(value)
    return "\n".join(pieces)[:limit]


def tool_reference_hashes(args: Any, result: Any) -> tuple[set[str], set[str]]:
    """Inspect bounded transient inputs; return only opaque hashes."""
    return anchors(_bounded_text(args, 16384)), anchors(_bounded_text(result, 32768))


def contract_fields(native_state: dict) -> list[tuple[str, int, str]]:
    """Return bounded, actual native /goal draft fields and optional subgoals."""
    contract = native_state.get("contract")
    if not isinstance(contract, dict):
        contract = {}
    rows: list[tuple[str, int, str]] = []
    for field in FIELDS:
        value = contract.get(field)
        if isinstance(value, str) and value.strip():
            rows.append((field, 0, value[:4096]))
    subgoals = native_state.get("subgoals")
    if isinstance(subgoals, list):
        for i, item in enumerate(subgoals[:32], 1):
            if isinstance(item, str) and item.strip():
                rows.append(("subgoal", i, item[:4096]))
    return rows


def evaluate(
    criteria: list[tuple[str, int, str]],
    reported_text: str,
    tool_receipts: list[dict],
) -> list[dict]:
    """Link exact explicit refs, not arbitrary semantic similarity.

    A tool that was called but returned an error remains 'observed', not a
    successful execution. 'Correlated' means a shared reference in report and
    tool output; no status claims that a criterion was actually satisfied.
    """
    report_refs = anchors(reported_text)
    items = []
    for field, position, criterion in criteria:
        refs = anchors(criterion)
        report_hits = refs & report_refs
        arg_hits: set[str] = set()
        output_hits: set[str] = set()
        successful_output_hits: set[str] = set()
        for receipt in tool_receipts:
            arg_hits |= refs & receipt.get("arg_refs", set())
            matched = refs & receipt.get("output_refs", set())
            output_hits |= matched
            if receipt.get("outcome") == "ok":
                successful_output_hits |= matched
        correlated = report_hits & successful_output_hits
        # Only hashed explicit references; not semantic proof.
        observed_refs = report_hits | arg_hits | output_hits
        events = []
        for reference in sorted(observed_refs):
            events.append({
                "hash": reference,
                "reported": int(reference in report_hits),
                "input": int(reference in arg_hits),
                "output_ok": int(reference in successful_output_hits),
                "output_error": int(any(reference in receipt.get("output_refs", set())
                    and receipt.get("outcome") == "error" for receipt in tool_receipts)),
                "output_unknown": int(any(reference in receipt.get("output_refs", set())
                    and receipt.get("outcome") not in ("error", "ok") for receipt in tool_receipts)),
            })
        if not refs:
            assessment = "no_explicit_reference"
        elif correlated:
            assessment = "correlated_reference"
        elif output_hits or arg_hits:
            assessment = "tool_reference_observed"
        elif report_hits:
            assessment = "reported_reference_only"
        else:
            assessment = "no_reference_match"
        items.append({
            "field": field, "position": position, "criterion_hash": digest(criterion),
            "references": len(refs), "report_hits": len(report_hits),
            "tool_arg_hits": len(arg_hits), "tool_output_hits": len(output_hits),
            "correlated_hits": len(correlated), "assessment": assessment,
            "_reference_events": events,
        })
    return items
