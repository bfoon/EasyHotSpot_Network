"""The heart of the emergency system: who a phone is, alerts and answers, and what each phone is shown.

Phones ask "anything new?" every few seconds. That question must cost nothing, even with hundreds of phones: the
box keeps a tiny pulse file (media/sos/pulse.json) that nginx answers by itself; only when the pulse changed does
a phone ask the app for its feed.
"""
import datetime
import ipaddress
import json
import logging
import os
import time

from django.conf import settings as dj
from django.core.cache import cache
from django.db.models import Count, Q
from django.utils import timezone

from ..models import KINDS, VOICE_HOURS, Alert, AlertReply, SosDevice, SosSettings, VoiceNote

log = logging.getLogger("ehs.panic")
KIND_LABEL = dict(KINDS)
PANIC_KINDS = ("help", "medical", "fire", "danger", "flood", "lost", "other")
PULSE_KEY = "ehs:sos:pulse"


class SosError(ValueError):
    pass


def settings():
    s = SosSettings.get()
    if not s.screen_key:
        import secrets
        s.screen_key = secrets.token_urlsafe(12)
        s.save(update_fields=["screen_key", "updated"])
    return s


# ------------------------------------------------------------------ the pulse
def pulse_path():
    return os.path.join(str(dj.MEDIA_ROOT), "sos", "pulse.json")


def pulse(bump=False):
    """{"v": version, "a": active alerts, "t": now}. ``bump``: something changed — every phone fetches its feed."""
    p = cache.get(PULSE_KEY)
    if bump or p is None:
        p = {"v": int(time.time() * 1000), "a": Alert.objects.filter(status="active").exclude(kind="clear").count(),
             "t": int(time.time())}
        cache.set(PULSE_KEY, p, None)
        try:
            os.makedirs(os.path.dirname(pulse_path()), exist_ok=True)
            tmp = pulse_path() + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(p, fh)
            os.chmod(tmp, 0o644)
            os.replace(tmp, pulse_path())
        except OSError:
            log.exception("sos pulse file")
    return p


# ------------------------------------------------------------------ who is asking
_nets = {"at": 0, "rows": []}


def network_of(ip):
    """The box network an address is on (hotspot, LAN, guest…), or None."""
    from apps.network.models import Network
    if time.monotonic() - _nets["at"] > 60:
        rows = []
        for n in Network.objects.all():
            try:
                rows.append((ipaddress.IPv4Interface(n.cidr).network, n.pk, n.name, n.zone))
            except ValueError:
                continue
        _nets.update(at=time.monotonic(), rows=rows)
    try:
        a = ipaddress.IPv4Address(ip)
    except (ValueError, TypeError):
        return None
    for net, pk, name, zone in _nets["rows"]:
        if a in net:
            return {"id": pk, "name": name, "zone": zone}
    return None


_routers = {"at": 0, "hosts": {}, "nets": []}


def router_of(ip):
    """A MikroTik of the box's this address belongs to → {"pk", "name", "nat"}, or None.

    ``nat``: the address is the router's own — its customers arrive as the router (MikroTik's hotspot masquerades
    them), so many phones share it and its MAC is the router's, never a phone's. Otherwise: a customer the router
    routes to the box without NAT — known by its hotspot session on that router, or, before any voucher (which is
    exactly when the emergency app must work), by being on one of the router's hotspot networks."""
    if not ip:
        return None
    try:
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services.locate import customers_of
        if time.monotonic() - _routers["at"] > 60:
            hosts, nets = {}, []
            for mt in MikroTik.objects.filter(enabled=True).only("pk", "name", "host", "nas_ip", "setup"):
                for h in [mt.host, mt.nas_ip, *(((mt.setup or {}).get("addresses")) or [])]:
                    if h:
                        hosts[str(h).split("/")[0]] = (mt.pk, mt.name)
                nets += [(n, mt.pk, mt.name) for n in customers_of(mt)]
            _routers.update(at=time.monotonic(), hosts=hosts, nets=nets)
        if ip in _routers["hosts"]:
            pk, name = _routers["hosts"][ip]
            return {"pk": pk, "name": name, "nat": True}
        from apps.hotspot.models import Session
        row = (Session.objects.filter(status="active", ip=ip, nas__isnull=False)
               .values_list("nas_id", "nas__name").first())
        if row:
            return {"pk": row[0], "name": row[1], "nat": False}
        a = ipaddress.IPv4Address(ip)
        for n, pk, name in _routers["nets"]:
            if a in n:
                return {"pk": pk, "name": name, "nat": False}
    except Exception:                                      # noqa: BLE001 - no MikroTik app: the box's own Wi-Fi only
        log.debug("sos: router lookup", exc_info=True)
    return None


