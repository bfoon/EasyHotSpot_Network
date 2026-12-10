"""Router security check: what an attacker would find on this MikroTik, and one-click fixes from the box.

check(mt)       reads the router (one API session) → findings with a 0–100 score; saved on mt.security
fix(mt, key)    re-reads the router, applies that finding's fix, remembers what it changed (RouterChange)
fix_safe(mt)    every fix marked safe: none of them can cut the box or the owner off
undo(change)    puts the router back as it was before a fix

A fix is a short list of plain RouterOS operations (set / add / disable …), shown as CLI lines before it runs.
Restrictions always include this box's address, so the box never locks itself out of the router.
"""
import contextlib
import ipaddress
import json
import logging
import re
import types
from pathlib import Path

from django.utils import timezone

from .routeros import RouterError, api, router_message

log = logging.getLogger("ehs.mikrotik")
TAG = "EHS Secure"
DATA = Path(__file__).resolve().parent.parent / "data" / "routeros-advisories.json"
WEIGHT = {1: 30, 2: 15, 3: 7, 4: 3, 5: 0}
SEV = {1: "critical", 2: "high", 3: "medium", 4: "low", 5: "info"}

PATHS = ("/system/resource", "/system/routerboard", "/system/identity", "/system/package", "/user", "/user/settings",
         "/ip/service", "/ip/socks", "/ip/proxy", "/ip/upnp", "/ip/dns", "/ip/dns/static", "/snmp", "/snmp/community",
         "/tool/mac-server", "/tool/mac-server/mac-winbox", "/ip/neighbor/discovery-settings", "/tool/bandwidth-server",
         "/tool/romon", "/ip/ssh", "/system/scheduler", "/system/script", "/ip/firewall/filter", "/ip/firewall/nat",
         "/ip/address", "/interface/list", "/interface/list/member", "/ip/settings", "/ip/cloud", "/ip/route")
POPULAR = ("google.", "gstatic.", "facebook.", "fbcdn.", "whatsapp.", "instagram.", "apple.", "icloud.", "microsoft.",
           "windowsupdate.", "live.com", "office.", "youtube.", "mikrotik.com", "paypal.", "wave.", "orange-money",
           "afrimoney", "qmoney", "gmail.", "yahoo.", "tiktok.", "netflix.", "amazon.", "bank")
SUSPICIOUS = [(re.compile(r"/tool\s+fetch[^\n]*(https?|ftp|tftp)://", re.I), "downloads from the internet"),
              (re.compile(r"/import\b", re.I), "runs downloaded scripts"),
              (re.compile(r"/ip\s+socks|/ip\s+proxy", re.I), "turns on a proxy"),
              (re.compile(r"/user\s+add|/user\s+set", re.I), "creates or changes users"),
              (re.compile(r"/system\s+reset|/file\s+remove|/log\s+(print|remove)|/system\s+logging\s+remove", re.I),
               "hides its traces"),
              (re.compile(r"dst-nat[^\n]*to-addresses", re.I), "redirects traffic"),
              (re.compile(r"[A-Za-z0-9+/]{120,}={0,2}"), "carries a long encoded blob"),
              (re.compile(r"coinhive|cryptonight|xmrig|stratum\+tcp|monero", re.I), "mines cryptocurrency")]
OURS = re.compile(r"easyhotspot|ehs[ -:_]", re.I)


# ---------------------------------------------------------------------- versions and advisories
def version(s):
    """'7.16.1 (stable)' → (7, 16, 1); '6.49' → (6, 49, 0); nothing usable → None."""
    m = re.match(r"\s*(\d+)\.(\d+)(?:\.(\d+))?", str(s or ""))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def fixed_in(v, fixes):
    """True if version v carries the fix: its own branch (major.minor) is at or past that branch's fix, or it is
    newer than every fixed release."""
    fx = sorted(version(f) for f in fixes)
    same = [f for f in fx if f[:2] == v[:2]]
    if same:
        return v >= same[0]
    return v > fx[-1]


