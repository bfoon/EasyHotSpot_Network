"""Partner boxes at other sites, through the TapTap relay — the same relay the phone app uses.

Two boxes behind NAT (a 4G router, carrier NAT, no public address, no port forward) still reach each other:

    the box with the relay ("hub")         the other box ("joiner")
    ehs-link (its phone tunnel)  <-- UDP -->  TapTap relay  <-- UDP -->  ehs-p<id> (a tunnel of its own)
    10.250.n.1                                                            10.250.n.x  (an address in the hub's tunnel)

* The hub's invite makes the joiner one more "phone" of its tunnel: a key pair, an address and a relay port pair
  (System › Phone app lists it as "Partner box: …"). The invite carries that, encrypted with the invite's code.
* The joiner brings up ehs-p<id>: it reaches *only* the hub box (one address), and keeps the relay path open.
  Then the pairing runs through the tunnel, and from then on everything (heartbeats, copies, codes asked live)
  travels inside WireGuard: the relay, TapTap included, only ever forwards ciphertext.
* Each side lets the other reach its box-to-box page and nothing else: the hub's firewall keeps partner boxes
  off its office network and off SSH, the joiner's tunnel carries one address.

Read the code to the other site on the phone and send the invite by message: the invite is useless without it."""
import base64
import datetime
import json
import logging
import time

from django.core.cache import cache
from django.utils import timezone

from . import wire

log = logging.getLogger("ehs.team")
PREFIX = "ehs-team+relay:"
PLATFORM = "ehs-partner"
INVITE_NAME = "Partner box (invite not used yet)"
INVITE_TTL = 900


class RelayUnavailable(wire.WireError):
    pass


def available():
    """(True, how) when this box can invite through a relay, else (False, what to do)."""
    from apps.core.modules import is_enabled
    if not is_enabled("link"):
        return False, "Turn on the phone app (System › Modules › Phone app & tunnel): partners use its relay."
    from apps.link.models import LinkSettings
    s = LinkSettings.get()
    if s.relay_mode == "off":
        return False, "Choose a relay in System › Phone app (TapTap Network relay, or your own)."
    if s.relay_mode == "taptap":
        from apps.taptap.models import TapTapLink
        t = TapTapLink.get()
        if not (t.enabled and t.token):
            return False, "Connect this box to TapTap first: the TapTap relay is for boxes in a TapTap account."
        return True, "TapTap relay"
    return True, "your own relay"


def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ------------------------------------------------------------------ the hub: an invite that carries a tunnel
def invite(by="admin"):
    """→ (invite text without the code, code). Makes the partner's tunnel device now; unused, it goes in 20 min."""
    from apps.link.models import LinkDevice, LinkSettings
    from apps.link.services import tunnel

    from .models import TeamSettings
    ok, why = available()
    if not ok:
        raise RelayUnavailable(why)
    cleanup()
    t = TeamSettings.get()
    d = tunnel.pair(INVITE_NAME, None, role="viewer")
    LinkDevice.objects.filter(pk=d.pk).update(platform=PLATFORM)
    rel = d.relay or {}
    if not (rel.get("host") and rel.get("phone_port")):
        tunnel.revoke(d)
        raise RelayUnavailable("The relay gave this box no ports. Check System › Phone app › relay (is TapTap reachable?).")
    sec = tunnel.secret(d)
    s = LinkSettings.get()
    code = wire.invite_code()
    data = {"v": 1, "hub": t.label, "node": t.node_id, "k": s.box_public_key, "e": f"{rel['host']}:{rel['phone_port']}",
            "a": f"{d.ip}/32", "p": sec["private_key"], "g": s.box_ip, "via": rel.get("mode", "taptap")}
    cache.set(f"team:invite:{code}", {"kind": "partner", "by": by, "relay": {"device": str(d.pk), "ip": d.ip}},
              INVITE_TTL)
    return PREFIX + _b64(wire.fernet(code).encrypt(json.dumps(data).encode())), code


def hub_paired(peer, inv):
    """The pairing came in through the tunnel: the device is this partner's now."""
    from apps.link.models import LinkDevice, LinkSettings
    from apps.link.services import tunnel
    r = inv["relay"]
    d = LinkDevice.objects.filter(pk=r["device"]).first()
    if d is None:
        return
    LinkDevice.objects.filter(pk=d.pk).update(name=f"Partner box: {peer.name}"[:80])
    tunnel.finish_pairing(d)
    peer.via = "relay"
    peer.url = f"http://{d.ip}"
    peer.tunnel = {"side": "hub", "device": str(d.pk), "theirs": d.ip, "mine": LinkSettings.get().box_ip,
                   "relay": f"{(d.relay or {}).get('host', '')}:{(d.relay or {}).get('box_port', '')}"}
    peer.save()
    from apps.core.models import ApplianceSettings
    ApplianceSettings.objects.update(config_dirty=True)       # the firewall narrows this address to the box-to-box page


