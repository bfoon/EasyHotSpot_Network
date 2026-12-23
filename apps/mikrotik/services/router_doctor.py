"""Router Doctor — the box's engine that tests a MikroTik for the troubles that stop customers, and puts right what it
safely can. Written from a real day of troubleshooting (TapTap K, 18 Dec 2026: docs/router-doctor.md): every check
here is a fault that happened, with the test that finds it and the fix that cured it.

    examine(mt, symptoms=None, policy="safe") → {"at", "router", "verdict", "findings": [...], "fixed": n, ...}

Symptoms (what a person says) choose the checks:
    captive   "no login page" · "the page flashes and goes" · "phones say connected, no internet"
    address   "no address" · "a wrong address (192.168.x.x on the hotspot)"
    internet  "no internet" · "slow sometimes" · "one line is down"
    login     "vouchers refused"
    wifi      "the router's Wi-Fi isn't on the hotspot"
None = all of them.

policy: "none" only looks · "safe" also makes the fixes that cannot hurt (the self-healing sweep, every 10 minutes,
on routers whose self-healing may act) · "all" also the ones that change how the router works (a person pressed
Fix). A router in watch-only mode is never changed.

Lifeboats — when the box itself is the trouble, the router carries on without it, and goes back by itself:
    RADIUS lifeboat   the box's RADIUS does not answer for two sweeps in a row → the router checks its own vouchers
                      (use-radius=no on the profiles that asked the box); RADIUS answers again → back to the box.
    DHCP lifeboat     the router relays DHCP to the box and the box's DHCP/DNS is down → the router hands out the
                      addresses again (box_dhcp.disable); switching back stays the owner's choice.

Every change is written to the router's record (setup["doctor"]["log"]) and to System › Self-healing's timeline.
"""
import contextlib
import ipaddress
import logging
import re
import subprocess
import time

from . import routeros

log = logging.getLogger("ehs.mikrotik.doctor")

SYMPTOMS = {
    "captive": "No login page, or it flashes and goes; phones say ‘connected, no internet’",
    "address": "No address, or a wrong address on the hotspot",
    "internet": "No internet, slow sometimes, a line down",
    "login": "Vouchers refused",
    "wifi": "The router's Wi-Fi is not part of the hotspot",
    "blocked": "Some customers or websites are blocked; the box can't reach TapTap",
    "dropped": "Customers are thrown off and must open the login page to get back on",
}
# the page's map of the router: one place per symptom (short name, Bootstrap icon)
AREAS = {
    "captive": ("Login page", "bi-window-desktop"),
    "address": ("Addresses", "bi-geo-alt"),
    "internet": ("Internet", "bi-globe2"),
    "login": ("Vouchers", "bi-ticket-perforated"),
    "wifi": ("Wi-Fi", "bi-wifi"),
    "blocked": ("Blocking", "bi-shield-slash"),
    "dropped": ("Staying on", "bi-arrow-repeat"),
}
TAG = "EHS doctor"
SHIELD = f"{TAG}: customers before login stay with the hotspot"
MASQ = f"{TAG}: internet for the customers"
MSS = f"{TAG}: MSS clamp"
PUBLIC_DNS = "1.1.1.1,8.8.8.8,9.9.9.9"
LOG_KEEP = 100
MENUS = ("/ip/hotspot", "/ip/hotspot/profile", "/ip/service", "/ip/dns", "/ip/dns/static", "/ip/dhcp-server",
         "/ip/dhcp-relay", "/ip/firewall/mangle", "/ip/firewall/nat", "/ip/firewall/filter", "/ip/route",
         "/ip/address", "/interface", "/interface/list/member", "/interface/bridge/port", "/ip/dhcp-client")
OPTIONAL = ("/system/scheduler", "/interface/wifi", "/interface/wifi/datapath", "/interface/wifi/configuration", "/interface/wireless",
            "/ip/firewall/connection/tracking", "/interface/pppoe-client", "/radius")


def _on(r):
    return str(r.get("disabled", "false")).lower() not in ("true", "yes")


def _yes(v):
    return str(v or "").lower() in ("true", "yes")


class Ctx:
    """One examination: what the router said (read once), live tests (each run at most once), findings."""

    def __init__(self, mt, c, policy, box_state=None):
        self.mt, self.c, self.policy = mt, c, policy
        self.findings, self.fixed = [], 0
        self.m = routeros.read_menus(c, MENUS)
        for p in OPTIONAL:
            try:
                self.m.update(routeros.read_menus(c, (p,)))
            except Exception:                             # noqa: BLE001 — a router without that package
                self.m[p] = []
        self._probes = {}
        self.box = box_state if box_state is not None else box_health()
        self.servers = [s for s in self.m["/ip/hotspot"] if _on(s)]
        self.hs_ifaces = {s.get("interface") for s in self.servers if s.get("interface")}
        self.hs_nets, self.hs_gw = [], ""
        for a in self.m["/ip/address"]:
            if a.get("interface") in self.hs_ifaces and _on(a) and a.get("address"):
                with contextlib.suppress(ValueError):
                    self.hs_nets.append(ipaddress.ip_interface(a["address"]).network)
                    self.hs_gw = self.hs_gw or a["address"].split("/")[0]

    # ---- live tests on the router, at most once each
    def probe(self, key, fn):
        if key not in self._probes:
            try:
                self._probes[key] = fn()
            except Exception as e:                        # noqa: BLE001
                self._probes[key] = None
                log.info("probe %s on %s: %s", key, self.mt.name, e)
        return self._probes[key]

    def found(self, key, area, level, title, detail="", fix=None, safe=True, howto=""):
        """level: ok · info · warn · fail. fix: a function doing the repair (→ what it did), made when the policy
        allows it: safe fixes under "safe", every fix under "all", none in watch-only mode."""
        f = {"key": key, "area": area, "level": level, "title": title, "detail": detail, "howto": howto,
             "fixable": bool(fix), "safe": bool(safe), "fixed": False}
        allowed = fix and level in ("warn", "fail") and self.mt.mode != "monitor" and (
            self.policy == "all" or (self.policy == "safe" and safe))
        if allowed:
            try:
                did = fix()
                f.update(fixed=True, level="fixed", done=did or "fixed")
                self.fixed += 1
                remember(self.mt, key, title, did or "")
            except Exception as e:                        # noqa: BLE001
                f["error"] = routeros.router_message(e)
        self.findings.append(f)
        return f

    @property
    def default_routes(self):
        return [r for r in self.m["/ip/route"] if r.get("dst-address") == "0.0.0.0/0" and _on(r)]


