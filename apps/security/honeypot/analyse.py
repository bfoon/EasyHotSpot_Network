"""What did the visitor want, what would it do here, are we exposed, and what fixes it.

classify(s)        a finished session (dict) → intents, severity, verdict, IOCs  (no database needed)
exposure(intents)  checks the real network — the box's firewall, port forwards, each MikroTik's last security
                   check — and says where that attack would land, with the actions that close it
"""
import ipaddress
import re
from urllib.parse import unquote_plus, urlparse

INTENTS = {
    "recon": {"title": "Looking around", "sev": 4, "icon": "bi-binoculars",
              "what": "A scanner checked which doors are open and left. The internet is full of them; on its own it "
                      "is harmless, but it is how every attack starts.",
              "impact": "None yet — it maps your network for a later attack."},
    "bruteforce": {"title": "Guessing passwords", "sev": 3, "icon": "bi-key",
                   "what": "It tried user names and passwords one after another.",
                   "impact": "With a weak or factory password it gets full control of the device it guessed."},
    "botnet": {"title": "Recruiting a bot (Mirai-style)", "sev": 2, "icon": "bi-robot",
               "what": "After logging in it checked the system and tried to download and start a bot program.",
               "impact": "The device would join a botnet: it floods others (DDoS) with your line, scans for more "
                         "victims, and your public address ends up on blacklists — customers then see captchas and "
                         "blocked services."},
    "miner": {"title": "Installing a crypto-miner", "sev": 2, "icon": "bi-cpu",
              "what": "It tried to start a cryptocurrency miner.",
              "impact": "The device would run at 100 % CPU for someone else's profit: slower, hotter, and more "
                        "electricity."},
    "router": {"title": "Taking over a MikroTik", "sev": 2, "icon": "bi-router",
               "what": "It spoke MikroTik's own management protocols (Winbox / API) — tools built to break into "
                       "MikroTik routers.",
               "impact": "A taken-over MikroTik leaks its passwords, gets SOCKS proxies and malicious scripts, and "
                         "can redirect your customers' traffic (fake pages that steal logins and mobile-money PINs)."},
    "web": {"title": "Attacking a web device", "sev": 2, "icon": "bi-globe2",
            "what": "It sent a request built to break into a known router, camera or web application.",
            "impact": "If a device behind a port forward runs that software unpatched, the attacker runs their own "
                      "code on it."},
    "proxy": {"title": "Using us as a proxy", "sev": 3, "icon": "bi-shuffle",
              "what": "It tested whether we would forward its traffic to other sites.",
              "impact": "An open proxy hides the attacker behind your address: spam, fraud and attacks would look "
                        "like they came from your business."},
    "worm": {"title": "A worm looking for Windows", "sev": 2, "icon": "bi-bug",
             "what": "It probed Windows file sharing or Remote Desktop, the way ransomware and worms (WannaCry-style) "
                     "spread.",
             "impact": "An exposed Windows PC or server would be encrypted for ransom or used to spread further."},
    "database": {"title": "Stealing or abusing a database", "sev": 2, "icon": "bi-database",
                 "what": "It talked to a database port (Redis / MySQL) to read data or plant a backdoor.",
                 "impact": "Data stolen, and on Redis a planted SSH key or cron job gives full control of the server."},
    "backdoor": {"title": "Planting a backdoor", "sev": 1, "icon": "bi-door-open",
                 "what": "It tried to stay: SSH keys, cron jobs, startup scripts or new users.",
                 "impact": "The attacker would come back whenever they like, even after a reboot or password change."},
}

