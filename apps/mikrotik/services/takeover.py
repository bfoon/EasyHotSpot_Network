"""A MikroTik that already sells vouchers hands them to the box: its plans, its codes (with what they have used),
and what it sees around it.

bring_in(mt)   reads the router's hotspot user profiles and users in one trip and makes them the box's:
               profile → plan (speed, devices; price and validity from Mikhmon's on-login line when it has one),
               user → voucher (code, password, limits, the time and data already used, a locked MAC, the expiry
               Mikhmon wrote in its comment). A code the box already has from elsewhere is left alone and listed.
               Then the router's own copy is handed over: its comment becomes "EHS:<id>", the mark of a copy the box
               keeps (services/vouchers.py) — with "the box decides" the next sync takes it off the router (a user on
               the router is checked there and RADIUS is never asked); with "the router decides" it stays as the
               box's copy. The router's users and profiles as they were are kept in a file first.
topology(mt)   the router and its neighbours (IP › Neighbors: APs, switches, other routers it sees on each port)
               on the box's map (Devices › Topology), under this box, each on the router port it was seen on.

Both run again safely: a code brought in before is updated from the router (usage only grows), never doubled.
"""
import json
import logging
import re
import time
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

from . import routeros
from .routeros import RouterError

log = logging.getLogger("ehs.mikrotik")
MENUS = ("/ip/hotspot/user/profile", "/ip/hotspot/user")
SKIP_USERS = {"default-trial"}
# Mikhmon writes ":put (\",rem,1000,30d,1500,,Disable,\")" into a profile's on-login: mode, price, validity, selling
# price, (empty), lock to MAC
MIKHMON = re.compile(r'",(rem|ntf|remc|ntfc|0)?,([\d.]*),([0-9wdhms:]*),([\d.]*),[^,"]*,(\w*),"', re.I)
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"), 1)}


def mikhmon(on_login):
    """{"price", "validity" (seconds), "lock"} from a Mikhmon profile, or {}."""
    m = MIKHMON.search(on_login or "")
    if not m:
        return {}
    from apps.taptap.ros.values import parse_duration
    price = float(m.group(4) or 0) or float(m.group(2) or 0)
    return {"price": price, "validity": parse_duration(m.group(3)) if m.group(3) else None,
            "lock": (m.group(5) or "").lower() == "enable", "mode": (m.group(1) or "").lower()}


def router_date(text):
    """A date in a comment: "dec/17/2026 08:00:00" (RouterOS 6, Mikhmon) or "2026-12-17 08:00:00" → aware
    datetime, else None."""
    t = (text or "").strip().lower()
    m = re.match(r"([a-z]{3})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", t)
    try:
        if m and m.group(1) in MONTHS:
            d = datetime(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)), int(m.group(4) or 0),
                         int(m.group(5) or 0), int(m.group(6) or 0))
            return timezone.make_aware(d)
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", t)
        if m:
            d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0),
                         int(m.group(5) or 0), int(m.group(6) or 0))
            return timezone.make_aware(d)
    except ValueError:
        return None
    return None


