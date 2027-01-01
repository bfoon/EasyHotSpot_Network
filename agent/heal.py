"""
Self-healing (System › Self-healing): put back a service that stopped, and restart the box when it really needs it —
never more often than its owner allows.

It runs in the root agent's health thread (agent/health.py), once a minute, so it keeps working when the web app or
the background jobs are the thing that is stuck. The app only tells it the owner's choices and a few facts it alone
knows (how many customers are online, calls going on), and shows what it did.

1. Services first. A service that should run (enabled in systemd: the box's own, and the ones its modules need — the
   call server of EHS Talk, RADIUS, CCTV…) and has stopped is started again: after it was seen down twice a minute
   apart, then after 1 and 5 minutes. Three tries that fail and it gives up for 30 minutes and says why (the last
   lines of its log). A restarted service is almost always enough; the box is not restarted for that.

2. The box only when it is really in trouble, from what the health watch measures every 10 s:
       now   memory nearly gone (< 3 % free for 5 min) or Linux swapping all the time (memory "full" pressure > 30 %
             for 5 min), or a service customers need that will not start again
       soon  little memory (< 7 % free for 15 min), heavy swapping (> 10 % for 15 min), the disk stuck (I/O "full"
             > 50 % for 10 min), the processor flat out (> 90 % for 20 min), the processor locked up, a network card
             that hung 3 times in 30 min, memory running out twice in 30 min, another service that will not start,
             or the box's background jobs silent for 15 min
   A "now" restart goes after a short countdown; a "soon" one waits for a quiet moment (few customers online, or the
   box's quietest hour) — at most `max_wait_h` hours.

3. The rules it never breaks:
   * not within `gap_h` hours of the box's last start (5 by default) — the owner can choose longer;
   * not while an update installs or an Apply waits to be confirmed; not during a call unless it must;
   * never twice in a day for the same trouble: then it stops, says so, and (if the owner allows) asks TapTap support;
   * the owner decides: "fix it by itself", "ask me first", "only restart services" or "off"; any restart can be
     postponed or cancelled during its countdown, and the owner can restart the box at any time.

4. Planned restarts: on the days and at the time the owner chose — skipped when the box restarted within `gap_h`
   hours anyway.

Every decision is in state["heal"]["log"] (System › Self-healing shows it). Customers who paid are let back in after
a restart by themselves (the box restores their sessions).
"""
import json
import os
import re
import time
from pathlib import Path

LOG_KEEP = 150
TRIES = 3                          # starts of one service before it gives up for a while
GIVE_UP = 1800                     # seconds it then waits before one more try
BACKOFF = (0, 60, 300)             # wait before the 1st, 2nd, 3rd try
CALL_WAIT = 30 * 60                # a restart waits this long for calls to end (then: "now" goes, the rest skip)
NOW_CALL_WAIT = 10 * 60
APP_SILENT = 15 * 60               # the app did not check in this long → its jobs are stuck
LOOP_DAY = 2                       # automatic restarts for the same trouble in 24 h before it stops trying
STUCK = 120                        # "activating" this long is not starting, it is stuck (dnsmasq sat there for hours)
HEALTHY = 120                      # running this long: dnsmasq's configuration is remembered as the last good one
DNS_GUARD = "/opt/easyhotspot/packaging/dnsmasq-guard.sh"
DNS_STATUS = Path(os.environ.get("EHS_DNS_STATE", "/var/lib/easyhotspot/dns")) / "status.json"
UPD_STATUS = Path(os.environ.get("EHS_UPDATES", "/var/lib/easyhotspot-updates")) / "status.json"

