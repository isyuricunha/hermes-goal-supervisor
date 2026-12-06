"""Bounded native delegation lifecycle metadata, never child summaries or inputs."""
from __future__ import annotations
from hashlib import sha256
from datetime import datetime,timezone

MAX_DELEGATIONS=5000
MAX_TRACE=256
SCHEMA="""
CREATE TABLE IF NOT EXISTS goal_delegations (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    scope_hash TEXT NOT NULL,
    child_hash TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT NOT NULL,
    observed_tools INTEGER NOT NULL DEFAULT 0,
    observed_ok INTEGER NOT NULL DEFAULT 0,
    trace_partial INTEGER NOT NULL DEFAULT 0,
    UNIQUE(session_id,child_hash)
);
CREATE INDEX IF NOT EXISTS goal_delegations_scope ON goal_delegations(session_id,scope_hash);
CREATE TABLE IF NOT EXISTS cycle_delegations (
    cycle_id INTEGER PRIMARY KEY,
    native_active_batches INTEGER,
    observed_starts INTEGER NOT NULL,
    completed INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    interrupted INTEGER NOT NULL,
    unknown INTEGER NOT NULL,
    no_stop_observed INTEGER NOT NULL,
    observed_child_tools INTEGER NOT NULL,
    observed_child_ok INTEGER NOT NULL,
    partial_child_traces INTEGER NOT NULL,
    previous_wait INTEGER NOT NULL
);
"""

def child_hash(child_id):
    if not isinstance(child_id,str) or not 0<len(child_id)<=256:
        return ""
    return sha256(child_id.encode("utf-8","surrogatepass")).hexdigest()

def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def initialize(db):
    db.executescript(SCHEMA)

def start(db,session,scope,child_id):
    hashed=child_hash(child_id)
    if not scope or not hashed:
        return
    db.execute("""INSERT OR IGNORE INTO goal_delegations
        (session_id,scope_hash,child_hash,started_at,outcome) VALUES(?,?,?,?,?)""",
        (session,scope,hashed,timestamp(),"started"))
    db.execute("""DELETE FROM goal_delegations WHERE id IN
        (SELECT id FROM goal_delegations ORDER BY id DESC LIMIT -1 OFFSET ?)""",
        (MAX_DELEGATIONS,))

def stop(db,session,child_id,status,trace):
    hashed=child_hash(child_id)
    if not hashed:
        return
    outcome=status if status in ("completed","interrupted","failed") else "unknown"
    partial=not isinstance(trace,list) or len(trace)>MAX_TRACE
    items=trace[:MAX_TRACE] if isinstance(trace,list) else []
    valid=[item for item in items if isinstance(item,dict)]
    partial=partial or len(valid)!=len(items)
    db.execute("""UPDATE goal_delegations SET finished_at=?,outcome=?,
        observed_tools=?,observed_ok=?,trace_partial=?
        WHERE session_id=? AND child_hash=? AND finished_at IS NULL""",
        (timestamp(),outcome,len(valid),sum(item.get("status")=="ok" for item in valid),
         int(partial),session,hashed))

def summary(db,session,scope):
    if not scope:
        return None
    return db.execute("""SELECT count(*),
        coalesce(sum(outcome='completed'),0),coalesce(sum(outcome='failed'),0),
        coalesce(sum(outcome='interrupted'),0),coalesce(sum(outcome='unknown'),0),
        coalesce(sum(finished_at IS NULL),0),coalesce(sum(observed_tools),0),
        coalesce(sum(observed_ok),0),coalesce(sum(trace_partial),0)
        FROM goal_delegations WHERE session_id=? AND scope_hash=?""",
        (session,scope)).fetchone()

def record(db,cycle_id,session,scope,active_batches,previous_wait):
    counts=summary(db,session,scope)
    if counts is None:
        return
    db.execute("INSERT INTO cycle_delegations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (cycle_id,active_batches,*counts,int(previous_wait)))

def prune(db):
    db.execute("DELETE FROM cycle_delegations WHERE cycle_id NOT IN (SELECT id FROM cycles)")
