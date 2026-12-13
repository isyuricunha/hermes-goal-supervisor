"""Optional integration with an existing Hermes checkout and its interpreter.

Run with HERMES_NATIVE_SOURCE pointing to the checkout. The subprocess uses
an isolated temporary profile and a simulated judge, never a live provider.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("HERMES_NATIVE_SOURCE"), "native Hermes checkout not requested")
class NativeIntegrationTests(unittest.TestCase):
    def test_native_goal_todo_and_persistence(self):
        root = Path(__file__).resolve().parent
        source = Path(os.environ["HERMES_NATIVE_SOURCE"]).resolve()
        with tempfile.TemporaryDirectory(prefix="goal-supervisor-native-") as profile:
            env = dict(os.environ, HERMES_HOME=profile, PYTHONDONTWRITEBYTECODE="1",
                       PYTHONPATH=os.pathsep.join((str(root), str(source))))
            # Hermes 1.0 uses a store-managed Python with bootstrap-selected
            # dependencies. A bare sys.executable child loses that environment.
            sys.path.insert(0, str(source))
            try:
                from hermes_cli._launchers import runtime_command
            except ImportError:
                command = [sys.executable, "-B", "-c", NATIVE_PROBE]
            else:
                code = f"import sys; sys.path.insert(0, {str(root)!r})\n" + NATIVE_PROBE
                command = runtime_command(source, code=code, home=profile)
            finally:
                sys.path.remove(str(source))
            result = subprocess.run(
                command, cwd=root, env=env, text=True, capture_output=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


NATIVE_PROBE = """
from pathlib import Path
import os
import sqlite3
import json
from contextlib import closing
from unittest.mock import patch
from types import SimpleNamespace
from agent.turn_context import _collect_pre_llm_call_context
from hermes_cli.goals import (
    GoalManager, GoalContract, load_goal, JUDGE_USER_PROMPT_WITH_CONTRACT_TEMPLATE,
)
from tools.todo_tool import TodoStore, todo_tool
from core import GoalSupervisor
from progress import todo_snapshot
from plugins.plugin_storage import plugin_db

home = Path(os.environ["HERMES_HOME"])
dbpath = home / "plugin-data" / "goal-supervisor" / "data.db"
dbpath.parent.mkdir(parents=True)
session = "goal-supervisor-probe"
supervisor = GoalSupervisor(lambda: plugin_db("goal-supervisor"), lambda: str(home))
manager = GoalManager(session)
manager.set("Verify routes", contract=GoalContract(verification="Show GET and build output"))
store = TodoStore()
todo_tool([{"id": "1", "content": "Verify routes", "status": "completed"}], store=store)
reason = "Missing build output from the final report."

def judge(goal, last_response, **kwargs):
    prompt = JUDGE_USER_PROMPT_WITH_CONTRACT_TEMPLATE.format(
        goal=goal, contract_block=kwargs["contract"].render_block(),
        response=last_response, background_block="", current_time="now",
    )
    supervisor.before_auxiliary(
        aux_task="goal_judge", session_id=session, api_request_id="probe",
        request_messages=[{"role": "user", "content": prompt}],
    )
    supervisor.after_auxiliary(
        aux_task="goal_judge", api_request_id="probe",
        response={"assistant_message": {"content": json.dumps({
            "verdict": "continue", "reason": reason,
        })}},
    )
    return "continue", reason, False, None, False

