"""
Self-healing for the MikroTik routers next to the box (System › Self-healing › Routers).

Every minute, after the box read each router's health (apps/mikrotik/tasks.py poll: one short API login), this side
asks: **who is unwell — the box, a router, both, or the cable between them?** — and does the one thing that helps.

What makes a router need a restart (it is reached over its API; when the API hangs but the router still answers ping,
over SSH):
    now   memory nearly gone (≥ 95 % used for 5 min) · customers cannot log in: the router has customers on but has sent
          the box no login or usage report (RADIUS) for 20 min while the box's RADIUS is fine
    soon  little memory (≥ 90 % for 20 min) · memory leaking: rising steadily for a day and full within 6 hours at this
          pace · the processor flat out (≥ 95 % for 20 min) · the router routes and answers ping, but its API has not
          answered for 10 min
What a restart does not fix, it says instead of restarting: a router that does not answer at all (power, cable), one
that loses packets on the way (a cable or a port), one that is too hot.

The rules (the box's own, for each router): never within `gap_hours` of the router's last start (a power cut counts —
the router's own uptime says when); a restart that can wait waits for a quiet moment on that router (few customers on
it, or the box's quietest hour) — `max_wait_hours` at most; a warning first (`countdown_minutes`), Postpone / Cancel;
never during an update, a safe Apply, a call, a configuration change on that router, the box's own restart, or another
router's; never twice a day for the same trouble — then it stops and says so (and tells TapTap support, if allowed).
Per router: fix it by itself, ask first, or watch only. Planned restarts (days and a time), skipped when the router
started within its gap anyway.

Both need it: one break instead of two. The more urgent goes first (a router whose customers cannot log in before a box
that can wait); same urgency: the owner's order (the box first — so the router comes back to a box that answers logins
at once — or the router first). The second follows as soon as the first is back and well, with a one-minute warning,
instead of waiting for another quiet moment. The plan lives in the database, so it carries on after the box's own
restart. The owner can restart the box only, a router only, or both in either order at any time.
"""
import datetime
import logging
import time

from django.utils import timezone

from .models import HealSettings, RouterHeal

log = logging.getLogger("ehs.healing.routers")

MEM_NOW, MEM_NOW_MIN = 95, 5
MEM_SOON, MEM_SOON_MIN = 90, 20
CPU_SOON, CPU_SOON_MIN = 95, 20
RADIUS_SILENT_MIN = 20
API_HUNG_MIN = 10
UNREACHABLE_MIN = 5
HOT_C = 80
LEAK_FULL, LEAK_WITHIN_H, LEAK_MIN_H = 97, 6, 12
BACK_WITHIN = 10 * 60
LOOP_DAY = 2
CAN_EVERY = 6 * 3600
LOG_KEEP = 200
SEQ_COUNTDOWN = 1
PLAN_TOO_OLD = 12 * 3600
HOLD_LIMIT = {"now": 10 * 60, "soon": 30 * 60}
DEFAULT_COUNTDOWN = 5


def _now():
    return time.time()


def _dur(s):
    s = int(max(0, s or 0))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    return f"{s / 3600:.1f} h".replace(".0 h", " h")


def _hm(ts):
    return timezone.localtime(datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)).strftime("%H:%M")


def heal_for(mt):
    rh, _ = RouterHeal.objects.get_or_create(router=mt)
    return rh


def routers():
    from apps.mikrotik.models import MikroTik
    try:
        from apps.mikrotik.tasks import _mine
        return _mine(MikroTik.objects.filter(enabled=True).order_by("name"))
    except Exception:
        return list(MikroTik.objects.filter(enabled=True).order_by("name"))


# ------------------------------------------------------------------ what the minute samples say
def samples(mt, key, minutes, now=None):
    """[(epoch, value)] of the router's minute samples (apps/mikrotik/tasks.py: mt:<id>:cpu|mem|hotspot_users)."""
    from apps.monitoring.models import MetricSample
    now = now or _now()
    since = datetime.datetime.fromtimestamp(now - minutes * 60, tz=datetime.timezone.utc)
    rows = MetricSample.objects.filter(key=f"mt:{mt.pk.hex[:8]}:{key}", ts__gte=since).order_by("ts") \
        .values_list("ts", "value")
    return [(t.timestamp(), v) for t, v in rows]


def sustained(mt, key, test, minutes, now=None):
    """Every sample of the last `minutes` passes — and there are enough of them (at least 80 % of the minutes)."""
    rows = samples(mt, key, minutes, now)
    return len(rows) >= max(2, int(minutes * 0.8)) and all(test(v) for _, v in rows)


