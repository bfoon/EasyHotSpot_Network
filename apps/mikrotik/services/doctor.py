"""“Why can't this code log in?” — follows one code down the whole path, box → router → portal, and says
where it breaks.  Nothing is changed: the box's own decision is taken in a transaction that is rolled back.

Each step: {"state": "ok" | "warn" | "fail" | "info", "title", "detail", "fix"} — fix names an action the
page can offer as a button (connect, login_page, sync, apply).
"""
import datetime

from django.db import transaction
from django.utils import timezone

from . import brain
from . import vouchers as vc
from .routeros import LOGIN_PAGE_V, TAG, api


def _step(out, state, title, detail="", fix=None):
    out.append({"state": state, "title": title, "detail": detail, "fix": fix})


def _dry_run(mt, code):
    """What the box answers when the router asks about this code — without starting anything."""
    try:
        with transaction.atomic():
            d = brain.authorize(mt, code, "", "", lambda c: True)
            transaction.set_rollback(True)
            return True, d
    except brain.Refuse as e:
        return False, str(e)


def check(mt, code):
    from apps.core.models import ApplianceSettings

    from ..models import RadiusEvent
    out = []
    code = (code or "").strip()
    o = vc.options(mt)
    if o["validate"] != "router_only":
        radius_service(out)
    mode = dict((m[0], m[1]) for m in vc.MODES)[o["validate"]]
    v = brain._find_voucher(code)

    # 1. the box
    if v:
        left = v.seconds_left()
        _step(out, "ok", f"{v.code} is on the box",
              f"{v.plan.name} · {v.get_status_display()}"
              + (f" · {left // 3600} h {left % 3600 // 60} min left" if left is not None else ""))
        ok, d = _dry_run(mt, v.code)
        if ok:
            _step(out, "ok", "The box would let it in", f"{d['label']} — speed {d['down']}k down / {d['up']}k up")
        else:
            _step(out, "fail", "The box would refuse it", d)
    else:
        _step(out, "fail", "No such code on the box",
              "Check the spelling — codes are not case-sensitive, spaces and dashes are ignored.")
    _step(out, "info", f"Who checks codes on {mt.name}: {mode}",
          "Backup codes wait on the router for when the box is unreachable." if vc.backup_wanted(mt) else "")

    # 2. the router
    try:
        with api(mt, timeout=12) as c:
            users = [u for u in c.get_resource("/ip/hotspot/user").get() if (u.get("name") or "") == (v.code if v else code)]
            local = users[0] if users else None
            ours = local is not None and (local.get("comment") or "").startswith(vc.MARK)
            if vc.copies_wanted(mt):
                if not v:
                    pass
                elif local is None:
                    _step(out, "fail", "The router has no copy of this code",
                          "Its plan may not be ticked for this router, it may be beyond the copy limit, or the last "
                          "sync failed.", "sync")
                elif local.get("disabled") in ("true", "yes"):
                    _step(out, "fail", "The router's copy is switched off", "", "sync")
                else:
                    _step(out, "ok", "The router has its copy",
                          f"profile {local.get('profile')} · limit {local.get('limit-uptime') or 'none'}")
                    profs = {p.get("name") for p in c.get_resource("/ip/hotspot/user/profile").get()}
                    if local.get("profile") not in profs:
                        _step(out, "fail", f"Its user profile {local.get('profile')} is missing on the router", "", "sync")
            elif local is not None:
                if ours:
                    _step(out, "fail", "A copy of this code sits on the router",
                          "The router checks its own users first and never asks the box about this name — "
                          "send again to take it off.", "sync")
                else:
                    _step(out, "fail", "The router has its own user with this name",
                          "The router checks its own users first, so the box is never asked. Rename or remove "
                          "that user in Winbox (IP → Hotspot → Users).")
            if o["validate"] != "router_only":
                _radius(out, c, mt)
            # login page
            style = vc.password_style(mt)
            setup = mt.setup or {}
            if mt.login_page and setup.get("login_page_v", 1) < LOGIN_PAGE_V:
                _step(out, "warn", "The router shows an older EasyHotSpot login page",
                      "Install it again so codes are sent the same way everywhere.", "login_page")
            elif mt.login_page:
                _step(out, "ok", "The router shows EasyHotSpot's login page")
            else:
                _step(out, "info", "The router shows its own MikroTik login page",
                      "Customers type the code as the user name and leave the password empty"
                      + (" — copies on the router are set up that way." if style == "blank" else "."))
            # what the router itself said lately
            lines = []
            try:
                for r in c.get_resource("/log").get()[-300:]:
                    t, msg = r.get("topics") or "", r.get("message") or ""
                    if ("radius" in t or "hotspot" in t) and (not v or v.code in msg or "radius" in msg.lower()
                                                               or "not responding" in msg):
                        lines.append(f"{r.get('time', '')}  {msg}")
            except Exception:
                pass
            if lines:
                changed = ((mt.setup or {}).get("vouchers_sync") or {}).get("at", "")
                note = ""
                if changed:
                    at = timezone.localtime(datetime.datetime.fromisoformat(changed))
                    note = (f"\n(Voucher setup last changed at {at:%H:%M:%S} — lines before that time were under the "
                            "earlier setup. Try the code again now.)")
                _step(out, "info", "The router's own log", "\n".join(lines[-6:]) + note)
    except Exception as e:
        _step(out, "fail", "The box can't reach the router's API", str(e))

    # 3. what the box heard
    if o["validate"] != "router_only":
        from apps.security.models import BlockedHost
        mine = {mt.host, mt.nas_ip, *((mt.setup or {}).get("addresses") or [])} - {None, ""}
        blocked = list(BlockedHost.objects.filter(active=True, ip__in=list(mine)).values_list("ip", flat=True))
        if blocked:
            _step(out, "fail", f"The box's Shield is blocking the router ({', '.join(blocked)})",
                  "Everything from that address is dropped, RADIUS too. Unblock it under Security → Blocked.")
        dirty = ApplianceSettings.get().config_dirty
        if dirty:
            _step(out, "warn", "The box has changes waiting", "Press Apply at the top so its firewall lets the "
                  "router's RADIUS in from every address it has.", "apply")
        if mt.last_radius:
            age = timezone.now() - mt.last_radius
            _step(out, "ok" if age < datetime.timedelta(minutes=10) else "warn",
                  f"Last RADIUS packet from {mt.name}: {_ago(age)} ago")
        else:
            _step(out, "fail", f"The box has never heard from {mt.name} over RADIUS",
                  "Run Connect on the Overview tab, then Apply.", "connect")
        strangers = (RadiusEvent.objects.filter(router=None, kind="drop", created__gte=timezone.now() -
                                                datetime.timedelta(hours=2)).values_list("ip", flat=True).distinct()[:5])
        if strangers:
            _step(out, "warn", "RADIUS arrived from addresses the box doesn't know",
                  ", ".join(strangers) + " — Connect again so the router sends from its registered address.",
                  "connect")
        last = (RadiusEvent.objects.filter(router=mt, kind="auth", user__iexact=(v.code if v else code))
                .order_by("-created").first())
        if last:
            _step(out, "ok" if last.ok else "fail",
                  f"Last login try with this code, {timezone.localtime(last.created):%d %b %H:%M}",
                  ("accepted — " if last.ok else "refused — ") + last.detail)
        elif v and o["validate"] == "box":
            _step(out, "warn", "The box has not seen a login with this code yet",
                  "If a customer just tried, the router didn't ask the box — see the steps above.")
    return out


