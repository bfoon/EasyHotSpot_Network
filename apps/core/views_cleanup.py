"""System › Clean-up (apps/core/cleanup.py): every clean-up with what it would remove, its list, and the settings."""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views import View

from . import cleanup as C
from .models import role_of


def _who(request):
    u = request.user
    return (u.get_full_name() or u.get_username()) if u.is_authenticated else ""


def _can(request):
    return role_of(request.user) in ("admin", "superadmin")


class CleanupView(View):
    def get(self, request):
        look = request.GET.get("look") == "routers"
        rows = C.overview(look_at_routers=look)
        groups = []
        for key, title, icon, what in C.GROUPS:
            items = [r for r in rows if r["group"] == key]
            groups.append({"key": key, "title": title, "icon": icon, "what": what, "rows": items,
                           "count": sum(r["count"] or 0 for r in items), "size": sum(r["size"] or 0 for r in items)})
        disk = C.disk(fresh=request.GET.get("fresh") == "1")
        safe_now = [r for r in rows if r["safe"] and r["count"] and not r["routers"]]
        return render(request, "core/cleanup.html", {
            "groups": groups, "disk": disk, "s": C.get_settings(), "history": list(reversed(C.history()))[:40],
            "safe_now": safe_now, "safe_count": sum(r["count"] for r in safe_now), "can": _can(request),
            "sweeps": C.SWEEPS, "looked": look})

    def post(self, request):
        if not _can(request):
            messages.error(request, "Only an administrator can clear things.")
            return redirect("/system/cleanup/")
        do = request.POST.get("do", "")
        if do == "settings":
            C.save_settings({"enabled": request.POST.get("enabled") == "on", "at": request.POST.get("at"),
                             "codes_days": request.POST.get("codes_days"), "unsold_days": request.POST.get("unsold_days"),
                             "sessions_days": request.POST.get("sessions_days"), "sweeps": request.POST.getlist("sweeps")})
            messages.success(request, "Saved.")
        elif do == "safe":
            done, freed = 0, 0
            for sid in request.POST.getlist("sweep"):
                if sid in C.SWEEPS and C.SWEEPS[sid]["safe"] and not C.SWEEPS[sid]["routers"]:
                    try:
                        res = C.run(sid, by=_who(request))
                    except (ValueError, RuntimeError) as e:
                        messages.error(request, f"{C.SWEEPS[sid]['title']}: {e}")
                        continue
                    done += res["count"]
                    freed += res["freed"]
            messages.success(request, f"Cleared {done} item{'s' if done != 1 else ''}"
                                      + (f", freed {C.human(freed)}" if freed else "") + ".")
        return redirect("/system/cleanup/")


class SweepView(View):
    def get(self, request, sid):
        if sid not in C.SWEEPS:
            raise Http404
        try:
            p = C.plan(sid)
        except Exception as e:                           # noqa: BLE001
            p = {"id": sid, **{k: C.SWEEPS[sid][k] for k in ("title", "what", "safe", "group")}, "count": 0, "size": 0,
                 "items": [], "errors": [str(e)[:300]]}
        return render(request, "core/cleanup_sweep.html", {"p": p, "can": _can(request),
                                                            "routers": C.SWEEPS[sid]["routers"]})

    def post(self, request, sid):
        if sid not in C.SWEEPS:
            raise Http404
        if not _can(request):
            messages.error(request, "Only an administrator can clear things.")
            return redirect(f"/system/cleanup/{sid}/")
        try:
            res = C.run(sid, by=_who(request))
        except (ValueError, RuntimeError) as e:
            messages.error(request, str(e))
            return redirect(f"/system/cleanup/{sid}/")
        text = f"{res['title']}: {res['count']} item{'s' if res['count'] != 1 else ''} cleared" + (
            f", {C.human(res['freed'])} freed" if res["freed"] else "") + "."
        (messages.warning if res["errors"] else messages.success)(request, text + (
            " Not everything: " + "; ".join(res["errors"][:3]) if res["errors"] else ""))
        return redirect("/system/cleanup/")
