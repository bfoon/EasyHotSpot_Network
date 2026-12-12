"""Sense pages.  Each page is a shell; the work happens in static/iot/*.js over /api/v1/iot/."""
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import path

from apps.core.models import role_of

from .api import ACT_ROLES, ADMIN_ROLES, VIEW_ROLES
from .gateways import webhook

PAGES = {
    "desk": ("iot/desk.html", "Security desk", False, "bi-display"),
    "incidents": ("iot/incidents.html", "Incidents", False, "bi-exclamation-triangle"),
    "devices": ("iot/devices.html", "Devices & sensors", False, "bi-broadcast-pin"),
    "automations": ("iot/automations.html", "Automations", True, "bi-diagram-2"),
    "editor": ("iot/editor.html", "Automation", True, "bi-diagram-2"),
    "attendance": ("iot/attendance.html", "Attendance", False, "bi-fingerprint"),
    "people": ("iot/people.html", "People & shifts", True, "bi-person-badge"),
    "gateways": ("iot/gateways.html", "Gateways", True, "bi-hdd-network"),
    "settings": ("iot/settings.html", "Sense settings", True, "bi-sliders"),
}


def _page(key):
    tpl, title, admin, icon = PAGES[key]

    def view(request, *a, **kw):
        role = role_of(request.user)
        if role not in VIEW_ROLES:
            return HttpResponseForbidden("Your account has no access to Sense.")
        if admin and role not in ADMIN_ROLES:
            return HttpResponseForbidden("Only an administrator can open this page.")
        return render(request, tpl, {"title": title, "page": key, "icon": icon, "is_admin": role in ADMIN_ROLES,
                                     "can_act": role in ACT_ROLES, "arg": kw.get("arg", "")})
    return view


urlpatterns = [
    path("", lambda r: redirect("/iot/desk/")),
    path("desk/", _page("desk")),
    path("incidents/", _page("incidents")),
    path("devices/", _page("devices")),
    path("automations/", _page("automations")),
    path("automations/<str:arg>/", _page("editor")),
    path("attendance/", _page("attendance")),
    path("people/", _page("people")),
    path("gateways/", _page("gateways")),
    path("settings/", _page("settings")),
    path("hook/<str:token>/", webhook.hook),
    path("hook/<str:token>/<str:device>", webhook.hook),
]
