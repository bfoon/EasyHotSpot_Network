import difflib
import json

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views import View

from apps.core.crud import Col, Crud
from apps.core.models import audit

from .models import ConfigBackup, Device, Link, Site
from .services import discovery
from .services.configbackup import backup_device


def _status(v, o):
    return v


class DeviceCrud(Crud):
    model = Device
    slug = ""
    title = "Devices"
    icon = "bi-router"
    list_template = "devices/list.html"
    fields = ["name", "kind", "ip", "mac", "vendor", "model", "firmware", "site", "parent", "uplink_kind", "uplink_port",
              "latitude", "longitude", "monitor", "alert", "snmp_community", "backup_kind", "ssh_port", "ssh_user",
              "ssh_password", "web_url", "notes"]
    sections = [("Device", ["name", "kind", "ip", "mac", "vendor", "model", "firmware", "web_url"]),
                ("Where it sits", ["site", "parent", "uplink_kind", "uplink_port", "latitude", "longitude"]),
                ("Monitoring", ["monitor", "alert", "snmp_community"]),
                ("Config backup (SSH)", ["backup_kind", "ssh_port", "ssh_user", "ssh_password"]),
                ("Notes", ["notes"])]
    search = ["name", "ip", "mac", "vendor", "model"]

    @classmethod
    def base_url(cls):
        return "/devices/"

    @classmethod
    def queryset(cls, request):
        qs = Device.objects.select_related("site", "parent")
        if request.GET.get("kind"):
            qs = qs.filter(kind=request.GET["kind"])
        elif not request.GET.get("all"):
            qs = qs.exclude(kind="client")
        if request.GET.get("status"):
            qs = qs.filter(status=request.GET["status"])
        return qs

    @classmethod
    def urls(cls):
        from apps.core.crud import CrudDelete, CrudForm, CrudList
        return [path("", CrudList.as_view(crud=cls)), path("add/", CrudForm.as_view(crud=cls)),
                path("<uuid:pk>/", CrudForm.as_view(crud=cls)), path("<uuid:pk>/delete/", CrudDelete.as_view(crud=cls))]


class DeviceDetail(View):
    def get(self, request, pk):
        d = get_object_or_404(Device.objects.select_related("site", "parent"), pk=pk)
        pings = list(d.pings.order_by("-ts")[:720])[::-1]
        series = [[p.ts.timestamp(), p.rtt] for p in pings]
        up = [p for p in pings if p.rtt is not None]
        return render(request, "devices/detail.html", {
            "d": d, "series": json.dumps(series), "events": d.events.all()[:30],
            "backups": d.config_backups.all()[:20], "children": d.children.all(),
            "uptime": round(100 * len(up) / len(pings), 2) if pings else None})

    def post(self, request, pk):
        d = get_object_or_404(Device, pk=pk)
        a = request.POST.get("action")
        if a == "ping":
            rtt, loss = discovery.ping(d.ip, count=4)
            messages.info(request, f"{d.ip}: " + (f"{rtt} ms, {loss:.0f}% loss" if rtt is not None else "no reply"))
        elif a == "backup":
            b = backup_device(d)
            if b and not b.error:
                messages.success(request, "Configuration backed up" + (" (changed)" if b.changed else " (no change)"))
            else:
                messages.error(request, f"Backup failed: {b.error if b else 'not configured'}")
        audit(request, f"device-{a}", d)
        return redirect(f"/devices/{d.pk}/view/")


class TopologyView(View):
    def get(self, request):
        if request.GET.get("format") == "json":
            return JsonResponse(discovery.topology_json())
        return render(request, "devices/topology.html", {"devices": Device.objects.exclude(kind="client"),
                                                         "suggestions": discovery.suggest_chain() if request.GET.get("suggest") else None})

    def post(self, request):
        """Saves node positions, re-parents by drag-to-connect, or accepts chain suggestions."""
        if request.content_type == "application/json":
            data = json.loads(request.body or "{}")
            for pos in data.get("positions", []):
                Device.objects.filter(pk=pos["id"]).update(pos_x=pos["x"], pos_y=pos["y"])
            if data.get("connect"):
                c = data["connect"]
                child = get_object_or_404(Device, pk=c["child"])
                parent = get_object_or_404(Device, pk=c["parent"])
                if child != parent:
                    child.parent = parent
                    child.save(update_fields=["parent"])
            return JsonResponse({"ok": True})
        for key, val in request.POST.items():
            if key.startswith("accept_"):
                Device.objects.filter(pk=key[7:]).update(parent_id=val)
        messages.success(request, "Topology updated.")
        return redirect("/devices/topology/")


