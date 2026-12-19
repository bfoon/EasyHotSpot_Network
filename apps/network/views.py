from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import path
from django.views import View

from agent import client as agent
from apps.core.crud import Col, Crud, SingletonCrud
from apps.core.models import audit

from .models import (Blocklist, Bridge, DnsHost, Interface, Network, NetworkSettings, StaticLease, StaticRoute,
                     Vlan, WanLink, WanPin)
from .services import detect_interfaces, read_leases, update_blocklists


def _up(v, o):
    return ("success", "UP") if v else ("danger", "DOWN")


class WanCrud(Crud):
    model = WanLink
    slug = "wans"
    title = "WAN links & load balancing"
    icon = "bi-diagram-3"
    list_template = "network/wans.html"
    fields = ["name", "iface", "proto", "address", "gateway", "pppoe_parent", "pppoe_user", "pppoe_password",
              "mode", "weight", "priority", "down_kbps", "up_kbps", "sqm", "health_targets", "max_loss", "max_rtt",
              "mtu", "mac_clone", "snat_ip", "enabled"]
    sections = [("Connection", ["name", "iface", "proto", "address", "gateway", "pppoe_parent", "pppoe_user", "pppoe_password"]),
                ("Load balancing & failover", ["mode", "weight", "priority"]),
                ("Speed & queueing", ["down_kbps", "up_kbps", "sqm"]),
                ("Health check", ["health_targets", "max_loss", "max_rtt"]),
                ("Advanced", ["mtu", "mac_clone", "snat_ip", "enabled"])]


    @classmethod
    def pick(cls, request, obj, name):
        if name == "iface":
            return wan_ports(obj)
        if name == "pppoe_parent":
            return [p for p in wan_ports(obj, for_pppoe=True) if not p["value"].startswith("ppp")]
        return None

    @classmethod
    def before_save(cls, request, obj, created):
        from django.core.exceptions import ValidationError
        other = WanLink.objects.exclude(pk=obj.pk)
        if other.filter(iface=obj.iface).exists():
            raise ValidationError({"iface": f"{obj.iface} is already the interface of another WAN link."})
        if obj.iface in _lan_users():
            raise ValidationError({"iface": f"{obj.iface} is used by {_lan_users()[obj.iface]}: a port is either WAN "
                                            "or LAN."})
        if obj.proto == "pppoe" and not obj.pppoe_parent:
            raise ValidationError({"pppoe_parent": "Choose the port the PPPoE modem is plugged into."})


def _lan_users():
    """Interfaces the LAN side already uses → what uses them (networks, bridges and their ports, VLAN trunks)."""
    used = {}
    for n in Network.objects.all():
        used.setdefault(n.iface, f"the network “{n.name}”")
    for b in Bridge.objects.all():
        used.setdefault(b.name, f"the bridge {b.name}")
        for port in [p.strip() for p in b.ports.split(",") if p.strip()]:
            used.setdefault(port, f"the bridge {b.name}")
    return used


