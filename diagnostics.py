"""Privacy-minimizing diagnostic observations; never proof of completion."""
from __future__ import annotations

from hashlib import sha256
from dataclasses import dataclass
from typing import Any

TRUNCATION_SUFFIX = "… [truncated]"
NATIVE_REPORT_BUDGET = 4000

SCHEMA = """
CREATE TABLE IF NOT EXISTS cycle_diagnostics (
    cycle_id INTEGER PRIMARY KEY,
    scope_hash TEXT NOT NULL,
    visible_report_chars INTEGER NOT NULL,
    report_truncated INTEGER NOT NULL,
    turn_observed INTEGER NOT NULL DEFAULT 0,
    budget_index INTEGER,
    full_report_chars INTEGER,
    no_tool_rejections INTEGER NOT NULL DEFAULT 0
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


@dataclass
class TurnObservation:
    scope: str = ""
    budget_index: int | None = None
    final_chars: int | None = None
    final_hash: str = ""
    prefix_hash: str = ""

    def finish(self, text):
        if not isinstance(text, str) or not text or len(text) > 262144:
            return
        self.final_chars = len(text)
        self.final_hash = digest(text)
        self.prefix_hash = digest(text[:NATIVE_REPORT_BUDGET])

    def matches(self, report, visible, truncated):
        if self.final_chars is None:
            return False
        if truncated:
            return (visible == NATIVE_REPORT_BUDGET
                    and self.final_chars > visible
                    and self.prefix_hash == digest(report[:visible]))
        return self.final_hash == digest(report)


def initialize(db):
    db.executescript(SCHEMA)
    # Additive compatible migrations, including an earlier diagnostics table.
    columns = {row[1] for row in db.execute("PRAGMA table_info(cycle_diagnostics)")}
    for name, declaration in (
        ("turn_observed", "INTEGER NOT NULL DEFAULT 0"),
        ("budget_index", "INTEGER"),
        ("full_report_chars", "INTEGER"),
        ("no_tool_rejections", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in columns:
            db.execute(f"ALTER TABLE cycle_diagnostics ADD COLUMN {name} {declaration}")


def record(db, cycle_id, scope, report, observation, calls, verdict, previous_recent):
    visible, truncated = excerpt_info(report)
    matched = bool(scope and observation.scope == scope
                   and observation.matches(report, visible, truncated))
    budget = observation.budget_index if matched else None
    streak = 0
    if matched and budget is not None and calls == 0 and verdict == "continue":
        streak = 1
        prior = db.execute(
            """SELECT d.scope_hash,d.budget_index,d.no_tool_rejections,c.verdict
               FROM cycle_diagnostics d JOIN cycles c ON c.id=d.cycle_id
               WHERE c.session_id=(SELECT session_id FROM cycles WHERE id=?)
                 AND c.id=(SELECT MAX(id) FROM cycles WHERE id<? AND
                     session_id=(SELECT session_id FROM cycles WHERE id=?))""",
            (cycle_id, cycle_id, cycle_id),
        ).fetchone()
        if (previous_recent and prior and prior[0] == scope
                and prior[1] == budget - 1 and prior[3] == "continue"):
            streak += prior[2]
    db.execute("""INSERT INTO cycle_diagnostics(
        cycle_id,scope_hash,visible_report_chars,report_truncated,turn_observed,
        budget_index,full_report_chars,no_tool_rejections) VALUES(?,?,?,?,?,?,?,?)""",
        (cycle_id,scope,visible,int(truncated),int(matched),budget,
         observation.final_chars if matched else None,streak))
    return truncated, streak


def prune(db):
    db.execute("DELETE FROM cycle_diagnostics WHERE cycle_id NOT IN (SELECT id FROM cycles)")
