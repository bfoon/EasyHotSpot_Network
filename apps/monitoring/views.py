import json

from django.contrib import messages
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views import View
from django.views.generic import RedirectView

from apps.core.crud import Crud

from . import watch
from .models import Alert, AlertChannel, WanEvent
from .services import notify, series


class MonitoringView(View):
    def get(self, request):
        from apps.network.models import WanLink
        found = watch.groups()
        return render(request, "monitoring/index.html", {
            "word": watch.word(found), "groups": found, "seen": watch.seen(), "ranges": watch.RANGES, "upto": timezone.now().isoformat(),
            "wan_events": WanEvent.objects.all()[:200], "lines": WanLink.objects.count(),
            "channels": AlertChannel.objects.filter(enabled=True).count()})

    def post(self, request):
        a, n = request.POST.get("action"), 0
        if a == "ack_all":
            # only what was on the page: an alert that came in meanwhile stays
            q = Alert.objects.filter(acknowledged=False)
            upto = parse_datetime(request.POST.get("upto", "") or "")
            n = (q.filter(created__lte=upto) if upto and timezone.is_aware(upto) else q).update(acknowledged=True)
        elif a in ("ack", "unack"):
            n = watch.mark(request.POST.get("alert", "").split(","), a == "ack")
        elif a == "test":
            notify("warning", "test", "Test alert from EasyHotSpot", "If you can read this, alerts work.", 0)
            messages.success(request, "Test alert sent to all channels.")
        if request.headers.get("x-requested-with") == "fetch":
            return JsonResponse({"ok": True, "n": n})
        return redirect("/monitoring/")


class SceneView(View):
    """The picture of the page: everything between then and now, in the same steps."""
    def get(self, request):
        r = JsonResponse(watch.scene(watch.minutes_of(request.GET.get("minutes"))))
        r["Cache-Control"] = "no-store"
        return r


class SeriesView(View):
    def get(self, request):
        minutes = int(request.GET.get("minutes", 60))
        keys = request.GET.getlist("key")
        return JsonResponse({k: series(k, minutes) for k in keys[:12]})


class LiveView(View):
    def get(self, request):
        if request.GET.get("format") == "json":
            from apps.hotspot.models import Session
            from apps.network.models import WanLink
            live = cache.get("ehs:live") or {}
            top = Session.objects.filter(status="active").order_by("-rate_down_bps")[:10]
            return JsonResponse({
                "live": live,
                "wans": [{"name": w.name, "iface": w.iface, "up": w.is_up, "rtt": w.last_rtt, "loss": w.last_loss,
                          "rx": live.get(f"if:{w.iface}:rx", 0), "tx": live.get(f"if:{w.iface}:tx", 0)}
                         for w in WanLink.objects.filter(enabled=True)],
                "top": [{"label": s.label, "ip": s.ip, "down": s.rate_down_bps, "up": s.rate_up_bps} for s in top],
            })
        return render(request, "monitoring/live.html")


class ChannelCrud(Crud):
    model = AlertChannel
    slug = "channels"
    title = "Alert channels"
    icon = "bi-bell"
    fields = ["kind", "target", "token", "min_level", "scope", "enabled"]
    columns = ["kind", "target", "min_level", "scope", "enabled"]

    @classmethod
    def base_url(cls):
        return "/monitoring/channels/"


urlpatterns = [
    path("", MonitoringView.as_view()),
    path("alerts/", RedirectView.as_view(url="/monitoring/")),      # Easy linked here until 29 Dec 2026: old chats still do
    path("scene/", SceneView.as_view()),
    path("series/", SeriesView.as_view()),
    path("live/", LiveView.as_view()),
    *ChannelCrud.urls(),
]
