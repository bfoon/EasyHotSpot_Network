"""What the pages, the terminal and the schedule do with the TP-Link fleet.

    refresh(tp)          log in (once, checked by guard.py), read model / firmware / Wi-Fi / WAN / clients, log out
    reboot(tp) · wifi(tp, "5g", False) · reach(tp) · forget_reach(tp) · restarted(tp) (the owner unlocked it)
    health()             every 5 minutes: does each one's page still answer? (no login) — alerts when one is gone
    spread()             the firmware each model runs across the fleet, and which routers are behind the newest
    summary()            the numbers at the top of the page
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.utils import timezone

from . import guard, lib, luci
from .luci import Busy, Guarded, Locked, LoginRefused, NotThisKind, TPLinkError
from .scan import base_url

log = logging.getLogger("ehs.tplink")
OFFLINE_ALERT = timedelta(minutes=10)


def unattended():
    """A terminal rule is running the line (nobody is there to press "Try once more")."""
    try:
        from apps.core.ehs_rules import running
        return running() is not None
    except Exception:                                     # noqa: BLE001
        return False


class Session:
    """One login to one router, checked first (guard.py), closed again whatever happens (`with Session(tp) as s:`).

    auto: the schedule, a scan or a terminal rule — it never spends a try a person might need. force: a person asked
    to send a refused password once more."""

    def __init__(self, tp, timeout=8, auto=False, force=False):
        from ...models import TPLinkFleet
        self.tp = tp
        self.user, self.pw = tp.login()
        if not self.pw:
            raise LoginRefused("No password yet: set the fleet's password (Settings) or this router's own.")
        guard.check(tp, self.user, self.pw, auto=auto or unattended(), force=force and not unattended())
        self.use_lib = TPLinkFleet.get().use_library and lib.available()
        base = base_url(tp)
        self.c = lib.LibClient(base, self.user, self.pw, timeout=timeout + 4, kind=tp.login_kind,
                               model=tp.model) if self.use_lib else \
            luci.Client(base, self.user, self.pw, timeout=timeout)

    def __enter__(self):
        try:
            self.c.login()                                # the one login of this session
        except Exception as e:                            # noqa: BLE001 — ours, or the library's own
            e = lib.translate(e)
            guard.failed(self.tp, self.user, self.pw, e)
            raise e
        guard.ok(self.tp)
        if self.use_lib and getattr(self.c, "kind", "") and self.c.kind != self.tp.login_kind:
            self.tp.login_kind = self.c.kind[:40]
        return self

    def __exit__(self, *exc):
        try:
            self.c.logout()
        except Exception:                                 # noqa: BLE001
            pass
        return False

    def inventory(self):
        if self.use_lib:
            return self.c.inventory()
        fw = self.c.firmware()
        st = self.c.status()
        leases = []
        try:
            leases = self.c.leases()
        except TPLinkError:
            pass
        return luci.summarise(fw, st, leases)


def _reword(e, text):
    """The same kind of error, with the router's counters, in more words."""
    out = type(e)(text)
    out.left, out.failures, out.remain, out.tried = e.left, e.failures, e.remain, e.tried
    return out


def _failed(tp, e):
    if isinstance(e, Guarded):
        tp.state = "locked" if guard.locked_until(tp) else ("login" if tp.state in ("online", "new") else tp.state)
        tp.error = str(e)[:300]                           # why it held back; nothing was sent, nothing to note
        tp.save()
        return e
    if isinstance(e, Locked):
        tp.state = "locked"
        until = guard.locked_until(tp)
        if until:
            e = _reword(e, f"{e} No login until about {timezone.localtime(until).strftime('%H:%M')} — or pull its power for "
                       "ten seconds to unlock it now, then press \"It was restarted\".")
    elif isinstance(e, Busy):
        tp.state = "error"
    elif isinstance(e, LoginRefused):
        tp.state = "login"
        if (tp.guard or {}).get("refused"):
            e = _reword(e, f"{e} The box won't send this password again until it is changed.")
    elif isinstance(e, NotThisKind):
        tp.state = "error"
        if "library" not in str(e):
            e = TPLinkError(str(e) + " Switch the library on (Settings) — it knows many more TP-Link models.")
    else:
        tp.state = "offline" if "answer" in str(e) else "error"
    tp.error = str(e)[:300]
    tp.note(f"Login: {tp.error}", "error")
    tp.save()
    return e


def _with(tp, fn, auto=False, force=False):
    """Log in once, fn(session), log out: fn's answer. Records (and raises) TPLinkError when it can't."""
    try:
        with Session(tp, auto=auto, force=force) as s:
            return fn(s)
    except TPLinkError as e:
        raise _failed(tp, e)
    except Exception as e:                                # noqa: BLE001 — the library's own errors
        raise _failed(tp, lib.translate(e, logging_in=False))