with patch(GoalManager.__module__ + ".judge_goal", side_effect=judge):
    supervisor.on_turn_start(session_id=session,turn_id="initial",
                             user_message=manager.next_continuation_prompt())
    for cycle in range(3):
        turn_id = "initial" if cycle == 0 else f"continuation-{cycle-1}"
        for _ in range(5):
            result = todo_tool([], merge=True, store=store)
            assert todo_snapshot(result)
            supervisor.on_tool(
                session_id=session, turn_id=turn_id, tool_name="todo_list", status="ok",
                args={"todos": [], "merge": True}, result=result,
            )
        final = "Guardrail stopped repeated updates."
        supervisor.on_turn_end(session_id=session,turn_id=turn_id,assistant_response=final)
        decision = manager.evaluate_after_turn(final)
        assert decision["verdict"] == "continue"
        saved = load_goal(session)
        assert saved is not None and saved.last_reason == reason
        agent = SimpleNamespace(session_id=session, model="fixture", platform="test")
        def invoke(name, **kwargs):
            assert name == "pre_llm_call"
            return [supervisor.on_turn_start(**kwargs)]
        blocks = []
        with patch("hermes_cli.lifecycle.invoke_hook", side_effect=invoke):
            context = _collect_pre_llm_call_context(
                agent, effective_task_id="fixture", turn_id=f"continuation-{cycle}",
                original_user_message=decision["continuation_prompt"],
                messages=[], conversation_history=[], blocks=blocks,
            )
            duplicate = _collect_pre_llm_call_context(
                agent, effective_task_id="fixture", turn_id=f"continuation-{cycle}",
                original_user_message=decision["continuation_prompt"],
                messages=[], conversation_history=[], blocks=blocks,
            )
        assert context and reason in context, context
        assert not duplicate and not blocks
        assert ("possible stagnation" in context) == (cycle == 2), context

with closing(sqlite3.connect(dbpath)) as db:
    counts = db.execute(
        "SELECT repeated_todo_cycles FROM cycle_progress ORDER BY cycle_id"
    ).fetchall()
    assert counts == [(1,), (2,), (3,)], counts
    assert reason not in " ".join(db.iterdump())
assert load_goal(session).status == "active"

# Real judge prompt construction: only replace the paid provider boundary.
session = "native-judge-window-probe"
manager = GoalManager(session)
manager.set("Verify all page criteria", contract=GoalContract(verification="Show actual checks"))
supervisor = GoalSupervisor(lambda: plugin_db("goal-supervisor"), lambda: str(home))
reason = "The evidence after the first 4000 characters was not visible."
def provider_boundary(call_llm, system_prompt, user_prompt, timeout):
    supervisor.before_auxiliary(aux_task="goal_judge", session_id=session,
        api_request_id="native-window", request_messages=[
            {"role":"system","content":system_prompt},{"role":"user","content":user_prompt}])
    raw = json.dumps({"verdict":"continue","reason":reason})
    supervisor.after_auxiliary(aux_task="goal_judge",api_request_id="native-window",
        response={"assistant_message":{"content":raw}})
    return raw
with patch(GoalManager.__module__ + "._call_goal_judge_llm",side_effect=provider_boundary):
    for i in range(3):
        turn = f"window-{i}"
        prompt = manager.next_continuation_prompt()
        context = supervisor.on_turn_start(session_id=session,turn_id=turn,user_message=prompt)
        if i == 0:
            assert "evidence budget" in context["context"], context
        if i == 1:
            assert "truncated judge evidence" in context["context"], context
        report = "Actual check evidence " + ("x" * 6800) + str(i)
        supervisor.on_api_attempt("success", session_id=session,turn_id=turn,
            api_request_id=f"main-{i}",usage={"input_tokens":100,"output_tokens":30,
                "cache_read_tokens":900,"cache_write_tokens":0,"reasoning_tokens":5})
        supervisor.on_turn_end(session_id=session,turn_id=turn,assistant_response=report)
        decision=manager.evaluate_after_turn(report)
        assert decision["verdict"]=="continue",decision
    advice=supervisor.on_turn_start(session_id=session,turn_id="next",user_message=manager.next_continuation_prompt())
    assert "repeated rejection without new tool observations" in advice["context"], advice
with closing(sqlite3.connect(dbpath)) as db:
    rows=db.execute("SELECT d.visible_report_chars,d.full_report_chars,d.report_truncated,d.no_tool_rejections "
        "FROM cycle_diagnostics d JOIN cycles c ON c.id=d.cycle_id WHERE c.session_id=? ORDER BY c.id",(session,)).fetchall()
    assert rows==[(4000,len(report),1,1),(4000,len(report),1,2),(4000,len(report),1,3)],rows
    assert db.execute("SELECT count(*) FROM cycle_api_usage u JOIN cycles c ON c.id=u.cycle_id "
        "WHERE c.session_id=? AND u.cache_read_tokens=900",(session,)).fetchone()==(3,)
    assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
"""


if __name__ == "__main__":
    unittest.main()
