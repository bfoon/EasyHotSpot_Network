"""Traffic analytics pages. The pages are drawn in the browser (static/js/ehs-analytics.js) from the JSON here."""
import csv
import datetime

from django.contrib import messages
from django.core.cache import cache
from django.db.models import Sum
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from apps.core.models import Module, audit, role_of

from . import collect, geo, queries, threats
from .models import AnalyticsSettings, TrafficStat

DIMS = {"device": "Devices", "service": "Services", "country": "Countries", "remote": "Internet addresses",
        "proto": "Protocols", "in_country": "Knocks by country", "in_addr": "Knocks by address", "in_port": "Knocked ports"}


def _args(request):
    return queries.rng(request.GET.get("range")), (request.GET.get("source") or "all")[:40]


def _label_devices(items):
    names = queries.device_names([i["key"] for i in items])
    for i in items:
        n = names.get(i["key"], {})
        i["label"], i["addr"] = n.get("label", ""), n.get("addr", i["key"])
    return items


def _label_countries(items):
    for i in items:
        i["name"] = geo.name(i["key"]) if i["key"] != "??" else "Unknown"
        i["flag"] = geo.flag(i["key"])
        p = geo.point(i["key"])
        i["x"], i["y"] = (p if p else (None, None))
    return items


def _common(request, title, icon, page):
    r, source = _args(request)
    return {"title": title, "icon": icon, "page": page, "range": r, "source": source,
            "ranges": [(k, v[0]) for k, v in queries.RANGES.items()], "sources": queries.sources(),
            "settings": AnalyticsSettings.get()}


class Overview(View):
    def get(self, request):
        return render(request, "analytics/overview.html", _common(request, "Traffic analytics", "bi-graph-up-arrow", "overview"))


class WorldMap(View):
    def get(self, request):
        return render(request, "analytics/map.html", _common(request, "World map", "bi-globe-americas", "map"))


class ThreatMap(View):
    def get(self, request):
        ctx = _common(request, "Threat map", "bi-radar", "threats")
        ctx["hours"] = [(1, "1h"), (6, "6h"), (24, "24h"), (168, "7d"), (720, "30d")]
        return render(request, "analytics/threats.html", ctx)


class Explore(View):
    def get(self, request):
        r, source = _args(request)
        dim = request.GET.get("dim") if request.GET.get("dim") in DIMS else "device"
        items = queries.top(dim, r, source, 200)
        if dim == "device":
            _label_devices(items)
        elif dim in ("country", "in_country"):
            _label_countries(items)
        if request.GET.get("format") == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="traffic-{dim}-{r}.csv"'
            w = csv.writer(resp)
            w.writerow([DIMS[dim], "name", "bytes", "down", "up", "connections", "share %"])
            for i in items:
                w.writerow([i["key"], i.get("label") or i.get("name") or "", i["bytes"], i["down"], i["up"], i["flows"], i["share"]])
            return resp
        ctx = _common(request, "Explorer", "bi-funnel", "explore")
        ctx.update({"dim": dim, "dims": DIMS, "items": items, "pick": request.GET.get("key", "")})
        return render(request, "analytics/explore.html", ctx)


class Settings(View):
    def get(self, request):
        s = AnalyticsSettings.get()
        rows = TrafficStat.objects.count()
        first = TrafficStat.objects.order_by("at").values_list("at", flat=True).first()
        return render(request, "analytics/settings.html", {
            "title": "Analytics settings", "s": s, "geo": geo.info(), "rows": rows, "first": first,
            "meter": cache.get("analytics:meter"), "home": threats.home(), "page": "settings",
            "admin": role_of(request.user) in ("admin", "superadmin")})

    def post(self, request):
        if role_of(request.user) not in ("admin", "superadmin"):
            return HttpResponseForbidden()
        s = AnalyticsSettings.get()
        if request.POST.get("action") == "off":
            from apps.core.modules import invalidate
            Module.objects.update_or_create(key="analytics", defaults={"enabled": False})
            invalidate()
            audit(request, "modules", None, changed={"analytics": False})
            messages.success(request, "Traffic analytics is off. The numbers so far are kept; turn it on again in "
                                      "System › Modules.")
            return redirect("/system/modules/")
        if request.POST.get("action") == "clear":
            n = TrafficStat.objects.all().delete()[0]
            audit(request, "analytics.clear", None, rows=n)
            messages.success(request, f"All traffic numbers deleted ({n} rows).")
            return redirect("/analytics/settings/")
        for f in ("box_flows", "routers", "privacy"):
            setattr(s, f, bool(request.POST.get(f)))
        try:
            lat, lon = request.POST.get("home_lat", "").strip(), request.POST.get("home_lon", "").strip()
            s.home_lat = max(-90.0, min(90.0, float(lat))) if lat else None
            s.home_lon = max(-180.0, min(180.0, float(lon))) if lon else None
            s.keep_days = max(7, min(int(request.POST.get("keep_days") or 90), 400))
        except ValueError:
            messages.error(request, "Latitude, longitude and days must be numbers.")
            return redirect("/analytics/settings/")
        s.save()
        audit(request, "analytics.settings", s, box_flows=s.box_flows, routers=s.routers, privacy=s.privacy)
        messages.success(request, "Saved.")
        return redirect("/analytics/settings/")


