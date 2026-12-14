import datetime

from django.contrib import messages
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.core.models import audit, role_of
from engine import update_source

from . import services
from .models import Release, UpdateRun, UpdateSettings


class AdminOnly(View):
    def dispatch(self, request, *a, **kw):
        if role_of(request.user) not in ("admin", "superadmin"):
            return HttpResponseForbidden("Updates are for administrators")
        return super().dispatch(request, *a, **kw)


class UpdatesView(AdminOnly):
    def get(self, request):
        st = services.sync_status()
        s = UpdateSettings.get()
        s.last_error = update_source.redact(s.last_error)      # shown, not saved: errors stored by older versions
        latest = Release.objects.exclude(status__in=["superseded"]).order_by("-created").first()
        if services.approval() is not None:            # approved by TapTap: only the version approved for this box
            want = services.approved_sha()
            latest = Release.objects.filter(sha=want).exclude(status="superseded").first() if want else None
        if latest and latest.status == "installed" and latest.sha == services.installed().get("sha"):
            latest = None if latest.installed_at and latest.installed_at < timezone.now() - datetime.timedelta(days=1) else latest
        return render(request, "updates/index.html", {
            "s": s, "cur": services.installed(), "latest": latest, "st": st,
            "busy": st.get("state") in ("running", "rebooting"),
            "runs": UpdateRun.objects.all()[:12], "history": Release.objects.all()[:12],
            "window": services.next_window(s), "modes": UpdateSettings.MODES, "restarts": UpdateSettings.RESTART,
            "now": timezone.localtime(),
            "has_snapshot": UpdateRun.objects.filter(action="install", status__in=["done", "rolled_back"]).exists(),
            # where updates come from is not shown — only on a developer's box (EHS_UPDATE_* in ehs.env)
            "dev_source": (lambda src: src if src["developer"] else None)(services.source()),
            "appr": services.approval(), "recalled": services.recalled(),
        })

    def post(self, request):
        act = request.POST.get("action")
        s = UpdateSettings.get()
        rel = Release.objects.filter(pk=request.POST.get("release")).first() if request.POST.get("release") else None
        try:
            if act == "check":
                r = services.check(force=True)
                messages.success(request, f"New version {r.short}: {r.title}" if r else "EasyHotSpot is up to date.")
            elif act == "download" and rel:
                services.stage(rel)
                messages.info(request, f"Downloading {rel.short}…")
            elif act == "install" and rel:
                services.install(rel, trigger="manual", user=request.user,
                                 reboot=request.POST.get("reboot") == "1" if request.POST.get("reboot") else None)
                messages.info(request, "Installing — the page reconnects by itself after the restart.")
            elif act == "skip" and rel:
                rel.status = "skipped"
                rel.save(update_fields=["status"])
                audit(request, "update.skip", rel)
                messages.info(request, f"Version {rel.short} skipped. A newer one will still be offered.")
            elif act == "rollback":
                services.rollback(request.user)
                audit(request, "update.rollback")
                messages.warning(request, "Rolling back to the version before the last update…")
            elif act == "hold":
                days = int(request.POST.get("days") or 7)
                s.hold_until = timezone.now() + datetime.timedelta(days=days)
                s.save()
                messages.info(request, f"Automatic installs paused for {days} days.")
            elif act == "unhold":
                s.hold_until = None
                s.save()
                messages.info(request, "Automatic installs resumed.")
            elif act == "settings":
                s.mode = request.POST.get("mode") if request.POST.get("mode") in dict(UpdateSettings.MODES) else s.mode
                s.restart = request.POST.get("restart") if request.POST.get("restart") in dict(UpdateSettings.RESTART) else s.restart
                # repository, branch and token are not settings any more (engine/update_source.py): ignored if sent
                try:
                    s.window = datetime.datetime.strptime(request.POST.get("window") or "04:00", "%H:%M").time()
                except ValueError:
                    messages.error(request, "Maintenance time must look like 04:00")
                s.check_hours = max(1, min(int(request.POST.get("check_hours") or 6), 168))
                s.save()
                Release.objects.filter(status="staged").update(scheduled_for=services.next_window(s) if s.mode == "auto" else None)
                audit(request, "update.settings", mode=s.mode, window=s.window.strftime("%H:%M"), restart=s.restart)
                messages.success(request, "Update settings saved.")
        except services.UpdateError as e:
            messages.error(request, str(e))
        except Exception as e:                       # never a 500 page for an update action: say what broke
            from apps.core.errors import record
            ref = record(request, e)
            messages.error(request, f"{act or 'Update'} failed: {e.__class__.__name__}: {e} "
                                    f"(error {ref} — full details under System → Error log)")
        return redirect("/system/updates/")


class StatusView(AdminOnly):
    def get(self, request):
        st = services.sync_status()
        return JSONResponse(st)


def JSONResponse(st):
    return JsonResponse({"state": st.get("state"), "action": st.get("action"), "phase": st.get("phase"),
                         "phases": services.phases(st), "error": update_source.redact(st.get("error") or ""),
                         "sha": st.get("sha"),
                         "log": services.log_tail(st.get("log"), 60)})


class RunView(AdminOnly):
    def get(self, request, pk):
        run = get_object_or_404(UpdateRun, pk=pk)
        if run.status in ("running", "rebooting"):
            services.sync_status()
            run.refresh_from_db()
        run.phases, run.error = services.phases({"phases": run.phases}), update_source.redact(run.error)   # shown only
        return render(request, "updates/run.html", {"run": run, "log": services.log_tail(run.log_path, 2000)
                                                    or update_source.redact(run.log)})
