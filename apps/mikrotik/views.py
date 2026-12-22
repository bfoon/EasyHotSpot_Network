"""MikroTik controller pages (/mikrotik/) and the login page routers copy from the box (/mikrotik/page/…)."""
import contextlib
import hmac
import secrets

from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from apps.core.models import ApplianceSettings, audit, role_of
from apps.hotspot.models import Session

from .models import MikroTik, RadiusEvent, RouterChange
from .services import audit as rcheck
from .services import balance, netflow, netmon, protect, routeros
from .services import doctor
from .services import vouchers as vcopies
from .services.portal import page_token  # the token in the address routers download their pages from


def address_card(mt):
    """What the router page shows about its address: how it gets it, where it was, whether the box follows it."""
    import ipaddress

    from django.utils.dateparse import parse_datetime
    setup = mt.setup or {}
    info = setup.get("host_info") or {}
    moves = []
    for m in (setup.get("moves") or [])[:6]:
        moves.append({**m, "when": parse_datetime(m.get("at") or "")})
    lost = dict(setup.get("lost") or {})
    if lost:
        lost["since_dt"] = parse_datetime(lost.get("since") or "")
        lost["searched_dt"] = parse_datetime(lost.get("searched") or "") if lost.get("searched") else None
    box_dhcp = False
    try:
        from apps.network.models import Network
        a = ipaddress.IPv4Address(mt.host)
        box_dhcp = any(a in ipaddress.IPv4Interface(n.cidr).network for n in Network.objects.filter(dhcp_enabled=True))
    except Exception:
        pass
    fp = setup.get("fp") or {}
    return {"info": info, "moves": moves, "lost": lost, "fp": fp, "hello": setup.get("hello"),
            "box_dhcp": box_dhcp and info.get("dhcp"), "kind": "DHCP" if info.get("dhcp") else
            "PPPoE" if info.get("ppp") else "dynamic" if info.get("dynamic") else "static" if info else "",
            "proof": "signed RADIUS probe" if (mt.mode == "hotspot" and mt.connected) else "its MAC address"}


def _cache_get(key):
    from django.core.cache import cache
    return cache.get(key)


def _firewall():
    """Routers' addresses into the firewall now (no Apply); a box not applied since the update falls back to
    "Apply needed"."""
    from .services.locate import sync_firewall
    return sync_firewall(force=True)


def routeros_ok(mt):
    try:
        routeros.probe(mt)
        return True
    except Exception:
        return False


def _admin(request):
    return role_of(request.user) in ("admin", "superadmin")


def login_url(request, mt):
    host = mt.box_address or request.get_host().split(":")[0]
    return f"http://{host}/mikrotik/page/{mt.pk}/{page_token(mt)}/login.html"


def commands(mt, box, password):
    """What to paste in the MikroTik terminal so the box may manage it (and nothing more). Safe to paste again: the
    group and user are put right when they already exist (a new password included), and the API is opened to the box
    with the word this RouterOS knows (available-from since 7.24, address before)."""
    from .services.adopt import box_allow_for
    allow, mac = box_allow_for(mt.host, box) if mt.host else (f"{box}/32", None)
    return paste_commands(mt.username or "easyhotspot", box, password, mt.use_ssl, mac=mac, allow=allow)


def paste_commands(user, box, password, use_ssl=False, mac=None, allow=None):
    from .services.adopt import POLICY, let_in_line
    allow = allow or f"{box}/32"
    svc = "api-ssl" if use_ssl else "api"
    pw = password.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return "\n".join([
        "# EasyHotSpot: a user only this box can use (API and SSH) — safe to paste again",
        let_in_line(box, mac),
        f':if ([:len [/user group find name="easyhotspot"]] = 0) do={{/user group add name=easyhotspot policy={POLICY} '
        f'comment="EasyHotSpot box"}} else={{/user group set [find name="easyhotspot"] policy={POLICY}}}',
        f':if ([:len [/user find name="{user}"]] = 0) do={{/user add name={user} group=easyhotspot address={allow} '
        f'password="{pw}"}} else={{/user set [find name="{user}"] group=easyhotspot address={allow} password="{pw}" '
        f'disabled=no}}',
        f':do {{/ip service set {svc} disabled=no available-from={allow}}} on-error={{/ip service set {svc} '
        f'disabled=no address={allow}}}',
        "/ip service set ssh disabled=no",
        f'/ip firewall address-list remove [find address="{box}" and list~"bruteforce|blacklist|scanner|ehs-bf|stage"]',
    ])


def _fields(mt, data):
    mt.name = (data.get("name") or mt.name or "MikroTik").strip()[:60]
    mt.host = (data.get("host") or mt.host or "").strip()
    mt.api_port = int(data.get("api_port") or (8729 if data.get("use_ssl") else 8728))
    mt.use_ssl = bool(data.get("use_ssl"))
    mt.username = (data.get("username") or "easyhotspot").strip()[:60]
    if data.get("password"):
        mt.password = data["password"]
    mt.mode = data.get("mode") if data.get("mode") in ("hotspot", "monitor") else mt.mode
    mt.hotspot_profile = (data.get("hotspot_profile") or "").strip()[:60]
    mt.nas_ip = (data.get("nas_ip") or "").strip() or None
    if str(data.get("ssh_port") or "").isdigit():
        mt.ssh_port = max(1, min(int(data["ssh_port"]), 65535))
    if data.get("transport") in routeros.TRANSPORTS:           # auto · api · ssh (services/routeros.py api())
        setup = dict(mt.setup or {})
        tr = dict(setup.get("transport") or {})
        if tr.get("mode") != data["transport"]:
            tr["mode"] = data["transport"]
            setup["transport"] = tr
            mt.setup = setup
            from django.core.cache import cache
            cache.delete(f"mt:route:{mt.pk}:{mt.host}")


class Index(View):
    def get(self, request):
        routers = list(MikroTik.objects.all())
        from apps.security.models import SecurityEvent
        today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        for r in routers:
            r.box_sessions = Session.objects.filter(nas=r, status="active").count()
            r.attacks = SecurityEvent.objects.filter(source="mikrotik", created__gte=today, signature__contains=r.name).count()
        guess = request.get_host().split(":")[0]
        radius_st = None
        if any(r.enabled and r.mode == "hotspot" for r in routers):
            from django.core.cache import cache

            from .services.radius import selftest
            radius_st = cache.get("mikrotik:radius-selftest")
            if radius_st is None:
                radius_st = selftest(timeout=1.5)
                cache.set("mikrotik:radius-selftest", radius_st, 20)
        return render(request, "mikrotik/index.html", {"radius_st": radius_st,
            "routers": routers, "modes": MikroTik.MODES, "suggest_pw": secrets.token_urlsafe(12),
            "box_guess": guess, "dirty": ApplianceSettings.get().config_dirty,
            "today_logins": RadiusEvent.objects.filter(kind="auth", ok=True).count(),
        })

    def post(self, request):
        if not _admin(request):
            messages.error(request, "Only an admin can add routers.")
            return redirect("/mikrotik/")
        mt = MikroTik()
        _fields(mt, request.POST)
        if not mt.host:
            messages.error(request, "Enter the router's address.")
            return redirect("/mikrotik/")
        mt.save()
        audit(request, "mikrotik.add", mt, host=mt.host)
        _firewall()                                                # the firewall lets its RADIUS in (live)
        try:
            routeros.probe(mt)
            messages.success(request, f"{mt.name} answered: {mt.identity} · RouterOS {mt.version}. Next: Connect the hotspot.")
        except routeros.RouterError as e:
            mt.status, mt.error = "error", str(e)
            mt.save()
            messages.warning(request, f"Saved, but the router did not answer yet: {e}")
        return redirect(f"/mikrotik/{mt.pk}/")


def _portal_done(mt, st):
    from .services.portal import METHOD_LABEL
    how = ", ".join(METHOD_LABEL.get(m, m) for m in st.get("methods") or [])
    if mt.portal_source == "box":
        return (f"Live: customers on {mt.name} now see the box's portal ({st['label']}). The router keeps only its "
                f"hand-off pages ({how}; checked on the router).")
    return (f"{st['label']} is on the router ({len(st['files'])} files, {how}; checked on the router)"
            f"{' — and the latest is uploaded by itself from now on' if mt.portal_auto else ''}.")


