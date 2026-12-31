"""System › Resources: one box, many jobs — who goes first when they all want the processor.

Six lanes: the hotspot (login, accounting, names, database), the AI, the owner's web apps, virtual machines, builds, and
everything that can wait. Each gets a *share*, not a limit (agent/resources.py): shares only count while something has to wait,
so on a quiet box the AI writes with every core, and when customers come the hotspot goes first by itself.

In *smart* mode the box looks every minute and picks the shares that fit the moment (``mood``). It also
* puts web apps to sleep that nobody opened for the hours their owner set — the first visitor wakes them;
* keeps one leaking app from taking all the memory (a cap of about half of it, where the owner set none);
* puts an AI model nobody uses away when memory runs short.
Everything it does is on the page, with the reason."""
import hashlib
import json
import logging
import time

from django.core.cache import cache

log = logging.getLogger("ehs.resources")
LANES = [
    ("hotspot", "Hotspot & this website", "bi-wifi", "Logins, vouchers, usage, names, the database",
     ["ehs-web.service", "ehs-worker-fast.service", "ehs-radius.service", "nginx.service", "redis-server.service",
      "dnsmasq.service", "ehs-secd.service", "ehs-agent.service", "asterisk.service", "postgresql"]),
    ("ai", "AI", "bi-stars", "Answers, missions, the search index", ["ehs-ollama.service", "ehs-ai-worker.service"]),
    ("apps", "Web apps", "bi-window-stack", "Your apps and their public address", ["ehs-share.service"]),
    ("vms", "Virtual machines", "bi-pc-display", "The computers inside the box", ["system-ehsvm.slice"]),
    ("builds", "Builds", "bi-hammer", "Pipelines and new versions", ["docker.service"]),
    ("rest", "What can wait", "bi-hourglass-split", "Reports, backups, cache, camera recordings",
     ["ehs-worker.service", "ehs-beat.service", "ehs-cdn.service", "ehs-proxy.service", "ehs-nvr.service", "ehs-suricata.service",
      "ehs-printd.service"]),
]
SHARES = {                    # hotspot, ai, apps, vms, builds, rest
    "calm": (500, 250, 250, 250, 80, 80),
    "customers": (1000, 60, 200, 100, 20, 50),
    "ai": (500, 500, 150, 100, 40, 40),
    "apps": (500, 80, 500, 200, 60, 60),
}
MOODS = {"calm": "Quiet: everyone gets what they ask for", "customers": "Customers first", "ai": "The AI goes first after the hotspot",
         "apps": "Web apps go first after the hotspot"}
STATE, EVENTS, CPU = "res:state", "res:events", "res:cpu"
BUSY_PSI = 25                 # work waited for the processor during this % of the last minute


def settings():
    from .models import ResourceSettings
    return ResourceSettings.get()


def say(text):
    """One line for the page: what was done and why."""
    rows = cache.get(EVENTS) or []
    rows.append({"at": time.time(), "text": text[:200]})
    cache.set(EVENTS, rows[-40:], 14 * 86400)


def events():
    return list(reversed(cache.get(EVENTS) or []))


# ─────────────────────────────── what goes on now ───────────────────────────────
def facts(agent_state=None):
    import psutil
    vm = psutil.virtual_memory()
    f = {"cores": psutil.cpu_count() or 1, "mem_total_mb": vm.total // 1048576, "mem_free_pct": round(100 * vm.available / vm.total, 1),
         "sessions": 0, "ai_busy": False, "builds": 0, "psi": ((agent_state or {}).get("pressure") or {}).get("cpu", {}).get("minute", 0)}
    try:
        from apps.hotspot.models import Session
        f["sessions"] = Session.objects.filter(status="active").count()
    except Exception:                                    # noqa: BLE001
        pass
    f["ai_busy"] = ai_busy()
    try:
        from apps.ai.local import threads
        f["ai_threads"] = min(threads(), f["cores"])
    except Exception:                                    # noqa: BLE001
        pass
    return f