def radius_service(out):
    """Is the box's own RADIUS service answering — and running today's code?"""
    from .radius import selftest
    st = selftest()
    if not st["ok"]:
        _step(out, "fail", "The box's RADIUS service isn't answering",
              f"({st['error']}) — so the router gets no answer to any login. Apply installs and starts it; on the "
              "box's terminal: systemctl status ehs-radius", "apply_radius")
    elif st["stale"]:
        _step(out, "warn", "The RADIUS service is still running code from before your last update",
              "Restart it so logins use the new code.", "restart_radius")
    else:
        _step(out, "ok", f"The box's RADIUS service answers ({st['ms']} ms)",
              f"serving {st['routers']} hotspot router(s)" if st.get("routers") is not None else "")
    return st


def box_ips():
    import psutil
    return {a.address for addrs in psutil.net_if_addrs().values() for a in addrs if a.family == 2}


def _radius(out, c, mt):
    from .routeros import box_address
    try:
        box = box_address(mt)                        # the address the box has towards the router *now*
    except OSError:
        box = mt.box_address
    rad = [r for r in c.get_resource("/radius").get() if "hotspot" in (r.get("service") or "")]
    mine = [r for r in rad if (r.get("comment") or "").startswith(TAG)]
    if not mine:
        _step(out, "fail", "The router isn't set to ask the box", "No EasyHotSpot RADIUS entry on the router.",
              "connect")
        return
    r = mine[0]
    asks, src = r.get("address", "?"), r.get("src-address") or "its own choice"
    if r.get("disabled") in ("true", "yes"):
        _step(out, "fail", "The router's RADIUS entry for the box is switched off", "", "connect")
    elif asks not in box_ips():
        _step(out, "fail", f"The router sends RADIUS to {asks} — the box doesn't have that address",
              f"The box is {box} towards this router now (it probably got a new address). Connect again.", "connect")
    else:
        _step(out, "ok", f"The router sends RADIUS to {asks}", f"from {src} · ports {r.get('authentication-port', '1812')}"
              f"/{r.get('accounting-port', '1813')} · timeout {r.get('timeout', '?')}")
    src = r.get("src-address") or "0.0.0.0"
    if src in ("0.0.0.0", "::") and mt.host in ((mt.setup or {}).get("addresses") or []):
        _step(out, "warn", "The router picks its own sending address",
              "With several addresses (PPPoE, VLANs) the box may not recognise it. Connect again to pin it to "
              f"{mt.host}.", "connect")
    others = [x for x in rad if x not in mine and x.get("disabled") not in ("true", "yes")]
    if others:
        _step(out, "warn", f"The router has {len(others)} other RADIUS server(s) for the hotspot",
              "It may ask them first: " + ", ".join(x.get("address", "?") for x in others))
    try:
        mon = list(c.get_resource("/radius").call("monitor", {"numbers": r["id"], "once": ""}) or [])
        m = mon[0] if mon else {}
        n = {k: int(m.get(k) or 0) for k in ("requests", "accepts", "rejects", "timeouts", "bad-replies", "resends")}
        rtt = m.get("last-request-rtt", "")
        nums = (f"{n['requests']} asked · {n['accepts']} accepted · {n['rejects']} refused · {n['timeouts']} timed out"
                + (f" · {n['bad-replies']} bad replies" if n["bad-replies"] else "") + (f" · last reply {rtt}" if rtt else ""))
        if not m:
            _step(out, "info", "The router gave no RADIUS counters", "")
        elif n["requests"] == 0 and not (n["accepts"] or n["rejects"] or n["timeouts"]):
            _step(out, "warn", "The router has not asked the box anything yet (its counters are all 0)",
                  "Either nobody logged in since it was connected, or the hotspot server customers use has a profile "
                  "that doesn't use RADIUS — see below.")
        elif n["bad-replies"] and not n["accepts"]:
            _step(out, "fail", "The router rejects the box's answers (bad replies)",
                  f"The shared secret differs. Connect again to set it. {nums}", "connect")
        elif n["timeouts"] and not (n["accepts"] or n["rejects"]):
            _step(out, "fail", "The router asks, but no answer comes back",
                  f"{nums}. The packets don't reach the box, or its answer doesn't reach the router: Connect again, "
                  "then Apply on the box.", "connect")
        else:
            _step(out, "warn" if n["timeouts"] > (n["accepts"] + n["rejects"]) // 10 else "ok",
                  "RADIUS as the router counts it", nums)
    except Exception as e:
        _step(out, "info", "The router's RADIUS counters couldn't be read", str(e)[:200])
    allp = {p.get("name"): p for p in c.get_resource("/ip/hotspot/profile").get()}
    servers = []
    try:
        servers = [x for x in c.get_resource("/ip/hotspot").get() if x.get("disabled") not in ("true", "yes")]
    except Exception:
        pass
    used = [(x.get("name"), x.get("profile") or "default") for x in servers] or [(None, n) for n in allp]
    if mt.hotspot_profile:
        used = [u for u in used if u[1] == mt.hotspot_profile] or used
    off = [f"{srv or '?'} → {prof}" for srv, prof in used if (allp.get(prof) or {}).get("use-radius") not in ("true", "yes")]
    desc = ", ".join(f"{srv} uses {prof}" if srv else prof for srv, prof in used)
    if off:
        _step(out, "fail", "Hotspot not asking RADIUS: " + ", ".join(off),
              "Customers on that hotspot server are checked only against the router's own users.", "connect")
    elif used:
        _step(out, "ok", "The hotspot asks RADIUS", desc)


def _ago(td):
    s = int(td.total_seconds())
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    if s < 172800:
        return f"{s // 3600} h"
    return f"{s // 86400} days"