def leak(mt, now=None):
    """Memory climbing steadily for a day: (hours until LEAK_FULL %) — or None. Hour averages, a straight line."""
    rows = samples(mt, "mem", 24 * 60, now)
    if len(rows) < LEAK_MIN_H * 50:
        return None
    hours = {}
    for t, v in rows:
        hours.setdefault(int(t // 3600), []).append(v)
    pts = sorted((h, sum(v) / len(v)) for h, v in hours.items())
    if len(pts) < LEAK_MIN_H or pts[-1][0] - pts[0][0] < LEAK_MIN_H:
        return None
    n = len(pts)
    mx, my = sum(h for h, _ in pts) / n, sum(v for _, v in pts) / n
    sxx = sum((h - mx) ** 2 for h, _ in pts)
    sxy = sum((h - mx) * (v - my) for h, v in pts)
    syy = sum((v - my) ** 2 for _, v in pts)
    if not sxx or not syy:
        return None
    slope = sxy / sxx                                    # % per hour
    r2 = sxy * sxy / (sxx * syy)
    cur = pts[-1][1]
    if slope < 0.25 or r2 < 0.8 or cur < 70 or cur >= LEAK_FULL:
        return None
    left = (LEAK_FULL - cur) / slope
    return round(left, 1) if left <= LEAK_WITHIN_H else None


def ping(host):
    """{"sent", "got", "loss"} from the box to the router — or None when unknown."""
    import re

    from agent import client as agent
    try:
        out = agent.call("diag", timeout=20, kind="ping", target=host, count=3).get("output", "")
    except Exception:
        return None
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", out)
    if not m:
        return None
    sent, got = int(m.group(1)), int(m.group(2))
    return {"sent": sent, "got": got, "loss": round(100 * (sent - got) / sent) if sent else 100}


# ------------------------------------------------------------------ the doctor
def doctor(mt, rh, ctx, now=None):
    """What is wrong with this router: [{key, title, level: now|soon|alert, detail}]."""
    now = now or _now()
    out = []
    st = rh.state
    seen = mt.last_seen.timestamp() if mt.last_seen else 0
    silent_api = now - seen if seen else None
    if mt.status in ("offline", "error") and (silent_api is None or silent_api >= UNREACHABLE_MIN * 60):
        p = ctx.get("pings", {}).get(mt.pk)
        if p is None and not ctx.get("no_ping"):       # (the agent pings: not while it doesn't answer)
            p = ctx.setdefault("pings", {})[mt.pk] = ping(mt.host)
        if p and p["got"] and silent_api is not None and silent_api >= API_HUNG_MIN * 60:
            out.append({"key": "api_hung", "level": "soon",
                        "title": f"Its API has not answered for {_dur(silent_api)}, but it answers ping",
                        "detail": "The router still routes; its management has hung. A restart over SSH puts it right."})
        elif p is not None and not p["got"]:
            out.append({"key": "unreachable", "level": "alert",
                        "title": f"It does not answer at all ({_dur(silent_api or 0)})",
                        "detail": "Not even ping: is it powered, is the cable in? A restart from the box can't reach it."})
        return out
    if mt.status != "online":
        return out
    if sustained(mt, "mem", lambda v: v >= MEM_NOW, MEM_NOW_MIN, now):
        out.append({"key": "mem_full", "level": "now", "title": f"Its memory is nearly gone (≥ {MEM_NOW} % used for "
                    f"{MEM_NOW_MIN} min)", "detail": f"{mt.mem} % used now."})
    elif sustained(mt, "mem", lambda v: v >= MEM_SOON, MEM_SOON_MIN, now):
        out.append({"key": "mem_low", "level": "soon", "title": f"Little memory left (≥ {MEM_SOON} % used for "
                    f"{MEM_SOON_MIN} min)", "detail": f"{mt.mem} % used now."})
    else:
        left = leak(mt, now)
        if left is not None:
            out.append({"key": "mem_leak", "level": "soon",
                        "title": f"Its memory keeps filling up — full in about {_dur(left * 3600)} at this pace",
                        "detail": "It has been climbing steadily for a day: a leak a restart clears. "
                                  "Better at a quiet moment than when it runs out."})
    if sustained(mt, "cpu", lambda v: v >= CPU_SOON, CPU_SOON_MIN, now):
        out.append({"key": "cpu", "level": "soon", "title": f"Its processor is flat out (≥ {CPU_SOON} % for "
                    f"{CPU_SOON_MIN} min)", "detail": f"{mt.cpu} % now."})
    if mt.mode == "hotspot" and mt.connected and (mt.hotspot_users or 0) > 0 and ctx.get("radius_ok", True):
        last = mt.last_radius.timestamp() if mt.last_radius else 0
        users_long = sustained(mt, "hotspot_users", lambda v: v > 0, RADIUS_SILENT_MIN, now)
        if last and now - last >= RADIUS_SILENT_MIN * 60 and users_long:
            out.append({"key": "radius_silent", "level": "now",
                        "title": f"Customers can't log in: {mt.hotspot_users} on, but no login or usage report for "
                                 f"{_dur(now - last)}",
                        "detail": "The box's login service (RADIUS) is fine; the router stopped asking it."})
    if mt.temperature is not None and mt.temperature >= HOT_C:
        out.append({"key": "hot", "level": "alert", "title": f"It is hot: {mt.temperature:.0f} °C",
                    "detail": "A restart won't cool it: give it air, shade, or a fan."})
    p = ctx.get("pings", {}).get(mt.pk)
    if p and 20 <= p["loss"] < 100:
        out.append({"key": "loss", "level": "alert", "title": f"{p['loss']} % of packets lost between the box and it",
                    "detail": "A restart won't fix a cable or a port: check the cable between them."})
    return out


def level(reasons):
    lv = {r["level"] for r in reasons}
    return "now" if "now" in lv else "soon" if "soon" in lv else ""


# ------------------------------------------------------------------ the log
def note(s, mt, kind, title, detail="", **extra):
    """One line of the routers' timeline (System › Self-healing) and an alert for the owner."""
    e = {"at": _now(), "id": f"r{int(_now() * 1000)}{kind[:2]}", "kind": kind, "title": title, "detail": detail,
         "router": mt.name if mt is not None else "", **extra}
    s.router_log = (list(s.router_log or []) + [e])[-LOG_KEEP:]
    HealSettings.objects.filter(pk=s.pk).update(router_log=s.router_log)
    _tell(s, e)
    return e


def _tell(s, e):
    try:
        from apps.monitoring.services import notify
    except Exception:
        return
    kind, title, detail = e["kind"], e["title"], e.get("detail", "")
    sev = {"reboot": "warning", "announce": "warning", "need": "warning", "not_back": "critical", "stopped": "critical",
           "alert": "warning", "failed": "critical", "agent": "warning"}.get(kind, "info")
    if kind in ("waiting",):
        return
    try:
        notify(sev, "healing", title, detail + ("\n\nSystem › Self-healing: postpone, cancel or restart now."
                                                if kind in ("announce", "need") else ""), 0)
    except Exception:
        log.debug("notify", exc_info=True)
    if kind in ("stopped", "not_back"):
        from .services import escalate
        escalate(s, f"{title}.\n\n{detail}", urgent=kind == "not_back")


# ------------------------------------------------------------------ the guard (one router)
def started_at(mt, now=None):
    """When the router last started (its uptime) — power cuts count."""
    from apps.mikrotik.services.routeros import uptime_seconds
    up = uptime_seconds(mt.uptime)
    if up is None or not mt.last_seen:
        return None
    return mt.last_seen.timestamp() - up


def earliest(mt, rh):
    start = started_at(mt)
    return (start + rh.gap_hours * 3600) if start else 0


def holds(mt, rh, ctx, now, kind=""):
    """Why this router's restart must wait right now ([] = it may go)."""
    out = []
    box = ctx.get("box") or {}
    for h in box.get("holds") or []:
        if "call" in h and kind == "owner":
            continue
        if h not in out and "router" not in h:
            out.append(h)
    bp = box.get("pending") or {}
    if bp.get("at") and bp["at"] - now < 15 * 60:
        out.append("the box restarts first")
    if (box.get("uptime") or 10 ** 6) < 180:
        out.append("the box has just started")
    for other in ctx.get("rebooting", []):
        if other != mt.pk:
            out.append("another router is restarting")
            break
    try:
        if mt.config_jobs.filter(state__in=("queued", "running", "watching")).exists():
            out.append("a configuration change on the router is going on")
    except Exception:
        pass
    plan = ctx.get("plan") or {}
    if plan and str(mt.pk) in plan.get("routers", []) and plan.get("order") == "box_first" and not plan.get("box_done"):
        out.append("the box restarts first")
    if plan and plan.get("order") == "box_first" and plan.get("box_done") and not ctx.get("box_well", True):
        out.append("waiting for the box's logins (RADIUS) to answer again")
    return list(dict.fromkeys(out))


def quiet(mt, s, now=None):
    from .services import is_quiet
    return (mt.hotspot_users or 0) <= s.quiet_customers or is_quiet(s, None)


def announce(s, mt, rh, kind, minutes, why, by="", lvl=""):
    now = _now()
    rh.state["pending"] = {"at": now + minutes * 60, "kind": kind, "why": why, "by": by, "level": lvl,
                           "keys": [r["key"] for r in (rh.state.get("need") or {}).get("reasons", [])],
                           "announced": now, "id": f"rp{int(now)}"}
    title = {"auto": f"{mt.name} restarts itself", "schedule": f"Planned restart of {mt.name}",
             "approved": f"Restart of {mt.name} approved", "owner": f"{mt.name} restarts",
             "sequence": f"{mt.name} restarts next"}.get(kind, f"{mt.name} restarts")
    note(s, mt, "announce", f"{title} at {_hm(now + minutes * 60)}" if minutes else f"{title} now", why)


def reboot(s, mt, rh, p, ctx):
    """Restart the router: over its API, or over SSH when the API hangs."""
    from apps.mikrotik.services import routeros
    now = _now()
    via, err = "API", ""
    try:
        if (rh.state.get("need") or {}).get("reasons") and any(r["key"] == "api_hung" for r in rh.state["need"]["reasons"]):
            raise routeros.RouterError("its API hangs")
        routeros.reboot(mt)
    except routeros.RouterError as e:
        err = str(e)
        try:
            routeros.reboot_ssh(mt)
            via = "SSH"
        except routeros.RouterError as e2:
            rh.state["pending"] = None
            rh.state["failed"] = {"at": now, "why": f"{err}; SSH: {e2}"}
            note(s, mt, "failed", f"Could not restart {mt.name}", f"Over its API: {err}. Over SSH: {e2}. "
                 "Restart it by hand (or give the box's user the right to: System › Users › Groups › reboot).")
            return False
    rh.state["pending"] = None
    rh.state["rebooting"] = {"at": now, "kind": p.get("kind"), "why": p.get("why", ""), "via": via,
                             "keys": p.get("keys", []), "users": mt.hotspot_users or 0}
    ctx.setdefault("rebooting", []).append(mt.pk)
    by = p.get("kind") if p.get("kind") in ("auto", "schedule", "sequence") else "owner"
    note(s, mt, "reboot", f"Restarting {mt.name}" + (f": {p['why']}" if p.get("why") else ""),
         f"Over its {via}. Customers on it lose the connection for a minute or two; paid customers are let back in "
         "by themselves.", by=by, keys=p.get("keys", []), via=via)
    return True


def back_check(s, mt, rh, now):
    r = rh.state.get("rebooting")
    if not r:
        return
    start = started_at(mt, now)
    if mt.status == "online" and start is not None and start > r["at"] - 30 and mt.last_seen.timestamp() > r["at"]:
        down = max(0, start - r["at"]) + 30                   # off from the command to the start, plus its boot
        rh.state["rebooting"] = None
        rh.state["last"] = {"at": r["at"], "down": round(down), "kind": r.get("kind"), "why": r.get("why", ""),
                            "via": r.get("via"), "back": now}
        if mt.mode == "hotspot" and mt.connected and r.get("users"):
            rh.state["verify_radius"] = now + 10 * 60
        note(s, mt, "back", f"{mt.name} is back after the restart", f"Down for about {_dur(down)}.", down=round(down))
    elif now - r["at"] > BACK_WITHIN and not r.get("told"):
        r["told"] = now
        note(s, mt, "not_back", f"{mt.name} is not back {_dur(now - r['at'])} after its restart",
             "Check its power and cable. The box keeps looking for it (also at a new address).")


def verify_after(s, mt, rh, now):
    """After a restart: customers log in again (the router asks the box's RADIUS)."""
    until = rh.state.get("verify_radius")
    if not until:
        return
    last = mt.last_radius.timestamp() if mt.last_radius else 0
    back = (rh.state.get("last") or {}).get("back", 0)
    if last and last > back:
        rh.state["verify_radius"] = None
        note(s, mt, "healed", f"Logins on {mt.name} work again", "The router asks the box's RADIUS again.")
    elif now > until:
        rh.state["verify_radius"] = None
        if (mt.hotspot_users or 0) > 0:
            note(s, mt, "alert", f"{mt.name} is back but has not asked the box for a login yet",
                 "Check its hotspot's RADIUS settings (MikroTik page › Connect again).")


def tick_router(s, mt, rh, ctx, now):
    st = rh.state
    back_check(s, mt, rh, now)
    verify_after(s, mt, rh, now)
    rs = doctor(mt, rh, ctx, now)
    lv = level(rs)
    need = st.get("need")
    alerts = {r["key"] for r in rs if r["level"] == "alert"}
    told = set(st.get("alerts") or [])
    for r in rs:
        if r["level"] == "alert" and r["key"] not in told:
            note(s, mt, "alert", f"{mt.name}: {r['title']}", r["detail"], key=r["key"])
    st["alerts"] = sorted(alerts)
    st["alert_info"] = [{k: r[k] for k in ("key", "title", "detail")} for r in rs if r["level"] == "alert"]
    if lv:
        if not need:
            need = st["need"] = {"since": now, "level": lv, "reasons": [r for r in rs if r["level"] != "alert"],
                                 "id": f"rn{int(now)}"}
            note(s, mt, "need", f"{mt.name} needs a restart" + (" now" if lv == "now" else " soon"),
                 "; ".join(r["title"] for r in need["reasons"]), level=lv)
        else:
            need.update(level=lv, reasons=[r for r in rs if r["level"] != "alert"])
    elif need:
        st["need"] = need = None
        if (st.get("pending") or {}).get("kind") in ("auto", "approved"):
            st["pending"] = None
            note(s, mt, "cancelled", f"{mt.name} does not need a restart any more", "The trouble went away by itself.")
    if not st.get("rebooting"):
        schedules(s, mt, rh, now)
        approved_quiet(s, mt, rh, now)
        decide(s, mt, rh, ctx, now)


def decide(s, mt, rh, ctx, now):
    st = rh.state
    p, need = st.get("pending"), st.get("need")
    if p:
        if now < p["at"]:
            return
        hold = holds(mt, rh, ctx, now, p.get("kind"))
        if hold:
            box = ctx.get("box") or {}
            always = any(h in ("an update is installing", "a change waits to be confirmed (safe Apply)",
                               "the box restarts first", "the box has just started", "another router is restarting",
                               "a configuration change on the router is going on")
                         or h.startswith("waiting for the box") for h in hold)
            waited = now - p["at"]
            if not p.get("held"):
                p["held"] = now
                note(s, mt, "waiting", f"The restart of {mt.name} waits: " + ", ".join(hold))
            if always or waited < HOLD_LIMIT.get(p.get("level") or "soon", HOLD_LIMIT["soon"]) or box.get("error"):
                return
            if p.get("level") != "now" and p.get("kind") not in ("owner", "sequence"):
                st["pending"] = None
                note(s, mt, "skipped", f"Restart of {mt.name} skipped: " + ", ".join(hold) + f" for {_dur(waited)}")
                return
        reboot(s, mt, rh, p, ctx)
        return
    if not need or rh.mode == "off" or st.get("cancel_until", 0) > now or st.get("approve_quiet"):
        return
    if rh.mode == "ask":
        return                                            # the owner approves (action "approve")
    if now < earliest(mt, rh):
        return
    same = [e for e in (s.router_log or []) if e.get("kind") == "reboot" and e.get("router") == mt.name
            and e.get("by") in ("auto", "sequence") and now - e["at"] < 86400
            and set(e.get("keys", [])) & {r["key"] for r in need["reasons"]}]
    if len(same) >= LOOP_DAY:
        if not need.get("loop_told"):
            need["loop_told"] = now
            note(s, mt, "stopped", f"Restarting {mt.name} did not fix it — the box stops trying",
                 f"It restarted {len(same)} times today for this; it needs a person to look. "
                 + "; ".join(r["title"] for r in need["reasons"]))
        return
    plan = ctx.get("plan") or {}
    if plan and str(mt.pk) in plan.get("routers", []):
        if plan.get("order") == "box_first" and not plan.get("box_done"):
            return                                        # the box goes first; then this follows at once
        if plan.get("order") == "box_first" and plan.get("box_done"):
            if holds(mt, rh, ctx, now):
                return
            announce(s, mt, rh, "sequence", SEQ_COUNTDOWN, "Right after the box's restart — one break, not two: "
                     + "; ".join(r["title"] for r in need["reasons"]), lvl=need["level"])
            return
    waited = now - need["since"]
    if need["level"] == "soon" and not quiet(mt, s, now) and waited < s.max_wait_hours * 3600:
        return
    if holds(mt, rh, ctx, now) and need["level"] == "soon":
        return
    announce(s, mt, rh, "auto", s.countdown_minutes or DEFAULT_COUNTDOWN,
             "; ".join(r["title"] for r in need["reasons"]), lvl=need["level"])


def schedules(s, mt, rh, now):
    if not rh.schedules or rh.state.get("pending"):
        return
    lt = time.localtime(now)
    today, hm = time.strftime("%Y-%m-%d", lt), lt.tm_hour * 60 + lt.tm_min
    done = rh.state.setdefault("sched_done", {})
    for i, sc in enumerate(rh.schedules):
        try:
            h, m = map(int, sc["at"].split(":"))
        except (KeyError, ValueError):
            continue
        key = f"{i}:{sc['at']}:{today}"
        if lt.tm_wday not in sc.get("days", []) or not 0 <= hm - (h * 60 + m) <= 10 or done.get(key):
            continue
        done[key] = now
        for k in [k for k in done if not k.endswith(today)]:
            done.pop(k, None)
        start = started_at(mt, now)
        if start and now - start < rh.gap_hours * 3600:
            note(s, mt, "skipped", f"Planned restart of {mt.name} at {sc['at']} skipped",
                 f"It started only {_dur(now - start)} ago.")
            return
        announce(s, mt, rh, "schedule", min(s.countdown_minutes or DEFAULT_COUNTDOWN, 2), f"Planned restart ({sc['at']})")
        return


def approved_quiet(s, mt, rh, now):
    a = rh.state.get("approve_quiet")
    need = rh.state.get("need")
    if not a or rh.state.get("pending"):
        return
    if not need:
        rh.state["approve_quiet"] = None
        return
    if quiet(mt, s, now) or now - a > s.max_wait_hours * 3600:
        rh.state["approve_quiet"] = None
        announce(s, mt, rh, "approved", s.countdown_minutes or DEFAULT_COUNTDOWN,
                 "; ".join(r["title"] for r in need["reasons"]), lvl=need["level"])


# ------------------------------------------------------------------ the box and its routers together
def box_well(box):
    """The box is up for 2 minutes and its login service (RADIUS) is not down."""
    if (box.get("uptime") or 0) < 120 or box.get("error"):
        return False
    u = (box.get("units") or {}).get("ehs-radius") or {}
    return not (u.get("down_since") or u.get("gave_up"))


def plan_tick(s, box, needs, now):
    """Both need a restart: one plan, the more urgent first (same urgency: the owner's order)."""
    plan = dict(s.plan or {})
    bneed = box.get("need")
    if plan:
        since = plan.get("since", now)
        last = (box.get("last_restart") or {}).get("at") or 0
        if not plan.get("box_done") and (last >= since - 60 or (box.get("uptime") or 10 ** 9) < now - since):
            plan["box_done"] = now
        if not plan.get("box_done") and not bneed and plan.get("by") == "auto" and not box.get("pending"):
            plan["box_done"] = now                                  # the box got well by itself
            plan["box_skipped"] = True
        done = set(plan.get("routers_done", []))
        for pk in plan.get("routers", []):
            rh = RouterHeal.objects.filter(router_id=pk).first()
            last_r = ((rh.state.get("last") or {}).get("at") or 0) if rh else 0
            gone = rh is None or (plan.get("by") == "auto" and not (rh.state.get("need") or rh.state.get("pending")
                                                                    or rh.state.get("rebooting")))
            if last_r >= since - 60 or gone:
                done.add(pk)
        plan["routers_done"] = sorted(done)
        routers_done = done >= set(plan.get("routers", []))
        if plan.get("order") == "router_first" and routers_done and not plan.get("box_done") \
                and not plan.get("box_asked") and box_well_enough(box):
            if bneed or plan.get("by") == "owner":
                plan["box_asked"] = now                              # the router is back: the box at once
                _box_restart(s, plan, box)
            if plan.get("by") == "auto" and (not bneed or (box.get("policy") or {}).get("mode") != "auto"
                                             or (box.get("earliest") or 0) > now):
                plan["box_done"] = now                               # the box's part: by its own rules / the owner
                plan["box_skipped"] = True
        finished = plan.get("box_done") and routers_done
        if finished or now - since > PLAN_TOO_OLD:
            from apps.mikrotik.models import MikroTik
            names = ", ".join(MikroTik.objects.filter(pk__in=plan.get("routers", [])).values_list("name", flat=True))
            note(s, None, "done" if finished else "skipped",
                 f"Box and {names}: {'restarted in sequence' if finished else 'the restart in sequence was given up'}",
                 "" if finished else "It waited too long (the box or the router could not restart).")
            plan = {}
    elif bneed and needs and (box.get("policy") or {}).get("mode") == "auto":
        blv = bneed.get("level")
        rlv = "now" if any(n.get("level") == "now" for n in needs.values()) else "soon"
        order = s.sequence
        if blv == "now" and rlv == "soon":
            order = "box_first"
        elif rlv == "now" and blv == "soon":
            order = "router_first"
        plan = {"id": f"plan{int(now)}", "since": now, "by": "auto", "order": order,
                "routers": sorted(str(pk) for pk in needs), "routers_done": [], "box_done": None}
        from apps.mikrotik.models import MikroTik
        names = ", ".join(MikroTik.objects.filter(pk__in=list(needs)).values_list("name", flat=True))
        first, second = ("the box", names) if order == "box_first" else (names, "the box")
        why = "it is more urgent" if blv != rlv else "your choice for when both need it"
        note(s, None, "plan", f"The box and {names} both need a restart: {first} first, then {second}",
             f"One break instead of two: {second} follows as soon as {first} is back ({why}).")
    if plan != (s.plan or {}):
        s.plan = plan
        HealSettings.objects.filter(pk=s.pk).update(plan=plan)
    return plan


def box_well_enough(box):
    return not box.get("error") and not box.get("pending")


def _box_restart(s, plan, box):
    """The router went first and is back: the box follows at once (if its own rules allow)."""
    from . import services as S
    try:
        if plan.get("by") == "owner":
            S.action("restart_at", minutes=SEQ_COUNTDOWN, by=f"the restart in sequence ({plan.get('who', 'the owner')})")
        elif (box.get("policy") or {}).get("mode") == "auto" and (box.get("earliest") or 0) <= _now():
            S.action("restart_at", minutes=SEQ_COUNTDOWN, by="self-healing, right after the router")
    except Exception as e:
        log.warning("restart in sequence: the box: %s", e)


def holds_for_box(plan):
    """Sent to the agent: the box's own restart waits while a router goes first."""
    if not plan or plan.get("order") != "router_first":
        return []
    if set(plan.get("routers_done", [])) >= set(plan.get("routers", [])):
        return []
    return ["the router restarts first"]


def tick(box, now=None):
    """Every minute (apps/healing/services.py tick), with the agent's status of the box."""
    now = now or _now()
    s = HealSettings.get()
    rts = routers()
    ctx = {"box": box or {}, "pings": {}, "rebooting": [], "no_ping": bool((box or {}).get("error"))}
    ctx["radius_ok"] = not (((box or {}).get("units") or {}).get("ehs-radius") or {}).get("down_since")
    hs = {}
    for mt in rts:
        rh = heal_for(mt)
        hs[mt.pk] = rh
        if rh.state.get("rebooting"):
            ctx["rebooting"].append(mt.pk)
    def needs_now():
        return {mt.pk: hs[mt.pk].state["need"] for mt in rts if hs[mt.pk].state.get("need")
                and hs[mt.pk].mode != "off" and hs[mt.pk].state["need"].get("level") in ("now", "soon")}
    plan = plan_tick(s, box or {}, needs_now(), now) if s.plan else {}   # the box came back? before routers decide
    ctx["plan"], ctx["box_well"] = plan, box_well(box or {})
    for mt in rts:
        rh = hs[mt.pk]
        try:
            refresh_permission(mt, rh, now)
            tick_router(s, mt, rh, ctx, now)
        except Exception as e:
            log.exception("self-healing: router %s", mt.name)
            rh.state["error"] = str(e)[:200]
        rh.save(update_fields=["state", "updated"])
    needs = needs_now()
    plan = plan_tick(s, box or {}, needs, now)
    return {"routers": len(rts), "needs": len(needs), "plan": plan.get("order", "") if plan else ""}


def refresh_permission(mt, rh, now):
    """Every 6 hours: may the box restart it (its user's group has the "reboot" right)?"""
    if mt.status != "online" or now - (rh.state.get("can_at") or 0) < CAN_EVERY:
        return
    rh.state["can_at"] = now
    try:
        from apps.mikrotik.services import routeros
        rh.state["can_restart"] = routeros.can_reboot(mt)
    except Exception:
        rh.state["can_restart"] = None


# ------------------------------------------------------------------ the owner
def action(mt, name, minutes=None, user=None):
    s = HealSettings.get()
    rh = heal_for(mt)
    st, now = rh.state, _now()
    by = (user.get_full_name() or user.username) if user is not None and user.is_authenticated else "the owner"
    p = st.get("pending")
    if name == "now":
        ok = reboot(s, mt, rh, {"kind": "owner", "why": f"asked by {by}"}, {"rebooting": []})
        rh.save(update_fields=["state", "updated"])
        if not ok:
            raise ValueError(st.get("failed", {}).get("why") or "the router could not be restarted")
        return
    if name == "in":
        announce(s, mt, rh, "owner", max(1, int(minutes or 5)), f"asked by {by}", by=by)
    elif name == "postpone" and p:
        p["at"] = max(p["at"], now) + int(minutes or 60) * 60
        p.pop("held", None)
        note(s, mt, "postponed", f"Restart of {mt.name} postponed by {_dur(int(minutes or 60) * 60)}", f"by {by}")
    elif name == "cancel":
        st["pending"] = None
        st["cancel_until"] = now + 6 * 3600
        st["approve_quiet"] = None
        note(s, mt, "cancelled", f"Restart of {mt.name} cancelled", f"by {by}. No automatic restart of it for 6 hours.")
    elif name == "resume":
        st["cancel_until"] = 0
        note(s, mt, "resumed", f"Automatic restarts of {mt.name} allowed again", f"by {by}")
    elif name == "approve":
        need = st.get("need")
        announce(s, mt, rh, "approved", s.countdown_minutes or DEFAULT_COUNTDOWN,
                 "; ".join(r["title"] for r in (need or {}).get("reasons", [])) or f"asked by {by}", by=by,
                 lvl=(need or {}).get("level", ""))
    elif name == "approve_quiet":
        st["approve_quiet"] = now
        note(s, mt, "approved", f"Restart of {mt.name} approved for the next quiet moment", f"by {by}")
    else:
        raise ValueError("unknown action")
    rh.save(update_fields=["state", "updated"])


def sequence(order, router_list, minutes=None, user=None):
    """The owner restarts the box and routers in sequence: "box_first" or "router_first"."""
    from . import services as S
    s = HealSettings.get()
    now = _now()
    if order not in ("box_first", "router_first") or not router_list:
        raise ValueError("choose the order and at least one router")
    if s.plan:
        raise ValueError("a restart in sequence is going on already — cancel it first")
    by = (user.get_full_name() or user.username) if user is not None and user.is_authenticated else "the owner"
    minutes = max(1, int(minutes or 1))
    plan = {"id": f"plan{int(now)}", "since": now, "by": "owner", "who": by, "order": order,
            "routers": sorted(str(mt.pk) for mt in router_list), "routers_done": [], "box_done": None}
    names = ", ".join(mt.name for mt in router_list)
    s.plan = plan
    HealSettings.objects.filter(pk=s.pk).update(plan=plan)
    if order == "box_first":
        for mt in router_list:                         # each follows once the box is back and answers logins
            rh = heal_for(mt)
            rh.state["pending"] = {"at": now + 60, "kind": "sequence", "why": f"in sequence, asked by {by}", "by": by,
                                   "level": "now", "keys": [], "announced": now, "id": f"rp{int(now)}"}
            rh.save(update_fields=["state", "updated"])
        note(s, None, "plan", f"Restart in sequence: the box, then {names}", f"asked by {by}")
        S.action("restart_at", minutes=minutes, user=user)
    else:
        for mt in router_list:
            rh = heal_for(mt)
            announce(s, mt, rh, "owner", minutes, f"first, then the box — asked by {by}", by=by)
            rh.save(update_fields=["state", "updated"])
        note(s, None, "plan", f"Restart in sequence: {names}, then the box", f"asked by {by}")
    return plan


def cancel_plan(user=None):
    s = HealSettings.get()
    if not s.plan:
        return
    by = (user.get_full_name() or user.username) if user is not None and user.is_authenticated else "the owner"
    for pk in s.plan.get("routers", []):
        rh = RouterHeal.objects.filter(router_id=pk).first()
        if rh and (rh.state.get("pending") or {}).get("kind") in ("sequence", "owner"):
            rh.state["pending"] = None
            rh.save(update_fields=["state", "updated"])
    HealSettings.objects.filter(pk=s.pk).update(plan={})
    s.plan = {}
    note(s, None, "cancelled", "Restart in sequence cancelled", f"by {by}")


# ------------------------------------------------------------------ for the page
def spark(mt, key, minutes=180, width=120, height=26):
    """A tiny line of the last hours (inline SVG points)."""
    rows = samples(mt, key, minutes)
    if len(rows) < 2:
        return ""
    t0, t1 = rows[0][0], rows[-1][0] or 1
    span = max(1, t1 - t0)
    pts = [f"{(t - t0) / span * width:.1f},{height - min(100, max(0, v)) / 100 * height:.1f}" for t, v in rows[::max(1, len(rows) // 90)]]
    return " ".join(pts)


def overview(box=None):
    """Every router, with what self-healing sees and does — and the verdict: who is unwell."""
    now = _now()
    s = HealSettings.get()
    out = []
    for mt in routers():
        rh = heal_for(mt)
        st = rh.state
        start = started_at(mt, now)
        p = st.get("pending")
        out.append({
            "mt": mt, "rh": rh, "need": st.get("need"), "pending": p, "pending_at": p and p.get("at"),
            "rebooting": st.get("rebooting"), "last": st.get("last"), "alerts": [a for a in st.get("alerts") or []],
            "alert_info": st.get("alert_info") or [],
            "can": st.get("can_restart"), "started": start, "up": (now - start) if start else None,
            "earliest": earliest(mt, rh), "cancel_until": st.get("cancel_until", 0) if st.get("cancel_until", 0) > now else 0,
            "approve_quiet": st.get("approve_quiet"),
            "spark_cpu": spark(mt, "cpu"), "spark_mem": spark(mt, "mem"),
        })
    return {"routers": out, "plan": s.plan or {}, "verdict": verdict(box or {}, out, s)}


def verdict(box, rows, s):
    """In one sentence: who is unwell, and what happens."""
    bneed = (box or {}).get("need")
    sick = [r for r in rows if r["need"]]
    alerts = [r for r in rows if r["alerts"]]
    plan = s.plan or {}
    if plan:
        names = ", ".join(r["mt"].name for r in rows if str(r["mt"].pk) in plan.get("routers", []))
        first = "the box" if plan.get("order") == "box_first" else names
        second = names if plan.get("order") == "box_first" else "the box"
        return {"tone": "warn", "who": "both", "text": f"Both need a restart: {first} first, then {second} — one break "
                                                       "instead of two."}
    if bneed and sick:
        return {"tone": "warn", "who": "both", "text": "The box and " + ", ".join(r["mt"].name for r in sick)
                + " need a restart."}
    if sick:
        return {"tone": "warn", "who": "router", "text": ", ".join(r["mt"].name for r in sick)
                + " need" + ("s" if len(sick) == 1 else "") + " a restart — the box itself is fine."}
    if bneed:
        return {"tone": "warn", "who": "box", "text": "The box needs a restart — the routers are fine."
                if rows else "The box needs a restart."}
    if alerts:
        return {"tone": "info", "who": "link", "text": "Something a restart won't fix: " + "; ".join(
            f"{r['mt'].name}" for r in alerts) + " — see below."}
    return {"tone": "ok", "who": "none", "text": "The box and " + (f"its {len(rows)} router{'s' if len(rows) != 1 else ''}"
                                                                    if rows else "its services") + " are well."}


def timeline(limit=40):
    s = HealSettings.get()
    return list(reversed(s.router_log or []))[:limit]
