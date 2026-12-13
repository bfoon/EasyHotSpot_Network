"""Partner boxes at other sites, through a relay — the team module's own tunnels.

Two boxes behind NAT (a 4G router, carrier NAT, no public address, no port forward) still reach each other:

    box A  ehs-p1a2b3c  10.252.x.1  <-- UDP -->  relay (TapTap, or your ehs-relay)  <-- UDP -->  ehs-p9f8e7d  10.252.x.2  box B

* Each partner pair gets a WireGuard link of its own, on both boxes: its own interface (ehs-p…), its own keys, one
  address each way, a port pair on the relay. Nothing to do with the phone app: its page, tunnel, network and relay
  settings are not touched, and the phone app module does not need to be on.
* The invite carries the other side's half (encrypted with the invite's code: read it out on the phone). The
  inviting box brings its end up at once and waits; the other box brings its end up, and the pairing runs through it.
* Inside: heartbeats, copies, codes asked live. The relay, TapTap included, only forwards WireGuard packets it
  cannot read or change. Each box lets a partner reach its box-to-box page and nothing else (firewall: ehs-p*).
* The relay is chosen in Boxes together › Tunnels & relay: the TapTap Network relay (this box's TapTap connection),
  your own ehs-relay, or none (partners that reach each other directly)."""
import base64
import datetime
import ipaddress
import json
import logging
import secrets
import time
from types import SimpleNamespace

from django.core.cache import cache
from django.utils import timezone

from . import wire

log = logging.getLogger("ehs.team")
PREFIX = "ehs-team+relay:"
INVITE_TTL = 900
POOL = ipaddress.IPv4Network("10.252.0.0/14")     # each pair: a /30 picked at random (one address per side)


class RelayUnavailable(wire.WireError):
    pass


def _ts():
    from .models import TeamSettings
    return TeamSettings.get()


def relay_settings(t=None):
    """What relayclient needs, from the team's own settings."""
    t = t or _ts()
    return SimpleNamespace(relay_mode=t.relay_mode, relay_url=t.relay_url, relay_secret=t.relay_secret,
                           relay_tenant=t.relay_tenant or "default")


def relay_name(t=None):
    t = t or _ts()
    return {"taptap": "the TapTap relay", "own": "your own relay"}.get(t.relay_mode, "no relay")


def available(t=None):
    """(True, which relay) when this box can invite through a relay, else (False, what to do)."""
    t = t or _ts()
    if t.relay_mode == "off":
        return False, "Choose a relay in Boxes together › Tunnels & relay."
    if t.relay_mode == "taptap":
        from apps.taptap.models import TapTapLink
        tl = TapTapLink.get()
        if not (tl.enabled and tl.token):
            return False, "Connect this box to TapTap first (or choose your own relay in Tunnels & relay)."
        return True, "TapTap relay"
    if not (t.relay_url and t.relay_secret):
        return False, "Give your relay's address and secret in Boxes together › Tunnels & relay."
    return True, "your relay"


def check(t=None):
    """Is the relay answering? → {'ok': bool, ...}."""
    from apps.link.services import relayclient
    return relayclient.health(relay_settings(t))


def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _taken():
    """Addresses this box already uses: its tunnels, the phone app's network."""
    from .models import Tunnel
    nets = [ipaddress.IPv4Network(f"{a}/30", strict=False)
            for row in Tunnel.objects.exclude(state="closed").values_list("mine", "theirs") for a in row]
    try:
        from apps.link.models import LinkSettings
        nets.append(LinkSettings.get().network)
    except Exception:
        pass
    return nets


