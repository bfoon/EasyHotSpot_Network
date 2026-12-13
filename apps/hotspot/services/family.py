"""Family plans — a membership for a family, not for the whole town.

A member's username and password get passed around; every friend who uses it anywhere on your Wi-Fi is a voucher
not sold. A *family plan* keeps the membership with the family:

    seats        one per device (the plan's max devices). A device takes a free seat at its first login; when all
                 seats are taken a new device may replace the one unused for longest, at most once every
                 `seat_swap_days` (a lost phone, a new laptop) — handing the password around no longer works. A seat
                 that was not seen for 21 days frees itself. An admin can pin, rename or free seats.
    home         where the member is registered: a MikroTik router, or a network of this box (learned at the first
                 login when not set). At home the plan works as usual.
    away data    `away_mb` usable anywhere else on your Wi-Fi, refilled every `away_every_days`.
    used up      once the away data is used, until it refills:
                   · away from home: refused ("buy a voucher to browse here"),
                   · at home: only `home_share` % of the seats keep working — the devices that use the most data at
                     home (the family itself; a friend who got the password uses it away). The others are offered
                     vouchers like any customer. Open sessions are cut at the moment the away data runs out.

The same rules apply on this box's own portal and to every MikroTik login through its RADIUS (brain.py), and usage
is counted per seat, at home and away, so the member's page shows who uses what and where.
"""
import datetime
import math

from django.utils import timezone

from .wifilock import norm_mac

MB = 1024 * 1024
STALE_DAYS = 21
LOG = 20


class Refused(Exception):
    pass


def on(m):
    return bool(m is not None and getattr(m.plan, "family", False))


# ------------------------------------------------------------------ places
def place_of_network(network):
    return f"net:{network.pk}" if network is not None else "box"


def place_of_router(router):
    return f"mt:{router.pk}" if router is not None else "box"


def is_home(m, place):
    h = m.home or ""
    if not h:
        return True
    if h == "box":
        return place == "box" or place.startswith("net:")
    return h == place


def place_name(place):
    if not place:
        return "their first login's Wi-Fi"
    if place == "box":
        return "this box's Wi-Fi"
    kind, _, pk = place.partition(":")
    try:
        if kind == "mt":
            from apps.mikrotik.models import MikroTik
            mt = MikroTik.objects.filter(pk=pk).first()
            return f"the {mt.name} Wi-Fi" if mt else "their router's Wi-Fi"
        if kind == "net":
            from apps.network.models import Network
            n = Network.objects.filter(pk=pk).first()
            return f"the {n.name} Wi-Fi" if n else "their home Wi-Fi"
    except Exception:
        pass
    return "their home Wi-Fi"


def home_choices():
    """[(value, label)] for the member's page."""
    out = [("", "Learn it at the next login"), ("box", "Any network of this box")]
    try:
        from apps.network.models import Network
        out += [(f"net:{n.pk}", f"{n.name} (this box)") for n in Network.objects.filter(zone="hotspot").order_by("name")]
    except Exception:
        pass
    try:
        from apps.mikrotik.models import MikroTik
        out += [(f"mt:{mt.pk}", f"{mt.name} (MikroTik)") for mt in MikroTik.objects.filter(mode="hotspot").order_by("name")]
    except Exception:
        pass
    return out


