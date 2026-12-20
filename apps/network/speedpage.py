"""/speed/ — the speed test any phone or laptop on your networks can open (no login): is it the Wi-Fi, or the
internet? It measures the device ↔ box path (the Wi-Fi, the routers, the cables) against this box, then — when the
device has internet — the internet through the same path. The result is kept and listed in Network › Doctor & tools.

/speed/blob/?bytes=N  bytes that don't compress (also what a MikroTik downloads for the router test)
/speed/up/            takes an upload and throws it away
/speed/ping/          an empty answer, to time the delay
/speed/result/        the device sends its result

Only addresses of the box's own networks (private ones) may use it: from the internet it answers 403.
"""
import ipaddress
import json
import os
import threading
import time

from django.http import HttpResponse, HttpResponseForbidden, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

CHUNK = os.urandom(1 << 16)           # 64 KB repeated: random, and repeated further apart than gzip looks
MAX_DOWN = 200 * 1000 * 1000
MAX_UP = 30 * 1000 * 1000
_busy = threading.BoundedSemaphore(6)


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _local(request):
    try:
        a = ipaddress.ip_address(_ip(request))
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a in ipaddress.ip_network("100.64.0.0/10")


def _guard(view):
    def wrapped(request, *a, **kw):
        if not _local(request):
            return HttpResponseForbidden("The speed test is for the box's own networks.")
        return view(request, *a, **kw)
    wrapped.__name__ = view.__name__
    return wrapped


def _nocache(r):
    r["Cache-Control"] = "no-store, no-transform"
    r["X-Accel-Buffering"] = "no"
    return r


@_guard
def page(request):
    from apps.core.models import ApplianceSettings
    return render(request, "network/speed_device.html", {"business": ApplianceSettings.get().business_name,
                                                         "ip": _ip(request)})


@_guard
def blob(request):
    try:
        n = max(1, min(int(request.GET.get("bytes", 1_000_000)), MAX_DOWN))
    except ValueError:
        n = 1_000_000
    if not _busy.acquire(timeout=5):
        return HttpResponse("busy", status=503)

    def stream():
        left = n
        while left > 0:
            piece = CHUNK if left >= len(CHUNK) else CHUNK[:left]
            left -= len(piece)
            yield piece

    r = _Blob(stream(), content_type="application/octet-stream")
    r["Content-Length"] = str(n)
    return _nocache(r)


class _Blob(StreamingHttpResponse):
    """Gives its place back when the answer is closed — sent in full, or the device went away."""
    _released = False

    def close(self):
        if not self._released:
            self._released = True
            _busy.release()
        super().close()


@csrf_exempt
@require_POST
@_guard
def up(request):
    got, t0 = 0, time.monotonic()
    while got < MAX_UP:
        piece = request.read(1 << 16)
        if not piece:
            break
        got += len(piece)
    return _nocache(JsonResponse({"bytes": got, "seconds": round(time.monotonic() - t0, 3)}))


@_guard
def ping(request):
    return _nocache(HttpResponse("", content_type="text/plain"))


@csrf_exempt
@require_POST
@_guard
def result(request):
    from django.core.cache import cache

    from apps.network import nettools as nt
    ip = _ip(request)
    if cache.get(f"speed:res:{ip}"):
        return JsonResponse({"ok": True, "kept": False})
    cache.set(f"speed:res:{ip}", 1, 30)
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"ok": False}, status=400)

    def num(k):
        try:
            v = float(d.get(k))
            return round(v, 2) if 0 <= v < 100000 else None
        except (TypeError, ValueError):
            return None

    from apps.hotspot.models import Session
    s = Session.objects.filter(status="active", ip=ip).first()
    res = {"ip": ip, "lan_down": num("lan_down"), "lan_up": num("lan_up"), "lan_ms": num("lan_ms"),
           "lan_jitter": num("lan_jitter"), "net_down": num("net_down"), "net_ms": num("net_ms"),
           "agent": request.META.get("HTTP_USER_AGENT", "")[:160], "who": s.label if s else "",
           "plan_mbps": nt.plan_mbps(s.down_kbps) if s else None, "router": s.nas.name if s and s.nas_id else ""}
    res["verdict"] = device_verdict(res)
    nt.save_test("device", f"{res['who'] or ip}: Wi-Fi {nt.fmt(res['lan_down'])}" +
                 (f", internet {nt.fmt(res['net_down'])}" if res["net_down"] else ""), res, source="device",
                 summary={"lan": res["lan_down"], "net": res["net_down"], "ms": res["lan_ms"]})
    return JsonResponse({"ok": True, "kept": True, "verdict": res["verdict"]})


def device_verdict(r):
    lan, net, ms, plan = r.get("lan_down"), r.get("net_down"), r.get("lan_ms"), r.get("plan_mbps")
    if lan is not None and lan < 5:
        return "wifi"                     # the device's own link is the narrowest: Wi-Fi signal, distance, crowding
    if ms is not None and ms > 50:
        return "wifi-delay"
    if net is None:
        return "untested"                 # no internet yet (not logged in), or the test server unreachable
    if net is not None and plan and net >= 0.8 * plan:
        return "plan"                     # it gets what its plan gives
    if net is not None and lan and net < 0.5 * lan:
        return "internet"
    return "fine"


urlpatterns = [
    path("", page),
    path("blob/", blob),
    path("up/", up),
    path("ping/", ping),
    path("result/", result),
]
