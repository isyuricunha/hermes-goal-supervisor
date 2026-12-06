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
