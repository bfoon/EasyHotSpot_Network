"""“Phones join the Wi-Fi, say ‘connected, no internet’, and no login page opens.” — the router's half of the
captive portal, checked and put right.

A phone opens the login page by itself only when the router answers its connectivity check (a plain web request)
with the hotspot's page: that needs a hotspot server switched on and handing out addresses, the router's DNS
answering the hotspot's customers, the router itself on the internet (or the phone gives up on DNS first), and a
login page in the hotspot's folder. One trip reads it all (routeros.read_menus); what can safely be put right is
put right on the spot:

  DNS not answering customers (allow-remote-requests off)   → switched on
  no DNS server at all                                        → 1.1.1.1 and 8.8.8.8
  no login page in the hotspot's folder                       → the box's page sent again (or MikroTik's own put back)
  hotspot server switched off                                 → reported (the owner may have reasons)
  RADIUS at an old address of the box (DHCP moved it)         → pointed at the box

check(mt, step, fix=True) → [{"state", "title", "detail"}]; the job page shows each as a step.
"""
import contextlib
import logging
import re
import time

from . import routeros
from .routeros import TAG

log = logging.getLogger("ehs.mikrotik")
MENUS = ("/ip/hotspot", "/ip/hotspot/profile", "/ip/dns", "/ip/dhcp-server", "/ip/pool", "/interface")
PROBE = "ehs-probe"


def evaluate(c, expr, timeout=20):
    """The value of a RouterOS expression on the router (``[:resolve "x"]``, ``[/ping 1.1.1.1 count=3]``), as text,
    or "" when it fails. Over SSH one command; over the API a short-lived script that leaves its answer in its
    own comment."""
    if getattr(c, "transport", "") == "ssh":
        out = c.run(f':do {{:put ("EHSV=" . [:tostr {expr}])}} on-error={{:put "EHSV="}}', timeout=timeout)
        for line in out.splitlines():
            if line.startswith("EHSV="):
                return line[5:].strip()
        return ""
    scripts = c.get_resource("/system/script")
    name = f"{PROBE}-{int(time.time() * 1000) % 10**8}"
    src = (f':do {{/system script set [find name="{name}"] comment=("EHSV=" . [:tostr {expr}])}} '
           f'on-error={{/system script set [find name="{name}"] comment="EHSV="}}')
    scripts.add(name=name, source=src, comment="EHSV?")
    try:
        sid = scripts.get(name=name)[0]["id"]
        scripts.call("run", {"number": sid})
        com = (scripts.get(name=name) or [{}])[0].get("comment") or ""
        return com[5:].strip() if com.startswith("EHSV=") else ""
    finally:
        for r in scripts.get(name=name):
            try:
                scripts.remove(id=r["id"])
            except Exception:                              # noqa: BLE001
                pass


def ping(c, address, count=3):
    """The router pings `address` (a name is resolved by the router first). → (the address it pinged, replies)."""
    import re
    if getattr(c, "transport", "") == "ssh":
        out = c.run(f"/ping {address} count={int(count)}", timeout=count * 3 + 10)
        m = re.search(r"received=(\d+)", out)
        h = re.search(r"^\s*\d+\s+(\d+\.\d+\.\d+\.\d+)\s", out, re.M)
        return (h.group(1) if h else ""), int(m.group(1)) if m else 0
    with routeros.patient(c, count * 3 + 15):
        rows = list(c.get_resource("/").call("ping", {"address": address, "count": str(int(count))}) or [])
    host = next((r.get("host") for r in rows if r.get("host")), "")
    got = 0
    for r in rows:
        try:
            got = max(got, int(r.get("received") or 0))
        except ValueError:
            pass
    if not got:
        got = sum(1 for r in rows if r.get("time"))
    return host, got


# what phones ask to find out whether they are behind a login page: if one of these gets an answer from the internet
# before login, the phone thinks it is online and never opens the page (free websites like google.com, apple.com
# let them through). (host, path pattern): an empty path holds back the whole host. The same list as TapTap's
# core/probe_guard.py, so a router TapTap set up keeps exactly the same rules.
PROBES = [
    ("connectivitycheck.gstatic.com", ""), ("connectivitycheck.android.com", ""), ("clients1.google.com", "*generate_204*"),
    ("clients3.google.com", "*generate_204*"), ("www.google.com", "*generate_204*"), ("www.google.com", "*gen_204*"),
    ("play.googleapis.com", "*generate_204*"), ("www.gstatic.com", "*generate_204*"), ("captive.apple.com", ""),
    ("www.apple.com", "*library/test/success.html*"), ("www.msftconnecttest.com", ""), ("ipv6.msftconnecttest.com", ""),
    ("www.msftncsi.com", ""), ("detectportal.firefox.com", ""), ("connectivity-check.ubuntu.com", ""),
    ("nmcheck.gnome.org", ""), ("network-test.debian.org", ""), ("connect.rom.miui.com", ""),
    ("connectivitycheck.platform.hicloud.com", ""), ("conn1.oppomobile.com", ""), ("conn2.oppomobile.com", ""),
    ("wifi.vivo.com.cn", ""), ("www.qualcomm.cn", "*generate_204*"), ("cp.cloudflare.com", "*generate_204*"),
]
PROBE_TAGS = ("TapTap-probe", f"{TAG}: phone connection test")
POPUP_TAG = f"{TAG}: login page opens by itself"


