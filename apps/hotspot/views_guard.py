"""The voucher guard page: ended codes stay ended, whatever a router, TapTap or an old backup says."""
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views import View

from apps.core.models import audit

from .models import HotspotSettings, Voucher, VoucherEvent
from .services import guard

KIND_ICON = {"ended": "bi-hourglass-bottom", "ended_admin": "bi-stop-circle", "time_added": "bi-plus-circle",
             "data_added": "bi-plus-circle", "calendar": "bi-calendar-plus", "renewed": "bi-arrow-counterclockwise",
             "blocked": "bi-shield-x", "login_refused": "bi-door-closed", "removed_copy": "bi-router",
             "usage_found": "bi-search", "request": "bi-question-circle", "deleted": "bi-trash",
             "reopened": "bi-unlock", "removed": "bi-eye-slash", "plan": "bi-arrow-left-right"}
GROUPS = [("", "Everything"), ("protect", "Kept ended"), ("routers", "Routers"), ("admin", "Admin decisions"),
          ("customers", "Refused logins")]
GROUP_KINDS = {"protect": ["blocked", "removed_copy", "deleted"], "routers": ["removed_copy", "usage_found"],
               "admin": ["ended_admin", "time_added", "data_added", "calendar", "renewed", "reopened", "request", "plan"],
               "customers": ["login_refused"]}


class GuardView(View):
    def get(self, request):
        from apps.mikrotik.services import vguard
        group = request.GET.get("g", "")
        q = request.GET.get("q", "").strip()
        ev = VoucherEvent.objects.select_related("voucher")
        if group in GROUP_KINDS:
            ev = ev.filter(kind__in=GROUP_KINDS[group])
        story, found = None, None
        if q:
            found = Voucher.objects.select_related("plan").filter(code__iexact=q).first()
            story = list(VoucherEvent.objects.filter(code__iexact=q).order_by("-created")[:80])
        st = guard.stats(7)
        return render(request, "hotspot/guard.html", {
            "stats": st, "events": ev[:120], "pending": VoucherEvent.objects.filter(pending=True).select_related("voucher")[:50],
            "routers": vguard.summary(), "hs": HotspotSettings.get(), "icons": KIND_ICON, "groups": GROUPS,
            "group": group, "q": q, "story": story, "found": found,
            "removed": Voucher.objects.filter(removed_at__isnull=False).count(),
            "tombs": VoucherEvent.objects.filter(kind="deleted", voucher__isnull=True).count()})

    def post(self, request):
        a = request.POST.get("action")
        by = request.user.get_username() or "admin"
        if a == "sweep":
            from apps.mikrotik.tasks import guard_sweep
            res = guard_sweep.apply(kwargs={}).get() if request.POST.get("now") else None
            if res is None:
                guard_sweep.delay()
                messages.success(request, "Checking every router now — refresh in a minute.")
            else:
                bad = {k: v["error"] for k, v in res.items() if "error" in v}
                took = sum(v.get("ended_removed", 0) for v in res.values() if "error" not in v)
                found = sum(v.get("found", 0) for v in res.values() if "error" not in v)
                messages.success(request, f"Checked {len(res) - len(bad)} router{'s' if len(res) - len(bad) != 1 else ''}: "
                                          f"{took} ended code{'s' if took != 1 else ''} taken off, usage found for {found}.")
                for k, e in bad.items():
                    messages.warning(request, f"{k}: {e}")
            audit(request, "voucher-guard-sweep", None)
        elif a in ("approve", "refuse"):
            ev = VoucherEvent.objects.filter(pk=request.POST.get("event"), pending=True).first()
            if ev:
                with guard.acting(by):
                    guard.resolve(ev, a == "approve", by)
                audit(request, f"voucher-guard-{a}", ev.voucher, code=ev.code)
                messages.success(request, f"{ev.code}: " + ("given again as new." if a == "approve" else "kept as it is."))
        elif a == "setting":
            hs = HotspotSettings.get()
            val = request.POST.get("guard_taptap_reset")
            if val in dict(HotspotSettings._meta.get_field("guard_taptap_reset").choices):
                hs.guard_taptap_reset = val
                hs.save(update_fields=["guard_taptap_reset", "updated"])
                audit(request, "voucher-guard-setting", None, value=val)
                messages.success(request, "Saved.")
        return redirect("/hotspot/guard/" + (f"?q={request.POST.get('q')}" if request.POST.get("q") else ""))