def wan_ports(obj=None, for_pppoe=False):
    """The choices for a WAN link's interface: the box's ports (with link, speed and address), VLANs, and the next
    PPPoE device — without the ones another WAN link already has; ports the LAN uses are shown but can't be picked."""
    from .services import detect_interfaces
    mine = (obj.iface if obj is not None else "") or ""
    taken = set(WanLink.objects.exclude(pk=getattr(obj, "pk", None)).values_list("iface", flat=True))
    parents = set(WanLink.objects.exclude(pk=getattr(obj, "pk", None)).exclude(pppoe_parent="")
                  .values_list("pppoe_parent", flat=True))
    lan = _lan_users()
    try:
        live = {d["name"]: d for d in detect_interfaces(sync=False)}
    except Exception:                                   # noqa: BLE001 — the list then comes from what was seen before
        live = {}
    known = {i.name: i for i in Interface.objects.all()}
    out = []
    for name in sorted(set(live) | {n for n, i in known.items() if i.present}):
        if name in taken and name != mine:
            continue                                     # already another WAN link's
        d, i = live.get(name, {}), known.get(name)
        bits = []
        if d:
            bits.append("link up" if d.get("up") else "no cable / link down")
            if d.get("speed"):
                bits.append(f"{d['speed']} Mb/s")
            if d.get("wireless"):
                bits.append("Wi-Fi")
            if d.get("ipv4"):
                bits.append(", ".join(d["ipv4"]))
        mac = d.get("mac") or (i.mac if i else "")
        if mac:
            bits.append(mac)
        if i and i.description:
            bits.append(i.description)
        why = lan.get(name)
        if for_pppoe and name in parents and name != (obj.pppoe_parent if obj else ""):
            why = why or "already carries another PPPoE link"
        label = f"{name} — {' · '.join(bits)}" if bits else name
        out.append({"value": name, "label": label + (f" (used by {why})" if why else ""), "disabled": bool(why),
                    "group": "Ports on the box"})
    for v in Vlan.objects.all():
        if v.name in taken and v.name != mine:
            continue
        why = lan.get(v.name)
        out.append({"value": v.name, "label": f"{v.name} — VLAN {v.vid} on {v.parent}" + (f" (used by {why})" if why else ""),
                    "disabled": bool(why), "group": "VLANs"})
    if not for_pppoe:
        n = 0
        while f"ppp{n}" in taken or f"ppp{n}" == mine:
            n += 1
        ppp = [f"ppp{n}"] + ([mine] if mine.startswith("ppp") else [])
        for name in ppp:
            out.append({"value": name, "label": f"{name} — a new PPPoE link (choose its port below)",
                        "disabled": False, "group": "PPPoE"})
    return out


class NetworkCrud(Crud):
    model = Network
    slug = "networks"
    title = "LAN & hotspot networks"
    icon = "bi-hdd-network"
    fields = ["name", "iface", "cidr", "zone", "dhcp_enabled", "dhcp_start", "dhcp_end", "lease_time", "total_kbps",
              "description"]
    columns = ["name", "iface", "cidr", "zone", "dhcp_start", "dhcp_end", "lease_time"]

    @classmethod
    def pick(cls, request, obj, name):
        if name == "iface":
            return lan_ports(obj)
        return None

    @classmethod
    def before_save(cls, request, obj, created):
        """A port that was the box's internet port becomes LAN: its WAN link is switched off (kept, so it can be
        switched back on), and the owner is told the box now needs a default route to reach the internet."""
        from django.contrib import messages
        for w in WanLink.objects.filter(iface=obj.iface, enabled=True):
            w.enabled = False
            w.save(update_fields=["enabled"])
            messages.warning(request, f"{obj.iface} was the internet port “{w.name}” — that WAN link is now off and "
                                      f"{obj.iface} is LAN. If the box reaches the internet through this port (a router "
                                      "on it), add a default route: Network › Static routes › 0.0.0.0/0 via the router "
                                      "(for TapTap K on ether5: 10.10.10.1).")