def popup(c, mt, say, fix=True):
    """Phones open the login page the moment they join:
    * their "is there internet?" tests always need a login: walled-garden deny rules at the very top, above every
      free website (never removing anything: a free website stays free, only its test path is held back) — TapTap's
      own rules (TapTap-probe) count, so a router TapTap set up is left as it is;
    * private DNS (DNS over TLS/QUIC, port 853) is refused at once before login, so Android falls back to the
      router's DNS straight away instead of saying "no internet" and waiting."""
    wg = c.get_resource("/ip/hotspot/walled-garden")
    rows = list(wg.get())
    have = {(r.get("dst-host"), r.get("path") or "") for r in rows
            if (r.get("action") == "deny") and any((r.get("comment") or "").startswith(t) for t in PROBE_TAGS)}
    missing = [(h, pa) for h, pa in PROBES if (h, pa) not in have]
    if missing and fix:
        first = next((r for r in rows if r.get("id")), None)
        for h, pa in missing:
            args = {"action": "deny", "dst-host": h, "comment": f"{TAG}: phone connection test (keeps the login page working)"}
            if pa:
                args["path"] = pa
            if first:
                args["place-before"] = first["id"]
            try:
                wg.add(**args)
            except Exception as e:                          # noqa: BLE001
                say("warn", f"Could not hold back {h}", routeros.router_message(e))
        say("fixed", "Phones' ‘is there internet?’ tests now always meet the login page",
            f"{len(missing)} rule(s) at the top of the walled garden (free websites stay free)")
    elif missing:
        say("fail", "Some phones' ‘is there internet?’ tests can get through before login",
            ", ".join(sorted({h for h, _ in missing})[:6]))
    else:
        say("ok", "Phones' ‘is there internet?’ tests always meet the login page")
    flt = c.get_resource("/ip/firewall/filter")
    mine = [r for r in flt.get() if (r.get("comment") or "") == POPUP_TAG]
    if not mine and fix:
        first = next((r for r in flt.get() if str(r.get("dynamic", "false")) not in ("true", "yes")), None)
        for proto in ("tcp", "udp"):
            args = {"chain": "forward", "hotspot": "!auth", "protocol": proto, "dst-port": "853",
                    "action": "reject", "reject-with": "tcp-reset" if proto == "tcp" else "icmp-port-unreachable",
                    "comment": POPUP_TAG}
            if first:
                args["place-before"] = first["id"]
            try:
                flt.add(**args)
            except Exception as e:                          # noqa: BLE001 — an old RouterOS without the matcher
                say("warn", "Private DNS could not be refused before login", routeros.router_message(e))
                break
        else:
            say("fixed", "Private DNS refused before login",
                "Android with ‘Private DNS’ now falls back to the router at once and opens the login page")
    elif mine:
        say("ok", "Private DNS refused before login")


LOGIN_NAME = "TapTap login address"


def taptap_friendly_names():
    """TapTap's "Friendly login page address" (Settings › Hotspot & Wi-Fi, login.wifi by default): TapTap's online
    page sends phones there when it cannot tell the router's hotspot address. It reaches the box as a hotspot
    profile dns-name, never as a login address, so the box adds it itself while it is linked to TapTap."""
    try:
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        if not (link.enabled and link.mode != "off"):
            return set()
    except Exception:                                       # noqa: BLE001
        return set()
    out = {"login.wifi"}                                    # TapTap's default and its fallback
    try:
        from apps.hotspot.models import HotspotSettings
        n = (HotspotSettings.get().portal_host or "").strip().lower().rstrip(".")
        if n.endswith(".wifi"):                             # what TapTap set on the box's profile (dns-name)
            out.add(n)
    except Exception:                                       # noqa: BLE001
        pass
    return out


