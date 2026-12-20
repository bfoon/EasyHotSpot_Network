"""IP bindings — on this box's own hotspot and on every MikroTik the box looks after — with time limits.

A binding lets a device in without a voucher (bypassed), keeps it out (blocked), or pins its address (regular). On a
MikroTik it is a real /ip/hotspot/ip-binding; on the box's hotspot a MAC rule (TapTap's bindings on the box are MAC
rules too, through the box's RouterOS API).

    places()                 where bindings live: this box (when it runs a hotspot) and each router
    read(place)              what is there now, each with who made it: this box ("EHS #CODE" in the comment), TapTap
                             ("TapTap" in it), or someone on the router (anything else) — and the box's record if any
    devices(place)           the devices to pick from: hotspot hosts, DHCP leases, logged-in customers
    create(data, by)         a new binding: now or later, until a date or for a while, or on daily hours
    adopt(place, row, …)     give an end (or hours) to a binding the box did not make
    extend / set_end / pause / resume / end_now / put_back / forget
    tick(now)                every minute: starts, daily hours on and off, reminders, ends — retried until done

Bindings made here carry their end in the router's comment ("EHS #K7Q2M9XA · Awa's phone · until 24 Dec 18:00"), so
Winbox and TapTap show it too, and a scheduler on the router ends them on time even when the box is off.
"""
import datetime
import ipaddress
import logging
import re
import secrets

from django.utils import timezone

log = logging.getLogger("ehs.bindings")
CODE_RE = re.compile(r"\bEHS #([A-Z2-9]{8})\b")
MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
PATH = "/ip/hotspot/ip-binding"
KIND_WORDS = {"bypassed": "Free access", "blocked": "Blocked", "regular": "Regular", "local": "Network only"}


class BindingError(ValueError):
    pass


# ------------------------------------------------------------------ small helpers
def new_code():
    from apps.hotspot.models import IpBinding
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        if not IpBinding.objects.filter(code=code).exists():
            return code


def norm_mac(v):
    v = re.sub(r"[\s.\-]", ":", str(v or "").strip().upper())
    if not v:
        return ""
    raw = v.replace(":", "")
    if re.fullmatch(r"[0-9A-F]{12}", raw):
        v = ":".join(raw[i:i + 2] for i in range(0, 12, 2))
    if not MAC_RE.match(v):
        raise BindingError(f"{v} is not a MAC address (AA:BB:CC:DD:EE:FF).")
    return v


def norm_ip(v):
    v = str(v or "").strip()
    if not v:
        return ""
    try:
        return str(ipaddress.IPv4Address(v))
    except ValueError:
        raise BindingError(f"{v} is not an IP address.")


def origin(comment):
    c = comment or ""
    if CODE_RE.search(c):
        return "ehs"
    if "taptap" in c.lower():
        return "taptap"
    return "router"


def _local(dt):
    return timezone.localtime(dt) if dt else None


def _short(dt):
    d = _local(dt)
    now = timezone.localtime()
    if d.date() == now.date():
        return f"today {d:%H:%M}"
    if d.date() == (now + datetime.timedelta(days=1)).date():
        return f"tomorrow {d:%H:%M}"
    return f"{d:%d %b %H:%M}" if d.year == now.year else f"{d:%d %b %Y %H:%M}"


def hours_text(b):
    if not (b.time_from and b.time_to):
        return ""
    days = sorted(b.days or [])
    if not days or len(days) == 7:
        dtext = "every day"
    elif days == [0, 1, 2, 3, 4]:
        dtext = "Mon–Fri"
    elif days == [5, 6]:
        dtext = "weekends"
    else:
        dtext = " ".join(DAYS[d] for d in days)
    return f"{b.time_from:%H:%M}–{b.time_to:%H:%M} {dtext}"


