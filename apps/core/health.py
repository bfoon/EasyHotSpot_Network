"""
Box health — "the box sometimes sleeps or freezes and the connection drops": what happened, why, and what keeps
it steady.  System › Box health, `ehs health`, the console menu and alerts all read from here.

The agent's health watch (agent/health.py) sees the machine: sleeps, stalls, sudden stops, network cards that
hung, memory running out, the "never sleep" protections.  This side adds what only the app knows: are the
background jobs (usage, time limits, payments) still running, is a queue piling up, does the IDS profile fit
the memory.
"""
import time

from django.conf import settings
from django.core.cache import cache

from agent import client as agent

TICK_KEY = "ehs:tick:fast"            # set by every accounting tick (apps.hotspot.tasks)
SEEN_KEY = "ehs:health:alerted"

KIND_ICON = {"sleep": "bi-moon-stars", "stall": "bi-hourglass-split", "boot": "bi-power", "nic": "bi-ethernet",
             "link": "bi-plug", "oom": "bi-memory", "lockup": "bi-cpu", "io": "bi-hdd", "disk": "bi-hdd",
             "heat": "bi-thermometer-high", "power": "bi-lightning-charge", "hardware": "bi-motherboard",
             "sleep_ask": "bi-moon", "power_key": "bi-power", "busy": "bi-sign-stop", "jobs": "bi-gear-wide",
             "service": "bi-arrow-repeat", "restart": "bi-arrow-clockwise"}


def report(history=True):
    try:
        r = agent.call("health", timeout=20, history=history)
        if not isinstance(r, dict):
            raise agent.AgentError("no answer")
    except agent.AgentError as e:
        return {"error": str(e), "events": [], "checks": [], "app": app_checks(), "history": [], "now": {},
                "off": [],
                "verdict": {"level": "warning", "title": "The hotspot service doesn't answer",
                            "text": "The agent (ehs-agent) is not reachable — restart the box or the service."}}
    r["app"] = app_checks((r.get("machine") or {}).get("ram_mb"))
    for e in r.get("events", []):
        e["icon"] = KIND_ICON.get(e.get("kind"), "bi-info-circle")
    r["verdict"] = verdict(r)
    return r


def app_checks(ram=None):
    """[{key, title, ok, detail}] — what only the app can see."""
    out = []
    if not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        last = cache.get(TICK_KEY)
        late = time.time() - last if last else None
        out.append({"key": "jobs", "title": "Hotspot jobs run on time", "ok": late is not None and late < 120,
                    "detail": (f"Usage, time limits and payments ran {int(late)} s ago." if late is not None and
                               late < 120 else
                               "Usage, time limits and payments have not run for "
                               + (f"{int(late // 60)} min" if late else "a while")
                               + ": customers' time isn't counted and paid logins wait. Restart ehs-worker-fast "
                                 "and ehs-beat (or the box).")})
        depth = queue_depth()
        if depth:
            big = {q: n for q, n in depth.items() if n > 50}
            out.append({"key": "queue", "title": "No backlog of jobs", "ok": not big,
                        "detail": ("Waiting: " + ", ".join(f"{n} in {q}" for q, n in depth.items()) + "."
                                   if any(depth.values()) else "Nothing is waiting.")
                        + (" A backlog means a worker is stuck or too slow." if big else "")})
    try:
        from apps.core.modules import is_enabled
        from apps.security.models import SecuritySettings
        s = SecuritySettings.get()
        ram = ram or cache.get("ehs:health:ram") or 0
        if is_enabled("security") and s.mode != "off" and ram:
            need = {"low": 0, "medium": 3500, "high": 7000}[s.performance]
            out.append({"key": "ids", "title": "IDS fits the memory", "ok": ram >= need,
                        "detail": (f"Profile '{s.performance}' on {ram // 1024 or 1} GB of memory."
                                   if ram >= need else
                                   f"The IDS profile '{s.performance}' needs more memory than this box has "
                                   f"({ram} MB): it pushes the box into swapping, and the box seems to freeze. "
                                   "Choose 'low' in Shield › Shield settings.")})
    except Exception:
        pass
    return out