VIEW_KEYS = {"servers": ("name", "interface", "profile", "address-pool", "disabled"),
             "profiles": ("name", "dns-name", "hotspot-address", "html-directory", "login-by", "use-radius"),
             "addresses": ("address", "interface", "disabled")}


def remember_hotspot(mt, servers, profiles, addresses):
    """What the router's hotspot looks like, kept on its record: the box shows it to TapTap (TapTap Link reads
    /ip hotspot, its profiles and /ip address from the box) so TapTap's online page and QR codes send phones to
    the router's own login address (172.16.0.1) — the router is doing the routing, not the box."""
    view = {k: [{f: str(r.get(f) or "") for f in VIEW_KEYS[k]} for r in rows]
            for k, rows in (("servers", servers), ("profiles", profiles), ("addresses", addresses))}
    used = {r["interface"] for r in view["servers"]}
    view["addresses"] = [a for a in view["addresses"] if a["interface"] in used]
    if (mt.setup or {}).get("hotspot_view") != view:
        mt.setup = {**(mt.setup or {}), "hotspot_view": view}
        type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
        # its customer networks (locate.customers_of): the box's firewall lets them in, replies go back through it
        with contextlib.suppress(Exception):
            from .locate import sync_firewall
            sync_firewall()


def hotspot_address(c, hs_ifaces):
    for a in routeros._rows(c, "/ip/address"):
        if a.get("interface") in hs_ifaces and str(a.get("disabled", "false")) not in ("true", "yes") and a.get("address"):
            return a["address"].split("/")[0]
    return ""


def login_names(c, mt, say, fix, hs_ifaces):
    """Every login name (login.wifi, TapTap's addresses, the box's own) answers on the router with the BOX's
    address, and the box decides where it goes (services/login_routes.py): its captive page, or TapTap's online
    page. Without the entry a phone gets ‘login.wifi's IP address could not be found’ (ERR_NAME_NOT_RESOLVED).
    The box is in the router's walled garden so a phone reaches it before logging in."""
    from . import login_routes
    dns = c.get_resource("/ip/dns/static")
    rows = list(dns.get())
    names = login_routes.sync()
    if fix:                                                 # a name nobody routes any more leaves the router
        for r in rows:
            if (r.get("comment") or "") == LOGIN_NAME and (r.get("name") or "").lower().rstrip(".") not in names:
                try:
                    dns.remove(id=r["id"])
                except Exception:                           # noqa: BLE001
                    pass
    if not names:
        return
    try:
        box = routeros.box_address(mt)
    except OSError:
        box = mt.box_address or ""
    if not box:
        say("warn", "Login addresses: the box's address is not known", ", ".join(names))
        return
    own = {(p.get("dns-name") or "").lower().rstrip(".") for p in routeros._rows(c, "/ip/hotspot/profile")} - {""}
    clash = [n for n in names if n in own]
    if clash:
        # the hotspot's own name: the router's login page (and every login form) lives there — pointing it at the
        # box would send the login itself to the box. The router answers it; its page hands off to the box.
        say("ok", "Answered by the router's hotspot itself", ", ".join(clash)
            + (" — choose ‘Box (live)’ as the customer portal so its page is the box's" if mt.portal_source != "box" else ""))
        names = [n for n in names if n not in own]
        for r in rows:
            if (r.get("comment") or "") == LOGIN_NAME and (r.get("name") or "").lower().rstrip(".") in clash and fix:
                with contextlib.suppress(Exception):
                    dns.remove(id=r["id"])
        if not names:
            return
    if fix:
        _box_before_login(c, box, say)
        _pages_before_login(c, say)
    by_name = {}
    for r in rows:
        by_name.setdefault((r.get("name") or "").lower().rstrip("."), []).append(r)
    wrong, missing = [], []
    for n in names:
        have = by_name.get(n) or []
        good = [r for r in have if r.get("address") == box and str(r.get("disabled", "false")) not in ("true", "yes")]
        if good:
            continue
        (wrong if have else missing).append(n)
        if not fix:
            continue
        try:
            for r in have:
                dns.remove(id=r["id"])
            dns.add(name=n, address=box, ttl="1m", comment=LOGIN_NAME)
        except Exception as e:                              # noqa: BLE001
            say("warn", f"Could not point {n} at the box", routeros.router_message(e))
    if not (wrong or missing):
        say("ok", "Login addresses go to the box", f"{', '.join(names)} → {box}")
    elif fix:
        say("fixed", "Login addresses go to the box again",
            f"{', '.join(wrong + missing)} → {box} (phones got ‘IP address could not be found’)")
    else:
        say("fail", "Some login addresses do not go to the box", ", ".join(wrong + missing))