def _store(tp, inv):
    tp.model = (inv.get("model") or tp.model)[:80]
    tp.hardware = (inv.get("hardware") or tp.hardware)[:40]
    if inv.get("firmware") and inv["firmware"] != tp.firmware:
        if tp.firmware:
            tp.note(f"Firmware {tp.firmware} → {inv['firmware']}")
        tp.firmware = inv["firmware"][:120]
    info = inv.get("info") or {}
    tp.info = {**{k: v for k, v in (tp.info or {}).items() if k in ("hotspot", "box_sees")}, **info}
    tp.clients = (inv.get("clients") or [])[:300]
    tp.mode = (info.get("mode") or tp.mode or ("router" if info.get("wan_ip") else ""))[:10]
    if tp.family == "unknown" and not lib.available():
        tp.family = "luci"
    now = timezone.now()
    tp.state, tp.error, tp.last_login, tp.last_seen, tp.down_since = "online", "", now, now, None
    tp.save()
    return tp


def _someone_else(tp, inv):
    """The router that let the box in is not this one (its own LAN / WAN MACs are far from this row's)."""
    info = (inv or {}).get("info") or {}
    macs = [m for m in (info.get("lan_mac"), info.get("wan_mac")) if m]
    if macs and not any(guard.near(m, tp.mac) for m in macs):
        return TPLinkError(f"{tp.ip or 'Its address'} answered as another router (MAC {macs[0]}), not this one "
                           f"({tp.mac}): nothing was saved here. Two routers may share that address — give each its "
                           "own.")
    return None


def refresh(tp, auto=False, force=False):
    """Log in, take the inventory, log out. Raises TPLinkError (and records why) when it can't."""
    inv = _with(tp, lambda s: s.inventory(), auto=auto, force=force)
    other = _someone_else(tp, inv)
    if other:
        tp.reach = ""
        raise _failed(tp, other)
    return _store(tp, inv)


def _act(tp, what, fn, force=False):
    _with(tp, lambda s: fn(s.c), force=force)
    tp.note(what)
    tp.save()


def reboot(tp, who="", force=False):
    _act(tp, "Restarted" + (f" by {who}" if who else ""), lambda c: c.reboot(), force=force)
    tp.state = "offline"
    tp.down_since = timezone.now()
    tp.save(update_fields=["state", "down_since", "updated"])


def wifi(tp, band, on, who="", force=False):
    band = band.lower().replace(".", "").replace("ghz", "g").replace(" ", "")
    band = {"24g": "2g", "2": "2g", "5": "5g", "6": "6g", "guest": "guest2g"}.get(band, band)
    label = {"2g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz", "guest2g": "guest 2.4 GHz", "guest5g": "guest 5 GHz"}.get(band)
    if not label:
        raise TPLinkError(f"Wi-Fi {band}? 2g, 5g, 6g, guest2g or guest5g.")

    def do(s):
        s.c.set_wifi(band, on)
        try:                                              # did it take? read it back in the same login
            return s.inventory()
        except TPLinkError:
            return None
    inv = _with(tp, do, force=force)
    tp.note(f"Wi-Fi {label} {'on' if on else 'off'}" + (f" by {who}" if who else ""))
    other = _someone_else(tp, inv)
    if other:
        tp.reach = ""
        raise _failed(tp, other)
    if inv:
        _store(tp, inv)
    else:
        tp.save()
    now = (tp.info or {}).get("wifi", {}).get(band)
    if now is not None and bool(now) != bool(on):
        raise TPLinkError(f"It took the order but its Wi-Fi {label} is still {'on' if now else 'off'} — this model "
                          "may want the library (Settings).")
    return tp


def restarted(tp, who=""):
    """The owner restarted it (a TP-Link's login unlocks and its count starts again): forget the refusals."""
    guard.restarted(tp)
    if tp.state == "locked":
        tp.state = "login"
    tp.error = ""
    tp.note("Restarted by hand" + (f" ({who})" if who else "") + ": the box may try its password once more")
    tp.save()
    return tp


def reach(tp):
    """Open its page from the box: straight, else make the forward on its MikroTik and try through it."""
    from . import relay, scan
    tp = scan.probe_one(tp)
    if tp.reach:
        return tp
    if not tp.router_id:
        return tp
    others = [o for o in guard.sharing(tp) if o.router_id == tp.router_id]
    if others:                                            # its MikroTik can't tell them apart either
        raise TPLinkError(guard.shared_text(tp, others))
    relay.ensure(tp)
    tp.save(update_fields=["relay_port", "updated"])
    tp.note(f"Forward made on {tp.router.name}: port {tp.relay_port}")
    tp.save()
    return scan.probe_one(tp)


