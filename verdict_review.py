"""Retrospective, conservative audit of native goal decisions.

Review signals indicate missing or potentially conflicting observations, NOT
incorrect work. Persist only categorical metadata and bounded numeric values.
"""
from __future__ import annotations
import json

try:
    from .judge_payload import parse_object
except ImportError:
    from judge_payload import parse_object

SCHEMA = """
CREATE TABLE IF NOT EXISTS verdict_audits(
    cycle_id INTEGER PRIMARY KEY,
    verdict TEXT NOT NULL,
    assessment TEXT NOT NULL,
    flags_json TEXT NOT NULL,
    matched_refs INTEGER NOT NULL,
    last_tool_ok_cycle INTEGER NOT NULL,
    possible_regressions INTEGER NOT NULL,
    reason_present INTEGER NOT NULL,
    wait_target TEXT NOT NULL
);
"""

def initialize(db):
    db.executescript(SCHEMA)

def metadata(raw):
    """Parse optional reason and wait target without persisting their values."""
    data = parse_object(raw)
    if data is None:
        return False, "none"
    reason = data.get("reason")
    present = isinstance(reason, str) and bool(reason.strip())
    session = data.get("wait_on_session") or data.get("session_id") or data.get("wait_session")
    if isinstance(session, str) and session.strip():
        return present, "session"
    for keys, target in (
        (("wait_on_pid", "pid", "wait_pid"), "pid"),
        (("wait_for_seconds", "seconds", "wait_seconds"), "seconds"),
    ):
        for key in keys:
            try:
                value = data.get(key)
                if isinstance(value, bool) or isinstance(value, float):
                    continue
                if isinstance(value, (int, str)) and int(value) > 0:
                    return present, target
            except (ValueError, TypeError, OverflowError):
                pass
    return present, "none"

def audit(db, cycle_id, verdict, checks, scope, reason_present, wait_target, stall=False,
          contract_flags=(), todo_stall=False, todo_replay=False, report_truncated=False,
          no_tool_rejections=0, max_identical=0, repeated_sets=0,
          delegate_input_errors=0, browser_errors=0):
    """Flag observable gaps, never assert a false-positive criterion failure."""
    flags = []
    assessment = "normal"
    def flag(code, severity="limited"):
        nonlocal assessment
        if code not in flags:
            flags.append(code)
        if severity == "review":
            assessment = "review"
        elif assessment == "normal":
            assessment = severity
    verification = next((c for c in checks if c["field"] == "verification"), None)
    history = None
    if scope and verification:
        history = db.execute(
            "SELECT correlated_refs,last_success_cycle,possible_regression_refs,"
            "freshness,sampled FROM criterion_history WHERE cycle_id=? AND "
            "field='verification' AND position=? AND criterion_hash=? "
            "AND scope_hash=?",
            (cycle_id, verification["position"], verification["criterion_hash"], scope),
        ).fetchone()
    matches, last_ok, regressions = (history[:3] if history else (0, 0, 0))
    if verdict == "done":
        if not scope or not checks:
            flag("contract_not_observed")
        elif not verification:
            flag("verification_criterion_absent")
        elif verification["references"] == 0:
            flag("verification_not_machine_checkable")
        elif history is None:
            flag("verification_history_not_observed")
        else:
            if history[4]:
                flag("evidence_sample_incomplete")
            if not matches:
                flag("verification_reference_unconfirmed")
            else:
                flag("reference_match_not_semantic_proof")
                if history[3] == "older":
                    flag("verification_reference_older")
                if regressions:
                    flag("later_tool_error_same_reference", "review")
        if any(c["field"] in ("constraints", "boundaries", "stop_when") for c in checks):
            flag("restrictions_require_semantic_review")
    elif verdict == "blocked" and not reason_present:
        flag("blocked_reason_missing", "review")
    elif verdict == "wait" and wait_target == "none":
        flag("wait_target_missing", "review")
    elif verdict == "continue":
        if stall:
            flag("possible_idle_stagnation", "review")
        if todo_stall:
            flag("possible_todo_only_stagnation", "review")
        if todo_replay:
            flag("repeated_todo_replay", "review")
        if no_tool_rejections >= 3:
            flag("repeated_rejection_without_tool_observations", "review")
        if max_identical >= 5 or repeated_sets >= 3:
            flag("repeated_exact_tool_observations", "review")
    elif verdict not in ("done", "blocked", "wait", "continue"):
        flag("judge_verdict_unparsed")
    if report_truncated:
        flag("judge_report_truncated")
    if delegate_input_errors >= 2:
        flag("repeated_delegate_input_error", "review")
    if browser_errors >= 2:
        flag("repeated_browser_error", "review")
    for code in contract_flags:
        flag(code, "review")
    db.execute(
        "INSERT INTO verdict_audits VALUES(?,?,?,?,?,?,?,?,?)",
        (cycle_id, verdict, assessment, json.dumps(flags), matches, last_ok,
         regressions, int(bool(reason_present)), wait_target),
    )

def prune(db):
    db.execute("DELETE FROM verdict_audits WHERE cycle_id NOT IN (SELECT id FROM cycles)")