def when_text(b):
    parts = []
    if b.starts_at and b.starts_at > timezone.now():
        parts.append(f"from {_short(b.starts_at)}")
    h = hours_text(b)
    if h:
        parts.append(h)
    parts.append(f"until {_short(b.ends_at)}" if b.ends_at else "no end")
    return ", ".join(parts)


def comment_for(b):
    bits = [f"EHS #{b.code}"]
    if b.name:
        bits.append(b.name)
    h = hours_text(b)
    if h:
        bits.append(h)
    if b.ends_at:
        bits.append(f"until {_local(b.ends_at):%d %b %Y %H:%M}")
    return " · ".join(bits)[:250]


# ------------------------------------------------------------------ what it should be now
def in_hours(b, now):
    if not (b.time_from and b.time_to):
        return True
    local = timezone.localtime(now)
    t = local.time()
    if b.time_from <= b.time_to:
        day, inside = local.weekday(), b.time_from <= t < b.time_to
    elif t >= b.time_from:                                   # overnight: the evening of its day …
        day, inside = local.weekday(), True
    else:                                                    # … and the morning after
        day, inside = (local.weekday() - 1) % 7, t < b.time_to
    return inside and (not b.days or day in b.days)


def wanted(b, now):
    """scheduled · on · off · end — or None when a person decided (paused, ended, gone)."""
    if b.state in ("paused", "ended", "gone"):
        return None
    if b.ends_at and now >= b.ends_at:
        return "end"
    if b.starts_at and now < b.starts_at:
        return "scheduled"
    return "on" if in_hours(b, now) else "off"


# ------------------------------------------------------------------ places and what is there
def places():
    from apps.core.modules import enabled_keys
    from apps.mikrotik.models import MikroTik
    out = []
    if "hotspot" in enabled_keys():
        out.append({"key": "box", "name": "This box", "router": None, "can_change": True})
    for m in MikroTik.objects.filter(enabled=True).order_by("name"):
        out.append({"key": str(m.pk), "name": m.name, "router": m, "can_change": m.mode != "monitor"})
    return out


def place(key):
    for p in places():
        if p["key"] == str(key):
            return p
    raise BindingError("That router is not on the box (or it is switched off).")


def _rows(c, path=PATH):
    try:
        rows = c.get_resource(path).get()
    except Exception:                                       # noqa: BLE001 — a router without that menu
        if path != PATH:
            return []
        raise
    return [{("id" if k == ".id" else k): v for k, v in (r or {}).items()} for r in rows]


def _yes(v):
    return str(v or "").lower() in ("true", "yes")


def _router_row(r):
    return {"id": r.get("id", ""), "mac": (r.get("mac-address") or "").upper(), "address": r.get("address") or "",
            "to_address": r.get("to-address") or "", "server": r.get("server") or "all", "type": r.get("type") or "regular",
            "disabled": _yes(r.get("disabled")), "comment": r.get("comment") or "", "origin": origin(r.get("comment"))}


def _box_rows():
    from apps.hotspot.models import MacRule
    kind = {"bypass": "bypassed", "block": "blocked", "local": "local"}
    return [{"id": str(r.pk), "mac": r.mac.upper(), "address": "", "to_address": "", "server": "all",
             "type": kind.get(r.action, r.action), "disabled": False, "comment": r.comment, "origin": origin(r.comment)}
            for r in MacRule.objects.all().order_by("mac")]


def _match(rows, recs):
    """Pair what is on the router with the box's records: by code, then .id, then MAC."""
    by_code = {r.code: r for r in recs}
    used = set()
    for row in rows:
        m = CODE_RE.search(row["comment"])
        rec = by_code.get(m.group(1)) if m else None
        if rec is None:
            rec = next((r for r in recs if r.ros_id and r.ros_id == row["id"] and r.pk not in used), None)
        if rec is None and row["mac"]:
            rec = next((r for r in recs if r.source != "ehs" and r.mac.upper() == row["mac"] and r.pk not in used), None)
        if rec is not None:
            used.add(rec.pk)
        row["record"] = rec
    return used