class MapView(View):
    def get(self, request):
        devs = [{"id": str(d.pk), "name": d.name, "kind": d.kind, "status": d.status, "ip": d.ip,
                 "lat": d.latitude or (d.site.latitude if d.site else None),
                 "lng": d.longitude or (d.site.longitude if d.site else None),
                 "parent": str(d.parent_id) if d.parent_id else None}
                for d in Device.objects.exclude(kind="client").select_related("site")]
        return render(request, "devices/map.html", {"devs": json.dumps([d for d in devs if d["lat"] and d["lng"]]),
                                                    "unplaced": [d for d in devs if not (d["lat"] and d["lng"])]})

    def post(self, request):
        data = json.loads(request.body or "{}")
        Device.objects.filter(pk=data.get("id")).update(latitude=data.get("lat"), longitude=data.get("lng"))
        return JsonResponse({"ok": True})


class DiscoverView(View):
    def get(self, request):
        from apps.network.models import Network
        return render(request, "devices/discover.html", {"networks": Network.objects.all(),
                                                         "recent": Device.objects.filter(discovered=True).order_by("-created")[:40]})

    def post(self, request):
        cidr = request.POST.get("cidr")
        try:
            if cidr:
                alive = discovery.active_sweep(cidr, include_clients=request.POST.get("clients") == "on")
                messages.success(request, f"Sweep of {cidr}: {len(alive)} hosts answered.")
            else:
                n = discovery.passive_discovery()
                messages.success(request, f"Discovery done: {n} new devices.")
        except ValueError as e:
            messages.error(request, str(e))
        return redirect("/devices/discover/")


class BackupsView(View):
    def get(self, request):
        return render(request, "devices/backups.html",
                      {"backups": ConfigBackup.objects.select_related("device").defer("content")[:200]})


class BackupDetail(View):
    def get(self, request, pk):
        b = get_object_or_404(ConfigBackup.objects.select_related("device"), pk=pk)
        if request.GET.get("download"):
            resp = HttpResponse(b.content, content_type="text/plain")
            resp["Content-Disposition"] = f'attachment; filename="{b.device.name}-{b.created:%Y%m%d}.rsc"'
            return resp
        prev = b.device.config_backups.filter(created__lt=b.created).exclude(sha256="").first()
        diff = None
        if prev:
            diff = "\n".join(difflib.unified_diff(prev.content.splitlines(), b.content.splitlines(),
                                                  f"{prev.created:%Y-%m-%d %H:%M}", f"{b.created:%Y-%m-%d %H:%M}", lineterm=""))
        return render(request, "devices/backup_detail.html", {"b": b, "diff": diff, "prev": prev})


class SiteCrud(Crud):
    model = Site
    slug = "sites"
    title = "Sites"
    icon = "bi-buildings"
    fields = ["name", "address", "latitude", "longitude", "contact"]


class LinkCrud(Crud):
    model = Link
    slug = "links"
    title = "Extra links (rings, backup paths)"
    fields = ["a", "b", "kind", "label"]


from .views_tplink import FleetView, OpenView, RouterView  # noqa: E402  (Devices › TP-Link fleet)

urlpatterns = [
    path("tplink/", FleetView.as_view()),
    path("tplink/<uuid:pk>/", RouterView.as_view()),
    path("tplink/<uuid:pk>/open/", OpenView.as_view()),
    path("topology/", TopologyView.as_view()),
    path("map/", MapView.as_view()),
    path("discover/", DiscoverView.as_view()),
    path("backups/", BackupsView.as_view()),
    path("backups/<uuid:pk>/", BackupDetail.as_view()),
    path("<uuid:pk>/view/", DeviceDetail.as_view()),
    *SiteCrud.urls(), *LinkCrud.urls(), *DeviceCrud.urls(),
]