def forget_reach(tp):
    from . import relay
    n = relay.remove(tp)
    tp.note(f"Forward on {tp.router.name if tp.router_id else '?'} removed ({n} rules)")
    tp.save()
    return n


def health(now=None):
    """Every 5 minutes: does each managed TP-Link's page still answer? (no login, no load on the router)"""
    from ...models import TPLinkFleet, TPLinkRouter
    import concurrent.futures
    now = now or timezone.now()
    fleet = TPLinkFleet.get()
    gone = []
    tps = list(TPLinkRouter.objects.filter(managed=True).exclude(reach="").select_related("router"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:      # the network part only, all at once
        answers = list(ex.map(lambda t: _answers(base_url(t)), tps))
    for tp, ok in zip(tps, answers):
        if ok:
            if tp.state == "offline":
                tp.note("Back")
                tp.state = "online" if tp.last_login else "login"
            tp.last_seen, tp.down_since = now, None
        else:
            if tp.state != "offline":
                tp.state, tp.down_since = "offline", now
                tp.note("Not answering")
            if fleet.alert_offline and tp.down_since and now - tp.down_since >= OFFLINE_ALERT:
                gone.append(tp)
        tp.save()
    if gone:
        try:
            from apps.monitoring.services import notify
            names = ", ".join(t.label for t in gone[:6]) + (f" and {len(gone) - 6} more" if len(gone) > 6 else "")
            notify("warning", "devices", f"{len(gone)} TP-Link router(s) not answering", f"{names} — Devices › TP-Link "
                   "fleet.", dedupe_minutes=60)
        except Exception:                                 # noqa: BLE001
            pass
    return {"checked": TPLinkRouter.objects.filter(managed=True).exclude(reach="").count(), "gone": len(gone)}


def _answers(base, timeout=3):
    """Does its page answer at all (no login)?"""
    import requests
    for url in (base + "/", base.replace("http://", "https://", 1) + "/"):
        try:
            requests.get(url, timeout=timeout, verify=False, allow_redirects=False)
            return True
        except requests.RequestException:
            continue
    return False


def _ver(text):
    nums = [int(x) for x in re.findall(r"\d+", text or "")[:6]]
    return nums


def spread():
    """[{model, versions: [(firmware, count)], newest, behind: [routers]}] — the fleet's firmware, model by model."""
    from ...models import TPLinkRouter
    by = {}
    for tp in TPLinkRouter.objects.exclude(model="").exclude(firmware=""):
        by.setdefault((tp.model, tp.hardware), []).append(tp)
    out = []
    for (model, hw), tps in sorted(by.items(), key=lambda x: (-len(x[1]), x[0])):
        counts = {}
        for t in tps:
            counts[t.firmware] = counts.get(t.firmware, 0) + 1
        newest = max(counts, key=_ver)
        out.append({"model": model, "hardware": hw, "count": len(tps),
                    "versions": sorted(counts.items(), key=lambda x: _ver(x[0]), reverse=True), "newest": newest,
                    "behind": [t for t in tps if t.firmware != newest]})
    return out


def summary():
    from ...models import TPLinkRouter
    qs = TPLinkRouter.objects.all()
    rows = list(qs.values("state", "reach", "managed", "info"))
    return {"total": len(rows), "online": sum(1 for r in rows if r["state"] == "online"),
            "offline": sum(1 for r in rows if r["state"] == "offline"),
            "closed": sum(1 for r in rows if not r["reach"]),
            "login": sum(1 for r in rows if r["state"] in ("login", "locked")),
            "clients": sum(int((r["info"] or {}).get("clients") or 0) for r in rows),
            "behind": sum(len(m["behind"]) for m in spread())}


def tick(now=None):
    """Every 5 minutes: health; every hour (if on): a scan; and one inventory refresh at a time, oldest first."""
    from ...models import TPLinkFleet, TPLinkRouter
    from . import scan
    now = now or timezone.now()
    fleet = TPLinkFleet.get()
    out = {"health": health(now)}
    if fleet.auto_scan and (fleet.last_scan is None or now - fleet.last_scan >= timedelta(hours=1)):
        out["scan"] = scan.scan(inventory=False)
    if fleet.get_password():
        from django.db.models import Q                   # never a login guard.py holds back (the router would lock)
        stale = (TPLinkRouter.objects.filter(managed=True).exclude(reach="")
                 .filter(Q(state="online", last_login__lt=now - timedelta(minutes=30))
                         | Q(state__in=("login", "locked")))
                 .order_by("last_login"))
        done = 0
        for tp in stale:
            if done >= 3:
                break
            user, pw = tp.login()
            try:
                if not pw:
                    continue
                guard.check(tp, user, pw, auto=True, now=now)
            except Guarded:
                continue
            done += 1
            try:
                refresh(tp, auto=True)
            except TPLinkError:
                pass
    return out