# services the box itself needs, and what customers notice when one is down
# dnsmasq that will not start is a configuration problem (dnsmasq-guard.sh, `ehs dns`): it is restarted, the box is not
NO_REBOOT = {"dnsmasq"}
CRITICAL = {"dnsmasq", "nginx", "ehs-web", "ehs-worker-fast", "ehs-beat", "ehs-worker", "redis-server"}
HEALABLE = CRITICAL | {"asterisk", "ehs-radius", "ehs-team", "ehs-nvr", "ehs-iot", "ehs-fleet", "ehs-proxy", "ehs-line", "ehs-scribe", "mosquitto",
                       "ehs-rosapi", "ehs-printd", "ehs-secd", "ehs-honeypot", "ehs-ai-worker", "ehs-suricata", "cups"}
NAMES = {"dnsmasq": "DHCP & DNS (dnsmasq)", "nginx": "Web server (nginx)", "ehs-web": "Admin pages & login page",
         "ehs-worker-fast": "Usage, time limits & payments", "ehs-beat": "Background job clock",
         "ehs-worker": "Background jobs", "redis-server": "Job queue (Redis)", "asterisk": "Call server (EHS Talk)",
         "ehs-radius": "MikroTik logins (RADIUS)", "ehs-team": "Boxes together", "ehs-nvr": "CCTV recorder",
         "ehs-iot": "Sense (IoT)", "ehs-fleet": "Vehicle fleet", "ehs-proxy": "Proxy & cache", "ehs-line": "EHS Chat's open line", "ehs-scribe": "Meeting Notes (speech to text)", "mosquitto": "Sensor messages (MQTT)",
         "ehs-rosapi": "TapTap API", "ehs-printd": "Print server", "ehs-secd": "Shield",
         "ehs-honeypot": "Honeypot", "ehs-ai-worker": "AI assistant", "ehs-suricata": "IDS / IPS", "cups": "Printing"}
MODES = ("auto", "ask", "services", "off")
DEFAULT = {"mode": "auto", "gap_h": 5, "countdown_min": 5, "max_wait_h": 6, "schedules": [], "units": [],
           "quiet": None, "customers": None, "calls": 0, "app_ok": True, "at": 0, "hold": []}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def name(unit):
    return NAMES.get(unit, unit)


def _dur(s):
    s = int(max(0, s))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    return f"{s / 3600:.1f} h".replace(".0 h", " h")


# ------------------------------------------------------------------ the owner's choices
def clean_policy(p, old=None):
    """What the app sent, checked. Unknown keys are dropped; bad values keep the old (or default) ones."""
    out = dict(DEFAULT, **(old or {}))
    p = p if isinstance(p, dict) else {}
    if p.get("mode") in MODES:
        out["mode"] = p["mode"]
    for key, lo, hi in (("gap_h", 2, 72), ("countdown_min", 1, 30), ("max_wait_h", 0, 24)):
        try:
            out[key] = max(lo, min(hi, int(p[key])))
        except (KeyError, TypeError, ValueError):
            pass
    scheds = []
    for s in (p.get("schedules") if isinstance(p.get("schedules"), list) else out["schedules"])[:8]:
        if not isinstance(s, dict) or not TIME_RE.match(str(s.get("at", ""))):
            continue
        days = sorted({int(d) for d in (s.get("days") or []) if str(d).isdigit() and 0 <= int(d) <= 6})
        if days:
            scheds.append({"days": days, "at": s["at"]})
    out["schedules"] = scheds
    if isinstance(p.get("units"), list):
        out["units"] = sorted({str(u) for u in p["units"] if str(u) in HEALABLE})
    for key in ("quiet", "app_ok"):
        if key in p:
            out[key] = None if p[key] is None else bool(p[key])
    for key in ("customers", "calls"):
        if key in p:
            try:
                out[key] = None if p[key] is None else max(0, int(p[key]))
            except (TypeError, ValueError):
                pass
    if isinstance(p.get("hold"), list):            # the app holds the box's restart (a router restarts first)
        out["hold"] = [str(h)[:120] for h in p["hold"][:4] if str(h).strip()]
    elif p:
        out["hold"] = []
    out["at"] = time.time() if p else out.get("at", 0)
    return out