def cleanup():
    """Invites nobody used: their tunnel devices and relay ports go after 20 minutes."""
    from apps.link.models import LinkDevice
    from apps.link.services import tunnel
    old = timezone.now() - datetime.timedelta(minutes=20)
    for d in LinkDevice.objects.filter(platform=PLATFORM, name=INVITE_NAME, revoked=False, created__lt=old):
        try:
            tunnel.revoke(d)
        except Exception as e:
            log.info("team: unused partner invite %s: %s", d.pk, e)


# ------------------------------------------------------------------ the joiner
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


def iface_for(node):
    return "ehs-p" + "".join(ch for ch in (node or "") if ch in "0123456789abcdef")[:6].ljust(6, "0")


def join(text, code=""):
    """Bring up the tunnel to the hub, then pair through it. → Peer."""
    from agent import client as agent

    from .views import pair_with
    data, code = parse(text, code)
    _check_networks(data)
    iface = iface_for(data["node"])
    agent.call("link_partner_up", iface=iface, private_key=data["p"], address=data["a"], peer_key=data["k"],
               endpoint=data["e"], allowed=f"{data['g']}/32", name=data.get("hub", ""), timeout=90)
    mine = data["a"].split("/")[0]
    hub = f"http://{data['g']}"
    err = None
    for _ in range(8):                              # the first packets make the WireGuard handshake through the relay
        try:
            peer = pair_with(hub, code, my_url=f"http://{mine}")
            break
        except wire.WireError as e:
            err = e
            if "refused" in str(e) and "code" in str(e):
                break
            time.sleep(3)
    else:
        peer = None
    if peer is None:
        agent.call("link_partner_down", iface=iface, timeout=60)
        raise wire.WireError(f"The tunnel through the relay did not answer: {err}. Is the other box online, and is "
                             "the invite less than 15 minutes old?")
    peer.via = "relay"
    peer.url = hub
    peer.tunnel = {"side": "joiner", "iface": iface, "mine": mine, "theirs": data["g"], "relay": data["e"],
                   "kind": data.get("via", "taptap")}
    peer.save()
    return peer


def _check_networks(data):
    """The hub's tunnel network must not be this box's own phone tunnel network."""
    import ipaddress
    try:
        from apps.link.models import LinkSettings
        mine = LinkSettings.get().network
        if ipaddress.ip_address(data["g"]) in mine:
            raise wire.WireError(f"The other box uses the same tunnel network as this box's phone app ({mine}). Change "
                                 "it on one of them (System › Phone app › tunnel network), then make a new invite.")
    except wire.WireError:
        raise
    except Exception:
        pass


# ------------------------------------------------------------------ both sides
def teardown(peer):
    """Unpaired: the tunnel and its relay ports go."""
    t = peer.tunnel or {}
    try:
        if t.get("side") == "hub" and t.get("device"):
            from apps.link.models import LinkDevice
            from apps.link.services import tunnel
            d = LinkDevice.objects.filter(pk=t["device"]).first()
            if d and not d.revoked:
                tunnel.revoke(d)
        elif t.get("side") == "joiner" and t.get("iface"):
            from agent import client as agent
            agent.call("link_partner_down", iface=t["iface"], timeout=60)
    except Exception as e:
        log.warning("team: closing the relay tunnel to %s: %s", peer.name, e)


def health(peer):
    """{'handshake': seconds ago or None, 'relay': 'host:port', 'kind': 'TapTap relay'} for the page."""
    t = peer.tunnel or {}
    out = {"relay": t.get("relay", ""), "kind": "TapTap relay" if t.get("kind", "taptap") == "taptap" else "your relay",
           "handshake": None, "mine": t.get("mine"), "theirs": t.get("theirs")}
    try:
        if t.get("side") == "hub":
            from apps.link.models import LinkDevice, LinkSettings
            d = LinkDevice.objects.filter(pk=t.get("device")).first()
            if d and d.last_handshake:
                out["handshake"] = int((timezone.now() - d.last_handshake).total_seconds())
            out["kind"] = "TapTap relay" if LinkSettings.get().relay_mode == "taptap" else "your relay"
        elif t.get("side") == "joiner":
            st = cache.get("team:partner-tunnels")
            if st is None:
                from agent import client as agent
                st = (agent.call("link_partner_status", timeout=5) or {}).get("tunnels", {})
                cache.set("team:partner-tunnels", st, 10)
            hs = (st.get(t.get("iface")) or {}).get("handshake")
            if hs:
                out["handshake"] = max(0, int(time.time()) - int(hs))
    except Exception:
        pass
    return out
