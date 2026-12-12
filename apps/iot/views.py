"""Sense pages.  Each page is a shell; the work happens in static/iot/*.js over /api/v1/iot/."""
import io
import json
import zipfile
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, HttpResponseForbidden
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
    "lab": ("iot/lab.html", "Device Lab — simulators", True, "bi-joystick"),
}
LAB_DIR = Path(settings.BASE_DIR) / "tools" / "devicelab"
RELEASES = "https://github.com/bfoon/EasyHotSpot_Network/releases"


def _admin(request):
    return role_of(request.user) in ADMIN_ROLES


def lab_zip(request):
    """The Device Lab's source (Python 3.8+, no packages to install): runs on Windows, Linux and macOS."""
    if not _admin(request):
        return HttpResponseForbidden("Only an administrator can download the lab.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(LAB_DIR.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                z.write(p, Path("ehs-devicelab") / p.relative_to(LAB_DIR))
    r = HttpResponse(buf.getvalue(), content_type="application/zip")
    r["Content-Disposition"] = 'attachment; filename="ehs-devicelab.zip"'
    return r


def lab_file(request):
    """A lab file made for this box: its address, the MQTT broker's user and password, a webhook token.  Open it in
    the lab (or: ehs-devicelab run --config ehs-devicelab-box.json) and press Demo / Start all."""
    if not _admin(request):
        return HttpResponseForbidden("Only an administrator can download the lab file.")
    from .models import Gateway, IotSettings
    s = IotSettings.get()
    hook = Gateway.objects.filter(kind="webhook", enabled=True).first() or \
        Gateway.objects.create(kind="webhook", name="Device Lab webhooks", status="waiting")
    host = request.get_host().split(":")[0]
    port = request.get_port()
    body = {"settings": {"box": host, "web_port": int(port) if str(port).isdigit() else 80,
                         "zk_port": 8081 if s.zk_port else 80, "mqtt_host": "", "mqtt_port": 1883,
                         "mqtt_user": s.broker_user, "mqtt_pass": s.broker_password(), "hook_token": hook.token},
            "devices": [], "demo": request.GET.get("demo") == "1"}
    r = HttpResponse(json.dumps(body, indent=1), content_type="application/json")
    r["Content-Disposition"] = 'attachment; filename="ehs-devicelab-box.json"'
    return r


def _page(key):
    tpl, title, admin, icon = PAGES[key]

    def view(request, *a, **kw):
        role = role_of(request.user)
        if role not in VIEW_ROLES:
            return HttpResponseForbidden("Your account has no access to Sense.")
        if admin and role not in ADMIN_ROLES:
            return HttpResponseForbidden("Only an administrator can open this page.")
        return render(request, tpl, {"title": title, "page": key, "icon": icon, "is_admin": role in ADMIN_ROLES,
                                     "can_act": role in ACT_ROLES, "arg": kw.get("arg", ""), "releases": RELEASES})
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
    path("lab/", _page("lab")),
    path("lab/ehs-devicelab.zip", lab_zip),
    path("lab/ehs-devicelab-box.json", lab_file),
    path("hook/<str:token>/", webhook.hook),
    path("hook/<str:token>/<str:device>", webhook.hook),
]