# ------------------------------------------------------------------ what the box knows about itself
def box_health():
    out = {"dhcp": None, "radius": None}
    with contextlib.suppress(Exception):
        r = subprocess.run(["systemctl", "is-active", "dnsmasq"], capture_output=True, text=True, timeout=5)
        out["dhcp"] = r.stdout.strip() == "active"
    with contextlib.suppress(Exception):
        from .radius import selftest
        out["radius"] = bool(selftest().get("ok"))
    return out


def remember(mt, key, title, did):
    d = dict((mt.setup or {}).get("doctor") or {})
    d["log"] = (list(d.get("log") or []) + [{"at": time.time(), "key": key, "title": title, "did": did}])[-LOG_KEEP:]
    _save(mt, d)


def _save(mt, d):
    mt.setup = {**(mt.setup or {}), "doctor": d}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)


def _state(mt):
    return dict((mt.setup or {}).get("doctor") or {})


# ================================================================== captive page
def check_captive(x):
    c = x.c
    if not x.m["/ip/hotspot"]:
        x.found("hotspot", "captive", "fail", "No hotspot server on the router",
                "Without one nothing asks phones to log in.", howto="IP › Hotspot › Hotspot Setup on the customers' bridge")
        return
    if not x.servers:
        srv = x.m["/ip/hotspot"]

        def enable():
            for s in srv:
                c.get_resource("/ip/hotspot").set(id=s["id"], disabled="no")
            return "hotspot server switched on"
        x.found("hotspot", "captive", "fail", "The hotspot server is switched off",
                ", ".join(s.get("name", "?") for s in srv), fix=enable, safe=False)
        return
    x.found("hotspot", "captive", "ok", "Hotspot server on",
            ", ".join(f"{s.get('name')} on {s.get('interface')}" for s in x.servers))

    # 1. the login page is served by the router's www service: limited to other networks → ERR_CONNECTION_ABORTED
    www = next((s for s in x.m["/ip/service"] if s.get("name") == "www"), None)
    if www is not None:
        field = "available-from" if "available-from" in www else "address"
        allowed = [a.strip() for a in str(www.get(field) or "").split(",") if a.strip()]
        nets = []
        for a in allowed:
            with contextlib.suppress(ValueError):
                nets.append(ipaddress.ip_network(a, strict=False))
        missing = [n for n in x.hs_nets if nets and not any(n.subnet_of(a) for a in nets if a.version == n.version)]
        if not _on(www):
            def www_on():
                c.get_resource("/ip/service").set(id=www["id"], disabled="no")
                return "www service switched on"
            x.found("www", "captive", "fail", "The router's web service is off — the login page can't be shown",
                    "The hotspot's login page is served by the www service.", fix=www_on)
        elif missing:
            def www_open():
                c.get_resource("/ip/service").set(id=www["id"], **{field: ",".join(allowed + [str(n) for n in missing])})
                return f"www also allowed from {', '.join(map(str, missing))}"
            x.found("www", "captive", "fail", "The login page is refused to customers (ERR_CONNECTION_ABORTED)",
                    f"The www service is allowed only from {', '.join(allowed)}; the customers are on "
                    f"{', '.join(map(str, missing))}.", fix=www_open)
        else:
            x.found("www", "captive", "ok", "The login page is served to the customers' network")

    # 2. routing marks on customers who have not logged in: their first requests go to the internet line instead of
    #    the hotspot — the page flashes and goes, phones drop the Wi-Fi
    risky = []
    for r in x.m["/ip/firewall/mangle"]:
        if r.get("chain") != "prerouting" or not _on(r) or "auth" in str(r.get("hotspot") or ""):
            continue
        marks = r.get("action") == "mark-routing" or (r.get("action") == "mark-connection" and r.get("per-connection-classifier"))
        if not marks or r.get("dst-address-type") == "local":
            continue
        iface, ilist = r.get("in-interface") or "", r.get("in-interface-list") or ""
        if (iface in x.hs_ifaces) or (not iface and not ilist) or (iface.startswith("!") and iface[1:] not in x.hs_ifaces) \
                or ilist.startswith("!"):
            risky.append(r)
    if risky and x.hs_ifaces:
        shield = [r for r in x.m["/ip/firewall/mangle"] if (r.get("comment") or "") == SHIELD]

        def put_shield():
            mg = c.get_resource("/ip/firewall/mangle")
            first = next((r for r in x.m["/ip/firewall/mangle"] if r.get("chain") == "prerouting"
                          and not _yes(r.get("dynamic"))), None)
            for i in sorted(x.hs_ifaces):
                args = {"chain": "prerouting", "in-interface": i, "hotspot": "!auth", "action": "accept",
                        "comment": SHIELD}
                if first:
                    args["place-before"] = first["id"]
                mg.add(**args)
            return "one rule at the top of mangle: customers who haven't logged in are left to the hotspot"
        if shield:
            x.found("mangle", "captive", "ok", "Customers before login are kept out of the line sharing")
        else:
            x.found("mangle", "captive", "fail",
                    "Line-sharing rules catch customers before they log in — the login page flashes and disappears",
                    f"{len(risky)} mangle rule(s) mark their traffic for an internet line "
                    f"({', '.join((r.get('comment') or r.get('action') or '?')[:40] for r in risky[:3])}).",
                    fix=put_shield)
    else:
        x.found("mangle", "captive", "ok", "No line-sharing rule catches customers before login")

    # 3. the login name answered by the hotspot itself: a static DNS entry for it pointing elsewhere loops
    prof = {p.get("name"): p for p in x.m["/ip/hotspot/profile"]}
    names = {(prof.get(s.get("profile")) or {}).get("dns-name") for s in x.servers} - {None, ""}
    bad = [d for d in x.m["/ip/dns/static"] if d.get("name") in names and _on(d)
           and d.get("address") and d.get("address") != x.hs_gw]
    if bad:
        def drop():
            for d in bad:
                c.get_resource("/ip/dns/static").remove(id=d["id"])
            return f"removed {', '.join(d['name'] + ' → ' + d['address'] for d in bad)}"
        x.found("loginname", "captive", "fail", f"{bad[0]['name']} points away from the router's own login page",
                f"A static DNS entry sends it to {bad[0]['address']}; the hotspot answers that name itself.", fix=drop)
    elif names:
        x.found("loginname", "captive", "ok", f"Login name {', '.join(sorted(names))} answered by the hotspot")

    check_dns(x, "captive")
    # 4. the existing portal checks (walled-garden phone tests, private DNS, login page files…) — portal_doctor
    with contextlib.suppress(Exception):
        from . import portal_doctor
        portal_doctor.popup(x.c, x.mt, lambda st, t, d="": x.found(
            "popup", "captive", {"ok": "ok", "fixed": "ok", "warn": "warn", "fail": "fail"}.get(st, "info"),
            t, d), fix=x.policy != "none" and x.mt.mode != "monitor")


