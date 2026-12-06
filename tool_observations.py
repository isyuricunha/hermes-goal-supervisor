"""Bounded exact tool fingerprints and known native input-error categories."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math

_MAX_FINGERPRINTS = 256
_EXCLUDED = {"todo_list", "process_manage"}  # Native TODO/polling has separate semantics.


def fingerprint(value, *, max_chars):
    """Hash only bounded JSON-compatible input. Never coerce arbitrary objects."""
    budget = max_chars
    nodes = 1024

    def visit(item, depth=0):
        nonlocal budget, nodes
        nodes -= 1
        if nodes < 0 or depth > 12:
            return False
        if isinstance(item, str):
            budget -= len(item)
            return budget >= 0
        if item is None or type(item) is bool:
            return True
        if type(item) is int:
            return item.bit_length() <= 128
        if type(item) is float:
            return math.isfinite(item)
        if isinstance(item, list):
            return all(visit(v, depth+1) for v in item)
        if isinstance(item, dict):
            return all(isinstance(k, str) and visit(k, depth+1) and visit(v, depth+1)
                       for k,v in item.items())
        return False

    try:
        if not visit(value):
            return ""
        text = json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False)
        if len(text) > max_chars * 2:
            return ""
        return sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    except (ValueError, TypeError, RecursionError, OverflowError):
        return ""


@dataclass
class ToolObservations:
    counts: dict[str,int] = field(default_factory=dict)
    complete: bool = True

    def observe(self, name, args, result, outcome):
        if not isinstance(name, str) or not name or name in _EXCLUDED:
            self.complete = False
            return
        if not isinstance(args, dict) or not isinstance(result,(str,dict,list)):
            self.complete = False
            return
        if outcome not in {"ok", "error", "blocked", "cancelled"}:
            self.complete = False
            return
        arg_hash = fingerprint(args,max_chars=16384)
        result_hash = fingerprint(result,max_chars=65536)
        if not arg_hash or not result_hash:
            self.complete = False
            return
        key = fingerprint([name,outcome,arg_hash,result_hash],max_chars=1024)
        if not key or (key not in self.counts and len(self.counts)>=_MAX_FINGERPRINTS):
            self.complete = False
            return
        self.counts[key] = self.counts.get(key,0)+1

    def summary(self):
        maximum = max(self.counts.values(),default=0)
        duplicates = sum(n-1 for n in self.counts.values())
        # Sets with incomplete coverage cannot establish repeated exact activity.
        set_hash = fingerprint(sorted(self.counts),max_chars=32768) if self.complete and self.counts else ""
        return maximum, duplicates, set_hash
