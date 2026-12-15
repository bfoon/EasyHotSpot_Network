"""System › TapTap CDN: lend disk space, see what the box keeps, delivers and earns."""
import datetime
import re

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import path

from apps.core.models import audit, role_of

from . import core as K
from .models import CdnObject, CdnSettings, CdnTransfer

KINDS = {"taptap": ("TapTap", "bi-cloud"), "release": ("EasyHotSpot update", "bi-arrow-repeat"),
         "app": ("App", "bi-phone"), "partner": ("Partner", "bi-film"), "public": ("Public update", "bi-windows")}


def _admin(request):
    u = request.user
    return u.is_authenticated and role_of(u) in ("admin", "superadmin")


def _gb(b):
    return round((b or 0) / K.GB, 2)


def page(request):
    if not _admin(request):
        return redirect_to_login(request.get_full_path())
    s = CdnSettings.get()
    if request.method == "POST":
        return _post(request, s)
    store = K.Store(K.folder(s))
    used = store.used()
    objs = list(CdnObject.objects.exclude(state="dropped"))
    for o in objs:
        o.kind_label, o.kind_icon = KINDS.get(o.kind, (o.kind or "File", "bi-file-earmark"))
    m = K.month(s)
    tier, nxt = m.get("tier"), m.get("next")
    progress = 0
    if nxt:
        lo = (tier or {}).get("gb", 0)
        progress = max(0, min(100, int(100 * (m.get("gb", 0) - lo) / max(0.01, nxt["gb"] - lo))))
    totals = CdnObject.objects.aggregate(c=Sum("served_bytes"), p=Sum("peer_bytes"))
    ctx = {"title": "TapTap CDN", "s": s, "used_gb": _gb(used), "pct": min(100, int(100 * used / (s.space_gb * K.GB)))
           if s.space_gb else 0, "objects": objs, "kinds": KINDS, "month": m, "tier": tier, "next": nxt,
           "progress": progress, "quiet": K.quiet(s), "busy": K.busy_percent(), "line_mbps": K.line_kbps() // 1000,
           "fill_mbps": K.fill_limit_mbps(s), "serve_mbps": K.serve_limit_mbps(s),
           "transfers": CdnTransfer.objects.all()[:12], "status": s.status or {}, "reach": s.reach or {},
           "customers_gb": _gb(totals["c"]), "boxes_gb": _gb(totals["p"]),
           "ready": sum(1 for o in objs if o.state == "ready"), "keys_in_memory": K.keys_dir().startswith("/dev/shm"),
           "synced": datetime.datetime.fromtimestamp((s.status or {})["last_sync"], tz=datetime.timezone.utc)
           if (s.status or {}).get("last_sync") else None,
           "disk_gb": _disk_gb(s),
           "payouts": [{**p, "label": _month_label(p.get("month"))} for p in (s.status or {}).get("payouts") or []
                       if isinstance(p, dict)]}
    return render(request, "cdn/index.html", ctx)


def _disk_gb(s):
    """How big the disk the CDN folder is on: the slider goes that far."""
    import os
    import shutil
    path = K.folder(s)
    while path and not os.path.isdir(path):
        path = os.path.dirname(path)
    try:
        return max(10, shutil.disk_usage(path or "/").total // K.GB)
    except OSError:
        return 2000


def _month_label(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10]).strftime("%b %Y")
    except ValueError:
        return str(v or "")[:7]


def _post(request, s):
    a = request.POST.get("action")
    if a == "save":
        was = s.enabled
        s.enabled = request.POST.get("enabled") == "on"
        s.space_gb = max(5, min(100000, int(request.POST.get("space_gb") or s.space_gb)))
        s.quiet_mode = request.POST.get("quiet_mode") if request.POST.get("quiet_mode") in dict(s.QUIET) else "auto"
        s.quiet_from = max(0, min(23, int(request.POST.get("quiet_from") or 0)))
        s.quiet_to = max(0, min(23, int(request.POST.get("quiet_to") or 6)))
        s.busy_percent = max(5, min(90, int(request.POST.get("busy_percent") or 30)))
        s.fill_mbps = max(0, int(request.POST.get("fill_mbps") or 0))
        s.serve_peers = request.POST.get("serve_peers") == "on"
        s.serve_mbps = max(0, int(request.POST.get("serve_mbps") or 0))
        s.open_router = request.POST.get("open_router") == "on"
        s.payout = "wave" if request.POST.get("payout") == "wave" else "credit"
        wave = re.sub(r"[^\d+]", "", request.POST.get("wave_number") or "")
        if s.payout == "wave" and not re.match(r"^\+\d{8,15}$", wave):
            messages.error(request, "Give the Wave number with its country code, e.g. +2207001234.")
            return redirect("/cdn/")
        s.wave_number, s.wave_name = wave[:20], (request.POST.get("wave_name") or "")[:120]
        s.save()
        audit(request, "cdn-settings", None, enabled=s.enabled, space_gb=s.space_gb, payout=s.payout)
        if s.enabled and not was:
            messages.success(request, "Welcome to the TapTap CDN. Press Apply to start its service and open its port; "
                                      "the box fills at its first quiet moment.")
        elif was and not s.enabled:
            messages.success(request, "The box left the CDN: it drops what it kept at the next sync.")
        else:
            messages.success(request, "Saved.")
    elif a == "sync":
        try:
            K.sync(s)
            messages.success(request, "TapTap has the box's news, and the box has its plan.")
        except K.CdnError as e:
            messages.error(request, str(e))
    elif a == "reach":
        s.reach = K.check_reach(s)
        CdnSettings.objects.filter(pk=s.pk).update(reach=s.reach)
        messages.success(request, "Other boxes can reach this one." if s.reach.get("reachable") else
                         "Other boxes can't reach this one: it still serves its own customers and is paid for that.")
    return redirect("/cdn/")


urlpatterns = [path("", page)]