def check_dns(x, area):
    c = x.c
    dns = (x.m["/ip/dns"] or [{}])[0]
    if not _yes(dns.get("allow-remote-requests")):
        def allow():
            c.get_resource("/ip/dns").set(**{"allow-remote-requests": "yes"})
            return "allow-remote-requests=yes"
        x.found("dns-remote", area, "fail", "The router's DNS doesn't answer the customers",
                "Phones never ask for the login page when their DNS gets no answer.", fix=allow)
    servers = (dns.get("servers") or "").strip() or (dns.get("dynamic-servers") or "").strip()
    if not servers:
        def public():
            c.get_resource("/ip/dns").set(servers=PUBLIC_DNS)
            return f"DNS servers {PUBLIC_DNS}"
        x.found("dns-servers", area, "fail", "The router has no DNS server to ask", fix=public)


# ================================================================== addresses
def check_address(x):
    c = x.c
    if not x.hs_ifaces:
        return
    dhcp = [d for d in x.m["/ip/dhcp-server"] if d.get("interface") in x.hs_ifaces]
    relays = [r for r in x.m["/ip/dhcp-relay"] if r.get("interface") in x.hs_ifaces and _on(r)]
    box = x.mt.box_address or ""
    if not box:
        with contextlib.suppress(Exception):
            box = routeros.box_address(x.mt) or ""
    to_box = [r for r in relays if box and box in str(r.get("dhcp-server") or "")]
    if to_box and x.box.get("dhcp") is False:
        def lifeboat():
            from . import box_dhcp
            box_dhcp.disable(x.mt)
            st = _state(x.mt)
            st["dhcp_lifeboat"] = {"since": time.time()}
            _save(x.mt, st)
            return "the router hands out the addresses again (the box's DHCP is down)"
        x.found("dhcp-relay", "address", "fail", "Addresses are relayed to the box, but the box's DHCP/DNS is down",
                "Phones get no address at all. On the box: sudo ehs dns.", fix=lifeboat)
    elif relays:
        x.found("dhcp-relay", "address", "ok", "Addresses come from " + ", ".join(r.get("dhcp-server", "?") for r in relays))
    elif not any(_on(d) for d in dhcp):
        def own():
            for d in dhcp:
                c.get_resource("/ip/dhcp-server").set(id=d["id"], disabled="no")
            return "the router's DHCP server for the hotspot switched on"
        x.found("dhcp", "address", "fail", "Nobody hands out addresses on the hotspot",
                "No DHCP server is on for " + ", ".join(sorted(x.hs_ifaces)) + " and no relay.",
                fix=own if dhcp else None, howto="" if dhcp else "IP › DHCP Server on the hotspot bridge")
    else:
        x.found("dhcp", "address", "ok", "The router hands out the hotspot's addresses",
                ", ".join(f"{d.get('name')} ({d.get('address-pool')})" for d in dhcp if _on(d)))
    # another DHCP server on the customers' side (an ISP cable in a hotspot port: phones get 192.168.x.x)
    with contextlib.suppress(Exception):
        from . import dhcp_watch
        r = (x.mt.setup or {}).get("dhcp_watch") or {}
        fresh = False
        with contextlib.suppress(Exception):
            import datetime
            fresh = (datetime.datetime.now(datetime.timezone.utc)
                     - datetime.datetime.fromisoformat(r.get("at"))).total_seconds() < 900
        if not fresh:                       # DHCP watch looked less than 15 minutes ago: its answer is used
            r = dhcp_watch.scan(x.mt, fix=x.policy != "none" and x.mt.mode != "monitor")
        rogues = r.get("rogues") or []
        if rogues:
            g = rogues[0]
            blocked = g.get("blocked") or r.get("guarded")
            x.found("rogue-dhcp", "address", "warn" if blocked else "fail",
                    f"Another DHCP server answers the customers ({g.get('ip') or g.get('mac')})",
                    f"{g.get('vendor') or 'unknown maker'} on {g.get('port') or '?'}, gave addresses to "
                    f"{g.get('phones', 0)} device(s) — usually an internet router plugged into a hotspot port. Move that "
                    "cable to an internet port, or set that router to access point mode."
                    + (" Its answers are blocked meanwhile." if blocked else " DHCP watch lists the devices."),
                    howto="/mikrotik/dhcp-watch/")
        else:
            x.found("rogue-dhcp", "address", "ok", "No other DHCP server on the customers' network")


