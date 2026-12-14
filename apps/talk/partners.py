"""Calls and messages between boxes that are paired in Boxes together (team members and partner sites).

Every few minutes each box says hello to the others over the team wire (signed, encrypted): its site code and that
it takes calls. Calls then go box to box over the address they already share — the relay tunnel when they have one,
else their network address — and messages over the team wire itself."""
import ipaddress
import logging
import socket
from urllib.parse import urlparse

from django.utils import timezone

from .models import PartnerRoute, TalkSettings, TalkUser

log = logging.getLogger("ehs.talk")


def _ip(host):
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        try:
            return socket.gethostbyname(host)
        except OSError:
            return None


def _toward(ip):
    """This box's own address on the way to ip."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((ip, 5060))
        mine = s.getsockname()[0]
        s.close()
        return mine
    except OSError:
        return None


def addresses(peer):
    """(the partner's address for calls, ours as it sees us) — the relay tunnel first."""
    from apps.team.models import Tunnel
    from apps.team.wire import base
    t = Tunnel.objects.filter(peer=peer, state="up").first()
    if t:
        return t.theirs, t.mine
    host = urlparse(base(peer.url)).hostname if peer.url else None
    ip = _ip(host) if host else None
    return ip, (_toward(ip) if ip else None)


def hello_payload():
    st = TalkSettings.get()
    return {"site": st.site_code, "enabled": True, "numbers": TalkUser.objects.filter(enabled=True).count(),
            "support": st.SUPPORT}


def refresh():
    """Say hello to every paired box; keep the routes of those that answer with a site code."""
    from apps.core.modules import is_enabled
    if not (is_enabled("talk") and is_enabled("team")):
        return {"skipped": True}
    from apps.team import wire
    from apps.team.models import Peer
    st = TalkSettings.get()
    seen, out = set(), {"ok": 0, "away": 0, "clash": []}
    for peer in Peer.objects.filter(enabled=True).exclude(url=""):
        try:
            got = wire.call(peer, "talk/hello", hello_payload(), timeout=(3, 10))
        except wire.WireError:
            PartnerRoute.objects.filter(peer=peer).update(ok=False, checked_at=timezone.now())
            out["away"] += 1
            continue
        if not got or not got.get("enabled"):
            PartnerRoute.objects.filter(peer=peer).delete()
            continue
        theirs, mine = addresses(peer)
        if not theirs:
            continue
        code = str(got.get("site", ""))[:2]
        if code == st.site_code:
            out["clash"].append(peer.name)
        PartnerRoute.objects.update_or_create(peer=peer, defaults={
            "site_code": code, "address": theirs, "my_address": mine, "name": peer.name[:60], "ok": True,
            "checked_at": timezone.now(), "numbers": int(got.get("numbers") or 0)})
        seen.add(peer.pk)
        out["ok"] += 1
    return out


def on_hello(request, peer, data):
    """A paired box says hello (it may not be reachable from here: then remember where it came from)."""
    from apps.core.modules import is_enabled
    if not is_enabled("talk"):
        return {"enabled": False}
    code = str(data.get("site", ""))[:2]
    if code.isdigit() and len(code) == 2:
        theirs, mine = addresses(peer)
        if not theirs:
            theirs = request.META.get("REMOTE_ADDR")
            mine = _toward(theirs) if theirs else None
        if theirs:
            PartnerRoute.objects.update_or_create(peer=peer, defaults={
                "site_code": code, "address": theirs, "my_address": mine, "name": peer.name[:60], "ok": True,
                "checked_at": timezone.now(), "numbers": int(data.get("numbers") or 0)})
    return hello_payload()


def on_message(request, peer, data):
    from apps.core.modules import is_enabled
    if not is_enabled("talk"):
        return {"ok": False, "error": "off"}
    route = PartnerRoute.objects.filter(peer=peer).first()
    if route is None:
        return {"ok": False, "error": "say hello first"}
    from .messaging import receive_remote
    return receive_remote(route, data)