def box_refs(c, mt, say, fix):
    """Every place the router names the box by address follows the box's address now (DHCP may have moved it):
    the walled garden (phones reach the box's page before login), the Shield's ‘this box manages the router’ rule,
    and the easyhotspot login's allowed address (only added to, while the box is logged in)."""
    try:
        box = routeros.box_address(mt)
    except OSError:
        return
    moved = []
    wg = c.get_resource("/ip/hotspot/walled-garden/ip")
    for r in wg.get():
        if (r.get("comment") or "") == "EasyHotSpot box" and (r.get("dst-address") or "").split("/")[0] != box:
            moved.append(f"walled garden {r.get('dst-address')}")
            if fix:
                with contextlib.suppress(Exception):
                    wg.set(id=r["id"], **{"dst-address": box})
    flt = c.get_resource("/ip/firewall/filter")
    for r in flt.get():
        if (r.get("comment") or "").endswith("this box manages the router") and r.get("src-address") \
                and r["src-address"].split("/")[0] != box:
            moved.append(f"Shield rule {r['src-address']}")
            if fix:
                with contextlib.suppress(Exception):
                    flt.set(id=r["id"], **{"src-address": box})
    users = c.get_resource("/user")
    for u in users.get():
        if u.get("name") != mt.username or not u.get("address"):
            continue
        allowed = [a.strip() for a in u["address"].split(",") if a.strip()]
        if not any(a.split("/")[0] == box for a in allowed):
            moved.append(f"login allowed from {u['address']}")
            if fix:
                with contextlib.suppress(Exception):
                    users.set(id=u["id"], address=",".join(allowed + [f"{box}/32"]))
    from . import box_dhcp
    box_dhcp.keep(c, mt, box, say, fix)
    if not moved:
        say("ok", "The router knows the box by its address now", box)
    elif fix:
        say("fixed", "The router knew the box by an old address", f"{'; '.join(moved)} → {box}")
    else:
        say("fail", "The router knows the box by an old address", f"{'; '.join(moved)} (box is {box})")


BOX_WG = f"{TAG}: login addresses (the box) before login"
PAGE_WG = f"{TAG}: a login address's web page"


def _pages_before_login(c, say):
    """The site of every login name that leads to a web page (TapTap's online sign-in …) opens before login."""
    from urllib.parse import urlsplit

    from ..models import LoginRoute
    hosts = {urlsplit(u).hostname for u in LoginRoute.objects.filter(active=True, go="url").values_list("url", flat=True)}
    hosts.discard(None)
    if not hosts:
        return
    res = c.get_resource("/ip/hotspot/walled-garden")
    have = {(r.get("dst-host") or "").lower() for r in res.get()
            if r.get("action", "allow") == "allow" and str(r.get("disabled", "false")) not in ("true", "yes")}
    for h in sorted(hosts):
        if h in have or f"*.{h}" in have:
            continue
        try:
            res.add(**{"dst-host": h, "comment": PAGE_WG})
        except Exception as e:                              # noqa: BLE001
            say("warn", f"Could not open {h} before login", routeros.router_message(e))


def _box_before_login(c, box, say):
    res = c.get_resource("/ip/hotspot/walled-garden/ip")
    rows = list(res.get())
    if any((r.get("dst-address") or "").split("/")[0] == box and r.get("action", "accept") == "accept"
           and str(r.get("disabled", "false")) not in ("true", "yes") for r in rows):
        return
    for r in rows:                                          # an old address of the box
        if (r.get("comment") or "") == BOX_WG:
            with contextlib.suppress(Exception):
                res.remove(id=r["id"])
    try:
        res.add(**{"dst-address": box, "action": "accept", "comment": BOX_WG})
    except Exception as e:                                  # noqa: BLE001
        say("warn", "Could not let phones reach the box before login", routeros.router_message(e))


STALE_QUEUE = ("TapTap traffic speed", "Managed by TapTap", "TapTap fair usage")


def stale_queues(c, mt, say, fix):
    """Per-address speed caps TapTap left on the router (fair usage, traffic speed). They follow an IP address, not a
    person: when DHCP gives that address to someone new, their phone is held at 100 kbit/s before it has even logged
    in — the login page takes half a minute and the phone says ‘no internet’. Taken off when nothing on the router
    manages them any more (TapTap's Link is gone); the box gives each login its own speed over RADIUS."""
    q = c.get_resource("/queue/simple")
    rows = [r for r in q.get() if any(t in (r.get("comment") or "") for t in STALE_QUEUE)]
    if not rows:
        return
    managed = bool([s for s in c.get_resource("/system/scheduler").get(name="taptap-link")
                    if s.get("name") == "taptap-link"])
    if managed:
        say("warn", f"{len(rows)} speed caps from TapTap on customers' addresses",
            "TapTap still manages this router (taptap-link), so they were left alone")
        return
    if not fix:
        say("fail", f"{len(rows)} old speed caps from TapTap on customers' addresses", "new phones crawl before login")
        return
    for r in rows:
        try:
            q.remove(id=r["id"])
        except Exception as e:                              # noqa: BLE001
            if "no such item" not in str(e).lower():
                raise
    say("fixed", f"{len(rows)} old speed caps from TapTap taken off",
        "they held whoever got those addresses at 100–500 kbit/s, even on the login page")