# ================================================================== internet
def check_internet(x):
    c = x.c
    from . import portal_doctor as pd
    online = x.probe("ping", lambda: pd.ping(c, "1.1.1.1", 3)[1])
    if online == 0:
        x.found("online", "internet", "fail", "The router itself can't reach the internet",
                "No reply from 1.1.1.1 — see the lines below.")
    elif online:
        x.found("online", "internet", "ok", f"The router reaches the internet ({online}/3 replies from 1.1.1.1)")
    # DNS from the router
    if online:
        name = x.probe("resolve", lambda: pd.evaluate(c, '[:resolve "www.google.com"]'))
        if not re.match(r"^\d+\.\d+\.\d+\.\d+$|^[0-9a-f:]+:[0-9a-f:]*$", (name or "").strip()):
            def public():
                c.get_resource("/ip/dns").set(servers=PUBLIC_DNS)
                with contextlib.suppress(Exception):
                    c.get_resource("/ip/dns/cache").call("flush")
                return f"DNS servers {PUBLIC_DNS}, cache flushed"
            x.found("resolve", "internet", "fail", "Names don't resolve although the internet answers",
                    "The DNS servers the router uses (often an ISP's) don't answer.", fix=public)
        else:
            x.found("resolve", "internet", "ok", "Names resolve")
    check_dns(x, "internet")

    # the lines: default routes in the main table
    main = [r for r in x.default_routes if (r.get("routing-table") or "main") == "main"]
    lines = {}
    for r in main:
        gw = (r.get("gateway") or "").split("%")[0]
        if gw:
            lines.setdefault(gw, []).append(r)
    dist = {}
    for gw, rows in lines.items():
        dist.setdefault(min(int(r.get("distance") or 1) for r in rows), []).append(gw)
    for gw, rows in sorted(lines.items()):
        iface = next(((r.get("immediate-gw") or "").split("%")[-1] for r in rows if "%" in (r.get("immediate-gw") or "")), "")
        got = x.probe(f"gw:{gw}", lambda gw=gw: pd.ping(c, gw, 2)[1])
        label = f"line via {gw}" + (f" ({iface})" if iface else "")
        static = [r for r in rows if not _yes(r.get("dynamic"))]
        if got == 0:
            x.found(f"line:{gw}", "internet", "fail", f"The {label} doesn't answer",
                    "Its router is off, or the cable is out. Customers on this line lose the internet until it "
                    "is avoided (check-gateway).")
        else:
            behind = None
            table = next((t.get("routing-table") for t in x.default_routes
                          if (t.get("routing-table") or "main") != "main" and (t.get("gateway") or "").split("%")[0] == gw
                          and int(t.get("distance") or 1) == 1), None)
            if table:
                behind = x.probe(f"via:{table}", lambda t=table: pd.evaluate(
                    c, f'[/ping 1.1.1.1 count=3 routing-table={t}]'))
            if behind == "0":
                x.found(f"line:{gw}", "internet", "fail", f"The {label} answers, but no internet behind it",
                        "The ISP's router (or the Starlink dish) has lost its own connection. The router keeps "
                        "sending customers there until it comes back — unplug or switch that line off meanwhile.")
            else:
                x.found(f"line:{gw}", "internet", "ok", f"The {label} works" + (f" ({behind}/3 through it)" if behind else ""))
        if len(lines) > 1 and static and not all(r.get("check-gateway") for r in static):
            def guard(static=static):
                for r in static:
                    c.get_resource("/ip/route").set(id=r["id"], **{"check-gateway": "ping"})
                return "check-gateway=ping: a line that stops answering is left by itself"
            x.found(f"guard:{gw}", "internet", "warn", f"The {label} is used even when it stops answering",
                    "Its default route has no gateway check.", fix=guard)
    same = [g for d, gws in dist.items() if len(gws) > 1 for g in gws]
    if same and not any("per-connection-classifier" in r for r in x.m["/ip/firewall/mangle"]):
        x.found("ecmp", "internet", "warn", "Two lines at the same distance: connections are spread blindly",
                "One slow line then slows some customers. Either share the lines per customer (Router Doctor guide, "
                "line sharing) or make one line a backup (distance 2).")

    # customers' internet needs NAT out of every line
    wan_ifaces = set()
    for r in main:
        ig = r.get("immediate-gw") or ""
        if "%" in ig:
            wan_ifaces.add(ig.split("%")[-1])
    lists = {}
    for mem in x.m["/interface/list/member"]:
        lists.setdefault(mem.get("list"), set()).add(mem.get("interface"))
    masq = [r for r in x.m["/ip/firewall/nat"] if r.get("chain") == "srcnat" and _on(r)
            and r.get("action") in ("masquerade", "src-nat")]
    for w in sorted(wan_ifaces):
        covered = any((not r.get("out-interface") and not r.get("out-interface-list")) or r.get("out-interface") == w
                      or w in lists.get(r.get("out-interface-list"), set()) for r in masq)
        if not covered:
            def nat(w=w):
                c.get_resource("/ip/firewall/nat").add(chain="srcnat", **{"out-interface": w}, action="masquerade",
                                                       comment=MASQ)
                return f"masquerade out of {w}"
            x.found(f"nat:{w}", "internet", "fail", f"Customers can't use the line on {w} (no NAT)",
                    "Their private addresses go out unchanged and nothing comes back.", fix=nat)
    # PPPoE lines need smaller packets
    if x.m.get("/interface/pppoe-client") and not any(r.get("action") == "change-mss" and _on(r)
                                                       for r in x.m["/ip/firewall/mangle"]):
        def mss():
            c.get_resource("/ip/firewall/mangle").add(chain="forward", protocol="tcp", **{"tcp-flags": "syn"},
                                                      action="change-mss", **{"new-mss": "clamp-to-pmtu"},
                                                      passthrough="yes", comment=MSS)
            return "MSS clamp to the path's MTU"
        x.found("mss", "internet", "warn", "PPPoE line without MSS clamp: some sites hang half-loaded", fix=mss)
    # fasttrack + hotspot: speed limits and line sharing are skipped
    ft = [r for r in x.m["/ip/firewall/filter"] if r.get("action") == "fasttrack-connection" and _on(r)]
    if ft and x.servers:
        def ft_off():
            for r in ft:
                c.get_resource("/ip/firewall/filter").set(id=r["id"], disabled="yes")
            return "fasttrack switched off"
        x.found("fasttrack", "internet", "warn", "Fasttrack is on with the hotspot",
                "Customers' plan speeds and the line sharing are skipped for fasttracked traffic.", fix=ft_off,
                safe=False)
    # the connection table
    tr = (x.m.get("/ip/firewall/connection/tracking") or [{}])[0]
    with contextlib.suppress(ValueError, TypeError):
        tot, mx = int(tr.get("total-entries") or 0), int(tr.get("max-entries") or 0)
        if mx and tot > 0.9 * mx:
            x.found("conntrack", "internet", "warn", f"The connection table is nearly full ({tot}/{mx})",
                    "New connections are refused — one device opening thousands (a virus, a torrent) is the usual cause.")
    # port speeds of the lines
    for w in sorted(wan_ifaces):
        mon = x.probe(f"mon:{w}", lambda w=w: list(c.get_resource("/interface/ethernet").call(
            "monitor", {"numbers": w, "once": ""}) or []))
        rate = ((mon or [{}])[0] or {}).get("rate") or ""
        if rate in ("10Mbps", "100Mbps"):
            x.found(f"rate:{w}", "internet", "warn", f"{w} links at only {rate}",
                    "A bad cable or port: the line can't go faster than this. Change the cable.")