def advisories():
    try:
        return json.loads(DATA.read_text())
    except (OSError, ValueError):
        return {"advisories": [], "checked": ""}


def affecting(v):
    """The advisories that apply to RouterOS version v (a tuple)."""
    out = []
    for a in advisories()["advisories"]:
        if v[0] not in a.get("majors", (6, 7)):
            continue
        if a.get("from") and v < version(a["from"]):
            continue
        if not fixed_in(v, a["fixed"]):
            out.append(a)
    return out


def upgrade_to(v, fixes_needed):
    """The release to aim for: the newest fix in this router's major version among the advisories."""
    best = None
    for a in fixes_needed:
        for f in a["fixed"]:
            fv = version(f)
            if fv[0] == v[0] and (best is None or fv > best):
                best = fv
    return ".".join(map(str, best)) if best else ""


# ---------------------------------------------------------------------- reading the router
def _b(v):
    return str(v).lower() in ("true", "yes", "1")


def gather(conn):
    s = {}
    for p in PATHS:
        try:
            s[p] = list(conn.get_resource(p).get())
        except Exception as e:                     # this RouterOS (or simulator) has no such menu
            log.debug("audit: %s not readable: %s", p, e)
            s[p] = None
    return s


def _one(s, path):
    rows = s.get(path) or []
    return rows[0] if rows else {}


def _lans(s, wan):
    out = []
    for a in s.get("/ip/address") or []:
        if a.get("interface") == wan or _b(a.get("disabled")) or _b(a.get("dynamic")):
            continue
        with contextlib.suppress(ValueError):
            out.append(str(ipaddress.ip_interface(a.get("address", "")).network))
    return list(dict.fromkeys(out))


def _lan_list(s, wan):
    """An interface list that holds the LAN side (MikroTik's default config has "LAN")."""
    names = {r.get("name") for r in s.get("/interface/list") or []}
    if "LAN" in names:
        return "LAN"
    return ""


def _input_closed(s, wan):
    """Does the router drop what comes in from the internet (default config, our Shield pack, or its own rule)?"""
    for r in s.get("/ip/firewall/filter") or []:
        if r.get("chain") != "input" or r.get("action") not in ("drop", "reject") or _b(r.get("disabled")):
            continue
        if any(r.get(k) for k in ("protocol", "dst-port", "src-address", "src-address-list", "connection-state")) \
                and "EHS Shield: close the router's own services" not in (r.get("comment") or ""):
            continue
        if r.get("in-interface") == wan or r.get("in-interface-list") in ("WAN", "!LAN") \
                or "EHS Shield: close the router's own services" in (r.get("comment") or ""):
            return True
    return False


def _service_open(svc, ctx):
    """'off' · 'lan' (only from inside) · 'internet'"""
    if not svc or _b(svc.get("disabled")):
        return "off"
    addr = [a.strip() for a in (svc.get("address") or "").split(",") if a.strip()]
    if addr:
        try:
            if all(ipaddress.ip_network(a, strict=False).is_private for a in addr):
                return "lan"
        except ValueError:
            pass
    return "lan" if ctx["closed"] else "internet"


# ---------------------------------------------------------------------- the checks
def _ops_cli(ops):
    """The operations as RouterOS terminal lines, for the preview and for doing it by hand."""
    lines = []
    for o in ops:
        menu = o["path"].replace("/", " ").strip()
        args = " ".join(f'{k}={json.dumps(v) if (" " in str(v) or not str(v)) else v}' for k, v in o.get("args", {}).items())
        if o["op"] == "set":
            target = f" [find {o['find']}]" if o.get("find") else ""
            lines.append(f"/{menu} set{target} {args}".rstrip())
        elif o["op"] == "add":
            lines.append(f"/{menu} add {args}" + (" place-before=0" if o.get("top") else ""))
        elif o["op"] == "remove":
            lines.append(f"/{menu} remove [find {o.get('find', '')}]")
        elif o["op"] == "call":
            lines.append(f"/{menu} {o['cmd']} {args}".rstrip())
    return lines


