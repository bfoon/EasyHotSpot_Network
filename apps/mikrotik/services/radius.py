"""EasyHotSpot's RADIUS server for MikroTik hotspots (UDP 1812 login, 1813 usage) and the requests the box
sends back to a router (UDP 3799: disconnect a user, change a user's speed or time).

Runs as its own service (`manage.py ehs_radius`, systemd ehs-radius) so a slow page never delays a login.
Only routers registered under MikroTik (by address) are answered; everything else is ignored and logged.
"""
import datetime
import logging
import socket
import socketserver
import threading

from django.db import close_old_connections as _close_old, connection
from django.utils import timezone

from apps.hotspot.models import Session

from . import brain
from . import radius_codec as rc
from . import stuck_queues
from ..models import MikroTik, RadiusEvent

def close_old_connections():
    """Fresh database connection for a long-running server thread — never inside an open transaction."""
    if not connection.in_atomic_block:
        _close_old()


log = logging.getLogger("ehs.radius")
INTERIM = 60          # the router reports usage every minute
KEEP_EVENTS = 500
KEEP_REFUSED = 3000


_written = [0]


def _event(router, kind, user="", mac="", ip="", ok=True, detail=""):
    try:
        RadiusEvent.objects.create(router=router, kind=kind, user=(user or "")[:64], mac=(mac or "")[:17],
                                   ip=(ip or "")[:15], ok=ok, detail=(detail or "")[:200])
        _written[0] += 1
        if _written[0] % 100 == 1:
            trim_events()
    except Exception:
        log.exception("radius event")


def trim_events(now=None):
    """The last few hundred conversations — and refused logins for a week (the newest KEEP_REFUSED), so "why was
    this code refused?" still shows the customer's tries when the shop asks the next day."""
    recent = list(RadiusEvent.objects.order_by("-created", "-pk").values_list("pk", flat=True)[:KEEP_EVENTS + 1])
    if len(recent) <= KEEP_EVENTS:
        return 0
    cut = RadiusEvent.objects.get(pk=recent[-1]).created
    week = (now or timezone.now()) - datetime.timedelta(days=7)
    keep = list(RadiusEvent.objects.filter(kind="auth", ok=False, created__gte=week)
                .order_by("-created").values_list("pk", flat=True)[:KEEP_REFUSED])
    return (RadiusEvent.objects.filter(created__lte=cut).exclude(pk__in=recent[:KEEP_EVENTS])
            .exclude(pk__in=keep).delete()[0])


def router_for(addr):
    """The router behind a packet: its registered address, or any address it has (learned over the API)."""
    hit = (MikroTik.objects.filter(enabled=True, mode="hotspot", nas_ip=addr).first()
           or MikroTik.objects.filter(enabled=True, mode="hotspot", host=addr).first())
    if hit:
        return hit
    for mt in MikroTik.objects.filter(enabled=True, mode="hotspot"):
        if addr in ((mt.setup or {}).get("addresses") or []):
            return mt
    return None


def identify(data, addr):
    """A packet from an address the box doesn't know: a router whose address just changed (DHCP)?  It is
    recognised by its own secret — a usage report or a Message-Authenticator only that router can sign — or,
    for a plain login request, by its name (the password then only decodes with that router's secret).
    The box then goes and proves the new address before using it for anything else (locate.hint)."""
    try:
        p = rc.decode(data)
    except rc.BadPacket:
        return None
    routers = list(MikroTik.objects.filter(enabled=True, mode="hotspot"))
    hit = None
    for mt in routers:
        secret = mt.radius_secret.encode()
        if p.code == rc.ACCOUNTING_REQUEST and rc.verify_request(p, secret):
            hit = mt
        elif rc.verify_message_authenticator(p, secret) is True:
            hit = mt
        if hit:
            break
    if hit is None and p.code == rc.ACCESS_REQUEST and rc.verify_message_authenticator(p, b"") is None:
        name = p.str(rc.NAS_IDENTIFIER) or ""
        same = [mt for mt in routers if name and mt.identity == name]
        hit = same[0] if len(same) == 1 else None
    if hit is None:
        return None
    from django.core.cache import cache
    if cache.add(f"mt:newaddr:{hit.pk}:{addr}", 1, 300):
        _event(hit, "auth" if p.code == rc.ACCESS_REQUEST else "acct", ip=addr, ok=True,
               detail=f"from a new address {addr} (was {hit.host}) — recognised by its secret; the box is checking it")
    from . import locate
    locate.hint(hit, addr, "its RADIUS packets")
    return hit


