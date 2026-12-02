"""Conservative structural lint for native goal contracts.

Flags indicate risk, never semantic proof of a contradiction. The judge and
explicit human criteria remain authoritative. No raw criteria are persisted.
"""
from __future__ import annotations

import re

_SCAN = re.compile(r"\b(?:git\s+grep|grep|rg|ripgrep)\b", re.I)
_ABSENCE = re.compile(
    r"\b(?:no|zero|0)\s+(?:\w+\s+){0,2}(?:matches|occurrences|references|results)\b"
    r"|\b(?:nenhum(?:a|as|s)?|zero|0)\s+(?:\w+\s+){0,2}(?:ocorr[êe]ncias?|refer[êe]ncias?|resultados?)\b", re.I)
_BROAD = re.compile(
    r"\b(?:entire\s+(?:repository|repo|codebase)|whole\s+(?:repository|repo|codebase)|"
    r"repository-wide|all\s+source\s+files|source\s+and\s+dependency\s+files|"
    r"reposit[óo]rio\s+inteiro|todo\s+o\s+reposit[óo]rio)\b", re.I)
_ROOT = re.compile(r"(?<!\S)\./?(?=[\s`'\x22;]|$)")
_EXCLUSIONS = re.compile(r"\b(?:excluding|except|allowlist(?:ed)?|excluindo|exceto|ressalvando)\b", re.I)
_PRESERVE = re.compile(r"\b(?:preserve|retain|keep|do not (?:remove|change|modify)|manter|preservar)\b", re.I)
_PROTECTED = re.compile(r"\b(?:history|historical|migrations?|regression tests?|fixtures?|documentation|"
                        r"compatibility|hist[óo]rico|migra[çc][ãa]o|migra[çc][õo]es|testes?|documenta[çc][ãa]o|compatibilidade)\b", re.I)


def contract_quality_flags(criteria: list[tuple[str, int, str]]) -> tuple[str, ...]:
    """Detect broad, unqualified literal-absence checks; no verdict is inferred."""
    verification = " ".join(text for field, _, text in criteria if field == "verification")[:8192]
    if not verification or not _SCAN.search(verification) or not _ABSENCE.search(verification):
        return ()
    if _EXCLUSIONS.search(verification):
        return ()
    # Root checks must occur in the same backtick span as a search command,
    # or in a plain-text search expression (avoid unrelated punctuation).
    code = re.findall(r"`([^`\n]{1,512})`", verification)
    root_scan = any(_SCAN.search(span) and _ROOT.search(span) for span in code)
    plain_scan = bool(re.search(r"\b(?:git\s+grep|grep|rg|ripgrep)\b[^\n`;]{0,240}\s\./?(?=[\s;]|$)", verification, re.I))
    if not (_BROAD.search(verification) or root_scan or plain_scan):
        return ()
    flags = ["broad_negative_text_scan"]
    if any(_PRESERVE.search(text) and _PROTECTED.search(text)
           for field, _, text in criteria if field in ("constraints", "stop_when")):
        flags.append("possible_preservation_conflict")
    return tuple(flags)
