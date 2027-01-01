"""
Self-healing, the app's side. The root agent does the work (agent/heal.py) — it keeps going when this side is
stuck. Every minute this side:

* sends it the owner's choices and what only the app knows: which services the modules need (the call server of
  EHS Talk, RADIUS, CCTV…), how many customers are online, calls going on, and whether now is a quiet moment;
* learns the box's quiet hours (customers online, hour by hour, over the last weeks);
* tells the owner what happened — a service put back, a restart coming (with Postpone / Cancel), the box back up —
  and asks first when the owner chose "ask me";
* when restarting did not fix it, tells TapTap support (if the owner allows) with the box's health report.
"""
import datetime
import logging

from django.core.cache import cache
from django.utils import timezone

from agent import client as agent

from .models import HealSettings

log = logging.getLogger("ehs.healing")
STATUS_KEY = "heal:status"
SEEN_KEY = "heal:seen"
CALLS_KEY = "heal:calls"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class HealError(Exception):
    pass


# ------------------------------------------------------------------ facts only the app knows
def wanted_units():
    """Services the enabled modules need — the agent puts them back when they stop."""
    from apps.core.models import Module
    on = set(Module.enabled_keys())
    out = []
    for mod, units in (("mikrotik", ["ehs-radius"]), ("team", ["ehs-team"]), ("cctv", ["ehs-nvr"]),
                       ("iot", ["ehs-iot", "mosquitto"]), ("fleet", ["ehs-fleet"]), ("proxy", ["ehs-proxy"]), ("talk", ["asterisk"]),
                       ("printing", ["ehs-printd"]), ("files", ["ehs-line"]), ("security", ["ehs-secd"]), ("taptap", ["ehs-rosapi"])):
        if mod in on:
            out += units
    try:
        from apps.taptap.models import TapTapLink
        if TapTapLink.get().enabled and "ehs-rosapi" not in out:
            out.append("ehs-rosapi")
    except Exception:
        pass
    try:
        from apps.meetings.ears import wanted
        if "files" in on and wanted():
            out.append("ehs-scribe")
    except Exception:
        pass
    return sorted(set(out))


def customers_now():
    try:
        from apps.hotspot.models import Session
        return Session.objects.filter(status="active").count()
    except Exception:
        return None


def calls_now():
    """Calls going on (EHS Talk) — a restart waits for them. Asked at most once a minute."""
    hit = cache.get(CALLS_KEY)
    if hit is not None:
        return hit
    n = 0
    try:
        from apps.core.modules import is_enabled
        if is_enabled("talk"):
            from apps.talk import core as talk
            n = len((talk.status() or {}).get("calls") or [])
    except Exception:
        n = 0
    cache.set(CALLS_KEY, n, 50)
    return n


def jobs_ok():
    """Usage, time limits and payments ran in the last 3 minutes (the hotspot's own heartbeat)."""
    import time

    from django.conf import settings
    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        return True
    from apps.core.health import TICK_KEY
    last = cache.get(TICK_KEY)
    return last is None or time.time() - last < 180          # unknown (just started): not a reason


def learn(s, customers, now=None):
    """Customers online by hour of the day, a slow moving average: the box learns when it is quiet."""
    if customers is None:
        return
    now = timezone.localtime(now or timezone.now())
    key = str(now.hour)
    prof = dict(s.quiet_profile or {})
    avg, n = (prof.get(key) or [None, 0])
    avg = customers if avg is None else avg + (customers - avg) * (0.02 if n > 50 else 1 / (n + 1))
    prof[key] = [round(avg, 2), min(n + 1, 100000)]
    s.quiet_profile = prof


def quietest_hour(s):
    """The hour with the fewest customers, once the box has seen every hour a few times (else None)."""
    prof = {int(h): v for h, v in (s.quiet_profile or {}).items() if v and v[1] >= 30}
    if len(prof) < 20:
        return None
    return min(prof, key=lambda h: (prof[h][0], h))


def is_quiet(s, customers, now=None):
    now = timezone.localtime(now or timezone.now())
    if customers is not None and customers <= s.quiet_customers:
        return True
    q = quietest_hour(s)
    return q is not None and now.hour == q


def policy(s=None, now=None):
    s = s or HealSettings.get()
    n = customers_now()
    from .routers import holds_for_box
    return {"mode": s.mode, "gap_h": s.gap_hours, "countdown_min": s.countdown_minutes,
            "max_wait_h": s.max_wait_hours, "schedules": s.schedules or [], "units": wanted_units(),
            "customers": n, "calls": calls_now(), "quiet": is_quiet(s, n, now), "app_ok": jobs_ok(),
            "hold": holds_for_box(s.plan or {})}


# ------------------------------------------------------------------ talking to the agent
def push(s=None):
    s = s or HealSettings.get()
    try:
        st = agent.call("heal_policy", timeout=20, policy=policy(s))
    except agent.AgentError as e:
        raise HealError(str(e))
    cache.set(STATUS_KEY, st, 180)
    return st