# ------------------------------------------------------------------ what the measurements say
def sustained(history, key, test, minutes, now):
    """Did `test` hold for (nearly) every sample of the last `minutes`? Needs enough samples to say so."""
    xs = [s[key] for s in history if s.get("t", 0) >= now - minutes * 60 and s.get(key) is not None]
    if len(xs) < max(3, int(minutes * 6 * 0.6)):          # a sample every 10 s; allow gaps
        return False
    return sum(1 for x in xs if test(x)) >= 0.9 * len(xs)


def _last(history, key):
    for s in reversed(history):
        if s.get(key) is not None:
            return s[key]
    return None


def reasons(history, events, units, policy, now, app_silent=0):
    """[{key, level, title}] — why the box would need a restart right now (empty: it does not)."""
    out = []
    mem = _last(history, "mem_avail_pct")
    full = _last(history, "memory_full60")
    if sustained(history, "mem_avail_pct", lambda v: v < 3, 5, now):
        out.append({"key": "memory", "level": "now", "title": f"Memory nearly gone: {mem:.0f} % free for 5 minutes"})
    elif sustained(history, "mem_avail_pct", lambda v: v < 7, 15, now):
        out.append({"key": "memory", "level": "soon", "title": f"Little memory left: {mem:.0f} % free for 15 minutes"})
    if sustained(history, "memory_full60", lambda v: v > 30, 5, now):
        out.append({"key": "swap", "level": "now",
                    "title": f"Linux spends its time swapping ({full:.0f} % of the time stalled) — the box crawls"})
    elif sustained(history, "memory_full60", lambda v: v > 10, 15, now):
        out.append({"key": "swap", "level": "soon", "title": f"Heavy swapping for 15 minutes ({full:.0f} % stalled)"})
    if sustained(history, "io_full60", lambda v: v > 50, 10, now):
        out.append({"key": "disk", "level": "soon", "title": "Everything has waited for the disk for 10 minutes"})
    if sustained(history, "cpu_some60", lambda v: v > 90, 20, now):
        out.append({"key": "cpu", "level": "soon", "title": "The processor has been flat out for 20 minutes"})
    recent = [e for e in events or [] if e.get("at", 0) >= now - 1800]
    count = lambda kind: sum(e.get("count") or 1 for e in recent if e.get("kind") == kind)     # noqa: E731
    if count("lockup"):
        out.append({"key": "lockup", "level": "soon", "title": "The processor locked up (the kernel reported it)"})
    if count("nic") >= 3:
        out.append({"key": "nic", "level": "soon", "title": f"A network card hung {count('nic')} times in 30 minutes"})
    if count("oom") >= 2:
        out.append({"key": "oom", "level": "soon", "title": f"Memory ran out {count('oom')} times in 30 minutes"})
    for unit, u in sorted((units or {}).items()):
        if unit in NO_REBOOT:
            continue                                  # its configuration is the trouble: restarting the box won't help
        if u.get("gave_up") and u.get("down_since"):
            out.append({"key": f"svc:{unit}", "level": "now" if unit in CRITICAL else "soon",
                        "title": f"{name(unit)} will not start again (tried {TRIES} times)"})
    if app_silent >= APP_SILENT:
        out.append({"key": "app", "level": "soon",
                    "title": f"The box's background jobs have not answered for {_dur(app_silent)}"})
    elif policy.get("app_ok") is False:
        out.append({"key": "jobs", "level": "soon", "title": "Usage, time limits and payments stopped running"})
    return out


def level(rs):
    return "now" if any(r["level"] == "now" for r in rs) else "soon" if rs else ""


