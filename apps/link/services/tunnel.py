"""Pairing phones, keeping the WireGuard peers in step, and the QR codes the phone scans."""
import base64
import datetime
import ipaddress
import json
import logging
import secrets

from django.db import transaction
from django.utils import timezone

from agent.client import AgentError
from agent.client import call as agent_call

from ..models import LinkDevice, LinkSettings
from . import reach, relayclient

log = logging.getLogger("ehs.link")
PAIR_MINUTES = 15


def identity():
    s = LinkSettings.get()
    if not s.box_public_key:
        r = agent_call("link_identity")
        if r.get("public_key"):
            s.box_public_key = r["public_key"]
            s.save(update_fields=["box_public_key", "updated"])
    return s


def _next_ip(s):
    used = set(LinkDevice.objects.values_list("ip", flat=True)) | {s.box_ip}
    for host in s.network.hosts():
        if str(host) not in used:
            return str(host)
    raise ValueError("the tunnel network is full")


def peers():
    s = LinkSettings.get()
    out = []
    for d in LinkDevice.objects.filter(revoked=False):
        p = {"public_key": d.public_key, "allowed": f"{d.ip}/32", "name": d.name}
        r = d.relay or {}
        if r.get("host") and r.get("box_port"):
            p["endpoint"] = f"{r.get('ip') or r['host']}:{r['box_port']}"
        out.append(p)
    return s, out


def sync():
    """Push the peer list to the agent (live, nobody is disconnected)."""
    from apps.core.modules import is_enabled
    s, ps = peers()
    return agent_call("link_sync", address=f"{s.box_ip}/{s.network.prefixlen}", port=s.port, peers=ps,
                      enabled=is_enabled("link"), timeout=90)


def pair(name, user, role="admin"):
    """New phone: keys, tunnel address, API token, relay ports.  Returns (device, secret_payload)."""
    s = identity()
    kp = agent_call("link_keypair")
    token = "ehsl_" + secrets.token_urlsafe(32)
    from apps.devices.models import encrypt
    with transaction.atomic():
        d = LinkDevice.objects.create(
            name=name[:80] or "Phone", user=user, role=role if role in dict(LinkDevice.ROLES) else "viewer",
            public_key=kp["public_key"], ip=_next_ip(s), token_hash=LinkDevice.hash(token), token_hint=token[:10],
            secret_enc=encrypt(json.dumps({"private_key": kp["private_key"], "token": token})),
            pairing_until=timezone.now() + datetime.timedelta(minutes=PAIR_MINUTES))
    if s.relay_mode != "off":
        try:
            d.relay = relayclient.allocate(f"phone-{d.pk}")
            d.save(update_fields=["relay", "updated"])
        except relayclient.RelayError as exc:
            log.warning("relay for %s: %s", d, exc)
    sync()
    return d


def secret(d):
    """The phone's private key and token — only while the pairing QR may still be shown."""
    if not d.secret_enc or not d.pairing_until or d.pairing_until < timezone.now():
        return None
    from apps.devices.models import decrypt
    try:
        return json.loads(decrypt(d.secret_enc))
    except ValueError:
        return None


def relay_for(d):
    """Relay ports for a phone. A phone that already scanned its code doesn't know them (the code carried the ways to
    the box it had then): the page asks to pair it again, once, instead of leaving it unable to reach the box."""
    had = (d.relay or {}).get("phone_port")
    r = relayclient.allocate(f"phone-{d.pk}")
    if had == r["phone_port"]:
        r["scan_again"] = (d.relay or {}).get("scan_again", False)
    else:
        r["scan_again"] = not d.pairing_until
    return r


def finish_pairing(d):
    LinkDevice.objects.filter(pk=d.pk).update(secret_enc="", pairing_until=None)


def endpoints(d, s=None):
    """Every way this phone can reach the box, best first."""
    s = s or LinkSettings.get()
    r = s.reach or {}
    out = [{"kind": p["kind"], "endpoint": p["endpoint"]} for p in r.get("paths", []) if p.get("kind") == "lan"]
    out += [{"kind": p["kind"], "endpoint": p["endpoint"]} for p in r.get("paths", []) if p.get("kind") == "public"]
    rel = d.relay or {}
    if rel.get("host") and rel.get("phone_port"):
        out.append({"kind": "relay", "endpoint": f"{rel['host']}:{rel['phone_port']}"})
    if not out:                                    # never checked yet: at least the LAN address
        for lan in reach.lan_addresses():
            out.append({"kind": "lan", "endpoint": f"{lan['ip']}:{s.port}"})
    return out