class Detail(View):
    def get(self, request, pk):
        mt = get_object_or_404(MikroTik, pk=pk)
        users, users_error = [], ""
        try:
            users = routeros.active_users(mt, max_age=75)        # the minute's copy: the page never waits
        except Exception as e:
            users_error = str(e)
        by_ip = {s.ip: s for s in Session.objects.filter(nas=mt, status="active").select_related("voucher__plan", "member__plan")}
        for u in users:
            s = by_ip.get(u["ip"])
            u["session"] = s
            u["left"] = (s.voucher or s.member).seconds_left() if s and (s.voucher or s.member) else None
        box = mt.box_address or request.get_host().split(":")[0]
        from apps.hotspot import designs as hs_designs
        from apps.hotspot.models import PortalDesign
        from apps.hotspot.portal import preview_token

        from .services import portal
        pst = portal.status(mt)
        return render(request, "mikrotik/detail.html", {
            "portal": pst, "box_shows": hs_designs.what_customers_see(), "guard_minutes": portal.GUARD_MINUTES,
            "portal_preview": f"/portal/preview/{pst['design'].pk}/{preview_token(pst['design'])}/" if pst["design"] else "",
            "portal_designs": PortalDesign.objects.only("id", "name", "source", "received_at", "info"),
            "job": jobs_state(mt),
            "mt": mt, "tab": "overview", "users": users, "users_error": users_error, "modes": MikroTik.MODES,
            "addr": address_card(mt), "fw_needs_apply": bool(_cache_get("mt:fw:needs-apply")),
            "events": RadiusEvent.objects.filter(router=mt)[:60],
            "cmds": commands(mt, box, mt.password or "CHOOSE-A-PASSWORD"), "box": box,
            "page_url": login_url(request, mt), "dirty": ApplianceSettings.get().config_dirty,
            "box_only": Session.objects.filter(nas=mt, status="active").exclude(ip__in=[u["ip"] for u in users]).count()
            if users else 0,
            "today": {
                "logins": RadiusEvent.objects.filter(router=mt, kind="auth", ok=True).count(),
                "refused": RadiusEvent.objects.filter(router=mt, kind="auth", ok=False).count(),
            },
        })

    def post(self, request, pk):
        mt = get_object_or_404(MikroTik, pk=pk)
        if not _admin(request):
            messages.error(request, "Only an admin can change routers.")
            return redirect(f"/mikrotik/{pk}/")
        act = request.POST.get("action")
        try:
            if act == "test":
                i = routeros.probe(mt)
                messages.success(request, f"{i['identity']} · RouterOS {i['version']} · {i['board']} · CPU {i['cpu']}% · "
                                          f"{i['hotspot_users']} hotspot user(s)")
            elif act in ("connect", "bring_in", "topology", "portal_check", "radius_test", "box_dhcp_on", "box_dhcp_off",
                         "gateway_on", "gateway_off"):
                # behind the page, step by step (services/jobs.py): Connect over SSH on a busy router can take
                # longer than a page may wait — then nothing at all was shown
                from .services import jobs, takeover
                who = request.user.get_username()
                if act == "connect":
                    fn = lambda m, step: takeover.connect_all(m, step, by=who, firewall=_firewall)  # noqa: E731
                elif act == "bring_in":
                    def fn(m, step):
                        r = takeover.bring_in(m, step=step)
                        return (f"Brought in {r['plans']} plan(s) and {r['vouchers_new'] + r['vouchers_updated']} "
                                f"voucher(s); {r['handed']} now decided by the box."), r
                elif act in ("gateway_on", "gateway_off"):
                    from .services import gateway

                    def fn(m, step):
                        return gateway.on(m, step=step) if act == "gateway_on" else gateway.off(m, step=step)
                elif act in ("box_dhcp_on", "box_dhcp_off"):
                    from .services import box_dhcp
                    rng = {k: (request.POST.get(k) or "").strip()[:15] for k in ("start", "end")}
                    lease = (request.POST.get("lease") or "").strip()[:6]
                    dns = request.POST.get("dns") or ""

                    def fn(m, step):
                        if act == "box_dhcp_off":
                            return box_dhcp.disable(m, step=step)
                        return box_dhcp.enable(m, step=step, start=rng["start"], end=rng["end"], lease=lease, dns=dns)
                elif act == "radius_test":
                    code = (request.POST.get("code") or "").strip()[:32]

                    def fn(m, step):
                        from .services import portal_doctor
                        res = portal_doctor.radius_test(m, step=step, code=code)
                        bad = [x["title"] for x in res if x["state"] == "fail"]
                        if bad:
                            raise routeros.RouterError("RADIUS: " + "; ".join(bad))
                        return "RADIUS works end to end" + (f" — {code} checked" if code else "") + ".", {"steps": res}
                elif act == "portal_check":
                    def fn(m, step):
                        from .services import portal_doctor
                        res = portal_doctor.check(m, step=step)
                        bad = [x["title"] for x in res if x["state"] == "fail"]
                        fixed = [x["title"] for x in res if x["state"] == "fixed"]
                        if bad:
                            raise routeros.RouterError("Still wrong: " + "; ".join(bad))
                        return ("Wi-Fi login checked" + (f" — put right: {'; '.join(fixed)}" if fixed else
                                                          ": everything a phone needs is there") + "."), {"steps": res}
                else:
                    def fn(m, step):
                        n = takeover.topology(m, step=step)
                        return f"{n} device(s) on the map (Devices › Topology map).", {"devices": n}
                if jobs.start(mt, act.replace("_", " "), fn, by=who, uid=request.user.pk):
                    audit(request, f"mikrotik.{act.replace('_', '-')}", mt)
                    messages.info(request, "Working on it — the steps show under Connect as they happen.")
                else:
                    messages.warning(request, "This router is busy with another job — its steps show under Connect.")
            elif act in ("login_page", "portal_push"):
                from .services import portal
                if mt.portal_source == "router":
                    mt.portal_source = "copy"
                    mt.save(update_fields=["portal_source", "updated"])
                st = portal.push(mt, reason="sent by hand", box=mt.box_address or None)
                audit(request, "mikrotik.portal-push", mt, page=st["label"], dirs=st["dirs"])
                messages.success(request, _portal_done(mt, st))
            elif act == "portal":
                from apps.hotspot.models import PortalDesign

                from .services import portal
                src = request.POST.get("portal_source")
                src = src if src in ("router", "box", "copy") else mt.portal_source
                mt.portal_pick = request.POST.get("portal_pick") if request.POST.get("portal_pick") in ("box", "ehs", "design") else "box"
                mt.portal_design = (PortalDesign.objects.filter(pk=request.POST.get("portal_design") or None).first()
                                    if mt.portal_pick == "design" else None)
                if src != "router" and mt.portal_pick == "design" and not (mt.portal_design and mt.portal_design.has("login.html")):
                    raise routeros.RouterError("Pick a design that has a login page (login.html).")
                mt.portal_auto = bool(request.POST.get("portal_auto"))
                mt.portal_guard = bool(request.POST.get("portal_guard"))
                mt.setup = {**(mt.setup or {}), "portal_chosen": src}      # Connect keeps the owner's choice
                mt.save(update_fields=["portal_pick", "portal_design", "portal_auto", "portal_guard", "setup", "updated"])
                if src == "router":
                    if mt.portal_source != "router" or mt.login_page:
                        portal.restore(mt)
                        messages.success(request, "The router shows its own page again (MikroTik's pages were put back "
                                                  "in its hotspot folder).")
                    else:
                        messages.success(request, "Saved: the box leaves this router's page alone.")
                    audit(request, "mikrotik.portal", mt, source="router")
                else:
                    mt.portal_source = src
                    mt.save(update_fields=["portal_source", "updated"])
                    st = portal.push(mt, reason="chosen on this page", box=mt.box_address or None)
                    audit(request, "mikrotik.portal", mt, source=src, page=st["label"])
                    messages.success(request, _portal_done(mt, st))
            elif act == "portal_pull":
                from .services import portal
                d = portal.pull(mt)
                audit(request, "mikrotik.portal-pull", mt, files=len(d.files))
                messages.success(request, f"The router's pages ({len(d.files)} files) are in the box's library: "
                                          "Hotspot › Portal & voucher designs.")
            elif act == "undo":
                routeros.undo(mt)
                audit(request, "mikrotik.undo", mt)
                messages.success(request, "The router is back as it was: its hotspot no longer asks this box.")
            elif act == "reboot":
                routeros.reboot(mt)
                audit(request, "mikrotik.reboot", mt)
                messages.success(request, f"{mt.name} is restarting — back in about a minute.")
            elif act == "kick":
                ok = routeros.kick(mt, ip=request.POST.get("ip", ""), mac=request.POST.get("mac", ""))
                s = Session.objects.filter(nas=mt, status="active", ip=request.POST.get("ip", "")).first()
                if s:
                    from apps.hotspot.services.auth import close_session
                    close_session(s, "admin", kernel=False)
                audit(request, "mikrotik.kick", mt, ip=request.POST.get("ip"))
                messages.success(request, "Logged out." if ok else "Not found on the router (already gone).")
            elif act == "save":
                old_from = mt.radius_from
                _fields(mt, request.POST)
                mt.enabled = bool(request.POST.get("enabled"))
                mt.save()
                if mt.radius_from != old_from:
                    _firewall()
                audit(request, "mikrotik.edit", mt)
                messages.success(request, "Saved.")
            elif act == "fix_login":
                from .services import adopt
                box_ip = adopt.repair_access(mt, request.POST.get("admin_user") or "admin",
                                             request.POST.get("admin_password") or "", user=request.user)
                audit(request, "mikrotik.fix_login", mt, box=box_ip)
                try:
                    i = routeros.probe(mt)
                    messages.success(request, f"The box's login is right again (a new password, open to {box_ip}), "
                                              f"and the router answers: {i['identity']} · RouterOS {i['version']}. "
                                              "The admin password you typed was not kept.")
                except routeros.RouterError as e:
                    messages.warning(request, f"The login was put right on the router, but it does not answer yet: {e}")
            elif act == "find":
                from .services import locate
                hit = locate.search(mt, force=True)
                audit(request, "mikrotik.find", mt, found=bool(hit))
                if hit:
                    messages.success(request, f"Found {mt.name} at {hit[0]} ({hit[1]}) — the box follows it there now.")
                elif routeros_ok(mt):
                    messages.success(request, f"{mt.name} answers at {mt.host} — nothing to follow.")
                else:
                    messages.warning(request, f"{mt.name} isn't answering at {mt.host} and wasn't found on the network "
                                              "yet. The box keeps looking every few minutes.")
            elif act == "reserve":
                from .services import locate
                lease = locate.reserve(mt)
                audit(request, "mikrotik.reserve", mt, ip=lease.ip, mac=lease.mac)
                messages.success(request, f"{lease.ip} is reserved for {mt.name} ({lease.mac}) on the box's DHCP. "
                                          "Press Apply to make it permanent.")
            elif act == "move":                   # the admin types the new address: still proven before use
                from .services import locate
                ip = (request.POST.get("ip") or "").strip()
                fp = locate.api_proof(mt, ip) if ip else None
                if not fp:
                    raise ValueError(f"{ip or 'That address'} isn't {mt.name}: the box could not log in there with "
                                     "this router's user, or found a different router.")
                locate.moved(mt, ip, "typed by the admin", fp, by=request.user.get_username())
                messages.success(request, f"{mt.name} is at {ip} now — RADIUS and the firewall follow.")
            elif act == "new_secret":
                mt.radius_secret = secrets.token_urlsafe(18)
                mt.save()
                if mt.connected:
                    routeros.connect(mt)
                audit(request, "mikrotik.new-secret", mt)
                messages.success(request, "New RADIUS secret set on both sides.")
            elif act == "delete":
                if mt.connected:
                    try:
                        routeros.undo(mt)
                    except routeros.RouterError:
                        pass
                audit(request, "mikrotik.delete", mt)
                mt.delete()
                _firewall()
                messages.success(request, "Removed.")
                return redirect("/mikrotik/")
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except ValueError as e:
            messages.error(request, str(e))
        except Exception as e:
            from .services.locate import WrongRouter
            messages.error(request, str(e) if isinstance(e, WrongRouter) else f"The router answered with an error: {e}")
        nxt = request.POST.get("next") or ""
        return redirect(nxt if nxt.startswith(f"/mikrotik/{pk}/") else f"/mikrotik/{pk}/")


