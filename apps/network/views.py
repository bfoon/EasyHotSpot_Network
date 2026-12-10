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


class NetworkCrud(Crud):
    model = Network
    slug = "networks"
    title = "LAN & hotspot networks"
    icon = "bi-hdd-network"
    fields = ["name", "iface", "cidr", "zone", "dhcp_enabled", "dhcp_start", "dhcp_end", "lease_time", "total_kbps",
              "description"]
    columns = ["name", "iface", "cidr", "zone", "dhcp_start", "dhcp_end", "lease_time"]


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


class LeasesView(View):
    def get(self, request):
        static = {s.mac.lower(): s for s in StaticLease.objects.all()}
        leases = read_leases()
        for l in leases:
            l["static"] = static.get(l["mac"].lower())
        from apps.devices.services.oui import vendor
        for l in leases:
            l["vendor"] = vendor(l["mac"])
        return render(request, "network/leases.html", {"leases": leases, "static": static.values(),
                                                         "networks": Network.objects.all(),
                                                         "main_nets": WanLink.objects.filter(serve_dhcp=True)})

    def post(self, request):
        target = request.POST.get("network") or ""
        if target.startswith("wan:"):
            w = WanLink.objects.filter(pk=target[4:]).first()
            if w:
                StaticLease.objects.update_or_create(wan=w, mac=request.POST["mac"].lower(), defaults={
                    "ip": request.POST["ip"], "name": request.POST.get("name", "")})
                messages.success(request, "Reserved. Apply to activate.")
            return redirect("/network/leases/")
        net = Network.objects.filter(pk=target).first()
        if net:
            StaticLease.objects.update_or_create(network=net, mac=request.POST["mac"].lower(),
                                                 defaults={"ip": request.POST["ip"], "name": request.POST.get("name", "")})
            messages.success(request, "Reserved. Apply to activate.")
        return redirect("/network/leases/")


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
