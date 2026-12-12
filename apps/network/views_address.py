"""Network › Box address & DHCP/DNS: the box's own (fixed) address, and the box as the main network's DHCP server
and DNS forwarder."""
import ipaddress

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.core.models import audit

from . import address as A
from .models import StaticLease, WanLink, suggest_pool


def _lines():
    return WanLink.objects.filter(enabled=True).exclude(proto="pppoe").order_by("priority", "name")


class AddressView(View):
    def get(self, request):
        from django.core.cache import cache
        want = request.GET.get("suggest")
        live = getattr(request, "ehs_live", False)       # a live refresh only redraws each line's address
        rows = []
        for w in _lines():
            st = A.status(w)
            if st["address"] and (st["recommend"] or want == str(w.pk)) and not live:
                st["suggestions"] = A.suggestions(w, st) if (want == str(w.pk) or st["recommend"]) else []
            st["seen"] = cache.get(f"net:dhcp:seen:{w.iface}")
            if st["can_serve"]:
                lo, hi = suggest_pool(w.network, [w.ip, w.gateway])
                st["pool"] = (w.dhcp_start or lo, w.dhcp_end or hi)
                st["reservations"] = list(StaticLease.objects.filter(wan=w))
                st["known"] = A.known_devices(w) if not (w.serve_dhcp or live) else []
                st["leases"] = A.leases_on(w) if w.serve_dhcp else []
            rows.append(st)
        mikrotiks = False
        try:
            from apps.core.modules import is_enabled
            mikrotiks = is_enabled("mikrotik")
        except Exception:
            pass
        return render(request, "network/address.html", {"rows": rows, "mikrotiks": mikrotiks,
                                                        "host": request.get_host().split(":")[0]})

    def post(self, request):
        w = get_object_or_404(WanLink, pk=request.POST.get("wan"))
        act = request.POST.get("action")
        by = request.user.get_username() or "admin"
        wants_json = request.headers.get("x-requested-with") == "fetch" or request.POST.get("json")
        try:
            if act == "check":
                ip = request.POST.get("ip", "").split("/")[0].strip()
                ipaddress.IPv4Address(ip)
                mac = A.in_use(w, ip) if ip != A.status(w)["ip"] else ""
                return JsonResponse({"ip": ip, "free": not mac, "mac": mac})
            if act in ("fixed", "dhcp"):
                plan = (A.make_fixed(w, request.POST.get("address", ""), request.POST.get("gateway", ""),
                                     request.POST.get("dns", ""), by=by) if act == "fixed" else A.make_dhcp(w, by=by))
                audit(request, f"network.address-{act}", w, old=plan["old"], new=plan["new"] or "DHCP")
                if request.POST.get("apply_now", "1") == "1":
                    res = A.begin_change(plan, request.get_host())
                    return JsonResponse({"ok": True, **res, "old": plan["old"], "new": plan["new"]})
                messages.success(request, "Saved — press Apply to use it.")
                return JsonResponse({"ok": True, "saved": True}) if wants_json else redirect("/network/address/")
            if act == "scan":
                res = A.other_dhcp(w)
                if wants_json:
                    return JsonResponse(res)
                others = [s for s in res["servers"] if not s["box"]]
                if res.get("error"):
                    messages.error(request, f"Couldn't ask: {res['error']}")
                elif others:
                    messages.warning(request, "Other DHCP servers answer on this network: " + ", ".join(
                        f"{s['server']} ({s['mac']})" for s in others) + ".")
                else:
                    messages.success(request, "No other DHCP server answered on this network.")
            elif act == "serve_dhcp":
                w, made = A.serve_dhcp(w, request.POST.get("start", ""), request.POST.get("end", ""),
                                       request.POST.get("lease", "12h"), request.POST.get("router", ""),
                                       request.POST.get("dns", "box"), request.POST.get("dns_custom", ""),
                                       reserve=bool(request.POST.get("reserve")), by=by)
                audit(request, "network.dhcp-on", w, start=w.dhcp_start, end=w.dhcp_end, reserved=len(made))
                messages.success(request, f"The box will hand out {w.dhcp_start}–{w.dhcp_end} on this network"
                                 + (f" and keep {len(made)} device{'s' if len(made) != 1 else ''} on their address"
                                    if made else "") + ". Press Apply, then turn your router's DHCP off.")
            elif act == "stop_dhcp":
                A.stop_dhcp(w)
                audit(request, "network.dhcp-off", w)
                messages.success(request, "The box stops handing out addresses here once you press Apply — turn "
                                          "your router's DHCP back on.")
            elif act in ("dns_on", "dns_off"):
                A.serve_dns(w, act == "dns_on")
                audit(request, f"network.{act.replace('_', '-')}", w)
                messages.success(request, ("The box answers DNS on this network" if act == "dns_on" else
                                           "The box stops answering DNS on this network") + " once you press Apply.")
            elif act == "routers_dns":
                out = A.point_routers_dns(w)
                ok = [k for k, v in out.items() if v == "ok"]
                messages.success(request, (f"{', '.join(ok)} now ask the box for names." if ok else
                                           "No MikroTik on this network to point.")
                                 + "".join(f" {k}: {v}." for k, v in out.items() if v != "ok"))
            elif act == "unreserve":
                StaticLease.objects.filter(wan=w, pk=request.POST.get("lease")).delete()
                messages.success(request, "Reservation removed — press Apply.")
            elif act == "reserve":
                StaticLease.objects.update_or_create(wan=w, mac=request.POST["mac"].strip().lower(), defaults={
                    "ip": request.POST["ip"].strip(), "name": request.POST.get("name", "").strip()[:63]})
                messages.success(request, "Reserved — press Apply.")
            else:
                raise ValueError("Unknown action.")
        except (ValueError, KeyError) as e:
            if wants_json:
                return JsonResponse({"ok": False, "error": str(e)}, status=400)
            messages.error(request, str(e))
        return redirect("/network/address/")


class KeepView(View):
    """Opened at the box's NEW address (no login: the one-time link is the key).  Keep it, or let it roll back."""

    def get(self, request, token):
        plan = A.pending(token)
        if not plan:
            raise Http404
        import time
        left = max(0, int(plan["deadline"] - time.time()))
        return render(request, "network/keep.html", {"plan": plan, "left": left, "token": token,
                                                     "here": request.get_host().split(":")[0]})

    def post(self, request, token):
        try:
            plan = A.keep(token, by=getattr(request.user, "username", "") or "admin")
        except ValueError as e:
            return render(request, "network/keep.html", {"error": str(e)})
        except Exception as e:                     # the agent: nothing to confirm (rolled back already?)
            return render(request, "network/keep.html", {"error": f"Couldn't keep it: {e}"})
        return render(request, "network/keep.html", {"kept": plan, "here": request.get_host().split(":")[0]})
