"""Small, bounded counters for native main-loop provider attempt hooks."""
from __future__ import annotations
from dataclasses import dataclass,field

USAGE_FIELDS=("input_tokens","output_tokens","cache_read_tokens","cache_write_tokens","reasoning_tokens")
MAX_EVENTS=4096

@dataclass
class ApiObservations:
    seen: set=field(default_factory=set)
    successes: int=0
    errors: int=0
    overloads: int=0
    usage_reports: int=0
    totals: list[int]=field(default_factory=lambda:[0]*len(USAGE_FIELDS))
    capped: bool=False

    def observe(self,event,kwargs):
        request=kwargs.get("api_request_id")
        if not isinstance(request,str) or not request or len(request)>256:
            self.capped=True
            return
        count=kwargs.get("api_call_count")
        retry=kwargs.get("retry_count")
        started=kwargs.get("started_at")
        key=(event,request,count if type(count) is int else None,
             retry if type(retry) is int else None,started if type(started) in (int,float) else None)
        if key in self.seen:
            return
        if len(self.seen)>=MAX_EVENTS:
            self.capped=True
            return
        self.seen.add(key)
        if event=="error":
            self.errors+=1
            if kwargs.get("status_code")==503:
                self.overloads+=1
            return
        self.successes+=1
        usage=kwargs.get("usage")
        if not isinstance(usage,dict):
            return
        values=[usage.get(name) for name in USAGE_FIELDS]
        if any(type(n) is not int or not 0<=n<=1_000_000_000 for n in values):
            return
        self.usage_reports+=1
        for i,n in enumerate(values):
            self.totals[i]+=n

    def summary(self):
        return (self.successes,self.errors,self.overloads,self.usage_reports,
                int(self.capped),*self.totals)
