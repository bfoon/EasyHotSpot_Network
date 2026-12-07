import io
import json
import os
import sys
import time
import zipfile

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.core.models import audit, role_of

from . import services
from .models import LabRun, LabSettings

SIM_DIR = os.path.join(settings.BASE_DIR, "simulator")


def _sim():
    if SIM_DIR not in sys.path:
        sys.path.insert(0, SIM_DIR)
    import ehs_sim.scenario as scenario
    from ehs_sim.personas import kinds
    return scenario, kinds


class AdminOnly(View):
    def dispatch(self, request, *a, **kw):
        if role_of(request.user) not in ("admin", "superadmin"):
            return HttpResponseForbidden("The lab is for administrators")
        return super().dispatch(request, *a, **kw)


class LabView(AdminOnly):
    def get(self, request):
        ls = LabSettings.get()
        state = None
        up = services.engine_up()
        if up:
            try:
                state = services.engine_call("GET", "/api/state", timeout=4)
            except services.EngineError:
                state = None
        scenario, kinds = _sim()
        token = services.lab_user()[1] if ls.enabled else ""
        box = request.get_host().split(":")[0]
        return render(request, "lab/index.html", {
            "ls": ls, "up": up, "state": state, "runs": LabRun.objects.all()[:25],
            "scenarios": scenario.catalogue(), "personas": kinds(), "token": token, "box": box,
            "left": services.leftovers(), "running": bool(state and state.get("status") in ("preparing", "running", "stopping")),
        })

    def post(self, request):
        ls = LabSettings.get()
        act = request.POST.get("action")
        if act == "enable":
            ls.enabled = True
            ls.save()
            services.lab_user()
            audit(request, "lab.enable")
            messages.success(request, "Lab enabled.")
        elif act == "disable":
            ls.enabled = False
            ls.save()
            try:
                services.engine_service("stop")
            except Exception:
                pass
            audit(request, "lab.disable")
            messages.info(request, "Lab disabled. The lab token no longer works.")
        elif act == "settings":
            ls.quiet_drills = bool(request.POST.get("quiet_drills"))
            ls.auto_cleanup = bool(request.POST.get("auto_cleanup"))
            ls.max_devices = max(1, min(int(request.POST.get("max_devices") or ls.max_devices), 20000))
            ls.save()
            messages.success(request, "Lab settings saved.")
        elif act == "rotate":
            services.rotate_token()
            audit(request, "lab.rotate_token")
            messages.success(request, "New lab token issued — external labs need the new one.")
        elif act == "cleanup":
            res = services.cleanup()
            audit(request, "lab.cleanup", **res)
            messages.success(request, "Lab data removed: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in res.items()
                                                                          if isinstance(v, int) and v))
        elif act == "stop":
            try:
                services.engine_call("POST", "/api/stop", {})
                messages.info(request, "Stopping: devices are leaving and releasing their addresses.")
            except services.EngineError as e:
                messages.error(request, str(e))
        elif act == "engine_off":
            try:
                services.engine_service("stop")
                messages.info(request, "Lab engine stopped.")
            except Exception as e:
                messages.error(request, f"Could not stop the engine: {e}")
        elif act == "start":
            if not ls.enabled:
                messages.error(request, "Enable the lab first.")
                return redirect("/lab/")
            try:
                start_builtin(request, request.POST.get("scenario", "smoke-test"), request.POST.get("devices"),
                              request.POST.get("duration"))
            except Exception as e:
                messages.error(request, f"Could not start: {e}")
                return redirect("/lab/")
            return redirect("/lab/live/")
        return redirect("/lab/")


def start_builtin(request, key, devices=None, duration=None, extra=None):
    ls = LabSettings.get()
    body = {"scenario": key}
    body.update(extra or {})
    if devices:
        body["devices"] = int(devices)
    if duration:
        body["duration"] = f"{int(duration)}m" if str(duration).isdigit() else duration
    scenario, _ = _sim()
    n = int(body.get("devices") or scenario.load(key)["devices"])
    if n > ls.max_devices:
        raise ValueError(f"{n} devices is more than the built-in limit ({ls.max_devices}) — raise it in Lab settings "
                         "or run an external lab")
    if not services.engine_up():
        services.engine_service("start")
        for _ in range(30):
            if services.engine_up():
                break
            time.sleep(0.5)
        else:
            raise services.EngineError("the lab engine did not start (see `journalctl -u ehs-lab`)")
    body["connect"] = services.builtin_connect()
    services.engine_call("POST", "/api/start", body, timeout=15)
    audit(request, "lab.start", scenario=key, devices=n)