def jobs_state(mt):
    from .services import jobs
    return jobs.state(mt)


class Job(View):
    """The steps of the router's job (polled by its page)."""
    def get(self, request, pk):
        mt = get_object_or_404(MikroTik, pk=pk)
        st = jobs_state(mt) or {"state": "none", "steps": []}
        return JsonResponse({k: st.get(k) for k in ("kind", "state", "steps", "message")})


class Log(View):
    def get(self, request):
        q = RadiusEvent.objects.select_related("router")
        if request.GET.get("bad"):
            q = q.filter(ok=False)
        if request.GET.get("user"):
            q = q.filter(user__icontains=request.GET["user"].strip())
        return render(request, "mikrotik/log.html", {"events": q[:300], "bad": request.GET.get("bad"),
                                                     "user": request.GET.get("user", "")})


class LoginPage(View):
    """The router copies its page from here with /tool fetch (services/portal.py); MikroTik fills in the $(…)
    variables when it serves it. login.html is EasyHotSpot's page or the design's; other files only in a design."""
    def get(self, request, pk, token, name="login.html"):
        from .services import portal
        mt = MikroTik.objects.filter(pk=pk).first()
        if not mt or not hmac.compare_digest(token, page_token(mt)):
            raise Http404
        from apps.hotspot import designs
        name = designs.clean_name(name)
        body = portal.file_for(mt, name) if name else None
        if body is None and name == "login.html":
            body = portal.ehs_page(mt)
        if body is None:
            raise Http404
        if not name.lower().endswith((".html", ".htm")):
            return HttpResponse(body, content_type=designs.content_type(name))
        html = body
        if request.GET.get("preview") and portal.wanted(mt)[0] == "ehs":   # what customers see once the router fills it in
            import re
            t = html.decode()
            t = re.sub(r"\$\(if [^)]*\).*?\$\(endif\)", lambda m: _preview_branch(m.group(0)), t, flags=re.S)
            t = re.sub(r"\$\([a-z-]+\)", "", t)
            html = t.replace('action=""', 'action="#" onsubmit="return false"').encode()
        return HttpResponse(html, content_type="text/html; charset=utf-8")


def _preview_branch(block):
    """$(if chap-id)A$(else)B$(endif) → B ; $(if error)…$(endif) / $(if trial…)…$(endif) → nothing."""
    if "$(else)" in block:
        return block.split("$(else)", 1)[1].rsplit("$(endif)", 1)[0]
    return ""


# ------------------------------------------------------------------ protection, traffic, network
def _guard(request, pk):
    mt = get_object_or_404(MikroTik, pk=pk)
    return mt, _admin(request)


class Protect(View):
    def get(self, request, pk):
        mt, _ = _guard(request, pk)
        from apps.security.models import BlockedHost, SecurityEvent
        o = protect.options(mt)
        stats = protect.summary(mt)
        try:
            on_router, on_router_error = protect.blocked_on(mt), ""
        except Exception as e:                              # noqa: BLE001
            on_router, on_router_error = [], str(e)[:200]
        return render(request, "mikrotik/protect.html", {
            "on_router": on_router, "on_router_error": on_router_error,
            "on_router_customers": sum(1 for r in on_router if r["customer"]),
            "mt": mt, "tab": "protect", "o": o, "stats": stats,
            "dropped": sum(s["packets"] for s in stats if "accept" not in s["rule"] and "allowed" not in s["rule"]
                           and "within limit" not in s["rule"]),
            "caught": len((mt.shield_stats or {}).get("_caught", [])),
            "blocked": BlockedHost.objects.filter(active=True, kind="ip").count(),
            "threats": len(protect._threats()),
            "events": SecurityEvent.objects.filter(source="mikrotik", signature__contains=mt.name)[:40],
            "preview": _preview(mt, o),
        })

    def post(self, request, pk):
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can change protection.")
            return redirect(f"/mikrotik/{pk}/protect/")
        act = request.POST.get("action")
        try:
            if act in ("unblock", "unblock_all", "unblock_customers"):
                if act == "unblock_customers":
                    gone = []
                    for r in protect.blocked_on(mt):
                        if r["customer"]:
                            gone += protect.unblock_on(mt, r["address"], by="admin")
                else:
                    gone = protect.unblock_on(mt, "all" if act == "unblock_all" else request.POST.get("address", ""),
                                              by="admin")
                audit(request, "mikrotik.unblock", mt, addresses=gone[:50])
                messages.success(request, f"Unblocked on {mt.name}: {', '.join(gone[:10])}"
                                          f"{f' and {len(gone) - 10} more' if len(gone) > 10 else ''}."
                                 if gone else "Nothing was blocked there.")
                return redirect(f"/mikrotik/{pk}/protect/#blocked")
            if act in ("apply", "save"):
                if mt.mode == "monitor" and act == "apply":
                    messages.error(request, f"{mt.name} is on Watch only: the box changes nothing on it. "
                                            "Switch it to Hotspot on its Overview page first.")
                    return redirect(f"/mikrotik/{pk}/protect/")
                o = protect.options(mt)
                for k, v in protect.DEFAULTS.items():
                    if isinstance(v, bool):
                        o[k] = bool(request.POST.get(k))
                    else:
                        o[k] = max(0, min(int(request.POST.get(k) or v), 100000))
                mt.shield = o
                mt.wan_interface = (request.POST.get("wan_interface") or "").strip()[:40]
                mt.save()
                if (act == "apply" or mt.shield_on) and mt.mode != "monitor":
                    n, skipped = protect.apply(mt)
                    audit(request, "mikrotik.shield", mt, rules=n, skipped=len(skipped))
                    messages.success(request, f"Protection is on: {n} rules at the top of the router's firewall, "
                                              f"internet side {mt.wan_interface}.")
                    if skipped:
                        messages.warning(request, "This RouterOS can't do: " + "; ".join(skipped) +
                                         ". Everything else is on.")
                else:
                    messages.success(request, "Saved.")
            elif act == "remove":
                n = protect.remove(mt)
                audit(request, "mikrotik.shield-off", mt)
                messages.success(request, f"Protection removed ({n} rules). Your own firewall rules were not touched.")
            elif act == "sync":
                a, r = protect.sync_lists(mt)
                new = protect.harvest(mt)
                messages.success(request, f"Blocklist synced: {a} added, {r} removed · {new} new attacker(s) caught by the router.")
            elif act == "threats":
                n = protect.refresh_threats()
                if mt.shield_on:
                    protect.sync_lists(mt)
                messages.success(request, f"Known attacker networks updated: {n} networks.")
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/protect/")


def _preview(mt, o):
    lines = []
    for path, args in protect.build(o, mt.wan_interface or "<internet>", mt.box_address or "<this box>"):
        menu = path.replace("/ip/firewall/", "/ip firewall ")
        a = " ".join(f'{k}={v if " " not in str(v) else chr(34) + str(v) + chr(34)}' for k, v in args.items())
        lines.append(f"{menu} add {a}")
    return "\n".join(lines)


class Traffic(View):
    def get(self, request, pk):
        mt, _ = _guard(request, pk)
        hours = int(request.GET.get("h") or 6)
        hours = hours if hours in (1, 6, 24, 48) else 6
        rep = netflow.report(mt, hours)
        if request.GET.get("json"):
            return JsonResponse({"timeline": rep["timeline"], "peak": rep["peak"]})
        return render(request, "mikrotik/traffic.html", {"mt": mt, "tab": "traffic", "r": rep, "hours": hours,
                                                         "spans": (1, 6, 24, 48)})

    def post(self, request, pk):
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can change this.")
            return redirect(f"/mikrotik/{pk}/traffic/")
        try:
            if request.POST.get("action") == "on":
                mode = netflow.enable(mt)
                audit(request, "mikrotik.flows-on", mt, mode=mode)
                if mode == "flow":
                    _firewall()
                    messages.success(request, "Traffic Flow is on. Press Apply once so the firewall lets the router's flow "
                                              "reports (UDP 2055) in — the first numbers show within two minutes.")
                else:
                    messages.warning(request, "This router's RouterOS has no Traffic Flow export, so nothing was changed on it. "
                                              "The box now reads its counters once a minute instead: total internet use and "
                                              "top devices. Services, internet addresses and attack spotting need Traffic Flow.")
            elif request.POST.get("action") == "off":
                netflow.disable(mt)
                _firewall()
                audit(request, "mikrotik.flows-off", mt)
                messages.success(request, "Traffic Flow is off and the router's setting is back as it was.")
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/traffic/")


class Network(View):
    def get(self, request, pk):
        mt, _ = _guard(request, pk)
        if request.GET.get("live"):
            try:
                return JsonResponse(netmon.live(mt))
            except Exception as e:
                return JsonResponse({"error": str(e)}, status=502)
        snap, err = {}, ""
        try:
            snap = netmon.snapshot(mt)
        except Exception as e:
            err = str(e)
        res = request.session.pop(f"mt-tool-{pk}", None)
        return render(request, "mikrotik/network.html", {"mt": mt, "tab": "network", "s": snap, "error": err,
                                                         "tool": res})

    def post(self, request, pk):
        mt, admin = _guard(request, pk)
        act = request.POST.get("action")
        try:
            if act == "ping":
                request.session[f"mt-tool-{pk}"] = {"kind": "ping", **netmon.ping(mt, request.POST.get("address"))}
            elif act == "trace":
                request.session[f"mt-tool-{pk}"] = {"kind": "trace", **netmon.traceroute(mt, request.POST.get("address"))}
            elif not admin:
                messages.error(request, "Only an admin can change routes.")
            elif act == "add_route":
                dst = netmon.add_route(mt, request.POST.get("dst", ""), request.POST.get("gateway", ""),
                                       request.POST.get("distance") or 1, request.POST.get("note", ""))
                audit(request, "mikrotik.route-add", mt, dst=dst, gw=request.POST.get("gateway"))
                messages.success(request, f"Route to {dst} added.")
            elif act == "del_route":
                if netmon.remove_route(mt, request.POST.get("id", "")):
                    audit(request, "mikrotik.route-del", mt, id=request.POST.get("id"))
                    messages.success(request, "Route removed.")
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/network/" + ("#tools" if act in ("ping", "trace") else ""))