def ai_busy():
    try:
        from apps.ai.models import AiJob, Conversation
        return Conversation.objects.filter(busy=True).exists() or AiJob.objects.filter(status="running").exists()
    except Exception:                                    # noqa: BLE001
        return False


def mood(mode, f):
    """(which shares, why) for this moment."""
    if mode in ("customers", "ai", "apps"):
        return mode, "You chose it."
    if f["psi"] >= BUSY_PSI and f["sessions"]:
        return "customers", (f"{f['sessions']} customer{'s' if f['sessions'] != 1 else ''} online and work is waiting for the "
                             f"processor ({f['psi']:.0f}% of the last minute).")
    if f["ai_busy"]:
        return "ai", "The AI is answering and nobody has to wait for it."
    return "calm", "Nothing is waiting."


def room():
    """Is there strength left for something heavy that nobody waits for (the box's own model, a build)? → why not, or \"\""""
    import os

    import psutil
    vm = psutil.virtual_memory()
    if vm.available < 250 * 1048576 or vm.available / vm.total < .05:
        return "The box is short of memory"
    if os.getloadavg()[0] > 2.5 * (os.cpu_count() or 1):
        return "The box is busy"
    st = cache.get(STATE) or {}
    if st.get("mood") == "customers" and time.time() - st.get("at", 0) < 200 and settings().mode == "smart":
        return "Customers go first now"
    return ""


def plan(which, f, containers, guard=True, capped=()):
    """(units, containers) for the agent. ``containers``: names; ``capped``: apps whose owner set a memory limit."""
    share = dict(zip([lane[0] for lane in LANES], SHARES[which]))
    units = {u: {"weight": share[key]} for key, _t, _i, _w, us in LANES for u in us}
    # the engine's fixed ceiling goes: its share decides — except while customers wait. Never less than its threads: held back in
    # the middle of a step they only wait for each other, and nobody gains
    units["ehs-ollama.service"]["quota"] = int(f.get("ai_threads", max(1, f["cores"] / 2)) * 100) if which == "customers" else 0
    cap = max(512, int(f["mem_total_mb"] * 0.45)) if guard else 0
    cts = {}
    for name, app in containers:
        cts[name] = {"weight": share["apps" if app else "builds"], **({"cap_mb": cap} if cap and app and app not in capped else {})}
    return units, cts


def _containers():
    """[(container, its app or "")] that run now."""
    from .modules import is_enabled
    if not is_enabled("docker"):
        return []
    from apps.docker.services import engine, monitor
    st = engine.status()
    if not (st.get("installed") and st.get("running")):
        return []
    return [(c["name"], c.get("app") or "") for c in monitor.containers()
            if c["state"] == "running" and c["name"].startswith("ehs-") and (c.get("app") or c.get("job"))]


# ─────────────────────────────── every minute ───────────────────────────────
def tick():
    s = settings()
    out = {"mode": s.mode}
    try:
        out["naps"] = naps()
    except Exception:                                    # noqa: BLE001 — one part never stops the others
        log.exception("naps")
    if s.relieve:
        out["relief"] = relieve()
    if s.mode == "off":
        cache.delete(STATE)
        return out
    from agent import client as agent
    st = agent.call("res_state", timeout=30) or {}
    f = facts(st)
    which, why = mood(s.mode, f)
    cts = _containers()
    capped = set()
    if cts:
        from apps.docker.models import WebApp
        capped = set(WebApp.objects.exclude(memory_mb=0).values_list("name", flat=True))
    units, containers = plan(which, f, cts, s.guard, capped)
    sig = hashlib.sha1(json.dumps([units, containers], sort_keys=True).encode()).hexdigest()
    prev = cache.get(STATE) or {}
    if prev.get("sig") != sig or time.time() - prev.get("applied", 0) > 600:        # (a service restarted: set again)
        r = agent.call("res_apply", units=units, containers=containers, timeout=120) or {}
        out["errors"] = r.get("errors") or []
        if prev.get("mood") != which:
            say(f"{MOODS[which]} — {why}")
        prev = {"applied": time.time()}
    cache.set(STATE, {"sig": sig, "mood": which, "why": why, "applied": prev["applied"], "facts": f, "at": time.time()}, 3600)
    return {**out, "mood": which}