WEB_EXPLOITS = [
    (r"/GponForm/diag_Form", "GPON home routers (CVE-2018-10561/10562)"),
    (r"/boaform/admin/formLogin", "Realtek/ZTE fibre routers (boa web server)"),
    (r"/ctrlt/DeviceUpgrade_1", "Huawei HG532 (CVE-2017-17215)"),
    (r"/picsdesc\.xml|/wanipcn\.xml", "Realtek SDK UPnP (CVE-2014-8361)"),
    (r"/setup\.cgi\?next_file=netgear\.cfg", "Netgear DGN routers"),
    (r"/HNAP1", "D-Link HNAP"),
    (r"/shell\?cd\+?/tmp|Mozi\.[am]", "Mozi botnet (DVRs and routers)"),
    (r"/cgi-bin/ViewLog\.asp", "Zyxel (CVE-2017-18368)"),
    (r"/tmUnblock\.cgi|/hndUnblock\.cgi", "Linksys E-series (TheMoon worm)"),
    (r"eval-stdin\.php", "PHPUnit (CVE-2017-9841)"),
    (r"\$\{jndi:", "Log4Shell (CVE-2021-44228)"),
    (r"\(\)\s*\{\s*:;\s*\};", "Shellshock (CVE-2014-6271)"),
    (r"invokefunction|think\\\\?app", "ThinkPHP (CVE-2018-20062)"),
    (r"/remote/fgt_lang|/remote/logincheck", "Fortinet VPN (CVE-2018-13379)"),
    (r"/vpn/\.\./vpns/|/vpns/cfg/", "Citrix ADC (CVE-2019-19781)"),
    (r"/\.env\b|/\.git/config|/config\.json|/wp-config\.php", "looking for leaked passwords and keys"),
    (r"/wp-login\.php|/xmlrpc\.php|/wp-admin", "WordPress password guessing"),
    (r"/jsproxy|/webfig/|/winbox/", "MikroTik WebFig"),
    (r"/rest/system|/rest/user|/rest/ip", "MikroTik REST API"),
    (r"/goform/|/cgi-bin/luci", "home router web panels"),
    (r"/cgi-bin/.*\.(sh|cgi)\?.*(wget|curl)", "command injection through a CGI"),
    (r"/Autodiscover|/owa/|/ecp/", "Microsoft Exchange"),
    (r"/actuator/|/solr/|/console/login", "Java application servers"),
]
MINER = re.compile(r"xmrig|xmr-stak|minerd|cpuminer|stratum\+tcp|cryptonight|monero|nanopool|minexmr|c3pool|kdevtmpfsi|kinsing", re.I)
BACKDOOR = re.compile(r"authorized_keys|crontab|/etc/cron|rc\.local|/etc/init\.d/|useradd|adduser|passwd\s|chattr\s", re.I)
BOT = re.compile(r"\b(wget|curl|tftp|ftpget|busybox|chmod\s+(\+x|777)|/tmp/|/dev/shm|\.sh\b|mips|arm7|x86_64|mpsl)\b", re.I)
REDIS_BAD = re.compile(r"config\s+set|slaveof|replicaof|module\s+load|eval\b|flushall|\bset\s+\S+\s+.*(\*/|ssh-rsa|wget|curl)", re.I)


def _hosts(urls):
    out = []
    for u in urls:
        try:
            h = urlparse(u if "://" in u else f"x://{u}").hostname or ""
        except ValueError:
            continue
        if h and h not in out:
            out.append(h)
    return out


def _public_ip(h):
    try:
        a = ipaddress.ip_address(h)
        return not (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast)
    except ValueError:
        return False