def queue_depth():
    try:
        from easyhotspot.celery import app
        with app.connection_for_read() as conn:
            client = conn.default_channel.client
            return {q: int(client.llen(q)) for q in ("celery", "fast")}
    except Exception:
        return {}


def verdict(r):
    """{level, title, text}: one line for the top of the page."""
    week = time.time() - 7 * 86400
    bad = [e for e in r.get("events", []) if e.get("at", 0) > week and e.get("severity") == "critical"]
    checks = [c for c in r.get("checks", []) + r.get("app", []) if c.get("ok") is False]
    n = lambda test: sum(e.get("count") or 1 for e in bad if test(e))                  # noqa: E731
    sleeps = n(lambda e: e["kind"] == "sleep" or e.get("cause") == "slept")
    stops = n(lambda e: e["kind"] == "boot" and e.get("cause") != "slept")
    stalls = n(lambda e: e["kind"] in ("stall", "lockup", "busy"))
    loops = n(lambda e: e["kind"] == "service")
    nic = n(lambda e: e["kind"] == "nic")
    parts = [p for p in (f"slept {sleeps}×" if sleeps else "", f"stopped suddenly {stops}×" if stops else "",
                         f"froze {stalls}×" if stalls else "", f"network card hung {nic}×" if nic else "",
                         f"a service kept crashing {loops}×" if loops else "") if p]
    if parts:
        return {"level": "critical", "title": "This week the box " + ", ".join(parts),
                "text": "Each event below says what happened and what to do. "
                        + ("Switch on the protections that are still off." if checks else
                           "All protections are on now.")}
    if checks:
        return {"level": "warning", "title": f"{len(checks)} protection{'s' if len(checks) > 1 else ''} still off",
                "text": "Nothing went wrong this week, but the box isn't protected against "
                        + ", ".join(c["title"].lower() for c in checks[:3]) + "."}
    return {"level": "ok", "title": "Steady", "text": "No sleep, freeze or sudden stop this week, and every "
                                                      "protection is on."}


def alert_new():
    """New critical/warning events → Monitoring alerts (each once)."""
    try:
        r = agent.call("health", timeout=20, history=False) or {}
    except agent.AgentError:
        return {"agent": "unreachable"}
    if r.get("machine", {}).get("ram_mb"):
        cache.set("ehs:health:ram", r["machine"]["ram_mb"], 86400)
    seen = set(cache.get(SEEN_KEY) or [])
    first = not seen and cache.get(SEEN_KEY) is None
    from apps.monitoring.services import notify
    sent = 0
    for e in r.get("events", []):
        if e["id"] in seen:
            continue
        seen.add(e["id"])
        if first and time.time() - e.get("at", 0) > 3600:        # history from before alerts existed: no flood
            continue
        if e.get("severity") in ("critical", "warning"):
            notify(e["severity"], "system", e["title"][:150], e.get("advice", ""), 0)
            sent += 1
    cache.set(SEEN_KEY, sorted(seen)[-500:], None)
    return {"alerted": sent}


TITLES = {"sleep": "never sleeps", "screen": "screen stays on", "usb": "USB stays powered",
          "nic": "network cards at full power", "services": "services restart and are protected",
          "panic": "restarts after a crash", "journal": "keeps its log", "watchdog": "restarts itself if it freezes",
          "cstate": "processor deep sleep limited", "aspm": "PCIe power saving off"}


def named(keys):
    return ", ".join(TITLES.get(k, k) for k in keys)


def fix(keys=None):
    return agent.call("power_harden", timeout=300, keys=keys, force=bool(keys))


def undo(key):
    return agent.call("power_undo", timeout=300, key=key)


def summary_line():
    """For the dashboard: a short warning when the box slept, froze or stopped in the last day, else None."""
    try:
        r = agent.call("health", timeout=5, history=False) or {}
    except agent.AgentError:
        return None
    day = time.time() - 86400
    bad = [e for e in r.get("events", []) if e.get("at", 0) > day and e.get("severity") == "critical"]
    if not bad:
        return None
    return {"count": len(bad), "title": bad[-1]["title"]}