def _finding(key, sev, title, detail, ops=None, label="", safe=True, category="exposure", inputs=None, steps=None,
             undo=True, risk="", refs=None):
    ops = ops or []
    return {"key": key, "severity": sev, "level": SEV[sev], "title": title, "detail": detail, "ops": ops,
            "cli": _ops_cli(ops), "fix_label": label if ops else "", "safe": bool(safe and ops and not inputs),
            "category": category, "inputs": inputs or [], "steps": steps or [], "undo": undo, "risk": risk,
            "refs": refs or []}


def checks(mt, s):
    out = []
    res = _one(s, "/system/resource")
    v = version(res.get("version") or mt.version)
    wan = mt.wan_interface or ""
    if not wan:
        with contextlib.suppress(Exception):
            from .protect import wan_of
            wan = wan_of(types.SimpleNamespace(get_resource=lambda p: _Static(s, p)), mt)
    ctx = {"wan": wan, "closed": _input_closed(s, wan), "lans": _lans(s, wan), "lan_list": _lan_list(s, wan)}
    box = f"{mt.box_address}/32" if mt.box_address else ""
    allow = ",".join(dict.fromkeys(([box] if box else []) + ctx["lans"])) or ""
    services = {r.get("name"): r for r in s.get("/ip/service") or []}

    # 1. the router's own firewall
    if not ctx["closed"]:
        out.append(_finding(
            "firewall_open", 1, "The router itself is open to the internet",
            f"No rule on {wan or 'the internet side'} drops connections to the router. Anyone can try its login pages, "
            "Winbox, SSH and DNS — attackers' scanners find a MikroTik within minutes.",
            [{"op": "shield", "path": "/ip/firewall/filter"}], "Turn on the router's protection pack",
            category="exposure",
            steps=["Turn on Protection for this router (MikroTik › this router › Protection) — it closes the router's "
                   "own services from the internet and drops floods and scanners."]))

    # 2. RouterOS version against known holes
    if v:
        hit = affecting(v)
        if hit:
            rows, worst = [], 5
            said = {"off": "service off here", "lan": "reachable from your LAN only",
                    "internet": "reachable from the internet", "login": "needs a login"}
            for a in hit:
                sev = a["severity"]
                where = _exposure(a, services, s, ctx)
                if where == "off":
                    sev = min(5, sev + 2)
                elif where == "lan":
                    sev = min(5, sev + 1)
                worst = min(worst, sev)
                rows.append(f"{a['id']}{' (exploited)' if a.get('exploited') else ''} — {a['title']} [{said[where]}]")
            target = upgrade_to(v, hit)
            out.append(_finding(
                "routeros_version", worst,
                f"RouterOS {'.'.join(map(str, v))} has {len(hit)} known security hole{'s' if len(hit) != 1 else ''}",
                "Known to this box as of " + advisories().get("checked", "") + ":\n" + "\n".join(rows) +
                (f"\nUpgrade to {target} or newer." if target else ""),
                [{"op": "call", "path": "/system/package/update", "cmd": "check-for-updates"},
                 {"op": "call", "path": "/system/package/update", "cmd": "install"}],
                "Upgrade RouterOS (the router restarts)", safe=False, category="update", undo=False,
                risk="The router downloads the new RouterOS and restarts: customers are offline for 1–3 minutes.",
                refs=[a["id"] for a in hit],
                steps=["Make a backup (System › Backup on the router).", f"Upgrade to {target or 'the latest stable'}: "
                       "System › Packages › Check for updates › Download & install.",
                       "Afterwards press Check again here."]))

    # 3. the factory user
    users = s.get("/user") or []
    admin = next((u for u in users if u.get("name") == "admin" and not _b(u.get("disabled"))), None)
    if admin and mt.username != "admin":
        out.append(_finding(
            "admin_user", 4, "The user \"admin\" still exists",
            "It is the first name every password-guessing bot tries. A different name makes their guesses useless.",
            category="access", steps=["Create your own full user with a strong password, sign in with it, then "
                                      "disable \"admin\" (System › Users)."]))
    if s.get("_admin_empty"):
        out.append(_finding(
            "admin_no_password", 1, "\"admin\" has no password",
            "Anyone on the network — or the internet, if the router is open — can sign in as admin.",
            [{"op": "set", "path": "/user", "id": s["_admin_empty"], "find": "name=admin", "args": {"password": "{password}"}}],
            "Set a password", category="access", undo=False,
            inputs=[{"name": "password", "label": "New password for admin", "type": "password", "min": 10}]))
    full = [u for u in users if u.get("group") == "full" and u.get("name") not in (mt.username, "admin")
            and not _b(u.get("disabled"))]
    if full:
        out.append(_finding(
            "other_full_users", 4, f"{len(full)} other user{'s' if len(full) != 1 else ''} with full rights",
            "Check that you know each one: " + ", ".join(
                f"{u.get('name')} (last login {u.get('last-logged-in') or 'never'})" for u in full) +
            ". Attackers who got in often leave a user behind.",
            [{"op": "set", "path": "/user", "id": u["id"], "find": f"name={u.get('name')}", "args": {"disabled": "yes"}}
             for u in full], "Disable them", safe=False, category="access"))
    us = _one(s, "/user/settings")
    if us and str(us.get("minimum-password-length", "")).isdigit() and int(us["minimum-password-length"]) < 8:
        out.append(_finding(
            "password_policy", 5, "Short passwords are allowed",
            "RouterOS accepts passwords of any length. From now on, ask for at least 10 characters.",
            [{"op": "set", "path": "/user/settings", "args": {"minimum-password-length": "10"}}],
            "Require 10 characters", category="access"))

    # 4. management services
    if services.get("telnet") and not _b(services["telnet"].get("disabled")):
        out.append(_finding(
            "svc_telnet", 2, "Telnet is on",
            "Telnet sends passwords in clear text and is the favourite door of IoT botnets (Mirai and friends).",
            [{"op": "set", "path": "/ip/service", "id": services["telnet"]["id"], "find": "name=telnet",
              "args": {"disabled": "yes"}}], "Turn Telnet off", category="services"))
    for name, sev, why in (("ftp", 3, "FTP sends passwords in clear text."),
                           ("www", 2, "WebFig over plain HTTP; WebFig had a critical hole in 2026 (CVE-2026-84411)."),
                           ("www-ssl", 3, "WebFig over HTTPS."),
                           ("api", 3, "The API (this box uses it)."),
                           ("api-ssl", 3, "The API over TLS."),
                           ("winbox", 2, "Winbox — the most attacked MikroTik service."),
                           ("ssh", 2, "SSH — attacked in 2026 (\"MikroTrick\", CVE-2026-67279).")):
        svc = services.get(name)
        if _service_open(svc, ctx) != "internet" or not allow:
            continue
        out.append(_finding(
            f"svc_{name}", sev, f"{name} can be reached from the internet",
            f"{why} Allowed from now on: {allow.replace(',', ', ')} (this box and your LANs).",
            [{"op": "set", "path": "/ip/service", "id": svc["id"], "find": f"name={name}", "args": {"address": allow}}],
            f"Allow {name} from the LAN only", category="services"))

    # 5. layer-2 doors and discovery
    lan_list = ctx["lan_list"]
    for path, key, what in (("/tool/mac-server", "mac_telnet", "MAC-Telnet"), ("/tool/mac-server/mac-winbox", "mac_winbox",
                                                                                  "MAC-Winbox")):
        row = _one(s, path)
        if row and row.get("allowed-interface-list", "all") in ("all", "") and lan_list:
            out.append(_finding(
                key, 3, f"{what} answers on every port",
                f"{what} lets anyone on the same cable or ISP segment reach the router without an IP address.",
                [{"op": "set", "path": path, "args": {"allowed-interface-list": lan_list}}],
                f"{what} on {lan_list} only", category="services"))
    disc = _one(s, "/ip/neighbor/discovery-settings")
    if disc and disc.get("discover-interface-list", "all") in ("all", "") and lan_list:
        out.append(_finding(
            "discovery", 4, "The router announces itself on every port",
            "Neighbour discovery tells the ISP segment its model, version and identity — a shopping list for attackers.",
            [{"op": "set", "path": "/ip/neighbor/discovery-settings", "args": {"discover-interface-list": lan_list}}],
            f"Discovery on {lan_list} only", category="services"))

    # 6. open resolver, proxies, UPnP, SNMP, bandwidth test, RoMON, SSH crypto
    dns = _one(s, "/ip/dns")
    if dns and _b(dns.get("allow-remote-requests")) and not ctx["closed"] and wan:
        out.append(_finding(
            "dns_open", 2, "The router is an open DNS server on the internet",
            "Attackers use open resolvers to flood others (DNS amplification) — your line pays for it and your address "
            "gets blacklisted. Customers keep their DNS: only the internet side is closed.",
            [{"op": "add", "path": "/ip/firewall/filter", "top": True,
              "args": {"chain": "input", "in-interface": wan, "protocol": "udp", "dst-port": "53", "action": "drop",
                       "comment": f"{TAG}: no DNS from the internet"}},
             {"op": "add", "path": "/ip/firewall/filter", "top": True,
              "args": {"chain": "input", "in-interface": wan, "protocol": "tcp", "dst-port": "53", "action": "drop",
                       "comment": f"{TAG}: no DNS from the internet (tcp)"}}],
            "Close DNS on the internet side", category="exposure"))
    socks = _one(s, "/ip/socks")
    if socks and _b(socks.get("enabled")):
        out.append(_finding(
            "socks_on", 1, "SOCKS proxy is on — a typical sign of a hacked router",
            f"SOCKS (port {socks.get('port', '1080')}) lets others send their traffic through your line. Botnets such as "
            "Meris switched it on in hacked MikroTiks. Turn it off, then check users, scheduler and scripts below.",
            [{"op": "set", "path": "/ip/socks", "args": {"enabled": "no"}}], "Turn SOCKS off", category="compromise"))
    proxy = _one(s, "/ip/proxy")
    if proxy and _b(proxy.get("enabled")):
        out.append(_finding(
            "proxy_on", 2, "The web proxy is on",
            "In 2018 hundreds of thousands of hacked MikroTiks used it to inject crypto-miners into customers' pages. "
            "Leave it on only if you set it up yourself.",
            [{"op": "set", "path": "/ip/proxy", "args": {"enabled": "no"}}], "Turn the web proxy off", safe=False,
            category="compromise"))
    upnp = _one(s, "/ip/upnp")
    if upnp and _b(upnp.get("enabled")):
        out.append(_finding(
            "upnp_on", 3, "UPnP is on",
            "Any customer's device (or the malware on it) can open ports from the internet to itself.",
            [{"op": "set", "path": "/ip/upnp", "args": {"enabled": "no"}}], "Turn UPnP off", category="services"))
    snmp = _one(s, "/snmp")
    if snmp and _b(snmp.get("enabled")):
        pub = [c for c in s.get("/snmp/community") or [] if c.get("name") == "public"
               and (c.get("addresses") or "0.0.0.0/0") in ("0.0.0.0/0", "::/0", "")]
        if pub and allow:
            out.append(_finding(
                "snmp_public", 3, "SNMP answers anyone with the community \"public\"",
                "It hands out the router's configuration details; SNMP on RouterOS 7.20+ also had a crash bug "
                "(CVE-2026-88464).",
                [{"op": "set", "path": "/snmp/community", "id": c["id"], "find": "name=public",
                  "args": {"addresses": allow}} for c in pub], "Answer this box and the LAN only", category="services"))
    bt = _one(s, "/tool/bandwidth-server")
    if bt and _b(bt.get("enabled")):
        out.append(_finding(
            "btest_on", 4, "The bandwidth-test server is on",
            "Anyone can make the router flood a line, and it had a crash bug in 2026 (CVE-2026-67277).",
            [{"op": "set", "path": "/tool/bandwidth-server", "args": {"enabled": "no"}}], "Turn it off",
            category="services"))
    romon = _one(s, "/tool/romon")
    if romon and _b(romon.get("enabled")):
        out.append(_finding(
            "romon_on", 4, "RoMON is on", "Remote management over layer 2. Turn it off unless you use it.",
            [{"op": "set", "path": "/tool/romon", "args": {"enabled": "no"}}], "Turn RoMON off", safe=False,
            category="services"))
    ssh = _one(s, "/ip/ssh")
    if ssh and "strong-crypto" in ssh and not _b(ssh.get("strong-crypto")):
        out.append(_finding(
            "ssh_crypto", 5, "SSH allows old, weak ciphers",
            "Strong crypto turns off SHA1 and other weak algorithms.",
            [{"op": "set", "path": "/ip/ssh", "args": {"strong-crypto": "yes"}}], "Use strong crypto", category="services"))
    ipset = _one(s, "/ip/settings")
    if ipset and ipset.get("rp-filter") in ("no",):
        out.append(_finding(
            "rp_filter", 5, "Spoofed addresses are not filtered",
            "Reverse-path filtering drops packets whose sender address could not have come from that port.",
            [{"op": "set", "path": "/ip/settings", "args": {"rp-filter": "loose"}}], "Filter (loose — fine with several "
                                                                                     "internet lines)", category="exposure"))

    # 7. signs of a hacked router
    for path, kind in (("/system/scheduler", "scheduler"), ("/system/script", "script")):
        for row in s.get(path) or []:
            text = (row.get("on-event") or "") + "\n" + (row.get("source") or "")
            if OURS.search(row.get("comment") or "") or OURS.search(row.get("name") or "") or _b(row.get("disabled")):
                continue
            why = [w for rx, w in SUSPICIOUS if rx.search(text)]
            if not why:
                continue
            out.append(_finding(
                f"{kind}:{row.get('name')}", 1, f"Suspicious {kind} \"{row.get('name')}\"",
                f"It {', '.join(why)}. Hacked MikroTiks keep their malware alive this way. Code: "
                + re.sub(r"\s+", " ", text.strip())[:300],
                [{"op": "set", "path": path, "id": row["id"], "find": f"name=\"{row.get('name')}\"",
                  "args": {"disabled": "yes"}}] if path == "/system/scheduler" else
                [{"op": "remove", "path": path, "id": row["id"], "find": f"name=\"{row.get('name')}\""}],
                "Disable it" if path == "/system/scheduler" else "Remove it", safe=False, category="compromise"))
    for row in s.get("/ip/dns/static") or []:
        name = (row.get("name") or row.get("regexp") or "").lower()
        addr = row.get("address") or ""
        if _b(row.get("disabled")) or OURS.search(row.get("comment") or "") or not addr:
            continue
        with contextlib.suppress(ValueError):
            if ipaddress.ip_address(addr).is_private:
                continue
        if any(p in name for p in POPULAR):
            out.append(_finding(
                f"dns_static:{row['id']}", 1, f"DNS answer for {name} is changed to {addr}",
                "Customers asking for this name are sent to another server — the classic way to steal logins and "
                "mobile-money PINs.",
                [{"op": "set", "path": "/ip/dns/static", "id": row["id"], "find": f"name={name}",
                  "args": {"disabled": "yes"}}], "Disable this entry", safe=False, category="compromise"))
    for row in s.get("/ip/firewall/nat") or []:
        to = row.get("to-addresses") or ""
        if row.get("action") != "dst-nat" or _b(row.get("disabled")) or not to or OURS.search(row.get("comment") or ""):
            continue
        with contextlib.suppress(ValueError):
            if ipaddress.ip_address(to.split("-")[0]).is_private:
                continue
            if row.get("in-interface") == wan or row.get("in-interface-list") == "WAN":
                continue                                       # an ordinary port forward from the internet
            out.append(_finding(
                f"nat:{row['id']}", 2, f"Customers' traffic is redirected to {to}",
                f"A dst-nat rule sends {row.get('protocol', 'all')} traffic"
                f"{' to port ' + row['dst-port'] if row.get('dst-port') else ''} to an address on the internet. "
                "Check you made it.",
                [{"op": "set", "path": "/ip/firewall/nat", "id": row["id"], "find": f".id={row['id']}",
                  "args": {"disabled": "yes"}}], "Disable the rule", safe=False, category="compromise"))
    return out, ctx


