"""Hotspot › IP bindings (/hotspot/bindings/): every binding on this box and on each MikroTik, who made it, and the
time limits the box keeps.

GET  /hotspot/bindings/                         the page
GET  /hotspot/bindings/place/<key>/             what is on one place now (key: "box" or a router's id)
GET  /hotspot/bindings/place/<key>/devices/     devices to pick from
POST /hotspot/bindings/place/<key>/adopt/       give an end to a binding the box did not make
POST /hotspot/bindings/new/                     a new binding
POST /hotspot/bindings/<id>/do/                 extend · set_end · pause · resume · end · put_back · forget
"""
import json
import uuid

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.core.models import audit

from .models import IpBinding
from .services import bindings as B


def _body(request):
    try:
        return json.loads(request.body or b"{}") if request.content_type == "application/json" else request.POST.dict()
    except ValueError:
        return {}


def _err(e, status=400):
    from apps.mikrotik.services.routeros import router_message
    return JsonResponse({"ok": False, "error": str(e) if isinstance(e, B.BindingError) else router_message(e)}, status=status)


def _row_json(r):
    rec = r.get("record")
    return {k: v for k, v in r.items() if k != "record"} | {"binding": B.as_json(rec) if rec else None}


@require_GET
def page(request):
    now = timezone.now()
    live = IpBinding.objects.exclude(state__in=("ended", "gone"))
    stats = {"on": live.filter(state="on").count(),
             "ending": live.filter(ends_at__gt=now, ends_at__lte=now + timezone.timedelta(hours=24)).count(),
             "later": live.filter(state="scheduled").count(),
             "problems": IpBinding.objects.filter(state__in=("failed", "gone")).count()}
    history = IpBinding.objects.filter(state="ended", ended_at__gte=now - timezone.timedelta(days=30)).select_related("router", "by")[:60]
    return render(request, "hotspot/bindings.html", {"places": [{"key": p["key"], "name": p["name"], "can_change": p["can_change"]}
                                                                for p in B.places()],
                                                     "stats": stats, "history": [B.as_json(b) for b in history]})


@require_GET
def place_data(request, key):
    try:
        info = B.read(key)
    except B.BindingError as e:
        return _err(e, 404)
    return JsonResponse({"ok": info["ok"], "error": info["error"], "key": info["key"], "name": info["name"],
                         "can_change": info["can_change"], "rows": [_row_json(r) for r in info["rows"]],
                         "waiting": [B.as_json(b) for b in info["waiting"]]})


@require_GET
def place_devices(request, key):
    try:
        return JsonResponse({"ok": True, "devices": B.devices(key)})
    except Exception as e:                                  # noqa: BLE001
        return _err(e)


@require_POST
def create(request):
    d = _body(request)
    try:
        b = B.create(d, by=request.user)
    except Exception as e:                                  # noqa: BLE001
        return _err(e)
    audit(request, "hotspot.binding.add", b, where=b.where, mac=b.mac, address=b.address, kind=b.kind,
          ends=b.ends_at.isoformat() if b.ends_at else "")
    return JsonResponse({"ok": True, "binding": B.as_json(b)})


@require_POST
def adopt(request, key):
    d = _body(request)
    try:
        b = B.adopt(key, d.get("row"), by=request.user, ends_at=d.get("ends_at") or None, duration=d.get("duration") or None,
                    at_end=d.get("at_end") or "remove", name=d.get("name") or "", time_from=d.get("time_from"),
                    time_to=d.get("time_to"), days=d.get("days"))
    except Exception as e:                                  # noqa: BLE001
        return _err(e)
    audit(request, "hotspot.binding.adopt", b, where=b.where, ends=b.ends_at.isoformat() if b.ends_at else "")
    return JsonResponse({"ok": True, "binding": B.as_json(b)})


ACTIONS = {"extend", "set_end", "pause", "resume", "end", "put_back", "forget"}


@require_POST
def act(request, pk):
    try:
        uuid.UUID(str(pk))
        b = IpBinding.objects.select_related("router", "by").get(pk=pk)
    except (ValueError, IpBinding.DoesNotExist):
        raise Http404
    d = _body(request)
    action = d.get("action", "")
    if action not in ACTIONS:
        return JsonResponse({"ok": False, "error": "Unknown action."}, status=400)
    try:
        if action == "extend":
            B.extend(b, d.get("duration") or "1h")
        elif action == "set_end":
            B.set_end(b, ends_at=d.get("ends_at") or None, duration=d.get("duration") or None)
        elif action == "pause":
            B.pause(b)
        elif action == "resume":
            B.resume(b)
        elif action == "end":
            B.end_now(b)
        elif action == "put_back":
            B.put_back(b)
        elif action == "forget":
            audit(request, "hotspot.binding.forget", b, where=b.where, mac=b.mac)
            B.forget(b)
            return JsonResponse({"ok": True, "binding": None})
    except Exception as e:                                  # noqa: BLE001
        return _err(e)
    audit(request, f"hotspot.binding.{action}", b, where=b.where, ends=b.ends_at.isoformat() if b.ends_at else "")
    return JsonResponse({"ok": True, "binding": B.as_json(b)})


urlpatterns = [
    path("bindings/", page),
    path("bindings/new/", create),
    path("bindings/place/<str:key>/", place_data),
    path("bindings/place/<str:key>/devices/", place_devices),
    path("bindings/place/<str:key>/adopt/", adopt),
    path("bindings/<str:pk>/do/", act),
]
