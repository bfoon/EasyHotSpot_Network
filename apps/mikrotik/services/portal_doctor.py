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


# what phones ask to find out whether they are behind a login page: if the router lets these through before login,
# the phone thinks it has internet and never opens the page
PROBES = ("connectivitycheck.gstatic.com", "connectivitycheck.android.com", "clients3.google.com", "clients1.google.com",
          "www.google.com/generate_204", "captive.apple.com", "www.apple.com/library/test", "www.msftconnecttest.com",
          "www.msftncsi.com", "msftconnecttest.com", "detectportal.firefox.com", "nmcheck.gnome.org",
          "network-test.debian.org", "connectivity-check.ubuntu.com", "cp.cloudflare.com",
          "connect.rom.miui.com", "connectivitycheck.platform.hicloud.com", "www.qualcomm.cn")
POPUP_TAG = f"{TAG}: login page opens by itself"


def _probe_host(h):
    h = (h or "").strip().lower().lstrip("*").lstrip(".").split(":")[0]
    return any(h == p or h == p.split("/")[0] or (h and p.split("/")[0].endswith("." + h)) for p in PROBES)


def popup(c, mt, say, fix=True):
    """Phones open the login page the moment they join:
    * the walled garden must not let their "is there internet?" checks through (a phone that gets its answer thinks
      it is online and shows no page — some portal templates add these hosts);
    * private DNS (DNS over TLS/QUIC, port 853) is refused at once before login, so Android falls back to the
      router's DNS straight away instead of saying "no internet" and waiting;
    * logins work from the page the phone opens (http-chap and http-pap)."""
    removed = []
    for path in ("/ip/hotspot/walled-garden", "/ip/hotspot/walled-garden/ip"):
        res = c.get_resource(path)
        for w in res.get():
            host = w.get("dst-host") or w.get("server") or ""
            if host and (w.get("action") or "allow") in ("allow", "accept") and _probe_host(host):
                removed.append((path, dict(w)))
                if fix:
                    res.remove(id=w["id"])
    if removed:
        names = ", ".join(sorted({w.get("dst-host") for _, w in removed}))
        if fix:
            setup = dict(mt.setup or {})
            setup.setdefault("popup_removed", [])
            setup["popup_removed"] = (setup["popup_removed"] + [[p, {k: v for k, v in w.items() if k != "id"}]
                                                                for p, w in removed])[-50:]
            type(mt).objects.filter(pk=mt.pk).update(setup=setup)
            mt.setup = setup
            say("fixed", "Phones' ‘is there internet?’ checks were let through before login — not any more",
                f"{names} (taken out of the walled garden: phones thought they were online and opened no page)")
        else:
            say("fail", "Phones' ‘is there internet?’ checks are let through before login", names)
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
    if not removed:
        say("ok", "Phones' ‘is there internet?’ checks meet the login page")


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