# ================================================================== vouchers
def check_login(x):
    c = x.c
    # two systems keeping the same users: TapTap Link re-adds its members, the box's voucher guard (an older box)
    # took them off as ended codes — everyone logged out every 5 minutes ("admin reset" in the router's log)
    tt = [r for r in x.m.get("/system/scheduler") or [] if "taptap" in (r.get("name") or "").lower() and _on(r)]
    vg = (x.mt.setup or {}).get("voucher_guard") or {}
    if tt and x.mt.mode == "hotspot":
        if vg.get("other_manager") or not vg:
            x.found("two-managers", "login", "ok", "TapTap keeps this router's users; the box leaves them alone",
                    "The box only looks after its own marked copies here.")
        else:
            x.found("two-managers", "login", "fail",
                    "TapTap and the box both manage this router's users — customers are logged out every few minutes",
                    "TapTap Link re-adds its users and an older voucher guard on the box takes them off "
                    "(\"admin reset\" in the router's log). Update the box, or set this router to Watch only on the box.")
    # TapTap keeps its codes here with the code as the password; EasyHotSpot's login page 2 sent codes with an empty
    # password, so the router refused them by itself ("invalid username or password", TapTap K, 19 Dec 2026)
    if tt and x.mt.login_page and (x.mt.setup or {}).get("login_page_v", 1) == 2:
        def resend():
            from . import portal
            portal.push(x.mt, reason="TapTap's codes were refused by the older page", box=x.mt.box_address or None)
            return "the new login page is on the router: it sends a code as its own password, then without"
        x.found("taptap-page", "login", "fail", "TapTap's codes are refused on this router's login page",
                "TapTap keeps its codes on the router with the code as the password, and the login page sends no "
                "password: customers get “invalid username or password”. Send the new login page.", fix=resend)
    prof = [p for p in x.m["/ip/hotspot/profile"] if _yes(p.get("use-radius"))]
    st = _state(x.mt)
    boat = st.get("radius_lifeboat")
    if boat and x.box.get("radius"):
        def back():
            for pid in boat.get("profiles") or []:
                with contextlib.suppress(Exception):
                    c.get_resource("/ip/hotspot/profile").set(id=pid, **{"use-radius": "yes"})
            st2 = _state(x.mt)
            st2.pop("radius_lifeboat", None)
            st2.pop("radius_down_since", None)
            _save(x.mt, st2)
            return "the router asks the box for vouchers again"
        x.found("radius", "login", "warn", "The box's RADIUS answers again — the router still checks vouchers itself",
                "Since the lifeboat; box vouchers don't work until it goes back.", fix=back)
        return
    if not prof:
        x.found("radius", "login", "info", "The router checks vouchers itself (no RADIUS)",
                "Vouchers made on the box don't work on this router; TapTap's and the router's own do.")
        return
    mine = [r for r in x.m.get("/radius") or [] if (r.get("comment") or "").startswith(routeros.TAG)
            and "hotspot" in (r.get("service") or "")]
    if x.mt.mode == "hotspot" and mine and not any(_on(r) for r in mine):
        from .doctor import switched_off_by
        who = switched_off_by(c)

        def switch_on():
            for r in mine:
                c.get_resource("/radius").set(id=r["id"], disabled="no")
            return "the router asks the box for vouchers again"
        x.found("radius-off", "login", "fail", "The router's RADIUS entry for the box is switched off",
                "The router never asks the box: only codes kept on the router itself get in (TapTap's copies, codes "
                "made there), the box's are refused, and the box sees no logins." + (f" The router's log: {who}" if who else ""),
                fix=switch_on if x.box.get("radius") is not False else None,
                howto='/radius enable [find comment~"^EasyHotSpot"] (or press Connect on the router\'s page)')
        return
    if x.box.get("radius") is False and x.mt.mode == "hotspot":
        first = st.get("radius_down_since") or time.time()
        st["radius_down_since"] = first
        _save(x.mt, st)
        long_down = time.time() - first > 8 * 60

        def lifeboat():
            for p in prof:
                c.get_resource("/ip/hotspot/profile").set(id=p["id"], **{"use-radius": "no"})
            st2 = _state(x.mt)
            st2["radius_lifeboat"] = {"since": time.time(), "profiles": [p["id"] for p in prof]}
            _save(x.mt, st2)
            return "the router checks its own vouchers until the box's RADIUS answers again"
        x.found("radius", "login", "fail", "The box's RADIUS doesn't answer: every login is refused",
                "On the box: sudo ehs radius check."
                + (" The router will check its own vouchers meanwhile (RADIUS lifeboat)." if long_down else
                   " If it stays down a few more minutes, the router checks its own vouchers meanwhile."),
                fix=lifeboat if long_down else None)
    else:
        if st.pop("radius_down_since", None):
            _save(x.mt, st)
        x.found("radius", "login", "ok", "Vouchers are checked by the box's RADIUS, which answers")