def place_of(ip):
    """Where a phone is: the box network it is on, else the MikroTik it came through ({"id", "name", "zone"})."""
    net = network_of(ip)
    if net:
        return net
    r = router_of(ip)
    return {"id": None, "name": (r["name"] or "MikroTik")[:40], "zone": "router", "router": r} if r else None


def client(request):
    """What the box knows about the phone asking: {ip, mac, network, signed, staff, router}."""
    ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")
    net = place_of(ip)
    router = (net or {}).get("router")
    mac = ""
    if not (router and router["nat"]):                     # the router's MAC is not this phone's
        try:
            from apps.hotspot.services.auth import mac_for_ip
            mac = mac_for_ip(ip) or ""
        except Exception:                                  # noqa: BLE001 - no agent: still works by address
            mac = ""
    user = getattr(request, "user", None)
    staff = bool(user is not None and user.is_authenticated)
    signed = staff or bool(net and net["zone"] not in ("hotspot", "router"))
    if not signed and ip and not (router and router["nat"]):
        from apps.hotspot.models import Session
        who = Q(ip=ip) | Q(mac__iexact=mac) if mac else Q(ip=ip)
        signed = Session.objects.filter(status="active").filter(who).exists()
    return {"ip": ip, "mac": mac.lower(), "network": net, "signed": signed, "staff": staff, "router": router,
            "here": bool(net or mac or staff)}


def hello(request, token="", name=None, phone=None, secure=False):
    """A phone opens the app: known again by its token (or its MAC), else new. → (device, token or "")."""
    c = client(request)
    if not c["here"]:
        raise SosError(f"This box doesn't know the network your phone is on ({c['ip'] or 'no address'}). Connect to the "
                       "Wi-Fi of this place; if you are on it, tell the staff this address.")
    d = SosDevice.by_token(token) if token else None
    new_token = ""
    if d is None and c["mac"]:
        old = SosDevice.objects.filter(mac=c["mac"]).order_by("-last_seen").first()
        if old is not None:                                # the same phone, its storage was cleared: a fresh token
            d = old
            import secrets
            new_token = secrets.token_urlsafe(24)
            from ..models import _hash
            d.token_hash = _hash(new_token)
    if d is None:
        d, new_token = SosDevice.new(mac=c["mac"])
    d.ip, d.signed, d.secure = c["ip"] or None, c["signed"], bool(secure)
    if c["mac"]:
        d.mac = c["mac"]
    net = c["network"]
    d.network_id, d.network_name = (net["id"], net["name"]) if net else (None, "")
    if name is not None:
        d.name = str(name).strip()[:60]
    if phone is not None:
        d.phone = "".join(ch for ch in str(phone) if ch.isdigit() or ch in "+ ")[:30].strip()
    d.user_agent = request.META.get("HTTP_USER_AGENT", "")[:200]
    d.last_seen = timezone.now()
    d.save()
    return d, new_token


def touch(d, request=None):
    if (timezone.now() - d.last_seen).total_seconds() > 50:
        fields = {"last_seen": timezone.now()}
        if request is not None:
            ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")
            if ip and ip != d.ip:
                net = place_of(ip)
                fields.update(ip=ip, network_id=net["id"] if net else None, network_name=net["name"] if net else "")
        SosDevice.objects.filter(pk=d.pk).update(**fields)


def listening(minutes=3):
    """Phones with the app open now, by network."""
    since = timezone.now() - datetime.timedelta(minutes=minutes)
    qs = SosDevice.objects.filter(last_seen__gte=since)
    return {"total": qs.count(), "by_network": list(qs.values("network_name").annotate(n=Count("id")).order_by("-n")),
            "responders": qs.filter(responder=True).count()}


# ------------------------------------------------------------------ alerts
def _visible(qs, device):
    """Alerts meant for this phone: everything, except network-only ones of other networks."""
    if device is None:
        return qs
    return qs.filter(Q(only_network=False) | Q(network_id=device.network_id))


def panic(device, kind="help", text="", place="", lat=None, lon=None, accuracy=None, drill=False):
    """Someone pressed the panic button. A second press within 10 minutes updates the same alert."""
    s = settings()
    if device.blocked:
        raise SosError("This phone may not raise alerts here. Call the emergency numbers below.")
    if s.who == "signed" and not device.signed:
        raise SosError("Log in to the Wi-Fi first (your voucher) — or call the emergency numbers below.")
    kind = kind if kind in PANIC_KINDS else "help"
    recent = Alert.objects.filter(device=device, created__gte=timezone.now() - datetime.timedelta(minutes=10))
    mine = recent.filter(status="active").first()
    if mine is not None:
        return update(device, mine, kind=kind, text=text, place=place, lat=lat, lon=lon, accuracy=accuracy), False
    if recent.count() >= s.limit:
        raise SosError("You raised several alerts in the last minutes. If you still need help, call the numbers below.")
    a = Alert.objects.create(kind=kind, level="drill" if drill else "emergency", source="app",
                             title=_title(kind, device), text=str(text or "")[:2000], place=str(place or "")[:120],
                             device=device, sender=device.label()[:80], phone=device.phone,
                             network_id=device.network_id, network_name=device.network_name,
                             only_network=s.scope == "network", **_spot(lat, lon, accuracy))
    after(a, new=True)
    return a, True


