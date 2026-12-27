"""One box runs the others: what a box tells about how it is doing, what another box of the team may ask it to do, and
the one-time ticket that opens its pages without a password. A box obeys only when its own administrator allowed it
(Boxes together › Settings: "the boxes of the team may manage this one"), and only members — never partners."""
import logging
import re
import secrets
import time

from django.contrib.auth import get_user_model
from django.core.cache import cache

from apps.core.models import audit, role_of

from . import wire
from .models import TeamSettings

log = logging.getLogger("ehs.team")
SERVICES = {"nginx": "Web server", "ehs-worker": "Background jobs", "ehs-worker-fast": "Usage, time limits & payments",
            "dnsmasq": "DHCP & DNS", "ehs-radius": "MikroTik logins (RADIUS)", "docker": "Docker", "postgresql": "Database", "redis-server": "Job queue"}
RESTART = ("nginx", "ehs-worker", "ehs-worker-fast", "dnsmasq", "ehs-radius")
TICKET = 60


# ------------------------------------------------------------------ how this box is doing (travels in the heartbeat)
def load():
    """A few numbers, looked at no more than every 5 seconds."""
    got = cache.get("team:load")
    if got is None:
        import psutil
        got = {"cpu": round(psutil.cpu_percent(interval=None)), "cores": psutil.cpu_count() or 1, "mem": round(psutil.virtual_memory().percent),
               "mem_mb": psutil.virtual_memory().total // 1048576, "disk": round(psutil.disk_usage("/").percent), "up": int(time.time() - psutil.boot_time())}
        cache.set("team:load", got, 5)
    return got


def apps():
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("docker"):
            return []
        from apps.docker.models import WebApp

        from .models import AppCopy
        away = set(AppCopy.objects.exclude(home=TeamSettings.get().node_id).values_list("pk", flat=True))
        return [{"name": a.name, "title": a.title[:60], "icon": a.icon, "status": "copy" if a.pk in away else a.status, "health": a.health}
                for a in WebApp.objects.only("name", "title", "icon", "status", "health")[:60]]
    except Exception:                                        # noqa: BLE001 — never in the way of a heartbeat
        return []


def services():
    """{unit: active | failed | …} of what matters, looked at every 30 seconds."""
    got = cache.get("team:services")
    if got is None:
        try:
            from agent import client
            rows = client.call("docker_services", timeout=10)["services"]
            got = {r["name"]: r["state"] for r in rows if r["name"] in SERVICES and (r.get("since") or r.get("state") == "failed")}
        except Exception:                                    # noqa: BLE001
            got = {}
        cache.set("team:services", got, 30)
    return got


def fields(t):
    from . import copies
    return {"load": load(), "apps": apps(), "services": services(), "control": t.allow_control, "wide": t.wide or {}, **copies.fields()}


KEEP = ("load", "apps", "services", "control", "copies", "pipe")


# ------------------------------------------------------------------ what the whole team shares
def set_wide(t, **kw):
    """Settings of the whole team (its address, who answers RADIUS first): changed on any box, they travel with the
    next heartbeat, and the newest change counts."""
    wide = {**(t.wide or {}), **kw}
    wide["rev"] = max(int(time.time()), int((t.wide or {}).get("rev") or 0) + 1)
    TeamSettings.objects.filter(pk=t.pk).update(wide=wide)
    t.wide = wide


def take_wide(data):
    new = data.get("wide") if isinstance(data.get("wide"), dict) else {}
    t = TeamSettings.get()
    rev = new.get("rev")
    # a clock that is far ahead would win for ever: not from the future
    if t.mode != "solo" and isinstance(rev, int) and int((t.wide or {}).get("rev") or 0) < rev < time.time() + 3600:
        TeamSettings.objects.filter(pk=t.pk).update(wide={k: str(new.get(k) or "")[:40] for k in ("vip", "radius")} | {"rev": rev})


def carry(t):
    """The team's address: on the main, and only there."""
    vip = (t.wide or {}).get("vip") or ""
    on = bool(vip and t.mode != "solo" and t.acting)
    if not vip and not cache.get("team:vip-had"):
        return
    try:
        from agent import client
        r = client.call("team_vip", address=vip, on=on, timeout=15)
        cache.set("team:vip-had", 1, None) if vip else cache.delete("team:vip-had")
        cache.delete("team:vip-error")
        if r.get("changed") and on:
            from .engine import event
            event("takeover", f"{t.label} answers at the team's address {vip} now.")
    except Exception as e:                                   # noqa: BLE001
        cache.set("team:vip-error", str(e)[:200], 60)


# ------------------------------------------------------------------ asked by another box
class No(Exception):
    pass


def obey(peer, data):
    """A member asks this box to do something. → {"ok", "say"}"""
    t = TeamSettings.get()
    what, by = str(data.get("what") or ""), str(data.get("by") or "")[:60]
    try:
        if peer.kind != "member":
            raise No("Only boxes of the team can manage it.")
        if not t.allow_control:
            raise No(f"{t.label} does not let other boxes manage it: switch it on there, under Boxes together › Settings.")
        say = {"ticket": _ticket, "app": _app, "service": _service, "power": _power}.get(what, _unknown)(peer, data, by)
        if what != "ticket":
            from .engine import event
            event("control", f"{by or 'An administrator'} on {peer.name}: {say}", peer)
        return {"ok": True, **(say if isinstance(say, dict) else {"say": say})}
    except No as e:
        return {"ok": False, "say": str(e)}
    except Exception as e:                                   # noqa: BLE001 — the other box shows why
        log.warning("asked by %s: %s: %s", peer.name, what, e)
        return {"ok": False, "say": str(e)[:300] or type(e).__name__}


def _unknown(peer, data, by):
    raise No("This box does not know that yet: update it.")


def _app(peer, data, by):
    from apps.docker.models import WebApp
    from apps.docker.services import webapps
    app = WebApp.objects.filter(name=str(data.get("name") or "")).first()
    act = data.get("action")
    if app is None or act not in ("start", "stop", "restart"):
        raise No("There is no such web app.")
    webapps.action(app, act)
    return f"{app.title}: {act}"


def _service(peer, data, by):
    name = data.get("name")
    if name not in RESTART:
        raise No("That service can't be restarted from here.")
    from agent import client
    r = client.call("service", name=name, action="restart", timeout=90)
    if r.get("rc"):
        raise No(f"{SERVICES[name]} did not start again: {str(r.get('output'))[-160:]}")
    cache.delete("team:services")
    return f"{SERVICES[name]} restarted"


def _power(peer, data, by):
    from agent import client
    client.call("power", action="reboot")
    return "restarting the box"


# ------------------------------------------------------------------ its pages, without a password
def _ticket(peer, data, by):
    if not re.fullmatch(r"[\w.@+-]{1,150}", str(data.get("user") or "")) or data.get("role") not in ("admin", "superadmin"):
        raise No("Only an administrator can open another box.")
    tok = secrets.token_urlsafe(32)
    cache.set(f"team:ticket:{tok}", {"user": data["user"], "role": data["role"], "peer": str(peer.pk), "name": peer.name}, TICKET)
    return {"path": f"/team/enter/?t={tok}", "say": ""}


def enter(request, tok):
    """The browser arrives with its ticket: signed in as the person of the same name here, or as a guest administrator
    this box makes for them (without a password: it only works through the team). → the user or None"""
    key = f"team:ticket:{tok}"
    d = cache.get(key) if tok else None
    if not d or not cache.delete(key):                       # once: of two at the same moment only one deletes it
        return None
    from apps.team.models import Peer
    if not TeamSettings.get().allow_control or not Peer.objects.filter(pk=d["peer"], kind="member", enabled=True).exists():
        return None
    U = get_user_model()
    u = U.objects.filter(username=d["user"], is_active=True).first()
    if u is None or role_of(u) not in ("admin", "superadmin") or role_of(u) == "superadmin" and d["role"] != "superadmin":
        name = f"{d['user'][:120]}@{re.sub(r'[^A-Za-z0-9-]+', '-', d['name'])[:28]}"
        u, new = U.objects.get_or_create(username=name)
        if new:
            u.set_unusable_password()
        u.is_active, u.is_superuser, u.is_staff = True, d["role"] == "superadmin", d["role"] == "superadmin"
        u.save()
        from apps.core.models import UserProfile
        UserProfile.objects.update_or_create(user=u, defaults={"role": d["role"]})
        u = U.objects.get(pk=u.pk)
    from django.contrib.auth import login
    login(request, u, backend="django.contrib.auth.backends.ModelBackend")
    audit(request, "team.enter", via=d["name"], person=d["user"])
    return u


def ask(peer, what, **kw):
    """→ its answer; raises WireError with what it said when it refused."""
    r = wire.call(peer, "control", {"what": what, **kw}, timeout=(4, 330))
    if not r.get("ok"):
        raise wire.WireError(r.get("say") or "It refused.")
    return r


def open_url(peer, user):
    r = ask(peer, "ticket", user=user.get_username(), role=role_of(user), by=user.get_username())
    return wire.base(peer.url) + r["path"]
