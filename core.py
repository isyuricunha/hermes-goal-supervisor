"""Read-only, privacy-minimizing telemetry and bounded advice for Hermes /goal.

Never reads project files, intercepts responses, makes LLM calls, or alters goal state.
Tool activity is NOT evidence of completed work. An anomaly is only a signal for review.
Persist only counters, model names, opaque digests and judge verdicts.
"""

from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass
from hashlib import sha256
import json
from contextlib import closing
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

try:
    from .contract_evidence import contract_fields, evaluate, tool_reference_observation
    from .progress import todo_snapshot, scope_hash as progress_scope_hash, continuation_matches, feedback_text
    from .judge_payload import parse_object
    from .delegation_observations import initialize as init_delegations, start as start_delegation, stop as stop_delegation, record as record_delegations, prune as prune_delegations
    from .diagnostics import TurnObservation, initialize as init_diagnostics, record as record_diagnostics, prune as prune_diagnostics
    from .contract_quality import contract_quality_flags
    from .history import initialize as init_history, record as record_history, prune as prune_history
    from .verdict_review import initialize as init_review, audit as record_review, prune as prune_review, metadata as review_metadata
except ImportError:  # Standalone offline tests import core.py directly.
    from contract_evidence import contract_fields, evaluate, tool_reference_observation
    from progress import todo_snapshot, scope_hash as progress_scope_hash, continuation_matches, feedback_text
    from judge_payload import parse_object
    from delegation_observations import initialize as init_delegations, start as start_delegation, stop as stop_delegation, record as record_delegations, prune as prune_delegations
    from diagnostics import TurnObservation, initialize as init_diagnostics, record as record_diagnostics, prune as prune_diagnostics
    from contract_quality import contract_quality_flags
    from history import initialize as init_history, record as record_history, prune as prune_history
    from verdict_review import initialize as init_review, audit as record_review, prune as prune_review, metadata as review_metadata