# ------------------------------------------------------------------ self-check
_MINE = ("radius.py", "radius_codec.py", "brain.py", "vouchers.py")


def build_id():
    """Fingerprint of the login code as it is on disk now.  The service computes it once at start, the web
    pages compute it fresh — when they differ, the service is still running code from before an update."""
    import hashlib
    import os
    h = hashlib.sha1()
    here = os.path.dirname(__file__)
    for f in _MINE:
        try:
            with open(os.path.join(here, f), "rb") as fh:
                h.update(fh.read())
        except OSError:
            pass
    return h.hexdigest()[:12]


BUILD = build_id()


def local_secret():
    import hashlib

    from django.conf import settings
    return hashlib.sha256(f"{settings.SECRET_KEY}:radius-self-check".encode()).hexdigest()[:32].encode()


def _status(p, addr):
    """Status-Server from the box itself: alive, which code it runs, how many routers it serves."""
    if addr not in ("127.0.0.1", "::1"):
        return None
    secret = local_secret()
    if rc.verify_message_authenticator(p, secret) is not True:
        return None
    n = MikroTik.objects.filter(enabled=True, mode="hotspot").count()
    return rc.reply(p, rc.ACCESS_ACCEPT, secret, attrs=[(rc.REPLY_MESSAGE, f"EHS {BUILD} {n}".encode())])


def selftest(port=1812, timeout=2.0):
    """Ask the box's own RADIUS service.  → {"ok", "ms", "build", "stale", "routers", "error"}"""
    import time
    secret = local_secret()
    data, req = rc.request(rc.STATUS_SERVER, secret)
    t = time.monotonic()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.sendto(data, ("127.0.0.1", port))
            got, _ = s.recvfrom(4096)
    except OSError as e:
        return {"ok": False, "error": "no answer" if isinstance(e, socket.timeout) else str(e)}
    ms = round((time.monotonic() - t) * 1000, 1)
    if not rc.verify_response(got, secret, req.authenticator):
        return {"ok": False, "error": "answered with a bad signature"}
    msg = rc.decode(got).str(rc.REPLY_MESSAGE) or ""
    parts = msg.split()
    build = parts[1] if len(parts) > 1 else ""
    return {"ok": True, "ms": ms, "build": build, "stale": bool(build) and build != build_id(),
            "routers": int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None}


# ------------------------------------------------------------------ handling
def handle(data, addr):
    """One datagram in → reply bytes (or None).  Pure enough to test without sockets."""
    close_old_connections()
    if len(data) >= 20 and data[0] == rc.STATUS_SERVER:
        try:
            return _status(rc.decode(data), addr)
        except rc.BadPacket:
            return None
    router = router_for(addr) or identify(data, addr)
    if not router:
        log.warning("RADIUS from unknown address %s ignored", addr)
        _event(None, "drop", ip=addr, ok=False, detail=f"from {addr}: not a MikroTik registered here")
        return None
    secret = router.radius_secret.encode()
    try:
        p = rc.decode(data)
    except rc.BadPacket as e:
        _event(router, "drop", ok=False, detail=f"damaged packet: {e}")
        return None
    if rc.verify_message_authenticator(p, secret) is False:
        _event(router, "drop", ok=False, detail="wrong secret (Message-Authenticator) — re-run Connect")
        return None
    MikroTik.objects.filter(pk=router.pk).update(last_radius=timezone.now())
    if p.code == rc.ACCESS_REQUEST:
        return _auth(router, p, secret)
    if p.code == rc.ACCOUNTING_REQUEST:
        if not rc.verify_request(p, secret):
            _event(router, "drop", ok=False, detail="wrong secret on usage report — re-run Connect")
            return None
        return _acct(router, p, secret)
    return None


