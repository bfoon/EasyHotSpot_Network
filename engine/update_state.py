"""What the root updater is doing, read from its status.json by the website, the agent and the healer.

The updater writes "running" first and the result last. When something stops it in between (the terminal it was started from closed, the
box went off, no memory left), "running" would stand there for ever: no update could start any more, and the box would not heal its services.
So "running" is believed only while that process lives."""
import datetime
import json
import os
import time

QUIET = 35 * 60                                   # an updater that wrote no pid: no step of it waits longer than 30 minutes
WHY = "The updater was stopped before it had finished. Nothing is running any more: start the update again."


def started(pid):
    """When a process began, in the kernel's own count: a new process with an old number is another one. None: it is gone."""
    try:
        with open(f"/proc/{int(pid)}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, ValueError, IndexError, TypeError):
        return None


def _load(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def last_word(st, path):
    """Seconds since it wrote anything"""
    t = 0
    for p in (st.get("log"), path):
        try:
            t = max(t, os.path.getmtime(p))
        except (OSError, TypeError, ValueError):
            pass
    return time.time() - t if t else 0


def dead(st, path):
    if st.get("state") != "running":
        return False
    if st.get("pid") and started(1) is not None:                 # where /proc hides other processes, only time tells
        return started(st["pid"]) != st.get("pid_start")
    return last_word(st, path) > QUIET


def read(path):
    st = _load(path)
    if dead(st, path):
        st = _load(path)                                         # it may have finished while we looked
        if dead(st, path):
            end = time.time() - last_word(st, path)
            st.update(state="failed", stopped=True, error=WHY, finished=datetime.datetime.fromtimestamp(end, datetime.timezone.utc).isoformat())
            for p in st.get("phases") or []:
                if isinstance(p, dict) and p.get("ok") is None:
                    p["ok"] = False
    return st


def busy(path):
    return read(path).get("state") in ("running", "rebooting")
