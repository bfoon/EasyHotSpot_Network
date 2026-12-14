"""Help › Ask TapTap support: anyone signed in to the box can ask a person at TapTap for help.

The request (and the box's health report, unless left out) goes to TapTap support at once through the fleet check-in
(apps/taptap/fleet.py); answers come back to this page, to the Help button's badge and as a box notification.
Administrators see every request of the box; other people see their own."""
import json

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views import View

from apps.core.models import audit, role_of

from . import fleet
from .models import FleetCheckin, SupportRequest

ADMINS = ("superadmin", "admin")


def _mine(request):
    qs = SupportRequest.objects.prefetch_related("messages")
    if role_of(request.user) in ADMINS:
        return qs
    return qs.filter(by=request.user)


def _send_now():
    """Try to hand it to TapTap while the person waits (a few seconds); else the check-in sends it within a minute."""
    try:
        return fleet.checkin(force=True, timeout=8) is not None
    except Exception:                            # never an error page for a help request: it is saved already
        return False


class SupportView(View):
    def get(self, request):
        reqs = list(_mine(request)[:40])
        open_id = request.GET.get("r") or ""
        current = next((r for r in reqs if str(r.pk) == open_id), None) or (reqs[0] if reqs and reqs[0].unread else None)
        if current and current.unread:
            SupportRequest.objects.filter(pk=current.pk).update(unread=False)
            current.unread = False
        fc = FleetCheckin.get()
        u = request.user
        return render(request, "help/support.html", {
            "title": "Ask TapTap support", "reqs": reqs, "current": current, "fc": fc,
            "categories": SupportRequest.CATEGORIES, "from_page": (request.GET.get("from") or "")[:300],
            "me": {"name": u.get_full_name() or u.username, "email": u.email},
            "preview": json.dumps(fleet.health(), indent=1, default=str)[:6000],
            "open_count": sum(1 for r in reqs if r.status != "solved"),
        })

    def post(self, request):
        a = request.POST.get("action")
        try:
            if a == "ask":
                req = fleet.ask(request.POST.get("message", ""), user=request.user,
                                category=request.POST.get("category", "other"), urgent=request.POST.get("urgent") == "on",
                                name=request.POST.get("name", ""), phone=request.POST.get("phone", ""),
                                email=request.POST.get("email", ""), page=request.POST.get("page", ""),
                                with_health=request.POST.get("health", "on") == "on")
                audit(request, "support-ask", req, category=req.category, urgent=req.urgent)
                if _send_now():
                    req.refresh_from_db()
                    messages.success(request, f"Sent to TapTap support{(' — reference ' + req.ref) if req.ref else ''}. "
                                              "Their answer appears here, and the Help button shows it.")
                else:
                    messages.warning(request, "Saved. TapTap can't be reached right now — the box sends it by itself "
                                              "as soon as the internet line lets it.")
                return redirect(f"/help/support/?r={req.pk}#req-{req.pk}")
            ids = fleet._uuids([request.POST.get("request")])
            req = _mine(request).filter(pk=ids[0]).first() if ids else None
            if not req:
                raise Http404("No such request")
            if a == "reply":
                fleet.reply(req, request.POST.get("body", ""), user=request.user)
                _send_now()
                messages.success(request, "Sent to TapTap support.")
            elif a == "solve":
                fleet.solve(req, True)
                _send_now()
                messages.success(request, "Marked as solved — thank you. TapTap support sees it too.")
            elif a == "reopen":
                fleet.solve(req, False)
                _send_now()
                messages.info(request, "Opened again. Add a message to tell TapTap what is still wrong.")
            return redirect(f"/help/support/?r={req.pk}#req-{req.pk}")
        except fleet.FleetError as e:
            messages.error(request, str(e))
        return redirect("/help/support/")