def lan_ports(obj=None):
    """The choices for a LAN / hotspot network's port: the box's ports (link, speed, address, MAC), bridges and
    VLANs. A port a WAN link has is shown and can be picked — picking it turns the box's internet port into a LAN
    port (the WAN link is switched off on save); one another network already has cannot be picked."""
    from .services import detect_interfaces
    mine = (obj.iface if obj is not None else "") or ""
    other_nets = {n.iface: n.name for n in Network.objects.exclude(pk=getattr(obj, "pk", None))}
    in_bridge = {}
    for b in Bridge.objects.all():
        for port in [p.strip() for p in b.ports.split(",") if p.strip()]:
            in_bridge[port] = b.name
    wans = {w.iface: w.name for w in WanLink.objects.filter(enabled=True)}
    try:
        live = {d["name"]: d for d in detect_interfaces(sync=False)}
    except Exception:                                   # noqa: BLE001
        live = {}
    known = {i.name: i for i in Interface.objects.all()}
    out = []
    for name in sorted(set(live) | {n for n, i in known.items() if i.present}):
        d, i = live.get(name, {}), known.get(name)
        bits = []
        if d:
            bits.append("link up" if d.get("up") else "no cable / link down")
            if d.get("speed"):
                bits.append(f"{d['speed']} Mb/s")
            if d.get("wireless"):
                bits.append("Wi-Fi")
            if d.get("ipv4"):
                bits.append(", ".join(d["ipv4"]))
        mac = d.get("mac") or (i.mac if i else "")
        if mac:
            bits.append(mac)
        if i and i.description:
            bits.append(i.description)
        why = ""
        if name in other_nets and name != mine:
            why = f"the network “{other_nets[name]}”"
        elif name in in_bridge and name != mine:
            why = f"a port of the bridge {in_bridge[name]} — pick the bridge"
        note = f" (now the internet port “{wans[name]}” — becomes LAN)" if name in wans and not why else ""
        label = f"{name} — {' · '.join(bits)}" if bits else name
        out.append({"value": name, "label": label + (f" (used by {why})" if why else note), "disabled": bool(why),
                    "group": "Ports on the box"})
    for b in Bridge.objects.all():
        why = f"the network “{other_nets[b.name]}”" if b.name in other_nets and b.name != mine else ""
        out.append({"value": b.name, "label": f"{b.name} — bridge of {b.ports or 'no ports yet'}"
                    + (f" (used by {why})" if why else ""), "disabled": bool(why), "group": "Bridges"})
    for v in Vlan.objects.all():
        why = f"the network “{other_nets[v.name]}”" if v.name in other_nets and v.name != mine else ""
        out.append({"value": v.name, "label": f"{v.name} — VLAN {v.vid} on {v.parent}"
                    + (f" (used by {why})" if why else ""), "disabled": bool(why), "group": "VLANs"})
    if mine and mine not in {o["value"] for o in out}:
        out.insert(0, {"value": mine, "label": f"{mine} (not seen on the box now)", "disabled": False,
                       "group": "Ports on the box"})
    return out


class BridgeCrud(Crud):
    model = Bridge
    slug = "bridges"
    title = "Bridges"
    icon = "bi-bezier2"
    fields = ["name", "ports", "stp", "isolate_ports"]
    help = "Bridge several ports (or VLANs) into one network — e.g. all AP ports into br-hs."


class VlanCrud(Crud):
    model = Vlan
    slug = "vlans"
    title = "VLANs"
    icon = "bi-bezier"
    fields = ["name", "parent", "vid"]

    @classmethod
    def base_url(cls):
        return "/network/bridges/"


class LeaseCrud(Crud):
    model = StaticLease
    slug = "static-leases"
    title = "Static DHCP leases"
    icon = "bi-pin"
    fields = ["network", "wan", "mac", "ip", "name"]
    columns = ["name", "mac", "ip", "network", "wan"]


from . import views_address as va  # noqa: E402


class RouteCrud(Crud):
    model = StaticRoute
    slug = "routes"
    title = "Static routes"
    icon = "bi-signpost"
    fields = ["dst", "gateway", "iface", "metric", "comment", "enabled"]

    @classmethod
    def base_url(cls):
        return "/network/routes/"


class PinCrud(Crud):
    model = WanPin
    slug = "pins"
    title = "WAN pins (policy routing)"
    icon = "bi-pin-map"
    fields = ["wan", "src", "dst", "comment", "enabled"]
    help = "Force a client (e.g. the office PC) or a destination (e.g. a bank) out of a chosen WAN."

    @classmethod
    def base_url(cls):
        return "/network/routes/"


class DnsHostCrud(Crud):
    model = DnsHost
    slug = "dns-hosts"
    title = "Local DNS records"
    fields = ["name", "ip"]


class BlocklistCrud(Crud):
    model = Blocklist
    slug = "blocklists"
    title = "DNS block lists"
    icon = "bi-shield-x"
    fields = ["name", "category", "url", "enabled"]
    columns = ["name", "category", "enabled", "domain_count", "last_updated"]


