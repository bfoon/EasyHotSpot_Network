"""What the pages, the terminal and the schedule do with the TP-Link fleet.

    refresh(tp)          log in, read model / firmware / Wi-Fi / WAN / clients, log out
    reboot(tp) · wifi(tp, "5g", False) · reach(tp) · forget_reach(tp)
    health()             every 5 minutes: does each one's page still answer? (no login) — alerts when one is gone
    spread()             the firmware each model runs across the fleet, and which routers are behind the newest
    summary()            the numbers at the top of the page
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.utils import timezone

from . import lib, luci
from .luci import Locked, LoginRefused, NotThisKind, TPLinkError
from .scan import base_url

log = logging.getLogger("ehs.tplink")
OFFLINE_ALERT = timedelta(minutes=10)


class Session:
    """One login to one router, closed again whatever happens (`with Session(tp) as s:`)."""

    def __init__(self, tp, timeout=8):
        from ...models import TPLinkFleet
        self.tp = tp
        user, pw = tp.login()
        if not pw:
            raise LoginRefused("No password yet: set the fleet's password (Settings) or this router's own.")
        self.use_lib = TPLinkFleet.get().use_library and lib.available()
        base = base_url(tp)
        self.c = lib.LibClient(base, user, pw, timeout=timeout + 4) if self.use_lib else \
            luci.Client(base, user, pw, timeout=timeout)

    def __enter__(self):
        self.c.login()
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


def _failed(tp, e):
    if isinstance(e, Locked):
        tp.state = "locked"
    elif isinstance(e, LoginRefused):
        tp.state = "login"
    elif isinstance(e, NotThisKind):
        tp.state = "error"
        e = TPLinkError(str(e) + " Switch the library on (Settings) — it knows many more TP-Link models.")
    else:
        tp.state = "offline" if "answer" in str(e) else "error"
    tp.error = str(e)[:300]
    tp.note(f"Login: {tp.error}", "error")
    tp.save()
    return e


def refresh(tp):
    """Log in, take the inventory, log out. Raises TPLinkError (and records why) when it can't."""
    try:
        with Session(tp) as s:
            inv = s.inventory()
    except TPLinkError as e:
        raise _failed(tp, e)
    except Exception as e:                                # noqa: BLE001 — the library's own errors
        raise _failed(tp, TPLinkError(str(e)[:200]))
    tp.model = (inv.get("model") or tp.model)[:80]
    tp.hardware = (inv.get("hardware") or tp.hardware)[:40]
    if inv.get("firmware") and inv["firmware"] != tp.firmware:
        if tp.firmware:
            tp.note(f"Firmware {tp.firmware} → {inv['firmware']}")
        tp.firmware = inv["firmware"][:120]
    info = inv.get("info") or {}
    tp.info = {**{k: v for k, v in (tp.info or {}).items() if k in ("hotspot",)}, **info}
    tp.clients = (inv.get("clients") or [])[:300]
    tp.mode = (info.get("mode") or tp.mode or ("router" if info.get("wan_ip") else ""))[:10]
    if tp.family == "unknown" and not lib.available():
        tp.family = "luci"
    now = timezone.now()
    tp.state, tp.error, tp.last_login, tp.last_seen, tp.down_since = "online", "", now, now, None
    tp.save()
    return tp


def _act(tp, what, fn):
    try:
        with Session(tp) as s:
            fn(s.c)
    except TPLinkError as e:
        raise _failed(tp, e)
    except Exception as e:                                # noqa: BLE001
        raise _failed(tp, TPLinkError(str(e)[:200]))
    tp.note(what)
    tp.save()


def reboot(tp, who=""):
    _act(tp, "Restarted" + (f" by {who}" if who else ""), lambda c: c.reboot())
    tp.state = "offline"
    tp.down_since = timezone.now()
    tp.save(update_fields=["state", "down_since", "updated"])


def wifi(tp, band, on, who=""):
    band = band.lower().replace(".", "").replace("ghz", "g").replace(" ", "")
    band = {"24g": "2g", "2": "2g", "5": "5g", "6": "6g", "guest": "guest2g"}.get(band, band)
    label = {"2g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz", "guest2g": "guest 2.4 GHz", "guest5g": "guest 5 GHz"}.get(band)
    if not label:
        raise TPLinkError(f"Wi-Fi {band}? 2g, 5g, 6g, guest2g or guest5g.")
    _act(tp, f"Wi-Fi {label} {'on' if on else 'off'}" + (f" by {who}" if who else ""), lambda c: c.set_wifi(band, on))
    try:                                                  # did it take? read it back
        refresh(tp)
    except TPLinkError:
        pass
    now = (tp.info or {}).get("wifi", {}).get(band)
    if now is not None and bool(now) != bool(on):
        raise TPLinkError(f"It took the order but its Wi-Fi {label} is still {'on' if now else 'off'} — this model "
                          "may want the library (Settings).")
    return tp


def reach(tp):
    """Open its page from the box: straight, else make the forward on its MikroTik and try through it."""
    from . import relay, scan
    tp = scan.probe_one(tp)
    if tp.reach:
        return tp
    if not tp.router_id:
        return tp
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
        from django.db.models import Q                   # never again a password it already refused (it would lock)
        stale = (TPLinkRouter.objects.filter(managed=True).exclude(reach="")
                 .filter(Q(state="online", last_login__lt=now - timedelta(minutes=30)) | Q(state="login", error=""))
                 .order_by("last_login")[:3])
        for tp in stale:
            try:
                refresh(tp)
            except TPLinkError:
                pass
    return out