def _auth(router, p, secret):
    user = p.str(rc.USER_NAME)
    mac = p.str(rc.CALLING_ID)
    ip = p.ip(rc.FRAMED_IP)
    try:
        clear = rc.pap_password(p, secret)
    except rc.BadPacket:
        clear = None

    def check(candidates):
        if candidates is None:                  # caller wants the clear password (members)
            return clear
        if clear is not None:
            return clear in candidates
        got = rc.chap_ok(p, candidates)
        if got is None:                         # no password at all (MAC login)
            return None
        return got is not False

    try:
        d = brain.authorize(router, user, mac, ip, check)
    except brain.Refuse as e:
        why = getattr(e, "why", "")
        _event(router, "auth", user, mac, ip, ok=False, detail=f"{e} — {why}" if why else str(e))
        return rc.reply(p, rc.ACCESS_REJECT, secret, attrs=[(rc.REPLY_MESSAGE, str(e).encode())])
    except Exception:
        log.exception("authorize")
        _event(router, "auth", user, mac, ip, ok=False, detail="server error — see the log")
        return rc.reply(p, rc.ACCESS_REJECT, secret, attrs=[(rc.REPLY_MESSAGE, b"Please try again.")])
    out = rc.Packet(rc.ACCESS_ACCEPT)
    if d["seconds"] is not None:
        out.add(rc.SESSION_TIMEOUT, max(1, int(d["seconds"])))
    if d.get("idle"):
        out.add(rc.IDLE_TIMEOUT, int(d["idle"]))
    out.add(rc.ACCT_INTERIM, INTERIM)
    rate = rc.mikrotik_rate(d["down"], d["up"])
    free = ""
    if rate:
        # A speed limit makes the router add a speed queue for the session. When it cannot (a queue of that name
        # stuck on it — "failed to add queue: already have such name"), it refuses the login after this yes: this
        # login then goes in without a speed limit until the router is restarted (stuck_queues.py).
        free = stuck_queues.without_speed_limit(router, user, mac)
        if not free:
            out.add_vsa(rc.MIKROTIK, rc.MT_RATE_LIMIT, rate)
    devices = port_limit(d)
    if devices:
        # The router's own limit for this login (Port-Limit overrides shared-users of its user profile). Without it a
        # MikroTik puts every login the box answers on its *default* user profile — shared-users=1 there — so a
        # member or code made for several devices got in on ONE: the second phone or laptop was refused
        # ("no more sessions are allowed for user"), or the login page just came back (TapTap K, 23 Dec 2026).
        # The box counts each plan's devices itself (brain.authorize); the router now allows the same number.
        out.add(rc.PORT_LIMIT, devices)
    _event(router, "auth", user, mac, ip, ok=True,
           detail=f"{d['label']}: {_human(d['seconds'])}"
           + (f", no speed limit — {free}" if free else (f", {rate}" if rate else ""))
           + (f", {devices} device{'s' if devices != 1 else ''}" if devices else "")
           + (" (returning device)" if d.get("returning") else ""))
    if rate and not free:
        stuck_queues.expect(router, user, mac)        # the router reports the start in a moment — or did not open it
    return rc.reply(p, rc.ACCESS_ACCEPT, secret, attrs=out.attrs, vsa=out.vsa)


PORT_LIMIT_MAX = 1000                     # "unlimited" plans (takeover.py brings shared-users=unlimited in as 1000)


def port_limit(d):
    """How many sessions the router may give this login at once: the plan's devices (None: no limit to send)."""
    try:
        n = int(d.get("devices") or 0)
    except (TypeError, ValueError):
        return None
    return max(1, min(n, PORT_LIMIT_MAX)) if n > 0 else None


def _acct(router, p, secret):
    status = {rc.START: "start", rc.STOP: "stop", rc.INTERIM: "interim"}.get(p.int(rc.ACCT_STATUS))
    if status is None:                           # Accounting-On / Off: the router (re)started
        n = Session.objects.filter(nas=router, status="active").update(status="ended", ended_at=timezone.now(),
                                                                         end_reason="router restarted")
        stuck_queues.forget(router)                    # a restart clears the speed queues it had left behind
        _event(router, "acct", ok=True, detail=f"router accounting on/off — {n} session(s) closed")
        return rc.reply(p, rc.ACCOUNTING_RESPONSE, secret)
    user, mac, ip = p.str(rc.USER_NAME), p.str(rc.CALLING_ID), p.ip(rc.FRAMED_IP)
    sid = p.str(rc.ACCT_SESSION_ID)
    up = rc.octets(p, rc.ACCT_IN_OCTETS, rc.ACCT_IN_GIGA)          # from the client = upload
    down = rc.octets(p, rc.ACCT_OUT_OCTETS, rc.ACCT_OUT_GIGA)
    cause = rc.TERMINATE.get(p.int(rc.ACCT_TERMINATE), "") if status == "stop" else ""
    if status in ("start", "interim"):
        stuck_queues.started(router, user, mac)       # the router opened the session the box let in
    try:
        s, reason = brain.account(router, status, sid, user, mac, ip, up, down, p.int(rc.ACCT_SESSION_TIME), cause)
    except Exception:
        log.exception("accounting")
        return rc.reply(p, rc.ACCOUNTING_RESPONSE, secret)     # never make the router retry forever
    if status != "interim":
        _event(router, "acct", user, mac, ip, ok=True,
               detail=f"{status}" + (f" — {cause}" if cause else "") + f" · {_bytes(up + down)}")
    if s and reason == "throttle":
        threading.Thread(target=coa, args=(s,), kwargs={"down_kbps": s.down_kbps, "up_kbps": s.up_kbps},
                         daemon=True).start()
    elif s and reason:
        threading.Thread(target=disconnect, args=(s, reason), daemon=True).start()
    return rc.reply(p, rc.ACCOUNTING_RESPONSE, secret)