def _plan_for(row, users_of, mt):
    """The box's plan for a router profile: the one of that name, or a new one made from it."""
    from apps.hotspot.models import Plan
    from apps.taptap.ros.values import parse_duration, parse_rate
    name = (row.get("name") or "default")[:60]
    plan = Plan.objects.filter(name=name).first()
    if plan:
        return plan, False
    mk = mikhmon(row.get("on-login"))
    up, down = parse_rate(row.get("rate-limit") or "")
    shared = row.get("shared-users") or "1"
    # the time its codes get most often (a plain RouterOS profile has none: each code carries its own)
    limits = [parse_duration(u.get("limit-uptime")) or 0 for u in users_of]
    common = max(set(limits), key=limits.count) if limits else 0
    validity = mk.get("validity") or 0
    if validity and not common:
        kind, minutes = "validity", validity // 60
    else:
        kind, minutes = "uptime", common // 60
    plan = Plan(name=name, price=mk.get("price") or 0, plan_type=kind, minutes=minutes,
                validity_days=max(1, -(-validity // 86400)) if validity else 0, data_mb=0,
                down_kbps=down, up_kbps=up, max_devices=1000 if shared in ("unlimited", "") else max(1, int(shared)),
                sell_online=False, position=80,
                ros_extra={"from_router": str(mt.pk), "on-login": row.get("on-login", "")[:2000],
                           "session-timeout": row.get("session-timeout", ""), "mikhmon": mk})
    plan.save()
    return plan, True


def _voucher_from(row, plan, mt, mk):
    """(voucher, "new" | "updated" | "conflict" | "skipped")."""
    from apps.hotspot.models import Voucher
    from apps.taptap.ros.values import parse_duration
    code = (row.get("name") or "").strip()
    if not code or len(code) > 32 or code in SKIP_USERS:
        return None, "skipped"
    v = Voucher.objects.filter(code=code).first()
    if v and (v.ros_extra or {}).get("from_router") != str(mt.pk):
        return v, "conflict"
    new = v is None
    if new:
        v = Voucher(code=code, plan=plan, price=plan.price, sold=False)
    pw = row.get("password") or ""
    v.password = "" if pw in ("", code) else pw[:64]
    v.plan = plan
    lu = parse_duration(row.get("limit-uptime"))
    v.limit_uptime = lu or None
    lb = int(row.get("limit-bytes-total") or 0)
    v.limit_bytes = lb or None
    mac = (row.get("mac-address") or "").lower()
    v.locked_mac = "" if mac in ("", "00:00:00:00:00:00") else mac
    used_t = parse_duration(row.get("uptime")) or 0
    used_b = int(row.get("bytes-in") or 0) + int(row.get("bytes-out") or 0)
    v.used_seconds = max(v.used_seconds or 0, used_t)
    v.used_bytes = max(v.used_bytes or 0, used_b)
    comment = row.get("comment") or ""
    when = router_date(comment)
    now = timezone.now()
    if when:                                              # Mikhmon: the expiry it set at the first login
        v.expires_at = when
        if mk.get("validity"):
            v.first_used_at = v.first_used_at or (when - timedelta(seconds=mk["validity"]))
    if (used_t or used_b) and not v.first_used_at:
        v.first_used_at = now
    if used_t or used_b or when:
        v.sold, v.sold_at = True, v.sold_at or v.first_used_at or now
    if not when and comment and not v.note:
        v.note = comment[:200]
    v.ros_extra = {**(v.ros_extra or {}), "from_router": str(mt.pk), "server": row.get("server", "all"),
                   "router_comment": comment[:200]}
    # the status the router's numbers mean
    if str(row.get("disabled", "false")) in ("true", "yes"):
        v.status = "disabled"
    elif v.expires_at and v.expires_at <= now:
        v.status, v.ended_at, v.ended_reason = "expired", v.ended_at or now, "expired on the router"
    elif (lu and used_t >= lu) or (lb and used_b >= lb):
        v.status, v.ended_at, v.ended_reason = "exhausted", v.ended_at or now, "used up on the router"
    elif v.first_used_at and v.status in ("unused", ""):
        v.status = "active"
    v.save()
    return v, "new" if new else "updated"


FIELDS = {"/ip/hotspot/user": ".id,name,password,profile,server,limit-uptime,limit-bytes-total,uptime,bytes-in,"
                              "bytes-out,comment,disabled,mac-address,dynamic,email",
          "/ip/hotspot/user/profile": ".id,name,rate-limit,shared-users,on-login,session-timeout"}


def read_all(mt, step=None):
    """The router's profiles and users — the big read. Over the API only the fields the box uses, waiting up to
    three minutes; if the API still gives up, the same over SSH in one command; and if both do, say so plainly."""
    first = None
    try:
        with routeros.api(mt, timeout=60) as c, routeros.patient(c, 180):
            return routeros.read_menus(c, MENUS, FIELDS)
    except Exception as e:                                # noqa: BLE001
        first = e
        log.warning("reading users from %s: %s", mt.name, e)
    if routeros.transport_of(mt) != "api":
        if hasattr(step, "note"):
            step.note("the API gave up on the long list — reading it over SSH")
        try:
            c = routeros._ssh_conn(mt, 180)
            try:
                return c.rows_many(MENUS, timeout=600)
            finally:
                c.close()
        except Exception as e:                            # noqa: BLE001
            log.warning("reading users over SSH from %s: %s", mt.name, e)
    raise RouterError(f"{mt.host} did not finish listing its hotspot users and profiles "
                      f"({routeros.router_message(first)}). A router with very many users can take minutes: "
                      "press Bring in again; if it keeps failing, remove used-up users on the router first.")


def hand_over(mt, marks, step=None):
    """Mark the router's users as the box's copies: [(router id, name, "EHS:<voucher>")]. By the router's own id —
    no search through thousands of users per line (that made each line slow and the whole hand-over time out).
    Over the API one short call each; over SSH a few hundred lines per command. → how many were marked."""
    from .rossh import q
    done = 0
    with routeros.api(mt, timeout=60) as c, routeros.patient(c, 120):
        if getattr(c, "transport", "") == "ssh":
            lines = [f"/ip hotspot user set {rid} comment={q(mark)}" if rid and str(rid).startswith("*") else
                     f"/ip hotspot user set [find where name={q(name)}] comment={q(mark)}" for rid, name, mark in marks]
            for i in range(0, len(lines), 200):
                routeros.batch(c, lines[i:i + 200], chunk=200)
                done = min(len(lines), i + 200)
                if hasattr(step, "note"):
                    step.note(f"{done} of {len(lines)}")
            return done
        users = c.get_resource("/ip/hotspot/user")
        for rid, name, mark in marks:
            if not rid:
                rid = next((r.get("id") for r in users.get(name=name)), None)
            if rid:
                users.set(id=rid, comment=mark)
                done += 1
                if done % 250 == 0 and hasattr(step, "note"):
                    step.note(f"{done} of {len(marks)}")
    return done


def keep_copy(mt, menus):
    """The router's users and profiles as they were, in a file on the box (before anything changes on it)."""
    d = settings.DATA_DIR / "mikrotik-imports"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{mt.pk.hex[:8]}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps({"router": mt.name, "host": mt.host, "at": timezone.now().isoformat(),
                                "menus": menus}, indent=1, default=str))
    return str(path)


def bring_in(mt, step=None, handover=True):
    """→ summary {"plans", "plans_new", "vouchers_new", "vouchers_updated", "conflicts", "skipped", "handed", "file"}"""
    from apps.hotspot.services import guard

    from . import vouchers as vsvc
    step = step or (lambda name: None)
    step("Read the router's plans and vouchers")
    menus = read_all(mt, step)
    profiles, users = menus["/ip/hotspot/user/profile"], menus["/ip/hotspot/user"]
    from apps.hotspot.services import member_sync
    mine = [u for u in users if not (u.get("comment") or "").startswith(vsvc.MARK)
            and str(u.get("dynamic", "false")) != "true" and u.get("name") not in SKIP_USERS]
    # TapTap's members (and its standby copies of them) come in as members, never as codes: their copies on the
    # router stay as they are — TapTap looks after them (apps/hotspot/services/member_sync.py)
    members = [u for u in mine if member_sync._row_member(u)]
    mine = [u for u in mine if not member_sync._row_member(u)]
    ids = {u.get("name"): u.get("id") or u.get(".id") for u in mine}
    res = {"plans": 0, "plans_new": 0, "vouchers_new": 0, "vouchers_updated": 0, "conflicts": [], "skipped": 0,
           "handed": 0, "file": keep_copy(mt, menus) if mine or profiles else ""}

    step(f"Plans ({len(profiles)} profile(s) on the router)")
    by_profile = {}
    for u in mine:
        by_profile.setdefault(u.get("profile") or "default", []).append(u)
    plans, mks = {}, {}
    for p in profiles:
        name = p.get("name") or "default"
        if name == "default" and name not in by_profile:
            continue
        if vsvc.OUR_PROFILE.match(name):                  # the box's own copies' profiles
            continue
        plans[name], made = _plan_for(p, by_profile.get(name, []), mt)
        mks[name] = mikhmon(p.get("on-login"))
        res["plans"] += 1
        res["plans_new"] += int(made)

    step(f"Vouchers ({len(mine)} on the router)")
    handed = []
    with guard.acting(f"router {mt.name}"):
        for i, u in enumerate(mine):
            prof = u.get("profile") or "default"
            if prof not in plans:
                plans[prof], made = _plan_for({"name": prof}, by_profile.get(prof, []), mt)
                mks[prof] = {}
                res["plans_new"] += int(made)
            v, how = _voucher_from(u, plans[prof], mt, mks.get(prof, {}))
            if how == "conflict":
                res["conflicts"].append(u.get("name"))
            elif how == "skipped":
                res["skipped"] += 1
            else:
                res[f"vouchers_{how}"] += 1
                handed.append((u.get("name"), v))
            if i and i % 200 == 0 and hasattr(step, "note"):
                step.note(f"{i} of {len(mine)}")
    res["conflicts"] = res["conflicts"][:50]

    if handover and handed:
        step(f"Hand {len(handed)} voucher(s) over to the box")
        res["handed"] = hand_over(mt, [(ids.get(name), name, vsvc.MARK + v.pk.hex) for name, v in handed], step)
        step("Router follows the box (codes the box decides leave the router)")
        sync = vsvc.sync(mt)
        res["sync"] = {k: sync.get(k) for k in ("added", "updated", "removed", "copies", "mode")}

    step(f"Members and IP bindings ({len(members)} member(s) on the router)")
    try:
        got = member_sync.pull(mt, force=True) or {}
        res.update({k: got.get(k, 0) for k in ("members", "members_new", "converted", "learnt", "two_passwords",
                                               "bindings", "bindings_new", "bindings_members")})
    except Exception as e:                                # noqa: BLE001 — the vouchers came in all the same
        res["members_error"] = str(e)[:200]
    setup = dict(mt.setup or {})
    setup["imported"] = {**{k: v for k, v in res.items() if k != "sync"}, "at": timezone.now().isoformat()}
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    return res


# ───────────────────────────────────────────── the map
AP_BOARDS = ("cap", "wap", "sxt", "lhg", "ldf", "disc", "mant", "groove", "qrt", "netmetal", "audience", "netbox",
             "omnitik", "basebox", "cube", "wireless wire")
SWITCH_BOARDS = ("crs", "css", "netpower", "fiberbox", "rb260")


def _kind(row):
    board = (row.get("board") or "").lower()
    plat = (row.get("platform") or "").lower()
    if any(board.startswith(b) for b in SWITCH_BOARDS):
        return "switch"
    if any(board.startswith(b) for b in AP_BOARDS):
        return "ap"
    if "mikrotik" in plat or board:
        return "router"
    return "ap" if any(w in plat for w in ("ubiquiti", "airos", "unifi", "cambium", "tp-link")) else "other"


def topology(mt, step=None):
    """The router and what it sees on its ports, on the box's map. → number of devices placed."""
    from apps.devices.models import Device
    from apps.devices.services.discovery import _upsert, gateway_device

    from .adopt import box_networks
    step = step or (lambda name: None)
    step("Topology: the router and what it sees")
    snap = routeros.snapshot(mt, ("/ip/neighbor", "/ip/hotspot/active", "/system/resource", "/system/identity"), max_age=0)
    menus = snap["menus"]
    fp = (mt.setup or {}).get("fp") or {}
    macs = fp.get("macs") or []
    res = (menus["/system/resource"] or [{}])[0]
    gw = gateway_device()
    router, _ = _upsert(ip=mt.host, mac=macs[0] if macs else None, name=mt.name, kind="router")
    router.name = mt.name[:80]
    router.kind, router.vendor = "router", "MikroTik"
    router.model = (res.get("board-name") or mt.board or "")[:80]
    router.firmware = f"RouterOS {res.get('version') or mt.version or ''}".strip()[:80]
    if router.pk != gw.pk and not router.parent_id:
        router.parent = gw
    router.web_url = router.web_url or f"/mikrotik/{mt.pk}/"
    router.clients_now = len(menus["/ip/hotspot/active"])
    router.status = "up"
    router.save()
    mine = {m.lower() for m in macs}
    box_ips = set()
    try:
        box_ips = {str(itf.ip) for _, itf in box_networks()}
    except Exception:                                    # noqa: BLE001
        pass
    if mt.box_address:
        box_ips.add(mt.box_address)
    n = 1
    for nb in menus["/ip/neighbor"]:
        mac = (nb.get("mac-address") or "").lower()
        ip = (nb.get("address4") or nb.get("address") or "").split("/")[0] or None
        if (mac and mac in mine) or (ip and (ip in box_ips or ip == mt.host)):
            continue                                      # the router itself, or this box
        if not mac and not ip:
            continue
        if ip and ":" in ip:
            ip = None
        name = (nb.get("identity") or nb.get("board") or "").strip()[:80] or None
        dev, _ = _upsert(ip=ip, mac=mac or None, name=name, kind=_kind(nb))
        if dev.kind == "gateway":
            continue
        port = (nb.get("interface") or "").split(",")[0]
        dev.parent = router
        dev.uplink_port = port[:40]
        dev.uplink_kind = "wireless" if port.startswith(("wlan", "wifi", "cap")) else "ethernet"
        if nb.get("version") and not dev.firmware:
            dev.firmware = nb["version"][:80]
        if nb.get("board") and not dev.model:
            dev.model = nb["board"][:80]
        if "mikrotik" in (nb.get("platform") or "").lower() and not dev.vendor:
            dev.vendor = "MikroTik"
        dev.save()
        n += 1
    setup = dict(mt.setup or {})
    setup["topology"] = {"at": timezone.now().isoformat(), "devices": n, "router_device": str(router.pk)}
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    if hasattr(step, "note"):
        step.note(f"{n} device(s) on the map")
    return n


def follow_box_page(mt):
    """The box shows a page that came from TapTap (Portal Studio) or a design: a router that still shows its own page
    gets the same one — a copy in its hotspot folder, kept up to date by itself (it works even when the box is
    away; logins still go to the box). A router where the owner chose a page on its page is left as it is.
    → True when the router was switched to the box's page."""
    from apps.hotspot import designs
    if mt.portal_source != "router" or (mt.setup or {}).get("portal_chosen"):
        return False
    shows, d = designs.what_customers_see()
    if d is None or not d.has("login.html"):
        return False
    mt.portal_source, mt.portal_pick, mt.portal_auto = "copy", "box", True
    type(mt).objects.filter(pk=mt.pk).update(portal_source="copy", portal_pick="box", portal_auto=True)
    return True


def connect_all(mt, step, by="", firewall=None):
    """Connect's whole job (services/jobs.py): RADIUS on the router, the router's plans and vouchers in, the map."""
    n = routeros.connect(mt, step=step)
    if firewall:
        step("Firewall lets the router's RADIUS in")
        firewall()
    res = {"profiles": n}
    adopted = follow_box_page(mt)
    if mt.portal_source in ("box", "copy"):
        step("The customer portal on the router" + (" (your TapTap page)" if adopted else ""))
        try:
            from . import portal
            portal.push(mt, reason="Connect")
        except Exception as e:                            # noqa: BLE001 — shown, never fails a Connect
            log.warning("portal on %s: %s", mt.name, e)
            if hasattr(step, "note"):
                step.note(f"not updated: {e}")
    try:
        res["import"] = bring_in(mt, step=step)
    except RouterError:
        raise
    try:
        res["topology"] = topology(mt, step=step)
    except Exception as e:                                # noqa: BLE001 — the map never fails a Connect
        log.warning("topology from %s: %s", mt.name, e)
        if hasattr(step, "note"):
            step.note(f"skipped: {e}")
    try:                                                  # the router's half of the captive portal, put right
        from . import portal_doctor
        res["wifi"] = portal_doctor.check(mt, step=step)
    except Exception as e:                                # noqa: BLE001
        log.warning("wi-fi login check on %s: %s", mt.name, e)
    imp = res["import"]
    msg = (f"Connected: {n} hotspot profile(s) ask this box. Brought in {imp['plans']} plan(s) "
           f"({imp['plans_new']} new) and {imp['vouchers_new'] + imp['vouchers_updated']} voucher(s)")
    if imp["conflicts"]:
        msg += f", {len(imp['conflicts'])} code(s) the box already had from elsewhere left alone"
    if imp["handed"]:
        msg += f"; {imp['handed']} now decided by the box"
    msg += "."
    return msg, res
