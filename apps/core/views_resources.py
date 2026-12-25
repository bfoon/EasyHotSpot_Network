"""System › Resources (apps/core/resources.py): who goes first, what each uses, what the box did about it."""
import datetime

from django.contrib import messages
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views import View

from . import resources as R
from .models import ResourceSettings, audit, role_of
from .modules import is_enabled


def _apps():
    if not is_enabled("docker"):
        return []
    from apps.docker.models import WebApp
    return list(WebApp.objects.all())


class ResourcesView(View):
    def get(self, request):
        ev = [{"at": datetime.datetime.fromtimestamp(e["at"], tz=timezone.get_current_timezone()), "text": e["text"]} for e in R.events()]
        return render(request, "core/resources.html", {"snap": R.snapshot(), "s": R.settings(), "modes": ResourceSettings.MODES,
                                                       "events": ev[:15], "apps": _apps(),
                                                       "naps": [(0, "never"), (1, "1 hour"), (4, "4 hours"), (24, "a day"), (72, "3 days")],
                                                       "can": role_of(request.user) in ("admin", "superadmin")})

    def post(self, request):
        if role_of(request.user) not in ("admin", "superadmin"):
            return HttpResponseForbidden("Only an administrator can change this.")
        s = R.settings()
        mode = request.POST.get("mode")
        if mode in dict(ResourceSettings.MODES):
            s.mode = mode
        s.guard, s.relieve = request.POST.get("guard") == "on", request.POST.get("relieve") == "on"
        s.save()
        for a in _apps():
            v = request.POST.get(f"nap_{a.name}")
            if v is not None and v.isdigit() and int(v) != a.sleep_hours:
                a.sleep_hours = min(int(v), 24 * 30)
                a.save(update_fields=["sleep_hours", "updated"])
        audit(request, "resources", s, mode=s.mode)
        from .tasks import resources_tick
        resources_tick.delay()
        messages.success(request, "Saved: the new shares count within a minute.")
        return redirect("/system/resources/")


def live(request):
    return JsonResponse(R.snapshot())
