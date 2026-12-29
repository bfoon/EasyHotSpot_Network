import json

from django.contrib import messages
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.views import View
from django.views.generic import RedirectView

from apps.core.crud import Crud

from .models import Alert, AlertChannel, MetricSample, WanEvent
from .services import notify, series


class MonitoringView(View):
    def get(self, request):
        from apps.network.models import WanLink
        keys = sorted(set(MetricSample.objects.values_list("key", flat=True).distinct()[:200]))
        return render(request, "monitoring/index.html", {
            "alerts": Alert.objects.all()[:100], "channels": AlertChannel.objects.all(),
            "wan_events": WanEvent.objects.all()[:30], "wans": WanLink.objects.all(),
            "keys": keys})

    def post(self, request):
        a = request.POST.get("action")
        if a == "ack_all":
            Alert.objects.filter(acknowledged=False).update(acknowledged=True)
        elif a == "ack":
            Alert.objects.filter(pk=request.POST.get("alert")).update(acknowledged=True)
        elif a == "test":
            notify("warning", "test", "Test alert from EasyHotSpot", "If you can read this, alerts work.", 0)
            messages.success(request, "Test alert sent to all channels.")
        return redirect("/monitoring/")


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
    path("series/", SeriesView.as_view()),
    path("live/", LiveView.as_view()),
    *ChannelCrud.urls(),
]