# ================================================================== Wi-Fi
def check_wifi(x):
    radios = [w for w in (x.m.get("/interface/wifi") or x.m.get("/interface/wireless") or [])
              if not _yes(w.get("dynamic")) and not w.get("master-interface")]
    if not radios:
        return
    in_bridge = {p.get("interface"): p.get("bridge") for p in x.m["/interface/bridge/port"]}
    dp = {d.get("name"): d.get("bridge") for d in x.m.get("/interface/wifi/datapath") or []}
    cfg = {cf.get("name"): cf.get("datapath") for cf in x.m.get("/interface/wifi/configuration") or []}
    outside = []
    for w in radios:
        name = w.get("name") or w.get("default-name")
        bridge = in_bridge.get(name) or dp.get(w.get("datapath") or cfg.get(w.get("configuration")) or "")
        if not _on(w):
            continue
        if bridge not in x.hs_ifaces and name not in x.hs_ifaces:
            outside.append(f"{name} ({bridge or 'no bridge'})")
    if outside:
        x.found("wifi", "wifi", "info", "Some of the router's Wi-Fi is not on the hotspot", ", ".join(outside),
                howto="Router Doctor guide › Wi-Fi on the hotspot (a datapath to the hotspot bridge)")
    else:
        x.found("wifi", "wifi", "ok", "The router's Wi-Fi is on the hotspot")


# ================================================================== blocked: customers, websites, TapTap
def check_blocked(x):
    """What the box's own protections block, wrongly (TapTap K, 18 Dec 2026): the router's own customers on the Shield
    list, Google/Apple/Quad9 taken for port scanners, ordinary computers stopped by DHCP watch, TapTap's server on
    the box's block set (Link, platform and updates all time out)."""
    from apps.security.models import BlockedHost

    from . import protect
    nets = list(protect.customer_nets(x.mt)) + list(x.hs_nets)

    def mine(addr):
        try:
            a = ipaddress.ip_address(str(addr).split("/")[0])
        except ValueError:
            return False
        return any(a in n for n in nets)

    rows = []
    with contextlib.suppress(Exception):
        rows = [r for r in x.c.get_resource("/ip/firewall/address-list").get()
                if r.get("list") in ("ehs-blocked", "ehs-scanners", "ehs-bruteforce")]
    cust = sorted({r.get("address") for r in rows if mine(r.get("address"))})
    if cust:
        def free():
            gone = []
            for a in cust:
                gone += protect.unblock_on(x.mt, a, by="router doctor")
            return f"unblocked the router's own customers: {', '.join(gone[:8])}{' …' if len(gone) > 8 else ''}"
        x.found("blocked-customers", "blocked", "fail",
                f"{len(cust)} of the router's own customers are blocked by the box's Shield",
                ", ".join(cust[:6]) + " — addresses the router's DHCP gave. Their phones get no internet at all.",
                fix=free, howto=f"Protection tab › Blocked on {x.mt.name} › Unblock the router's customers")
    else:
        x.found("blocked-customers", "blocked", "ok", "No customer of this router is blocked",
                f"{len(rows)} address(es) on the Shield lists" if rows else "")
    # the Shield's own blocks: servers taken for port scanners (their replies to many phones)
    scans = list(BlockedHost.objects.filter(active=True, by="auto", reason__contains="Port scan"))
    if len(scans) >= 5:
        def release():
            from apps.security.services.response import unblock
            return f"released {sum(unblock(b, by='router doctor') for b in scans)} automatic port-scan blocks"
        x.found("blocked-scans", "blocked", "warn",
                f"The Shield blocks {len(scans)} internet addresses as port scanners",
                "Many at once — " + ", ".join(b.ip for b in scans[:5]) + " … — are usually big services (Google, "
                "Apple, DNS) answering many customers, not attackers. Customers then can't reach them.",
                fix=release, safe=False, howto="sudo ehs security unblock scans")
    # TapTap's server blocked on the box
    with contextlib.suppress(Exception):
        from apps.security.services.response import taptap_ips, unblock
        tt = set(taptap_ips())
        bad = list(BlockedHost.objects.filter(active=True, ip__in=tt))
        if bad:
            def free_tt():
                return f"TapTap's server unblocked ({sum(unblock(b, by='router doctor') for b in bad)})"
            x.found("blocked-taptap", "blocked", "fail", "The box blocks TapTap's own server",
                    ", ".join(b.ip for b in bad) + " — Link, the platform check-in and updates all time out.",
                    fix=free_tt, howto="sudo ehs security unblock " + bad[0].ip)
    # TapTap answers the box?
    with contextlib.suppress(Exception):
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        err = (link.last_error or "").lower()
        if link.last_poll_ok or not err:
            pass
        elif "timed out" in err or "timeout" in err or "cannot reach" in err:
            x.found("taptap-reach", "blocked", "warn", "The box can't reach TapTap (connection times out)",
                    "TapTap's site may still open everywhere else. Look for a block on the box "
                    "(sudo nft list ruleset | grep <TapTap address>) or on the router, then the router's line "
                    "sharing (a rule sending TapTap out of a line that can't reach it).",
                    howto="sudo ehs taptap check")
        elif "token" in err:
            x.found("taptap-token", "blocked", "warn", "TapTap refuses the box's Link token",
                    "Usually the same TapTap router is also linked by the MikroTik's own TapTap script (a new script "
                    "cancels the old token). Keep one: turn the box's Link off, or reconnect it under another name.",
                    howto="sudo ehs taptap login")
    # DHCP watch: devices reported but not blocked, and blocks on devices with the router's own address
    w = (x.mt.setup or {}).get("dhcp_watch") or {}
    soft = [r for r in w.get("rogues") or [] if r.get("blocked") is False]
    if soft:
        x.found("dhcp-soft", "blocked", "info",
                f"DHCP watch heard {len(soft)} device(s) answer DHCP, not blocked",
                ", ".join(f"{r.get('mac')} ({r.get('vendor') or '?'}, {r.get('ip') or 'no address'})" for r in soft[:4])
                + ". If it is an ordinary computer, mark it “Not a DHCP server”.", howto="/mikrotik/dhcp-watch/")


