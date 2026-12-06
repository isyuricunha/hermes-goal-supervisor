"""Read-only report of observed evidence and native /goal judge decisions.

Usage:
    python3 report.py [path-to-data.db] [--receipts] [--history]

Only displays source/outcome and bounded fingerprints. Tool execution success
does not imply that the requested objective was independently verified.
"""
from pathlib import Path
from contextlib import closing
import sqlite3
import sys
import argparse
import os


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _limit(value):
    try:
        count = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("limit must be an integer")
    if not 1 <= count <= 100:
        raise argparse.ArgumentTypeError("limit must be between 1 and 100")
    return count


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", nargs="?", type=Path)
    parser.add_argument("--receipts", action="store_true")
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--session", help="Exact native session ID")
    parser.add_argument("--limit", type=_limit, default=12)
    options = parser.parse_args(argv)
    configured = os.environ.get("HERMES_HOME")
    if configured:
        home = Path(configured).expanduser()
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        home = Path(os.environ["LOCALAPPDATA"]) / "hermes"
    else:
        home = Path.home() / ".hermes"
    path = options.path.expanduser() if options.path else home / "plugin-data" / "goal-supervisor" / "data.db"
    if not path.is_file():
        print("No judge observations yet (database not created).")
        return 0
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")  # One coherent read snapshot across the report.
        if not _has_table(db, "cycles"):
            print("No judge observations yet (schema not initialized).")
            return 0
        cycles = db.execute("SELECT COUNT(*) FROM cycles").fetchone()[0]
        attempts = (db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
                    if _has_table(db, "attempts") else 0)
        evidence_available = _has_table(db, "evidence")
        receipt_available = _has_table(db, "receipts")
        contract_available = _has_table(db, "contract_checks")
        history_available = _has_table(db, "criterion_history")
        audit_available = _has_table(db, "verdict_audits")
        progress_available = _has_table(db, "cycle_progress")
        diagnostics_available = _has_table(db, "cycle_diagnostics")
        api_available = _has_table(db, "cycle_api_usage")
        delegation_available = _has_table(db, "cycle_delegations")
        print(f"Goal-supervisor: {cycles} judge cycles; {attempts} failed provider attempts.")
        print("Tool execution and matching references are observations, not proof of goal completion.")
        rows = db.execute(
            "SELECT c.id,c.session_id,c.at_utc,c.verdict,c.tool_calls,c.tool_failures,"
            "c.repeated_idle_cycles,c.possible_stall,"
            + ("e.reported,e.tool_ok,e.tool_error,e.tool_unknown,"
               "e.receipts_capped,e.native_gate_total,e.native_gate_passed " if evidence_available
               else "NULL,NULL,NULL,NULL,NULL,NULL,NULL ")
            + "FROM cycles c "
            + ("LEFT JOIN evidence e ON e.cycle_id=c.id " if evidence_available else "")
            + ("WHERE c.session_id=? " if options.session else
               "WHERE c.id IN (SELECT MAX(id) FROM cycles GROUP BY session_id) ")
            + "ORDER BY c.id DESC LIMIT ?",
            (options.session, options.limit) if options.session else (options.limit,),
        ).fetchall()
        for row in rows:
            (cycle_id, session, when, verdict, tools, failed, idle, stall,
             reported, ok, errors, unknown, capped, gate_total, gate_passed) = row
            print(f"- session={session[:30]} at={when} verdict={verdict} "
                  f"tools={tools} failed_tools={failed} possible_stall={bool(stall)}")
            if progress_available:
                activity = db.execute(
                    "SELECT repeated_todo_cycles,repeated_todo_replay_cycles "
                    "FROM cycle_progress WHERE cycle_id=?",
                    (cycle_id,)).fetchone()
                if activity and activity[0]:
                    print(f"  Unchanged TODO-only CONTINUE cycles: {activity[0]}"
                          + ("; POSSIBLE_STAGNATION_REVIEW" if activity[0] >= 3 else ""))
                if activity and activity[1] >= 2 and activity[0] == 0:
                    print(f"  Repeated TODO replay cycles: {activity[1]}; "
                          "other tools may have progressed; review redundant calls.")
            if diagnostics_available:
                diag = db.execute(
                    "SELECT visible_report_chars,report_truncated,turn_observed,full_report_chars,"
                    "no_tool_rejections,duplicate_tool_calls,max_identical_tool_calls,repeated_tool_sets,"
                    "delegate_input_errors,browser_calls,browser_errors FROM cycle_diagnostics "
                    "WHERE cycle_id=?", (cycle_id,)).fetchone()
                if diag:
                    visible,truncated,observed,full,no_tools,duplicates,maximum,sets,delegate_errors,browser,browser_errors = diag
                    print(f"  Judge response: visible_chars={visible} "
                          f"full_chars={full if full is not None else 'unknown'} "
                          f"truncation_marker={bool(truncated)} matched_turn={bool(observed)}")
                    print(f"  Rejected no-tool turns={no_tools}; exact duplicate calls={duplicates} "
                          f"max_identical={maximum} repeated_complete_tool_sets={sets}")
                    print(f"  Delegate input errors={delegate_errors}; "
                          f"browser calls={browser} browser errors={browser_errors} "
                          "(observed, not a semantic progress verdict)")
                else:
                    print("  Session diagnostics: legacy cycle (not observed).")
            if api_available:
                usage = db.execute(
                    "SELECT api_successes,api_errors,http_503,usage_reports,capped,"
                    "input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,reasoning_tokens "
                    "FROM cycle_api_usage WHERE cycle_id=?", (cycle_id,)).fetchone()
                if usage:
                    successes,errors,overloads,reports,capped,input_tokens,output_tokens,reads,writes,reasoning=usage
                    print(f"  Main API observations: success={successes} errors={errors} "
                          f"http_503={overloads} usage_reports={reports}/{successes}"
                          + (" (partial)" if capped or reports!=successes else ""))
                    if reports:
                        prompt = input_tokens+reads+writes
                        cache = f"{reads/prompt:.2%}" if prompt else "unknown"
                        print(f"    reported tokens: uncached_input={input_tokens} output={output_tokens} "
                              f"cache_read={reads} cache_write={writes} reasoning={reasoning} "
                              f"input_cache_read_ratio={cache} (not billing)")
            if delegation_available:
                children = db.execute(
                    "SELECT native_active_batches,observed_starts,completed,failed,interrupted,"
                    "unknown,no_stop_observed,observed_child_tools,observed_child_ok,"
                    "partial_child_traces,previous_wait FROM cycle_delegations WHERE cycle_id=?",
                    (cycle_id,)).fetchone()
                if children:
                    batches,starts,completed,failed,interrupted,unknown,no_stop,tools,ok_tools,partial,previous_wait=children
                    print(f"  Delegations at judge time: native_active_batches={batches if batches is not None else 'unknown'} "
                          f"observed_child_starts={starts} completed={completed} failed={failed} "
                          f"interrupted={interrupted} unknown={unknown} no_stop_observed={no_stop}")
                    print(f"    child tool observations={tools} ok={ok_tools} partial_traces={partial}; "
                          f"previous_wait={bool(previous_wait)} (not proof of completion or automatic wake)")
            if reported is None:
                print("  Evidence ledger: legacy cycle (not collected yet).")
            else:
                print(f"  Agent report: {'present' if reported else 'missing'}; "
                      f"observed receipts: ok={ok} error={errors} unknown={unknown}"
                      + (" (bounded sample)" if capped else ""))
                if receipt_available:
                    lifecycle = dict(db.execute(
                        "SELECT outcome,count(*) FROM receipts WHERE cycle_id=? AND source='tool_hook' "
                        "AND outcome IN ('blocked','cancelled') GROUP BY outcome", (cycle_id,)))
                    if lifecycle:
                        print(f"  Non-executed/interrupted tools: blocked={lifecycle.get('blocked', 0)} "
                              f"cancelled={lifecycle.get('cancelled', 0)} (included in unknown summary)")
                if gate_total:
                    print(f"  Optional native gates: {gate_passed}/{gate_total} passed "
                          "(exit-code proof only, NOT goal completion)")
            checks = (db.execute(
                "SELECT field,position,criterion_hash,references_count,report_hits,"
                "tool_arg_hits,tool_output_hits,correlated_hits,assessment "
                "FROM contract_checks WHERE cycle_id=? ORDER BY "
                "CASE field WHEN 'verification' THEN 0 WHEN 'outcome' THEN 1 "
                "WHEN 'constraints' THEN 2 WHEN 'boundaries' THEN 3 ELSE 4 END,position",
                (cycle_id,),
            ).fetchall() if contract_available else [])
            history_rows = []
            history = {}
            if checks:
                history_rows = (db.execute(
                    "SELECT field,position,criterion_hash,scope_hash,reference_count,"
                    "seen_refs,reported_refs,output_ok_refs,correlated_refs,"
                    "last_seen_cycle,last_success_cycle,possible_regression_refs,"
                    "freshness,sampled FROM criterion_history WHERE cycle_id=?",
                    (cycle_id,),
                ).fetchall() if history_available else [])
                history = {(x[0],x[1],x[2]): x for x in history_rows}
                print(f"  Native goal draft: {len(checks)} contract field(s)/extra criteria "
                      f"(reference correlation, NOT semantic verification)")
                for field, position, fingerprint, references, claimed, inputs, outputs, linked, assessment in checks:
                    label = field if field != "subgoal" else f"subgoal-{position}"
                    print(f"    {label}: {assessment}; contract_refs={references} "
                          f"reported={claimed} tool_input={inputs} "
                          f"tool_output={outputs} corroborated_refs={linked} "
                          f"criterion={fingerprint[:10]}")
                    aggregate = history.get((field,position,fingerprint))
                    if aggregate:
                        (_,_,_,_,count,seen,reported_refs,output_refs,correlated_refs,
                         last_seen,last_success,regressions,freshness,sampled) = aggregate
                        print(f"      history: observed_refs={seen}/{count} "
                              f"reported_refs={reported_refs} tool_ok_refs={output_refs} "
                              f"cross_cycle_matches={correlated_refs} "
                              f"freshness={freshness} last_tool_ok_cycle="
                              f"{last_success or 'none'}"
                              + (" POSSIBLE_REGRESSION_REVIEW="
                                 + str(regressions) if regressions else "")
                              + (" PARTIAL_SAMPLE" if sampled else ""))
                    elif history_available:
                        print("      history: not collected for this cycle; "
                              "no retroactive inference")
                if verdict == "done":
                    verification = next((item for item in checks
                                         if item[0] == "verification"), None)
                    if verification is None:
                        print("  REVIEW: done without a verification field in the observed contract.")
                    elif verification[3] == 0:
                        print("  REVIEW: free-form verification criterion cannot be "
                              "independently assessed by reference matching.")
                    elif verification[7] == 0:
                        past = history.get(("verification", verification[1], verification[2]))
                        if past and past[8] > 0:
                            print("  NOTE: verification references correlated across "
                                  "historical cycles, but no same-cycle correlation; "
                                  "not semantic proof of completion.")
                            if past[12] == "older" or past[11] > 0:
                                print("  REVIEW: historical verification references "
                                      "are older or have later tool errors; "
                                      "recheck before trusting DONE.")
                        else:
                            print("  REVIEW: verification references lack "
                                  "corroborated tool outputs across observed "
                                  "cycles; coverage may be incomplete.")
                    else:
                        print("  NOTE: matching references observed, but correctness "
                              "and contract completion are not semantically proven.")
                    if any(item[0] in ("constraints", "boundaries", "stop_when")
                           for item in checks):
                        print("  NOTE: restrictions and stop conditions require "
                              "separate semantic review.")
            elif not contract_available:
                print("  Contract audit: not yet collected.")
            else:
                print("  Contract audit: no native criteria matched this cycle "
                      "(older cycle, plain goal, or missing match).")
            if audit_available:
                audit_row = db.execute(
                    "SELECT assessment,flags_json,matched_refs,last_tool_ok_cycle,"
                    "possible_regressions,reason_present,wait_target "
                    "FROM verdict_audits WHERE cycle_id=?",
                    (cycle_id,),
                ).fetchone()
                if audit_row:
                    level, codes, matched, last_ok, regressions, reason, wait = audit_row
                    import json
                    try:
                        flags = json.loads(codes)
                        if not isinstance(flags, list) or not all(isinstance(flag, str) and flag.isidentifier() and len(flag) <= 80 for flag in flags):
                            raise ValueError("invalid audit codes")
                    except (TypeError, ValueError, RecursionError):
                        flags = ["audit_metadata_unavailable"]
                    print(f"  Judge audit: {level}; signals={','.join(flags) or 'none'}")
                    if verdict == "done":
                        print(f"    historical_matched_refs={matched} "
                              f"last_observed_tool_ok_cycle={last_ok or 'none'} "
                              f"later_error_refs={regressions}")
                    if verdict in ("blocked", "wait"):
                        print(f"    reason_present={bool(reason)} wait_target={wait}")
                else:
                    print("  Judge audit: legacy cycle (not recorded by v0.6)")
            if options.history and history_rows:
                latest_verification = next(
                    (x for x in history_rows if x[0] == "verification"), None
                )
                if latest_verification:
                    latest_scope = latest_verification[3]
                    history_trace = db.execute(
                        "SELECT h.cycle_id,h.freshness,h.correlated_refs,"
                        "h.last_success_cycle,h.possible_regression_refs "
                        "FROM criterion_history h JOIN cycles c ON c.id=h.cycle_id "
                        "WHERE c.session_id=? AND h.scope_hash=? "
                        "AND h.field='verification' AND h.position=0 "
                        "AND h.criterion_hash=? ORDER BY h.cycle_id DESC LIMIT 8",
                        (session, latest_scope, latest_verification[2]),
                    ).fetchall()
                    print("  Verification history (latest 8 retained cycles):")
                    for cid, recency, corr, last_ok, review in reversed(history_trace):
                        print(f"    cycle={cid} freshness={recency} "
                              f"cross_cycle_matches={corr} "
                              f"last_tool_ok={last_ok or 'none'} "
                              f"review_after_error={bool(review)}")
            if options.receipts and receipt_available:
                for source, label, outcome, fingerprint in db.execute(
                    "SELECT source,label,outcome,fingerprint FROM receipts "
                    "WHERE cycle_id=? LIMIT 64", (cycle_id,)
                ):
                    print(f"    {source}: {label[:80]} -> {outcome}"
                          + (f" hash={fingerprint[:12]}" if fingerprint else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