class _Static:
    """A read-only resource over what gather() already read (protect.wan_of expects a connection)."""

    def __init__(self, s, path):
        self.rows = s.get(path) or []

    def get(self, **_):
        return self.rows


def _exposure(a, services, s, ctx):
    states = []
    for svc in a.get("services", []):
        if svc == "login":
            return "login"
        if svc in ("any", "any-tcp"):
            states.append("lan" if ctx["closed"] else "internet")
        elif svc == "snmp":
            states.append("off" if not _b(_one(s, "/snmp").get("enabled")) else ("lan" if ctx["closed"] else "internet"))
        elif svc == "btest":
            bt = _one(s, "/tool/bandwidth-server")
            states.append("off" if not _b(bt.get("enabled")) else ("lan" if ctx["closed"] else "internet"))
        else:
            states.append(_service_open(services.get(svc), ctx))
    for st in ("internet", "lan", "off"):
        if st in states:
            return st
    return "off"


def score(findings):
    return max(0, 100 - sum(WEIGHT[f["severity"]] for f in findings))


def grade(n):
    return "A" if n >= 90 else "B" if n >= 75 else "C" if n >= 55 else "D" if n >= 35 else "F"


# ---------------------------------------------------------------------- doing it
def _admin_empty(mt, s):
    """Can 'admin' sign in without a password?  One try, only when this box itself uses another user."""
    users = s.get("/user") or []
    admin = next((u for u in users if u.get("name") == "admin" and not _b(u.get("disabled"))), None)
    if not admin:
        return None
    if mt.username == "admin":
        return admin["id"] if not mt.password else None
    probe = types.SimpleNamespace(host=mt.host, username="admin", password="", api_port=mt.api_port,
                                  use_ssl=mt.use_ssl)
    try:
        with api(probe, timeout=5):
            return admin["id"]
    except Exception:
        return None


