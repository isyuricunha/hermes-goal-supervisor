"""Targeted regressions for observer inputs and persistence."""
import unittest
import json
import sqlite3
from test_support import transaction
import tempfile
from pathlib import Path


class AuditRegressions(unittest.TestCase):
    pass

    def test_feedback_escaped_length_is_bounded(self):
        from progress import feedback_text
        text = feedback_text('"' * 1200)
        self.assertLess(len(text), 1700)
        self.assertTrue(text.endswith("status messages."))

    def test_invalid_todo_status_or_duplicate_identity(self):
        from progress import todo_snapshot
        item = {"id":"x","content":"task","status":"completed"}
        self.assertTrue(todo_snapshot({"todos":[item]}))
        self.assertEqual(todo_snapshot({"todos":[item,item]}),"")
        self.assertEqual(todo_snapshot({"todos":[dict(item,status="surprise")]}),"")
        self.assertEqual(todo_snapshot({"todos":[dict(item,id="")]}),"")

    def test_todo_snapshot_ignores_non_native_metadata_and_bounds_dict(self):
        from progress import todo_snapshot
        item = {"id":"x","content":"task","status":"completed"}
        self.assertEqual(todo_snapshot({"todos":[item]}),todo_snapshot({"todos":[dict(item,debug=1)]}))
        self.assertNotEqual(todo_snapshot({"todos":[item]}),todo_snapshot({"todos":[dict(item,parent="p")]}))
        self.assertEqual(todo_snapshot({"todos":[dict(item,content="x"*70000)]}),"")
        self.assertEqual(todo_snapshot({"todos":[dict(item,parent=[])]}),"")

    def test_judge_metadata_agrees_with_wrapped_verdict(self):
        from core import _parse_verdict
        from verdict_review import metadata
        raw = 'Result: {"verdict":"blocked","reason":"needs approval"}'
        self.assertEqual(_parse_verdict(raw),"blocked")
        self.assertEqual(metadata(raw),(True,"none"))
        self.assertEqual(_parse_verdict("["*2000+"0"+"]"*2000),"unknown")
        self.assertEqual(metadata("x"*70000),(False,"none"))

    def test_wait_target_does_not_treat_boolean_or_fraction_as_valid(self):
        from verdict_review import metadata
        self.assertEqual(metadata('{"verdict":"wait","wait_on_pid":true}'),(False,"none"))
        self.assertEqual(metadata('{"verdict":"wait","wait_for_seconds":1.9}'),(False,"none"))
        self.assertEqual(metadata('{"verdict":"wait","wait_on_pid":"42"}'),(False,"pid"))

    def test_deep_tool_payload_fails_open(self):
        from contract_evidence import tool_reference_hashes
        deep=[]
        for _ in range(2000): deep=[deep]
        self.assertEqual(tool_reference_hashes(deep,deep),(set(),set()))

    def test_reference_correlation_respects_case_sensitive_paths(self):
        from contract_evidence import anchors
        self.assertFalse(anchors("docs/Result.md") & anchors("docs/result.md"))
        self.assertTrue(anchors("docs/Result.md") & anchors("docs/Result.md"))

    def test_capped_receipts_mark_criterion_history_partial(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            home=Path(d); path=home/"events.db"
            with transaction(home/"state.db") as db:
                db.execute("create table state_meta(key text primary key,value text)")
                db.execute("insert into state_meta values(?,?)",("goal:s",json.dumps({"status":"active","goal":"Ship the project","contract":{"verification":"docs/result.md"}})))
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            for _ in range(65): s.on_tool(session_id="s",tool_name="terminal",status="ok",result="docs/result.md")
            s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(response="docs/result.md"))
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select sampled from criterion_history").fetchone(),(1,))

    def test_contract_history_scope_distinguishes_new_identical_goal(self):
        from core import GoalSupervisor,_digest
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            s=GoalSupervisor(lambda:sqlite3.connect(home/"plugin.db"),lambda:d)
            entry={"status":"active","goal":"goal","contract":{"verification":"docs/result.md"},"created_at":1}
            with transaction(home/"state.db") as db:
                db.execute("create table state_meta(key text primary key,value text)")
                db.execute("insert into state_meta values(?,?)",("goal:s",json.dumps(entry)))
            old=s._contract_bundle("s",_digest("goal"))[1]
            entry["created_at"]=2
            with transaction(home/"state.db") as db: db.execute("update state_meta set value=?",(json.dumps(entry),))
            self.assertNotEqual(old,s._contract_bundle("s",_digest("goal"))[1])

    def test_turnless_resolution_exact_goal_not_shorter_prefix(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            s=GoalSupervisor(lambda:sqlite3.connect(home/"plugin.db"),lambda:d)
            with transaction(home/"state.db") as db:
                db.execute("create table state_meta(key text primary key,value text)")
                for k,g in (("short","Ship"),("long","Ship\n\nVerify everything")):
                    db.execute("insert into state_meta values(?,?)",("goal:"+k,json.dumps({"status":"active","goal":g})))
            self.assertEqual(s._resolve_goal_session(judge_input("Ship\n\nVerify everything")),(d,"long"))

    def test_ambiguous_explicit_and_duplicate_post_do_not_record_cycles(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db"
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            for name in ("a","b"):
                s.before_auxiliary(aux_task="goal_judge",session_id=name,api_request_id="collision",request_messages=judge_input(name))
            post=dict(aux_task="goal_judge",session_id="a",api_request_id="collision",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            s.after_auxiliary(**post)
            s.after_auxiliary(**post)
            self.assertFalse(path.exists())
            s.before_auxiliary(aux_task="goal_judge",session_id="a",api_request_id="valid",request_messages=judge_input("a"))
            post["api_request_id"]="valid"
            s.after_auxiliary(**post)
            s.after_auxiliary(**post)
            with transaction(path) as db:
                self.assertEqual(db.execute("select count(*) from cycles").fetchone(),(1,))

    def test_same_request_id_isolated_by_profile(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            profiles=[Path(d)/"a",Path(d)/"b"]
            for p in profiles:p.mkdir()
            current=[profiles[0]]
            s=GoalSupervisor(lambda:sqlite3.connect(current[0]/"events.db"),lambda:str(current[0]))
            for profile in profiles:
                current[0]=profile
                s.before_auxiliary(aux_task="goal_judge",session_id="same",api_request_id="same",request_messages=judge_input())
            for profile in reversed(profiles):
                current[0]=profile
                s.after_auxiliary(aux_task="goal_judge",api_request_id="same",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            for profile in profiles:
                with transaction(profile/"events.db") as db:
                    self.assertEqual(db.execute("select count(*) from cycles").fetchone(),(1,))

    def test_unconsumed_aux_stream_does_not_create_cycle(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db"
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.on_tool(session_id="s",tool_name="terminal",status="ok",result="ok")
            s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="stream",request_messages=judge_input())
            s.after_auxiliary(aux_task="goal_judge",api_request_id="stream",streaming=True,response=None)
            self.assertFalse(path.exists())
            s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="final",request_messages=judge_input())
            s.after_auxiliary(aux_task="goal_judge",api_request_id="final",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select tool_calls from cycles").fetchone(),(1,))

    def test_unrecognized_prompt_cannot_inherit_previous_pending_hashes(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db"
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input())
            s.after_auxiliary(aux_task="goal_judge",session_id="s",error="provider error")
            s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=[{"role":"user","content":"unknown format"}])
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select goal_hash,response_hash from cycles").fetchone(),("",""))

    def test_contract_change_while_judge_inflight_discards_old_correlation(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);path=home/"events.db"
            entry={"status":"active","goal":"Ship the project","contract":{"verification":"docs/old.md"}}
            with transaction(home/"state.db") as db:
                db.execute("create table state_meta(key text primary key,value text)")
                db.execute("insert into state_meta values(?,?)",("goal:s",json.dumps(entry)))
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.on_tool(session_id="s",tool_name="terminal",status="ok",result="docs/old.md")
            s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(response="docs/old.md"))
            entry["contract"]["verification"]="docs/new.md"
            with transaction(home/"state.db") as db: db.execute("update state_meta set value=?",(json.dumps(entry),))
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select count(*) from contract_checks").fetchone(),(0,))
                self.assertEqual(db.execute("select verdict from cycles").fetchone(),("done",))

    def test_idle_repetition_resets_after_long_gap(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db"
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            def cycle():
                s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input())
                s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            s.on_tool(session_id="s",tool_name="terminal",status="ok");cycle();cycle();cycle()
            with transaction(path) as db:
                db.execute("update cycles set at_utc='2000-01-01T00:00:00+00:00'")
            cycle()
            with transaction(path) as db:
                self.assertEqual(db.execute("select repeated_idle_cycles from cycles order by id desc limit 1").fetchone(),(1,))

    def test_unrelated_session_activity_does_not_age_evidence(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);path=home/"events.db"
            with transaction(home/"state.db") as db:
                db.execute("create table state_meta(key text primary key,value text)")
                db.execute("insert into state_meta values(?,?)",("goal:s",json.dumps({"status":"active","goal":"Ship the project","contract":{"verification":"docs/result.md"}})))
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            def cycle(session,response):
                s.before_auxiliary(aux_task="goal_judge",session_id=session,request_messages=judge_input(response=response))
                s.after_auxiliary(aux_task="goal_judge",session_id=session,response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            s.on_tool(session_id="s",tool_name="terminal",status="ok",result="docs/result.md")
            cycle("s","docs/result.md")
            for i in range(10):cycle("other","working")
            cycle("s","checking")
            with transaction(path) as db:
                self.assertEqual(db.execute("select freshness from criterion_history order by cycle_id desc limit 1").fetchone(),("recent",))

    def test_report_readonly_uri_handles_hash_and_question_mark(self):
        from core import GoalSupervisor
        from report import main
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"history#part?old.db"
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            output=StringIO()
            with patch("sys.argv",["report.py",str(path)]), redirect_stdout(output):
                self.assertEqual(main(),0)
            self.assertIn("1 judge cycles",output.getvalue())
            self.assertEqual([p.name for p in Path(d).iterdir()],[path.name])

    def test_report_handles_empty_uninitialized_database(self):
        from report import main
        from unittest.mock import patch
        from contextlib import redirect_stdout,closing
        from io import StringIO
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"empty.db"
            with closing(sqlite3.connect(path)) as db: pass
            output=StringIO()
            with patch("sys.argv",["report.py",str(path)]), redirect_stdout(output):
                self.assertEqual(main(),0)
            self.assertIn("schema not initialized",output.getvalue())
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("select count(*) from sqlite_master").fetchone(),(0,))

    def test_failed_cycle_write_rolls_back_parent_and_children(self):
        from core import GoalSupervisor
        from test_core import judge_input
        from unittest.mock import patch
        from contextlib import closing
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db"
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            def cycle():
                s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input())
                s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            cycle()
            with patch("core.record_review",side_effect=RuntimeError("fixture failure")):
                with self.assertRaises(RuntimeError):cycle()
            with closing(sqlite3.connect(path)) as db:
                for table in ("cycles","evidence","cycle_progress","verdict_audits"):
                    self.assertEqual(db.execute("select count(*) from "+table).fetchone(),(1,))
            cycle()
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("select count(*) from cycles").fetchone(),(2,))

    def test_native_reason_and_idle_advisory_are_both_delivered(self):
        from test_progress import ProgressTests
        fixture=ProgressTests()
        fixture.setUp()
        try:
            fixture.tool(name="terminal");fixture.cycle()
            for _ in range(3):fixture.cycle()
            result=fixture.advice()["context"]
            self.assertIn("Show build output",result)
            self.assertIn("Three identical",result)
            self.assertIsNone(fixture.advice())
        finally:fixture.doCleanups()

    def test_operational_judge_errors_are_not_replayed_as_rejections(self):
        from test_progress import ProgressTests
        fixture=ProgressTests();fixture.setUp()
        try:
            fixture.cycle()
            for field in ("consecutive_parse_failures","consecutive_transport_failures"):
                fixture.goal[field]=1;fixture.save()
                self.assertIsNone(fixture.advice())
                fixture.goal[field]=0;fixture.save()
            fixture.goal["last_reason"]="no reason provided";fixture.save()
            self.assertIsNone(fixture.advice())
        finally:fixture.doCleanups()

    def test_duplicate_terminal_tool_event_does_not_inflate_counts(self):
        from core import GoalSupervisor
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            for turn in ("t1","t1","t2"):
                s.on_tool(session_id="s",turn_id=turn,tool_call_id="same",tool_name="terminal",status="ok")
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select tool_calls from cycles").fetchone(),(2,))

    def test_new_main_turn_discards_previous_tool_activity_and_late_callback(self):
        from core import GoalSupervisor
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.on_turn_start(session_id="s",turn_id="old")
            s.on_tool(session_id="s",turn_id="old",tool_call_id="a",tool_name="terminal",status="ok")
            s.on_turn_start(session_id="s",turn_id="new")
            s.on_tool(session_id="s",turn_id="old",tool_call_id="b",tool_name="terminal",status="ok")
            s.on_tool(session_id="s",turn_id="new",tool_call_id="c",tool_name="read_file",status="ok")
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select tool_calls from cycles").fetchone(),(1,))
                self.assertEqual(db.execute("select label from receipts").fetchone(),("read_file",))

    def test_late_retry_reply_does_not_consume_new_attempt(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            for attempt in (0,1):
                s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="request",retry_count=attempt,request_messages=judge_input())
            s.after_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="request",retry_count=0,response={"assistant_message":{"content":'{"verdict":"done"}'}})
            self.assertFalse(path.exists())
            s.after_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="request",retry_count=1,response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(path) as db:self.assertEqual(db.execute("select verdict from cycles").fetchone(),("continue",))

    def test_expired_judge_snapshot_is_not_attributed_to_session(self):
        from core import GoalSupervisor
        from test_core import judge_input
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            with patch("core.time.monotonic",return_value=100):
                s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="request",request_messages=judge_input())
            with patch("core.time.monotonic",return_value=1001):
                s.after_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="request",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            self.assertFalse(path.exists())
            self.assertEqual(s._pending,{})

    def test_scope_digest_handles_unpaired_surrogate_without_persisting_it(self):
        from progress import scope_hash,todo_snapshot
        self.assertEqual(len(scope_hash({"goal":"\ud800"})),64)
        self.assertNotEqual(scope_hash({"goal":"\ud800"}),scope_hash({"goal":"\ud801"}))
        self.assertEqual(len(todo_snapshot({"todos":[{"id":"x","content":"\ud800","status":"pending"}]})),64)

    def test_structured_reference_sampling_ignores_arbitrary_objects(self):
        from contract_evidence import tool_reference_hashes,anchors
        class Bad:
            def __str__(self):raise AssertionError("Must not call arbitrary str")
        args={"path":r"docs\Result.md","payload":Bad(),"oversized":"x"*1000000}
        a,b=tool_reference_hashes(args,{"path":r"docs\Result.md"})
        self.assertTrue(a & b)
        self.assertEqual(a & b,anchors(r"docs\Result.md"))
        self.assertEqual(tool_reference_hashes(Bad(),Bad()),(set(),set()))

    def test_boolean_gate_exit_code_is_not_passed(self):
        from core import GoalSupervisor,_digest
        import time
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);s=GoalSupervisor(lambda:sqlite3.connect(home/"events.db"),lambda:d)
            entry={"status":"active","goal":"goal","last_turn_at":time.time(),"gates":[{"command":"check","last_exit_code":False}]}
            with transaction(home/"state.db") as db:
                db.execute("create table state_meta(key text primary key,value text)")
                db.execute("insert into state_meta values(?,?)",("goal:s",json.dumps(entry)))
            s._state((d,"s"))["pending_goal"]=_digest("goal")
            self.assertEqual(s._native_gate_evidence("s")[0][1],"unknown")

    def test_blocked_and_cancelled_tool_events_remain_non_success(self):
        from core import GoalSupervisor
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            for status in ("blocked","cancelled"):
                s.on_tool(session_id="s",tool_name="terminal",status=status,result="docs/result.md")
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select tool_ok,tool_error,tool_unknown from evidence").fetchone(),(0,0,2))
                self.assertEqual(db.execute("select outcome from receipts order by rowid").fetchall(),[("blocked",),("cancelled",)])

    def test_sqlite_transaction_fixture_commits_and_closes(self):
        from test_support import transaction
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"test.db"
            with transaction(path) as db:
                db.execute("create table records(value text)")
                db.execute("insert into records values('ok')")
            with self.assertRaises(sqlite3.ProgrammingError):db.execute("select 1")
            with transaction(path) as other:
                self.assertEqual(other.execute("select value from records").fetchone(),("ok",))

    def test_inflight_judge_does_not_consume_newer_tool_activity(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.on_turn_start(session_id="s",turn_id="old")
            s.on_tool(session_id="s",turn_id="old",tool_name="terminal",status="ok")
            s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="old",request_messages=judge_input())
            s.on_turn_start(session_id="s",turn_id="new")
            s.on_tool(session_id="s",turn_id="new",tool_name="read_file",status="ok")
            s.after_auxiliary(aux_task="goal_judge",api_request_id="old",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            self.assertFalse(path.exists())
            s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="new",request_messages=judge_input())
            s.after_auxiliary(aux_task="goal_judge",api_request_id="new",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(path) as db:
                self.assertEqual(db.execute("select verdict,tool_calls from cycles").fetchone(),("continue",1))
                self.assertEqual(db.execute("select label from receipts").fetchone(),("read_file",))

    def test_request_id_snapshots_do_not_leave_raw_report_in_session_state(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            s=GoalSupervisor(lambda:sqlite3.connect(Path(d)/"events.db"),lambda:d)
            s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="request",request_messages=judge_input(response="transient report"))
            state=s._sessions[(d,"s")]
            self.assertEqual(state["pending_report"],"")
            s.after_auxiliary(aux_task="goal_judge",api_request_id="request",error="provider failed")
            self.assertEqual(state["pending_report"],"")
            self.assertEqual(s._pending,{})

    def test_database_recreation_recovers_schema_without_plugin_reload(self):
        from core import GoalSupervisor
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            def cycle():
                s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            cycle()
            with transaction(path) as db:self.assertEqual(db.execute("pragma user_version").fetchone(),(1,))
            path.unlink()
            cycle()
            with transaction(path) as db:
                self.assertEqual(db.execute("select count(*) from cycles").fetchone(),(1,))
                db.execute("pragma user_version=99")
            with self.assertRaises(sqlite3.DatabaseError):cycle()
            with transaction(path) as db:self.assertEqual(db.execute("pragma user_version").fetchone(),(99,))

    def test_native_state_decoder_rejects_large_and_deep_values(self):
        from core import _decode_native_state
        self.assertEqual(_decode_native_state("["*2000+"0"+"]"*2000),{})
        self.assertEqual(_decode_native_state('{"goal":"'+"x"*1048576+'"}'),{})
        self.assertEqual(_decode_native_state('{"goal":"safe"}'),{"goal":"safe"})

    def test_turnless_goal_resolution_survives_many_finished_historical_goals(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);s=GoalSupervisor(lambda:sqlite3.connect(home/"events.db"),lambda:d)
            with transaction(home/"state.db") as db:
                try:db.execute("select json_valid('{}')").fetchone()
                except sqlite3.OperationalError:self.skipTest("SQLite JSON1 unavailable")
                db.execute("create table state_meta(key text primary key,value text)")
                db.executemany("insert into state_meta values(?,?)",[(f"goal:{i}",'{"status":"done","goal":"old"}') for i in range(2010)])
                db.execute("insert into state_meta values(?,?)",("goal:active",'{"status":"active","goal":"Ship the project"}'))
            self.assertEqual(s._resolve_goal_session(judge_input()),(d,"active"))

    def test_todo_replay_is_visible_in_verdict_audit_flags(self):
        from test_progress import ProgressTests
        fixture=ProgressTests();fixture.setUp()
        try:
            for _ in range(2):
                fixture.tool(name="terminal")
                for i in range(5):fixture.tool(revision=i)
                fixture.cycle()
            with transaction(fixture.path) as db:
                assessment,flags=db.execute("select assessment,flags_json from verdict_audits order by cycle_id desc limit 1").fetchone()
                self.assertEqual(assessment,"review")
                self.assertIn("repeated_todo_replay",json.loads(flags))
        finally:fixture.doCleanups()

    def test_report_session_filter_and_limit(self):
        from core import GoalSupervisor
        from report import main
        from contextlib import redirect_stdout,redirect_stderr
        from io import StringIO
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            for session in ("a","b","a"):
                s.after_auxiliary(aux_task="goal_judge",session_id=session,response={"assistant_message":{"content":'{"verdict":"done"}'}})
            out=StringIO()
            with redirect_stdout(out):self.assertEqual(main([str(path),"--session","a","--limit","2"]),0)
            self.assertEqual(out.getvalue().count("session=a "),2)
            self.assertNotIn("session=b ",out.getvalue())
            with redirect_stderr(StringIO()),self.assertRaises(SystemExit):main([str(path),"--limit","101"])

    def test_schema_initialization_never_writes_native_state_database(self):
        from core import GoalSupervisor
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);native=home/"state.db"
            with transaction(native) as db:
                db.execute("create table state_meta(key text primary key,value text)")
                db.execute("insert into state_meta values('goal:s','{}')")
            before=native.read_bytes()
            s=GoalSupervisor(lambda:sqlite3.connect(home/"events.db"),lambda:d)
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            self.assertEqual(native.read_bytes(),before)

    def test_malformed_historical_timestamp_cannot_drop_new_cycle(self):
        from core import GoalSupervisor
        from test_core import judge_input
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            def cycle():
                s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input())
                s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            s.on_tool(session_id="s",tool_name="terminal",status="ok");cycle();cycle()
            with transaction(path) as db:db.execute("update cycles set at_utc='corrupt' where id=(select max(id) from cycles)")
            cycle()
            with transaction(path) as db:
                self.assertEqual(db.execute("select count(*) from cycles").fetchone(),(3,))
                self.assertEqual(db.execute("select repeated_idle_cycles from cycles order by id desc limit 1").fetchone(),(1,))

    def test_ambiguous_duplicate_and_nested_judge_json_is_unknown(self):
        from core import _parse_verdict
        from verdict_review import metadata
        for raw in ('{"verdict":"done","verdict":"blocked"}',
                    'broken {"outer":{"verdict":"done"}',
                    'Result {"verdict":"done"} then {"verdict":"blocked"}',
                    '{"verdict":"done","value":NaN}'):
            self.assertEqual(_parse_verdict(raw),"unknown",raw)
            self.assertEqual(metadata(raw),(False,"none"),raw)
        self.assertEqual(_parse_verdict('Result: {"verdict":"continue"} end'),"continue")

    def test_native_content_parts_are_bounded_and_not_coerced(self):
        from core import _message_text,_request_fingerprints
        class Bad:
            def __str__(self):raise AssertionError("not text")
        self.assertEqual(_message_text({"content":[{"text":Bad()},{"text":"ok"}]}),"ok")
        self.assertEqual(_message_text({"content":"x"*262145}),"")
        self.assertEqual(_message_text({"content":[{"text":"x"*200000},{"text":"y"*100000}]}),"")
        self.assertEqual(_request_fingerprints([{"role":"user","content":"x"*262145}]),("",""))

    def test_reference_sampling_marks_truncation_and_avoids_partial_tail(self):
        from contract_evidence import tool_reference_observation,anchors,evaluate
        path="docs/result.md"
        args,outputs,partial=tool_reference_observation(None,"x "*16377+path+".longer")
        self.assertTrue(partial)
        self.assertFalse(outputs & anchors(path))
        checks=evaluate([("verification",0,path)],path,[{"arg_refs":args,"output_refs":outputs,"outcome":"ok","sampled":partial}])
        self.assertTrue(checks[0]["_sampled"])
        self.assertEqual(checks[0]["correlated_hits"],0)

    def test_failed_cycle_does_not_keep_consumed_raw_report_or_tool_activity(self):
        from core import GoalSupervisor
        from test_core import judge_input
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            s=GoalSupervisor(lambda:sqlite3.connect(Path(d)/"events.db"),lambda:d)
            s.on_tool(session_id="s",tool_name="terminal",status="ok")
            s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(response="private transient report"))
            with patch.object(s,"_record_cycle",side_effect=sqlite3.OperationalError("fixture")),self.assertRaises(sqlite3.OperationalError):
                s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            state=s._sessions[(d,"s")]
            self.assertEqual(state["pending_report"],"")
            self.assertEqual(state["tool_calls"],0)
            self.assertEqual(state["references"],[])

    def test_report_honors_profile_home_environment(self):
        from core import GoalSupervisor
        from report import main
        from unittest.mock import patch
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"plugin-data/goal-supervisor/data.db";path.parent.mkdir(parents=True)
            s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.after_auxiliary(aux_task="goal_judge",session_id="profile",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            output=StringIO()
            with patch.dict("os.environ",{"HERMES_HOME":d}),redirect_stdout(output):
                self.assertEqual(main([]),0)
            self.assertIn("session=profile",output.getvalue())

    def test_report_handles_corrupt_audit_metadata_without_disclosing_raw_value(self):
        from core import GoalSupervisor
        from report import main
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db";s=GoalSupervisor(lambda:sqlite3.connect(path),lambda:d)
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(path) as db:db.execute("update verdict_audits set flags_json=?",(json.dumps(["raw private content with spaces"]),))
            output=StringIO()
            with redirect_stdout(output):self.assertEqual(main([str(path)]),0)
            self.assertIn("audit_metadata_unavailable",output.getvalue())
            self.assertNotIn("raw private content",output.getvalue())

    def test_pending_request_snapshot_is_immutable_and_named(self):
        from core import GoalSupervisor,PendingJudge
        from test_core import judge_input
        from dataclasses import FrozenInstanceError
        with tempfile.TemporaryDirectory() as d:
            s=GoalSupervisor(lambda:sqlite3.connect(Path(d)/"events.db"),lambda:d)
            s.before_auxiliary(aux_task="goal_judge",session_id="s",api_request_id="id",request_messages=judge_input())
            pending=s._pending[(d,"id")]
            self.assertIsInstance(pending,PendingJudge)
            self.assertEqual(pending.key,(d,"s"))
            self.assertIsInstance(pending.criteria,tuple)
            with self.assertRaises(FrozenInstanceError):pending.report="mutated"

    def test_duplicate_pre_llm_turn_does_not_discard_observed_tools(self):
        from core import GoalSupervisor
        with tempfile.TemporaryDirectory() as d:
            s=GoalSupervisor(lambda:sqlite3.connect(Path(d)/"events.db"),lambda:d)
            s.on_turn_start(session_id="s",turn_id="same")
            s.on_tool(session_id="s",turn_id="same",tool_name="terminal",status="ok")
            s.on_turn_start(session_id="s",turn_id="same")
            self.assertEqual(s._sessions[(d,"s")]["tool_calls"],1)

    def test_concurrent_observers_serialize_cycle_streaks_and_children(self):
        from core import GoalSupervisor
        from test_core import judge_input
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"events.db"
            def new():return GoalSupervisor(lambda:sqlite3.connect(path,timeout=5),lambda:d)
            initial=new()
            initial.on_tool(session_id="s",tool_name="terminal",status="ok")
            initial.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input())
            initial.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(path) as db:self.assertEqual(db.execute("pragma journal_mode=wal").fetchone(),("wal",))
            barrier=Barrier(2,timeout=5)
            def worker():
                s=new()
                s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input())
                barrier.wait()
                s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with ThreadPoolExecutor(max_workers=2) as pool:
                for future in (pool.submit(worker),pool.submit(worker)):future.result(timeout=10)
            with transaction(path) as db:
                self.assertEqual(db.execute("select repeated_idle_cycles from cycles order by id").fetchall(),[(0,),(1,),(2,)])
                self.assertEqual(db.execute("pragma integrity_check").fetchone(),("ok",))
                for table in ("evidence","cycle_progress","verdict_audits"):
                    self.assertEqual(db.execute("select count(*) from "+table).fetchone(),(3,))