class NetSettingsCrud(SingletonCrud):
    model = NetworkSettings
    slug = "dns"
    title = "DNS, filtering & load-balance method"
    icon = "bi-shield-check"
    form_template = "network/dns.html"
    fields = ["lb_mode", "dns_upstream", "dns_cache_size", "dns_log_queries", "dns_hijack", "safe_search",
              "block_doh", "local_domain", "blocked_domains"]
    sections = [("Load balancing", ["lb_mode"]),
                ("DNS server", ["dns_upstream", "dns_cache_size", "local_domain", "dns_log_queries", "dns_hijack"]),
                ("Content filtering", ["safe_search", "block_doh", "blocked_domains"])]


class InterfacesView(View):
    def get(self, request):
        detected = {d["name"]: d for d in detect_interfaces()}
        rows = [{"obj": i, "live": detected.get(i.name)} for i in Interface.objects.all()]
        return render(request, "network/interfaces.html", {"rows": rows, "roles": Interface.ROLES})

    def post(self, request):
        for i in Interface.objects.all():
            role = request.POST.get(f"role_{i.name}")
            if role and role != i.role:
                i.role = role
                i.description = request.POST.get(f"desc_{i.name}", i.description)
                i.save()
        messages.success(request, "Interface roles saved.")
        return redirect("/network/interfaces/")


def _lease_admin(request):
    from apps.core.models import role_of
    return role_of(request.user) in ("admin", "superadmin")


def _lease_details(request, leases):
    from apps.hotspot.models import MacRule, Session
    from engine.util import MAC_RE
    blocked = set(MacRule.objects.filter(action="block").values_list("mac", flat=True))
    for row in leases:
        address = row["mac"].lower()
        row["blocked"] = address in blocked
        row["private"] = bool(MAC_RE.fullmatch(address) and int(address[:2], 16) & 2)
    address = request.GET.get("usage", "").lower()
    if not MAC_RE.fullmatch(address):
        return {}
    rows = list(Session.objects.filter(mac__iexact=address).order_by("-started_at")[:20])
    peak = max([1] + [s.bytes_down + s.bytes_up for s in rows])
    return {"device_mac": address, "history": rows, "peak": peak}


