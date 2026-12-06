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


def _anchor_sample(text: Any) -> tuple[set[str], bool]:
    if not isinstance(text, str):
        return set(), False
    partial = len(text) > 32768
    data = text[:32768]
    if partial:
        data = re.sub(r"\S+$", "", data)  # Never invent a complete trailing token.
    found: set[str] = set()
    for match in _CODE.finditer(data):
        reference = " ".join(match.group(1).strip().split())
        if reference and len(reference) >= 5:
            found.add(digest(reference))
            if len(found) >= MAX_REFS:
                return found, True
    for match in _ARTIFACT.finditer(data):
        reference = match.group(0).rstrip(".,;:)]}")
        if len(reference) >= 5:
            found.add(digest(reference))
            if len(found) >= MAX_REFS:
                return found, True
    return found, partial


def anchors(text: Any) -> set[str]:
    return _anchor_sample(text)[0]


def _bounded_text(value: Any, limit: int) -> tuple[str, bool]:
    """Collect bounded primitive strings without serializing an entire payload."""
    pieces: list[str] = []
    budget = limit
    nodes = 512
    partial = False

    def visit(item, depth=0):
        nonlocal budget, nodes, partial
        if budget <= 0 or nodes <= 0 or depth > 16:
            partial = True
            return
        nodes -= 1
        if isinstance(item, str):
            piece = item[:budget]
            consumed = len(piece)
            if len(item) > budget:
                partial = True
                piece = re.sub(r"\S+$", "", piece)
            pieces.append(piece)
            budget -= consumed + 1
        elif isinstance(item, dict):
            for key, child in item.items():
                if budget <= 0 or nodes <= 0:
                    partial = True
                    break
                visit(key, depth + 1)
                visit(child, depth + 1)
        elif isinstance(item, (list, tuple)):
            for child in item:
                if budget <= 0 or nodes <= 0:
                    partial = True
                    break
                visit(child, depth + 1)

    visit(value)
    return "\n".join(pieces)[:limit], partial


def tool_reference_observation(args: Any, result: Any) -> tuple[set[str], set[str], bool]:
    args_text, args_partial = _bounded_text(args, 16384)
    result_text, result_partial = _bounded_text(result, 32768)
    arg_refs, arg_capped = _anchor_sample(args_text)
    output_refs, output_capped = _anchor_sample(result_text)
    return arg_refs, output_refs, args_partial or result_partial or arg_capped or output_capped


def tool_reference_hashes(args: Any, result: Any) -> tuple[set[str], set[str]]:
    """Compatibility wrapper for callers requiring only opaque hashes."""
    arg_refs, output_refs, _ = tool_reference_observation(args, result)
    return arg_refs, output_refs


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
    report_refs, report_partial = _anchor_sample(reported_text)
    tool_partial = any(receipt.get('sampled', False) for receipt in tool_receipts)
    items = []
    for field, position, criterion in criteria:
        refs, criterion_partial = _anchor_sample(criterion)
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
            "_sampled": (report_partial or tool_partial or criterion_partial
                         or len(criterion) >= 4096 or len(reported_text) >= 4096),
        })
    return items