class SecurityCheck(View):
    """The router's security check: score, findings with fixes, the changes the box made (with undo)."""

    def get(self, request, pk):
        mt, admin = _guard(request, pk)
        result, err = mt.security or {}, ""
        # a live refresh of "?run=1" shows the stored result: only the person clicking runs the check again
        if (request.GET.get("run") and not getattr(request, "ehs_live", False)) or not result:
            try:
                result = rcheck.check(mt)
            except routeros.RouterError as e:
                err = str(e)
            except Exception as e:
                err = f"The router answered with an error: {e}"
        if request.GET.get("format") == "json":
            return JsonResponse(result)
        return render(request, "mikrotik/security.html", {
            "mt": mt, "tab": "security", "r": result, "error": err, "admin": admin,
            "safe": [f for f in result.get("findings", []) if f.get("safe")],
            "changes": RouterChange.objects.filter(router=mt).exclude(key="balance")[:20],
            "ring": 2 * 3.14159 * 52, "groups": [("compromise", "Signs of a break-in", "bi-bug"),
                                                ("update", "RouterOS version", "bi-arrow-up-circle"),
                                                ("access", "Users & passwords", "bi-person-lock"),
                                                ("exposure", "Open to the internet", "bi-globe2"),
                                                ("services", "Services & discovery", "bi-hdd-network")]})

    def post(self, request, pk):
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can change the router.")
            return redirect(f"/mikrotik/{pk}/security/")
        act = request.POST.get("action")
        who = request.user.get_username()
        try:
            if act == "fix":
                key = request.POST.get("key", "")
                f, ch = rcheck.fix(mt, key, by=who, values={"password": request.POST.get("password", "")})
                audit(request, "mikrotik.secure", mt, key=key, title=f["title"])
                messages.success(request, f"Done: {f['fix_label'] or f['title']}." +
                                 (" You can undo it below." if ch.undo_ops else ""))
            elif act == "fix_safe":
                done, failed = rcheck.fix_safe(mt, by=who)
                audit(request, "mikrotik.secure-all", mt, done=len(done), failed=len(failed))
                if done:
                    messages.success(request, f"Fixed {len(done)}: " + "; ".join(done))
                if failed:
                    messages.warning(request, "Not done: " + "; ".join(failed))
                if not done and not failed:
                    messages.info(request, "Nothing safe left to fix automatically.")
            elif act == "undo":
                ch = get_object_or_404(RouterChange, pk=request.POST.get("change"), router=mt)
                rcheck.undo(ch, by=who)
                audit(request, "mikrotik.secure-undo", mt, title=ch.title)
                messages.success(request, f"Undone: {ch.title}.")
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/security/")


def _taptap_view(mt):
    """What TapTap is shown of this router: its lines and who is on which (apps/mikrotik/services/upstream.py)."""
    try:
        from .services import upstream
        got = upstream.summary(mt)
        if not got:
            return None
        import datetime
        got["when"] = datetime.datetime.fromtimestamp(got["at"], tz=datetime.timezone.utc)
        got["rows"] = sorted(got["placed"].items(), key=lambda x: -x[1])
        return got
    except Exception:
        return None


class Balance(View):
    """Load balancing over the router's internet lines."""

    def get(self, request, pk):
        mt, admin = _guard(request, pk)
        if request.GET.get("live"):
            try:
                return JsonResponse(balance.status(mt))
            except Exception as e:
                return JsonResponse({"error": str(e)}, status=502)
        info, err = {}, ""
        try:
            info = balance.detect(mt)
        except routeros.RouterError as e:
            err = str(e)
        except Exception as e:
            err = f"The router answered with an error: {e}"
        cfg = mt.balance or {}
        chosen = {w["iface"]: w for w in cfg.get("wans", [])}
        lines = []
        for i, w in enumerate(info.get("wans", [])):
            c = chosen.get(w["iface"], {})
            lines.append({**w, "on": bool(c) or (not cfg and w["kind"] != "list"), "weight": c.get("weight", 1),
                          "check": c.get("check") or balance.CHECKS[i % len(balance.CHECKS)], "gw_set": c.get("gw", "")})
        applied = None
        if cfg.get("applied_at"):
            import datetime
            applied = datetime.datetime.fromisoformat(cfg["applied_at"])
        return render(request, "mikrotik/balance.html", {
            "mt": mt, "tab": "balance", "info": info, "error": err, "cfg": cfg, "lines": lines, "admin": admin,
            "applied": applied,
            "methods": balance.METHODS, "method": cfg.get("method", "pcc"), "test": request.session.pop(f"lb-test-{pk}", None),
            "history": RouterChange.objects.filter(router=mt, key="balance")[:5], "taptap": _taptap_view(mt)})

    def post(self, request, pk):
        mt, admin = _guard(request, pk)
        act = request.POST.get("action")
        if not admin:
            messages.error(request, "Only an admin can change the router.")
            return redirect(f"/mikrotik/{pk}/balance/")
        try:
            if act == "preview":
                info = balance.detect(mt)
                cfg = balance.config_from(request.POST, info)
                return JsonResponse({"cli": balance.cli(balance.plan(cfg, info), info, cfg)})
            if act == "apply":
                info = balance.detect(mt)
                cfg = balance.config_from(request.POST, info)
                rep = balance.apply(mt, cfg, by=request.user.get_username())
                audit(request, "mikrotik.balance", mt, method=cfg["method"], lines=[w["iface"] for w in cfg["wans"]])
                bad = [x["iface"] for x in rep["lines"] if not x["ok"]]
                if bad:
                    messages.warning(request, f"Load balancing is on ({rep['rules']} entries), but the internet test "
                                              f"failed through {', '.join(bad)}. The other lines carry the traffic; "
                                              "check that line's gateway.")
                else:
                    messages.success(request, f"Load balancing is on: {balance.METHODS[cfg['method']]} over "
                                              f"{', '.join(w['iface'] for w in cfg['wans'])}. Every line reached the "
                                              "internet in the test.")
            elif act == "remove":
                n = balance.remove(mt, by=request.user.get_username())
                audit(request, "mikrotik.balance-off", mt, removed=n)
                messages.success(request, f"Load balancing removed ({n} entries); DHCP/PPPoE routes are back as they were.")
            elif act == "test":
                request.session[f"lb-test-{pk}"] = balance.test_line(mt, request.POST.get("iface", ""))
        except routeros.RouterError as e:
            if act == "preview":
                return JsonResponse({"error": str(e)}, status=400)
            messages.error(request, str(e))
        except Exception as e:
            if act == "preview":
                return JsonResponse({"error": str(e)}, status=400)
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/balance/")


class Vouchers(View):
    """Where this router's codes live and who checks them; make codes for it."""

    def get(self, request, pk):
        mt, _ = _guard(request, pk)
        from apps.hotspot.models import Plan, Session, VoucherBatch
        st = vcopies.status(mt)
        synced = None
        if st["last"].get("at"):
            import datetime
            try:
                synced = datetime.datetime.fromisoformat(st["last"]["at"])
            except ValueError:
                pass
        today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        doc = request.session.pop(f"mt-doctor-{pk}", None)
        return render(request, "mikrotik/vouchers.html", {"doc": doc,
            "mt": mt, "tab": "vouchers", "st": st, "synced": synced, "o": st["o"], "last": st["last"], "modes": vcopies.MODES,
            "plans": Plan.objects.filter(active=True), "connected": bool((mt.setup or {}).get("radius")),
            "online": Session.objects.filter(nas=mt, status="active").count(),
            "today": Session.objects.filter(nas=mt, started_at__gte=today).count(),
            "batches": VoucherBatch.objects.filter(router=mt).select_related("plan")[:10],
        })

    def post(self, request, pk):
        mt, admin = _guard(request, pk)
        act = request.POST.get("action")
        if act == "doctor":                                  # read-only: anyone who can see the router
            code = (request.POST.get("code") or "").strip()[:40]
            request.session[f"mt-doctor-{pk}"] = {"code": code, "steps": doctor.check(mt, code)}
            return redirect(f"/mikrotik/{pk}/vouchers/#doctor")
        if not admin:
            messages.error(request, "Only an admin can change this.")
            return redirect(f"/mikrotik/{pk}/vouchers/")
        if act == "restart_radius":
            from agent import client as agent

            from .services.radius import selftest
            try:
                agent.call("service", name="ehs-radius", action="restart")
                import time
                time.sleep(2)
                st = selftest()
                if st["ok"]:
                    messages.success(request, f"RADIUS service restarted — answering in {st['ms']} ms.")
                else:
                    messages.error(request, "Restarted, but it isn't answering yet. Press Apply, then test again.")
            except Exception as e:
                messages.error(request, f"Couldn't restart it from here ({e}). On the box: systemctl restart ehs-radius")
            audit(request, "mikrotik.radius-restart", mt)
            return redirect(f"/mikrotik/{pk}/vouchers/#doctor")
        try:
            if act == "save":
                o = vcopies.options(mt)
                mode = request.POST.get("validate")
                if mode in {m[0] for m in vcopies.MODES}:
                    o["validate"] = mode
                o["backup"] = bool(request.POST.get("backup"))
                o["plans"] = [x for x in request.POST.getlist("plans") if x][:200]
                o["scope"] = "own" if request.POST.get("scope") == "own" else "all"
                pw = request.POST.get("password")
                o["password"] = pw if pw in ("auto", "blank", "same") else "auto"
                o["max"] = max(10, min(int(request.POST.get("max") or 2000), 20000))
                mt.vouchers = o
                mt.save(update_fields=["vouchers", "updated"])
                r = vcopies.sync(mt)
                # the box as the brain needs the router's hotspot asking it (and its usage reports for "router"):
                # connect again — it changes nothing that is already right and fixes what drifted
                if o["validate"] == "box" or (o["validate"] == "router" and not mt.connected):
                    n = routeros.connect(mt)
                    _firewall()
                    messages.info(request, f"The router's hotspot ({n} profile(s)) asks the box for every login. "
                                           "Press Apply at the top if it shows changes waiting.")
                audit(request, "mikrotik.vouchers", mt, mode=o["validate"], copies=r["copies"])
                label = dict((m[0], m[1]) for m in vcopies.MODES)[o["validate"]]
                messages.success(request, f"{label}. Router copies: {r['copies']} "
                                          f"(+{r['added']} new, {r['updated']} updated, {r['removed']} taken away).")
                if o["validate"] == "router" and not (mt.setup or {}).get("radius"):
                    messages.warning(request, "Press “Connect to the box” on the Overview tab so the router reports "
                                              "usage — until then nothing is recorded.")
                if r["conflicts"]:
                    messages.warning(request, f"{len(r['conflicts'])} code(s) already exist on the router as your own "
                                              f"users and were left alone: {', '.join(r['conflicts'][:5])}…")
            elif act == "sync":
                r = vcopies.sync(mt)
                messages.success(request, f"In step: {r['copies']} copies (+{r['added']}, {r['updated']} updated, "
                                          f"{r['removed']} taken away, {r['kicked']} logged out).")
            elif act == "remove":
                r = vcopies.remove_all(mt)
                audit(request, "mikrotik.vouchers-off", mt)
                messages.success(request, f"Copies taken off the router ({r['removed']}). The box decides every login again.")
            elif act == "generate":
                from apps.hotspot.models import Plan
                from apps.hotspot.services.vouchers import create_batch
                plan = get_object_or_404(Plan, pk=request.POST.get("plan"))
                qty = int(request.POST.get("quantity") or 0)
                batch = create_batch(plan=plan, quantity=qty, user=request.user,
                                     name=(request.POST.get("name") or "").strip()[:80] or
                                     f"{mt.name} · {plan.name} {timezone.localtime():%d %b %H:%M}",
                                     router=mt if request.POST.get("only_here") else None,
                                     note=f"Made for {mt.name}")
                audit(request, "mikrotik.vouchers-made", mt, batch=str(batch.pk), quantity=qty)
                if vcopies.needs_sync(mt):
                    r = vcopies.sync(mt)
                    messages.success(request, f"{qty} codes made and copied to {mt.name} ({r['added']} new on the router).")
                else:
                    messages.success(request, f"{qty} codes made. The box checks them when customers log in on {mt.name}.")
                return redirect(f"/hotspot/batches/{batch.pk}/")
        except ValueError as e:
            messages.error(request, str(e))
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/vouchers/")