def check(mt, save=True):
    with api(mt, timeout=20) as conn:
        s = gather(conn)
    s["_admin_empty"] = _admin_empty(mt, s)
    findings, ctx = checks(mt, s)
    findings.sort(key=lambda f: (f["severity"], f["key"]))
    n = score(findings)
    res = _one(s, "/system/resource")
    out = {"score": n, "grade": grade(n), "at": timezone.now().isoformat(), "version": res.get("version") or mt.version,
           "wan": ctx["wan"], "input_closed": ctx["closed"], "lans": ctx["lans"], "findings": findings,
           "advisories_checked": advisories().get("checked", ""),
           "counts": {lv: sum(1 for f in findings if f["level"] == lv) for lv in SEV.values()}}
    if save:
        mt.security = {k: v for k, v in out.items()}
        type(mt).objects.filter(pk=mt.pk).update(security=mt.security)
    return out


def _clean(row):
    ro = {"id", ".id", "dynamic", "invalid", "bytes", "packets", "creation-time", "last-logged-in", "running",
          "default", "builtin", "next-run", "run-count", "last-started"}
    return {k: v for k, v in row.items() if k not in ro}


def _yesno(v):
    return {"true": "yes", "false": "no"}.get(str(v), v)


def run_ops(conn, ops, mt, values=None):
    """Apply the operations; return the operations that undo them."""
    values = values or {}
    undo = []
    for o in ops:
        args = {k: (values.get(v[1:-1], "") if isinstance(v, str) and v.startswith("{") and v.endswith("}") else v)
                for k, v in o.get("args", {}).items()}
        if o["op"] == "shield":
            from . import protect
            protect.apply(mt)
            type(mt).objects.filter(pk=mt.pk).update(shield_on=True)
            undo.append({"op": "unshield", "path": o["path"]})
            continue
        res = conn.get_resource(o["path"])
        if o["op"] == "set":
            rows = res.get()
            row = next((r for r in rows if r.get("id") == o.get("id")), None) if o.get("id") else (rows[0] if rows else {})
            if o.get("id") and row is None:
                raise RouterError(f"{o['path']}: the entry is gone — press Check again.")
            before = {k: _yesno(row.get(k, "")) for k in args}
            if o.get("id"):
                res.set(id=o["id"], **args)
            else:
                res.call("set", args)
            undo.append({"op": "set", "path": o["path"], "id": o.get("id"), "find": o.get("find"), "args": before})
        elif o["op"] == "add":
            if o.get("top"):
                first = next((r["id"] for r in res.get() if r.get("chain") == args.get("chain")), None)
                res.add(**({**args, "place-before": first} if first else args))
            else:
                res.add(**args)
            undo.append({"op": "remove_comment", "path": o["path"], "comment": args.get("comment", "")})
        elif o["op"] == "remove":
            row = next((r for r in res.get() if r.get("id") == o["id"]), None)
            if row is None:
                continue
            res.remove(id=o["id"])
            undo.append({"op": "add", "path": o["path"], "args": _clean(row)})
        elif o["op"] == "call":
            res.call(o["cmd"], o.get("args") or {})
    return list(reversed(undo))