# ------------------------------------------------------------------ the guard
class Guard:
    """One per agent. `tick()` once a minute from the health thread; the commands below for the app."""

    def __init__(self, agent):
        self.agent = agent
        self.started = time.time()

    # -- state helpers
    @property
    def st(self):
        return self.agent.state.setdefault("heal", {})

    @property
    def policy(self):
        return clean_policy({}, self.st.get("policy"))

    def save(self):
        try:
            self.agent._save()
        except Exception:
            pass

    def log(self, kind, title, detail="", **extra):
        e = {"id": f"{int(time.time() * 1000):x}{len(self.st.get('log', [])) % 1000:03d}", "at": time.time(),
             "kind": kind, "title": title, "detail": detail, **extra}
        self.st.setdefault("log", []).append(e)
        del self.st["log"][:-LOG_KEEP]
        return e

    def run(self, cmd, timeout=20):
        return self.agent.runner.run(cmd, timeout=timeout)

    # -- facts
    def uptime(self):
        try:
            from agent.health import boottime
            return boottime()
        except Exception:
            return time.time() - self.started

    def boot_id(self):
        try:
            from agent.health import boot_id
            return boot_id()
        except Exception:
            return ""

    def updating(self):
        try:
            return json.loads(UPD_STATUS.read_text()).get("state") in ("running", "rebooting")
        except (OSError, ValueError):
            return False

    # -- 1. services
    def heal_units(self, now):
        if self.updating():                           # an update stops and starts services itself
            return
        if self.uptime() < 180:                       # the box is still starting its services
            return
        pol = self.policy
        units = sorted(CRITICAL | set(pol["units"]))
        rc, out, _ = self.run("systemctl show -p Id -p ActiveState -p UnitFileState -p LoadState "
                              + " ".join(f"{u}.service" for u in units) + " 2>/dev/null", timeout=15)
        seen = {}
        for block in (out or "").strip().split("\n\n"):
            props = dict(x.split("=", 1) for x in block.splitlines() if "=" in x)
            unit = props.get("Id", "").removesuffix(".service")
            if unit in HEALABLE:
                seen[unit] = props
        mem = self.st.setdefault("units", {})
        for unit, props in seen.items():
            u = mem.setdefault(unit, {})
            active = props.get("ActiveState")
            u["state"], u["file"] = active, props.get("UnitFileState", "")
            # "activating" for minutes is stuck, not starting: a dnsmasq waiting for a PID file, a restart loop
            stuck = False
            if active == "activating":
                u.setdefault("activating_since", now)
                stuck = now - u["activating_since"] >= STUCK
            else:
                u.pop("activating_since", None)
            if active == "active":
                u.setdefault("active_since", now)
            else:
                u.pop("active_since", None)
            if unit == "dnsmasq":
                self._dns_note(u, now)
            if stuck and not u.get("down_since"):
                u["down_since"] = u["activating_since"]
                self.log("heal", f"{name(unit)} is stuck starting",
                         f"It has said “activating” for {_dur(now - u['activating_since'])}: the box frees it and starts it again.",
                         unit=unit)
            # A queued restart is not a recovery. Preserve the retry budget through start loops.
            if active in ("activating", "reloading", "deactivating") and not stuck:
                continue
            if active == "active":
                if u.get("down_since"):
                    if u.get("tries"):
                        u["healed"] = u.get("healed", 0) + 1
                        self.log("healed", f"{name(unit)} runs again",
                                 f"It had stopped {_dur(now - u['down_since'])} ago; the box started it again.",
                                 unit=unit)
                    for k in ("down_since", "tries", "gave_up", "reported"):
                        u.pop(k, None)
                continue
            if props.get("LoadState") != "loaded" or props.get("UnitFileState") not in (
                    "enabled", "enabled-runtime", "static", "generated", "indirect", "alias"):
                for k in ("down_since", "tries", "gave_up"):
                    u.pop(k, None)                    # switched off on purpose (a module that is off): leave it
                continue
            if not u.get("down_since"):
                u["down_since"] = now                 # seen down once: look again in a minute (no race with Apply)
                continue
            if pol["mode"] == "off":
                continue
            if u.get("gave_up") and now - u["gave_up"] < GIVE_UP:
                continue
            tries = [t for t in u.get("tries", []) if now - t < GIVE_UP + 600]
            if len(tries) >= TRIES:
                if not u.get("gave_up") or now - u["gave_up"] >= GIVE_UP:
                    _, why, _ = self.run(f"journalctl -u {unit}.service -n 80 -o cat --no-pager 2>/dev/null | "
                                         "grep -iE 'error|fail|denied|no such|refus|unable|cannot' | tail -n 3",
                                         timeout=10)
                    first = not u.get("gave_up")
                    u["gave_up"], u["tries"] = now, tries[-1:]   # one more try after the pause
                    if first:
                        self.log("gave_up", f"{name(unit)} will not start", (why or "").strip()[-400:] or
                                 "It stops again right after starting. Its log is under Box health.", unit=unit)
                continue
            if tries and now - tries[-1] < BACKOFF[min(len(tries), len(BACKOFF) - 1)]:
                continue
            if unit == "dnsmasq":                     # its trouble is its configuration: the guard climbs a step first
                self.run(f"/bin/bash {DNS_GUARD} --repair", timeout=120)
            verb = "restart" if stuck else "start"     # a stuck start must be cancelled, not waited for
            result, _, error = self.run(
                f"systemctl reset-failed {unit}.service; systemctl {verb} --no-block {unit}.service", timeout=20)
            if result:
                self.log("heal", f"{name(unit)} start request failed", (error or "")[-400:], unit=unit)
            tries.append(now)
            u["tries"] = tries
            if not result and len(tries) == 1:
                self.log("heal", f"{name(unit)} had stopped — starting it again", unit=unit)

    def _dns_note(self, u, now):
        """dnsmasq: its guard's word for the page (which step it is on, what it left out); a good run is remembered."""
        if u.get("state") == "active" and now - u.get("active_since", now) >= HEALTHY and not u.get("good_at"):
            self.run(f"/bin/bash {DNS_GUARD} --healthy", timeout=30)
            u["good_at"] = now
        if u.get("state") != "active":
            u.pop("good_at", None)
        try:
            st = json.loads(DNS_STATUS.read_text())
            u["note"] = str(st.get("note") or "")[:200]
            u["step"] = int(st.get("step") or 1)
        except (OSError, ValueError, TypeError):
            u.pop("note", None)

    def restart_service(self, unit):
        if unit not in HEALABLE:
            raise ValueError("not a service the box looks after")
        if unit == "dnsmasq":
            self.run(f"/bin/bash {DNS_GUARD} --repair", timeout=120)
        self.run(f"systemctl reset-failed {unit}.service; systemctl restart --no-block {unit}.service", timeout=20)
        self.st.setdefault("units", {}).setdefault(unit, {}).pop("gave_up", None)
        self.log("heal", f"{name(unit)} restarted by hand", unit=unit)
        self.save()

    # -- 2. the box
    def holds(self, now, pol, kind=""):
        """Why a restart must wait right now ([] = it may go)."""
        out = []
        if self.updating():
            out.append("an update is installing")
        if getattr(self.agent, "pending_confirm", None):
            out.append("a change waits to be confirmed (safe Apply)")
        if (pol.get("calls") or 0) > 0 and kind != "owner":
            out.append(f"{pol['calls']} call{'s' if pol['calls'] != 1 else ''} going on")
        if kind != "owner" and pol.get("hold") and time.time() - (pol.get("at") or 0) < 300:
            out += pol["hold"]                  # e.g. "the router restarts first" (apps/healing/routers.py)
        return out

    def earliest(self, pol):
        """When an automatic restart is allowed again (the gap after the box's last start)."""
        return time.time() - self.uptime() + pol["gap_h"] * 3600

    def tick(self, now=None, history=None, events=None):
        now = now or time.time()
        st, pol = self.st, self.policy
        self._back_from_restart(now)
        try:
            self.heal_units(now)
        except Exception as e:                        # healing must never stop the guard
            self.log("error", "Could not check the services", str(e)[:200])
        app_silent = (now - pol["at"]) if pol["at"] and not self.updating() and self.uptime() > 1200 else 0
        rs = reasons(history or [], events or [], st.get("units"), pol, now, app_silent)
        rs += self.protections_waiting(now)
        lv = level(rs)
        need = st.get("need")
        if lv:
            if not need:
                need = st["need"] = {"since": now, "level": lv, "reasons": rs, "id": f"n{int(now)}"}
                self.log("need", "The box needs a restart" + (" now" if lv == "now" else " soon"),
                         "; ".join(r["title"] for r in rs), level=lv)
            else:
                need.update(level=lv, reasons=rs)
        elif need:
            st["need"] = need = None
            if (st.get("pending") or {}).get("kind") in ("auto", "approved"):
                st["pending"] = None
                self.log("cancelled", "No restart needed any more", "The trouble went away by itself.")
        self._schedules(now, pol)
        self.approved_quiet(now, pol)
        self._decide(now, pol, need)
        self.save()
        return self.status(now)

    def protections_waiting(self, now):
        """Freeze protections the box switched on by itself (agent/health.py, keep) take effect after a restart:
        one at a quiet moment — never sooner than the owner's rules allow."""
        rf = (self.agent.state.get("power") or {}).get("restart_for")
        if not rf:
            return []
        try:
            cmdline = Path("/proc/cmdline").read_text()
        except OSError:
            cmdline = ""
        words = {"cstate": "max_cstate=1", "aspm": "pcie_aspm=off"}
        if all(words.get(k, k) in cmdline for k in rf.get("keys") or []):
            self.agent.state["power"]["restart_for"] = None
            self.log("healed", "Freeze protections are in effect", ", ".join(rf.get("keys") or []))
            return []
        return [{"key": "protect", "level": "soon",
                 "title": "Freeze protections switched on — they take effect after a restart"}]

    def _decide(self, now, pol, need):
        st = self.st
        p = st.get("pending")
        if p:
            if now < p["at"]:
                return
            hold = self.holds(now, pol, p.get("kind"))
            if hold:
                waited = now - p["at"]
                limit = NOW_CALL_WAIT if p.get("level") == "now" else CALL_WAIT
                if self.updating() or getattr(self.agent, "pending_confirm", None):
                    return                            # always wait for these
                if waited < limit:
                    if not p.get("held"):
                        p["held"] = now
                        self.log("waiting", "The restart waits: " + ", ".join(hold))
                    return
                if p.get("level") != "now" and p.get("kind") not in ("owner",):
                    st["pending"] = None
                    self.log("skipped", "Restart skipped: " + ", ".join(hold) + f" for {_dur(waited)}")
                    return
            self.reboot(p, now)
            return
        if not need or pol["mode"] in ("services", "off"):
            return
        if st.get("cancel_until", 0) > now:
            return
        if pol["mode"] == "ask":
            return                                    # the app asks the owner; approve() makes it pending
        if now < self.earliest(pol):
            return
        same = [e for e in st.get("log", []) if e["kind"] == "reboot" and e.get("by") == "auto"
                and now - e["at"] < 86400 and set(e.get("keys", [])) & {r["key"] for r in need["reasons"]}]
        if len(same) >= LOOP_DAY:
            if not need.get("loop_told"):
                need["loop_told"] = now
                self.log("stopped", "Restarting did not fix it — the box stops trying",
                         f"It restarted {len(same)} times today for this; it needs a person to look. "
                         + "; ".join(r["title"] for r in need["reasons"]), keys=[r["key"] for r in need["reasons"]])
            return
        waited = now - need["since"]
        if need["level"] == "soon" and not pol.get("quiet") and waited < pol["max_wait_h"] * 3600:
            return
        if self.holds(now, pol) and need["level"] == "soon":
            return
        self.announce("auto", need, now, pol)

    def announce(self, kind, need, now, pol, minutes=None, by=""):
        minutes = pol["countdown_min"] if minutes is None else minutes
        why = "; ".join(r["title"] for r in (need or {}).get("reasons", [])) if need else ""
        self.st["pending"] = {"at": now + minutes * 60, "kind": kind, "why": why, "by": by,
                              "level": (need or {}).get("level", ""), "keys": [r["key"] for r in (need or {}).get("reasons", [])],
                              "announced": now, "id": f"p{int(now)}"}
        title = {"auto": "The box restarts itself", "schedule": "Planned restart", "approved": "Restart approved",
                 "owner": "Restart by hand"}.get(kind, "Restart")
        self.log("announce", f"{title} in {minutes} min" if minutes else f"{title} now", why, pending=kind)

    def _schedules(self, now, pol):
        if not pol["schedules"] or self.st.get("pending"):
            return
        lt = time.localtime(now)
        today, hm = time.strftime("%Y-%m-%d", lt), (lt.tm_hour, lt.tm_min)
        done = self.st.setdefault("sched_done", {})
        for i, s in enumerate(pol["schedules"]):
            key = f"{i}:{s['at']}:{today}"
            h, m = map(int, s["at"].split(":"))
            late = (hm[0] * 60 + hm[1]) - (h * 60 + m)
            if lt.tm_wday not in s["days"] or not 0 <= late <= 10 or done.get(key):
                continue
            done[key] = now
            for k in [k for k in done if not k.endswith(today)]:
                done.pop(k, None)
            up = self.uptime()
            if up < pol["gap_h"] * 3600:
                self.log("skipped", f"Planned restart at {s['at']} skipped",
                         f"The box started only {_dur(up)} ago.")
                return
            self.announce("schedule", None, now, pol, minutes=min(pol["countdown_min"], 2))
            self.st["pending"]["why"] = f"Planned restart ({s['at']})"
            return

    def reboot(self, p, now):
        st = self.st
        st["pending"] = None
        st["rebooting"] = {"at": now, "kind": p.get("kind"), "why": p.get("why", ""), "boot": self.boot_id(),
                           "keys": p.get("keys", [])}
        self.log("reboot", "Restarting the box" + (f": {p['why']}" if p.get("why") else ""),
                 "Paid customers are let back in by themselves when it is up again.",
                 by=p.get("kind") if p.get("kind") in ("auto", "schedule") else "owner", keys=p.get("keys", []))
        if getattr(self.agent, "health", None) is not None:
            try:
                self.agent.health.add("restart", "warning", "The box restarted itself" if p.get("kind") == "auto"
                                      else "Planned restart" if p.get("kind") == "schedule" else "Restarted by hand",
                                      p.get("why") or "")
            except Exception:
                pass
        self.save()
        try:
            self.agent.flush()
        except Exception:
            pass
        self.run("systemd-run --on-active=5 systemctl reboot", timeout=15)

    def _back_from_restart(self, now):
        r = self.st.get("rebooting")
        if not r or r.get("boot") == self.boot_id():
            return
        down = max(0, (now - self.uptime()) - r["at"])
        self.st["rebooting"] = None
        self.st["last_restart"] = {"at": r["at"], "why": r.get("why", ""), "kind": r.get("kind"), "down": round(down)}
        self.log("back", "Back after the restart", f"The box was down for about {_dur(down)}."
                 + (f" Reason: {r['why']}" if r.get("why") else ""), kind_of=r.get("kind"))

    # -- the owner
    def action(self, action, minutes=None, by=""):
        now, st, pol = time.time(), self.st, self.policy
        p, need = st.get("pending"), st.get("need")
        if action == "restart_now":
            self.reboot({"kind": "owner", "why": f"asked by {by}" if by else "asked by the owner", "keys": []}, now)
        elif action == "restart_at":                    # in N minutes (owner)
            self.announce("owner", None, now, pol, minutes=max(1, int(minutes or 1)), by=by)
        elif action == "postpone" and p:
            p["at"] = max(p["at"], now) + int(minutes or 60) * 60
            self.log("postponed", f"Restart postponed by {_dur(int(minutes or 60) * 60)}", f"by {by}" if by else "")
        elif action == "cancel":
            if p:
                st["pending"] = None
            st["cancel_until"] = now + 6 * 3600
            self.log("cancelled", "Restart cancelled", (f"by {by}. " if by else "")
                     + "No automatic restart for 6 hours.")
        elif action == "resume":
            st["cancel_until"] = 0
            self.log("resumed", "Automatic restarts allowed again", f"by {by}" if by else "")
        elif action in ("approve", "approve_quiet"):
            if not need and action == "approve":
                raise ValueError("the box does not need a restart now")
            if action == "approve":
                self.announce("approved", need, now, pol, by=by)
            else:                                       # at the next quiet moment (or within max_wait_h)
                st["approve_quiet"] = now
                self.log("approved", "Restart approved for the next quiet moment", f"by {by}" if by else "")
        else:
            raise ValueError("unknown action")
        self.save()
        return self.status(now)

    def approved_quiet(self, now, pol):
        """Ask mode, approved for the quiet moment: announce once it is quiet (or the wait is over)."""
        a = self.st.get("approve_quiet")
        need = self.st.get("need")
        if not a or self.st.get("pending"):
            return
        if not need:
            self.st["approve_quiet"] = None
            return
        if pol.get("quiet") or now - a > pol["max_wait_h"] * 3600:
            self.st["approve_quiet"] = None
            self.announce("approved", need, now, pol)

    def status(self, now=None):
        now = now or time.time()
        pol, st = self.policy, self.st
        units = {u: {"name": name(u), "critical": u in CRITICAL,
                     **{k: v for k, v in d.items() if k in ("down_since", "gave_up", "healed", "state", "file", "note", "step",
                                                                    "activating_since")},
                     "tries": len(d.get("tries", []))} for u, d in st.get("units", {}).items()}
        return {"policy": pol, "need": st.get("need"), "pending": st.get("pending"), "units": units,
                "log": st.get("log", [])[-60:], "uptime": round(self.uptime()), "earliest": self.earliest(pol),
                "holds": self.holds(now, pol), "cancel_until": st.get("cancel_until", 0),
                "approve_quiet": st.get("approve_quiet"), "last_restart": st.get("last_restart"),
                "now": now, "names": NAMES}


