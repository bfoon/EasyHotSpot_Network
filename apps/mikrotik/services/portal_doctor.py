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
import logging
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