def fix(mt, key, by="admin", values=None):
    """Fix one finding.  Returns (finding, RouterChange)."""
    from ..models import RouterChange
    cur = check(mt, save=False)
    f = next((x for x in cur["findings"] if x["key"] == key), None)
    if f is None:
        raise RouterError("Already fixed — or the router changed since. Press Check again.")
    if not f["ops"]:
        raise RouterError("This one has no automatic fix: " + " ".join(f["steps"]))
    for i in f["inputs"]:
        val = (values or {}).get(i["name"], "")
        if len(val) < i.get("min", 1):
            raise RouterError(f"{i['label']}: at least {i.get('min', 1)} characters.")
    with api(mt, timeout=60 if f["category"] == "update" else 20) as conn:
        try:
            undo_ops = run_ops(conn, f["ops"], mt, values)
        except RouterError:
            raise
        except Exception as e:
            raise RouterError(f"The router refused: {router_message(e)}")
    ch = RouterChange.objects.create(router=mt, key=key, title=f["fix_label"] or f["title"], by=by,
                                     ops=f["ops"] if not f["inputs"] else [], cli=f["cli"],
                                     undo_ops=undo_ops if f["undo"] else [])
    check(mt)
    return f, ch


def fix_safe(mt, by="admin"):
    cur = check(mt, save=False)
    done, failed = [], []
    for f in cur["findings"]:
        if not f["safe"]:
            continue
        try:
            fix(mt, f["key"], by=by)
            done.append(f["title"])
        except RouterError as e:
            failed.append(f"{f['title']}: {e}")
    return done, failed


def undo(change, by="admin"):
    if change.undone_at:
        raise RouterError("Already undone.")
    if not change.undo_ops:
        raise RouterError("This change can't be undone from here (a password, or an upgrade).")
    mt = change.router
    with api(mt, timeout=20) as conn:
        for o in change.undo_ops:
            if o["op"] == "unshield":
                from . import protect
                protect.remove(mt)
                type(mt).objects.filter(pk=mt.pk).update(shield_on=False)
                continue
            res = conn.get_resource(o["path"])
            if o["op"] == "set":
                if o.get("id"):
                    res.set(id=o["id"], **o["args"])
                else:
                    res.call("set", o["args"])
            elif o["op"] == "remove_comment":
                for r in res.get():
                    if (r.get("comment") or "") == o["comment"]:
                        res.remove(id=r["id"])
            elif o["op"] == "add":
                res.add(**o["args"])
    change.undone_at = timezone.now()
    change.undone_by = by
    change.save(update_fields=["undone_at", "undone_by"])
    check(mt)
    return change