def naps(now=None):
    """Apps with a sleep time that nobody opened for so long."""
    from .modules import is_enabled
    if not is_enabled("docker"):
        return 0
    from apps.docker.models import WebApp
    from apps.docker.services import webapps
    from apps.docker.services.engine import DockerError, call
    apps = list(WebApp.objects.filter(status="running", sleep_hours__gt=0))
    if not apps:
        return 0
    try:
        hits = call("docker_hits", timeout=20).get("hits") or {}
    except DockerError:
        return 0                                         # not sure who used what: nobody sleeps
    now, n = now or time.time(), 0
    for a in apps:
        last = max(hits.get(a.name, 0), cache.get(f"app:hit:{a.name}") or 0, a.created.timestamp(),
                   max((d.created.timestamp() for d in a.deploys.all()[:1]), default=0), _woke(a.name, now))
        if now - last < a.sleep_hours * 3600:
            continue
        try:
            if webapps.nap(a):
                say(f"{a.title} sleeps: nobody opened it for {a.sleep_hours} h. The next visitor wakes it.")
                n += 1
        except DockerError:
            continue
    return n


def _woke(name, now):
    """The first look at an app counts as a visit (after an update of the box, or when the sleep time was just set)."""
    key = f"app:nap0:{name}"
    t = cache.get(key)
    if t is None:
        cache.set(key, now, 90 * 86400)
        t = now
    return t


def relieve():
    """Memory nearly gone: put away an AI model that nobody uses at this moment."""
    import psutil
    vm = psutil.virtual_memory()
    if vm.available / vm.total > 0.08 or ai_busy():
        return 0
    try:
        from apps.ai import local
        n = local.unload() if local.running() else 0
    except Exception:                                    # noqa: BLE001
        return 0
    if n:
        say(f"Memory was nearly full ({100 - 100 * vm.available / vm.total:.0f}%): the AI model was put away. The next question loads it again.")
    return n


# ─────────────────────────────── the page ───────────────────────────────
def snapshot():
    """Each lane with its share, what it uses now, and the mood of the moment."""
    from agent import client as agent
    try:
        st = agent.call("res_state", timeout=30) or {}
        err = ""
    except Exception as e:                               # noqa: BLE001 — the page says so
        st, err = {}, str(e)[:200]
    units, now = st.get("units") or {}, time.time()
    old = cache.get(CPU) or {}
    cache.set(CPU, {"t": now, "v": {u: v["cpu_ns"] for u, v in units.items()}}, 600)
    f = facts(st)
    cur = cache.get(STATE) or {}
    which = cur.get("mood", "calm")
    share = dict(zip([lane[0] for lane in LANES], SHARES[which]))
    total = sum(share.values())
    by_app = {"apps": [0.0, 0], "builds": [0.0, 0]}
    try:
        names = dict(_containers())
        from apps.docker.services import monitor
        for c in monitor.containers() if names else []:
            if c["name"] in names:
                k = "apps" if names[c["name"]] else "builds"
                by_app[k][0] += c["cpu"] / f["cores"]
                by_app[k][1] += c["mem"]
    except Exception:                                    # noqa: BLE001
        pass
    lanes = []
    for key, title, icon, what, us in LANES:
        cpu, mem = by_app.get(key, [0.0, 0])
        for u, v in units.items():
            if u in us or ("postgresql" in us and u.startswith("postgresql@")):
                mem += v["memory"]
                if old.get("v", {}).get(u) is not None and now > old["t"] + 0.5:
                    cpu += max(0, v["cpu_ns"] - old["v"][u]) / 1e9 / (now - old["t"]) / f["cores"] * 100
        lanes.append({"key": key, "title": title, "icon": icon, "what": what, "share": round(100 * share[key] / total),
                      "cpu": round(min(cpu, 100), 1), "mem": mem})
    return {"lanes": lanes, "mood": which, "mood_text": MOODS[which], "why": cur.get("why", "The first look comes within a minute."),
            "facts": f, "pressure": st.get("pressure") or {}, "error": err}