def _title(kind, device=None):
    t = KIND_LABEL.get(kind, "Help needed")
    return f"{t} — {device.name}" if device is not None and device.name else t


def _spot(lat, lon, accuracy):
    try:
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
        acc = int(float(accuracy)) if accuracy not in (None, "") else None
        return {"lat": round(lat, 6), "lon": round(lon, 6), "accuracy": min(acc, 100000) if acc is not None else None}
    except (TypeError, ValueError):
        return {}


def update(device, a, kind=None, text=None, place=None, lat=None, lon=None, accuracy=None):
    """The sender adds what happens, where, or the GPS spot once the phone found it."""
    if a.device_id != device.pk:
        raise SosError("Only the person who raised it can change it.")
    if not a.active:
        raise SosError("This alert is closed.")
    fields = []
    if kind in PANIC_KINDS and kind != a.kind:
        a.kind, a.title = kind, _title(kind, device)
        fields += ["kind", "title"]
    if text:
        a.text = str(text)[:2000]
        fields.append("text")
    if place:
        a.place = str(place)[:120]
        fields.append("place")
    spot = _spot(lat, lon, accuracy)
    if spot:
        for k, v in spot.items():
            setattr(a, k, v)
        fields += list(spot)
    if fields:
        a.save(update_fields=fields + ["updated"])
        pulse(bump=True)
    return a


def official(user, title, text="", level="warning", kind="official", network=None, voice=None):
    """Staff: an alert to every phone (or one network) — evacuation, flood warning, a drill, all clear."""
    level = level if level in ("emergency", "warning", "info", "drill") else "warning"
    kind = kind if kind in dict(KINDS) else "official"
    title = (title or "").strip()[:120] or KIND_LABEL.get(kind, "Official alert")
    a = Alert.objects.create(kind=kind, level=level, source="staff", title=title, text=(text or "")[:2000],
                             by=user if getattr(user, "pk", None) else None,
                             sender=(user.get_full_name() or user.get_username()) if getattr(user, "pk", None) else "Staff",
                             network=network, network_name=network.name if network else "",
                             only_network=network is not None)
    if kind == "clear":                                    # all clear: every open alert ends with it
        for o in Alert.objects.filter(status="active").exclude(pk=a.pk):
            end(o, a.sender, "ended", quiet=True)
    after(a, new=True)
    return a


def checkin(user, text="", network=None):
    """Ask everyone "Are you safe?": phones answer with one tap; the board counts."""
    return official(user, "Are you safe?", text or "Tap “I'm safe” or “I need help”.", level="info", kind="checkin",
                    network=network)


def reply(device, a, kind, text="", user=None):
    """A phone answers an alert: coming to help, safe, needs help, seen (one state per phone)."""
    if kind not in ("coming", "safe", "need", "seen", "note"):
        raise SosError("Unknown answer.")
    name = device.label() if device is not None else (user.get_full_name() or user.get_username() if user else "")
    if kind == "note":
        r = AlertReply.objects.create(alert=a, device=device, by=user, kind="note", name=name[:80], text=text[:300])
    elif kind == "seen":
        r, _ = AlertReply.objects.get_or_create(alert=a, device=device, by=user, kind="seen", defaults={"name": name[:80]})
        return r
    else:
        mine = AlertReply.objects.filter(alert=a, kind__in=("coming", "safe", "need"))
        mine = mine.filter(device=device) if device is not None else mine.filter(by=user)
        mine.delete()
        r = AlertReply.objects.create(alert=a, device=device, by=user, kind=kind, name=name[:80], text=text[:300])
    pulse(bump=True)
    return r


def end(a, who, status="ended", quiet=False):
    """Close an alert: help is there (handled), it is over (ended), or it was a false alarm."""
    if status not in ("handled", "ended", "false"):
        raise SosError("Unknown status.")
    a.status = status
    if status != "handled":
        a.ended_at, a.ended_by = timezone.now(), str(who)[:80]
    a.save(update_fields=["status", "ended_at", "ended_by", "updated"])
    if not quiet:
        pulse(bump=True)
        from .. import tasks
        _later(tasks.relay_end, str(a.pk))
    return a


