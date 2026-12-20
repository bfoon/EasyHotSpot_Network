"""Long network tools (the doctor, speed tests, the line watch, captures, a router's downloads) run behind the page;
the page polls the job and shows each step as it happens.

    start(kind, fn, by=None) → job id. fn(job) does the work, calling job.step(key, text, state, data) and
                               job.put(**data) as it goes, and returns the result.
    get(jid) → {"id", "kind", "state" (run · done · error), "steps": [...], "data", "result", "error"}
One of a kind at a time for the doctor and speed tests (two at once would measure each other).
"""
import logging
import secrets
import threading
import time
import traceback

from django.core.cache import cache

log = logging.getLogger("ehs.nettools")
TTL = 7200
INLINE = False                    # tests: run in the caller's thread
EXCLUSIVE = {"doctor", "speed", "router"}


def _key(jid):
    return f"net:job:{jid}"


class Job:
    def __init__(self, jid, kind, by):
        self.id, self.kind, self.by = jid, kind, by
        self.rec = {"id": jid, "kind": kind, "state": "run", "steps": [], "data": {}, "result": None, "error": "",
                    "started": time.time(), "by": getattr(by, "username", "")}
        self._save()

    def _save(self):
        cache.set(_key(self.id), self.rec, TTL)

    def step(self, key, text, state="run", data=None):
        for s in self.rec["steps"]:
            if s["key"] == key:
                s.update(text=text, state=state)
                break
        else:
            self.rec["steps"].append({"key": key, "text": text, "state": state, "at": round(time.time(), 1)})
        self._save()

    def put(self, **kw):
        self.rec["data"].update(kw)
        self._save()

    def stopped(self):
        return bool(cache.get(f"net:job:stop:{self.id}"))


def running(kind):
    jid = cache.get(f"net:job:run:{kind}")
    rec = cache.get(_key(jid)) if jid else None
    return rec if rec and rec.get("state") == "run" and time.time() - rec.get("started", 0) < 1800 else None


def start(kind, fn, by=None):
    if kind in EXCLUSIVE:
        busy = next((running(k) for k in EXCLUSIVE if running(k)), None)
        if busy:
            return busy["id"]
    jid = secrets.token_hex(6)
    job = Job(jid, kind, by)
    if kind in EXCLUSIVE:
        cache.set(f"net:job:run:{kind}", jid, TTL)

    def go():
        from django.db import connection
        try:
            job.rec["result"] = fn(job)
            job.rec["state"] = "done"
        except Exception as e:                            # noqa: BLE001
            log.warning("network job %s failed: %s\n%s", kind, e, traceback.format_exc())
            job.rec["state"], job.rec["error"] = "error", str(e) or type(e).__name__
        finally:
            job.rec["ended"] = time.time()
            job._save()
            if not INLINE:
                connection.close()

    if INLINE:
        go()
    else:
        threading.Thread(target=go, daemon=True, name=f"ehs-net-{kind}").start()
    return jid


def get(jid):
    return cache.get(_key(jid))


def stop(jid):
    cache.set(f"net:job:stop:{jid}", 1, 600)
