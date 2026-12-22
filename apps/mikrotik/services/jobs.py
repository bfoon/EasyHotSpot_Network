"""Long router jobs (Connect, bringing a router's plans and vouchers in) run behind the page, one at a time per router.

The page shows each step as it happens (job.json, polled) instead of waiting on one web request: Connect over SSH
on a busy router can take longer than a page may wait, and then nothing at all was shown. A step that fails says
which step and what the router answered; the steps before it stay done.
"""
import logging
import os
import secrets
import threading
import time
import traceback

from django.core.cache import cache

log = logging.getLogger("ehs.mikrotik")
TTL = 3600
INLINE = False                    # tests: run in the caller's thread


def _key(mt):
    return f"mt:job:{mt.pk}"


def _alive(st):
    """The process running the job is still there (a web restart — an update — ends every job it was running)."""
    pid = st.get("pid")
    if not pid:                                         # started by the code before this update: gone
        return False
    return os.path.exists(f"/proc/{pid}") or not os.path.exists("/proc/self")


def state(mt):
    st = cache.get(_key(mt))
    if st and st.get("state") == "running" and (not _alive(st) or time.time() - st.get("beat", 0) > 1800):
        for x in st.get("steps") or []:
            if x["state"] == "running":
                x["state"], x["note"] = "failed", "stopped: the box restarted while it ran — press it again"
        st.update(state="failed", message="Stopped when the box restarted. Press it again.")
        cache.set(_key(mt), st, TTL)
    return st


def running(mt):
    st = state(mt)
    return bool(st and st.get("state") == "running")


class Steps:
    """step("Plans") marks the previous step done and shows the new one; note() adds a line to the current one."""

    def __init__(self, mt, kind, by):
        self.mt = mt
        self.st = {"kind": kind, "state": "running", "steps": [], "started": time.time(), "beat": time.time(),
                   "pid": os.getpid(),
                   "by": by, "message": "", "result": {}}
        self._save()

    def _save(self):
        self.st["beat"] = time.time()
        cache.set(_key(self.mt), self.st, TTL)

    def __call__(self, name):
        for s in self.st["steps"]:
            if s["state"] == "running":
                s["state"] = "done"
                s["secs"] = round(time.time() - s["t"], 1)
        self.st["steps"].append({"name": name, "state": "running", "note": "", "t": time.time()})
        self._save()

    def note(self, text):
        if self.st["steps"]:
            self.st["steps"][-1]["note"] = str(text)[:600]
        self._save()

    def finish(self, message, result=None):
        for s in self.st["steps"]:
            if s["state"] == "running":
                s["state"] = "done"
                s["secs"] = round(time.time() - s["t"], 1)
        self.st.update(state="done", message=message, result=result or {}, ended=time.time())
        self._save()

    def fail(self, err):
        for s in self.st["steps"]:
            if s["state"] == "running":
                s["state"] = "failed"
                s["note"] = s.get("note") or str(err)[:300]     # the step's own reason stays; err is the message
        self.st.update(state="failed", message=str(err)[:400], ended=time.time())
        self._save()


def start(mt, kind, fn, by="", uid=None):
    """Run fn(mt, steps) behind the page. → False when a job is already running on this router. uid: the person
    told when it ends (apps/core/background.py — the toast and Background jobs)."""
    if running(mt):
        return False
    steps = Steps(mt, kind, by)
    label = f"{mt.name}: {kind}"
    link = f"/mikrotik/{mt.pk}/"
    tell = None
    if uid:
        from apps.core import background
        job = f"mt{mt.pk.hex[:8]}{secrets.token_hex(3)}"
        background.notify(uid, label, text="Working on it…", job=job, state="running", link=link,
                          link_label="Watch")

        def tell(ok, text):
            background.notify(uid, label, ok=ok, text=text, job=job, link=link, link_label="Open")

    def run():
        from django.db import connection
        try:
            from .routeros import session
            with session(mt):
                msg, res = fn(mt, steps)
            steps.finish(msg, res)
            if tell:
                tell(True, msg)
        except Exception as e:                          # noqa: BLE001 — shown on the page, step by step
            from .routeros import RouterError
            if not isinstance(e, RouterError):
                log.error("router job %s on %s:\n%s", kind, mt.name, traceback.format_exc())
            steps.fail(e if isinstance(e, RouterError) else f"{type(e).__name__}: {e}")
            if tell:
                failed = next((x["name"] for x in steps.st["steps"] if x["state"] == "failed"), "")
                tell(False, (f"{failed}: " if failed else "") + steps.st["message"])
        finally:
            if not INLINE:
                connection.close()

    if INLINE:
        run()
    else:
        threading.Thread(target=run, name=f"mt-job-{kind}", daemon=True).start()
    return True