def firewall(c, mt, say, fix, hs_ifaces):
    """Does a rule of the router's own firewall stop the hotspot's customers before they log in?

    The login page and DNS are the router itself (input chain). MikroTik's default firewall drops input from every
    interface that is not in the LAN interface list — a hotspot bridge made after it is not in that list, and its
    customers never get the page. Put right: the hotspot's interface joins LAN. Any other input rule that drops or
    rejects everything coming from the hotspot's interface is reported with its number."""
    hs_ifaces = {i for i in hs_ifaces if i}
    if not hs_ifaces:
        return
    rules = [r for r in c.get_resource("/ip/firewall/filter").get()
             if str(r.get("dynamic", "false")) not in ("true", "yes") and str(r.get("disabled", "false")) not in ("true", "yes")]
    members = {}
    for m in routeros._rows(c, "/interface/list/member"):
        members.setdefault(m.get("list"), set()).add(m.get("interface"))
    # a bridge port inside a list counts for the bridge too only if the bridge itself is listed: keep it simple

    def in_list(iface, lst):
        return iface in members.get(lst, set())

    blocking, not_lan = [], set()
    for i, r in enumerate(rules):
        if r.get("chain") != "input" or r.get("action") not in ("drop", "reject"):
            continue
        if any(r.get(k) for k in ("src-address", "src-address-list", "protocol", "dst-port", "connection-state",
                                  "hotspot", "src-mac-address", "connection-nat-state")):
            continue                                       # narrow: not "everything from there"
        iface, ilist = r.get("in-interface") or "", r.get("in-interface-list") or ""
        hit = set()
        for h in hs_ifaces:
            if iface:
                if (iface.startswith("!") and iface[1:] != h) or iface == h:
                    hit.add(h)
            elif ilist:
                neg, lst = ilist.startswith("!"), ilist.lstrip("!")
                if neg and not in_list(h, lst):
                    hit.add(h)
                    if lst == "LAN":
                        not_lan.add(h)
                elif not neg and in_list(h, lst):
                    hit.add(h)
            else:
                hit.add(h)
        if hit:
            blocking.append((i, r, hit))
    if not blocking:
        say("ok", "The router's firewall lets the hotspot's customers reach the login page")
        return
    if not_lan and fix:
        mem = c.get_resource("/interface/list/member")
        for h in sorted(not_lan):
            mem.add(list="LAN", interface=h, comment=f"{TAG}: the hotspot's customers reach the login page")
        say("fixed", "The hotspot was outside the router's LAN — its customers could not reach the login page",
            f"{', '.join(sorted(not_lan))} added to the LAN interface list (the default firewall drops input from "
            "everything not in LAN)")
        blocking = [(i, r, h - not_lan) for i, r, h in blocking if h - not_lan]
    for i, r, hit in blocking:
        say("warn", f"Firewall rule {r.get('id', i)} may stop the hotspot's customers",
            f"chain=input action={r.get('action')}"
            + (f" in-interface={r.get('in-interface')}" if r.get("in-interface") else "")
            + (f" in-interface-list={r.get('in-interface-list')}" if r.get("in-interface-list") else "")
            + (f" — {r.get('comment')}" if r.get("comment") else "")
            + f" — it drops what {', '.join(sorted(hit))} sends to the router (the login page and DNS live there)")


def _on(row):
    return str(row.get("disabled", "false")) not in ("true", "yes")