def allowed_ips(s):
    nets = [str(s.network)]
    if s.allow_lan:
        try:
            from apps.network.models import Network
            nets += [str(ipaddress.IPv4Interface(n.cidr).network) for n in Network.objects.filter(zone__in=("lan", "mgmt"))]
        except Exception:
            pass
    return nets


def app_payload(d, sec, host_hint=""):
    """What the EasyHotSpot app scans: everything it needs, nothing it does not."""
    from apps.core.models import ApplianceSettings
    s = LinkSettings.get()
    a = ApplianceSettings.get()
    eps = endpoints(d, s)
    lan_api = [f"http://{x['endpoint'].rsplit(':', 1)[0]}" for x in eps if x["kind"] == "lan"]
    data = {"v": 1, "name": a.business_name or a.hostname, "box": relayclient.box_id(), "k": s.box_public_key,
            "a": f"{d.ip}/32", "p": sec["private_key"], "t": sec["token"], "g": s.box_ip, "n": allowed_ips(s),
            "e": [[x["kind"], x["endpoint"]] for x in eps], "l": lan_api[:2], "role": d.role, "dev": str(d.pk)}
    return "ehslink:" + base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")


def wireguard_conf(d, sec, prefer=None):
    """A standard WireGuard config (official WireGuard app on iPhone, Android, Windows, Mac)."""
    from apps.core.models import ApplianceSettings
    s = LinkSettings.get()
    eps = endpoints(d, s)
    order = {"relay": 0, "public": 1, "lan": 2} if prefer is None else prefer
    ep = sorted(eps, key=lambda x: order.get(x["kind"], 9))[0]["endpoint"] if eps else ""
    name = ApplianceSettings.get().hostname
    return "\n".join([
        f"# EasyHotSpot {name} — {d.name}", "[Interface]", f"PrivateKey = {sec['private_key']}", f"Address = {d.ip}/32",
        "", "[Peer]", f"PublicKey = {s.box_public_key}", f"AllowedIPs = {', '.join(allowed_ips(s))}",
        f"Endpoint = {ep}", "PersistentKeepalive = 25", ""])


def revoke(d):
    d.revoked = True
    d.secret_enc = ""
    d.save(update_fields=["revoked", "secret_enc", "updated"])
    if d.relay:
        relayclient.release(f"phone-{d.pk}")
    sync()


def refresh_status():
    try:
        st = agent_call("link_status", timeout=15)
    except AgentError as exc:
        return {"error": str(exc)}
    now = timezone.now()
    stale_relay = False
    for d in LinkDevice.objects.filter(revoked=False):
        p = st.get("peers", {}).get(d.public_key)
        if not p:
            continue
        hs = datetime.datetime.fromtimestamp(p["handshake"], tz=datetime.timezone.utc) if p.get("handshake") else None
        LinkDevice.objects.filter(pk=d.pk).update(endpoint=(p.get("endpoint") or "")[:60], last_handshake=hs,
                                                  rx=p.get("rx", 0), tx=p.get("tx", 0))
        rel = d.relay or {}
        if rel.get("box_port") and (not hs or (now - hs).total_seconds() > 150):
            stale_relay = True
    return {"up": st.get("up"), "stale_relay": stale_relay}


def check_reach():
    s = LinkSettings.get()
    r = reach.check(s.port, try_portmap=s.upnp, public_host=s.public_host)
    if s.relay_mode != "off":
        r["relay"] = relayclient.health()
    s.reach, s.checked_at = r, timezone.now()
    s.save(update_fields=["reach", "checked_at", "updated"])
    return r


def tick():
    """Every minute: live status; put the relay path back when a phone went quiet (keeps NAT holes open)."""
    st = refresh_status()
    if st.get("up") is False or st.get("stale_relay"):
        try:
            sync()
        except AgentError as exc:
            log.warning("link sync: %s", exc)
    s = LinkSettings.get()
    if s.relay_mode != "off":
        for d in LinkDevice.objects.filter(revoked=False, relay={}):
            try:
                d.relay = relay_for(d)
                d.save(update_fields=["relay", "updated"])
                sync()
            except relayclient.RelayError:
                break
    return st
