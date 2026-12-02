"""Offline tests: no Hermes service, model calls, or project state needed."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from core import GoalSupervisor, _parse_verdict, _request_fingerprints


def judge_input(goal="Ship the project", response="Working on tests"):
    return [
        {"role": "system", "content": "You are a judge."},
        {"role": "user", "content":
         f"Goal:\n{goal}\n\nAgent's most recent response:\n{response}\n\n"
         "Current time: 2026-10-11 16:00:00 BRT\n\nIs the goal satisfied?"},
    ]


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "events.db"
        self.s = self.new_supervisor()

    def new_supervisor(self):
        return GoalSupervisor(
            db_factory=lambda: sqlite3.connect(self.path),
            profile_factory=lambda: str(self.path.parent),
        )

    def rows(self, table):
        with sqlite3.connect(self.path) as db:
            return db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()

    def pre(self, session="s1", goal="Ship the project", response="Working on tests"):
        self.s.before_auxiliary(aux_task="goal_judge", session_id=session,
                                request_messages=judge_input(goal, response))

    def post(self, session="s1", verdict="continue", model="test-model", error=None):
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id=session, model=model, provider="fixture",
            api_duration=0.5, error=error,
            response={"assistant_message": {"role": "assistant",
                                              "content": json.dumps({"verdict": verdict,
                                                                     "reason": "Fixture"})}},
        )

    def test_tool_activity_and_digests_only(self):
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok",
                       args={"password": "do-not-store-123"}, result="secret result")
        self.s.on_tool(session_id="s1", tool_name="terminal", status="error")
        self.pre()
        self.post()
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT verdict,tool_calls,tool_failures,distinct_tools,"
                             "goal_hash,response_hash FROM cycles").fetchone()
        self.assertEqual(row[:4], ("continue", 2, 1, 1))
        self.assertEqual(len(row[4]), 64)
        self.assertEqual(len(row[5]), 64)
        self.assertNotIn("do-not-store-123", str(self.rows("cycles")))
        self.assertNotIn("Working on tests", str(self.rows("cycles")))

    def test_repetition_only_flags_after_three_identical_idle_cycles(self):
        # Establish that tool events actually reach the observer first.
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok")
        self.pre(response="Initial work")
        self.post()
        for index in range(3):
            self.pre()
            self.post()
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT repeated_idle_cycles,possible_stall "
                              "FROM cycles ORDER BY id").fetchall()
        self.assertEqual(rows, [(0, 0), (1, 0), (2, 0), (3, 1)])
        self.s.on_tool(session_id="s1", tool_name="browser", status="ok")
        self.pre()
        self.post()
        self.assertEqual(self.rows("cycles")[-1][-2:], (0, 0))

    def test_no_false_cross_goal_or_cross_session_flags(self):
        self.pre("s1", goal="A")
        self.post("s1")
        self.pre("s2", goal="A")
        self.post("s2")
        self.pre("s1", goal="B")
        self.post("s1")
        self.assertTrue(all(row[-2:] == (0, 0) for row in self.rows("cycles")))

    def test_attempt_error_preserves_cycle_and_activity(self):
        self.s.on_tool(session_id="s1", tool_name="terminal")
        self.pre()
        self.post(error="503")
        self.assertEqual(len(self.rows("attempts")), 1)
        self.assertEqual(len(self.rows("cycles")), 0)
        self.post()
        self.assertEqual(len(self.rows("cycles")), 1)
        self.assertEqual(self.rows("cycles")[0][9], 1)

    def test_persists_repetition_across_plugin_reload(self):
        self.s.on_tool(session_id="s1", tool_name="terminal")
        self.pre(response="Initial work")
        self.post()
        self.pre()
        self.post()
        self.s = self.new_supervisor()
        self.pre()
        self.post()
        self.assertEqual(self.rows("cycles")[-1][-2:], (2, 0))

    def test_invalid_and_other_aux_tasks_are_safe(self):
        self.s.after_auxiliary(aux_task="titling", session_id="s1",
                               response={"assistant_message": {"content": '{"verdict":"done"}'}})
        self.assertFalse(self.path.exists())
        self.s.after_auxiliary(aux_task="goal_judge", session_id="s1",
                               response={"assistant_message": {"content": "not JSON"}})
        self.assertEqual(self.rows("cycles")[0][5], "unknown")

    def add_native_goal(self, session, goal):
        path = self.path.parent / "state.db"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS state_meta "
                       "(key TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT OR REPLACE INTO state_meta(key,value) VALUES (?,?)",
                       (f"goal:{session}", json.dumps({"status": "active", "goal": goal})))

    def test_turnless_gateway_judge_resolves_unique_goal(self):
        long_goal = "Complete a general task. " * 120
        self.add_native_goal("s1", long_goal)
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok")
        messages = judge_input(long_goal[:2000] + "… [truncated]", "Step one")
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="one",
            request_messages=messages,
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="one",
            model="fixture", provider="test", api_duration=0.2,
            response={"assistant_message": {"content": '{"verdict":"continue"}'}},
        )
        with sqlite3.connect(self.path) as db:
            result = db.execute("SELECT session_id,tool_calls,verdict "
                                "FROM cycles").fetchone()
        self.assertEqual(result, ("s1", 1, "continue"))

    def test_turnless_judge_does_not_merge_ambiguous_goals(self):
        self.add_native_goal("s1", "Same goal")
        self.add_native_goal("s2", "Same goal")
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="two",
            request_messages=judge_input("Same goal", "Step one"),
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="two",
            model="fixture", provider="test",
            response={"assistant_message": {"content": '{"verdict":"done"}'}},
        )
        self.assertFalse(self.path.exists(), "No observations should be misattributed")

    def test_turnless_failed_attempt_then_fallback(self):
        self.add_native_goal("s1", "Unique goal")
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="failed",
            request_messages=judge_input("Unique goal", "Still working"),
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="failed",
            model="broken", provider="test", error="503",
        )
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="fallback",
            request_messages=judge_input("Unique goal", "Still working"),
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="fallback",
            model="working", provider="test",
            response={"assistant_message": {"content": '{"verdict":"continue"}'}},
        )
        self.assertEqual(len(self.rows("attempts")), 1)
        self.assertEqual(len(self.rows("cycles")), 1)

    def test_evidence_receipts_distinguish_report_tools_and_checks(self):
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok",
                       result="secret tool output not stored")
        self.s.on_tool(session_id="s1", tool_name="browser", status=None,
                       result="unknown result")
        self.s.on_tool(session_id="s1", tool_name="python", status="error",
                       result="test failed")
        self.pre()
        self.post()
        with sqlite3.connect(self.path) as db:
            summary = db.execute(
                "SELECT reported,tool_ok,tool_error,tool_unknown,receipts_capped,"
                "native_gate_total,native_gate_passed FROM evidence"
            ).fetchone()
            receipts = db.execute(
                "SELECT source,label,outcome,fingerprint FROM receipts "
                "ORDER BY rowid"
            ).fetchall()
        self.assertEqual(summary, (1, 1, 1, 1, 0, 0, 0))
        self.assertEqual(len(receipts), 3)
        self.assertEqual(receipts[0][:3], ("tool_hook", "terminal", "ok"))
        self.assertEqual(len(receipts[0][3]), 64)
        self.assertNotIn("secret tool output", str(receipts))

    def test_native_quality_gate_pass_is_not_goal_completion(self):
        import time
        self.add_native_goal("s1", "Ship the project")
        native = self.path.parent / "state.db"
        with sqlite3.connect(native) as db:
            item = json.loads(db.execute(
                "SELECT value FROM state_meta WHERE key='goal:s1'"
            ).fetchone()[0])
            item.update(last_turn_at=time.time(), turns_used=4, gates=[
                {"command": "command-that-proves-an-invariant",
                 "last_exit_code": 0},
                {"command": "another-independent-check",
                 "last_exit_code": 0},
            ])
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(item),))
        self.pre()
        self.post(verdict="continue")
        with sqlite3.connect(self.path) as db:
            summary = db.execute(
                "SELECT native_gate_total,native_gate_passed FROM evidence"
            ).fetchone()
            receipts = db.execute(
                "SELECT source,label,outcome,fingerprint FROM receipts "
                "ORDER BY rowid"
            ).fetchall()
            verdict = db.execute("SELECT verdict FROM cycles").fetchone()[0]
        self.assertEqual(summary, (2, 2))
        self.assertEqual(verdict, "continue")
        self.assertTrue(all(source == "native_goal_gate" and outcome == "passed"
                            and len(hashval) == 64
                            for source, label, outcome, hashval in receipts))
        self.assertNotIn("command-that-proves-an-invariant", str(receipts))

    def test_stale_gate_is_not_independent_evidence(self):
        import time
        self.add_native_goal("s1", "Ship the project")
        native = self.path.parent / "state.db"
        with sqlite3.connect(native) as db:
            item = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            item.update(last_turn_at=time.time() - 3600,
                        gates=[{"command": "old-check", "last_exit_code": 0}])
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'", (json.dumps(item),))
        self.pre()
        self.post()
        with sqlite3.connect(self.path) as db:
            count = db.execute("SELECT native_gate_passed FROM evidence").fetchone()[0]
        self.assertEqual(count, 0)

    def test_gate_failure_never_counts_as_verified(self):
        import time
        self.add_native_goal("s1", "Ship the project")
        native = self.path.parent / "state.db"
        with sqlite3.connect(native) as db:
            item = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            item.update(last_turn_at=time.time(),
                        gates=[{"command": "failed-check", "last_exit_code": 1}])
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(item),))
        self.pre()
        self.post()
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT native_gate_total,native_gate_passed FROM evidence").fetchone()
            receipt = db.execute("SELECT outcome FROM receipts").fetchone()
        self.assertEqual(row, (1, 0))
        self.assertEqual(receipt, ("unknown",))

    def test_previous_cycle_is_preserved_during_schema_upgrade(self):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE cycles (id INTEGER PRIMARY KEY,at_utc TEXT,session_id TEXT,"
                "goal_hash TEXT,response_hash TEXT,verdict TEXT,provider TEXT,model TEXT,"
                "duration_ms INTEGER,tool_calls INTEGER,tool_failures INTEGER,"
                "distinct_tools INTEGER,repeated_idle_cycles INTEGER,possible_stall INTEGER)"
            )
            db.execute(
                "INSERT INTO cycles VALUES (1,'before','old','','','continue','','',"
                "NULL,3,0,1,0,0)"
            )
        self.pre()
        self.post()
        with sqlite3.connect(self.path) as db:
            old = db.execute("SELECT COUNT(*) FROM cycles WHERE session_id='old'").fetchone()[0]
            new = db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
        self.assertEqual((old,new),(1,1))

    def test_native_draft_contract_correlates_explicit_references(self):
        import time
        self.add_native_goal("s1", "Document the release")
        native = self.path.parent / "state.db"
        with sqlite3.connect(native) as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry.update(last_turn_at=time.time(), contract={
                "outcome": "Create docs/guide.md",
                "verification": "Confirm docs/guide.md in the final deliverable",
                "constraints": "Preserve existing public APIs",
                "boundaries": "",
                "stop_when": "",
            })
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.s.on_tool(
            session_id="s1", tool_name="write_file", status="ok",
            args={"file_path": "docs/guide.md", "content": "Sensitive draft content"},
            result='{"path":"docs/guide.md","ok":true,"secret":"do-not-record"}',
        )
        self.pre(goal="Document the release", response="Created docs/guide.md.")
        self.post()
        with sqlite3.connect(self.path) as db:
            checks = db.execute(
                "SELECT field,assessment,correlated_hits FROM contract_checks "
                "ORDER BY field"
            ).fetchall()
            persisted = str(db.execute("SELECT * FROM receipts").fetchall())
        self.assertIn(("verification", "correlated_reference", 1), checks)
        self.assertIn(("outcome", "correlated_reference", 1), checks)
        self.assertIn(("constraints", "no_explicit_reference", 0), checks)
        self.assertNotIn("Sensitive draft content", persisted)
        self.assertNotIn("do-not-record", persisted)
        self.assertNotIn("Confirm docs/guide.md", str(checks))
        # A correlated identifier is *not* a proof that the goal is done.
        self.assertEqual(self.rows("cycles")[-1][5], "continue")

    def test_failed_tool_output_is_not_success_corroboration(self):
        import time
        self.add_native_goal("s1", "Produce result.json")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry.update(last_turn_at=time.time(),
                         contract={"verification": "Verify result.json is valid"})
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.s.on_tool(session_id="s1", tool_name="terminal", status="error",
                       result="result.json failed validation")
        self.pre(goal="Produce result.json", response="result.json failed validation")
        self.post(verdict="continue")
        with sqlite3.connect(self.path) as db:
            result = db.execute(
                "SELECT assessment,correlated_hits FROM contract_checks "
                "WHERE field='verification'"
            ).fetchone()
        self.assertEqual(result, ("tool_reference_observed", 0))

    def test_contract_mismatch_fails_closed(self):
        self.add_native_goal("s1", "Goal A")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry["contract"] = {"verification": "Check docs/source.md"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.pre(goal="Different goal", response="docs/source.md verified")
        self.post()
        with sqlite3.connect(self.path) as db:
            total = db.execute("SELECT COUNT(*) FROM contract_checks").fetchone()[0]
        self.assertEqual(total, 0)

    def test_unknown_references_do_not_invent_verification(self):
        self.add_native_goal("s1", "General goal")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry["contract"] = {"verification": "Ensure everything is correct"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok",
                       result="Everything worked")
        self.pre(goal="General goal", response="Everything is correct")
        self.post(verdict="done")
        with sqlite3.connect(self.path) as db:
            result = db.execute(
                "SELECT assessment,correlated_hits FROM contract_checks"
            ).fetchone()
        self.assertEqual(result, ("no_explicit_reference", 0))

    def test_multiline_goal_contract_judge_fingerprint_matches_native(self):
        # Native /goal draft separates a multiline goal and the contract with
        # an explicit heading, not the first blank line inside the goal.
        goal = "Build feature A\n\nRequirements:\n- Preserve API\n\nVerification:\n- Unit tests"
        report = "Implemented src/feature.py\n\nTests are still running"
        prompt = (
            f"Goal:\n{goal}\n\n"
            "Completion contract (the authoritative definition of done):\n"
            "- Outcome: Build src/feature.py\n"
            "- Verification: Test src/feature.py\n\n"
            f"Agent's most recent response:\n{report}\n\n"
            "Current time: 2026-10-11 17:30:00 -03\n\n"
            "Decision rules: judge the contract"
        )
        goal_hash, response_hash = _request_fingerprints(
            [{"role": "user", "content": prompt}]
        )
        from hashlib import sha256
        self.assertEqual(goal_hash, sha256(goal.encode()).hexdigest())
        self.assertEqual(response_hash, sha256(report.encode()).hexdigest())

    def test_multiline_long_goal_matches_native_truncated_rendering(self):
        from hashlib import sha256
        goal = "Intro paragraph\n\n" + ("Some instructions and constraints.\n\n" * 90)
        rendered = goal[:2000] + "… [truncated]"
        self.add_native_goal("s1", goal)
        messages = [{
            "role": "user",
            "content": (
                f"Goal:\n{rendered}\n\n"
                "Completion contract (the authoritative definition of done):\n"
                "- Outcome: Build docs/result.md\n"
                "- Verification: Confirm docs/result.md\n\n"
                "Agent's most recent response:\nStill working\n\n"
                "Current time: 2026-10-11 17:30:00 BRT"
            )
        }]
        h, response = _request_fingerprints(messages)
        self.assertEqual(h, sha256(rendered.encode()).hexdigest())
        self.assertEqual(
            self.s._contract_snapshot("s1", h), [],
            "No contract should be invented for an absent native contract",
        )
        self.assertEqual(self.s._resolve_goal_session(messages)[1], "s1")

    def test_native_multiline_goal_evidence_is_correlated(self):
        from hashlib import sha256
        goal = "Implement feature\n\nUse the reference docs/guide.md\n\nKeep existing code."
        self.add_native_goal("s1", goal)
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry["contract"] = {
                "outcome": "Write docs/guide.md",
                "verification": "Confirm docs/guide.md",
                "constraints": "No other changes",
            }
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="Found docs/guide.md; content present")
        messages = [{
            "role": "user",
            "content": (
                f"Goal:\n{goal}\n\n"
                "Completion contract (the authoritative definition of done):\n"
                "- Outcome: Write docs/guide.md\n"
                "- Verification: Confirm docs/guide.md\n\n"
                "Agent's most recent response:\nObserved docs/guide.md\n\n"
                "Current time: 2026-10-11 17:30:00 -03"
            )
        }]
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="multiline-1",
            request_messages=messages,
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="multiline-1",
            model="fixture", provider="test",
            response={"assistant_message": {"content": '{"verdict":"continue"}'}},
        )
        with sqlite3.connect(self.path) as db:
            got = db.execute(
                "SELECT field,assessment,correlated_hits FROM contract_checks "
                "WHERE field='verification'"
            ).fetchone()
        self.assertEqual(got, ("verification", "correlated_reference", 1))
        self.assertEqual(self.rows("cycles")[-1][3], sha256(goal.encode()).hexdigest())

    def test_unrecognized_judge_prompt_yields_no_fingerprint(self):
        self.assertEqual(_request_fingerprints([{
            "role": "user", "content": "Goal:\nSomething\n\nNo native delimiters"
        }]), ("", ""))

    def test_context_feedback_only_once_on_confirmed_stall(self):
        from pathlib import Path
        self.add_native_goal("s1", "Ship the project")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry["contract"] = {"verification": "Check docs/guide.md"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok")
        self.pre(response="First progress")
        self.post()
        for _ in range(3):
            self.pre(response="Repeating status")
            self.post()
        dbdir = Path(self.temp.name) / "plugin-data" / "goal-supervisor"
        dbdir.mkdir(parents=True)
        with sqlite3.connect(self.path) as src, sqlite3.connect(dbdir / "data.db") as dest:
            src.backup(dest)
        hint = self.s.on_turn_start(session_id="s1")
        self.assertIsInstance(hint, dict)
        self.assertIn("possible stagnation", hint["context"])
        self.assertIsNone(self.s.on_turn_start(session_id="s1"))
        self.assertIsNone(self.s.on_turn_start(session_id="s2"))
        self.assertIsNone(self.s.on_turn_start(session_id="s1", parent_session_id="child"))

    def test_context_feedback_ignores_mismatched_or_resolved_goal(self):
        from pathlib import Path
        self.add_native_goal("s1", "Ship the project")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry["contract"] = {"verification": "Check docs/guide.md"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok")
        self.pre(response="First progress")
        self.post()
        for _ in range(3):
            self.pre(response="Repeating status")
            self.post()
        dbdir = Path(self.temp.name) / "plugin-data" / "goal-supervisor"
        dbdir.mkdir(parents=True)
        with sqlite3.connect(self.path) as src, sqlite3.connect(dbdir / "data.db") as dest:
            src.backup(dest)
        with sqlite3.connect(Path(self.temp.name) / "state.db") as db:
            row = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            row["status"] = "done"
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(row),))
        self.assertIsNone(self.s.on_turn_start(session_id="s1"))
        with sqlite3.connect(Path(self.temp.name) / "state.db") as db:
            row["status"] = "active"
            row["goal"] = "Another different goal"
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(row),))
        self.assertIsNone(self.s.on_turn_start(session_id="s1"))

    def test_report_done_free_form_verification_is_inconclusive(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from report import main
        self.add_native_goal("s1", "General goal")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            entry["contract"] = {"verification": "Ensure all tasks are complete"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.pre(goal="General goal", response="Everything is correct")
        self.post(verdict="done")
        out = StringIO()
        with patch("sys.argv", ["report.py", str(self.path)]), redirect_stdout(out):
            result = main()
        self.assertEqual(result, 0)
        self.assertIn("free-form verification criterion", out.getvalue())
        self.assertNotIn("goal not completed", out.getvalue())

    def test_multiline_plain_and_subgoal_prompts(self):
        from hashlib import sha256
        goal = "Plan the work\n\nThen implement\n\nThen verify."
        formats = (
            (
                "Agent's most recent response:\n"
                "Step 1 complete\n\nCurrent time: now",
                "Step 1 complete",
            ),
            (
                "Additional criteria the user added mid-loop "
                "(all must also be satisfied for the goal to be DONE):\n"
                "- 1. Check everything\n\n"
                "Agent's most recent response:\nStep 2 complete\n\n"
                "Background processes the agent currently has running (it may be waiting on one of these):\n"
                "123 running\n\nCurrent time: now",
                "Step 2 complete",
            ),
        )
        for suffix, report in formats:
            with self.subTest(suffix=suffix[:22]):
                message = [{"role": "user", "content": f"Goal:\n{goal}\n\n{suffix}"}]
                found_goal, found_report = _request_fingerprints(message)
                self.assertEqual(found_goal, sha256(goal.encode()).hexdigest())
                self.assertEqual(found_report, sha256(report.encode()).hexdigest())

    def _set_contract_fixture(self, goal="Track the artifacts", reference="docs/result.md"):
        self.add_native_goal("s1", goal)
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta WHERE key='goal:s1'").fetchone()[0])
            entry["contract"] = {"outcome": "Build " + reference,
                                 "verification": "Inspect " + reference}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))

    def _history_rows(self, field="verification"):
        with sqlite3.connect(self.path) as db:
            return db.execute(
                "SELECT cycle_id,seen_refs,reported_refs,output_ok_refs,correlated_refs,"
                "last_success_cycle,possible_regression_refs,freshness,sampled,"
                "scope_hash FROM criterion_history WHERE field=? ORDER BY cycle_id",
                (field,),
            ).fetchall()

    def test_history_correlates_across_cycles_and_survives_reload(self):
        self._set_contract_fixture()
        # Cycle 1: actual successful tool result without an agent report.
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="Confirmed docs/result.md exists")
        self.pre(goal="Track the artifacts", response="I am working")
        self.post()
        self.assertEqual(self._history_rows()[-1][4], 0)
        # Cycle 2: report mentions the file, without further tool calls.
        self.s = self.new_supervisor()
        self.pre(goal="Track the artifacts", response="Observed docs/result.md")
        self.post()
        rows = self._history_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][3], 1)
        self.assertEqual(rows[1][4], 1)
        self.assertEqual(rows[1][5], rows[0][0])
        self.assertEqual(rows[1][7], "recent")

    def test_history_goal_change_with_same_rendered_prefix_is_isolated(self):
        shared = "Same first part. " * 150
        goal_a = shared + " end of A"
        goal_b = shared + " end of B"
        self._set_contract_fixture(goal=goal_a)
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md exists")
        self.pre(goal=goal_a[:2000] + "… [truncated]", response="docs/result.md exists")
        self.post()
        first = self._history_rows()[-1]
        self._set_contract_fixture(goal=goal_b)
        self.pre(goal=goal_b[:2000] + "… [truncated]", response="No proof yet")
        self.post()
        second = self._history_rows()[-1]
        self.assertNotEqual(first[-1], second[-1])
        self.assertEqual(second[2:5], (0,0,0))

    def test_history_contract_edit_resets_evidence(self):
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md")
        self.pre(goal="Track the artifacts", response="docs/result.md")
        self.post()
        earlier = self._history_rows()[-1]
        # Only change outcome (verification criterion stays exactly the same).
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta WHERE key='goal:s1'").fetchone()[0])
            entry["contract"]["outcome"] = "Another scope entirely"
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(entry),))
        self.pre(goal="Track the artifacts", response="No new file observation")
        self.post()
        current = self._history_rows()[-1]
        self.assertNotEqual(earlier[-1], current[-1])
        self.assertEqual(current[4], 0)

    def test_history_error_after_success_marks_review_not_invalidation(self):
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md exists")
        self.pre(goal="Track the artifacts", response="docs/result.md")
        self.post()
        self.s.on_tool(session_id="s1", tool_name="terminal", status="error",
                       result="docs/result.md validation failed")
        self.pre(goal="Track the artifacts", response="Investigation needed")
        self.post()
        self.assertEqual(self._history_rows()[-1][6], 1)
        # A later observed successful result resolves the heuristic.
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md valid")
        self.pre(goal="Track the artifacts", response="Continuing")
        self.post()
        self.assertEqual(self._history_rows()[-1][6], 0)

    def test_history_old_observation_is_not_current_proof(self):
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md")
        self.pre(goal="Track the artifacts", response="docs/result.md")
        self.post()
        for i in range(6):
            self.pre(goal="Track the artifacts", response=f"More work {i}")
            self.post()
        latest = self._history_rows()[-1]
        self.assertEqual(latest[7], "older")
        self.assertEqual(latest[4], 1)
        self.assertEqual(latest[5], 1)

    def test_history_cross_session_same_contract_is_isolated(self):
        self._set_contract_fixture()
        self.add_native_goal("s2", "Track the artifacts")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            entry = json.loads(db.execute("SELECT value FROM state_meta WHERE key='goal:s1'").fetchone()[0])
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s2'",
                       (json.dumps(entry),))
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md")
        self.pre(goal="Track the artifacts", response="docs/result.md")
        self.post()
        self.pre(session="s2", goal="Track the artifacts", response="No evidence")
        self.post(session="s2")
        rows = self._history_rows()
        self.assertEqual(rows[-1][4], 0)

    def test_history_has_no_raw_project_data(self):
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       args={"path": "docs/result.md", "password": "private-secret"},
                       result="docs/result.md token=secret-user-value")
        self.pre(goal="Track the artifacts", response="docs/result.md")
        self.post()
        with sqlite3.connect(self.path) as db:
            refs = db.execute("SELECT ref_hash FROM criterion_ref_state").fetchall()
            sample = db.execute("SELECT * FROM criterion_history").fetchall()
        self.assertTrue(refs)
        self.assertTrue(all(len(hashval[0]) == 64 for hashval in refs))
        self.assertNotIn("docs/result.md", str(refs))
        self.assertNotIn("secret-user-value", str(sample))

    def test_history_report_trace_and_done_uses_prior_cycle(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from report import main
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md passed")
        self.pre(goal="Track the artifacts", response="Not reporting any file yet")
        self.post()
        self.pre(goal="Track the artifacts", response="Confirmed docs/result.md")
        self.post(verdict="done")
        output = StringIO()
        with patch("sys.argv", ["report.py", str(self.path), "--history"]), redirect_stdout(output):
            self.assertEqual(main(),0)
        message = output.getvalue()
        self.assertIn("cross_cycle_matches=1", message)
        self.assertIn("Verification history (latest 8 retained cycles)", message)
        self.assertIn("historical cycles", message)
        self.assertNotIn("lack corroborated tool outputs across observed", message)

    def test_history_unknown_contract_and_legacy_report_are_inconclusive(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        from report import main
        self.pre()
        self.post()
        output = StringIO()
        with patch("sys.argv",["report.py",str(self.path),"--history"]),redirect_stdout(output):
            self.assertEqual(main(),0)
        self.assertIn("no native criteria matched this cycle",output.getvalue())

    def test_history_pruning_removes_old_reference_state(self):
        from history import prune
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1", tool_name="read_file", status="ok",
                       result="docs/result.md")
        self.pre(goal="Track the artifacts",response="docs/result.md")
        self.post()
        self.assertTrue(self._history_rows())
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM cycles")
            prune(db)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM criterion_history").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM criterion_ref_state").fetchone()[0],0)

    def test_history_reference_events_are_bounded(self):
        from history import record, MAX_EVENTS_PER_CYCLE
        self.pre()
        self.post()
        checks = []
        for field_index, field in enumerate(("outcome", "verification", "constraints")):
            checks.append({
                "field": field, "position": 0,
                "criterion_hash": f"{field_index + 10:064x}",
                "references": 200,
                "_reference_events": [{
                    "hash": f"{field_index*200 + i + 1:064x}",
                    "reported": 1, "input": 0, "output_ok": 1,
                    "output_error": 0, "output_unknown": 0,
                } for i in range(200)],
            })
        with sqlite3.connect(self.path) as db:
            record(db,cycle_id=1,session_id="s1",scope_hash="test-scope",checks=checks)
            count=db.execute("SELECT count(*) FROM criterion_ref_state").fetchone()[0]
            sampling=db.execute("SELECT sampled FROM criterion_history ORDER BY field").fetchall()
        self.assertEqual(count,MAX_EVENTS_PER_CYCLE)
        self.assertTrue(any(row[0] for row in sampling))

    def test_judge_audit_done_missing_reference_is_inconclusive(self):
        self._set_contract_fixture()
        self.pre(goal="Track the artifacts", response="It is all complete")
        self.post(verdict="done")
        with sqlite3.connect(self.path) as db:
            review = db.execute(
                "SELECT assessment,flags_json,matched_refs FROM verdict_audits"
            ).fetchone()
        self.assertEqual(review[0], "limited")
        self.assertIn("verification_reference_unconfirmed", review[1])
        self.assertEqual(review[2], 0)

    def test_judge_audit_done_uses_historical_matches(self):
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1",tool_name="read_file",status="ok",
                       result="docs/result.md exists")
        self.pre(goal="Track the artifacts",response="Making changes")
        self.post()
        self.pre(goal="Track the artifacts",response="Found docs/result.md")
        self.post(verdict="done")
        with sqlite3.connect(self.path) as db:
            review = db.execute(
                "SELECT assessment,flags_json,matched_refs FROM verdict_audits "
                "ORDER BY cycle_id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(review[0], "limited")  # Semantic correctness still unknown.
        self.assertEqual(review[2], 1)
        self.assertNotIn("verification_reference_unconfirmed", review[1])

    def test_judge_audit_flags_later_tool_error_for_same_reference(self):
        self._set_contract_fixture()
        self.s.on_tool(session_id="s1",tool_name="read_file",status="ok",
                       result="docs/result.md")
        self.pre(goal="Track the artifacts",response="docs/result.md")
        self.post()
        self.s.on_tool(session_id="s1",tool_name="terminal",status="error",
                       result="docs/result.md test failed")
        self.pre(goal="Track the artifacts",response="docs/result.md")
        self.post(verdict="done")
        with sqlite3.connect(self.path) as db:
            review = db.execute(
                "SELECT assessment,flags_json FROM verdict_audits "
                "ORDER BY cycle_id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(review[0], "review")
        self.assertIn("later_tool_error_same_reference", review[1])

    def test_judge_audit_blocked_and_wait_structural_cases(self):
        from verdict_review import metadata
        self.assertEqual(metadata('{"verdict":"wait","wait_on_session":"job-1","reason":"Running"}'),
                         (True, "session"))
        self.assertEqual(metadata('{"verdict":"wait","wait_for_seconds":30,"reason":"Rate limit"}'),
                         (True, "seconds"))
        self.assertEqual(metadata('{"verdict":"wait","wait_on_pid":123,"reason":"Building"}'),
                         (True, "pid"))
        self.assertEqual(metadata('{"verdict":"wait","wait_for_seconds":-4}'),
                         (False, "none"))
        self.pre()
        self.s.after_auxiliary(
            aux_task="goal_judge",session_id="s1",
            response={"assistant_message":{"content":'{"verdict":"blocked"}'}},
        )
        self.pre()
        self.s.after_auxiliary(
            aux_task="goal_judge",session_id="s1",
            response={"assistant_message":{"content":'{"verdict":"wait"}'}},
        )
        self.pre()
        self.s.after_auxiliary(
            aux_task="goal_judge",session_id="s1",
            response={"assistant_message":{"content":'{"verdict":"wait","wait_on_pid":123,"reason":"Background process"}'}},
        )
        with sqlite3.connect(self.path) as db:
            rows = db.execute(
                "SELECT verdict,assessment,flags_json,wait_target "
                "FROM verdict_audits ORDER BY cycle_id"
            ).fetchall()
        self.assertEqual(rows[0][1],"review")
        self.assertIn("blocked_reason_missing", rows[0][2])
        self.assertEqual(rows[1][1],"review")
        self.assertIn("wait_target_missing", rows[1][2])
        self.assertEqual(rows[2][1],"normal")
        self.assertEqual(rows[2][3],"pid")

    def test_judge_audit_no_alarm_on_regular_continue(self):
        self.pre()
        self.post(verdict="continue")
        with sqlite3.connect(self.path) as db:
            review=db.execute(
                "SELECT assessment,flags_json FROM verdict_audits"
            ).fetchone()
        self.assertEqual(review,("normal","[]"))

    def test_judge_audit_legacy_rows_are_not_fabricated(self):
        self._set_contract_fixture()
        self.pre(goal="Track the artifacts",response="Working")
        self.post()
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM verdict_audits")
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        from report import main
        out=StringIO()
        with patch("sys.argv",["report.py",str(self.path)]),redirect_stdout(out):
            self.assertEqual(main(),0)
        self.assertIn("legacy cycle",out.getvalue())

    def test_judge_audit_privacy_and_fenced_reply(self):
        from verdict_review import metadata
        raw = '~~~ marker for skipped input ~~~'
        self.assertEqual(metadata(raw), (False, "none"))
        self.assertEqual(
            metadata('''```json
{"verdict":"wait","wait_on_session":"private-session-id","reason":"secret-detail-value"}
```'''),
            (True, "session"),
        )
        self.pre()
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="s1",
            response={"assistant_message":{"content":
                '{"verdict":"blocked","reason":"private-reason-not-persisted"}'}},
        )
        with sqlite3.connect(self.path) as db:
            audit = str(db.execute("SELECT * FROM verdict_audits").fetchone())
        self.assertNotIn("private-reason-not-persisted", audit)
        self.assertNotIn("private-session-id", audit)

    def test_judge_audit_provider_error_produces_no_verdict_row(self):
        self.pre()
        self.post(error="provider unavailable")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM verdict_audits").fetchone()[0], 0
            )

    def test_unknown_tool_status_does_not_count_as_failure(self):
        for value in ("completed", "maybe", 27, {}, None, ""):
            self.s.on_tool(session_id="s1", tool_name="terminal",
                           status=value, result="unconfirmed")
        self.s.on_tool(session_id="s1", tool_name="terminal",
                       status="failed", result="real failure")
        self.pre()
        self.post()
        with sqlite3.connect(self.path) as db:
            total, failures = db.execute(
                "SELECT tool_calls,tool_failures FROM cycles"
            ).fetchone()
            observations = db.execute(
                "SELECT tool_unknown,tool_error FROM evidence"
            ).fetchone()
        self.assertEqual((total, failures), (7, 1))
        self.assertEqual(observations, (6, 1))

    def test_request_id_collision_between_sessions_is_skipped(self):
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="s1", api_request_id="same-id",
            request_messages=judge_input("First", "working"),
        )
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="s2", api_request_id="same-id",
            request_messages=judge_input("Second", "working"),
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="", api_request_id="same-id",
            response={"assistant_message": {"content": '{"verdict":"done"}'}},
        )
        self.assertFalse(self.path.exists(), "Ambiguous turnless result must be skipped")

    def test_explicit_session_disagreement_with_pending_is_skipped(self):
        self.s.before_auxiliary(
            aux_task="goal_judge", session_id="s1", api_request_id="request-1",
            request_messages=judge_input("First", "working"),
        )
        self.s.after_auxiliary(
            aux_task="goal_judge", session_id="s2", api_request_id="request-1",
            response={"assistant_message": {"content": '{"verdict":"done"}'}},
        )
        self.assertFalse(self.path.exists(), "Mismatch must not mix s1 with s2")

    def test_absent_reference_only_limits_done_not_review(self):
        self._set_contract_fixture()
        self.pre(goal="Track the artifacts", response="I think it is complete")
        self.post(verdict="done")
        with sqlite3.connect(self.path) as db:
            assessment, flags = db.execute(
                "SELECT assessment,flags_json FROM verdict_audits"
            ).fetchone()
        self.assertEqual(assessment, "limited")
        self.assertIn("verification_reference_unconfirmed", flags)

    def test_concurrent_distinct_judge_requests_are_isolated(self):
        self.add_native_goal("s1", "Alpha objective")
        self.add_native_goal("s2", "Beta objective")
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok",
                       result="alpha observation")
        self.s.on_tool(session_id="s2", tool_name="read_file", status="error",
                       result="beta observation")
        for session, goal, request_id in (
            ("s1", "Alpha objective", "r-alpha"),
            ("s2", "Beta objective", "r-beta"),
        ):
            self.s.before_auxiliary(
                aux_task="goal_judge", session_id="", api_request_id=request_id,
                request_messages=judge_input(goal,"Working"),
            )
        for request_id, verdict in (("r-beta", "continue"), ("r-alpha", "done")):
            self.s.after_auxiliary(
                aux_task="goal_judge", session_id="", api_request_id=request_id,
                response={"assistant_message": {"content":
                          '{"verdict":"' + verdict + '","reason":"Fixture"}'}},
            )
        with sqlite3.connect(self.path) as db:
            rows = db.execute(
                "SELECT session_id,verdict,tool_calls,tool_failures FROM cycles"
            ).fetchall()
        self.assertEqual(sorted(rows), [
            ("s1", "done", 1, 0),
            ("s2", "continue", 1, 1),
        ])

    def test_stagnation_hint_is_suppressed_after_full_goal_changes(self):
        from pathlib import Path
        common = "Same prefix with instructions. " * 100
        goal_a = common + "First version"
        goal_b = common + "Second version"
        rendered = goal_a[:2000] + "… [truncated]"
        self.add_native_goal("s1", goal_a)
        with sqlite3.connect(self.path.parent / "state.db") as db:
            item = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            item["contract"] = {"verification": "Review docs/goal.md"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(item),))
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok")
        self.pre(goal=rendered, response="Initial")
        self.post()
        for _ in range(3):
            self.pre(goal=rendered, response="Same answer")
            self.post()
        dbdir = Path(self.temp.name) / "plugin-data" / "goal-supervisor"
        dbdir.mkdir(parents=True)
        with sqlite3.connect(self.path) as src, sqlite3.connect(dbdir / "data.db") as dest:
            src.backup(dest)
        with sqlite3.connect(self.path.parent / "state.db") as db:
            item["goal"] = goal_b
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(item),))
        self.assertIsNone(self.s.on_turn_start(session_id="s1"))

    def test_stagnation_hint_is_suppressed_after_contract_changes(self):
        from pathlib import Path
        self.add_native_goal("s1", "Scoped goal")
        with sqlite3.connect(self.path.parent / "state.db") as db:
            item = json.loads(db.execute("SELECT value FROM state_meta").fetchone()[0])
            item["contract"] = {"verification": "Review docs/scope.md"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(item),))
        self.s.on_tool(session_id="s1", tool_name="terminal", status="ok")
        self.pre(goal="Scoped goal", response="Initial")
        self.post()
        for _ in range(3):
            self.pre(goal="Scoped goal", response="Same answer")
            self.post()
        dbdir = Path(self.temp.name) / "plugin-data" / "goal-supervisor"
        dbdir.mkdir(parents=True)
        with sqlite3.connect(self.path) as src, sqlite3.connect(dbdir / "data.db") as dest:
            src.backup(dest)
        with sqlite3.connect(self.path.parent / "state.db") as db:
            item["contract"] = {"verification": "Review docs/new-scope.md"}
            db.execute("UPDATE state_meta SET value=? WHERE key='goal:s1'",
                       (json.dumps(item),))
        self.assertIsNone(self.s.on_turn_start(session_id="s1"))

    def test_parser_and_prompt_fingerprints(self):
        self.assertEqual(_parse_verdict('{"verdict": "done"}'), "done")
        self.assertEqual(_parse_verdict('```json\n{"verdict":"wait"}\n```'), "wait")
        self.assertEqual(_parse_verdict('{"verdict": "gibberish"}'), "unknown")
        self.assertEqual(_parse_verdict('{"done": false}'), "continue")
        self.assertEqual(_parse_verdict("bad data"), "unknown")
        goal, response = _request_fingerprints(judge_input())
        self.assertEqual(len(goal), 64)
        self.assertEqual(len(response), 64)


if __name__ == "__main__":
    unittest.main(verbosity=2)