class LeasesView(View):
    def get(self, request):
        static = {s.mac.lower(): s for s in StaticLease.objects.all()}
        leases = read_leases()
        for l in leases:
            l["static"] = static.get(l["mac"].lower())
        from apps.devices.services.oui import vendor
        for l in leases:
            l["vendor"] = vendor(l["mac"])
        admin = _lease_admin(request)
        offers = []
        if admin and request.method == "POST" and request.POST.get("action") == "check_dhcp":
            net = Network.objects.filter(pk=request.POST.get("network"), dhcp_enabled=True).first()
            if net:
                try:
                    offers = agent.call("dhcp_servers", iface=net.iface).get("servers", [])
                    for offer in offers:
                        offer["vendor"] = vendor(offer["mac"])
                    if not offers:
                        messages.info(request, "No DHCP offers observed during this check.")
                except agent.AgentError as exc:
                    messages.error(request, str(exc))
        return render(request, "network/leases.html", {"admin_leases": admin, "offers": offers,
                                                         **(_lease_details(request, leases) if admin else {}),
                                                         "leases": leases, "static": static.values(),
                                                         "networks": Network.objects.all(),
                                                         "main_nets": WanLink.objects.filter(serve_dhcp=True),
                                                         "routers": _router_leases(vendor),
                                                         "box_dhcp": bool(Network.objects.exists()
                                                                          or WanLink.objects.filter(serve_dhcp=True).exists())})

    def post(self, request):
        from ipaddress import ip_address, ip_interface
        from apps.hotspot.models import MacRule, Session
        from apps.hotspot.services.auth import close_session
        from engine.util import MAC_RE
        if not _lease_admin(request):
            messages.error(request, "Administrator access required.")
            return redirect("/network/leases/")
        action = request.POST.get("action", "")
        if action == "check_dhcp":
            return self.get(request)
        address = request.POST.get("mac", "").lower()
        ip = request.POST.get("ip", "")
        if not MAC_RE.fullmatch(address):
            messages.error(request, "Refresh the page to confirm the device.")
            return redirect("/network/leases/")
        if action in ("mt_static", "mt_release", "mt_block", "mt_unblock"):          # keep this phone's address on the router
            return _mt_static(request)
        live = next((row for row in read_leases() if row["mac"].lower() == address and row["ip"] == ip), None)
        if not live:
            messages.error(request, "Lease changed. Refresh before making changes.")
            return redirect("/network/leases/")
        if action in ("block", "unblock", "release", "disconnect"):
            net = next((n for n in Network.objects.filter(dhcp_enabled=True)
                        if ip_address(ip) in ip_interface(n.cidr).network), None)
            if not net or (action in ("block", "unblock") and net.zone != "hotspot"):
                messages.error(request, "Blocking requires a hotspot. Release requires a local DHCP network.")
                return redirect("/network/leases/")
            if action == "block":
                rule, _ = MacRule.objects.get_or_create(mac=address, defaults={"action": "block",
                                                                               "comment": "DHCP leases"})
                if rule.action != "block":
                    messages.error(request, "Review the existing MAC policy first.")
                    return redirect("/network/leases/")
            elif action == "unblock":
                MacRule.objects.filter(mac=address, action="block").delete()
            elif action == "release":
                if not live["expires"] or StaticLease.objects.filter(mac__iexact=address).exists():
                    messages.error(request, "Reserved addresses cannot be released here.")
                    return redirect("/network/leases/")
                try:
                    agent.call("release_lease", ip=ip, address=address, iface=net.iface)
                except agent.AgentError as exc:
                    messages.error(request, str(exc))
                    return redirect("/network/leases/")
            if action != "unblock":
                for session in Session.objects.filter(status="active", nas__isnull=True, ip=ip, mac__iexact=address):
                    close_session(session, "lease " + action)
            audit(request, "lease." + action, net, ip=ip, mac=address)
            messages.success(request, {"release": "Release requested. Reconnect Wi-Fi to renew.",
                                       "disconnect": "Matching hotspot sessions closed."}.get(
                                           action, "MAC policy saved. Apply to activate."))
            return redirect("/network/leases/")
        if action:
            messages.error(request, "Unknown lease action.")
            return redirect("/network/leases/")
        target = request.POST.get("network") or ""
        if target.startswith("wan:"):
            w = WanLink.objects.filter(pk=target[4:]).first()
            if w:
                StaticLease.objects.update_or_create(wan=w, mac=request.POST["mac"].lower(), defaults={
                    "ip": request.POST["ip"], "name": request.POST.get("name", "")})
                messages.success(request, "Reserved. Apply to activate.")
            return redirect("/network/leases/")
        if not target:
            messages.error(request, "Choose a network first.")
            return redirect("/network/leases/")
        net = Network.objects.filter(pk=target).first()
        if net:
            StaticLease.objects.update_or_create(network=net, mac=request.POST["mac"].lower(),
                                                 defaults={"ip": request.POST["ip"], "name": request.POST.get("name", "")})
            messages.success(request, "Reserved. Apply to activate.")
        return redirect("/network/leases/")


def _router_leases(vendor):
    """The DHCP leases of the MikroTiks the box manages or watches: their customers get addresses from the router,
    not from the box (TapTap K). Refreshed with the page (cached 10 s per router)."""
    from apps.core.modules import is_enabled
    if not is_enabled("mikrotik"):
        return []
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services import netmon
    out = []
    for mt in MikroTik.objects.filter(enabled=True).order_by("name"):
        got = netmon.leases(mt)
        rows = [dict(r, vendor=vendor(r["mac"]) if r["mac"] else "") for r in got["rows"]]
        out.append({"mt": mt, "rows": rows, "error": got["error"], "at": got["at"],
                    "bound": sum(1 for r in rows if r["status"] == "bound")})
    return out