# ------------------------------------------------------------------ away data
def refresh(m, now=None):
    """Refill the away data when its period is over. Returns True when it changed (caller saves)."""
    now = now or timezone.now()
    days = max(1, m.plan.away_every_days or 30)
    if m.away_since is None:
        m.away_since = now
        return True
    if now >= m.away_since + datetime.timedelta(days=days):
        periods = int((now - m.away_since).total_seconds() // (days * 86400))
        m.away_since = m.away_since + datetime.timedelta(days=days * periods)
        m.away_bytes = 0
        for s in m.seats or []:
            s["away"] = 0
        _log(m, "refill", "", "away data refilled")
        return True
    return False


def away_left(m):
    if not m.plan.away_mb:
        return None
    return max(0, m.plan.away_mb * MB - (m.away_bytes or 0))


def away_out(m):
    return m.plan.away_mb > 0 and away_left(m) == 0


def refills_at(m):
    if not m.away_since:
        return None
    return m.away_since + datetime.timedelta(days=max(1, m.plan.away_every_days or 30))


# ------------------------------------------------------------------ seats
def keep_count(m):
    """How many devices keep working (at home) once the away data is used up."""
    n = max(1, m.plan.max_devices or 1)
    return max(1, min(n, int(n * (m.plan.home_share or 0) / 100 + 0.5)))


def ranked(m):
    """Seats, the family first: pinned, then most data at home, then the oldest."""
    return sorted(m.seats or [], key=lambda s: (not s.get("pin"), -(s.get("home") or 0), s.get("added") or ""))


def kept(m):
    return [s["mac"] for s in ranked(m)[:keep_count(m)]]


def seat(m, mac):
    return next((s for s in m.seats or [] if s.get("mac") == mac), None)


def _name(s):
    return s.get("name") or s.get("host") or s.get("mac", "")[-8:]


def _log(m, kind, mac, text, where=""):
    m.family_log = ([{"at": timezone.now().isoformat(timespec="seconds"), "kind": kind, "mac": mac, "text": text[:160],
                      "where": where[:60]}] + list(m.family_log or []))[:LOG]


def next_swap(m, now=None):
    if not m.plan.seat_swap_days:
        return None
    if not m.seat_changed_at:
        return now or timezone.now()
    return m.seat_changed_at + datetime.timedelta(days=m.plan.seat_swap_days)


def _take_seat(m, mac, host, now, where, online_macs):
    """A device not registered yet: a free seat, a stale one, or (once in a while) the one unused for longest."""
    seats = list(m.seats or [])
    entry = {"mac": mac, "name": "", "host": (host or "")[:40], "added": now.isoformat(timespec="seconds"),
             "last": now.isoformat(timespec="seconds"), "home": 0, "away": 0, "pin": False}
    if len(seats) < max(1, m.plan.max_devices or 1):
        m.seats = seats + [entry]
        _log(m, "seat", mac, f"new device registered{' (' + host + ')' if host else ''}", where)
        return True
    free = [s for s in seats if not s.get("pin") and s["mac"] not in online_macs]
    stale_cut = (now - datetime.timedelta(days=STALE_DAYS)).isoformat()
    stale = sorted([s for s in free if (s.get("last") or "") < stale_cut], key=lambda s: s.get("last") or "")
    swap = None
    if stale:
        swap = stale[0]
        why = f"replaced {_name(swap)}, not seen for {STALE_DAYS} days"
    else:
        ns = next_swap(m, now)
        if ns is not None and ns <= now and free:
            swap = sorted(free, key=lambda s: s.get("last") or "")[0]
            why = f"replaced {_name(swap)} (one change every {m.plan.seat_swap_days} days)"
            m.seat_changed_at = now
    if swap is None:
        return False
    m.seats = [entry if s is swap else s for s in seats]
    _log(m, "swap", mac, why, where)
    return True


# ------------------------------------------------------------------ at login
def admit(m, place, mac, where="", host="", online_macs=(), now=None):
    """Raises Refused(message) or returns the seat; the member is saved when something changed."""
    if not on(m):
        return None
    now = now or timezone.now()
    mac = norm_mac(mac)
    fields = set()
    if refresh(m, now):
        fields |= {"away_since", "away_bytes", "seats", "family_log"}
    if not m.home and place:
        m.home = place
        _log(m, "home", mac, f"home set to {place_name(place)} (first login)", where)
        fields |= {"home", "family_log"}
    home = is_home(m, place)
    try:
        if not mac:
            if not home and away_out(m):       # no MAC to check a seat with: away rules still apply
                raise Refused(_away_message(m))
            return None
        s = seat(m, mac)
        if s is None:
            if not _take_seat(m, mac, host, now, where, set(online_macs)):
                names = ", ".join(_name(x) for x in m.seats[:6])
                ns = next_swap(m, now)
                when = (f" A device can be changed on {timezone.localtime(ns):%d %b}." if ns and ns > now
                        else " Only the account's admin can free a seat.")
                raise Refused(f"All {len(m.seats)} devices of this family membership are registered ({names}).{when} "
                              "Buy a voucher to browse on this device.")
            fields |= {"seats", "family_log", "seat_changed_at"}
            s = seat(m, mac)
        if not home and away_out(m):
            raise Refused(_away_message(m))
        if away_out(m) and mac not in kept(m):
            raise Refused(_home_message(m))
        s["last"] = now.isoformat(timespec="seconds")
        if host and not s.get("host"):
            s["host"] = host[:40]
        fields.add("seats")
        return s
    except Refused as e:
        _log(m, "refused", mac, str(e).split(".")[0], where)
        fields.add("family_log")
        raise
    finally:
        if fields:
            type(m).objects.filter(pk=m.pk).update(**{f: getattr(m, f) for f in fields})


def _until(m):
    r = refills_at(m)
    return f" until {timezone.localtime(r):%d %b}" if r else ""


def _away_message(m):
    return (f"This family membership's away data ({m.plan.away_mb} MB) is used up{_until(m)}: it works at "
            f"{place_name(m.home)} only. Buy a voucher to browse here.")


def _home_message(m):
    k = keep_count(m)
    names = ", ".join(_name(s) for s in ranked(m)[:k])
    return (f"The away data is used up{_until(m)}, so {k} of the family's {len(m.seats)} devices keep going, at home: "
            f"{names}. Buy a voucher for this device.")


# ------------------------------------------------------------------ usage
def count(m, mac, place, delta, now=None):
    """Charge `delta` bytes to the seat, at home or away; → the reason to end the session now, or None.
    The caller holds the member locked and saves `FIELDS`."""
    if not on(m):
        return None
    now = now or timezone.now()
    refresh(m, now)
    mac = norm_mac(mac)
    home = is_home(m, place)
    s = seat(m, mac) if mac else None
    if delta:
        if s is not None:
            s["home" if home else "away"] = (s.get("home" if home else "away") or 0) + delta
            s["last"] = now.isoformat(timespec="seconds")
        if not home:
            was_out = away_out(m)
            m.away_bytes = (m.away_bytes or 0) + delta
            if not was_out and away_out(m):
                _log(m, "away-out", mac, f"away data ({m.plan.away_mb} MB) used up")
    if away_out(m):
        if not home:
            return "away data finished"
        if mac and mac not in kept(m):
            return "family: home devices only"
    return None


FIELDS = ["seats", "away_bytes", "away_since", "family_log"]


def place_of_session(s):
    if s.nas_id:
        return f"mt:{s.nas_id}"
    return place_of_network(s.network) if s.network_id else "box"


# ------------------------------------------------------------------ is it being shared?
def sharing(m, now=None):
    """A score 0–100 and the reasons, from what the box saw. High = probably shared beyond the family."""
    now = now or timezone.now()
    log = m.family_log or []
    week = (now - datetime.timedelta(days=7)).isoformat()
    refused = [x for x in log if x.get("kind") == "refused" and x.get("at", "") >= week]
    swaps = [x for x in log if x.get("kind") == "swap" and x.get("at", "") >= week]
    seats = m.seats or []
    home = sum(s.get("home") or 0 for s in seats)
    away = sum(s.get("away") or 0 for s in seats)
    places = {x.get("where") for x in log if x.get("where")}
    reasons, score = [], 0
    if refused:
        devs = len({x.get("mac") for x in refused})
        score += min(45, 12 * devs)
        reasons.append(f"{devs} unregistered device{'s' if devs != 1 else ''} tried to use it this week")
    if swaps:
        score += min(20, 10 * len(swaps))
        reasons.append(f"{len(swaps)} device change{'s' if len(swaps) != 1 else ''} this week")
    if home + away > 50 * MB:
        share = away / (home + away)
        if share > 0.4:
            score += int(min(30, (share - 0.4) * 75))
            reasons.append(f"{int(share * 100)}% of its data is used away from home")
    if len(places) >= 3:
        score += min(15, 5 * (len(places) - 2))
        reasons.append(f"seen at {len(places)} places")
    return min(100, score), reasons
