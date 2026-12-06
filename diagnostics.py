"""Privacy-minimizing diagnostic observations; never proof of completion."""
from __future__ import annotations

from hashlib import sha256
from typing import Any

TRUNCATION_SUFFIX = "… [truncated]"
NATIVE_REPORT_BUDGET = 4000

SCHEMA = """
CREATE TABLE IF NOT EXISTS cycle_diagnostics (
    cycle_id INTEGER PRIMARY KEY,
    scope_hash TEXT NOT NULL,
    visible_report_chars INTEGER NOT NULL,
    report_truncated INTEGER NOT NULL
);
"""


def digest(text: str) -> str:
    return sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def excerpt_info(report: Any) -> tuple[int, bool]:
    """Use the native truncation marker, not a guess from response size."""
    if not isinstance(report, str):
        return 0, False
    # Current Hermes appends this marker AFTER the 4k prefix. Accept a longer
    # prefix if upstream increases the cap; short literal quotes are not proof.
    if report.endswith(TRUNCATION_SUFFIX):
        visible = len(report) - len(TRUNCATION_SUFFIX)
        if visible >= NATIVE_REPORT_BUDGET:
            return visible, True
    return len(report), False


def initialize(db):
    db.executescript(SCHEMA)


def record(db, cycle_id, scope, report):
    visible, truncated = excerpt_info(report)
    db.execute("INSERT INTO cycle_diagnostics VALUES(?,?,?,?)",
               (cycle_id, scope, visible, int(truncated)))
    return truncated


def prune(db):
    db.execute("DELETE FROM cycle_diagnostics WHERE cycle_id NOT IN (SELECT id FROM cycles)")