def check_keeper(x):
    """Dropped sessions (TapTap K, 18 Dec 2026): the router remembers the device (MAC cookie) but only uses it when
    the phone opens a page — phones sit on 'connected, no internet' until someone opens the captive page."""
    from . import keeper
    run = [r for r in x.m.get("/system/scheduler") or [] if r.get("name") == keeper.NAME]
    if run and _on(run[0]):
        st = (x.mt.setup or {}).get("keeper") or {}
        x.found("keeper", "dropped", "ok", "Dropped customers are logged back in by themselves (session keeper)",
                "Every 15 s; " + ("and by their MAC the moment they appear, " if st.get("radius") else "")
                + "with the login the router remembers. A kick from the box keeps them out 10 minutes.")
        return
    stale = [p.get("name") for p in x.m["/ip/hotspot/profile"]
             if "mac-cookie" not in (p.get("login-by") or "").split(",")]
    x.found("keeper", "dropped", "warn",
            "When a session drops, customers must open the login page to get back on",
            "The router only uses what it remembers about a device when the phone opens a web page; phones wait on "
            "'connected, no internet'." + (f" Profiles without MAC-cookie logins: {', '.join(stale)}." if stale else "")
            + " The session keeper logs them back in by itself within 15 seconds.",
            fix=(lambda: "; ".join(keeper.enable(x.mt)) or "session keeper on") if x.mt.mode == "hotspot" else None,
            howto="Router › Session keeper › Switch on (or: sudo ehs router-keeper ROUTER on).")


def check_queues(x):
    """Speed queues the router left behind (TapTap K, 23 Dec 2026): every later login of those names fails on the
    router — "failed to add queue: already have such name" — after the box said yes. 9 customers online, 82 queues,
    176 devices waiting. Only a restart of the router clears them (stuck_queues.py)."""
    from . import stuck_queues
    if x.mt.mode != "hotspot":
        return
    try:
        d = stuck_queues.read(x.mt, conn=x.c)
    except Exception as e:                                # noqa: BLE001 — a router that won't list its queues
        log.info("queues on %s: %s", x.mt.name, e)
        return
    stuck = d.get("stuck") or []
    missed = stuck_queues.recent_misses(x.mt)
    if not stuck and not missed:
        x.found("queues", "login", "ok", "The router starts every session the box lets in",
                f"{d.get('sessions', 0)} online, {d.get('queues', 0)} speed queue(s) — none left over.")
        return

    def restart():
        try:
            x.c.get_resource("/system").call("reboot")
        except Exception:                                 # noqa: BLE001 — the router goes down while answering
            pass
        stuck_queues.forget(x.mt)
        return "the router restarts (about 2 minutes); the session keeper logs customers back in"

    who = d.get("names") or sorted(missed)
    names = ", ".join(who[:8]) + (" …" if len(who) > 8 else "")
    x.found("queues", "login", "fail" if len(who) >= 5 else "warn",
            f"{len(who)} customer(s) can't get on: the router kept speed queues of ended sessions",
            f"The router refuses their logins after the box says yes (its log: “failed to add queue: already have such "
            f"name”). {d.get('sessions', 0)} online, {d.get('queues', 0)} speed queues"
            + (f"; stuck: {names}" if names else "") + ". This is a RouterOS fault: these queues can't be removed "
            "by hand, a restart of the router clears them. Meanwhile the box lets those customers in without a "
            "speed limit, so they get online.",
            fix=restart, safe=False, howto="/system reboot — at a quiet hour; customers come back by themselves.")


CHECKS = {"captive": [check_captive], "address": [check_address], "internet": [check_internet],
          "login": [check_login, check_queues, check_keeper], "wifi": [check_wifi], "blocked": [check_blocked],
          "dropped": [check_queues, check_keeper]}


def verdict(findings):
    bad = [f for f in findings if f["level"] == "fail"]
    warn = [f for f in findings if f["level"] == "warn"]
    fixed = [f for f in findings if f.get("fixed")]
    if bad:
        return f"{len(bad)} problem(s) stop customers" + (f" · {len(fixed)} fixed" if fixed else "")
    if warn:
        return f"Works, {len(warn)} thing(s) to look at" + (f" · {len(fixed)} fixed" if fixed else "")
    return "Healthy" + (f" · {len(fixed)} fixed" if fixed else "")


def examine(mt, symptoms=None, policy="safe", conn=None, box_state=None):
    symptoms = [s for s in (symptoms or CHECKS) if s in CHECKS]
    t = time.time()
    cm = contextlib.nullcontext(conn) if conn is not None else routeros.api(mt, timeout=25)
    with cm as c:
        x = Ctx(mt, c, policy, box_state)
        ran = set()
        for s in symptoms:
            for fn in CHECKS[s]:
                if fn in ran:                             # a check listed under two symptoms runs once
                    continue
                ran.add(fn)
                try:
                    fn(x)
                except Exception as e:                    # noqa: BLE001 — one check never stops the others
                    x.found(f"{s}-error", s, "info", f"Couldn't finish the {s} checks", routeros.router_message(e))
    rep = {"at": time.time(), "secs": round(time.time() - t, 1), "router": mt.name, "symptoms": symptoms,
           "policy": policy, "watch_only": mt.mode == "monitor", "findings": x.findings, "fixed": x.fixed,
           "verdict": verdict(x.findings)}
    st = _state(mt)
    st["last"] = rep
    # each place keeps its own latest results: testing only the login page leaves the other places' results in view
    places = dict(st.get("areas") or {})
    for a in set(symptoms) | {f["area"] for f in x.findings}:
        places[a] = {"at": rep["at"], "policy": policy, "findings": [f for f in x.findings if f["area"] == a]}
    st["areas"] = places
    _save(mt, st)
    return rep


# ================================================================== self-healing: the sweep
def sweep(now=None):
    """Every 10 minutes (apps/mikrotik/tasks.py): every enabled router examined; safe fixes where its self-healing
    may act (System › Self-healing › Routers: "by itself"), only looking where it asks or watches. New problems and
    every fix go to the self-healing timeline and the owner's alerts — each problem once every 6 hours."""
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    from ..models import MikroTik
    out = {}
    box = box_health()

    def one(mt):
        try:
            return _sweep_one(mt, box)
        finally:
            close_old_connections()
    routers = list(MikroTik.objects.filter(enabled=True))
    if len(routers) <= 1:                                 # one router: in this thread
        return {mt.name: _sweep_one(mt, box) for mt in routers}
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(routers)))) as pool:       # 50 routers fit in the 10 minutes
        for mt, verdict_ in zip(routers, pool.map(one, routers)):
            out[mt.name] = verdict_
    return out


