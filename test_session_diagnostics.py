"""Regressions for bounded evidence delivery and goal-scoped telemetry."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from test_support import transaction
import test_progress
from test_core import judge_input


class SessionDiagnosticsTests(unittest.TestCase):
    pass

    def test_feedback_teaches_evidence_first_not_larger_reports(self):
        from progress import feedback_text
        hint=feedback_text("The final audit is incomplete")
        self.assertIn("3,500 characters",hint)
        self.assertIn("first 4,000",hint)
        self.assertIn("Fix real gaps",hint)
        self.assertIn("not just claims",hint)
        self.assertLess(len(feedback_text('"'*4000)),1700)

    def test_report_truncation_is_persisted_and_relayed(self):
        from diagnostics import excerpt_info
        self.assertEqual(excerpt_info("literal … [truncated]"),(len("literal … [truncated]"),False))
        self.assertEqual(excerpt_info("x"*4000+"… [truncated]"),(4000,True))
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            s=fixture.s
            report="x"*4000+"… [truncated]"
            s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
            s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            fixture.goal.update(last_verdict="continue",last_reason="Missing evidence",last_turn_at=time.time(),turns_used=1);fixture.save()
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select visible_report_chars,report_truncated from cycle_diagnostics").fetchone(),(4000,1))
                self.assertIn("judge_report_truncated",db.execute("select flags_json from verdict_audits").fetchone()[0])
            self.assertIn("truncated judge evidence",fixture.advice()["context"])
            self.assertIsNone(fixture.advice())
        finally:fixture.doCleanups()

    def test_paraphrased_no_tool_rejections_and_resume_reset(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            for i,report in enumerate(("All checks pass","Verification succeeded","Everything is finished")):
                turn=f"t{i}"
                fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
                fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
                fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
                fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
                fixture.goal.update(last_verdict="continue",last_reason="Need evidence",last_turn_at=time.time(),turns_used=i+1);fixture.save()
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select turn_observed,no_tool_rejections from cycle_diagnostics order by cycle_id").fetchall(),[(1,1),(1,2),(1,3)])
            self.assertIn("repeated rejection without new tool observations",fixture.advice()["context"])
            fixture.goal["turns_used"]=0;fixture.save()
            fixture.s.on_turn_start(session_id="s",turn_id="resume",user_message=fixture.message())
            fixture.s.on_turn_end(session_id="s",turn_id="resume",assistant_response="Again")
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],"Again"))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(fixture.path) as db:self.assertEqual(db.execute("select no_tool_rejections from cycle_diagnostics order by cycle_id desc limit 1").fetchone(),(1,))
        finally:fixture.doCleanups()

    def test_full_final_response_matches_native_prefix_not_unrelated_text(self):
        from diagnostics import TurnObservation,excerpt_info
        obs=TurnObservation("scope",0)
        text="z"*6843
        obs.finish(text)
        prefix=text[:4000]+"… [truncated]"
        self.assertTrue(obs.matches(prefix,*excerpt_info(prefix)))
        self.assertEqual(obs.final_chars,6843)
        self.assertFalse(obs.matches("q"*4000+"… [truncated]",4000,True))
        self.assertFalse(obs.matches("short",5,False))

    def test_exact_multi_tool_sets_across_rejections_and_changed_result(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            for i in range(4):
                turn=f"turn{i}"
                fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
                for name in ("terminal","read_file"):
                    fixture.s.on_tool(session_id="s",turn_id=turn,tool_name=name,status="ok",
                        args={"path":"private"},result="same" if i<3 else "changed")
                report=f"Different report {i}"
                fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
                fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
                fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
                fixture.goal.update(last_verdict="continue",last_reason="Need evidence",last_turn_at=time.time(),turns_used=i+1);fixture.save()
                if i==2:self.assertIn("repeated exact tool observations",fixture.advice()["context"])
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select repeated_tool_sets from cycle_diagnostics order by cycle_id").fetchall(),[(1,),(2,),(3,),(1,)])
                self.assertNotIn("private", " ".join(db.iterdump()))
        finally:fixture.doCleanups()

    def test_exact_tool_fingerprint_skips_polling_oversized_and_unknown(self):
        from tool_observations import ToolObservations,fingerprint
        obs=ToolObservations()
        for _ in range(6):obs.observe("terminal",{"command":"test"},"unchanged","ok")
        self.assertEqual(obs.summary()[:2],(6,5))
        self.assertTrue(obs.summary()[2])
        obs.observe("process_manage",{"action":"poll"},"running","ok")
        self.assertFalse(obs.summary()[2])
        self.assertEqual(fingerprint("x"*20000,max_chars=1000),"")
        self.assertEqual(fingerprint({"x":float("nan")},max_chars=1000),"")

    def test_known_delegate_error_and_browser_failure_are_separate_observations(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            turn="observed"
            fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
            for _ in range(2):
                fixture.s.on_tool(session_id="s",turn_id=turn,tool_name="delegate_task",status="error",
                    args={"tasks":"[invalid"},result='{"error":"tasks must be a JSON array of task objects; invalid"}\n[Tool loop warning: same_tool_failure_warning]')
                fixture.s.on_tool(session_id="s",turn_id=turn,tool_name="browser_exec",status="error",
                    args={"code":"check"},result='{"error":"stale tab"}')
            fixture.s.on_tool(session_id="s",turn_id=turn,tool_name="browser_exec",status="ok",
                args={"code":"check"},result='{"output":"visible"}')
            report="Need independent verification"
            fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            fixture.goal.update(last_verdict="continue",last_reason="Need evidence",last_turn_at=time.time(),turns_used=1);fixture.save()
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select delegate_input_errors,browser_calls,browser_errors from cycle_diagnostics").fetchone(),(2,3,2))
            hint=fixture.advice()["context"]
            self.assertIn("actual JSON array",hint)
            self.assertIn("ensure_real_tab",hint)
            self.assertIn("do not claim an unobserved interaction",hint)
        finally:fixture.doCleanups()

    def test_native_resume_resets_legacy_todo_streak_without_erasing_history(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            for i in range(3):
                turn=f"turn{i}"
                fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
                fixture.tool()
                report=f"report {i}"
                fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
                fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
                fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
                fixture.goal.update(last_verdict="continue",last_reason="Need evidence",last_turn_at=time.time(),turns_used=i+1);fixture.save()
            fixture.goal["turns_used"]=0;fixture.save()
            hint=fixture.s.on_turn_start(session_id="s",turn_id="resume",user_message=fixture.message())
            self.assertNotIn("possible stagnation",hint["context"])
            fixture.tool()
            report="resumed"
            fixture.s.on_turn_end(session_id="s",turn_id="resume",assistant_response=report)
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            self.assertEqual(fixture.counts(),[1,2,3,1])
        finally:fixture.doCleanups()

    def test_main_provider_overloads_are_not_tool_failures_or_judge_errors(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            turn="api-turn"
            fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
            usage={"input_tokens":100,"output_tokens":20,"cache_read_tokens":900,"cache_write_tokens":5,"reasoning_tokens":7}
            failure=dict(session_id="s",turn_id=turn,api_request_id="req",api_call_count=1,retry_count=0,started_at=1,status_code=503,error={"message":"private"})
            for _ in range(2):fixture.s.on_api_attempt("error",**failure)
            fixture.s.on_api_attempt("success",session_id="s",turn_id=turn,api_request_id="req",api_call_count=2,started_at=2,usage=usage)
            fixture.s.on_api_attempt("success",session_id="s",turn_id="other",api_request_id="late",usage=usage)
            report="response"
            fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(fixture.path) as db:
                row=db.execute("select api_successes,api_errors,http_503,usage_reports,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,reasoning_tokens from cycle_api_usage").fetchone()
                self.assertEqual(row,(1,1,1,1,100,20,900,5,7))
                self.assertEqual(db.execute("select tool_failures from cycles").fetchone(),(0,))
                self.assertEqual(db.execute("select count(*) from attempts").fetchone(),(0,))
                self.assertNotIn("private"," ".join(db.iterdump()))
        finally:fixture.doCleanups()

    def test_first_goal_turn_gets_proactive_budget_hint_not_normal_chat(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            self.assertIsNone(fixture.s.on_turn_start(session_id="s",turn_id="chat",user_message="ordinary chat"))
            hint=fixture.s.on_turn_start(session_id="s",turn_id="goal",user_message=fixture.goal["goal"])
            self.assertIn("evidence budget",hint["context"])
            self.assertIn("Do not omit missing criteria",hint["context"])
            self.assertIsNone(fixture.s.on_turn_start(session_id="s",turn_id="goal",user_message=fixture.goal["goal"]))
        finally:fixture.doCleanups()

    def test_async_child_completion_stays_with_original_goal_after_resume_or_replace(self):
        from progress import scope_hash
        from delegation_observations import summary
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            turn="dispatch"
            fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
            first=scope_hash(fixture.goal)
            kwargs=dict(parent_session_id="s",parent_turn_id=turn,child_session_id="private-child",child_goal="secret task")
            fixture.s.on_subagent("start",**kwargs)
            fixture.s.on_subagent("start",**kwargs)
            fixture.goal["created_at"]=time.time()+5;fixture.save()
            fixture.reload()
            fixture.s.on_turn_start(session_id="s",turn_id="new",user_message=fixture.message())
            second=scope_hash(fixture.goal)
            done=dict(parent_session_id="s",parent_turn_id="new",child_session_id="private-child",
                child_status="completed",child_summary="secret review",tool_call_history=[{"tool_name":"terminal","status":"ok","tool_input":{"secret":"private"}},{"status":"error"}])
            fixture.s.on_subagent("stop",**done)
            fixture.s.on_subagent("stop",**dict(done,child_status="failed"))
            fixture.s.on_subagent("stop",**dict(done,child_session_id="unseen"))
            with transaction(fixture.path) as db:
                self.assertEqual(summary(db,"s",first),(1,1,0,0,0,0,2,1,0))
                self.assertEqual(summary(db,"s",second),(0,0,0,0,0,0,0,0,0))
                dump=" ".join(db.iterdump())
                for raw in ("private-child","secret task","secret review","unseen"):
                    self.assertNotIn(raw,dump)
        finally:fixture.doCleanups()

    def test_native_wait_then_child_completion_keeps_cycle_time_snapshots(self):
        from core import _native_active_delegation_batches
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            turn="dispatch"
            fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
            fixture.s.on_subagent("start",parent_session_id="s",parent_turn_id=turn,child_session_id="child")
            report="Waiting on reviewer"
            fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
            messages=judge_input(fixture.goal["goal"],report)
            for item in messages:
                if item["role"]=="user":
                    item["content"]=item["content"].replace("\n\nCurrent time:","\n\nActive delegations: the agent has 1 delegated subagent batch(es) still running; their results are delivered to it automatically when they finish.\n\nCurrent time:")
            self.assertEqual(_native_active_delegation_batches(messages),1)
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=messages)
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"wait","wait_for_seconds":870}'}})
            fixture.goal.update(last_verdict="wait",last_reason="Wait",last_turn_at=time.time(),turns_used=1);fixture.save()
            fixture.s.on_subagent("stop",parent_session_id="s",parent_turn_id="other",child_session_id="child",child_status="completed",tool_call_history=[{"status":"ok"}])
            turn="next"
            fixture.s.on_turn_start(session_id="s",turn_id=turn,user_message=fixture.message())
            report="Review delivered"
            fixture.s.on_turn_end(session_id="s",turn_id=turn,assistant_response=report)
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"done"}'}})
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select native_active_batches,completed,no_stop_observed,previous_wait from cycle_delegations order by cycle_id").fetchall(),[(1,0,1,0),(0,1,0,1)])
        finally:fixture.doCleanups()

    def test_budget_is_observed_even_if_final_response_is_unavailable(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            fixture.s.on_turn_start(session_id="s",turn_id="t",user_message=fixture.message())
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],"Report"))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select budget_index,turn_observed,no_tool_rejections from cycle_diagnostics").fetchone(),(0,0,0))
        finally:fixture.doCleanups()

    def test_superseded_goal_does_not_inherit_specialized_tool_errors(self):
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            fixture.s.on_turn_start(session_id="s",turn_id="old",user_message=fixture.message())
            for _ in range(3):
                fixture.s.on_tool(session_id="s",turn_id="old",tool_name="browser_exec",status="error",args={},result='{"error":"old"}')
            fixture.goal["created_at"]=time.time()+1;fixture.save()
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],"New goal"))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            with transaction(fixture.path) as db:
                self.assertEqual(db.execute("select browser_errors,turn_observed from cycle_diagnostics").fetchone(),(0,0))
                self.assertNotIn("repeated_browser_error",db.execute("select flags_json from verdict_audits").fetchone()[0])
        finally:fixture.doCleanups()

    def test_report_can_quote_current_time_heading_without_false_truncation(self):
        from core import _native_prompt_sections
        report="Actual output\n\nCurrent time: 12:00 in the artifact\n\nFurther test evidence"
        self.assertEqual(_native_prompt_sections(judge_input("Verify report",report)),("Verify report",report))

    def test_report_exposes_diagnostics_and_legacy_coverage(self):
        from report import main
        from contextlib import redirect_stdout
        from io import StringIO
        fixture=test_progress.ProgressTests();fixture.setUp()
        try:
            fixture.s.on_turn_start(session_id="s",turn_id="t",user_message=fixture.message())
            report="x"*6843
            fixture.s.on_turn_end(session_id="s",turn_id="t",assistant_response=report)
            fixture.s.before_auxiliary(aux_task="goal_judge",session_id="s",request_messages=judge_input(fixture.goal["goal"],report[:4000]+"… [truncated]"))
            fixture.s.after_auxiliary(aux_task="goal_judge",session_id="s",response={"assistant_message":{"content":'{"verdict":"continue"}'}})
            out=StringIO()
            with redirect_stdout(out):self.assertEqual(main([str(fixture.path)]),0)
            self.assertIn("visible_chars=4000 full_chars=6843",out.getvalue())
            self.assertIn("Main API observations",out.getvalue())
            self.assertIn("Delegations at judge time",out.getvalue())
        finally:fixture.doCleanups()
