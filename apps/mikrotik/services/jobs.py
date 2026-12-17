"""Long router jobs (Connect, bringing a router's plans and vouchers in) run behind the page, one at a time per router.

The page shows each step as it happens (job.json, polled) instead of waiting on one web request: Connect over SSH
on a busy router can take longer than a page may wait, and then nothing at all was shown. A step that fails says
which step and what the router answered; the steps before it stay done.
"""
import logging
import threading
import time
import traceback

from django.core.cache import cache

log = logging.getLogger("ehs.mikrotik")
TTL = 3600
INLINE = False                    # tests: run in the caller's thread


def _key(mt):
    return f"mt:job:{mt.pk}"


def state(mt):
    return cache.get(_key(mt))


def running(mt):
    st = state(mt)
    return bool(st and st.get("state") == "running" and time.time() - st.get("beat", 0) < 600)


class Steps:
    """step("Plans") marks the previous step done and shows the new one; note() adds a line to the current one."""

    def __init__(self, mt, kind, by):
        self.mt = mt
        self.st = {"kind": kind, "state": "running", "steps": [], "started": time.time(), "beat": time.time(),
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
            self.st["steps"][-1]["note"] = str(text)[:300]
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
                s["note"] = str(err)[:300]
        self.st.update(state="failed", message=str(err)[:400], ended=time.time())
        self._save()


def start(mt, kind, fn, by=""):
    """Run fn(mt, steps) behind the page. → False when a job is already running on this router."""
    if running(mt):
        return False
    steps = Steps(mt, kind, by)

    def run():
        from django.db import connection
        try:
            from .routeros import session
            with session(mt):
                msg, res = fn(mt, steps)
            steps.finish(msg, res)
        except Exception as e:                          # noqa: BLE001 — shown on the page, step by step
            from .routeros import RouterError
            if not isinstance(e, RouterError):
                log.error("router job %s on %s:\n%s", kind, mt.name, traceback.format_exc())
            steps.fail(e if isinstance(e, RouterError) else f"{type(e).__name__}: {e}")
        finally:
            if not INLINE:
                connection.close()

    if INLINE:
        run()
    else:
        threading.Thread(target=run, name=f"mt-job-{kind}", daemon=True).start()
    return True
