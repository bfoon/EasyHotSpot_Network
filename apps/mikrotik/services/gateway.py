"""Gateway mode: the MikroTik only connects people; the box decides everything else.

    phone ──DHCP──▶ router relay ──▶ box (address)                       services/box_dhcp.py
    phone ──code──▶ router hotspot ──RADIUS──▶ box (yes / no, time, speed) routeros.connect + vouchers "box"
    yes ──▶ the router lets the phone onto the internet; usage goes back to the box every minute
    the login page: the box's (live or a copy) or the router's own, as chosen on the box (Customer portal)

What on() takes off the router, so nothing on it decides about customers any more:
  * its hotspot users the box now has (brought in first, with what each has used) — a local user is checked
    before RADIUS, so the box would never be asked about them. Users the box does not know stay and are listed;
  * the router's DHCP server on the hotspot (the relay to the box takes its place) and the hotspot's address pool;
  * scripts that change customers behind the box's back, switched off (never deleted): Mikhmon's on-login /
    on-logout scripts on the user profiles, and TapTap's / Mikhmon's schedulers;
  * TapTap's old per-address speed caps (the box sends each customer's speed with the login).
Before anything: a backup and an export on the router itself (ehs-before-gateway.backup / .rsc).
off() switches the scripts and schedulers back on and gives DHCP back to the router; codes stay on the box.
"""
import logging
import re

from django.utils import timezone

from . import routeros

log = logging.getLogger("ehs.mikrotik")
FILE = "ehs-before-gateway"
FIGHTS = re.compile(r"taptap|mikhmon|tt-link|ttlink", re.I)


def _yes(v):
    return str(v).lower() in ("true", "yes")


def on(mt, step=None):
    from . import box_dhcp, portal_doctor, takeover
    from . import vouchers as vsvc
    step = step or (lambda name: None)
    note = (lambda t: step.note(t)) if hasattr(step, "note") else (lambda t: None)
    g = dict((mt.setup or {}).get("gateway") or {})
    g.setdefault("schedulers", [])
    g.setdefault("profiles", {})

    step("A backup and an export on the router first")
    # its own login, never the job's shared one: a router with thousands of scripts takes minutes to export, and a
    # call that timed out on the shared login left the steps after it waiting for an answer that never came.
    # The export runs in the background on the router (/execute); the backup is quick.
    try:
        with routeros._open(mt, 20) as c:
            try:
                c.get_resource("/system/backup").call("save", {"name": FILE, "dont-encrypt": "yes"})
            except Exception as e:                          # noqa: BLE001
                note(f"backup: {routeros.router_message(e)}")
            try:
                c.get_resource("/").call("execute", {"script": f"/export file={FILE}"})
                note(f"export {FILE}.rsc is being written on the router (takes a few minutes)")
            except Exception as e:                          # noqa: BLE001
                note(f"export: {routeros.router_message(e)}")
    except Exception as e:                                  # noqa: BLE001
        note(f"not saved: {routeros.router_message(e)}")

    step("Logins ask the box (RADIUS)")
    routeros.connect(mt, step=step)
    mt.refresh_from_db()
    mt.vouchers = {**(mt.vouchers or {}), "validate": "box"}
    type(mt).objects.filter(pk=mt.pk).update(vouchers=mt.vouchers)

    step("The router's codes go to the box")
    res = takeover.bring_in(mt, step=step)
    with routeros.api(mt, timeout=60) as c:
        try:
            vsvc.sync(mt)
        except Exception as e:                              # noqa: BLE001
            note(f"codes handed over: {routeros.router_message(e)}")
        left = [u.get("name") for u in routeros._rows(c, "/ip/hotspot/user")
                if not _yes(u.get("dynamic")) and u.get("name") not in takeover.SKIP_USERS]
        if left:
            note(f"{len(left)} user(s) the box does not have stay on the router: {', '.join(left[:10])}")

        step("Scripts that change customers behind the box: off")
        prof = c.get_resource("/ip/hotspot/user/profile")
        for p in prof.get():
            changes = {}
            for k in ("on-login", "on-logout"):
                if (p.get(k) or "").strip():
                    g["profiles"].setdefault(p.get("name"), {})[k] = p.get(k)
                    changes[k] = ""
            if changes:
                try:
                    prof.set(id=p["id"], **changes)
                except Exception as e:                      # noqa: BLE001
                    note(f"profile {p.get('name')}: {routeros.router_message(e)}")
        sch = c.get_resource("/system/scheduler")
        n = 0
        for s in sch.get():
            text = f"{s.get('name')} {s.get('comment') or ''} {s.get('on-event') or ''}"
            if FIGHTS.search(text) and not _yes(s.get("disabled")) and not (s.get("name") or "").startswith("ehs"):
                try:
                    sch.set(id=s["id"], disabled="yes")
                    if s.get("name") not in g["schedulers"]:
                        g["schedulers"].append(s.get("name"))
                    n += 1
                except Exception as e:                      # noqa: BLE001
                    note(f"scheduler {s.get('name')}: {routeros.router_message(e)}")
        if n:
            note(f"{n} scheduler(s) switched off")
        portal_doctor.stale_queues(c, mt, lambda *a: None, True)

    g.update({"on": True, "at": timezone.now().isoformat(), "imported": res.get("vouchers_new", 0)
              + res.get("vouchers_updated", 0)})
    mt.setup = {**(mt.setup or {}), "gateway": g}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)

    if not ((mt.setup or {}).get("box_dhcp") or {}).get("on"):
        step("Addresses from the box (the router relays DHCP)")
        box_dhcp.enable(mt, step=step)
        mt.refresh_from_db()

    if mt.portal_source in ("box", "copy"):
        step("The login page from the box")
        try:
            from . import portal
            portal.push(mt, reason="gateway mode")
        except Exception as e:                              # noqa: BLE001
            note(f"not sent: {e}")
    step("Check the whole Wi-Fi login")
    out = portal_doctor.check(mt, step=step)
    bad = [x["title"] for x in out if x["state"] == "fail"]
    src = {"box": "the box (live)", "copy": "the box (a copy on the router)", "router": "the router's own page"}
    return (f"{mt.name} is a gateway for the box: addresses and logins come from the box, the login page from "
            f"{src.get(mt.portal_source, mt.portal_source)}." + (f" Still wrong: {'; '.join(bad)}" if bad else "")), \
        {"steps": out}


def off(mt, step=None):
    from . import box_dhcp
    step = step or (lambda name: None)
    g = (mt.setup or {}).get("gateway") or {}
    step("The router's scripts and schedulers back on")
    with routeros.api(mt, timeout=30) as c:
        prof = c.get_resource("/ip/hotspot/user/profile")
        for p in prof.get():
            old = (g.get("profiles") or {}).get(p.get("name"))
            if old:
                prof.set(id=p["id"], **old)
        sch = c.get_resource("/system/scheduler")
        for s in sch.get():
            if s.get("name") in (g.get("schedulers") or []):
                sch.set(id=s["id"], disabled="no")
    if ((mt.setup or {}).get("box_dhcp") or {}).get("on"):
        box_dhcp.disable(mt, step=step)
        mt.refresh_from_db()
    setup = dict(mt.setup or {})
    setup.pop("gateway", None)
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    return ("The router hands out addresses and runs its own scripts again. Logins still ask the box; codes stay on "
            "the box (Undo on this page stops RADIUS too)."), {}