def read(key, now=None):
    """{"key", "name", "can_change", "ok", "error", "rows": [...], "waiting": [records not on the router]}"""
    from apps.hotspot.models import IpBinding
    p = place(key)
    out = {"key": p["key"], "name": p["name"], "can_change": p["can_change"], "ok": True, "error": "", "rows": [],
           "waiting": []}
    mt = p["router"]
    recs = list(IpBinding.objects.filter(router=mt).exclude(state__in=("ended",)).select_related("by"))
    try:
        if mt is None:
            rows = _box_rows()
        else:
            from apps.mikrotik.services import routeros
            with routeros.api(mt, timeout=15) as c:
                rows = [_router_row(r) for r in _rows(c)]
    except Exception as e:                                  # noqa: BLE001
        from apps.mikrotik.services.routeros import router_message
        out.update(ok=False, error=router_message(e))
        out["waiting"] = recs
        return out
    used = _match(rows, recs)
    expected = ("on", "off") if mt is not None else ("on",)  # a router keeps an "off" binding switched off; the box removes it
    for rec in recs:                                         # expected there but not found: someone removed it
        if rec.pk not in used and rec.state in expected and rec.applied_at:
            rec.state, rec.error = "gone", "It is no longer on the router — removed there, or the router was reset."
            rec.save(update_fields=["state", "error", "updated"])
    out["rows"] = rows
    out["waiting"] = [r for r in recs if r.pk not in used]
    return out


def devices(key):
    """The devices to pick from: [{"mac", "address", "name", "where"}], newest first."""
    p = place(key)
    found = {}

    def put(mac, address="", name="", where="", user=""):
        mac = (mac or "").upper()
        if not mac:
            return
        d = found.setdefault(mac, {"mac": mac, "address": "", "name": "", "user": "", "where": []})
        d["address"] = d["address"] or address or ""
        d["name"] = d["name"] or name or ""
        d["user"] = d["user"] or user or ""
        if where and where not in d["where"]:
            d["where"].append(where)

    if p["router"] is None:
        from apps.hotspot.models import Session
        from apps.network.services import read_leases
        for s in Session.objects.filter(status="active").order_by("-started_at")[:300]:
            put(s.mac, s.ip, s.hostname, "logged in", s.label)
        for le in read_leases()[:500]:
            put(le["mac"], le["ip"], le["hostname"], "has an address")
    else:
        from apps.mikrotik.services import routeros
        with routeros.api(p["router"], timeout=20) as c:
            for r in _rows(c, "/ip/hotspot/active"):
                put(r.get("mac-address"), r.get("address"), "", "logged in", r.get("user"))
            for r in _rows(c, "/ip/hotspot/host"):
                put(r.get("mac-address"), r.get("address"), r.get("comment"), "on the hotspot")
            for r in _rows(c, "/ip/dhcp-server/lease"):
                put(r.get("mac-address"), r.get("address"), r.get("host-name") or r.get("comment"), "has an address")
    # A device's own name first (its DHCP host name); the voucher or member it logged in with goes beside "where".
    out = []
    for d in found.values():
        where = ", ".join(d["where"])
        if d["user"]:
            where = where.replace("logged in", f"logged in as {d['user']}", 1)
        out.append({"mac": d["mac"], "address": d["address"], "name": d["name"] or d["user"], "where": where})
    return out[:600]