def check(mt, step=None, fix=True):
    step = step or (lambda name: None)
    out = []

    def say(state, title, detail=""):
        out.append({"state": state, "title": title, "detail": detail})
        step(("✓ " if state == "ok" else "⚠ " if state == "warn" else "✗ " if state == "fail" else "✔ ") + title)
        if detail and hasattr(step, "note"):
            step.note(detail)

    with routeros.api(mt, timeout=20) as c:
        m = routeros.read_menus(c, MENUS)
        servers = [s for s in m["/ip/hotspot"] if not mt.hotspot_profile or s.get("profile") == mt.hotspot_profile]
        on = [s for s in servers if _on(s)]
        ifaces = {i.get("name"): i for i in m["/interface"]}
        if not servers:
            say("fail", "No hotspot server on the router",
                "IP › Hotspot › Hotspot Setup on the router's Wi-Fi/LAN bridge first — without it nothing asks phones to log in.")
            return out
        if not on:
            say("fail", "The hotspot server is switched off",
                f"{', '.join(s.get('name', '?') for s in servers)} — switch it on in IP › Hotspot (Servers).")
        else:
            bad = [s for s in on if str((ifaces.get(s.get("interface")) or {}).get("running", "true")) == "false"]
            say("warn" if bad else "ok", "Hotspot server on",
                ", ".join(f"{s.get('name')} on {s.get('interface')}" for s in on)
                + (f" — {', '.join(s.get('interface') for s in bad)} has no link" if bad else ""))
        hs_ifaces = {s.get("interface") for s in on}
        dhcp = [d for d in m["/ip/dhcp-server"] if d.get("interface") in hs_ifaces and _on(d)]
        if hs_ifaces and not dhcp:
            say("fail", "No DHCP server for the hotspot's customers",
                f"Phones on {', '.join(sorted(hs_ifaces))} get no address — IP › DHCP Server on that interface.")
        elif dhcp:
            say("ok", "Customers get addresses", ", ".join(f"{d.get('name')} ({d.get('address-pool')})" for d in dhcp))

        # DNS: the hotspot answers its customers' DNS itself; without it the phone never asks for the page
        dns = (m["/ip/dns"] or [{}])[0]
        if str(dns.get("allow-remote-requests", "false")) not in ("true", "yes"):
            if fix:
                c.get_resource("/ip/dns").set(**{"allow-remote-requests": "yes"})
                say("fixed", "The router's DNS now answers the customers", "allow-remote-requests was off")
            else:
                say("fail", "The router's DNS does not answer the customers", "IP › DNS › Allow Remote Requests")
        servers_dns = [x for x in (dns.get("servers") or "").split(",") + (dns.get("dynamic-servers") or "").split(",")
                       if x.strip()]
        if not servers_dns:
            if fix:
                c.get_resource("/ip/dns").set(servers="1.1.1.1,8.8.8.8")
                say("fixed", "The router had no DNS server", "now 1.1.1.1 and 8.8.8.8")
            else:
                say("fail", "The router has no DNS server", "IP › DNS › Servers")

        # the router itself on the internet, and resolving names — by the router's own ping (a name it pings is a
        # name it resolved). No script on the router: on a router with thousands of scripts (Mikhmon) adding and
        # finding one took longer than the box waits.
        try:
            host, got = ping(c, "connectivitycheck.gstatic.com", 1)
            if host:
                say("ok", "The router resolves names", f"connectivitycheck.gstatic.com → {host}")
            else:
                say("fail", "The router cannot resolve names",
                    "Phones see ‘connected, no internet’ and never get the login page. Check the router's internet "
                    "line (IP › Routes default route, its WAN) and IP › DNS servers.")
        except Exception as e:                            # noqa: BLE001 — one slow answer never stops the check
            say("warn", "Could not ask the router to resolve a name", routeros.router_message(e))
        try:
            _, got = ping(c, "1.1.1.1", 3)
            if got:
                say("ok", "The router reaches the internet", f"{got} of 3 pings to 1.1.1.1 answered")
            else:
                say("fail", "The router does not reach the internet",
                    "no answer from 1.1.1.1 — its WAN line or default route")
        except Exception as e:                            # noqa: BLE001
            say("warn", "Could not ask the router to ping", routeros.router_message(e))

        # the login page in every hotspot folder
        profs = {p.get("name"): p for p in m["/ip/hotspot/profile"]}
        dirs = sorted({(profs.get(s.get("profile")) or {}).get("html-directory-override")
                       or (profs.get(s.get("profile")) or {}).get("html-directory") or "hotspot" for s in on or servers})
        files = c.get_resource("/file")
        missing = []
        for d in dirs:
            d = d.strip("/")
            rows = [f for f in files.get(name=f"{d}/login.html") if f.get("name") == f"{d}/login.html"]
            if not rows or str(rows[0].get("size", "1")) in ("0", "0 B"):
                missing.append(d)
        if missing:
            if fix:
                try:
                    if mt.portal_source in ("box", "copy"):
                        from . import portal
                        portal.push(mt, reason="the login page was missing")
                        say("fixed", "The login page was missing — sent again", ", ".join(missing))
                    else:
                        hs = c.get_resource("/ip/hotspot")
                        for s in on or servers:
                            hs.call("reset-html", {"numbers": s.get("name")})
                        say("fixed", "The login page was missing — MikroTik's own put back", ", ".join(missing))
                except Exception as e:                     # noqa: BLE001
                    say("fail", "The login page is missing", f"{', '.join(missing)}: {e}")
            else:
                say("fail", "The login page is missing", ", ".join(missing))
        else:
            say("ok", "Login page in the hotspot folder", ", ".join(dirs))

        # speed caps left on customers' addresses: a new phone given that address crawls before it logs in
        stale_queues(c, mt, say, fix)

        # the router's own firewall must not stop the hotspot's customers reaching the router (its login page, DNS)
        firewall(c, mt, say, fix, hs_ifaces)

        # the login page opens by itself the moment a phone joins
        popup(c, mt, say, fix)

        # the box's address everywhere the router names it
        try:
            box_refs(c, mt, say, fix)
        except Exception as e:                            # noqa: BLE001
            say("warn", "Could not check where the router finds the box", routeros.router_message(e))

        # no other DHCP server answers the customers (a router plugged into a hotspot port, an ISP cable in the wrong port)
        try:
            from . import dhcp_watch
            w = dhcp_watch.scan(mt, fix=fix, say=say)
            for r in w["rogues"]:
                say("fixed" if fix else "fail", "Another DHCP server on the customers' network",
                    f"{r['mac']}{' (' + r['vendor'] + ')' if r['vendor'] else ''} on {r['port']}"
                    f"{', address ' + r['ip'] if r['ip'] else ''} — its answers are "
                    f"{'blocked' if fix else 'reaching phones'}; unplug it or switch its DHCP off")
            if not w["rogues"]:
                say("ok", "No other DHCP server on the customers' network",
                    "DHCP snooping on " + ", ".join(w["guarded"]) if w["guarded"] else "")
        except Exception as e:                            # noqa: BLE001
            say("warn", "Could not look for other DHCP servers", routeros.router_message(e))

        # TapTap sees the router's hotspot through the box
        try:
            remember_hotspot(mt, servers, m["/ip/hotspot/profile"], routeros._rows(c, "/ip/address"))
        except Exception as e:                            # noqa: BLE001
            log.info("hotspot view of %s: %s", mt.name, e)

        # the short names customers type (login.wifi …) answer with the hotspot's address
        try:
            login_names(c, mt, say, fix, hs_ifaces)
        except Exception as e:                            # noqa: BLE001
            say("warn", "Could not check the login addresses", routeros.router_message(e))

        # what logins need from the box
        prof_on = [profs.get(s.get("profile")) or {} for s in on]
        if any(str(p.get("use-radius", "false")) in ("true", "yes") for p in prof_on):
            rad = [r for r in routeros._rows(c, "/radius") if (r.get("comment") or "").startswith(TAG)]
            try:
                box = routeros.box_address(mt)               # where the box is now (DHCP may have moved it)
            except OSError:
                box = mt.box_address or ""
            servers = (mt.setup or {}).get("radius_servers") or []
            if not rad:
                say("fail", "The hotspot uses RADIUS but the box is not one of its servers", "Connect again")
            elif box and rad[0].get("address") != box and len(servers) <= 1:
                # every login — and every phone coming back with a cookie — waits for an answer from an address
                # that is gone: the phone's own "is there internet?" check times out first, so it says
                # "connected, no internet" and never shows the login page
                if fix:
                    res = c.get_resource("/radius")
                    for r in rad:
                        res.set(id=r["id"], address=box)
                    from . import locate
                    try:
                        locate.sync_firewall()
                    except Exception:                         # noqa: BLE001
                        pass
                    say("fixed", "RADIUS pointed at an old address of the box — now the box's",
                        f"{rad[0].get('address')} → {box}. Phones were waiting for an answer that never came "
                        "(their ‘is there internet?’ check gave up first).")
                else:
                    say("fail", "RADIUS points at an old address of the box", f"{rad[0].get('address')} instead of {box}")
            else:
                say("ok", "Logins are checked by the box", rad[0].get("address", ""))
    return out


