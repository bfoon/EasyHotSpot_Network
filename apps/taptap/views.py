from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from agent import client as agent
from apps.core.models import audit, role_of

from . import link as tt
from .models import FleetCheckin, RosApiUser, SupportRequest, TapTapLink


def _appliance_id():
    try:
        return tt.appliance_id()
    except Exception:
        return ""


def _connected_message(request, res):
    msg = f"Connected to TapTap{(' (' + res['business'] + ')') if res.get('business') else ''} as “{res.get('router') or 'this router'}”."
    if res.get("reused"):
        msg += " It is the same router as before — its history is kept."
    if res.get("tunnel"):
        messages.success(request, msg + f" Tunnel address {res['tunnel']['myAddr']}. Press Apply so the firewall "
                                        "lets TapTap in through the tunnel.")
    else:
        messages.warning(request, msg + (f" Tunnel not set up: {res['tunnel_error']}" if res.get("tunnel_error") else ""))


def _deletions():
    from .deletions import recent
    try:
        return recent(25)
    except Exception:                                    # noqa: BLE001 — never break the page
        return []


class TapTapView(View):
    def get(self, request):
        lk = TapTapLink.get()
        wg = {}
        if lk.mode == "tunnel":
            try:
                wg = agent.call("wg_status", iface="taptap-wg") or {}
            except agent.AgentError:
                wg = {}
        hs_age = int(timezone.now().timestamp() - wg["latest_handshake"]) if wg.get("latest_handshake") else None
        poll_age = int((timezone.now() - lk.last_poll_at).total_seconds()) if lk.last_poll_at else None
        return render(request, "taptap/index.html", {
            "lk": lk, "wg": wg, "hs_age": hs_age, "poll_age": poll_age, "users": RosApiUser.objects.all(),
            "history": tt.history()[:12], "console_in": request.session.pop("ros_in", ""),
            "console_out": request.session.pop("ros_out", None),
            "online": lk.enabled and lk.last_poll_ok and poll_age is not None and poll_age < 120,
            "pending": lk.pending or {}, "appliance_id": _appliance_id(), "show_script": request.GET.get("script") == "1",
            "fc": FleetCheckin.get(), "support_open": SupportRequest.objects.exclude(status="solved").count(),
            "deletions": _deletions()})

    def post(self, request):
        if role_of(request.user) not in ("superadmin", "admin"):
            messages.error(request, "Only administrators can change the TapTap connection.")
            return redirect("/taptap/")
        a = request.POST.get("action")
        if a in ("fleet_toggle", "fleet_now"):
            return self._fleet(request, a)
        if a == "terminal":
            src = request.POST.get("script", "")[:20000]
            request.session["ros_in"] = src
            request.session["ros_out"] = tt.run_console(src, user_name=request.user.username) or "(done)"
            audit(request, "routeros-terminal", None, script=src[:500])
            return redirect("/taptap/#terminal")
        try:
            if a == "connect":
                res = tt.connect(request.POST.get("script", ""), base_url=request.POST.get("base_url") or None,
                                 verify_tls=request.POST.get("insecure") != "on",
                                 tunnel=request.POST.get("tunnel", "on") == "on")
                msg = f"Connected to TapTap as “{res['router'] or 'this router'}”."
                if res.get("tunnel"):
                    msg += f" Tunnel address {res['tunnel']['myAddr']} — TapTap shows it connected within about a minute."
                    messages.success(request, msg + " Press Apply so the firewall lets TapTap in through the tunnel.")
                else:
                    messages.warning(request, msg + (f" Tunnel not set up: {res['tunnel_error']}" if res.get("tunnel_error") else ""))
                audit(request, "taptap-connect", None, router=res.get("router"))
            elif a == "account_start":
                d = tt.account_start(request.POST.get("email", ""), request.POST.get("password", ""),
                                     router_name=request.POST.get("router_name", ""),
                                     base_url=request.POST.get("base_url") or None,
                                     verify_tls=request.POST.get("insecure") != "on")
                messages.info(request, d.get("message") or "Check your email for the code.")
                audit(request, "taptap-account-start", None, email=request.POST.get("email", ""))
            elif a == "account_verify":
                res = tt.account_verify(request.POST.get("code", ""), tunnel=request.POST.get("tunnel", "on") == "on")
                _connected_message(request, res)
                audit(request, "taptap-connect", None, router=res.get("router"), method="account")
            elif a == "account_resend":
                messages.info(request, tt.account_resend().get("message", "Code sent again."))
            elif a == "account_release":
                d = tt.account_request_release(request.POST.get("note", ""))
                messages.info(request, d.get("message", "Request sent."))
                audit(request, "taptap-release-request", None)
            elif a == "account_cancel":
                tt.account_cancel()
            elif a == "tunnel":
                tt.setup_tunnel(TapTapLink.get())
                messages.success(request, "TapTap Tunnel set up again. Press Apply to refresh the firewall.")
            elif a == "poll":
                ok = tt.poll()
                (messages.success if ok else messages.error)(request, "Heartbeat sent." if ok else "Heartbeat failed — see the error below.")
            elif a == "disconnect":
                r = tt.disconnect()
                audit(request, "taptap-disconnect", None, released=r.get("released"))
                if r.get("released"):
                    messages.success(request, "Disconnected. The appliance is free on TapTap: you can connect it again, "
                                              "to this account or another one. Your sales history stays in TapTap.")
                elif r.get("released") is False:
                    messages.warning(request, "Disconnected here, but TapTap could not be told "
                                              f"({r.get('release_error')}). In TapTap open the router and press "
                                              "“Release appliance” before connecting it again.")
                else:
                    messages.success(request, "Disconnected from TapTap. Remove the router in TapTap too if you no "
                                              "longer need it.")
            elif a == "direct":
                lk = TapTapLink.get()
                lk.direct_api_from = request.POST.get("direct_api_from", "")
                lk.save()
                messages.success(request, "Saved. Press Apply to update the firewall.")
            elif a == "user_add":
                name, pw = request.POST.get("name", "").strip(), request.POST.get("password", "")
                if not name or len(pw) < 10:
                    raise tt.LinkError("API user needs a name and a password of at least 10 characters.")
                u, _ = RosApiUser.objects.get_or_create(name=name)
                u.set_password(pw)
                u.group, u.address, u.comment, u.disabled = request.POST.get("group", "full"), request.POST.get("address", ""), "added in web UI", False
                u.save()
                audit(request, "api-user", u)
                messages.success(request, f"API user {name} saved.")
            elif a == "user_toggle":
                u = get_object_or_404(RosApiUser, pk=request.POST.get("user"))
                u.disabled = not u.disabled
                u.save()
            elif a == "user_delete":
                get_object_or_404(RosApiUser, pk=request.POST.get("user")).delete()
        except (tt.LinkError, Exception) as e:  # show any network/remote error to the admin
            messages.error(request, str(e))
        return redirect("/taptap/")


    def _fleet(self, request, a):
        from . import fleet
        fc = FleetCheckin.get()
        if a == "fleet_toggle":
            fc.enabled = not fc.enabled
            fc.next_at = None                       # check in at once: TapTap learns the change (on or off) now
            fc.save(update_fields=["enabled", "next_at", "updated"])
            audit(request, "taptap-fleet", None, enabled=fc.enabled)
        ok = fleet.checkin(force=True) is not None
        fc.refresh_from_db()
        if a == "fleet_toggle" and not fc.enabled:
            messages.info(request, "Switched off. TapTap takes the box off its map; help requests are still sent.")
        elif ok:
            messages.success(request, "Checked in with TapTap" + (f" — {fc.seen_as['status']}" if fc.seen_as.get("status") else "") + ".")
        else:
            messages.warning(request, f"TapTap could not be reached: {fc.last_error or 'try again later'}. "
                                      "The box keeps trying by itself.")
        return redirect("/taptap/")


class ReleaseStatusView(View):
    """Polled by the page while the current owner decides on a release request."""
    def get(self, request):
        from django.http import JsonResponse
        return JsonResponse(tt.account_release_status() or {})




urlpatterns = [path("", TapTapView.as_view()), path("release-status/", ReleaseStatusView.as_view())]