def _pick_pair():
    taken = _taken()
    for _ in range(50):
        n = ipaddress.IPv4Network((int(POOL.network_address) + 4 * secrets.randbelow(POOL.num_addresses // 4), 30))
        if not any(n.overlaps(x) for x in taken):
            return str(n.network_address + 1), str(n.network_address + 2)
    raise RelayUnavailable("No free tunnel address: close some old tunnels in Tunnels & relay.")


def _iface():
    from .models import Tunnel
    for _ in range(20):
        name = "ehs-p" + secrets.token_hex(3)
        if not Tunnel.objects.filter(iface=name).exists():
            return name
    raise RelayUnavailable("could not name the tunnel")


def _up(tun):
    from agent import client as agent
    agent.call("link_partner_up", iface=tun.iface, private_key=tun.key, address=f"{tun.mine}/32", peer_key=tun.their_key,
               endpoint=tun.endpoint, allowed=f"{tun.theirs}/32", name=str(tun.peer or ""), timeout=90)


def _down(tun):
    from agent import client as agent
    try:
        agent.call("link_partner_down", iface=tun.iface, timeout=60)
    except Exception as e:
        log.warning("team: closing tunnel %s: %s", tun.iface, e)


def _endpoint(rel, port):
    return f"{rel.get('ip') or rel['host']}:{port}"


# ------------------------------------------------------------------ the inviting box
def invite(by="admin"):
    """→ (invite text without the code, code). This box's end of the tunnel comes up now and waits."""
    from agent import client as agent
    from apps.link.services import relayclient

    from .models import Tunnel
    t = _ts()
    ok, why = available(t)
    if not ok:
        raise RelayUnavailable(why)
    cleanup()
    mine, theirs = _pick_pair()
    me_k = agent.call("link_keypair")
    them_k = agent.call("link_keypair")
    device = f"team-{secrets.token_hex(6)}"
    try:
        rel = relayclient.allocate(device, relay_settings(t))
    except relayclient.RelayError as e:
        raise RelayUnavailable(f"The relay did not give a port pair: {e}.") from e
    rel["device"] = device
    tun = Tunnel(role="hub", iface=_iface(), mine=mine, theirs=theirs, their_key=them_k["public_key"], relay=rel,
                 endpoint=_endpoint(rel, rel["box_port"]))
    tun.key = me_k["private_key"]
    tun.save()
    try:
        _up(tun)
    except Exception as e:
        relayclient.release(device, relay_settings(t))
        tun.delete()
        raise RelayUnavailable(f"This box could not bring its end of the tunnel up: {e}") from e
    code = wire.invite_code()
    data = {"v": 2, "hub": t.label, "node": t.node_id, "k": me_k["public_key"], "e": _endpoint(rel, rel["phone_port"]),
            "a": f"{theirs}/32", "p": them_k["private_key"], "g": mine, "via": t.relay_mode}
    cache.set(f"team:invite:{code}", {"kind": "partner", "by": by, "relay": {"tunnel": str(tun.pk), "ip": theirs}}, INVITE_TTL)
    return PREFIX + _b64(wire.fernet(code).encrypt(json.dumps(data).encode())), code


def hub_paired(peer, inv):
    """The pairing came in through the tunnel: the tunnel is this partner's now."""
    from .models import Tunnel
    tun = Tunnel.objects.filter(pk=inv["relay"].get("tunnel")).first()
    if tun is None:
        return
    tun.peer, tun.state = peer, "up"
    tun.save()
    peer.via = "relay"
    peer.url = f"http://{tun.theirs}"
    peer.tunnel = {"side": "hub", "tunnel": str(tun.pk), "iface": tun.iface, "mine": tun.mine, "theirs": tun.theirs,
                   "relay": tun.endpoint, "kind": (tun.relay or {}).get("mode", "taptap")}
    peer.save()


def cleanup():
    """Invites nobody used: their tunnel ends and relay ports go after 20 minutes."""
    from .models import Tunnel
    old = timezone.now() - datetime.timedelta(minutes=20)
    for tun in Tunnel.objects.filter(state="invite", created__lt=old):
        close(tun)
        tun.delete()


# ------------------------------------------------------------------ the joining box
def is_relay_invite(text):
    return (text or "").strip().startswith(PREFIX)


def parse(text, code=""):
    """→ (tunnel data, code) — the code typed apart, or at the end of the invite."""
    body = (text or "").strip()[len(PREFIX):]
    blob, _, tail = body.partition("#")
    code = wire.norm_code(code or tail)
    if not code:
        raise wire.WireError("This invite needs its code (XXXX-XXXX-XXXX): the other site reads it to you.")
    try:
        data = json.loads(wire.fernet(code).decrypt(_unb64(blob.strip())))
    except Exception as e:
        raise wire.WireError("The code does not open this invite: check it with the other site (or make a new one).") from e
    return data, code


def join(text, code=""):
    """Bring up this box's end, then pair through it. → Peer."""
    from .models import Tunnel
    from .views import pair_with
    data, code = parse(text, code)
    mine, theirs = data["a"].split("/")[0], data["g"]
    pair = ipaddress.IPv4Network(f"{theirs}/30", strict=False)
    if any(pair.overlaps(x) for x in _taken()):
        raise wire.WireError("That invite's tunnel addresses are already used on this box: ask for a new invite.")
    tun = Tunnel(role="joiner", iface=_iface(), mine=mine, theirs=theirs, their_key=data["k"],
                 relay={"host": data["e"].rsplit(":", 1)[0], "mode": data.get("via", "taptap")}, endpoint=data["e"])
    tun.key = data["p"]
    tun.save()
    try:
        _up(tun)
    except Exception as e:
        tun.delete()
        raise wire.WireError(f"This box could not bring its end of the tunnel up: {e}") from e
    hub = f"http://{theirs}"
    peer, err = None, None
    for _ in range(8):                              # the first packets make the WireGuard handshake through the relay
        try:
            peer = pair_with(hub, code, my_url=f"http://{mine}")
            break
        except wire.WireError as e:
            err = e
            if "refused" in str(e) and "code" in str(e):
                break
            time.sleep(3)
    if peer is None:
        _down(tun)
        tun.delete()
        raise wire.WireError(f"The tunnel through the relay did not answer: {err}. Is the other box online, and is "
                             "the invite less than 15 minutes old?")
    tun.peer, tun.state = peer, "up"
    tun.save()
    peer.via = "relay"
    peer.url = hub
    peer.tunnel = {"side": "joiner", "tunnel": str(tun.pk), "iface": tun.iface, "mine": mine, "theirs": theirs,
                   "relay": data["e"], "kind": data.get("via", "taptap")}
    peer.save()
    return peer


# ------------------------------------------------------------------ both sides
def close(tun):
    """End a tunnel: its interface goes, and (on the inviting side) its relay ports."""
    _down(tun)
    rel = tun.relay or {}
    if tun.role == "hub" and rel.get("device"):
        try:
            from apps.link.services import relayclient
            relayclient.release(rel["device"], relay_settings())
        except Exception as e:
            log.info("team: releasing relay ports of %s: %s", tun.iface, e)
    if tun.pk and tun.state != "closed":
        type(tun).objects.filter(pk=tun.pk).update(state="closed")
        tun.state = "closed"


def teardown(peer):
    """Unpaired: every tunnel to it closes."""
    from .models import Tunnel
    for tun in Tunnel.objects.filter(peer=peer).exclude(state="closed"):
        close(tun)


def statuses():
    """{iface: {handshake, rx, tx, endpoint}} — what WireGuard says (10 s cache)."""
    st = cache.get("team:partner-tunnels")
    if st is None:
        try:
            from agent import client as agent
            st = (agent.call("link_partner_status", timeout=5) or {}).get("tunnels", {})
        except Exception:
            st = {}
        cache.set("team:partner-tunnels", st, 10)
    return st


def health(peer):
    """{'handshake': seconds ago or None, 'relay': 'host:port', 'kind': 'TapTap relay'} for the page."""
    t = peer.tunnel or {}
    out = {"relay": t.get("relay", ""), "kind": "TapTap relay" if t.get("kind", "taptap") == "taptap" else "your relay",
           "handshake": None, "mine": t.get("mine"), "theirs": t.get("theirs")}
    hs = (statuses().get(t.get("iface")) or {}).get("handshake")
    if hs:
        out["handshake"] = max(0, int(time.time()) - int(hs))
    return out