def cancel(device, a):
    """The sender: it was a mistake (only in the first 15 minutes)."""
    if a.device_id != device.pk:
        raise SosError("Only the person who raised it can cancel it.")
    if timezone.now() - a.created > datetime.timedelta(minutes=15):
        raise SosError("Ask the staff to close it.")
    return end(a, device.label(), "false")


def auto_end():
    s = settings()
    cut = timezone.now() - datetime.timedelta(minutes=max(5, s.auto_end_min))
    n = 0
    for a in Alert.objects.filter(status__in=("active", "handled"), created__lt=cut):
        end(a, "time", "ended", quiet=True)
        n += 1
    if n:
        pulse(bump=True)
    return n


def after(a, new=False):
    """Everyone hears it: phones (pulse), and in the background the Talk app, the admins and partner sites."""
    pulse(bump=True)
    if new:
        from .. import tasks
        _later(tasks.deliver, str(a.pk))


def _later(task, *args):
    try:
        task.delay(*args)
    except Exception:                                      # noqa: BLE001 - no broker: do it now
        try:
            task(*args)
        except Exception:                                  # noqa: BLE001
            log.exception("sos: %s", getattr(task, "name", task))


# ------------------------------------------------------------------ what a phone is shown
def can_see_spot(device, a, s=None):
    s = s or settings()
    return a.lat is not None and (s.exact_to == "everyone" or (device is not None and (device.responder or
                                                                                         a.device_id == device.pk)))


def alert_json(a, device=None, s=None, staff=False):
    s = s or settings()
    counts = {"coming": 0, "safe": 0, "need": 0, "seen": 0}
    mine = ""
    for r in a.replies.all():
        if r.kind in counts:
            counts[r.kind] += 1
        if device is not None and r.device_id == device.pk and r.kind in ("coming", "safe", "need"):
            mine = r.kind
    spot = staff or can_see_spot(device, a, s)
    out = {"id": str(a.pk), "kind": a.kind, "icon": a.icon, "level": a.level, "status": a.status, "title": a.title,
           "text": a.text, "place": a.place, "network": a.network_name, "partner": a.partner,
           "at": a.created.isoformat(), "ended_at": a.ended_at.isoformat() if a.ended_at else None,
           "from": a.sender,                                # the name they chose to give (their number: below)
           "mine": device is not None and a.device_id == device.pk, "answer": mine, "counts": counts,
           "has_spot": a.lat is not None, "official": a.source in ("staff", "terminal")}
    if spot and a.lat is not None:
        out.update(lat=a.lat, lon=a.lon, accuracy=a.accuracy)
    if staff or (device is not None and device.responder):
        out["phone"] = a.phone
        out["notes"] = [{"name": r.name, "text": r.text, "at": r.created.isoformat()}
                        for r in a.replies.all() if r.kind == "note"][-10:]
    return out


def voice_json(v, token=""):
    return {"id": str(v.pk), "from": v.sender, "seconds": v.seconds, "at": v.created.isoformat(),
            "alert": str(v.alert_id) if v.alert_id else None, "network": v.network_name,
            "expires": v.expires_at.isoformat(), "url": f"/sos/api/voice/{v.pk}" + (f"?t={token}" if token else "")}


def feed(device, token=""):
    """Everything this phone should see now: open alerts, the day's closed ones, voice notes of the last 24 h."""
    s = settings()
    day = timezone.now() - datetime.timedelta(hours=VOICE_HOURS)
    qs = Alert.objects.filter(Q(status__in=("active", "handled")) | Q(created__gte=day)).prefetch_related("replies")
    alerts = [alert_json(a, device, s) for a in _visible(qs, device)[:40]]
    notes = _visible(VoiceNote.objects.filter(expires_at__gt=timezone.now()), device)[:60]
    return {"v": pulse()["v"], "now": timezone.now().isoformat(), "alerts": alerts,
            "voice": [{**voice_json(v, token), "mine": device is not None and v.device_id == device.pk} for v in notes],
            "listening": listening()["total"]}


def info(device=None):
    """What the app shows around the button: the place, the numbers to call, the meeting point."""
    s = settings()
    from apps.hotspot.models import HotspotSettings
    return {"title": s.title, "area": s.area_name(), "contacts": s.contacts or [], "places": s.places or [],
            "instructions": s.instructions, "hold": max(1, min(5, s.hold_seconds)), "voice_seconds": s.voice_seconds,
            "who": s.who, "portal": HotspotSettings.get().portal_host,
            "me": {"name": device.name, "phone": device.phone, "responder": device.responder, "blocked": device.blocked,
                   "signed": device.signed, "network": device.network_name} if device is not None else None}