def _sweep_one(mt, box):
    try:
        from apps.healing.routers import heal_for
        mode = heal_for(mt).mode
    except Exception:                                     # noqa: BLE001
        mode = "auto"
    policy = "safe" if mode == "auto" and mt.mode != "monitor" else "none"
    try:
        rep = examine(mt, policy=policy, box_state=box)
    except Exception as e:                                # noqa: BLE001 — unreachable: router healing says so
        return f"not reached: {e}"
    _tell(mt, rep)
    return rep["verdict"]


def _tell(mt, rep):
    try:
        from apps.healing.models import HealSettings
        from apps.healing.routers import note
    except Exception:                                     # noqa: BLE001
        return
    s = HealSettings.get()
    st = _state(mt)
    told = dict(st.get("told") or {})
    now = time.time()
    for f in rep["findings"]:
        if f.get("fixed"):
            note(s, mt, "doctor-fixed", f"Router Doctor fixed: {f['title']}", f.get("done") or f.get("detail", ""))
        elif f["level"] == "fail" and now - told.get(f["key"], 0) > 6 * 3600:
            note(s, mt, "doctor", f"Router Doctor: {f['title']}", f.get("detail", ""))
            told[f["key"]] = now
    st["told"] = {k: v for k, v in told.items() if now - v < 86400}
    _save(mt, st)


# ================================================================== the guide (page, CLI, documentation)
GUIDE = [
    {"symptom": "captive", "title": "No login page, or it flashes and disappears",
     "why": ["The router's web service (it serves the login page) is limited to other networks.",
             "Line-sharing rules send customers' first requests to an internet line before they log in.",
             "The login name (login.wifi) points away from the router.",
             "The router's DNS doesn't answer customers — phones never ask for the page."],
     "router": ['/ip service print detail where name=www',
                '/ip firewall mangle print where chain=prerouting',
                '/ip dns print', '/ip dns static print']},
    {"symptom": "address", "title": "No address, or a wrong one (192.168.x.x on the hotspot)",
     "why": ["The router's DHCP server is off, or it relays to the box while the box's DHCP is down.",
             "An internet router is plugged into a hotspot port and answers DHCP itself."],
     "router": ['/ip dhcp-server print', '/ip dhcp-relay print', '/ip dhcp-server alert print',
                '/interface bridge host print where bridge=bridge-hotspot']},
    {"symptom": "internet", "title": "No internet, or slow sometimes",
     "why": ["A line answers but has no internet behind it (Starlink dish offline).",
             "Two lines at the same distance with no gateway check: slow line slows some customers.",
             "The ISP's DNS doesn't answer.", "A port linked at 100 Mbps.", "Customers' speed is their plan's speed."],
     "router": ['/ip route print where dst-address=0.0.0.0/0', '/interface ethernet monitor ether1,ether3 once',
                '/ping 1.1.1.1 count=3', ':put [:resolve www.google.com]', '/ip hotspot user profile print']},
    {"symptom": "login", "title": "Vouchers refused",
     "why": ["The router's RADIUS entry for the box is switched off (by hand, or an old backup put back): only "
             "codes kept on the router get in. Connect switches it on again.",
             "The box's RADIUS doesn't answer (the RADIUS lifeboat lets the router check its own vouchers).",
             "While the router checks its own vouchers, codes made on the box don't work there."],
     "router": ['/ip hotspot profile print detail', '/radius print', '/radius enable [find comment~"^EasyHotSpot"]',
                '/log print where message~"radius"', '/ip hotspot user print where name=CODE']},
    {"symptom": "wifi", "title": "The router's Wi-Fi isn't on the hotspot",
     "why": ["The radios aren't in the hotspot bridge (a datapath to bridge-hotspot puts them there)."],
     "router": ['/interface wifi print', '/interface bridge port print where bridge=bridge-hotspot']},
    {"symptom": "blocked", "title": "Some customers or websites are blocked; the box can't reach TapTap",
     "why": ["The box's Shield put customers' addresses on the router's ehs-blocked list (the router drops them).",
             "Big services (Google, Apple, Quad9) taken for port scanners: their replies to many phones looked like "
             "probes. Fixed in the box; old blocks: sudo ehs security unblock scans.",
             "TapTap's own server on the box's block set: Link, platform and updates time out while Google works. "
             "On the box: sudo ehs security unblock <TapTap address>.",
             "DHCP watch stopped an ordinary computer (a Windows hotspot answered DHCP once): mark it "
             "“Not a DHCP server”.",
             "Watch only adds nothing new, but blocks from before stay: Protection › Blocked on ROUTER now."],
     "router": ['/ip firewall address-list print where list~"ehs-"',
                '/ip firewall address-list remove [find list~"ehs-blocked|ehs-scanners|ehs-bruteforce"]',
                '/interface bridge filter print where comment~"DHCP watch"',
                '/tool fetch url="https://taptapnetwork.com/" output=none']},
    {"symptom": "dropped", "title": "Customers are thrown off and must open the login page to get back on",
     "why": ["A session ended (phone asleep past the timeout, hotspot restarted, RADIUS touched, a line flapping). "
             "The router remembers the device (MAC cookie) but only uses it when the phone opens a web page.",
             "The session keeper logs remembered devices back in every 15 s (and by MAC at once when the router "
             "asks the box). Box: the router's Session keeper button, or sudo ehs router-keeper ROUTER on.",
             "Kicked on purpose on the router: remove its cookie too, or the keeper logs it back in."],
     "router": ['/system scheduler print where name=ehs-session-keeper',
                '/ip hotspot cookie print count-only',
                '/ip hotspot host print where authorized=no bypassed=no',
                '/ip hotspot profile print where !(login-by~"mac-cookie")',
                '/ip hotspot cookie remove [find mac-address=AA:BB:CC:DD:EE:FF]']},
]