def classify(s):
    """s: {service, port, logins, commands, requests, transcript, first_bytes, client, urls, downloads, files}"""
    intents, notes = [], []
    cmds = "\n".join(s.get("commands") or [])
    reqs = s.get("requests") or []
    blob = cmds + "\n" + "\n".join(f"{r.get('method', '')} {unquote_plus(r.get('path', ''))}\n{unquote_plus(r.get('body', ''))}"
                                    f"\n{r.get('ua', '')}" for r in reqs)
    urls = list(dict.fromkeys((s.get("urls") or []) + re.findall(r"(?:https?|ftp|tftp)://[^\s'\";|&<>`]+", blob)))
    svc = s.get("service")
    if s.get("logins"):
        intents.append("bruteforce")
    if svc in ("telnet", "ssh") and cmds:
        if MINER.search(cmds):
            intents.append("miner")
        if BOT.search(cmds) or s.get("downloads"):
            intents.append("botnet")
        if BACKDOOR.search(cmds):
            intents.append("backdoor")
    if svc in ("winbox", "api"):
        intents.append("router")
        fb = bytes.fromhex(s.get("first_bytes") or "") if re.fullmatch(r"[0-9a-f]*", s.get("first_bytes") or "") else b""
        if b"user.dat" in fb or b"/../" in fb or b"..%2f" in fb.lower():
            notes.append("asked for the router's password file (CVE-2018-14847)")
    if svc == "http":
        for r in reqs:
            if r.get("method") == "CONNECT" or str(r.get("path", "")).startswith(("http://", "https://")):
                if "proxy" not in intents:
                    intents.append("proxy")
        hits = []
        for rx, name in WEB_EXPLOITS:
            if re.search(rx, blob, re.I) and name not in hits:
                hits.append(name)
        if hits:
            intents.append("web")
            notes += hits
        if MINER.search(blob):
            intents.append("miner")
        if re.search(r"\b(wget|curl)\b", blob) and urls:
            intents.append("botnet")
        if any("mikrotik" in name.lower() for name in hits):
            intents.append("router")
    if svc in ("rdp", "smb"):
        intents.append("worm")
    if svc in ("redis", "mysql"):
        intents.append("database")
        if svc == "redis" and REDIS_BAD.search(cmds):
            intents.append("backdoor")
            if MINER.search(cmds) or urls:
                intents.append("miner")
    intents = list(dict.fromkeys(intents)) or ["recon"]
    sev = min(INTENTS[i]["sev"] for i in intents)
    if s.get("downloads") or (urls and ("botnet" in intents or "miner" in intents)):
        sev = min(sev, 1)                                  # it tried to bring malware in
    hosts = _hosts(urls)
    iocs = {"urls": urls[:20], "hosts": hosts[:20], "ips": [h for h in hosts if _public_ip(h)][:20],
            "domains": [h for h in hosts if not re.fullmatch(r"[\d.]+", h)][:20],
            "files": list(dict.fromkeys(s.get("files") or []))[:20],
            "credentials": [[u, p] for u, p, *_ in (s.get("logins") or [])][:30]}
    main = INTENTS[intents[0] if intents[0] != "bruteforce" or len(intents) == 1 else intents[1]]["title"]
    bits = []
    if s.get("logins"):
        bits.append(f"{len(s['logins'])} password{'s' if len(s['logins']) != 1 else ''} tried")
    if s.get("commands"):
        bits.append(f"{len(s['commands'])} command{'s' if len(s['commands']) != 1 else ''}")
    if urls:
        bits.append(f"{len(urls)} download address{'es' if len(urls) != 1 else ''}")
    if notes:
        bits.append("; ".join(notes[:3]))
    verdict = f"{main}" + (f" — {', '.join(bits)}" if bits else "")
    return {"intents": intents, "severity": sev, "verdict": verdict[:300], "iocs": iocs, "notes": notes}


