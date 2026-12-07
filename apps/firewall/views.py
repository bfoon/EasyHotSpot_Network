from django.shortcuts import render
from django.urls import path
from django.views import View

from apps.core.crud import Col, Crud, SingletonCrud

from .models import AddressList, FirewallRule, FirewallSettings, PortForward


class RuleCrud(Crud):
    model = FirewallRule
    slug = "rules"
    title = "Firewall rules"
    icon = "bi-bricks"
    list_template = "firewall/rules.html"
    fields = ["position", "enabled", "chain", "action", "src_zone", "dst_zone", "src", "src_list", "dst", "dst_list",
              "proto", "dport", "sport", "days", "time_start", "time_end", "conn_limit", "rate_limit", "log", "comment"]
    sections = [("Rule", ["comment", "position", "enabled", "chain", "action"]),
                ("Match traffic", ["src_zone", "dst_zone", "src", "src_list", "dst", "dst_list", "proto", "dport", "sport"]),
                ("Schedule (optional)", ["days", "time_start", "time_end"]),
                ("Limits (optional)", ["conn_limit", "rate_limit", "log"])]


class ForwardCrud(Crud):
    model = PortForward
    slug = "forwards"
    title = "Port forwards"
    icon = "bi-box-arrow-in-right"
    fields = ["enabled", "wan", "proto", "ext_port", "to_ip", "to_port", "src", "comment"]
    columns = ["comment", "wan", "proto", "ext_port", "to_ip", "to_port", "enabled"]


class ListCrud(Crud):
    model = AddressList
    slug = "lists"
    title = "Address lists"
    icon = "bi-card-list"
    fields = ["name", "description", "entries", "source_url"]
    columns = ["name", "description", Col("entries", "Entries", fmt=lambda v, o: len(o.entry_list())), "last_updated"]


class FwSettingsCrud(SingletonCrud):
    model = FirewallSettings
    slug = "settings"
    title = "Protection & management access"
    icon = "bi-shield-lock"
    fields = ["bruteforce", "conn_limit_per_client", "isolate_hotspot", "wan_access", "mgmt_allow_from", "ssh_port"]


class RulesetView(View):
    def get(self, request):
        from apps.core.services.config_builder import build_bundle, build_cfg, validate_cfg
        from engine.util import ConfigError
        try:
            cfg = build_cfg()
            b = build_bundle(cfg)
            ctx = {"nft": b["nft"], "dnsmasq": b["files"].get("/etc/dnsmasq.d/easyhotspot.conf"), "cmds": b["cmds"],
                   "networkd": {k: v for k, v in b["files"].items() if "systemd" in k}, "problems": validate_cfg(cfg)}
        except ConfigError as e:
            ctx = {"error": str(e)}
        return render(request, "firewall/ruleset.html", ctx)


class PacksView(View):
    """Firewall › Rule packs: ready-made protections, switched on or off with one click."""
    def get(self, request):
        from . import presets
        return render(request, "firewall/packs.html", {"groups": presets.grouped(),
                                                       "missing": presets.missing_defaults()})

    def post(self, request):
        from django.contrib import messages
        from django.shortcuts import redirect
        from apps.core.models import audit
        from apps.core.services.apply import recheck_dirty
        from . import presets
        a = request.POST.get("action")
        if a == "save":
            want = set(request.POST.getlist("packs"))
            have = presets.installed()
            added = [k for k in want - have if k in presets.BY_KEY]
            removed = [k for k in have - want if k in presets.BY_KEY]
            for k in added:
                presets.install(k)
            for k in removed:
                presets.remove(k)
            audit(request, "firewall-packs", None, added=added, removed=removed)
            if added or removed:
                messages.success(request, f"{len(added)} pack(s) switched on, {len(removed)} off. Press Apply to activate.")
            else:
                messages.info(request, "Nothing changed.")
        elif a == "defaults":
            n = presets.install_defaults()
            audit(request, "firewall-packs-defaults", None, rules=n)
            messages.success(request, f"Recommended packs switched on ({n} rules). Press Apply to activate.")
        recheck_dirty()
        return redirect("/firewall/packs/")


urlpatterns = [*RuleCrud.urls(), *ForwardCrud.urls(), *ListCrud.urls(), *FwSettingsCrud.urls(),
               path("ruleset/", RulesetView.as_view()), path("packs/", PacksView.as_view())]
