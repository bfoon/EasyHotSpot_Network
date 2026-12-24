"""Devices › TP-Link fleet: the pages (services/tplink/ does the work)."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.core.models import audit

from .models import TPLinkFleet, TPLinkRouter
from .services.tplink import fleet, guard, lib, relay, scan
from .services.tplink.luci import TPLinkError

BANDS = [("2g", "2.4 GHz"), ("5g", "5 GHz"), ("guest2g", "Guest 2.4 GHz"), ("guest5g", "Guest 5 GHz")]
BULK = {"refresh": "Read again", "reboot": "Restart", "reach": "Reach through its MikroTik", "unmanage": "Stop watching",
        "manage": "Watch again", "forget": "Forget"}


def _who(request):
    return getattr(request.user, "username", "") or "admin"


class FleetView(View):
    def get(self, request):
        f = TPLinkFleet.get()
        tps = list(TPLinkRouter.objects.select_related("router"))
        tags = sorted({t for tp in tps for t in tp.tag_list()})
        return render(request, "devices/tplink.html", {
            "fleet": f, "tps": tps, "sum": fleet.summary(), "spread": fleet.spread(), "tags": tags,
            "has_password": bool(f.get_password()), "lib_ok": lib.available(), "lib_version": lib.version(),
            "bulk": BULK, "bands": BANDS})

    def post(self, request):
        do = request.POST.get("do", "")
        f = TPLinkFleet.get()
        if do == "scan":
            try:
                res = scan.scan()
                messages.success(request, f"Scan: {res['found']} TP-Link(s), {res['new']} new, {res['reachable']} "
                                          "the box can open." + (f" Not reached: {'; '.join(res['errors'])}"
                                                                 if res["errors"] else ""))
                audit(request, "tplink.scan", None, **{k: v for k, v in res.items() if k != "errors"})
            except Exception as e:                        # noqa: BLE001
                messages.error(request, f"The scan stopped: {e}")
        elif do == "settings":
            f.username = (request.POST.get("username") or "admin").strip()[:40]
            if request.POST.get("password"):
                f.password = request.POST["password"]
                TPLinkRouter.objects.filter(state__in=("login", "locked")).update(error="")
            if request.POST.get("clear_password"):
                f.password = ""
            f.use_library = bool(request.POST.get("use_library")) and lib.available()
            f.auto_scan = bool(request.POST.get("auto_scan"))
            f.alert_offline = bool(request.POST.get("alert_offline"))
            f.save()
            audit(request, "tplink.settings", None, library=f.use_library, auto_scan=f.auto_scan)
            messages.success(request, "Saved." + (" The routers waiting for a password try it once at the next refresh "
                                                  "(Read it again on one to try now). A password a router refused is "
                                                  "never sent to it again, so it can't lock itself."
                                                  if request.POST.get("password") else ""))
        elif do == "library":
            try:
                from agent import client as agent
                agent.call("python_extra", timeout=900, name=lib.PACKAGE)
                if lib.available():
                    f.use_library = True
                    f.save(update_fields=["use_library", "updated"])
                    messages.success(request, f"{lib.PACKAGE} {lib.version()} installed and switched on.")
                else:
                    messages.warning(request, "It installed, but the app can't load it yet — restart the box's web app.")
                audit(request, "tplink.library", None, package=lib.PACKAGE)
            except Exception as e:                        # noqa: BLE001
                messages.error(request, f"Could not install it: {e}")
        elif do in BULK:
            ids = request.POST.getlist("ids")
            done, failed = 0, []
            for tp in TPLinkRouter.objects.filter(pk__in=ids).select_related("router"):
                try:
                    _one(request, tp, do)
                    done += 1
                except (TPLinkError, ValueError) as e:
                    failed.append(f"{tp.label}: {e}")
                except Exception as e:                    # noqa: BLE001 — a MikroTik away
                    failed.append(f"{tp.label}: {e}")
            if done:
                messages.success(request, f"{BULK[do]}: {done} done.")
            for x in failed[:6]:
                messages.error(request, x)
            if not ids:
                messages.warning(request, "Tick the routers first.")
        elif do == "wifi":
            ids = request.POST.getlist("ids")
            band, on = request.POST.get("band", "guest2g"), request.POST.get("state") == "on"
            for tp in TPLinkRouter.objects.filter(pk__in=ids).select_related("router"):
                try:
                    fleet.wifi(tp, band, on, who=_who(request))
                    messages.success(request, f"{tp.label}: Wi-Fi {dict(BANDS).get(band, band)} {'on' if on else 'off'}.")
                except TPLinkError as e:
                    messages.error(request, f"{tp.label}: {e}")
        return redirect("/devices/tplink/")


def _one(request, tp, do):
    if do == "refresh":
        fleet.refresh(tp)
    elif do == "reboot":
        fleet.reboot(tp, who=_who(request))
        audit(request, "tplink.reboot", tp)
    elif do == "reach":
        fleet.reach(tp)
        if not tp.reach:
            raise ValueError(tp.error or "It still doesn't answer.")
        audit(request, "tplink.reach", tp, port=tp.relay_port)
    elif do == "unreach":
        fleet.forget_reach(tp)
        audit(request, "tplink.unreach", tp)
    elif do in ("manage", "unmanage"):
        tp.managed = do == "manage"
        tp.save(update_fields=["managed", "updated"])
    elif do == "forget":
        if tp.relay_port:
            try:
                relay.remove(tp)
            except Exception:                             # noqa: BLE001
                pass
        audit(request, "tplink.forget", tp)
        tp.delete()


class RouterView(View):
    def get(self, request, pk):
        tp = get_object_or_404(TPLinkRouter.objects.select_related("router", "device"), pk=pk)
        same = TPLinkRouter.objects.filter(model=tp.model).exclude(pk=tp.pk).exclude(model="") if tp.model else []
        f = TPLinkFleet.get()
        return render(request, "devices/tplink_detail.html", {
            "tp": tp, "bands": BANDS, "info": tp.info or {}, "events": list(reversed(tp.events or []))[:30],
            "same": same, "own_password": bool(tp.password), "lib_ok": lib.available(), "fleet": f,
            "guard": guard.summary(tp), "lib_on": f.use_library and lib.available(),
            "kinds": lib.kinds() if f.use_library and lib.available() else []})

    def post(self, request, pk):
        tp = get_object_or_404(TPLinkRouter.objects.select_related("router"), pk=pk)
        do = request.POST.get("do", "")
        try:
            if do == "save":
                tp.name = request.POST.get("name", "").strip()[:80]
                tp.tags = ", ".join(t.strip() for t in request.POST.get("tags", "").split(",") if t.strip())[:200]
                tp.managed = bool(request.POST.get("managed"))
                tp.username = request.POST.get("username", "").strip()[:40]
                if request.POST.get("password"):
                    tp.password = request.POST["password"]
                    tp.error = ""
                if request.POST.get("clear_password"):
                    tp.password = ""
                if "kind" in request.POST:
                    kind = request.POST.get("kind", "").strip()
                    tp.login_kind = kind if kind in lib.kinds() else ""
                tp.save()
                messages.success(request, "Saved.")
            elif do == "restarted":
                fleet.restarted(tp, who=_who(request))
                audit(request, "tplink.restarted", tp)
                fleet.refresh(tp)
                messages.success(request, "Unlocked: the box logged in and read it again.")
            elif do == "retry":
                fleet.refresh(tp, force=True)
                audit(request, "tplink.retry", tp)
                messages.success(request, "It took the password this time: read again.")
            elif do == "wifi":
                band, on = request.POST.get("band", "guest2g"), request.POST.get("state") == "on"
                fleet.wifi(tp, band, on, who=_who(request))
                audit(request, "tplink.wifi", tp, band=band, on=on)
                messages.success(request, f"Wi-Fi {dict(BANDS).get(band, band)} {'on' if on else 'off'}.")
            elif do in ("refresh", "reboot", "reach", "unreach", "forget"):
                _one(request, tp, do)
                if do == "forget":
                    messages.success(request, "Forgotten (it comes back if a scan finds it again).")
                    return redirect("/devices/tplink/")
                messages.success(request, {"refresh": "Read again.", "reboot": "Restarting — back in about a minute.",
                                           "reach": "The box opens its page now"
                                           + (f" through {tp.router.name}." if tp.reach == "relay" else "."),
                                           "unreach": "Forward removed."}[do])
        except (TPLinkError, ValueError) as e:
            messages.error(request, str(e))
        except Exception as e:                            # noqa: BLE001 — the MikroTik in front of it is away
            messages.error(request, f"{e}")
        return redirect(f"/devices/tplink/{tp.pk}/")


class OpenView(View):
    """Its own page in the browser: straight, or through its MikroTik's forward (this computer let in for an hour)."""

    def get(self, request, pk):
        tp = get_object_or_404(TPLinkRouter.objects.select_related("router"), pk=pk)
        if tp.reach == "relay" and tp.router_id and tp.relay_port:
            ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")
            try:
                relay.let_in(tp, ip, minutes=60)
                audit(request, "tplink.open", tp, via=tp.router.name, ip=ip)
            except Exception as e:                        # noqa: BLE001
                messages.error(request, f"{tp.router.name} did not let this computer through: {e}")
                return redirect(f"/devices/tplink/{tp.pk}/")
            return redirect(f"http://{tp.router.host}:{tp.relay_port}/")
        if tp.ip:
            return redirect(f"http://{tp.ip}/")
        messages.error(request, "The box doesn't know its address yet — scan again.")
        return redirect(f"/devices/tplink/{tp.pk}/")