# ---------------------------------------------------------------------- JSON for the pages
def api_overview(request):
    r, source = _args(request)
    now = timezone.now()
    devices = _label_devices(queries.top("device", r, source, 10, now))
    countries = _label_countries(queries.top("country", r, source, 12, now))
    flow = queries.flow_diagram(r, source, 6, now)
    names = queries.device_names(sorted({l["from"][2:] for l in flow["links"] if l["from"].startswith("d:")}))
    for l in flow["links"]:
        for end in ("from", "to"):
            k = l[end]
            if k.startswith("d:") and k[2:] in names:
                l[end + "_label"] = names[k[2:]]["label"] or names[k[2:]]["addr"]
            elif k.startswith("c:"):
                l[end + "_label"] = f"{geo.flag(k[2:])} {geo.name(k[2:]) if k[2:] != '??' else 'Unknown'}".strip()
    return JsonResponse({
        "range": r, "source": source, "totals": queries.totals(r, source, now), "timeline": queries.timeline(r, source, now),
        "services": queries.top("service", r, source, 8, now), "devices": devices, "countries": countries,
        "protos": queries.top("proto", r, source, 6, now), "heatmap": queries.heatmap(source, 4, now),
        "flow": flow, "insights": queries.insights(r, source, now), "meter": cache.get("analytics:meter"),
        "privacy": AnalyticsSettings.get().privacy})


def api_map(request):
    r, source = _args(request)
    now = timezone.now()
    countries = _label_countries(queries.top("country", r, source, 250, now))
    remotes = queries.top("remote", r, source, 15, now)
    for i in remotes:
        i["cc"] = geo.country(i["key"])
        i["flag"], i["name"] = geo.flag(i["cc"]), geo.name(i["cc"]) if i["cc"] else "Unknown"
    knocks = _label_countries(queries.top("in_country", r, source, 60, now))
    return JsonResponse({"range": r, "home": threats.home(), "countries": countries, "remotes": remotes,
                         "knocks": knocks, "totals": queries.totals(r, source, now)})


def api_threats(request):
    hours = int(request.GET.get("hours") or 24)
    hours = hours if hours in (1, 6, 24, 168, 720) else 24
    return JsonResponse(threats.summary(hours))


def api_feed(request):
    since = request.GET.get("since")
    try:
        since = datetime.datetime.fromisoformat(since) if since else None
    except ValueError:
        since = None
    return JsonResponse({"events": threats.feed(since), "now": timezone.now().isoformat()})


def api_series(request):
    """One key's traffic over time (Explorer's sparkline and drill-down)."""
    r, source = _args(request)
    kind = request.GET.get("kind") if request.GET.get("kind") in DIMS else "device"
    key = request.GET.get("key", "")[:96]
    now = timezone.now()
    label, length, step = queries.RANGES[r]
    if length > datetime.timedelta(hours=collect.MINUTE_HOURS):
        step = max(step, 3600)          # past 6 hours the rows are hourly: smaller buckets would be mostly empty
    since = now - length
    q = queries._rows(kind, r, source, now).filter(key=key)
    start = int(since.timestamp()) // step * step
    buckets = {t: 0 for t in range(start, int(now.timestamp()) + 1, step)}
    for at, b in q.values_list("at", "bytes"):
        t = int(at.timestamp()) // step * step
        if t in buckets:
            buckets[t] += b
    drill = []
    if kind == "device":
        drill = [{"key": i["key"].split("|", 1)[1], "bytes": i["bytes"]}
                 for i in queries.top("dev_svc", r, source, 400, now) if i["key"].startswith(key + "|")][:12]
    elif kind == "service":
        drill = [{"key": i["key"].split("|", 1)[1], "bytes": i["bytes"]}
                 for i in queries.top("svc_cc", r, source, 400, now) if i["key"].startswith(key + "|")][:12]
        _label_countries(drill)
    elif kind == "country":
        drill = [{"key": i["key"].split("|", 1)[0], "bytes": i["bytes"]}
                 for i in queries.top("svc_cc", r, source, 400, now) if i["key"].endswith("|" + key)][:12]
    return JsonResponse({"points": [[t, b] for t, b in buckets.items()], "step": step, "drill": drill,
                         "drill_kind": {"device": "service", "service": "country", "country": "service"}.get(kind)})


urlpatterns = [
    path("", Overview.as_view(), name="analytics"),
    path("map/", WorldMap.as_view()),
    path("threats/", ThreatMap.as_view()),
    path("explore/", Explore.as_view()),
    path("settings/", Settings.as_view()),
    path("api/overview", api_overview),
    path("api/map", api_map),
    path("api/threats", api_threats),
    path("api/feed", api_feed),
    path("api/series", api_series),
]