def _mt_static(request):
    from django.core.cache import cache

    from apps.core.models import role_of
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services import routeros
    mt = MikroTik.objects.filter(pk=request.POST.get("router"), enabled=True).first()
    if not mt or role_of(request.user) not in ("admin", "superadmin"):
        messages.error(request, "Only an admin can change a router's leases.")
        return redirect("/network/leases/")
    if mt.mode != "hotspot":
        messages.error(request, f"{mt.name} is on Watch only: make it static in Winbox (IP › DHCP Server › Leases › "
                                "Make Static).")
        return redirect("/network/leases/#mt-" + str(mt.pk))
    ip = request.POST.get("ip", "")
    try:
        with routeros.api(mt) as c:
            res = c.get_resource("/ip/dhcp-server/lease")
            action = request.POST["action"]
            rows = [r for r in res.get() if (r.get("active-address") or r.get("address")) == ip
                    and (r.get("active-mac-address") or r.get("mac-address") or "").lower() == request.POST["mac"].lower()]
            row = rows[0] if len(rows) == 1 else None
            if not row:
                raise routeros.RouterError(f"{ip} has no lease on {mt.name} any more.")
            rid = row.get("id") or row[".id"]
            dynamic = row.get("dynamic") == "true"
            if action == "mt_release" and dynamic:
                res.remove(id=rid)
            elif action == "mt_static" and dynamic:
                res.call("make-static", {"numbers": rid})
            elif action in ("mt_block", "mt_unblock") and not dynamic:
                res.set(id=rid, **{"block-access": "yes" if action == "mt_block" else "no"})
            else:
                raise routeros.RouterError("Lease type changed. Refresh first.")
        cache.delete(f"ehs:mt:leases:{mt.pk}")
        audit(request, "mikrotik.lease-" + action[3:], mt, what=ip)
        messages.success(request, f"Lease updated for {ip} on {mt.name}.")
    except Exception as e:                                       # noqa: BLE001
        messages.error(request, f"{mt.name}: {routeros.router_message(e)}")
    return redirect("/network/leases/#mt-" + str(mt.pk))


class DiagView(View):
    def get(self, request):
        return render(request, "network/diag.html", {"wans": WanLink.objects.all()})

    def post(self, request):
        kind = request.POST.get("kind", "ping")
        target = request.POST.get("target", "").strip()
        iface = request.POST.get("iface") or None
        try:
            res = agent.call("diag", kind=kind, target=target, iface=iface, count=int(request.POST.get("count", 4)),
                             timeout=90)
            output = res["output"] or "(no output)"
        except (agent.AgentError, ValueError) as e:
            output = f"Error: {e}"
        audit(request, "diag", None, kind=kind, target=target)
        return render(request, "network/diag.html", {"wans": WanLink.objects.all(), "output": output, "kind": kind,
                                                     "target": target, "iface": iface})


class BlocklistUpdateView(View):
    def post(self, request):
        try:
            n = update_blocklists()
            messages.success(request, f"Block lists updated: {n:,} domains blocked.")
        except agent.AgentError as e:
            messages.error(request, str(e))
        return redirect("/network/blocklists/")


class RoutesView(View):
    """Routes + pins on one page."""

    def get(self, request):
        return render(request, "network/routes.html", {"routes": StaticRoute.objects.all(),
                                                       "pins": WanPin.objects.select_related("wan")})


class BridgesView(View):
    def get(self, request):
        return render(request, "network/bridges.html", {"bridges": Bridge.objects.all(), "vlans": Vlan.objects.all()})


urlpatterns = [
    path("address/", va.AddressView.as_view()),
    path("interfaces/", InterfacesView.as_view()),
    path("leases/", LeasesView.as_view()),
    path("diag/", DiagView.as_view()),
    path("routes/", RoutesView.as_view()),
    path("bridges/", BridgesView.as_view()),
    path("blocklists/update/", BlocklistUpdateView.as_view()),
    *WanCrud.urls(), *NetworkCrud.urls(), *BridgeCrud.urls()[1:], *VlanCrud.urls()[1:], *LeaseCrud.urls(),
    *RouteCrud.urls()[1:], *PinCrud.urls()[1:], *DnsHostCrud.urls(), *BlocklistCrud.urls(), *NetSettingsCrud.urls(),
]