_VALID_VERDICTS = {"done", "continue", "blocked", "wait"}
_MAX_SESSIONS = 512
_MAX_TOOL_NAMES = 64
_MAX_TOOL_EVENT_IDS = 256
_MAX_CYCLES = 5000
_MAX_ATTEMPTS = 3000
_MAX_PENDING = 512
_MAX_NATIVE_STATE_CHARS = 1_048_576
_PENDING_TTL_SECONDS = 900
_PRUNE_EVERY = 100


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8", "replace")).hexdigest() if text else ""


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _decode_native_state(raw: Any) -> dict:
    if not isinstance(raw, str) or len(raw) > _MAX_NATIVE_STATE_CHARS:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _recent_timestamp(value: Any, seconds: int = 900) -> bool:
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            return False
        return 0 <= (datetime.now(timezone.utc) - timestamp).total_seconds() <= seconds
    except (TypeError, ValueError, OverflowError):
        return False


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _message_text(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    value = message.get("content")
    limit = 262144
    if isinstance(value, str):
        return value if len(value) <= limit else ""
    if isinstance(value, list) and len(value) <= 128:
        parts = []
        total = 0
        for part in value:
            text = part.get("text") if isinstance(part, dict) else None
            if not isinstance(text, str):
                continue
            total += len(text) + 1
            if total > limit:
                return ""
            parts.append(text)
        return "\n".join(parts)
    return ""


_GOAL_BOUNDARIES = (
    "\n\nCompletion contract (the authoritative definition of done):\n",
    "\n\nAdditional criteria the user added mid-loop "
    "(all must also be satisfied for the goal to be DONE):\n",
    "\n\nAgent's most recent response:\n",
)
_RESPONSE_BOUNDARIES = (
    "\n\nBackground processes the agent currently has running",
    "\n\nActive delegations:",
    "\n\nCurrent time:",
)


def _native_prompt_sections(messages: Any) -> tuple[str, str]:
    """Extract the whole native /goal goal and report; never split on blank lines.

    Reject unfamiliar formats instead of accidentally comparing only the first
    paragraph or attributing arbitrary user messages to a goal.
    """
    if not isinstance(messages, list):
        return "", ""
    user_text = next((_message_text(m) for m in reversed(messages)
                     if _as_dict(m).get("role") == "user"), "")
    prefix = "Goal:\n"
    if not user_text.startswith(prefix):
        return "", ""
    starts = [user_text.find(boundary, len(prefix)) for boundary in _GOAL_BOUNDARIES]
    starts = [index for index in starts if index >= 0]
    if not starts:
        return "", ""
    goal = user_text[len(prefix):min(starts)]
    marker = "Agent's most recent response:\n"
    report_start = user_text.find(marker, min(starts))
    if report_start < 0:
        return "", ""
    report = user_text[report_start + len(marker):]
    # The native Current time footer comes after the entire response and
    # optional background block. A report may itself quote that heading.
    footer = report.rfind("\n\nCurrent time:")
    if footer < 0:
        return "", ""
    report = report[:footer]
    # Only the exact native background/delegation headings mark an appended
    # block. Preserve report paragraphs and earlier Current time quotations.
    positions = [report.rfind(boundary) for boundary in _RESPONSE_BOUNDARIES[:2]]
    positions = [index for index in positions if index >= 0]
    if positions:
        report = report[:min(positions)]
    return goal, report


def _native_active_delegation_batches(messages: Any) -> int | None:
    if not isinstance(messages,list):
        return None
    user_text = next((_message_text(m) for m in reversed(messages)
                     if _as_dict(m).get("role") == "user"),"")
    goal,report = _native_prompt_sections(messages)
    if not goal or not report:
        return None
    # The native template puts this exact block immediately before Current time.
    end = user_text.rfind("\n\nCurrent time:")
    if end < 0:
        return None
    pattern = (r"\n\nActive delegations: the agent has ([0-9]{1,6}) delegated "
               r"subagent batch\(es\) still running; their results are delivered "
               r"to it automatically when they finish\.$")
    match = re.search(pattern,user_text[:end])
    return int(match.group(1)) if match else 0


def _request_fingerprints(messages: Any) -> tuple[str, str]:
    """Hash the full rendered goal and agent report; store neither in the DB."""
    goal, report = _native_prompt_sections(messages)
    return _digest(goal), _digest(report)


def _parse_verdict(raw: str) -> str:
    """Parse a structured verdict conservatively; invalid replies remain unknown."""
    data = parse_object(raw)
    if data is None:
        return "unknown"
    verdict = data.get("verdict")
    if isinstance(verdict, str):
        return verdict.strip().lower() if verdict.strip().lower() in _VALID_VERDICTS else "unknown"
    if isinstance(data.get("done"), bool):
        return "done" if data["done"] else "continue"
    return "unknown"


def _response_content(response: Any) -> str:
    data = _as_dict(response)
    # post_auxiliary_call passes a sanitized provider result object.
    message = _as_dict(data.get("assistant_message"))
    return _message_text(message)


@dataclass(frozen=True)
class PendingJudge:
    key: tuple[str, str]
    goal_hash: str
    response_hash: str
    criteria: tuple
    report: str
    contract_scope: str
    progress_scope: str
    retry_count: Any
    started_at: Any
    observed_at: float
    turn_id: str
    activity_epoch: int
    delegation_batches: int | None


class GoalSupervisor:
    """One observer per plugin load; counters are isolated by Hermes home + session."""

    def __init__(self, db_factory: Callable, profile_factory: Callable):
        self._db_factory = db_factory
        self._profile_factory = profile_factory
        self._lock = threading.RLock()
        self._sessions: dict[tuple[str, str], dict] = {}
        self._pending: dict[tuple[str, str], PendingJudge | None] = {}
        self._nudged_cycles: dict[tuple[str, str], tuple[int, float]] = {}
        self._contract_warned: dict[tuple[str, str], str] = {}
        self._feedback_seen: dict[tuple[str, str], tuple] = {}

    def _key(self, kwargs: dict) -> tuple[str, str] | None:
        session = kwargs.get("session_id")
        if not isinstance(session, str) or not session.strip():
            return None  # Never mix unidentified or concurrent sessions.
        return str(self._profile_factory()), session.strip()

    def _state(self, key: tuple[str, str]) -> dict:
        if key not in self._sessions:
            if len(self._sessions) >= _MAX_SESSIONS:
                # Bounded memory; evict oldest insertion, never a random active session.
                self._sessions.pop(next(iter(self._sessions)))
            self._sessions[key] = {
                "tool_calls": 0, "tool_failures": 0, "names": set(), "tool_event_ids": set(),
                "pending_goal": "", "pending_response": "",
                "receipts": [], "references": [],
                "pending_criteria": [], "pending_report": "", "pending_scope": "",
                "todo_only": True, "todo_state": "", "todo_changed": False,
                "todo_calls": 0, "todo_unknown": False,
                "progress_scope": "", "active_turn_id": "", "activity_epoch": 0,
                "observation": TurnObservation(), "pending_delegation_batches": None,
            }
        return self._sessions[key]

    def on_tool(self, **kwargs) -> None:
        key = self._key(kwargs)
        if key is None:
            return
        with self._lock:
            state = self._state(key)
            turn_id, call_id = kwargs.get("turn_id"), kwargs.get("tool_call_id")
            if state["active_turn_id"] and turn_id and turn_id != state["active_turn_id"]:
                return  # Late terminal callback from a different main turn.
            if isinstance(turn_id, str) and turn_id and isinstance(call_id, str) and call_id:
                event_id = (turn_id, call_id)
                if event_id in state["tool_event_ids"]:
                    return
                if len(state["tool_event_ids"]) < _MAX_TOOL_EVENT_IDS:
                    state["tool_event_ids"].add(event_id)
            state["tool_calls"] += 1
            state["activity_epoch"] += 1
            name = kwargs.get("tool_name")
            if isinstance(name, str) and len(state["names"]) < _MAX_TOOL_NAMES:
                state["names"].add(name)
            status = kwargs.get("status")
            # Fail closed on unfamiliar status values: they are not errors.
            # Unknown plugin/tool status formats must not inflate failures.
            normalized = status.strip().lower() if isinstance(status, str) else ""
            if normalized in {"ok", "success"}:
                outcome = "ok"
            elif normalized in {"error", "failed", "failure", "timeout", "timed_out"}:
                outcome = "error"
            elif normalized in {"blocked", "cancelled"}:
                outcome = normalized
            else:
                outcome = "unknown"
            if outcome == "error":
                state["tool_failures"] += 1
            if state["observation"].scope:
                state["observation"].tools.observe(name, kwargs.get("args"), kwargs.get("result"), outcome)
            snapshot = todo_snapshot(kwargs.get("result")) if name == "todo_list" and outcome == "ok" else ""
            if name == "todo_list" and not snapshot:
                state["todo_unknown"] = True
            if not snapshot:
                state["todo_only"] = False
            else:
                state["todo_calls"] += 1
                if state["todo_state"] and state["todo_state"] != snapshot:
                    state["todo_changed"] = True
                state["todo_state"] = snapshot
            if len(state["receipts"]) < 64:
                # Hash only bounded material and never persist raw output or arguments.
                result = kwargs.get("result")
                sample = result[:8192] if isinstance(result, str) else ""
                fingerprint = _digest(f"{len(result)}:{sample}") if isinstance(result, str) else ""
                safe_name = name[:80] if isinstance(name, str) and name.isidentifier() else "tool"
                state["receipts"].append((safe_name, outcome, fingerprint))
                arg_refs, output_refs, sampled = tool_reference_observation(kwargs.get("args"), result)
                state["references"].append({
                    "arg_refs": arg_refs, "output_refs": output_refs, "outcome": outcome,
                    "sampled": sampled,
                })

    def _resolve_goal_session(self, messages: Any) -> tuple[str, str] | None:
        """Resolve a turn-less judge using a UNIQUE active goal in native state.db.

        The gateway judges AFTER the agent turn, so auxiliary hooks may have no
        parent session_id. Never guess if identical goals exist in two sessions.
        This is a read-only, bounded lookup; no goal text is persisted.
        """
        if not isinstance(messages, list):
            return None
        rendered_goal, _ = _native_prompt_sections(messages)
        if not rendered_goal:
            return None
        home = Path(self._profile_factory())
        path = home / "state.db"
        matches = []
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
                try:
                    rows = db.execute(
                        "SELECT key,CASE WHEN length(value)<=1048576 THEN value END "
                        "FROM state_meta WHERE key LIKE 'goal:%' AND "
                        "CASE WHEN json_valid(value) THEN json_extract(value,'$.status')='active' ELSE 0 END "
                        "LIMIT 2001"
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = db.execute(
                        "SELECT key,CASE WHEN length(value)<=1048576 THEN value END "
                        "FROM state_meta WHERE key LIKE 'goal:%' LIMIT 2001"
                    ).fetchall()
            if len(rows) > 2000 or any(raw is None for _, raw in rows):
                return None  # Cannot establish uniqueness in a truncated candidate set.
            for meta_key, raw in rows:
                try:
                    entry = _decode_native_state(raw)
                except (ValueError, TypeError):
                    continue
                if not isinstance(entry, dict) or entry.get("status") != "active":
                    continue
                goal = entry.get("goal")
                if not isinstance(goal, str) or not goal:
                    continue
                rendered = goal if len(goal) <= 2000 else goal[:2000] + "… [truncated]"
                if rendered_goal == rendered:
                    matches.append(meta_key[len("goal:"):])
                    if len(matches) > 1:
                        return None
        except (sqlite3.Error, OSError, ValueError):
            return None
        return (str(home), matches[0]) if len(matches) == 1 else None

    def _contract_bundle(
        self, session: str, goal_hash: str,
    ) -> tuple[list[tuple[str, int, str]], str]:
        """Read only an active native contract matching THIS judge request.

        The scope binds the full goal (not its 2k judge excerpt), full contract
        and added subgoals. Changed goals/contracts can never inherit history.
        """
        if not goal_hash:
            return [], ""
        try:
            path = Path(self._profile_factory()) / "state.db"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
                row = db.execute("SELECT CASE WHEN length(value)<=1048576 THEN value END FROM state_meta WHERE key=?",
                                 ("goal:" + session,)).fetchone()
            if not row:
                return [], ""
            entry = _decode_native_state(row[0])
            if not isinstance(entry, dict) or entry.get("status") != "active":
                return [], ""
            goal = entry.get("goal")
            if not isinstance(goal, str):
                return [], ""
            rendered = goal if len(goal) <= 2000 else goal[:2000] + "… [truncated]"
            if _digest(rendered) != goal_hash:
                return [], ""
            criteria = contract_fields(entry)
            if not criteria:
                return [], ""
            scope = _digest(json.dumps({
                "goal": goal, "contract": entry.get("contract"),
                "subgoals": entry.get("subgoals"), "created_at": entry.get("created_at"),
            }, sort_keys=True, ensure_ascii=False, default=str))
            return criteria, scope
        except (sqlite3.Error, OSError, TypeError, ValueError):
            return [], ""

    def _contract_snapshot(self, session: str, goal_hash: str) -> list[tuple[str, int, str]]:
        """Backward-compatible read-only criteria inspector."""
        return self._contract_bundle(session, goal_hash)[0]

    @staticmethod
    def _judge_report(messages: Any) -> str:
        return _native_prompt_sections(messages)[1][:32768]

    @staticmethod
    def _clear_pending_state(state: dict) -> None:
        state.update(pending_goal="", pending_response="", pending_criteria=[],
                     pending_report="", pending_scope="", progress_scope="",
                     pending_delegation_batches=None)

    def before_auxiliary(self, **kwargs) -> None:
        if kwargs.get("aux_task") != "goal_judge":
            return
        messages = kwargs.get("request_messages")
        key = self._key(kwargs) or self._resolve_goal_session(messages)
        if key is None:
            return
        goal_hash, response_hash = _request_fingerprints(messages)
        request_id = kwargs.get("api_request_id")
        with self._lock:
            state = self._state(key)
            state["pending_goal"] = goal_hash
            state["pending_response"] = response_hash
            criteria, scope = self._contract_bundle(key[1], goal_hash)
            state["pending_criteria"] = criteria
            state["pending_scope"] = scope
            state["pending_report"] = self._judge_report(messages)
            state["pending_delegation_batches"] = _native_active_delegation_batches(messages)
            active = self._native_active_goal(key[1])
            native_goal = active.get("goal")
            state["progress_scope"] = ""
            if isinstance(native_goal, str) and native_goal:
                rendered = native_goal if len(native_goal) <= 2000 else native_goal[:2000] + "… [truncated]"
                if _digest(rendered) == goal_hash:
                    state["progress_scope"] = progress_scope_hash(active)
            # The pre/post auxiliary hooks share an API request id even when the
            # post-turn judge has no parent turn identity.
            if isinstance(request_id, str) and request_id:
                request_key = (key[0], request_id)
                now = time.monotonic()
                for expired in [k for k, value in self._pending.items()
                                if value is not None and now - value.observed_at > _PENDING_TTL_SECONDS]:
                    self._pending.pop(expired, None)
                if request_key not in self._pending and len(self._pending) >= _MAX_PENDING:
                    self._pending.pop(next(iter(self._pending)))
                existing = self._pending.get(request_key)
                # A request id must not bridge two different sessions. An
                # ambiguous id is deliberately unresolvable for turnless posts.
                if request_key in self._pending and (
                    existing is None or existing.key != key
                ):
                    self._pending[request_key] = None
                else:
                    self._pending[request_key] = PendingJudge(
                        key, goal_hash, response_hash,
                        tuple(state["pending_criteria"]), state["pending_report"],
                        state["pending_scope"], state["progress_scope"],
                        kwargs.get("retry_count"), kwargs.get("started_at"), now,
                        state["active_turn_id"], state["activity_epoch"],
                        state["pending_delegation_batches"],
                    )
                self._clear_pending_state(state)

    def after_auxiliary(self, **kwargs) -> None:
        if kwargs.get("aux_task") != "goal_judge":
            return
        request_id = kwargs.get("api_request_id")
        with self._lock:
            if isinstance(request_id, str) and request_id:
                request_key = (str(self._profile_factory()), request_id)
                if request_key not in self._pending:
                    return  # Missing, expired or previously consumed request.
                pending = self._pending[request_key]
                if pending is None:
                    self._pending.pop(request_key)
                    return  # Explicit session identity cannot resolve an ambiguous request.
                if time.monotonic() - pending.observed_at > _PENDING_TTL_SECONDS:
                    self._pending.pop(request_key)
                    return
                for field in ("retry_count", "started_at"):
                    expected = getattr(pending, field)
                    if expected is not None and kwargs.get(field) is not None and expected != kwargs[field]:
                        return  # Late reply for a different physical attempt.
                self._pending.pop(request_key)
            else:
                pending = None
            explicit_key = self._key(kwargs)
            if pending and explicit_key and pending.key != explicit_key:
                return  # Never merge a request from another explicit session.
            key = explicit_key or (pending.key if pending else None)
            if key is None:
                return
            state = self._state(key)
            if pending:
                if (state["active_turn_id"] != pending.turn_id
                        or state["activity_epoch"] != pending.activity_epoch):
                    return  # A newer turn or tool observation superseded this snapshot.
                state["pending_goal"] = pending.goal_hash
                state["pending_response"] = pending.response_hash
                state["pending_criteria"] = list(pending.criteria)
                state["pending_report"] = pending.report
                state["pending_scope"] = pending.contract_scope
                state["progress_scope"] = pending.progress_scope
                state["pending_delegation_batches"] = pending.delegation_batches
            response = kwargs.get("response")
            error = kwargs.get("error")
            if error is not None:
                # Provider attempt errors are separate from goal-cycle verdicts.
                self._record_attempt(
                    key[1], "provider_error", kwargs.get("provider"), kwargs.get("model")
                )
                if pending:
                    self._clear_pending_state(state)
                return
            if kwargs.get("streaming") is True:
                if pending:
                    self._clear_pending_state(state)
                return  # Observer received an unconsumed stream, not a final judge reply.
            try:
                judge_text = _response_content(response)
                verdict = _parse_verdict(judge_text)
                reason_present, wait_target = review_metadata(judge_text)
                current_criteria, current_scope = self._contract_bundle(key[1], state["pending_goal"])
                if state["pending_scope"] != current_scope:
                    state["pending_criteria"] = []
                    state["pending_scope"] = ""
                    native_gates = []
                else:
                    native_gates = self._native_gate_evidence(key[1])
                checks = evaluate(
                    state["pending_criteria"], state["pending_report"], state["references"]
                )
                from_truncation = state["pending_report"].endswith("… [truncated]")
                if state["tool_calls"] > len(state["receipts"]) or from_truncation:
                    for criterion in checks:
                        criterion["_sampled"] = True
                self._record_cycle(
                    key[1], state, verdict, kwargs.get("provider"), kwargs.get("model"),
                    kwargs.get("api_duration"), native_gates, checks,
                    state["pending_scope"], reason_present, wait_target,
                )
            finally:
                state["activity_epoch"] += 1
                state.update(tool_calls=0, tool_failures=0, names=set(), tool_event_ids=set(), receipts=[],
                             references=[], pending_goal="", pending_response="",
                             pending_criteria=[], pending_report="", pending_scope="",
                             todo_only=True, todo_state="", todo_changed=False, progress_scope="",
                             todo_calls=0, todo_unknown=False, observation=TurnObservation(),
                             pending_delegation_batches=None)

    def _contract_quality_advice(self, key: tuple[str, str]) -> dict | None:
        """Advise once per active contract scope; do not mutate goal state."""
        profile, session = key
        try:
            path = Path(profile) / "state.db"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                row = db.execute("SELECT CASE WHEN length(value)<=1048576 THEN value END FROM state_meta WHERE key=?", ("goal:" + session,)).fetchone()
            if not row:
                return None
            entry = _decode_native_state(row[0])
            if not isinstance(entry, dict) or entry.get("status") != "active":
                return None
            if not contract_quality_flags(contract_fields(entry)):
                return None
            scope = _digest(json.dumps({"goal": entry.get("goal"), "contract": entry.get("contract"),
                                       "subgoals": entry.get("subgoals"), "created_at": entry.get("created_at")}, sort_keys=True, ensure_ascii=False))
            with self._lock:
                if self._contract_warned.get(key) == scope:
                    return None
                if key not in self._contract_warned and len(self._contract_warned) >= _MAX_SESSIONS:
                    self._contract_warned.pop(next(iter(self._contract_warned)))
                self._contract_warned[key] = scope
            return {"context": (
                "[Goal supervisor: possible contract ambiguity] A broad literal-absence scan may "
                "conflict with required history or regression tests. Check the user's actual requirements. "
                "Do not weaken or bypass the contract. If a criterion conflicts with required preservation, "
                "present concrete evidence and ask the user to clarify or re-scope."
            )}
        except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
            return None

    def _native_active_goal(self, session: str) -> dict:
        """Read the authoritative state, without creating or modifying it."""
        try:
            path = Path(self._profile_factory()) / "state.db"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                row = db.execute("SELECT CASE WHEN length(value)<=1048576 THEN value END FROM state_meta WHERE key=?",
                                 ("goal:" + session,)).fetchone()
            entry = _decode_native_state(row[0]) if row else None
            return entry if isinstance(entry, dict) and entry.get("status") == "active" else {}
        except (sqlite3.Error, OSError, TypeError, ValueError):
            return {}

    def _continuation_advice(self, key: tuple[str, str], message: Any) -> str:
        """Deliver only fresh native CONTINUE feedback to the matching goal turn."""
        if not isinstance(message, str) or "[Continuing toward your standing goal]" not in message[:100]:
            return ""
        profile, session = key
        entry = self._native_active_goal(session)
        if not continuation_matches(message, entry.get("goal")):
            return ""
        if entry.get("last_verdict") != "continue":
            return ""
        if entry.get("consecutive_parse_failures") or entry.get("consecutive_transport_failures"):
            return ""
        reason = entry.get("last_reason")
        if not isinstance(reason, str) or not reason.strip() or reason.strip() == "no reason provided":
            return ""
        try:
            age = time.time() - float(entry.get("last_turn_at", 0))
            if not 0 <= age <= 900:
                return ""
            scope = progress_scope_hash(entry)
            marker = (scope, entry.get("turns_used"), entry.get("last_turn_at"), _digest(reason))
        except (TypeError, ValueError, OverflowError):
            return ""
        with self._lock:
            if self._feedback_seen.get(key) == marker:
                return ""
            if key not in self._feedback_seen and len(self._feedback_seen) >= _MAX_SESSIONS:
                self._feedback_seen.pop(next(iter(self._feedback_seen)))
            self._feedback_seen[key] = marker
        # Do not duplicate feedback when an upstream Hermes release already sends it.
        parts = [] if reason.strip() in message else [feedback_text(reason)]
        try:
            dbpath = Path(profile) / "plugin-data" / "goal-supervisor" / "data.db"
            with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                row = db.execute(
                    "SELECT p.scope_hash,p.repeated_todo_cycles,c.verdict,c.at_utc,"
                    "p.repeated_todo_replay_cycles "
                    "FROM cycles c LEFT JOIN cycle_progress p ON p.cycle_id=c.id "
                    "WHERE c.session_id=? ORDER BY c.id DESC LIMIT 1", (session,)).fetchone()
                diag = db.execute(
                    "SELECT d.visible_report_chars,d.report_truncated,d.scope_hash,c.at_utc,c.verdict,"
                    "d.no_tool_rejections,d.budget_index,d.max_identical_tool_calls,d.repeated_tool_sets,"
                    "d.delegate_input_errors,d.browser_errors "
                    "FROM cycles c JOIN cycle_diagnostics d ON d.cycle_id=c.id "
                    "WHERE c.session_id=? AND c.id=(SELECT MAX(id) FROM cycles WHERE session_id=?)",
                    (session, session)).fetchone()
            if diag and diag[1] and diag[2] == scope and diag[4] == "continue" and _recent_timestamp(diag[3]):
                parts.append(f"[Goal supervisor: truncated judge evidence] The preceding judge saw a "
                             f"{diag[0]}-character report prefix with a truncation marker. Place all decisive "
                             "checks and criterion coverage first in a compact final report. Do not "
                             "merely paste the same long document again or conceal unmet criteria.")
            if (diag and diag[2] == scope and diag[4] == "continue" and _recent_timestamp(diag[3])
                    and type(entry.get("turns_used")) is int and diag[6] is not None
                    and entry["turns_used"] == diag[6] + 1 and diag[5] >= 3):
                parts.append("[Goal supervisor: repeated rejection without new tool observations] "
                             "Three consecutive fully observed CONTINUE turns used no tools, even "
                             "though the wording may have changed. Text-only work can be legitimate; "
                             "address a real missing criterion, verify the existing artifact or "
                             "identify the true blocker. Do not just rephrase completion.")
            if (diag and diag[2] == scope and diag[4] == "continue" and _recent_timestamp(diag[3])
                    and type(entry.get("turns_used")) is int and diag[6] is not None
                    and entry["turns_used"] == diag[6] + 1
                    and (diag[7] >= 5 or diag[8] >= 3)):
                parts.append("[Goal supervisor: repeated exact tool observations] Identical tool "
                             "arguments and results recurred. Polling and legitimate independent checks "
                             "can repeat; do not infer failure. If the same check is redundant, change "
                             "the diagnostic method or address the missing criterion instead.")
            if (diag and diag[2] == scope and diag[4] == "continue" and _recent_timestamp(diag[3])
                    and diag[6] is not None and entry.get("turns_used") == diag[6] + 1):
                if diag[9] >= 2:
                    parts.append("[Goal supervisor: repeated delegation input failures] Pass tasks as "
                                 "an actual JSON array of task objects, not a serialized JSON string. "
                                 "Use a valid object for output_schema when required. If structured output "
                                 "is optional, simplify or omit it; do not silently relax a required contract.")
                if diag[10] >= 2:
                    parts.append("[Goal supervisor: browser verification risk] Repeated browser errors "
                                 "were observed, not proof of a rendering defect. Confirm target URL and "
                                 "visibility, recover a stale tab with ensure_real_tab, then verify actual "
                                 "scroll/pointer state before a fresh capture. If capture and DOM disagree, "
                                 "test independently; do not claim an unobserved interaction worked.")
            if (row and row[0] == scope and row[2] == "continue"
                    and _recent_timestamp(row[3]) and entry.get("turns_used") != 0
                    and (not diag or diag[6] is None or entry.get("turns_used") == diag[6] + 1)):
                if row[1] >= 3:
                    parts.append("[Goal supervisor: possible stagnation] Three or more CONTINUE cycles "
                                 "observed the same TODO state and no other observed tool activity. "
                                 "Task-list bookkeeping is not new verification. Take a different concrete "
                                 "step or report the real blocker; preserve the user's scope.")
                elif row[4] >= 2 and row[1] == 0:
                    parts.append("[Goal supervisor: repeated TODO replay] Multiple CONTINUE cycles "
                                 "contained at least five unchanged TODO results each. Other tools may "
                                 "have advanced the task. Stop redundant TODO calls and use actual "
                                 "verification evidence to address the judge's assessment.")
        except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
            pass
        return "\n".join(parts)

    def on_turn_start(self, **kwargs) -> dict | None:
        """Advise on native rejection feedback, structural risks or observed stagnation.

        Native turn context accepts {'context': str} from pre_llm_call.
        Never change criteria, infer completion, or call another model.
        """
        key = self._key(kwargs)
        if key is None or kwargs.get("parent_session_id"):
            return None
        turn_id = kwargs.get("turn_id")
        first_goal_turn = False
        if isinstance(turn_id, str) and turn_id:
            with self._lock:
                state = self._state(key)
                if state["active_turn_id"] != turn_id:
                    state["activity_epoch"] += 1
                    native = self._native_active_goal(key[1])
                    budget = native.get("turns_used")
                    observation = TurnObservation(
                        progress_scope_hash(native) if native.get("goal") else "",
                        budget if type(budget) is int and budget >= 0 else None,
                    )
                    message = kwargs.get("user_message")
                    goal = native.get("goal")
                    first_goal_turn = bool(goal and budget == 0 and
                                           (message == goal or continuation_matches(message,goal)))
                    state.update(observation=observation, active_turn_id=turn_id, tool_calls=0, tool_failures=0,
                                 names=set(), tool_event_ids=set(), receipts=[], references=[],
                                 todo_only=True, todo_state="", todo_changed=False,
                                 todo_calls=0, todo_unknown=False)
        feedback = self._continuation_advice(key, kwargs.get("user_message"))
        advice = self._contract_quality_advice(key)
        parts = [feedback] if feedback else []
        if first_goal_turn and not feedback:
            parts.append("[Goal supervisor: evidence budget] The native judge currently reads only "
                         "the first 4,000 characters of the final response. Put concrete, "
                         "criterion-by-criterion checks first (target under 3,500 characters); "
                         "keep full artifacts on disk. Do not omit missing criteria or invent proof.")
        if advice:
            parts.append(advice["context"])
        idle = None if "possible stagnation" in feedback else self._idle_advice(key)
        if idle:
            parts.append(idle["context"])
        return {"context": "\n".join(parts)} if parts else None

    def on_subagent(self, event: str, **kwargs) -> None:
        """Observe known child identities without storing their goals or summaries.

        Async completions can arrive in a different parent turn. Only a matching
        persisted start can attribute a stop; never attach it to a newer goal.
        """
        parent = kwargs.get("parent_session_id")
        child = kwargs.get("child_session_id")
        if (event not in {"start","stop"} or not isinstance(parent,str) or not parent
                or not isinstance(child,str) or not 0<len(child)<=256 or parent==child):
            return
        key = (str(self._profile_factory()),parent)
        with self._lock:
            if event == "start":
                state = self._sessions.get(key)
                if (not state or not state["observation"].scope
                        or not state["active_turn_id"]
                        or state["active_turn_id"] != kwargs.get("parent_turn_id")):
                    return
                # A goal can be replaced mid-turn. Attribute only the original
                # observed native scope if it still matches.
                native = self._native_active_goal(parent)
                scope = state["observation"].scope
                if not native or progress_scope_hash(native) != scope:
                    return
            else:
                # Do not initialize a database for unrelated ordinary delegates.
                path = Path(key[0]) / "plugin-data" / "goal-supervisor" / "data.db"
                if not path.is_file() and key not in self._sessions:
                    return
            db = self._connect()
            try:
                with db:
                    if event == "start":
                        start_delegation(db,parent,scope,child)
                    else:
                        stop_delegation(db,parent,child,kwargs.get("child_status"),
                                        kwargs.get("tool_call_history"))
            finally:
                db.close()

    def on_api_attempt(self, event: str, **kwargs) -> None:
        """Count only identified main-loop API attempts of an observed goal turn."""
        if event not in {"success", "error"}:
            return
        key = self._key(kwargs)
        turn = kwargs.get("turn_id")
        if key is None or not isinstance(turn,str) or not turn:
            return
        with self._lock:
            state = self._sessions.get(key)
            if state and state["active_turn_id"] == turn:
                observation = state["observation"]
                if observation.scope and observation.final_chars is None:
                    observation.api.observe(event, kwargs)

    def on_turn_end(self, **kwargs) -> None:
        """Observe the final text length and digests, never retain its content."""
        key = self._key(kwargs)
        turn_id = kwargs.get("turn_id")
        if key is None or not isinstance(turn_id, str) or not turn_id:
            return
        with self._lock:
            state = self._sessions.get(key)
            if state and state["active_turn_id"] == turn_id:
                state["observation"].finish(kwargs.get("assistant_response"))

    def _idle_advice(self, key: tuple[str, str]) -> dict | None:
        profile, session = key
        try:
            dbpath = Path(profile) / "plugin-data" / "goal-supervisor" / "data.db"
            with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                cycle = db.execute(
                    "SELECT id,at_utc,goal_hash,verdict,possible_stall FROM cycles "
                    "WHERE session_id=? ORDER BY id DESC LIMIT 1",
                    (session,),
                ).fetchone()
            if not cycle or cycle[3] != "continue" or not cycle[4] or not cycle[2]:
                return None
            if not _recent_timestamp(cycle[1]):
                return None
            native_path = Path(profile) / "state.db"
            with closing(sqlite3.connect(native_path.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                row = db.execute("SELECT CASE WHEN length(value)<=1048576 THEN value END FROM state_meta WHERE key=?",
                                 ("goal:" + session,)).fetchone()
            if not row:
                return None
            entry = _decode_native_state(row[0])
            if not isinstance(entry, dict) or entry.get("status") != "active":
                return None
            goal = entry.get("goal")
            if not isinstance(goal, str) or entry.get("turns_used") == 0:
                return None
            rendered = goal if len(goal) <= 2000 else goal[:2000] + "… [truncated]"
            if _digest(rendered) != cycle[2]:
                return None
            # The judge's goal excerpt is capped at 2k. Two different full
            # goals may share that prefix. Only advise when the FULL native
            # goal+contract scope still matches the observed cycle.
            _, current_scope = self._contract_bundle(session, cycle[2])
            if not current_scope:
                return None
            with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=0.15)) as db:
                observed_scope = db.execute(
                    "SELECT scope_hash FROM criterion_history "
                    "WHERE cycle_id=? LIMIT 1", (cycle[0],)
                ).fetchone()
            if not observed_scope or observed_scope[0] != current_scope:
                return None
            with self._lock:
                last = self._nudged_cycles.get(key)
                if last and (last[0] == cycle[0] or time.time() - last[1] < 900):
                    return None
                if len(self._nudged_cycles) >= _MAX_SESSIONS:
                    self._nudged_cycles.pop(next(iter(self._nudged_cycles)))
                self._nudged_cycles[key] = (cycle[0], time.time())
            return {"context": (
                "[Goal supervisor: possible stagnation] Three identical "
                "CONTINUE cycles had no observed tool calls. Check whether "
                "work can advance, requires a real wait, or needs user input. "
                "Prefer a concrete next step; do not infer goal completion."
            )}
        except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
            return None

    def _native_gate_evidence(self, session: str) -> list[tuple[str, str, str]]:
        """Read native /goal gate outcomes without executing anything.

        These are only proof that specific configured commands exited 0; they
        are NOT proof the entire user goal is complete. An absent or stale
        state row is not evidence. Called after the judge's provider response
        but before Hermes saves the resulting verdict.
        """
        try:
            path = Path(self._profile_factory()) / "state.db"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
                row = db.execute("SELECT CASE WHEN length(value)<=1048576 THEN value END FROM state_meta WHERE key=?",
                                 ("goal:" + session,)).fetchone()
            if not row:
                return []
            entry = _decode_native_state(row[0])
            if not isinstance(entry, dict) or entry.get("status") != "active":
                return []
            goal = entry.get("goal")
            if not isinstance(goal, str) or not goal:
                return []
            rendered = goal if len(goal) <= 2000 else goal[:2000] + "… [truncated]"
            stored_hash = self._state((str(self._profile_factory()), session))["pending_goal"]
            if not stored_hash or _digest(rendered) != stored_hash:
                return []
            # Must be the current evaluation, not an old gate result.
            turn_at = float(entry.get("last_turn_at") or 0)
            if not 0 <= time.time() - turn_at <= 600:
                return []
            gates = entry.get("gates")
            if not isinstance(gates, list) or len(gates) > 64:
                return []
            result = []
            for index, gate in enumerate(gates, 1):
                if not isinstance(gate, dict) or not gate.get("command"):
                    return []
                code = gate.get("last_exit_code")
                passed = type(code) is int and code == 0
                result.append((f"gate-{index}", "passed" if passed else "unknown",
                               _digest(str(gate["command"])[:8192])))
            return result
        except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
            return []

    def _connect(self):
        db = self._db_factory()
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 1:
                raise sqlite3.DatabaseError("unsupported goal-supervisor schema version")
            required = {"cycles", "attempts", "evidence", "receipts", "contract_checks",
                        "cycle_progress", "criterion_ref_state", "criterion_history", "verdict_audits",
                        "cycle_diagnostics", "cycle_api_usage", "goal_delegations", "cycle_delegations"}
            present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            diagnostics_columns = {row[1] for row in db.execute("PRAGMA table_info(cycle_diagnostics)")}
            if (version < 1 or not required.issubset(present)
                    or not {"no_tool_rejections", "repeated_tool_sets", "browser_errors"}.issubset(diagnostics_columns)):
                db.execute("""
                    CREATE TABLE IF NOT EXISTS cycles (
                        id INTEGER PRIMARY KEY,
                        at_utc TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        goal_hash TEXT NOT NULL,
                        response_hash TEXT NOT NULL,
                        verdict TEXT NOT NULL,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        duration_ms INTEGER,
                        tool_calls INTEGER NOT NULL,
                        tool_failures INTEGER NOT NULL,
                        distinct_tools INTEGER NOT NULL,
                        repeated_idle_cycles INTEGER NOT NULL,
                        possible_stall INTEGER NOT NULL
                    )
                """)
                db.execute("CREATE INDEX IF NOT EXISTS cycles_session_id ON cycles(session_id, id)")
                db.execute("""
                    CREATE TABLE IF NOT EXISTS attempts (
                        id INTEGER PRIMARY KEY,
                        at_utc TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS evidence (
                        cycle_id INTEGER PRIMARY KEY,
                        reported INTEGER NOT NULL,
                        tool_ok INTEGER NOT NULL,
                        tool_error INTEGER NOT NULL,
                        tool_unknown INTEGER NOT NULL,
                        receipts_capped INTEGER NOT NULL,
                        native_gate_total INTEGER NOT NULL,
                        native_gate_passed INTEGER NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS receipts (
                        cycle_id INTEGER NOT NULL,
                        source TEXT NOT NULL,
                        label TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        fingerprint TEXT NOT NULL
                    )
                """)
                db.execute("CREATE INDEX IF NOT EXISTS receipts_cycle_id ON receipts(cycle_id)")
                db.execute("""
                    CREATE TABLE IF NOT EXISTS contract_checks (
                        cycle_id INTEGER NOT NULL,
                        field TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        criterion_hash TEXT NOT NULL,
                        references_count INTEGER NOT NULL,
                        report_hits INTEGER NOT NULL,
                        tool_arg_hits INTEGER NOT NULL,
                        tool_output_hits INTEGER NOT NULL,
                        correlated_hits INTEGER NOT NULL,
                        assessment TEXT NOT NULL,
                        PRIMARY KEY (cycle_id, field, position)
                    )
                """)
                db.execute("""CREATE TABLE IF NOT EXISTS cycle_progress (
                    cycle_id INTEGER PRIMARY KEY,
                    scope_hash TEXT NOT NULL,
                    todo_hash TEXT NOT NULL,
                    repeated_todo_cycles INTEGER NOT NULL,
                    repeated_todo_replay_cycles INTEGER NOT NULL
                )""")
                init_history(db)
                init_review(db)
                init_diagnostics(db)
                init_delegations(db)
                db.execute('PRAGMA user_version=1')
                db.commit()
            return db
        except BaseException:
            db.close()
            raise

    @staticmethod
    def _bounded_str(value: Any, limit: int = 80) -> str:
        return value[:limit] if isinstance(value, str) else ""

    def _record_attempt(self, session: str, outcome: str, provider: Any, model: Any) -> None:
        db = self._connect()
        try:
            with db:
                db.execute(
                    "INSERT INTO attempts(at_utc,session_id,outcome,provider,model) VALUES (?,?,?,?,?)",
                    (_timestamp(), session, outcome, self._bounded_str(provider),
                     self._bounded_str(model)),
                )
                if db.execute("SELECT last_insert_rowid()").fetchone()[0] % _PRUNE_EVERY == 0:
                    db.execute("DELETE FROM attempts WHERE id NOT IN "
                               "(SELECT id FROM attempts ORDER BY id DESC LIMIT ?)", (_MAX_ATTEMPTS,))
        finally:
            db.close()

    def _record_cycle(
        self, session: str, state: dict, verdict: str, provider: Any, model: Any,
        duration: Any, native_gates: list[tuple[str, str, str]] | None = None,
        checks: list[dict] | None = None,
        scope_hash: str = "",
        reason_present: bool = False,
        wait_target: str = "none",
    ) -> None:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT c.goal_hash,c.response_hash,c.verdict,c.tool_calls,c.repeated_idle_cycles,"
                "c.at_utc,p.scope_hash FROM cycles c LEFT JOIN cycle_progress p ON c.id=p.cycle_id "
                "WHERE c.session_id=? ORDER BY c.id DESC LIMIT 1", (session,)
            ).fetchone()
            calls = state["tool_calls"]
            goal_hash = state["pending_goal"]
            reply_hash = state["pending_response"]
            repeated = 0
            observation = state["observation"]
            prior_budget = db.execute(
                "SELECT d.budget_index FROM cycles c LEFT JOIN cycle_diagnostics d ON d.cycle_id=c.id "
                "WHERE c.session_id=? ORDER BY c.id DESC LIMIT 1", (session,)).fetchone()
            # Native /goal resume resets turns_used to zero. Never carry a
            # fully observed run's streak across a gap or manual budget reset.
            budget_contiguous = (
                observation.budget_index is None or
                bool(prior_budget and prior_budget[0] is not None
                     and observation.budget_index == prior_budget[0] + 1)
            )
            # No-tool cycles are ambiguous until this plugin has actually seen a
            # tool from this session. In particular, activation mid-turn must
            # never be mistaken for an idle agent.
            tool_coverage = calls > 0 or db.execute(
                "SELECT 1 FROM cycles WHERE session_id=? AND tool_calls>0 LIMIT 1",
                (session,),
            ).fetchone() is not None
            if (verdict == "continue" and tool_coverage and calls == 0
                    and goal_hash and reply_hash):
                repeated = 1
                if (previous and previous[0] == goal_hash and previous[1] == reply_hash
                        and previous[2] == "continue" and previous[3] == 0
                        and budget_contiguous
                        and (previous[6] or "") == state["progress_scope"]
                        and _recent_timestamp(previous[5])):
                    repeated = previous[4] + 1
            # Separate TODO-only stagnation from the legacy exact idle detector.
            # Require a matching full active goal, stable snapshots throughout each
            # cycle, and the same snapshot across consecutive CONTINUE cycles.
            todo_repeated = 0
            replay_repeated = 0
            todo_hash = ""
            active = self._native_active_goal(session)
            native_goal = active.get("goal")
            progress_scope = ""
            if isinstance(native_goal, str) and native_goal:
                rendered = native_goal if len(native_goal) <= 2000 else native_goal[:2000] + "… [truncated]"
                if _digest(rendered) == goal_hash:
                    candidate = progress_scope_hash(active)
                    if state["progress_scope"] == candidate:
                        progress_scope = candidate
            if (verdict == "continue" and progress_scope and state["todo_calls"] > 0
                    and not state["todo_unknown"] and not state["todo_changed"] and state["todo_state"]):
                todo_hash = state["todo_state"]
                prior = db.execute(
                    "SELECT p.scope_hash,p.todo_hash,p.repeated_todo_cycles,c.verdict,c.at_utc,"
                    "p.repeated_todo_replay_cycles "
                    "FROM cycles c LEFT JOIN cycle_progress p ON c.id=p.cycle_id "
                    "WHERE c.session_id=? ORDER BY c.id DESC LIMIT 1", (session,)).fetchone()
                same = (budget_contiguous and prior and prior[:2] == (progress_scope, todo_hash)
                        and prior[3] == "continue" and _recent_timestamp(prior[4]))
                if state["todo_only"]:
                    todo_repeated = (prior[2] if same else 0) + 1
                if state["todo_calls"] >= 5:
                    replay_repeated = (prior[5] if same else 0) + 1
            duration_ms = None
            try:
                if duration is not None:
                    duration_ms = max(0, min(int(float(duration) * 1000), 3_600_000))
            except (TypeError, ValueError, OverflowError):
                pass
            with db:
                db.execute(
                    "INSERT INTO cycles(at_utc,session_id,goal_hash,response_hash,verdict,"
                    "provider,model,duration_ms,tool_calls,tool_failures,distinct_tools,"
                    "repeated_idle_cycles,possible_stall) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (_timestamp(), session, goal_hash, reply_hash, verdict,
                     self._bounded_str(provider), self._bounded_str(model), duration_ms,
                     calls, state["tool_failures"], len(state["names"]),
                     repeated, int(repeated >= 3)),
                )
                cycle_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                db.execute("INSERT INTO cycle_progress VALUES(?,?,?,?,?)",
                           (cycle_id, progress_scope, todo_hash, todo_repeated, replay_repeated))
                observed = state["receipts"]
                gates = native_gates or []
                db.execute(
                    "INSERT INTO evidence(cycle_id,reported,tool_ok,tool_error,tool_unknown,"
                    "receipts_capped,native_gate_total,native_gate_passed) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (cycle_id, int(bool(reply_hash)),
                     sum(outcome == "ok" for _, outcome, _ in observed),
                     sum(outcome == "error" for _, outcome, _ in observed),
                     sum(outcome not in ("ok", "error") for _, outcome, _ in observed),
                     int(calls > len(observed)), len(gates),
                     sum(outcome == "passed" for _, outcome, _ in gates)),
                )
                for label, outcome, fingerprint in observed:
                    db.execute(
                        "INSERT INTO receipts(cycle_id,source,label,outcome,fingerprint) "
                        "VALUES (?,?,?,?,?)",
                        (cycle_id, "tool_hook", label, outcome, fingerprint),
                    )
                for label, outcome, fingerprint in gates:
                    db.execute(
                        "INSERT INTO receipts(cycle_id,source,label,outcome,fingerprint) "
                        "VALUES (?,?,?,?,?)",
                        (cycle_id, "native_goal_gate", label, outcome, fingerprint),
                    )
                for criterion in checks or []:
                    db.execute(
                        "INSERT INTO contract_checks(cycle_id,field,position,criterion_hash,"
                        "references_count,report_hits,tool_arg_hits,tool_output_hits,"
                        "correlated_hits,assessment) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (cycle_id, criterion["field"], criterion["position"],
                         criterion["criterion_hash"], criterion["references"],
                         criterion["report_hits"], criterion["tool_arg_hits"],
                         criterion["tool_output_hits"], criterion["correlated_hits"],
                         criterion["assessment"]),
                    )
                record_history(
                    db, cycle_id=cycle_id, session_id=session, scope_hash=scope_hash,
                    checks=checks or [],
                )
                (truncated, no_tool_rejections, max_identical, repeated_sets,
                 delegate_input_errors, browser_errors) = record_diagnostics(
                    db, cycle_id, progress_scope, state["pending_report"], state["observation"],
                    calls, verdict, bool(previous and _recent_timestamp(previous[5])),
                )
                record_delegations(
                    db, cycle_id, session, progress_scope, state["pending_delegation_batches"],
                    bool(previous and previous[2] == "wait" and previous[6] == progress_scope
                         and budget_contiguous and _recent_timestamp(previous[5])),
                )
                record_review(
                    db, cycle_id, verdict, checks or [], scope_hash,
                    reason_present, wait_target, repeated >= 3,
                    contract_flags=contract_quality_flags(state["pending_criteria"]) if scope_hash else (),
                    todo_stall=todo_repeated >= 3,
                    todo_replay=replay_repeated >= 2 and todo_repeated == 0,
                    report_truncated=truncated, no_tool_rejections=no_tool_rejections,
                    max_identical=max_identical, repeated_sets=repeated_sets,
                    delegate_input_errors=delegate_input_errors,
                    browser_errors=browser_errors,
                )
                if cycle_id % _PRUNE_EVERY == 0:
                    db.execute("DELETE FROM cycles WHERE id NOT IN "
                               "(SELECT id FROM cycles ORDER BY id DESC LIMIT ?)", (_MAX_CYCLES,))
                    db.execute("DELETE FROM evidence WHERE cycle_id NOT IN (SELECT id FROM cycles)")
                    db.execute("DELETE FROM receipts WHERE cycle_id NOT IN (SELECT id FROM cycles)")
                    db.execute("DELETE FROM contract_checks WHERE cycle_id NOT IN (SELECT id FROM cycles)")
                    db.execute("DELETE FROM cycle_progress WHERE cycle_id NOT IN (SELECT id FROM cycles)")
                    prune_history(db)
                    prune_review(db)
                    prune_diagnostics(db)
                    prune_delegations(db)
        finally:
            db.close()