# ---------------------------------------------------------------------- what it means here
def exposure(intents, iocs=None, services=()):
    """[{title, detail, exposed, actions:[{action, args, label}]}] — checks the real setup."""
    from apps.firewall.models import FirewallSettings, PortForward
    out = []
    fs = FirewallSettings.get()
    fwd = list(PortForward.objects.filter(enabled=True))
    routers = _routers()

    def fwd_on(ports):
        return [f for f in fwd if _port_hit(f.ext_port, ports)]

    if {"bruteforce", "botnet", "backdoor"} & set(intents):
        if fs.wan_access:
            out.append({"title": "The box's own SSH and web pages are open to the internet", "exposed": True,
                        "detail": "Password guessers like this one reach the box's login.",
                        "actions": [{"action": "posture_fix", "args": {"key": "mgmt_from_wan"},
                                     "label": "Close the box's management to the internet"}]})
        for mt, f in _router_findings(routers, ("svc_telnet", "svc_ssh", "firewall_open", "mac_telnet")):
            out.append({"title": f"{mt.name}: {f['title']}", "exposed": True, "detail": f["detail"][:300],
                        "actions": [{"action": "router_fix", "args": {"router": str(mt.pk), "key": f["key"]},
                                     "label": f"{f['fix_label']} on {mt.name}"}] if f.get("fix_label") else []})
        hits = fwd_on({22, 23, 2323})
        for f in hits:
            out.append({"title": f"Port forward {f.ext_port} → {f.to_ip}:{f.to_port or f.ext_port}", "exposed": True,
                        "detail": "A device behind this forward answers Telnet/SSH from the internet. Make sure its "
                                  "password is not a factory one — or remove the forward.",
                        "actions": [{"action": "forward_off", "args": {"id": str(f.pk)}, "label": "Turn this forward off"}]})
    if "router" in intents:
        for mt, f in _router_findings(routers, ("svc_winbox", "svc_api", "svc_www", "firewall_open", "routeros_version",
                                                "mac_winbox")):
            out.append({"title": f"{mt.name}: {f['title']}", "exposed": True, "detail": f["detail"][:400],
                        "actions": [{"action": "router_fix", "args": {"router": str(mt.pk), "key": f["key"]},
                                     "label": f"{f['fix_label']} on {mt.name}"}] if f.get("fix_label") and f.get("safe")
                        else [{"action": "open", "args": {"url": f"/mikrotik/{mt.pk}/security/"},
                               "label": f"Open {mt.name}'s security check"}]})
        for mt in routers:
            if not (mt.security or {}).get("at"):
                out.append({"title": f"{mt.name} has never been checked", "exposed": None,
                            "detail": "Run its security check to see whether this attack would work there.",
                            "actions": [{"action": "router_check", "args": {"router": str(mt.pk)},
                                         "label": f"Check {mt.name} now"}]})
    for intent, ports, what in (("web", {80, 443, 8080, 8081, 8443, 8000, 8888}, "web"),
                                ("worm", {445, 139, 3389}, "Windows sharing / Remote Desktop"),
                                ("database", {3306, 6379, 1433, 5432, 27017}, "database")):
        if intent in intents:
            for f in fwd_on(ports):
                out.append({"title": f"Port forward {f.ext_port} → {f.to_ip}:{f.to_port or f.ext_port}", "exposed": True,
                            "detail": f"A {what} service behind this forward is reachable from the internet — exactly "
                                      "what this attacker looks for. Keep it patched, limit who may use it (source "
                                      "address), or remove the forward.",
                            "actions": [{"action": "forward_off", "args": {"id": str(f.pk)}, "label": "Turn this forward off"}]})
    if "proxy" in intents:
        for mt, f in _router_findings(routers, ("socks_on", "proxy_on")):
            out.append({"title": f"{mt.name}: {f['title']}", "exposed": True, "detail": f["detail"][:300],
                        "actions": [{"action": "router_fix", "args": {"router": str(mt.pk), "key": f["key"]},
                                     "label": f"{f['fix_label']} on {mt.name}"}]})
    if not out:
        out.append({"title": "Nothing here answers this attack", "exposed": False,
                    "detail": "No port forward, open service or router weakness this attacker could use was found. "
                              "The decoy is all it reached.", "actions": []})
    return out


def _port_hit(spec, ports):
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            if a.isdigit() and b.isdigit() and any(int(a) <= p <= int(b) for p in ports):
                return True
        elif part.isdigit() and int(part) in ports:
            return True
    return False


def _routers():
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("mikrotik"):
            return []
        from apps.mikrotik.models import MikroTik
        return list(MikroTik.objects.filter(enabled=True))
    except Exception:
        return []


def _router_findings(routers, keys):
    for mt in routers:
        for f in (mt.security or {}).get("findings", []):
            if f.get("key") in keys:
                yield mt, f


def fixes(intents, iocs):
    """The actions that answer this attack itself (block the attacker's servers, keep the bot out)."""
    acts = []
    for ip in (iocs or {}).get("ips", [])[:5]:
        acts.append({"action": "block_ip", "args": {"ip": ip, "minutes": 1440,
                                                    "reason": "honeypot: malware download server"},
                     "label": f"Block the download server {ip} (box and routers, 24 h)"})
    doms = (iocs or {}).get("domains", [])[:5]
    if doms:
        acts.append({"action": "dns_block", "args": {"domains": doms},
                     "label": f"Block {', '.join(doms[:3])}{'…' if len(doms) > 3 else ''} in the box's DNS"})
    return acts