class LiveView(AdminOnly):
    def get(self, request):
        path = os.path.join(SIM_DIR, "ehs_sim", "dashboard.html")
        with open(path, encoding="utf-8") as f:
            html = f.read()
        html = html.replace('<h1>EasyHotSpot <span>Lab</span></h1>',
                            '<a href="/lab/" class="btn" title="Back to EasyHotSpot">← Back</a>'
                            '<h1>EasyHotSpot <span>Lab</span></h1>', 1)
        return HttpResponse(html)


class LiveProxy(AdminOnly):
    """The dashboard's API calls, relayed to the built-in engine (which only listens on 127.0.0.1)."""

    def get(self, request, rest):
        try:
            st, ctype, body = services.engine_call("GET", "/api/" + rest, raw=True, timeout=15)
        except services.EngineError as e:
            return JsonResponse({"error": str(e)}, status=503)
        return HttpResponse(body, status=st, content_type=ctype or "application/json")

    def post(self, request, rest):
        if role_of(request.user) not in ("admin", "superadmin"):
            return HttpResponseForbidden()
        try:
            data = json.loads(request.body or b"{}")
        except ValueError:
            return JsonResponse({"error": "bad JSON"}, status=400)
        if rest.rstrip("/") == "start":
            if not LabSettings.get().enabled:
                return JsonResponse({"error": "the lab is disabled"}, status=403)
            try:
                extra = {k: data[k] for k in ("ramp", "session", "arrival", "mix", "plan") if data.get(k)}
                start_builtin(request, data.get("scenario") or "smoke-test", data.get("devices"), data.get("duration"),
                              extra)
            except Exception as e:
                return JsonResponse({"error": str(e)}, status=409)
            return JsonResponse({"ok": True})
        try:
            st, ctype, body = services.engine_call("POST", "/api/" + rest, data, raw=True, timeout=30)
        except services.EngineError as e:
            return JsonResponse({"error": str(e)}, status=503)
        return HttpResponse(body, status=st, content_type=ctype or "application/json")


class RunView(AdminOnly):
    def get(self, request, pk):
        run = get_object_or_404(LabRun, pk=pk)
        return render(request, "lab/run.html", {"run": run, "s": run.summary or {}})

    def post(self, request, pk):
        run = get_object_or_404(LabRun, pk=pk)
        if request.POST.get("action") == "delete":
            run.delete()
            messages.info(request, "Lab run deleted.")
        return redirect("/lab/")


@method_decorator(xframe_options_sameorigin, name="dispatch")
class RunReport(AdminOnly):
    def get(self, request, pk):
        run = get_object_or_404(LabRun, pk=pk)
        if not run.report:
            raise Http404("No report for this run")
        resp = HttpResponse(run.report)
        resp["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        if request.GET.get("download"):
            resp["Content-Disposition"] = f'attachment; filename="lab-{run.started_at:%Y%m%d-%H%M}-{run.key or "run"}.html"'
        return resp


class Download(AdminOnly):
    """The simulator as a zip, for running an external lab from another Linux machine."""

    def get(self, request):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for root, dirs, files in os.walk(SIM_DIR):
                dirs[:] = [d for d in dirs if d not in ("__pycache__", "tests")]
                for f in files:
                    if f.endswith(".pyc"):
                        continue
                    full = os.path.join(root, f)
                    info = zipfile.ZipInfo(os.path.join("ehs-sim", os.path.relpath(full, SIM_DIR)))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = (0o755 if os.access(full, os.X_OK) else 0o644) << 16
                    with open(full, "rb") as fh:
                        z.writestr(info, fh.read())
        resp = HttpResponse(buf.getvalue(), content_type="application/zip")
        resp["Content-Disposition"] = 'attachment; filename="ehs-sim.zip"'
        return resp
