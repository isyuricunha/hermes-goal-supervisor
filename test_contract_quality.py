import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from core import GoalSupervisor

class ContractQualityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.data = self.home / "plugin-data" / "goal-supervisor"
        self.data.mkdir(parents=True)
        self.supervisor = GoalSupervisor(lambda: sqlite3.connect(self.data / "data.db"), lambda: str(self.home))
        with closing(sqlite3.connect(self.home / "state.db")) as db, db:
            db.execute("CREATE TABLE state_meta(key TEXT PRIMARY KEY,value TEXT)")

    def state(self, session, verify, constraints="Preserve applied migrations and regression tests.", status="active"):
        entry = {"status":status, "goal":"Remove active dependency on a legacy provider", "contract":{"outcome":"No active dependency", "verification":verify, "constraints":constraints}}
        with closing(sqlite3.connect(self.home / "state.db")) as db, db:
            db.execute("INSERT OR REPLACE INTO state_meta VALUES (?,?)", ("goal:"+session,json.dumps(entry)))
        return entry

    def test_broad_negative_scan_gets_one_advisory(self):
        self.state("s", "Run `grep -ri 'legacy' .` and confirm no matches in source and dependency files.")
        result=self.supervisor.on_turn_start(session_id="s")
        self.assertIsNotNone(result)
        self.assertIn("contract", result["context"].lower())
        self.assertIn("Do not", result["context"])
        self.assertIsNone(self.supervisor.on_turn_start(session_id="s"))

    def test_scoped_scan_and_exclusions_no_warning(self):
        for verify in ("Run `grep -r legacy src/runtime` and confirm no matches.", "Search the entire repository with grep for legacy and require zero matches, excluding immutable migrations and negative tests.", "Run test suite and check output"):
            with self.subTest(verify=verify):
                self.state("s", verify)
                self.assertIsNone(self.supervisor.on_turn_start(session_id="s"))

    def test_advisory_is_session_and_scope_bound(self):
        self.state("s", "Run `rg legacy .` and confirm zero matches.")
        self.assertIsNone(self.supervisor.on_turn_start(session_id="other"))
        self.assertIsNone(self.supervisor.on_turn_start(session_id="s",parent_session_id="parent"))
        self.assertIsNotNone(self.supervisor.on_turn_start(session_id="s"))
        self.state("s","Run `rg old .` and confirm zero matches.")
        self.assertIsNotNone(self.supervisor.on_turn_start(session_id="s"))
        self.state("s","Run `rg old .` and confirm zero matches.",status="paused")
        self.assertIsNone(self.supervisor.on_turn_start(session_id="s"))

    def test_blocked_verdict_remains_native_but_risk_is_audited(self):
        e=self.state("s", "Run `grep -ri 'legacy' .` and confirm no matches in source and dependency files.")
        prompt=[{"role":"user","content":"Goal:\n"+e["goal"]+"\n\nAgent's most recent response:\nRuntime references removed; historical tests remain.\n\nCurrent time: now"}]
        self.supervisor.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="a",request_messages=prompt)
        self.supervisor.after_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="a",provider="test",model="test",response={"assistant_message":{"content":'{"verdict":"blocked","reason":"Literal hits remain"}'}})
        with closing(sqlite3.connect(self.data / "data.db")) as db:
            verdict,assessment,flags=db.execute("SELECT verdict,assessment,flags_json FROM verdict_audits").fetchone()
        self.assertEqual(verdict,"blocked")
        self.assertEqual(assessment,"review")
        self.assertIn("broad_negative_text_scan",json.loads(flags))