def status(fresh=False):
    if not fresh:
        hit = cache.get(STATUS_KEY)
        if hit:
            return hit
    try:
        st = agent.call("heal_status", timeout=10)
    except agent.AgentError as e:
        return {"error": str(e), "log": [], "units": {}, "policy": {}}
    cache.set(STATUS_KEY, st, 180)
    return st


def action(name, minutes=None, user=None, by=None):
    by = by or ((user.get_full_name() or user.username) if user is not None and user.is_authenticated else "the owner")
    try:
        st = agent.call("heal_action", timeout=20, action=name, minutes=minutes, by=by)
    except agent.AgentError as e:
        raise HealError(str(e))
    cache.set(STATUS_KEY, st, 180)
    return st


def restart_service(unit):
    try:
        agent.call("heal_service", timeout=30, name=unit)
    except agent.AgentError as e:
        raise HealError(str(e))
    cache.delete(STATUS_KEY)


# ------------------------------------------------------------------ every minute
def tick(now=None):
    s = HealSettings.get()
    learn(s, customers_now(), now)
    s.save(update_fields=["quiet_profile", "updated"])
    try:
        st = push(s)
    except HealError as e:
        log.info("self-healing: agent not reachable: %s", e)
        kicked = None
        try:                                       # it can't restart itself: after a few minutes, do it from here
            kicked = agent_down(s, str(e), now)
        except Exception:
            log.exception("self-healing: restarting the agent")
        try:                                       # the routers still get their minute (the box's facts unknown)
            from . import routers
            routers.tick({"error": str(e)}, None)
        except Exception:
            log.exception("self-healing: routers")
        return {"agent": "unreachable", "restarted": kicked}
    cache.delete(AGENT_DOWN_KEY)
    told = tell(st, s)
    web = web_tick(s)
    rt = {}
    try:                                           # the MikroTik routers next to the box (apps/healing/routers.py)
        from . import routers
        rt = routers.tick(st, None)
    except Exception:
        log.exception("self-healing: routers")
    return {"need": (st.get("need") or {}).get("level", ""), "pending": bool(st.get("pending")), "told": told,
            "routers": rt, "web": web}


# ------------------------------------------------------------------ the admin pages (agent/webguard.py)
WEB_TOLD_KEY = "heal:web-told"


def web_status():
    try:
        return agent.call("web_status", timeout=10)
    except agent.AgentError as e:
        return {"status": "unknown", "error": str(e), "incidents": [], "last": {}}


def web_repair(user=None):
    try:
        return agent.call("web_repair", timeout=200, by=getattr(user, "username", "") or "")
    except agent.AgentError as e:
        raise HealError(str(e))


def web_tick(s):
    """Every minute: the agent learns where admins sign in from (its firewall lifeline keeps them in); when it could
    not bring the admin pages back, the owner is alerted and TapTap support asked (once a day, if allowed)."""
    try:
        from apps.core.models import AdminSeen
        agent.call("web_admins", timeout=10, ips=AdminSeen.recent())
        st = agent.call("web_status", timeout=10)
    except agent.AgentError:
        return ""
    status = st.get("status", "")
    inc = next((i for i in reversed(st.get("incidents") or []) if i.get("state") == "open"), None)
    if status == "down" and inc and cache.get(WEB_TOLD_KEY) != inc.get("id"):
        cache.set(WEB_TOLD_KEY, inc.get("id"), 7 * 86400)
        what = inc.get("cause") or inc.get("title") or "The admin pages do not answer"
        steps = "; ".join(x.get("what", "") for x in (inc.get("steps") or [])[-6:])
        try:
            from apps.monitoring.services import notify
            notify("critical", "healing", "The admin pages do not answer", f"{what}. The box tried: {steps}"[:900],
                   dedupe_minutes=120)
        except Exception:                          # noqa: BLE001
            log.debug("web notify", exc_info=True)
        escalate(s, f"The admin pages do not answer and the box could not repair them. Why: {what}. "
                    f"It tried: {steps}", urgent=True)
    return status


AGENT_DOWN_KEY = "heal:agent-down-since"
AGENT_DOWN_MIN = 5            # minutes the agent may not answer before self-healing restarts it
AGENT_KICK_EVERY = 30 * 60    # at most once per half hour: more than that is for systemd and TapTap support


