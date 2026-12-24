"""The box never locks a TP-Link out. Every login to a router goes through check() first, and its answer through
failed() or ok().

TP-Link routers count wrong passwords (10 on most Archers) and then lock their login for a while: the router's own
page, Tether and the box alike. A box that keeps a wrong password and tries it every few minutes, from more than one
place (the schedule, a scan, a button, the terminal), locks the router within the hour. So:

- A login a router refused is not sent to it again by the box: not by the schedule, a scan, a button or the
  terminal. It goes again only when the password is changed (on its page, the fleet's Settings or `ehs tplink
  password`), or when a person presses "Try this password once more" (`--force`).
- After the router says it is locked, no login before the time it gave (2 hours when it gave none). Restarting the
  router unlocks it; then "It was restarted" (`ehs tplink unlock WHO`) lets the box try once.
- The schedule, scans and terminal rules try a new password once at most, wait an hour after a failed login, and
  never spend the last tries the router has left (RESERVE): those are for a person.
- At most HOUR_MAX failed logins an hour on one router, whoever presses, and never its last try.

- A login goes only to the router it is meant for. When several TP-Links say they have the same address (most
  often their factory 192.168.0.1), the box can't tell which one answers, so it logs in to none of them (until the
  box's own ARP shows that this one is the one answering). After a login, the router's own MAC must match.

What the box knows sits on the router's row (TPLinkRouter.guard): the time of the lock, a keyed fingerprint of the
refused login (never the password), the tries the router said were left, and the box's own failed tries.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from django.utils import timezone

from .luci import Busy, Guarded, Locked, LoginRefused

RESERVE = 3                       # the router's last tries: only a person spends them, one at a time
HOUR_MAX = 3                      # failed logins an hour on one router, whoever presses
LOCK_DEFAULT = timedelta(hours=2)
LOCK_MIN = timedelta(minutes=30)  # a "remainTime" can be seconds or minutes, by firmware: never wait less than this
SHARED_FOR = timedelta(days=2)    # rows seen this recently with the same address share it


def _where(tp):
    """The address a login to tp goes to (several rows can end up at one)."""
    if tp.reach == "relay" and tp.router_id and tp.relay_port:
        return f"{tp.router_id}:{tp.relay_port}"
    return tp.ip or tp.mac


def fingerprint(tp, user, pw, by="where"):
    """Which login this was, keyed with the box's secret: equal logins match, the password can't be read back."""
    from django.utils.crypto import salted_hmac
    key = _where(tp) if by == "where" else tp.mac
    return salted_hmac("ehs.tplink.guard", f"{key}\0{user}\0{pw}").hexdigest()[:24]


def near(a, b):
    """Two MACs of one router (a TP-Link's LAN, WAN and Wi-Fi MACs sit a few apart)."""
    def parse(m):
        h = (m or "").lower().replace("-", ":").replace(".", "")
        parts = h.split(":") if ":" in h else [h[i:i + 2] for i in range(0, len(h), 2)]
        try:
            return [int(x, 16) for x in parts] if len(parts) == 6 else None
        except ValueError:
            return None
    x, y = parse(a), parse(b)
    if not x or not y:
        return False
    if x[:3] != y[:3] and (x[0] & ~2, x[1:3]) != (y[0] & ~2, y[1:3]):
        return False
    return abs(int.from_bytes(bytes(x[3:]), "big") - int.from_bytes(bytes(y[3:]), "big")) <= 16


def sharing(tp, now=None):
    """The other TP-Links seen lately at the address a login to tp would go to. The box can't tell them apart."""
    if not tp.pk or not tp.ip:
        return []
    from ...models import TPLinkRouter
    qs = TPLinkRouter.objects.filter(ip=tp.ip, last_seen__gte=(now or timezone.now()) - SHARED_FOR).exclude(pk=tp.pk)
    if tp.reach == "relay" and tp.relay_port:
        qs = qs.filter(router_id=tp.router_id)            # through its MikroTik: only that MikroTik's network counts
    return [o for o in qs if not near(o.mac, tp.mac)]     # its own other MACs (LAN, WAN) are no clash


def answers_here(tp):
    """The box's own ARP showed this router at its address at the last look (so the box knows who answers)."""
    return tp.reach == "direct" and near((tp.info or {}).get("box_sees", ""), tp.mac)


def shared_text(tp, others):
    return (f"{len(others) + 1} TP-Links say they are {tp.ip} (most likely their factory address). The box can't tell "
            "which one answers, so it logs in to none of them. Give each its own address: Access Point mode with its "
            "address from the MikroTik, or a different one each.")[:300]


def _when(v):
    if not v:
        return None
    try:
        t = datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return t if timezone.is_aware(t) else timezone.make_aware(t)


def _hhmm(t):
    return timezone.localtime(t).strftime("%H:%M")


def _ago(t, now):
    mins = int((now - t).total_seconds() // 60)
    if mins < 1:
        return "just now"
    if mins < 90:
        return f"{mins} min ago"
    return f"at {timezone.localtime(t).strftime('%d %b %H:%M')}"


def locked_until(tp, now=None):
    t = _when((tp.guard or {}).get("locked_until"))
    return t if t and t > (now or timezone.now()) else None


def recent_failures(tp, now=None, within=timedelta(hours=1)):
    now = now or timezone.now()
    return [t for t in (_when(x) for x in (tp.guard or {}).get("tries", [])) if t and now - t < within]


def check(tp, user, pw, auto=False, force=False, now=None):
    """Raise Guarded when this login could cost the router a try it can't spare. auto: the schedule or a scan."""
    now = now or timezone.now()
    others = sharing(tp, now)
    if others and not answers_here(tp):
        raise Guarded(shared_text(tp, others))
    g = tp.guard or {}
    until = locked_until(tp, now)
    if until:
        raise Guarded(f"Its login is locked until about {_hhmm(until)} (too many wrong passwords). The box won't try "
                      "before then. To unlock it now: pull its power for ten seconds, then press \"It was restarted\".")
    refused = g.get("refused") in (fingerprint(tp, user, pw), fingerprint(tp, user, pw, by="mac"))
    at = _when(g.get("refused_at")) or now
    if refused and (auto or not force):
        raise Guarded(f"It refused this login {_ago(at, now)}. The box won't send it again — each wrong try brings "
                      "it closer to locking. Set the right one (its own page, or the fleet's Settings), or press "
                      "\"Try this password once more\".")
    left = g.get("left")
    fails = recent_failures(tp, now)
    if left is not None and left <= 1:
        raise Guarded("It has only its last login try left. The box leaves that one to you: log in on its own page once "
                      "with the right password (or restart it, which resets the count), then press \"It was restarted\".")
    if len(fails) >= HOUR_MAX:
        nxt = min(fails) + timedelta(hours=1)
        raise Guarded(f"{len(fails)} logins failed here in the last hour. The box waits until {_hhmm(nxt)} before "
                      "it tries again, so the router doesn't lock.")
    if auto and (len(fails) >= HOUR_MAX - 1 or (left is not None and left <= RESERVE)):
        raise Guarded(f"Logins failed here lately{f' and it has {left} tries left' if left is not None else ''}: the box "
                      "leaves the next try to a person (Read it again).")


def failed(tp, user, pw, e, now=None):
    """The router said no to a login: remember what it said (the caller saves tp). Returns e."""
    now = now or timezone.now()
    g = dict(tp.guard or {})
    if isinstance(e, (Guarded, Busy)) or not isinstance(e, (LoginRefused, Locked)) and not getattr(e, "tried", False):
        return e                       # no try was spent (it held back, someone else is in, or it didn't answer)
    keep = [x for x in g.get("tries", []) if (_when(x) or now) > now - timedelta(days=1)]
    g["tries"] = (keep + [now.isoformat(timespec="seconds")])[-12:]
    if e.left is not None:
        g["left"] = e.left
    if e.failures is not None:
        g["failures"] = e.failures
    if isinstance(e, Locked):
        wait = LOCK_DEFAULT
        if e.remain:
            wait = max(timedelta(seconds=e.remain), LOCK_MIN)
        g["locked_until"] = (now + wait).isoformat(timespec="seconds")
        g["left"] = 0
    if not isinstance(e, Locked):      # a lock says nothing about this password; any other "no" counts against it
        g["refused"] = fingerprint(tp, user, pw)
        g["refused_at"] = now.isoformat(timespec="seconds")
    tp.guard = g
    return e


def ok(tp):
    """It let the box in: the router's count starts again from nothing."""
    tp.guard = {}


def restarted(tp):
    """The owner restarted it (that unlocks a TP-Link and resets its count): one more try is allowed."""
    g = dict(tp.guard or {})
    for k in ("locked_until", "left", "failures", "tries", "refused", "refused_at"):
        g.pop(k, None)
    g["restarted_at"] = timezone.now().isoformat(timespec="seconds")
    tp.guard = g


def summary(tp, now=None):
    """For the router's page: {"locked": until, "refused": when, "left": n, "fails": n} — empty when all is well."""
    now = now or timezone.now()
    g = tp.guard or {}
    out = {}
    until = locked_until(tp, now)
    if until:
        out["locked"] = until
    if g.get("refused"):
        out["refused"] = _when(g.get("refused_at"))
    if g.get("left") is not None:
        out["left"] = g["left"]
    fails = recent_failures(tp, now)
    if fails:
        out["fails"] = len(fails)
    return out