# ------------------------------------------------------------------ box → router (port 3799)
def _send(router, code, attrs, vsa=(), timeout=2.0, tries=2):
    secret = router.radius_secret.encode()
    data, req = rc.request(code, secret, attrs=attrs, vsa=vsa)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        sk.settimeout(timeout)
        for _ in range(tries):
            try:
                sk.sendto(data, (router.host, 3799))
                ans, _ = sk.recvfrom(4096)
            except OSError:
                continue
            if len(ans) >= 20 and ans[1] == req.id and rc.verify_response(ans, secret, req.authenticator):
                return ans[0]
    return None


def _ident(s):
    attrs = [(rc.ACCT_SESSION_ID, s.nas_session_id.encode())]
    user = s.voucher.code if s.voucher else (s.member.username if s.member else s.mac)
    if user:
        attrs.append((rc.USER_NAME, user.encode()))
    if s.ip and s.ip != "0.0.0.0":
        attrs.append((rc.FRAMED_IP, socket.inet_aton(s.ip)))
    return attrs


def disconnect(session, reason="admin"):
    """Log a customer out on the router.  RADIUS Disconnect first; the API as a fallback."""
    close_old_connections()
    router = session.nas
    if not router:
        return False
    code = _send(router, rc.DISCONNECT_REQUEST, _ident(session))
    ok = code == rc.DISCONNECT_ACK
    if not ok:
        try:
            from .routeros import kick
            ok = kick(router, session.ip, session.mac)
        except Exception as e:
            log.warning("API kick on %s: %s", router, e)
    _event(router, "dm", session.label, session.mac, session.ip, ok=ok,
           detail=f"{reason}: " + ("logged out" if ok else "the router did not confirm"))
    if session.status == "active":
        Session.objects.filter(pk=session.pk, status="active").update(
            status="ended", ended_at=timezone.now(), end_reason=str(reason)[:40])
    return ok


def coa(session, down_kbps=None, up_kbps=None, seconds=None):
    """Change a live customer's speed or remaining time on the router (RADIUS CoA)."""
    close_old_connections()
    router = session.nas
    attrs, vsa = _ident(session), []
    if seconds is not None:
        attrs.append((rc.SESSION_TIMEOUT, int(max(1, seconds)).to_bytes(4, "big")))
    if down_kbps is not None or up_kbps is not None:
        rate = rc.mikrotik_rate(down_kbps or 0, up_kbps or 0) or "0/0"
        vsa.append((rc.MIKROTIK, rc.MT_RATE_LIMIT, rate.encode()))
    code = _send(router, rc.COA_REQUEST, attrs, vsa)
    ok = code == rc.COA_ACK
    _event(router, "coa", session.label, session.mac, session.ip, ok=ok,
           detail=("speed " + (rc.mikrotik_rate(down_kbps or 0, up_kbps or 0) or "plan") if down_kbps is not None else "")
           + (f" time {_human(seconds)}" if seconds is not None else "") + ("" if ok else " — router did not confirm"))
    return ok


# ------------------------------------------------------------------ server
class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        try:
            out = handle(data, self.client_address[0])
        except Exception:
            log.exception("RADIUS packet")
            out = None
        finally:
            # every packet runs in its own short thread: give its database connection back, or a busy site
            # (a usage report per customer per minute) piles up idle connections until PostgreSQL refuses more
            connection.close()
        if out:
            sock.sendto(out, self.client_address)


class _Server(socketserver.ThreadingUDPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(bind="0.0.0.0", auth_port=1812, acct_port=1813):
    servers = [_Server((bind, auth_port), _Handler), _Server((bind, acct_port), _Handler)]
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for t in threads:
        t.start()
    log.info("RADIUS on %s:%s/%s", bind, auth_port, acct_port)
    return servers


def _human(sec):
    if sec is None:
        return "no time limit"
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    return (f"{d}d " if d else "") + (f"{h}h " if h or d else "") + f"{r // 60}m"


def _bytes(n):
    for u in ("B", "kB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}"
        n /= 1024
    return f"{n:.1f} TB"