# ------------------------------------------------------------------ putting it on and off
def _router_version(c):
    res = (_rows(c, "/system/resource") or [{}])[0]
    m = re.match(r"\s*(\d+)\.(\d+)", str(res.get("version") or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (7, 0)


def _router_offset(c):
    clock = (_rows(c, "/system/clock") or [{}])[0]
    off = str(clock.get("gmt-offset") or "").strip()
    m = re.match(r"^([+-])(\d{1,2}):(\d{2})$", off)
    if m:
        secs = int(m.group(2)) * 3600 + int(m.group(3)) * 60
        return datetime.timedelta(seconds=secs if m.group(1) == "+" else -secs)
    if re.match(r"^-?\d+$", off):
        return datetime.timedelta(seconds=int(off))
    return timezone.localtime().utcoffset() or datetime.timedelta(0)


def _timer(c, b):
    """The router's own scheduler that ends the binding on time, even when the box is off. Best effort."""
    name = f"ehs-bind-{b.code}"
    try:
        res = c.get_resource("/system/scheduler")
        for r in _rows(c, "/system/scheduler"):
            if r.get("name") == name:
                res.remove(id=r["id"])
        if not b.ends_at or b.source != "ehs" or b.router_id is None:
            return False
        major, minor = _router_version(c)
        at = b.ends_at.astimezone(datetime.timezone.utc) + _router_offset(c)
        date = at.strftime("%Y-%m-%d") if (major, minor) >= (7, 10) else at.strftime("%b/%d/%Y").lower()
        find = f'[find comment~"EHS #{b.code}"]'
        act = f"remove {find}" if b.at_end == "remove" else f"set {find} disabled=yes"
        res.add(name=name, **{"start-date": date, "start-time": at.strftime("%H:%M:%S"), "interval": "0s",
                              "policy": "read,write", "comment": f"EHS: ends IP binding #{b.code}",
                              "on-event": f':do {{ /ip hotspot ip-binding {act} }} on-error={{}}; '
                                          f'/system scheduler remove [find name="{name}"]'})
        return True
    except Exception as e:                                  # noqa: BLE001 — the box ends it anyway
        log.info("binding %s: router timer: %s", b.code, e)
        return False


def _find_ours(rows, b):
    for r in rows:
        m = CODE_RE.search(r.get("comment") or "")
        if (m and m.group(1) == b.code) or (b.ros_id and r.get("id") == b.ros_id):
            return r
    return None


def _router_on(c, b, disabled=False):
    res = c.get_resource(PATH)
    rows = _rows(c)
    mine = _find_ours(rows, b)
    if mine is None:
        if b.source != "ehs":
            raise BindingError("It is no longer on the router.")
        same = [r for r in rows if (b.mac and (r.get("mac-address") or "").upper() == b.mac)
                or (not b.mac and b.address and r.get("address") == b.address)]
        if same:
            was = _router_row(same[0])
            made = {"taptap": "on TapTap", "router": "on the router", "ehs": "here"}[was["origin"]]
            raise BindingError(f"{b.where} already has a binding for this device ({KIND_WORDS.get(was['type'], was['type']).lower()}, "
                               f"made {made}): give that one an end instead.")
        args = {"type": b.kind, "server": b.server or "all", "comment": comment_for(b), "disabled": "yes" if disabled else "no"}
        if b.mac:
            args["mac-address"] = b.mac
        if b.address:
            args["address"] = b.address
        if b.to_address:
            args["to-address"] = b.to_address
        res.add(**args)
        mine = _find_ours(_rows(c), b)
        if mine is None:
            raise BindingError("The router did not keep it.")
    else:
        changes = {"disabled": "yes" if disabled else "no"}
        if b.source == "ehs":
            changes.update(type=b.kind, comment=comment_for(b))
        res.set(id=mine["id"], **changes)
    b.ros_id = mine.get("id", b.ros_id)
    b.router_timer = _timer(c, b)


def _router_off(c, b, remove):
    res = c.get_resource(PATH)
    mine = _find_ours(_rows(c), b)
    if mine is None and not remove and b.source == "ehs":     # not there yet (made outside its hours): put it on, off
        return _router_on(c, b, disabled=True)
    if mine is not None:
        if remove:
            res.remove(id=mine["id"])
        else:
            res.set(id=mine["id"], disabled="yes")
    if remove or not b.ends_at:
        _timer_clear(c, b)


def _timer_clear(c, b):
    if not b.router_timer:
        return
    try:
        res = c.get_resource("/system/scheduler")
        for r in _rows(c, "/system/scheduler"):
            if r.get("name") == f"ehs-bind-{b.code}":
                res.remove(id=r["id"])
        b.router_timer = False
    except Exception:                                       # noqa: BLE001
        pass


def _box_on(b):
    from apps.hotspot.models import MacRule
    if not b.mac:
        raise BindingError("On this box a binding needs the device's MAC address.")
    if b.kind == "regular":
        raise BindingError("This box binds devices by MAC address: choose free access or blocked.")
    mac = b.mac.lower()
    r = MacRule.objects.filter(mac=mac).first()
    if r is not None and b.source == "ehs" and not CODE_RE.search(r.comment or ""):
        raise BindingError(f"This box already has a rule for this device ({r.get_action_display().lower()}): give that "
                           "one an end instead.")
    action = {"bypassed": "bypass", "blocked": "block"}[b.kind]
    MacRule.objects.update_or_create(mac=mac, defaults={"action": action, "comment": (comment_for(b) if b.source == "ehs"
                                                                                       else (r.comment if r else b.name))[:120]})
    _box_fw(b.mac, action, True)


def _box_off(b):
    from apps.hotspot.models import MacRule
    r = MacRule.objects.filter(mac=b.mac.lower()).first()
    if r is not None and b.source == "ehs" and f"EHS #{b.code}" not in (r.comment or ""):
        return                                              # someone else's rule for this device
    if r is not None:
        action = r.action
        r.delete()
        _box_fw(b.mac, action, False)


def _box_fw(mac, action, on):
    """Straight into the firewall (the MAC rule keeps it over the next Apply); if the helper is busy, an Apply."""
    from agent import client as agent
    try:
        if action == "bypass":
            agent.call("mac_bypass", mac_addr=mac, bypass=on, timeout=10)
        elif action == "block":
            agent.call("mac_block", mac_addr=mac, block=on, timeout=10)
    except agent.AgentError:
        try:
            from apps.taptap.tasks import apply_after_taptap
            apply_after_taptap.apply_async(countdown=5)
        except Exception:                                   # noqa: BLE001
            pass


def _do(b, fn):
    """Run fn(c) on b's router (c=None on the box)."""
    if b.router_id is None:
        return fn(None)
    if b.router.mode == "monitor":
        raise BindingError(f"{b.router.name} is watch-only: the box changes nothing on it.")
    from apps.mikrotik.services import routeros
    with routeros.api(b.router, timeout=20) as c:
        return fn(c)


def turn_on(b):
    _do(b, lambda c: _box_on(b) if c is None else _router_on(c, b))
    b.state, b.error, b.applied_at = "on", "", timezone.now()
    b.save()


def turn_off(b, state="off", remove=False, reason=""):
    _do(b, lambda c: _box_off(b) if c is None else _router_off(c, b, remove))
    b.state, b.error = state, ""
    if state == "off":
        b.applied_at = b.applied_at or timezone.now()
    if state == "ended":
        b.ended_at, b.ended_reason = timezone.now(), reason[:120]
    b.save()


def _notify(b, label, text):
    if not b.by_id:
        return
    try:
        from apps.core import background
        background.notify(b.by_id, label, text=text, link="/hotspot/bindings/", link_label="IP bindings")
    except Exception:                                       # noqa: BLE001
        pass


# ------------------------------------------------------------------ making and changing
def _parse_when(v):
    if not v:
        return None
    if isinstance(v, datetime.datetime):
        dt = v
    else:
        try:
            dt = datetime.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
        except ValueError:
            raise BindingError(f"{v} is not a date and time.")
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(m|min|mins|minutes?|h|hrs?|hours?|d|days?|w|weeks?)\s*$", re.I)


def parse_duration(v):
    """30m · 2h · 1d · 2w → timedelta."""
    m = DURATION_RE.match(str(v or ""))
    if not m:
        raise BindingError(f"{v} is not a length of time (30m, 2h, 1d, 2w).")
    n, u = float(m.group(1)), m.group(2)[0].lower()
    return datetime.timedelta(**{{"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[u]: n})


def _hours(d):
    t_from, t_to = d.get("time_from") or "", d.get("time_to") or ""
    if not t_from and not t_to:
        return None, None, []
    try:
        a, z = datetime.time.fromisoformat(str(t_from)), datetime.time.fromisoformat(str(t_to))
    except ValueError:
        raise BindingError("Daily hours: from and to, like 08:00 and 17:00.")
    if a == z:
        raise BindingError("Daily hours: from and to must differ.")
    days = sorted({int(x) for x in (d.get("days") or []) if str(x).isdigit() and 0 <= int(x) <= 6})
    return a, z, days


def create(d, by=None, now=None):
    from apps.hotspot.models import IpBinding
    now = now or timezone.now()
    p = place(d.get("place") or "box")
    if not p["can_change"]:
        raise BindingError(f"{p['name']} is watch-only: the box changes nothing on it.")
    kind = d.get("kind") or "bypassed"
    if kind not in ("bypassed", "blocked", "regular"):
        raise BindingError("Free access, blocked or regular.")
    mac, address, to = norm_mac(d.get("mac")), norm_ip(d.get("address")), norm_ip(d.get("to_address"))
    if not mac and not address:
        raise BindingError("Give the device's MAC address or its IP address.")
    starts = _parse_when(d.get("starts_at"))
    ends = _parse_when(d.get("ends_at"))
    if d.get("duration"):
        ends = (starts or now) + parse_duration(d["duration"])
    if ends and ends <= (starts or now):
        raise BindingError("It would end before it starts.")
    if ends and ends - (starts or now) > datetime.timedelta(days=3660):
        raise BindingError("Ten years at most.")
    t_from, t_to, days = _hours(d)
    at_end = d.get("at_end") if d.get("at_end") in ("remove", "disable") else "remove"
    try:
        remind = max(0, min(int(d.get("remind_minutes") if d.get("remind_minutes") not in (None, "") else 60), 10080))
    except (TypeError, ValueError):
        remind = 60
    b = IpBinding(router=p["router"], code=new_code(), name=str(d.get("name") or "").strip()[:80], mac=mac, address=address,
                  to_address=to, server=str(d.get("server") or "all").strip()[:40] or "all", kind=kind, starts_at=starts,
                  ends_at=ends, time_from=t_from, time_to=t_to, days=days, at_end=at_end, remind_minutes=remind,
                  note=str(d.get("note") or "")[:200], by=by if getattr(by, "pk", None) else None, state="scheduled")
    if b.router_id is None:
        if not mac:
            raise BindingError("On this box a binding needs the device's MAC address.")
        if kind == "regular":
            raise BindingError("This box binds devices by MAC address: choose free access or blocked.")
        from apps.hotspot.models import MacRule
        r = MacRule.objects.filter(mac=mac.lower()).first()
        if r is not None:                                   # said now, not at 08:00 when it would go on
            made = "on TapTap" if origin(r.comment) == "taptap" else "here before"
            raise BindingError(f"This box already has a rule for this device ({r.get_action_display().lower()}, made {made}): "
                               "give that one an end instead.")
    b.save()
    w = wanted(b, now)
    try:
        if w == "on":
            turn_on(b)
        elif w == "off":
            turn_off(b, state="off")
    except BindingError:
        b.delete()
        raise
    except Exception as e:                                  # noqa: BLE001 — the router is out of reach: try every minute
        from apps.mikrotik.services.routeros import router_message
        b.state, b.error = "failed", router_message(e)[:300]
        b.save(update_fields=["state", "error", "updated"])
    return b


def adopt(key, row_id, by=None, ends_at=None, duration=None, at_end="remove", name="", time_from=None, time_to=None,
          days=None, now=None):
    """Give an end (or daily hours) to a binding the box did not make — on a router, or a MAC rule on this box."""
    from apps.hotspot.models import IpBinding
    now = now or timezone.now()
    info = read(key)
    if not info["ok"]:
        raise BindingError(info["error"])
    row = next((r for r in info["rows"] if r["id"] == str(row_id)), None)
    if row is None:
        raise BindingError("That binding is no longer there.")
    if row["record"] is not None:
        return set_end(row["record"], ends_at=ends_at, duration=duration, by=by)
    if row["type"] not in ("bypassed", "blocked", "regular"):
        raise BindingError("Only free access, blocked and regular bindings can be given an end.")
    p = place(key)
    ends = _parse_when(ends_at)
    if duration:
        ends = now + parse_duration(duration)
    t_from, t_to, ds = _hours({"time_from": time_from, "time_to": time_to, "days": days or []})
    if not ends and not t_from:
        raise BindingError("Give it an end, or daily hours.")
    if ends and ends <= now:
        raise BindingError("The end must be later than now.")
    b = IpBinding.objects.create(router=p["router"], code=new_code(), name=(name or row["comment"])[:80], mac=row["mac"],
                                 address=row["address"], to_address=row["to_address"], server=row["server"],
                                 kind=row["type"], ends_at=ends, time_from=t_from, time_to=t_to, days=ds,
                                 at_end=at_end if at_end in ("remove", "disable") else "remove",
                                 source="taptap" if row["origin"] == "taptap" else "router", ros_id=row["id"],
                                 state="paused" if row["disabled"] else "on", applied_at=now,
                                 by=by if getattr(by, "pk", None) else None)
    return b


def _refresh(b):
    """After a change of end or hours: the router's comment and timer follow (bindings made here)."""
    if b.state != "on" or b.source != "ehs":
        return
    try:
        turn_on(b)
    except Exception as e:                                  # noqa: BLE001
        from apps.mikrotik.services.routeros import router_message
        b.error = f"The router shows the old end until it is reached again ({router_message(e)[:200]})."
        b.save(update_fields=["error", "updated"])


def set_end(b, ends_at=None, duration=None, by=None, now=None):
    now = now or timezone.now()
    ends = _parse_when(ends_at)
    if duration:
        ends = now + parse_duration(duration)
    if ends and ends <= now:
        raise BindingError("The end must be later than now.")
    b.ends_at, b.reminded = ends, False
    b.save(update_fields=["ends_at", "reminded", "updated"])
    _refresh(b)
    return b


def extend(b, duration, now=None):
    now = now or timezone.now()
    base = b.ends_at if b.ends_at and b.ends_at > now else now
    b.ends_at, b.reminded = base + parse_duration(duration), False
    if b.state == "ended":
        b.state, b.ended_at, b.ended_reason = "scheduled", None, ""
        if b.at_end == "remove":                            # it was taken off: put back, as the box's own
            b.source, b.ros_id = "ehs", ""
    b.save()
    w = wanted(b, now)
    if w == "on" and b.state != "on":
        turn_on(b)
    else:
        _refresh(b)
    return b


def pause(b):
    if b.state == "on":
        turn_off(b, state="paused")
    else:
        b.state = "paused"
        b.save(update_fields=["state", "updated"])
    return b


def resume(b, now=None):
    b.state = "scheduled"
    b.save(update_fields=["state", "updated"])
    w = wanted(b, now or timezone.now())
    if w == "on":
        turn_on(b)
    elif w == "end":
        turn_off(b, state="ended", remove=b.at_end == "remove", reason="Its time had ended")
    else:
        b.state = w
        b.save(update_fields=["state", "updated"])
    return b


def end_now(b, reason="Ended by hand"):
    turn_off(b, state="ended", remove=b.at_end == "remove", reason=reason)
    return b


def put_back(b):
    b.state, b.ros_id = "scheduled", ""
    b.source = "ehs"
    b.save()
    return resume(b)


def forget(b):
    """Delete the box's record. A binding made here also comes off the router; one made elsewhere stays there."""
    if b.source == "ehs" and b.state in ("on", "off", "paused", "failed"):
        try:
            turn_off(b, state="ended", remove=True, reason="Deleted")
        except Exception:                                   # noqa: BLE001 — out of reach: removed when the end comes anyway
            if b.router_id is None:
                raise
    b.delete()


# ------------------------------------------------------------------ every minute
def tick(now=None):
    from apps.hotspot.models import IpBinding
    now = now or timezone.now()
    done = {"on": 0, "off": 0, "ended": 0, "reminded": 0, "errors": 0}
    for b in IpBinding.objects.exclude(state__in=("ended", "gone", "paused")).select_related("router", "by"):
        if b.router_id and not b.router.enabled:
            continue
        if b.ends_at and b.remind_minutes and not b.reminded and b.state in ("on", "off") \
                and now >= b.ends_at - datetime.timedelta(minutes=b.remind_minutes) and now < b.ends_at:
            _notify(b, f"{KIND_WORDS.get(b.kind, b.kind)} ends soon: {b}",
                    f"{b} on {b.where} ends {_short(b.ends_at)}. Extend it in Hotspot › IP bindings.")
            b.reminded = True
            b.save(update_fields=["reminded", "updated"])
            done["reminded"] += 1
        w = wanted(b, now)
        try:
            if w == "end":
                turn_off(b, state="ended", remove=b.at_end == "remove", reason="Its time ended")
                _notify(b, f"Ended: {b}", f"{KIND_WORDS.get(b.kind, b.kind)} for {b} on {b.where} ended.")
                done["ended"] += 1
            elif w == "on" and b.state != "on":
                turn_on(b)
                done["on"] += 1
            elif w in ("off", "scheduled") and b.state == "on":
                turn_off(b, state=w)
                done["off"] += 1
            elif w == "off" and b.state in ("scheduled", "failed"):
                turn_off(b, state="off")
            elif w in ("off", "scheduled") and b.state not in (w,):
                b.state = w
                b.save(update_fields=["state", "updated"])
        except Exception as e:                              # noqa: BLE001 — out of reach: again next minute
            from apps.mikrotik.services.routeros import router_message
            b.error = (router_message(e) if not isinstance(e, BindingError) else str(e))[:300]
            if w == "end":
                b.error = ("Could not reach the router to end it — trying every minute"
                           + (" (its own timer ends it too)." if b.router_timer else ".") + f" {b.error}")[:300]
            elif w == "on":
                b.state = "failed"
            b.save(update_fields=["state", "error", "updated"])
            done["errors"] += 1
    return done


# ------------------------------------------------------------------ for the page
def as_json(b, now=None):
    now = now or timezone.now()
    left = int((b.ends_at - now).total_seconds()) if b.ends_at else None
    total = int((b.ends_at - (b.applied_at or b.starts_at or b.created)).total_seconds()) if b.ends_at else None
    return {"id": str(b.pk), "code": b.code, "name": b.name, "where": b.where, "place": str(b.router_id) if b.router_id else "box",
            "mac": b.mac, "address": b.address, "to_address": b.to_address, "server": b.server, "kind": b.kind,
            "kind_label": KIND_WORDS.get(b.kind, b.kind), "state": b.state, "state_label": b.get_state_display(),
            "source": b.source, "source_label": b.get_source_display(), "starts_at": b.starts_at.isoformat() if b.starts_at else None,
            "ends_at": b.ends_at.isoformat() if b.ends_at else None, "left": left, "total": total, "when": when_text(b),
            "hours": hours_text(b), "at_end": b.at_end, "error": b.error, "router_timer": b.router_timer,
            "by": (b.by.get_full_name() or b.by.username) if b.by_id else "", "note": b.note,
            "ended_at": b.ended_at.isoformat() if b.ended_at else None, "ended_reason": b.ended_reason,
            "ended_text": _short(b.ended_at) if b.ended_at else ""}