class Hello(View):
    """A router that got a new address by DHCP calls this (its ehs-moved script).  The address the call came
    from is only a hint: the box proves it is this router (signed RADIUS probe, then its fingerprint) before
    using it."""
    def get(self, request, pk, token):
        from .services import locate
        mt = MikroTik.objects.filter(pk=pk, enabled=True).first()
        if not mt or not hmac.compare_digest(token, locate.hello_token(mt)):
            raise Http404
        src = request.META.get("REMOTE_ADDR", "")
        said = (request.GET.get("ip") or "").strip()
        if src and src != mt.host:
            locate.hint(mt, src, "its own call")
        if said and said not in (src, mt.host):
            locate.hint(mt, said, "its own call")
        return HttpResponse("ok\n", content_type="text/plain")



# ---------------------------------------------------------------------- configuration versions
class Versions(View):
    """Every version of the router's configuration (on the box's git service): compare, download, put back, push."""

    def get(self, request, pk):
        from .models import ConfigJob
        from .services import versions as V
        mt, admin = _guard(request, pk)
        fmt = request.GET.get("format")
        try:
            if fmt == "compare":
                return JsonResponse(V.compare(mt, request.GET["a"], request.GET.get("b") or "now"))
            if fmt == "job":
                j = get_object_or_404(ConfigJob, pk=request.GET.get("id"), router=mt)
                return JsonResponse({"state": j.state, "label": j.get_state_display(), "log": j.log, "script": j.script})
            if fmt == "push" and admin:
                target = get_object_or_404(MikroTik, pk=request.GET.get("target"))
                return JsonResponse(V.push_plan(mt, request.GET["sha"], target))
        except (V.VersionError, KeyError) as e:
            return JsonResponse({"error": str(e) or "missing a version"}, status=400)
        except Exception as e:                                       # noqa: BLE001 — the router or git answered badly
            return JsonResponse({"error": f"{type(e).__name__}: {e}"[:300]}, status=502)
        r, commits, _tags = V.listing(mt, n=int(request.GET.get("n") or 60))
        from apps.core.modules import is_enabled
        return render(request, "mikrotik/versions.html", {
            "mt": mt, "tab": "versions", "admin": admin, "repo": r, "commits": commits, "st": mt.versions or {},
            "jobs": ConfigJob.objects.filter(router=mt).select_related("source")[:8],
            "pushed": ConfigJob.objects.filter(source=mt).exclude(router=mt).select_related("router")[:5],
            "others": MikroTik.objects.exclude(pk=mt.pk).order_by("name"), "modes": ConfigJob.MODES,
            "code": is_enabled("forge"), "clone": f"http://{request.get_host()}/git/{r.name}.git",
            "share": V.SHARE, "every": V.CHECK_EVERY // 60})

    def post(self, request, pk):
        import json as _json

        from .models import ConfigJob
        from .services import versions as V
        mt, admin = _guard(request, pk)
        act = request.POST.get("action")
        ajax = request.headers.get("x-requested-with") == "fetch"
        back = redirect(f"/mikrotik/{pk}/versions/")
        if not admin:
            if ajax:
                return JsonResponse({"error": "Only an admin can change the router."}, status=403)
            messages.error(request, "Only an admin can change the router.")
            return back
        who = request.user.get_username()
        if act == "snapshot":
            try:
                res = V.capture(mt, reason=request.POST.get("note", "").strip()[:120] or f"Recorded by hand by {who}",
                                by=who, force=True)
            except V.VersionError as e:
                messages.error(request, str(e))
                return back
            if res.get("busy"):
                messages.warning(request, "A version is being recorded right now — look again in a few seconds.")
            else:
                messages.success(request, f"Recorded as {res['sha'][:8]}." if res.get("sha") else "Nothing new on the router.")
            audit(request, "mikrotik.version", mt, sha=res.get("sha"))
            return back
        if act == "settings":
            mt.versions_on = request.POST.get("versions_on") == "on"
            mt.versions_backup = request.POST.get("versions_backup") == "on"
            mt.ssh_port = max(1, min(65535, int(request.POST.get("ssh_port") or 22)))
            mt.save(update_fields=["versions_on", "versions_backup", "ssh_port", "updated"])
            V._state(mt, error="", retry_at=0)
            messages.success(request, "Saved.")
            return back
        if act == "good":
            try:
                name = V.mark_good(mt, request.POST["sha"], who)
                messages.success(request, f"Marked as known good ({name}).")
            except Exception as e:                                   # noqa: BLE001
                messages.error(request, str(e))
            return back
        if act in ("rollback", "push", "preview"):
            sha = request.POST.get("sha", "")
            mode = request.POST.get("mode") if request.POST.get("mode") in dict(ConfigJob.MODES) else "apply"
            secs = [x for x in request.POST.getlist("sections") if x.startswith("/")]
            try:
                mapping = _json.loads(request.POST.get("mapping") or "{}")
            except ValueError:
                mapping = {}
            pushing = act == "push" or (act == "preview" and request.POST.getlist("targets"))
            targets = [mt] if not pushing else list(MikroTik.objects.filter(pk__in=request.POST.getlist("targets")).exclude(pk=mt.pk))
            if pushing and not targets and request.POST.get("target"):
                targets = list(MikroTik.objects.filter(pk=request.POST["target"]).exclude(pk=mt.pk))
            if not targets:
                return JsonResponse({"error": "Choose at least one router."}, status=400)
            r = V.repo_for(mt)
            if act == "preview":
                t = targets[0]
                job = ConfigJob(router=t, source=None if t == mt else mt, repo=r.name, sha=sha, mode=mode, sections=secs,
                                mapping=(mapping.get(str(t.pk)) if t != mt else {}) or {})
                try:
                    script, touched, _ = V.preview(job)
                except Exception as e:                               # noqa: BLE001
                    return JsonResponse({"error": str(e)[:300]}, status=400)
                return JsonResponse({"script": script, "touched": [{"path": p, "label": V.label(p)} for p in touched],
                                     "lines": sum(1 for x in script.splitlines() if x and not x.startswith("#"))})
            if request.POST.get("confirm", "").strip().upper() != ("PUSH" if act == "push" else "ROLLBACK") and mode != "apply":
                return JsonResponse({"error": f"Type {'PUSH' if act == 'push' else 'ROLLBACK'} to confirm: the router restarts."}, status=400)
            made = []
            for t in targets:
                job = ConfigJob.objects.create(router=t, source=None if t == mt else mt, repo=r.name, sha=sha, mode=mode,
                                               sections=secs, mapping=(mapping.get(str(t.pk)) if t != mt else {}) or {}, by=who)
                audit(request, f"mikrotik.{act}", t, sha=sha, mode=mode, source=mt.name, sections=secs)
                V.start(job)
                made.append({"id": str(job.pk), "router": t.name, "url": f"/mikrotik/{t.pk}/versions/"})
            return JsonResponse({"jobs": made})
        return back


class VersionFile(View):
    """Downloads: one version's export (.rsc), the router's backup (.backup), all its files (.zip) — or the
    whole history as a git bundle (git clone it anywhere)."""

    def get(self, request, pk, sha="", kind=""):
        from apps.forge.services import git as G

        from .services import versions as V
        mt, admin = _guard(request, pk)
        if not admin:                       # passwords are in these files
            raise Http404
        r = V.repo_for(mt)
        stamp = timezone.localtime().strftime("%Y%m%d")
        base = f"{r.name}"
        if kind == "bundle":
            resp = HttpResponse(V.bundle(r), content_type="application/octet-stream")
            resp["Content-Disposition"] = f'attachment; filename="{base}-{stamp}.bundle"'
            return resp
        try:
            sha = G.resolve(r, sha if sha != "latest" else r.default_branch) or ""
        except G.GitError:
            sha = ""
        if not sha:
            raise Http404
        if kind == "zip":
            resp = HttpResponse(V.archive(r, sha), content_type="application/zip")
            resp["Content-Disposition"] = f'attachment; filename="{base}-{sha[:8]}.zip"'
            return resp
        file = {"rsc": "export.rsc", "backup": "router.backup"}.get(kind)
        data = V._blob(r, sha, file) if file else None
        if data is None:
            raise Http404
        resp = HttpResponse(data, content_type="text/plain; charset=utf-8" if kind == "rsc" else "application/octet-stream")
        name = f"{slugify_name(mt.name)}-{sha[:8]}.{kind}"
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
        audit(request, "mikrotik.version-download", mt, sha=sha, kind=kind)
        return resp


def slugify_name(s):
    from django.utils.text import slugify
    return slugify(s) or "mikrotik"


# ---------------------------------------------------------------------- configure, with the conflicts worked out
class Configure(View):
    """Ports and everyday settings with selects: the box plans, checks what would clash, then applies it with the
    safety switch (a version before and after)."""

    def get(self, request, pk):
        from .models import ConfigJob
        from .services import configure as C
        mt, admin = _guard(request, pk)
        fmt = request.GET.get("format")
        if fmt in ("state", "fields"):
            try:
                st = C.read(mt)
            except Exception as e:                                       # noqa: BLE001
                return JsonResponse({"error": routeros.router_message(e)}, status=502)
            if fmt == "state":
                return JsonResponse(C.overview(st))
            r = C.RECIPES.get(request.GET.get("recipe"))
            if not r:
                raise Http404
            fields = r["fields"](st, request.GET.get("port", "")) if request.GET.get("recipe") == "port" else r["fields"](st)
            return JsonResponse({"title": r["title"], "fields": fields})
        state, err = None, ""
        try:
            state = C.overview(C.read(mt))
        except Exception as e:                                           # noqa: BLE001
            err = str(e)
        return render(request, "mikrotik/configure.html", {
            "mt": mt, "tab": "configure", "admin": admin, "o": state, "error": err,
            "jobs": ConfigJob.objects.filter(router=mt, mode="script")[:6]})

    def post(self, request, pk):
        import json as _json

        from .models import ConfigJob
        from .services import configure as C
        from .services import versions as V
        mt, admin = _guard(request, pk)
        if not admin:
            return JsonResponse({"error": "Only an admin can change the router."}, status=403)
        try:
            body = _json.loads(request.body or b"{}")
        except ValueError:
            body = {}
        recipe, values = body.get("recipe", ""), body.get("values") or {}
        try:
            st = C.read(mt)
        except Exception as e:                                           # noqa: BLE001
            return JsonResponse({"error": f"The box cannot read {mt.name}: {e}"}, status=502)
        p = C.plan(st, recipe, values)
        out = p.json()
        if body.get("action") != "apply":
            return JsonResponse(out)
        if p.blocked:
            return JsonResponse({**out, "error": "This would break something: see the red lines."}, status=400)
        if p.empty:
            return JsonResponse({**out, "error": "Nothing to change."}, status=400)
        who = request.user.get_username()
        job = ConfigJob.objects.create(router=mt, mode="script", script=p.script(), by=who,
                                       title=f"{p.title} — {'; '.join(s['text'] for s in p.steps)}"[:200])
        audit(request, "mikrotik.configure", mt, recipe=recipe, steps=[s["text"] for s in p.steps])
        V.start(job)
        return JsonResponse({**out, "job": str(job.pk)})


class Terminal(View):
    """The router's own console (RouterOS over SSH), as in WinBox › New Terminal."""
    CHIPS = [
        ("Look", [("Interfaces", "/interface print", 1), ("Addresses", "/ip address print", 1), ("Routes", "/ip route print", 1),
                  ("DHCP leases", "/ip dhcp-server lease print", 1), ("Who is online", "/ip hotspot active print", 1),
                  ("CPU & memory", "/system resource print", 1), ("Firewall counters", "/ip firewall filter print stats", 1),
                  ("Connections", "/ip firewall connection print count-only", 1)]),
        ("Watch (Ctrl+C stops)", [("Log, live", "/log print follow-only", 1), ("Resources, live", "/system resource monitor", 1),
                                   ("Traffic on a port…", "/interface monitor-traffic ether1", 0), ("Torch…", "/tool torch interface=ether1", 0)]),
        ("Test", [("Ping Google DNS", "/ping 8.8.8.8 count=4", 1), ("Traceroute…", "/tool traceroute 8.8.8.8 count=1", 0),
                  ("Flush the DNS cache", "/ip dns cache flush", 1), ("Who is next door", "/ip neighbor print", 1)]),
        ("Change carefully", [("Show the whole configuration", "/export", 1), ("Backup on the router", "/system backup save name=before-terminal", 1),
                              ("Undo the last change", "/undo", 1), ("What changed lately", "/system history print", 1)]),
    ]

    def get(self, request, pk):
        from apps.core import webterm
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can open the router's terminal.")
            return redirect(f"/mikrotik/{pk}/")
        title = f"mikrotik:{mt.pk}"
        live = [x["sid"] for x in webterm.sessions(request.user) if x["alive"] and x.get("title") == title]
        import json as _json
        return render(request, "mikrotik/terminal.html", {
            "mt": mt, "tab": "terminal", "chips": self.CHIPS, "live_sids": _json.dumps(live),
            "others": MikroTik.objects.exclude(pk=mt.pk).order_by("name")})

    def post(self, request, pk):
        import sys

        from apps.core import webterm
        mt, admin = _guard(request, pk)
        if not admin:
            return JsonResponse({"error": "Only an admin can open the router's terminal."}, status=403)
        try:
            sid = webterm.start(request.user, request.POST.get("cols", 100), request.POST.get("rows", 30),
                                cmd=[sys.executable, "manage.py", "ehs_rosterm", str(mt.pk), "--user", request.user.get_username()],
                                title=f"mikrotik:{mt.pk}")
        except ValueError as e:
            return JsonResponse({"error": str(e)}, status=429)
        audit(request, "mikrotik.terminal", mt, session=sid)
        return JsonResponse({"sid": sid})

class Discover(View):
    """Like WinBox's Neighbours tab: every MikroTik the box hears (discovery) or sees (MAC on its LAN)."""
    def get(self, request):
        if not _admin(request):
            return JsonResponse({"error": "admins only"}, status=403)
        from .services import adopt
        rows = adopt.scan(wait=3.0, use_cache=request.GET.get("cached") == "1")
        return JsonResponse({"routers": rows, "at": timezone.now().isoformat()})


class Adopt(View):
    """Add a MikroTik with its SSH admin login: the box makes its own user, opens the API to itself, saves it."""
    def post(self, request):
        if not _admin(request):
            messages.error(request, "Only an admin can add routers.")
            return redirect("/mikrotik/")
        from .services import adopt
        d = request.POST
        target = {k: (d.get(k) or "").strip()[:80] for k in ("ip", "mac", "port", "ipv6", "router_port", "how")}
        if target["how"] not in ("lan", "borrow", "ipv6", "none", ""):
            target["how"] = ""
        try:
            mt = adopt.adopt(target, d.get("admin_user") or "admin", d.get("admin_password") or "",
                             name=d.get("name", ""), mode=d.get("mode", "hotspot"),
                             ssh_port=int(d.get("ssh_port") or 22), placement=d.get("placement") or "keep",
                             user=request.user)
        except (adopt.AdoptError, ValueError) as e:
            messages.error(request, str(e))
            return redirect("/mikrotik/#find")
        except Exception as e:                                       # noqa: BLE001 — the agent, the network…
            messages.error(request, f"Could not add it: {e.__class__.__name__}: {e}")
            return redirect("/mikrotik/#find")
        audit(request, "mikrotik.adopt", mt, host=mt.host, via=(mt.setup or {}).get("adopted", {}).get("via", ""))
        _firewall()
        try:
            routeros.probe(mt)
            messages.success(request, f"{mt.name} added over SSH: {mt.identity} · RouterOS {mt.version} at {mt.host}. "
                                      "The box made its own user there (usable from this box only) — the admin "
                                      "password you typed was not kept. Next: Connect the hotspot.")
        except routeros.RouterError as e:
            mt.status, mt.error = "error", str(e)
            mt.save()
            messages.warning(request, f"Set up over SSH, but the API did not answer yet: {e}")
        return redirect(f"/mikrotik/{mt.pk}/")


class LoginRoutes(View):
    """Login names (login.wifi …) and where the box sends each one — TapTap's, recorded by themselves, and the
    box's own. Every MikroTik answers these names with the box's address."""
    def get(self, request):
        from .models import LoginRoute
        from .services import login_routes
        with contextlib.suppress(Exception):
            login_routes.sync()
        return render(request, "mikrotik/login_routes.html", {
            "routes": LoginRoute.objects.all(), "routers": MikroTik.objects.filter(enabled=True)})

    def post(self, request):
        from django.contrib import messages
        from django.core.cache import cache

        from .models import LoginRoute
        from .services import login_routes
        f = request.POST
        act = f.get("action", "save")
        if act == "delete":
            LoginRoute.objects.filter(pk=f.get("pk"), source="box").delete()
        elif act == "toggle":
            r = LoginRoute.objects.filter(pk=f.get("pk")).first()
            if r:
                r.active = not r.active
                r.save(update_fields=["active", "updated"])
        else:
            name = login_routes.clean(f.get("name"))
            go = "url" if f.get("go") == "url" else "portal"
            url = (f.get("url") or "").strip()
            if not name:
                messages.error(request, "Type a name with a dot, for example login.wifi.")
                return redirect("/mikrotik/login-routes/")
            if go == "url" and not url.startswith(("https://", "http://")):
                messages.error(request, "A web page needs its full address (https://…).")
                return redirect("/mikrotik/login-routes/")
            r = LoginRoute.objects.filter(pk=f.get("pk")).first() if f.get("pk") else None
            r = r or LoginRoute.objects.filter(name=name).first() or LoginRoute(name=name)
            r.name, r.go, r.url, r.active = name, go, url if go == "url" else "", True
            r.source = "box" if not r.pk else r.source
            r.save()
            messages.success(request, f"{name} → {url if go == 'url' else 'the captive page'}. The routers get it now.")
        cache.delete(login_routes.NAMES_KEY)
        with contextlib.suppress(Exception):
            from .tasks import keep_login_names
            keep_login_names.delay()
        return redirect("/mikrotik/login-routes/")


class DhcpWatch(View):
    """Every router: other DHCP servers on its customers' network — which MAC, which maker, which port, which address."""
    def get(self, request):
        rows = []
        for mt in MikroTik.objects.filter(enabled=True).order_by("name"):
            w = (mt.setup or {}).get("dhcp_watch") or {}
            if mt.mode != "hotspot" and not w:
                continue
            from .services.dhcp_watch import SOURCES
            src = w.get("sources") or {}
            rows.append({"mt": mt, "at": (w.get("at") or "")[:16].replace("T", " "), "rogues": w.get("rogues") or [],
                         "ours": w.get("known") if isinstance(w.get("known"), list) else [],
                         "guarded": w.get("guarded") or [],
                         "first": {k: str(v)[:16].replace("T", " ") for k, v in (w.get("first_seen") or {}).items()},
                         "trusted": w.get("trusted") or [], "filters": w.get("filters") or [],
                         "auto": bool(w.get("auto_block")),
                         "sources": [(SOURCES.get(k, k), n, k) for k, n in sorted(src.items(), key=lambda kv: -kv[1]) if n],
                         "known": w.get("filters") is not None})
        return render(request, "mikrotik/dhcp_watch.html", {"rows": rows, "can_manage": _admin(request),
                                                            "bad": sum(1 for r in rows if r["rogues"]),
                                                            "all_auto": bool(rows) and all(r["auto"] for r in rows)})

    def post(self, request):
        from django.contrib import messages
        pk = request.POST.get("pk")
        action = request.POST.get("action")
        if action in ("auto_on", "auto_off"):                # the owner's choice: tell only, or also block
            from .services import dhcp_watch
            if not _admin(request):
                messages.error(request, "Only an admin can change DHCP watch.")
                return redirect("/mikrotik/dhcp-watch/")
            on = action == "auto_on"
            routers = (MikroTik.objects.filter(enabled=True, mode="hotspot") if pk == "all"
                       else MikroTik.objects.filter(pk=pk, enabled=True))
            names = []
            for mt in routers:
                dhcp_watch.set_auto(mt, on)
                audit(request, "mikrotik.dhcp-" + action.replace("_", "-"), mt, what=action)
                names.append(mt.name)
            if not names:
                messages.error(request, "No such router.")
            elif on:
                messages.success(request, f"{', '.join(names)}: another DHCP server the router hears is now blocked "
                                          "at once, and you are told. Press Check now to apply it.")
            else:
                messages.success(request, f"{', '.join(names)}: other DHCP servers are only reported. Filters made "
                                          "before stay until you remove them.")
            return redirect("/mikrotik/dhcp-watch/" + (f"#dw-{pk}" if pk and pk != "all" else ""))
        if action in ("trust", "untrust", "block", "unblock") and pk:
            from .services import dhcp_watch
            mt = get_object_or_404(MikroTik, pk=pk, enabled=True)
            if not _admin(request):
                messages.error(request, "Only an admin can change DHCP watch.")
                return redirect("/mikrotik/dhcp-watch/")
            try:
                mac = request.POST.get("mac", "")
                if action in ("block", "unblock"):
                    if request.POST.get("confirm") != "yes":
                        raise ValueError("Confirm the selected DHCP filter change first.")
                    done = dhcp_watch.set_block(mt, mac, block=action == "block")
                else:
                    done = dhcp_watch.trust(mt, mac, on=action == "trust")
                audit(request, "mikrotik.dhcp-" + action, mt, mac=mac, what=action)
                messages.success(request, f"{mt.name}: " + "; ".join(done) + ".")
            except Exception as e:                           # noqa: BLE001
                messages.error(request, f"{mt.name}: {e}")
            return redirect("/mikrotik/dhcp-watch/")
        if pk:
            from .services import dhcp_watch
            mt = MikroTik.objects.filter(pk=pk).first()
            if mt:
                try:
                    r = dhcp_watch.scan(mt, fix=_admin(request) and mt.mode == "hotspot")
                    blocked = [x for x in r["rogues"] if x.get("auto")]
                    messages.success(request, f"{mt.name} · {len(r['rogues'])} other DHCP server(s)"
                                              + (f", {len(blocked)} blocked now (automatic blocking is on)." if blocked
                                                 else ". No blocking rules changed."))
                except Exception as e:                       # noqa: BLE001
                    messages.error(request, f"{mt.name}: {e}")
        else:
            from .tasks import watch_dhcp
            watch_dhcp.delay()
            messages.success(request, "Every router is being checked; the list fills in within a minute.")
        return redirect("/mikrotik/dhcp-watch/")


class Starter(View):
    """The starter configuration for a new MikroTik, with your ports and networks (services/starter.py)."""
    def get(self, request):
        from .services import starter
        vals = {k: request.GET.get(k) for k in starter.DEFAULTS if k in request.GET}
        try:
            script, error = starter.render(vals), ""
            notes = starter.notes(vals)
        except starter.StarterError as e:
            script, error, notes = "", str(e), {}
        if script and request.GET.get("download"):
            resp = HttpResponse(script, content_type="text/plain; charset=utf-8")
            name = "ehs-starter.rsc" if request.GET["download"] == "rsc" else "ehs-starter.txt"
            resp["Content-Disposition"] = f'attachment; filename="{name}"'
            return resp
        cur = {**starter.DEFAULTS, **{k: v for k, v in vals.items() if v is not None}}
        fields = [{"key": k, "label": label, "value": cur[k], "hint": hint} for k, label, _, hint in starter.FIELDS]
        return render(request, "mikrotik/starter.html", {"fields": fields, "script": script, "error": error,
                                                         "notes": notes, "query": request.GET.urlencode()})


class Keeper(View):
    """Session keeper: customers whose session dropped are logged back in by themselves (services/keeper.py)."""
    def get(self, request, pk):
        from .services import keeper
        mt, admin = _guard(request, pk)
        return render(request, "mikrotik/keeper.html", {"mt": mt, "tab": "keeper", "admin": admin,
                                                         "st": keeper.status(mt), "why_not": keeper.can(mt),
                                                         "every": keeper.EVERY, "days": keeper.COOKIE_DAYS})

    def post(self, request, pk):
        from .services import keeper
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can change this.")
            return redirect(f"/mikrotik/{pk}/keeper/")
        try:
            if request.POST.get("action") == "off":
                keeper.disable(mt)
                messages.success(request, "Session keeper off: every setting is back as it was. It stays off until "
                                          "you switch it on again.")
            else:
                done = keeper.enable(mt)
                messages.success(request, "Session keeper on" + (": " + "; ".join(done) if done else " (already in place)."))
            audit(request, "mikrotik.keeper", mt, what=request.POST.get("action") or "on")
        except Exception as e:                               # noqa: BLE001
            messages.error(request, f"{mt.name}: {routeros.router_message(e)}")
        return redirect(f"/mikrotik/{pk}/keeper/")


class Footprint(View):
    """What the box put on this router: every rule, list, entry and script, explained — and switched off, tried
    without, or removed with a click (what you would type in the router's terminal)."""
    def get(self, request, pk):
        from urllib.parse import quote

        from .services import footprint as fp
        mt, admin = _guard(request, pk)
        symptom = request.GET.get("symptom") if request.GET.get("symptom") in fp.SYMPTOMS else ""
        try:
            rep, error = fp.scan(mt), ""
        except Exception as e:                               # noqa: BLE001
            rep, error = {"items": [], "families": [], "trials": [], "count": 0}, routeros.router_message(e)
        sus = {i["key"] for i in fp.suspects(rep, symptom)} if symptom else set()
        for i in rep["items"]:
            i["suspect"] = i["key"] in sus
            i["term"] = quote("\n".join(x for x in ("# " + i["title"], i["cmd_look"]) if x))
            i["term_off"] = quote(f"# switch off: {i['title']}\n{i['cmd_disable']}") if i["cmd_disable"] else ""
            i["term_rm"] = quote(f"# remove: {i['title']}\n{i['cmd_remove']}") if i["cmd_remove"] else ""
        log_ = list(reversed(((mt.setup or {}).get("footprint") or {}).get("log") or []))[:12]
        import datetime
        for x in log_:
            x["when"] = datetime.datetime.fromtimestamp(x["at"], tz=datetime.timezone.utc)
        for t in rep["trials"]:
            t["left"] = max(0, round((t["until"] - __import__("time").time()) / 60))
        return render(request, "mikrotik/footprint.html", {
            "mt": mt, "tab": "footprint", "rep": rep, "error": error, "admin": admin, "symptom": symptom,
            "symptoms": list(fp.SYMPTOMS.items()), "suspects": [i for i in fp.suspects(rep, symptom)][:8] if symptom else [],
            "log": log_, "hot": [i for i in rep["items"] if i.get("hot")]})

    def post(self, request, pk):
        from .services import footprint as fp
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can change what the box put on the router.")
            return redirect(f"/mikrotik/{pk}/footprint/")
        act = request.POST.get("action", "")
        try:
            if act == "restore":
                n = fp.restore_due(mt, force=True)
                messages.success(request, f"Put back now: {n} item(s) switched on again.")
            else:
                keys = request.POST.getlist("key")
                done = fp.act(mt, act, keys, minutes=request.POST.get("minutes") or 10, by=request.user.get_username())
                audit(request, "mikrotik.footprint", mt, what=act, items=keys[:20])
                messages.success(request, "; ".join(done)[:500] + ".")
        except Exception as e:                               # noqa: BLE001
            messages.error(request, str(e) if isinstance(e, ValueError) else routeros.router_message(e))
        nxt = request.POST.get("next") or ""
        return redirect(f"/mikrotik/{pk}/footprint/" + (nxt if nxt.startswith("?") else ""))


class TapTapChanges(View):
    """TapTap and this router: TapTap's changes the box applied (or that wait for you), the setting, and changes made
    on the router outside the box — with Undo."""
    def get(self, request, pk):
        from apps.taptap.handoff import GATES, gate
        from apps.taptap.models import TapTapHandoff
        mt, admin = _guard(request, pk)
        outside = list((mt.setup or {}).get("outside") or [])
        for o in outside:
            with contextlib.suppress(Exception):
                o["when"] = timezone.datetime.fromisoformat(o["at"])
        return render(request, "mikrotik/taptap.html", {
            "mt": mt, "tab": "taptap", "admin": admin, "gate": gate(mt), "GATES": GATES,
            "handoffs": TapTapHandoff.objects.filter(router=mt)[:60], "outside": outside,
            "held": TapTapHandoff.objects.filter(router=mt, status="held").count()})

    def post(self, request, pk):
        from apps.taptap import handoff as H
        from apps.taptap.models import TapTapHandoff

        from .services import versions as V
        mt, admin = _guard(request, pk)
        if not admin:
            messages.error(request, "Only an admin can decide on TapTap's changes.")
            return redirect(f"/mikrotik/{pk}/taptap/")
        act = request.POST.get("action")
        try:
            if act == "gate":
                g = request.POST.get("gate")
                if g not in dict(H.GATES):
                    raise ValueError("Unknown setting.")
                mt.setup = {**(mt.setup or {}), "taptap_gate": g}
                type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
                audit(request, "mikrotik.taptap-gate", mt, gate=g)
                messages.success(request, f"TapTap's changes on {mt.name}: {dict(H.GATES)[g].lower()}.")
            elif act in ("approve", "refuse"):
                h = get_object_or_404(TapTapHandoff, pk=request.POST.get("handoff"), router=mt)
                st = H.approve(h, request.user) if act == "approve" else H.refuse(h, request.user)
                audit(request, f"mikrotik.taptap-{act}", mt, ref=h.ref, label=h.label, status=st)
                h.refresh_from_db()
                (messages.success if st in ("done", "refused") else messages.warning)(
                    request, f"TapTap #{h.ref} ({h.label}): {h.get_status_display().lower()} — {h.result}")
            elif act == "undo":
                job = V.undo_outside(mt, request.POST.get("sha", ""), request.user.get_username())
                audit(request, "mikrotik.undo-outside", mt, sha=request.POST.get("sha", ""))
                messages.success(request, f"Putting back {', '.join(job.sections)} as they were — follow it on the Versions tab.")
        except (ValueError, V.VersionError) as e:
            messages.error(request, str(e))
        return redirect(f"/mikrotik/{pk}/taptap/")


class RouterDoctor(View):
    """Router Doctor: pick what customers say (no login page, no internet…), the box tests the router for it and puts
    right what it can — with the guide and the router commands for a person standing at the router."""
    LEVELS = ("fail", "warn", "info", "fixed", "ok")      # worst first

    @staticmethod
    def _ago(ts, now):
        s = max(0, int(now - ts))
        if s < 90:
            return "just now"
        if s < 5400:
            return f"{round(s / 60)} min ago"
        if s < 129600:
            return f"{round(s / 3600)} h ago"
        return f"{round(s / 86400)} days ago"

    @classmethod
    def _tone(cls, findings):
        lv = {f.get("level") for f in findings}
        if lv == {"info"}:
            return "info"
        return "fail" if "fail" in lv else "warn" if "warn" in lv else "fixed" if "fixed" in lv else "ok"

    @classmethod
    def _picture(cls, rd, st, now):
        """The page's picture of a router: every place with its latest results, the things that need the owner first."""
        import datetime
        last = st.get("last")
        stored = st.get("areas") or {}
        if not stored and last:                       # examined before places kept their own results
            stored = {a: {"at": last["at"], "policy": last.get("policy"),
                          "findings": [f for f in last.get("findings") or [] if f.get("area") == a]}
                      for a in set(last.get("symptoms") or []) | {f.get("area") for f in last.get("findings") or []}}
        order = {lv: i for i, lv in enumerate(cls.LEVELS)}
        areas, attention, counts = [], [], dict.fromkeys(cls.LEVELS, 0)
        for key, (name, icon) in rd.AREAS.items():
            p = stored.get(key)
            fs = list((p or {}).get("findings") or [])
            for f in fs:
                counts[f.get("level", "info")] = counts.get(f.get("level", "info"), 0) + 1
                if f.get("level") != "ok":
                    attention.append({**f, "area_name": name, "area_icon": icon})
            bad = sum(1 for f in fs if f.get("level") in ("fail", "warn"))
            areas.append({
                "key": key, "name": name, "icon": icon, "symptom": rd.SYMPTOMS.get(key, ""), "tested": p is not None,
                "tone": cls._tone(fs) if p is not None else "untested", "findings": fs, "bad": bad,
                "ok": sum(1 for f in fs if f.get("level") == "ok"), "fixed": sum(1 for f in fs if f.get("fixed")),
                "notes": sum(1 for f in fs if f.get("level") == "info"),
                "ago": cls._ago(p["at"], now) if p else "",
                "stale": bool(p and last and abs(p["at"] - last["at"]) > 1),
                "when": datetime.datetime.fromtimestamp(p["at"]).strftime("%d %b %H:%M") if p else ""})
        attention.sort(key=lambda f: order.get(f.get("level"), 9))
        tested = [a for a in areas if a["tested"]]
        fails, warns = counts["fail"], counts["warn"]
        if not tested:
            headline, tone = "Not examined yet", "untested"
        elif fails:
            headline, tone = f"{fails} problem{'s' if fails != 1 else ''} stop{'' if fails != 1 else 's'} customers", "fail"
        elif warns:
            headline, tone = f"Works · {warns} thing{'s' if warns != 1 else ''} to look at", "warn"
        else:
            headline, tone = "Healthy", "ok"
        return {"areas": areas, "attention": attention, "counts": counts, "headline": headline, "tone": tone,
                "needs": [f for f in attention if f.get("level") != "fixed"],
                "put_right": [f for f in attention if f.get("level") == "fixed"],
                "total": sum(counts.values()), "tested": len(tested)}

    def get(self, request, pk=None):
        import datetime
        import time as _time

        from .services import router_doctor as rd
        routers = list(MikroTik.objects.filter(enabled=True).order_by("name"))
        mt = next((m for m in routers if str(m.pk) == str(pk)), routers[0] if routers else None)
        now = _time.time()
        st = dict((mt.setup or {}).get("doctor") or {}) if mt else {}
        last = st.get("last")
        log = list(reversed(st.get("log") or []))[:15]
        key_area = {f.get("key"): a for a, p in (st.get("areas") or {}).items() for f in (p or {}).get("findings") or []}
        for e in log:
            e["when"] = datetime.datetime.fromtimestamp(e.get("at", 0)).strftime("%d %b %H:%M")
            e["ago"] = self._ago(e.get("at", 0), now)
            e["area"] = rd.AREAS.get(key_area.get(e.get("key")), ("", "bi-magic"))
        when = datetime.datetime.fromtimestamp(last["at"]).strftime("%d %b %H:%M") if last else ""
        pills = []
        for r in routers:
            rl = ((r.setup or {}).get("doctor") or {}).get("last")
            pills.append({"r": r, "tone": self._tone(rl.get("findings") or []) if rl else "untested"})
        heal = "auto"
        if mt:
            try:
                from apps.healing.models import RouterHeal
                h = RouterHeal.objects.filter(router=mt).first()
                heal = h.mode if h else "auto"
            except Exception:                            # noqa: BLE001 — self-healing not installed
                pass
        icons = {k: v[1] for k, v in rd.AREAS.items()}
        return render(request, "mikrotik/router_doctor.html", {
            "routers": routers, "pills": pills, "mt": mt, "last": last, "when": when, "log": log,
            "ago": self._ago(last["at"], now) if last else "",
            "pic": self._picture(rd, st, now) if mt else None,
            "symptoms": [(k, v, icons.get(k, "bi-question-circle"), rd.AREAS.get(k, (k,))[0]) for k, v in rd.SYMPTOMS.items()],
            "guide": [{**g, "icon": icons.get(g["symptom"], "bi-book"), "name": rd.AREAS.get(g["symptom"], ("",))[0]}
                      for g in rd.GUIDE],
            "sweeps_fix": heal == "auto" and mt is not None and mt.mode != "monitor",
            "boat": bool(st.get("radius_lifeboat"))})

    def post(self, request, pk=None):
        from django.contrib import messages

        from .services import router_doctor as rd
        mt = MikroTik.objects.filter(pk=pk).first() if pk else None
        if not mt:
            return redirect("/mikrotik/doctor/")
        symptoms = [s for s in request.POST.getlist("symptom") if s in rd.SYMPTOMS] or None
        policy = {"look": "none", "fix": "safe", "all": "all"}.get(request.POST.get("policy"), "safe")
        run = request.POST.get("run", "")             # one place from the page: "fix:internet", "look:captive"
        if run:
            how, _, place = run.partition(":")
            symptoms = [place] if place in rd.SYMPTOMS else symptoms
            policy = {"look": "none", "fix": "safe", "all": "all"}.get(how, "safe")
        try:
            rep = rd.examine(mt, symptoms=symptoms, policy=policy)
            (messages.success if "Healthy" in rep["verdict"] or rep["fixed"] else messages.warning)(
                request, f"{mt.name}: {rep['verdict']}")
        except Exception as e:                               # noqa: BLE001
            messages.error(request, f"{mt.name}: the router did not answer ({e})")
        return redirect(f"/mikrotik/{mt.pk}/doctor/")


urlpatterns = [
    path("", Index.as_view()),
    path("doctor/", RouterDoctor.as_view()),
    path("<uuid:pk>/doctor/", RouterDoctor.as_view()),
    path("<uuid:pk>/footprint/", Footprint.as_view()),
    path("<uuid:pk>/keeper/", Keeper.as_view()),
    path("<uuid:pk>/taptap/", TapTapChanges.as_view()),
    path("discover/", Discover.as_view()),
    path("adopt/", Adopt.as_view()),
    path("hello/<uuid:pk>/<str:token>/", Hello.as_view()),
    path("log/", Log.as_view()),
    path("login-routes/", LoginRoutes.as_view()),
    path("dhcp-watch/", DhcpWatch.as_view()),
    path("starter/", Starter.as_view()),
    path("<uuid:pk>/", Detail.as_view()),
    path("<uuid:pk>/job/", Job.as_view()),
    path("<uuid:pk>/protect/", Protect.as_view()),
    path("<uuid:pk>/vouchers/", Vouchers.as_view()),
    path("<uuid:pk>/traffic/", Traffic.as_view()),
    path("<uuid:pk>/network/", Network.as_view()),
    path("<uuid:pk>/security/", SecurityCheck.as_view()),
    path("<uuid:pk>/balance/", Balance.as_view()),
    path("<uuid:pk>/versions/", Versions.as_view()),
    path("<uuid:pk>/configure/", Configure.as_view()),
    path("<uuid:pk>/terminal/", Terminal.as_view()),
    path("<uuid:pk>/versions/history.bundle", VersionFile.as_view(), {"kind": "bundle"}),
    path("<uuid:pk>/versions/<str:sha>.<str:kind>", VersionFile.as_view()),
    path("page/<uuid:pk>/<str:token>/<path:name>", LoginPage.as_view()),
]