def agent_down(s, err, now=None):
    """The root agent hasn't answered.  It is the one that heals everything else, so a hung agent can't heal itself:
    after AGENT_DOWN_MIN minutes restart it from here (Box health's button does the same by hand).  Not when
    self-healing is off, not during an update (that restarts it itself).  True/False: restarted, None: not yet."""
    import time as _time

    from apps.core import health
    from apps.updates.services import updater_status

    now = now.timestamp() if hasattr(now, "timestamp") else (now or _time.time())
    since = cache.get(AGENT_DOWN_KEY)
    if since is None:
        cache.set(AGENT_DOWN_KEY, now, 6 * 3600)
        return None
    if now - since < AGENT_DOWN_MIN * 60 or s.mode == "off":
        return None
    if (updater_status() or {}).get("state") in ("running", "rebooting"):
        return None
    last = cache.get(health.KICK_KEY) or {}
    if now - (last.get("at") or 0) < AGENT_KICK_EVERY:
        return None
    ok, msg = health.restart_agent(by="self-healing")
    from . import routers
    mins = max(1, int((now - since) // 60))
    if ok:
        routers.note(s, None, "agent", f"The hotspot service didn't answer for {mins} min: self-healing restarted it",
                     f"Paid customers stay logged in. What it said last: {err[:160]}")
    else:
        routers.note(s, None, "failed", "The hotspot service doesn't answer and self-healing could not restart it", msg)
    return ok


def _when(ts):
    return timezone.localtime(datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc))


def tell(st, s):
    """Each new entry of the agent's log, once: an alert for the owner (and TapTap support when it is stuck)."""
    from apps.monitoring.services import notify
    seen = cache.get(SEEN_KEY)
    first = seen is None
    seen = set(seen or [])
    sent = 0
    for e in st.get("log", []):
        if e["id"] in seen:
            continue
        seen.add(e["id"])
        if first and timezone.now().timestamp() - e.get("at", 0) > 3600:     # history from before: no flood
            continue
        kind, title, detail = e.get("kind"), e.get("title", ""), e.get("detail", "")
        if kind == "heal":
            notify("warning", "healing", title, "The box noticed it and started it again by itself.", 0)
        elif kind == "healed":
            notify("info", "healing", title, detail, 0)
        elif kind == "gave_up":
            notify("critical", "healing", title, detail, 0)
            if e.get("unit") in ("dnsmasq", "nginx", "ehs-web", "ehs-worker-fast", "ehs-beat", "redis-server",
                                 "asterisk"):
                escalate(s, f"{title}. The box tried to start it 3 times.\n\n{detail}")
        elif kind == "need" and s.mode == "ask":
            notify("warning", "healing", "The box needs a restart — your choice",
                   f"{detail}\n\nSystem › Self-healing: restart now or at the next quiet moment.", 0)
        elif kind == "need" and s.mode == "auto":
            notify("info", "healing", title, detail + ("\n\nIt restarts by itself — at a quiet moment unless it is "
                                                        "urgent. Cancel it on System › Self-healing."), 0)
        elif kind == "announce":
            p = st.get("pending") or {}
            at = f" at {_when(p['at']):%H:%M}" if p.get("at") else ""
            notify("warning", "healing", f"{title}{at}", detail + "\n\nPostpone or cancel it on System › Self-healing.", 0)
        elif kind == "back":
            notify("info", "healing", "The box restarted and is back", detail, 0)
        elif kind == "stopped":
            notify("critical", "healing", title, detail, 0)
            escalate(s, f"{title}.\n\n{detail}", urgent=True)
        elif kind in ("skipped", "cancelled", "postponed", "approved"):
            notify("info", "healing", title, detail, 0)
        sent += 1
    cache.set(SEEN_KEY, sorted(seen)[-400:], None)
    return sent


def escalate(s, text, urgent=False):
    """Restarting did not fix it: TapTap support hears about it (at most once a day), with the health report."""
    if not s.tell_taptap:
        return None
    if s.last_taptap_at and timezone.now() - s.last_taptap_at < datetime.timedelta(hours=24):
        return None
    try:
        from apps.taptap import fleet
        req = fleet.ask("[Self-healing] " + text, category="hardware", urgent=urgent,
                        name="Self-healing (automatic)", page="/system/healing/")
        HealSettings.objects.filter(pk=s.pk).update(last_taptap_at=timezone.now())
        try:
            fleet.checkin(force=True, timeout=10)
        except Exception:
            pass
        return req
    except Exception:
        log.exception("self-healing: could not tell TapTap support")
        return None


# ------------------------------------------------------------------ for the pages
def banner():
    """The top bar: a restart coming (countdown), or the owner's approval needed."""
    st = cache.get(STATUS_KEY) or {}
    p = st.get("pending")
    if p and p.get("at"):
        return {"kind": "pending", "at": _when(p["at"]), "why": p.get("why", ""), "auto": p.get("kind") == "auto"}
    need = st.get("need")
    if need and (st.get("policy") or {}).get("mode") == "ask" and not st.get("approve_quiet"):
        return {"kind": "ask", "why": "; ".join(r["title"] for r in need.get("reasons", []))}
    return None


def parse_schedules(post, prefix="s"):
    """Rows of the planned-restarts form → [{"days": [...], "at": "HH:MM"}]."""
    out = []
    for i in range(6):
        at = (post.get(f"{prefix}{i}_at") or "").strip()
        days = sorted({int(d) for d in post.getlist(f"{prefix}{i}_days") if d.isdigit() and 0 <= int(d) <= 6})
        if at and days and len(at) == 5 and at[2] == ":" and at[:2].isdigit() and at[3:].isdigit() \
                and int(at[:2]) < 24 and int(at[3:]) < 60:
            out.append({"days": days, "at": at})
    return out


def describe(sched):
    days = sched.get("days") or []
    if days == list(range(7)):
        when = "Every day"
    elif days == [0, 1, 2, 3, 4]:
        when = "Weekdays"
    elif days == [5, 6]:
        when = "Weekends"
    else:
        when = ", ".join(DAYS[d] for d in days)
    return f"{when} at {sched.get('at')}"