# ───────────────────────────────────────────── the RADIUS path, end to end
def radius_test(mt, step=None, code=""):
    """Everything between a customer typing a code and the router letting them in:
      1. the box's RADIUS service answers (a real packet to the running service),
      2. the box's firewall lets this router's RADIUS in,
      3. the router sends RADIUS to the box's current address, its hotspot asks RADIUS, and what the router itself
         counted (asked / accepted / refused / timed out — the router's own numbers),
      4. the router reaches the box (its own ping),
      5. what the box answered lately (its log),
      6. a code, if one is given: the box's answer for it as the router would get it (nothing is started).
    → [{"state", "title", "detail"}]; RADIUS at an old address of the box is put right on the spot."""
    from django.utils import timezone

    from . import doctor, locate
    from ..models import RadiusEvent
    step = step or (lambda name: None)
    out = []

    def say(state, title, detail=""):
        out.append({"state": state, "title": title, "detail": detail})
        step(("✓ " if state in ("ok", "info") else "⚠ " if state == "warn" else "✗ " if state == "fail" else "✔ ") + title)
        if detail and hasattr(step, "note"):
            step.note(detail)

    def relay(items):
        for x in items:
            say(x["state"], x["title"], x.get("detail") or "")

    tmp = []
    doctor.radius_service(tmp)
    relay(tmp)
    try:
        r = locate.sync_firewall(force=True)
        say("ok" if r in ("ok", "unchanged") else "warn", "The box's firewall lets this router's RADIUS in",
            f"{mt.host}" + ("" if r in ("ok", "unchanged") else f" — {r}"))
    except Exception as e:                                # noqa: BLE001
        say("warn", "The box's firewall could not be updated", str(e)[:200])
    try:
        box = routeros.box_address(mt)
    except OSError:
        box = mt.box_address or ""
    with routeros.api(mt, timeout=20) as c:
        rad = [r for r in routeros._rows(c, "/radius") if (r.get("comment") or "").startswith(TAG)]
        servers = (mt.setup or {}).get("radius_servers") or []
        if rad and box and rad[0].get("address") != box and len(servers) <= 1:
            res = c.get_resource("/radius")
            for r in rad:
                res.set(id=r["id"], address=box)
            say("fixed", "RADIUS pointed at an old address of the box — now the box's", f"{rad[0].get('address')} → {box}")
        tmp = []
        doctor._radius(tmp, c, mt)
        relay(tmp)
        if box:
            try:
                _, got = ping(c, box, 3)
                say("ok" if got else "fail", f"The router reaches the box at {box}" if got else
                    f"The router cannot reach the box at {box}",
                    f"{got} of 3 pings answered" if got else "check the cable or Wi-Fi between them, and the box's address")
            except Exception as e:                        # noqa: BLE001
                say("warn", "Could not ask the router to ping the box", routeros.router_message(e))
        here = []                                         # the code as a user of the router's own
        if (code or "").strip():
            with contextlib.suppress(Exception):
                want = code.strip()
                here = [u for u in routeros._rows(c, "/ip/hotspot/user") if (u.get("name") or "").upper() == want.upper()]
    since = timezone.now() - timezone.timedelta(minutes=30)
    ev = list(RadiusEvent.objects.filter(router=mt, kind="auth", created__gte=since).order_by("-created")[:200])
    ok, bad = [e for e in ev if e.ok], [e for e in ev if not e.ok]
    if not ev:
        say("warn", "No login reached the box in the last 30 minutes",
            "If people tried, their router did not ask the box (see the router's numbers above)")
    else:
        why = {}
        for e in bad:
            why[e.detail[:80]] = why.get(e.detail[:80], 0) + 1
        say("ok" if ok else "warn", f"Last 30 minutes: {len(ok)} login(s) let in, {len(bad)} refused",
            "; ".join(f"{n}× {d}" for d, n in sorted(why.items(), key=lambda x: -x[1])[:4]))
    code = (code or "").strip()
    if code:
        allowed, d = doctor._dry_run(mt, code)
        if allowed:
            secs = d.get("seconds")
            say("ok", f"The box lets {code} in", f"{d.get('label', '')}"
                + (f", {int(secs) // 3600} h {int(secs) % 3600 // 60} min left" if secs else ", no time limit"))
        else:
            why = str(d)
            if here:
                u = here[0]
                copy = " (a TapTap copy)" if re.search(r"\(twin\)\s*$", u.get("comment") or "") else ""
                off = (u.get("disabled") or "") in ("true", "yes")
                why += (f" {mt.name} has {code} as a user of its own{copy}, switched off: nobody gets in with it there "
                        "until the box knows it." if off else
                        f" {mt.name} has {code} as a user of its own{copy}: it lets it in there without asking the box.")
            if "not valid" in why and copy_hint(here):
                why += " If it is a TapTap voucher, TapTap has not sent it to the box yet."
            say("fail", f"The box refuses {code}", why)
    return out


def copy_hint(here):
    """A refused code that the router only has as a TapTap copy, or not at all: it may be on its way from TapTap."""
    return not here or bool(re.search(r"\(twin\)\s*$", here[0].get("comment") or ""))
