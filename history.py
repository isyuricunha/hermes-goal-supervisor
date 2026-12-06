"""Bounded, session-scoped cross-cycle /goal contract evidence ledger.

Every reference is an opaque SHA-256 fingerprint. Observations are NOT proof
that a criterion was satisfied. A later failed tool check prompts review; it
does not retroactively invalidate successful work.
"""

from __future__ import annotations

MAX_EVENTS_PER_CYCLE = 256
MAX_PERSISTED_REFS = 20000
STALE_AFTER_CYCLES = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS criterion_ref_state (
    session_id TEXT NOT NULL,
    scope_hash TEXT NOT NULL,
    field TEXT NOT NULL,
    position INTEGER NOT NULL,
    criterion_hash TEXT NOT NULL,
    ref_hash TEXT NOT NULL,
    first_seen_cycle INTEGER NOT NULL,
    last_seen_cycle INTEGER NOT NULL,
    last_report_cycle INTEGER NOT NULL DEFAULT 0,
    last_input_cycle INTEGER NOT NULL DEFAULT 0,
    last_output_ok_cycle INTEGER NOT NULL DEFAULT 0,
    last_output_error_cycle INTEGER NOT NULL DEFAULT 0,
    last_output_unknown_cycle INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(session_id,scope_hash,field,position,criterion_hash,ref_hash)
);
CREATE TABLE IF NOT EXISTS criterion_history (
    cycle_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    position INTEGER NOT NULL,
    criterion_hash TEXT NOT NULL,
    scope_hash TEXT NOT NULL,
    reference_count INTEGER NOT NULL,
    seen_refs INTEGER NOT NULL,
    reported_refs INTEGER NOT NULL,
    output_ok_refs INTEGER NOT NULL,
    correlated_refs INTEGER NOT NULL,
    last_seen_cycle INTEGER NOT NULL,
    last_success_cycle INTEGER NOT NULL,
    possible_regression_refs INTEGER NOT NULL,
    freshness TEXT NOT NULL,
    sampled INTEGER NOT NULL,
    PRIMARY KEY(cycle_id,field,position)
);
CREATE INDEX IF NOT EXISTS criterion_history_cycle_id
    ON criterion_history(cycle_id);
CREATE INDEX IF NOT EXISTS criterion_ref_state_last_seen
    ON criterion_ref_state(last_seen_cycle);
"""


def initialize(db):
    """Caller owns the transaction and profile-scoped connection."""
    # Python sqlite3 executescript commits an open transaction. Only invoke
    # during _connect initialization, before the per-cycle transaction begins.
    db.executescript(SCHEMA)


def record(db, *, cycle_id: int, session_id: str, scope_hash: str, checks: list[dict]):
    """Apply a cycle atomically with its parent native-judge record.

    An empty scope means no unambiguous native contract was resolved. No
    cross-cycle state is generated in that case.
    """
    if not scope_hash or not checks:
        return
    allowance = MAX_EVENTS_PER_CYCLE
    for criterion in checks:
        refs = criterion.get("_reference_events") or []
        field = criterion["field"]
        position = criterion["position"]
        criterion_hash = criterion["criterion_hash"]
        partial = len(refs) > allowance
        selected = refs[:allowance]
        allowance -= len(selected)
        for event in selected:
            reference = event["hash"]
            # The VALUES and MAX upsert are monotone, so distinct cycles never
            # erase one another. Scope includes full original goal + contract.
            db.execute(
                """INSERT INTO criterion_ref_state(
                    session_id,scope_hash,field,position,criterion_hash,ref_hash,
                    first_seen_cycle,last_seen_cycle,
                    last_report_cycle,last_input_cycle,last_output_ok_cycle,
                    last_output_error_cycle,last_output_unknown_cycle
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(session_id,scope_hash,field,position,criterion_hash,ref_hash)
                DO UPDATE SET
                    last_seen_cycle=MAX(last_seen_cycle,excluded.last_seen_cycle),
                    last_report_cycle=MAX(last_report_cycle,excluded.last_report_cycle),
                    last_input_cycle=MAX(last_input_cycle,excluded.last_input_cycle),
                    last_output_ok_cycle=MAX(last_output_ok_cycle,excluded.last_output_ok_cycle),
                    last_output_error_cycle=MAX(last_output_error_cycle,excluded.last_output_error_cycle),
                    last_output_unknown_cycle=MAX(last_output_unknown_cycle,excluded.last_output_unknown_cycle)
                """,
                (
                    session_id,scope_hash,field,position,criterion_hash,reference,
                    cycle_id,cycle_id,
                    cycle_id if event["reported"] else 0,
                    cycle_id if event["input"] else 0,
                    cycle_id if event["output_ok"] else 0,
                    cycle_id if event["output_error"] else 0,
                    cycle_id if event["output_unknown"] else 0,
                ),
            )
        rows = db.execute(
            """SELECT last_seen_cycle,last_report_cycle,last_output_ok_cycle,
                      last_output_error_cycle
               FROM criterion_ref_state
               WHERE session_id=? AND scope_hash=? AND field=?
                 AND position=? AND criterion_hash=?""",
            (session_id,scope_hash,field,position,criterion_hash),
        ).fetchall()
        last_seen = max((row[0] for row in rows),default=0)
        last_success = max((row[2] for row in rows),default=0)
        correlated = sum(bool(r[1] and r[2]) for r in rows)
        possible_regression = sum(bool(r[2] and r[3] > r[2]) for r in rows)
        if not last_success:
            freshness = "unobserved"
        elif 1 + db.execute(
            """SELECT COUNT(DISTINCT h.cycle_id) FROM criterion_history h
               JOIN cycles c ON c.id=h.cycle_id
               WHERE c.session_id=? AND h.scope_hash=? AND h.cycle_id>? AND h.cycle_id<?""",
            (session_id, scope_hash, last_success, cycle_id),
        ).fetchone()[0] >= STALE_AFTER_CYCLES and cycle_id != last_success:
            freshness = "older"
        else:
            freshness = "recent"
        db.execute(
            """INSERT INTO criterion_history(
                cycle_id,field,position,criterion_hash,scope_hash,reference_count,
                seen_refs,reported_refs,output_ok_refs,correlated_refs,
                last_seen_cycle,last_success_cycle,possible_regression_refs,
                freshness,sampled
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                cycle_id,field,position,criterion_hash,scope_hash,
                criterion["references"],len(rows),
                sum(bool(r[1]) for r in rows),sum(bool(r[2]) for r in rows),
                correlated,last_seen,last_success,possible_regression,freshness,
                int(partial or bool(criterion.get("_sampled"))),
            ),
        )


def prune(db):
    """Keep only evidence tied to retained cycles; independently cap active refs."""
    db.execute("DELETE FROM criterion_history WHERE cycle_id NOT IN (SELECT id FROM cycles)")
    db.execute(
        "DELETE FROM criterion_ref_state WHERE last_seen_cycle NOT IN (SELECT id FROM cycles)"
    )
    db.execute(
        """DELETE FROM criterion_ref_state WHERE rowid NOT IN (
            SELECT rowid FROM criterion_ref_state
            ORDER BY last_seen_cycle DESC LIMIT ?
        )""",
        (MAX_PERSISTED_REFS,),
    )