# ------------------------------------------------------------------ agent commands
def _guard(self):
    g = getattr(self, "_heal_guard", None)
    if g is None:
        g = self._heal_guard = Guard(self)
    return g


def cmd_heal_status(self):
    return _guard(self).status()


def cmd_heal_policy(self, policy):
    """The owner's choices and the app's facts (every minute)."""
    g = _guard(self)
    g.st["policy"] = clean_policy(policy, g.st.get("policy"))
    g.approved_quiet(time.time(), g.policy)
    g.save()
    return g.status()


def cmd_heal_action(self, action, minutes=None, by=""):
    return _guard(self).action(str(action), minutes=minutes, by=str(by)[:60])


def cmd_heal_service(self, name):
    _guard(self).restart_service(str(name))
    return {"restarted": name}


def tick(agent, history=None, events=None, now=None):
    """From the health thread, once a minute."""
    return _guard(agent).tick(now=now, history=history, events=events)


COMMANDS = {"cmd_heal_status": cmd_heal_status, "cmd_heal_policy": cmd_heal_policy,
            "cmd_heal_action": cmd_heal_action, "cmd_heal_service": cmd_heal_service}
LOCK_FREE = {"heal_status"}
OWN = {"heal_policy": "heal", "heal_action": "heal", "heal_service": "heal"}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
