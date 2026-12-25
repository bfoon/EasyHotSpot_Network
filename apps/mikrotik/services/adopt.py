"""
Find MikroTiks on the box's LAN like WinBox's Neighbours tab, and add one with nothing but its SSH login.

    scan()                          every MikroTik the box can hear or see:
        1. MikroTik neighbour discovery (MNDP, UDP 5678) — the box asks, the routers answer with identity, version,
           board, uptime, MAC, IPv4, IPv6 and the router's own port name; the box notes on which of ITS ports
           each answer arrived (a router plugged straight into the box)
        2. the box's neighbour table and DHCP leases: anything with a MikroTik / Routerboard MAC (a router with
           discovery switched off still shows up)
       → for each: how the box can reach it — "lan" (its address is on a box network), "borrow" (it has an
         address, but not in any box network: a factory router at 192.168.88.1 — the box borrows an address in
         its network for 15 minutes), "ipv6" (no IPv4 at all: its IPv6 link-local address on that port), or
         "none" (no way in with IP — reset it, or give it an address).

    adopt(target, admin_user, admin_password, …)
        logs in over SSH with the router's own admin login (factory default: admin, no password; RouterOS 7 asks
        for a new one at first login — the box refuses that and says so), then — the same lines the page used to
        ask you to paste — makes the EasyHotSpot user and group (usable from this box only), switches the API on
        for this box only, optionally gives the router an address on the box's network (by DHCP from the box,
        or a free fixed one) and saves it as a MikroTik on the controller. The admin password is used for that
        login only and never stored.
"""
import contextlib
import ipaddress
import logging
import re
import secrets
import socket
import struct
import time

from django.core.cache import cache

from . import locate

log = logging.getLogger("ehs.mikrotik.adopt")
MNDP_PORT = 5678
OUI_FILE = "/usr/share/easyhotspot/oui.txt"
FALLBACK_OUIS = {"00:0c:42", "4c:5e:0c", "64:d1:54", "6c:3b:6b", "74:4d:28", "b8:69:f4", "c4:ad:34", "cc:2d:e0",
                 "d4:01:c3", "d4:ca:6d", "dc:2c:6e", "e4:8d:8c", "18:fd:74", "2c:c8:1b", "48:8f:5a", "48:a9:8a",
                 "08:55:31", "f4:1e:57", "78:9a:18", "c4:ad:34", "04:f4:1c", "dc:2c:6e"}
SCAN_CACHE = "mikrotik:scan"
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,60}$")


class AdoptError(Exception):
    pass


# ───────────────────────────────────────────────────────── who makes the card
def mikrotik_ouis():
    hit = cache.get("mikrotik:ouis")
    if hit:
        return set(hit)
    ouis = set(FALLBACK_OUIS)
    with contextlib.suppress(OSError):
        for line in open(OUI_FILE, errors="replace"):
            if "(hex)" in line and re.search(r"routerboard|mikrotik", line, re.I):
                ouis.add(line.split()[0].replace("-", ":").lower())
    cache.set("mikrotik:ouis", sorted(ouis), 86400)
    return ouis


def is_mikrotik_mac(mac):
    return (mac or "").lower()[:8] in mikrotik_ouis()


# ───────────────────────────────────────────────────────── the box's own networks
def box_networks():
    """[(iface, IPv4Interface)] of the box's own addresses (not loopback, not its tunnels)."""
    out = []
    with contextlib.suppress(Exception):
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo" or name.startswith(("wg", "ehs-link", "ehs-p", "tun")):
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.netmask:
                    out.append((name, ipaddress.IPv4Interface(f"{a.address}/{a.netmask}")))
    return out


def box_address_for(ip):
    """The box's own address in the network of `ip` (what the router's user and API are limited to)."""
    with contextlib.suppress(ValueError):
        a = ipaddress.IPv4Address(ip)
        for name, itf in box_networks():
            if a in itf.network and itf.network.prefixlen < 32:
                return str(itf.ip), name
    return None, None


# ───────────────────────────────────────────────────────── discovery
def _mndp_with_ports(wait=3.0):
    """MNDP answers, each with the box port it arrived on (IP_PKTINFO)."""
    found = {}
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    pktinfo = getattr(socket, "IP_PKTINFO", 8)
    try:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with contextlib.suppress(AttributeError, OSError):
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        with contextlib.suppress(OSError):
            sk.setsockopt(socket.IPPROTO_IP, pktinfo, 1)
        try:
            sk.bind(("", MNDP_PORT))
        except OSError:
            sk.bind(("", 0))
        for b in locate._broadcasts():
            with contextlib.suppress(OSError):
                sk.sendto(b"\0\0\0\0", (b, MNDP_PORT))
        sk.settimeout(0.25)
        end, resent = time.monotonic() + wait, False
        while time.monotonic() < end:
            if not resent and time.monotonic() > end - wait / 2:           # once more: UDP may drop the first
                resent = True
                for b in locate._broadcasts():
                    with contextlib.suppress(OSError):
                        sk.sendto(b"\0\0\0\0", (b, MNDP_PORT))
            try:
                data, anc, _, (src, _) = sk.recvmsg(2048, socket.CMSG_SPACE(12))
            except (socket.timeout, BlockingIOError):
                continue
            nb = locate.parse_mndp(data, src)
            if not nb or len(data) <= 4:
                continue
            for level, kind, cdata in anc:
                if level == socket.IPPROTO_IP and kind == pktinfo and len(cdata) >= 4:
                    with contextlib.suppress(OSError):
                        nb["port"] = socket.if_indextoname(struct.unpack("i", cdata[:4])[0])
            nb["src"] = src
            found[nb["mac"]] = {**found.get(nb["mac"], {}), **nb}
    except OSError as e:
        log.info("MNDP: %s", e)
    finally:
        sk.close()
    return found


def eui64_link_local(mac):
    """RouterOS 7 gives every port an IPv6 link-local address made from its MAC (EUI-64)."""
    b = bytearray(int(x, 16) for x in mac.split(":"))
    b[0] ^= 0x02
    w = bytes(b[:3]) + b"\xff\xfe" + bytes(b[3:])
    return "fe80::" + ":".join(f"{(w[i] << 8) | w[i + 1]:x}" for i in range(0, 8, 2))


def scan(wait=3.0, use_cache=False):
    if use_cache:
        hit = cache.get(SCAN_CACHE)
        if hit is not None:
            return hit
    from ..models import MikroTik
    found = _mndp_with_ports(wait)
    # the box's own tables: MikroTik MACs that did not answer discovery
    with contextlib.suppress(Exception):
        from agent import client as agent
        for r in agent.call("neighbors", timeout=5) or []:
            mac = (r.get("mac") or "").lower()
            if is_mikrotik_mac(mac) and r.get("ip"):
                e = found.setdefault(mac, {"mac": mac, "seen": "neighbour table"})
                e.setdefault("ip", r["ip"])
                e.setdefault("port", r.get("iface"))
    with contextlib.suppress(Exception):
        from apps.network.services import read_leases
        for r in read_leases():
            mac = (r.get("mac") or "").lower()
            if is_mikrotik_mac(mac) and r.get("ip"):
                e = found.setdefault(mac, {"mac": mac, "seen": "DHCP lease"})
                e.setdefault("ip", r["ip"])
                e.setdefault("identity", r.get("hostname") or "")
    # one router answers on every port it has: keep one row per router (its software id), the best reachable
    routers = list(MikroTik.objects.all())
    known_hosts = {r.host: r for r in routers}
    known_macs = {}
    for r in routers:
        for m in ((r.setup or {}).get("fp") or {}).get("macs") or []:
            known_macs[m] = r
    rows = {}
    for mac, nb in found.items():
        ip = nb.get("ip") or ""
        if ip in ("0.0.0.0", ""):
            ip = ""
        mine, port_on_box = box_address_for(ip) if ip else (None, None)
        if ip and mine:
            how = "lan"
        elif ip and nb.get("port"):
            how = "borrow"
        elif nb.get("port"):
            how = "ipv6"
        else:
            how = "none"
        mt = known_hosts.get(ip) or known_macs.get(mac)
        row = {"mac": mac, "ip": ip, "identity": nb.get("identity", ""), "version": nb.get("version", ""),
               "board": nb.get("board") or nb.get("platform", ""), "uptime": nb.get("uptime"),
               "router_port": nb.get("iface", ""), "port": nb.get("port") or port_on_box or "",
               "ipv6": nb.get("ipv6") or (eui64_link_local(mac) if how == "ipv6" else ""),
               "software_id": nb.get("software_id", ""), "how": how, "seen": nb.get("seen", "discovery"),
               "known": str(mt.pk) if mt else "", "known_name": mt.name if mt else "", "box_ip": mine or ""}
        key = row["software_id"] or mac
        best = rows.get(key)
        rank = {"lan": 0, "borrow": 1, "ipv6": 2, "none": 3}
        if best is None or rank[how] < rank[best["how"]]:
            rows[key] = row
    out = sorted(rows.values(), key=lambda r: (bool(r["known"]), r["how"] != "lan", r["identity"].lower(), r["ip"]))
    cache.set(SCAN_CACHE, out, 60)
    return out


def source_address(ip):
    """The box's own address towards `ip` when the router is reached through a route (another network)."""
    with contextlib.suppress(OSError, ValueError):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((ip, 1812))
            return s.getsockname()[0]
    return None


def new_password():
    return secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")


# ───────────────────────────────────────────────────────── SSH
def _ssh(host, port, user, password, timeout=15):
    import paramiko
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(host, port=port, username=user, password=password, timeout=timeout, banner_timeout=timeout,
                    auth_timeout=timeout, allow_agent=False, look_for_keys=False)
    except paramiko.AuthenticationException:
        raise AdoptError("The router refused that login. Factory MikroTiks use “admin” with no password (or the "
                         "password on the sticker). RouterOS 7 asks for a new password at the very first login: "
                         "set one in WinBox or on its console first.") from None
    except (OSError, paramiko.SSHException) as e:
        via_api = _admin_api(host, user, password, timeout=min(timeout, 8))
        if via_api is not None:
            return via_api, ""
        raise AdoptError(why_silent(host, port, e)) from None
    key = cli.get_transport().get_remote_server_key()
    return cli, f"{key.get_name()} {key.get_fingerprint().hex()}"


def _admin_api(host, user, password, timeout=8):
    """SSH does not answer — the same admin login over the router's API (8728, then 8729 with TLS), when that one
    gets through. → an object _run can use like the SSH client, or None (the API is silent too)."""
    import routeros_api
    from routeros_api.exceptions import RouterOsApiCommunicationError
    if "%" in host:                                      # an IPv6 link-local only reachable over SSH here
        return None
    for port, ssl in ((8728, False), (8729, True)):
        kw = {"port": port, "plaintext_login": True, "use_ssl": ssl}
        if ssl:
            import ssl as _ssl
            ctx = _ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, _ssl.CERT_NONE
            kw.update(ssl_verify=False, ssl_verify_hostname=False, ssl_context=ctx)
        pool = routeros_api.RouterOsApiPool(host, username=user, password=password or "", **kw)
        pool.set_timeout(timeout)
        try:
            conn = pool.get_api()
        except RouterOsApiCommunicationError:
            with contextlib.suppress(Exception):
                pool.disconnect()
            raise AdoptError("The router refused that login. Factory MikroTiks use “admin” with no password (or the "
                             "password on the sticker).") from None
        except Exception:                                # noqa: BLE001 — silent or closed: try the next port
            with contextlib.suppress(Exception):
                pool.disconnect()
            continue
        log.info("adopt: SSH to %s silent — the admin login works over the API :%s", host, port)
        return _APICli(pool, conn)
    return None


class _APICli:
    """Just enough of paramiko's SSHClient for _run, over the API: `X print [terse] [where k=v …]` reads the menu;
    anything else is run as a short-lived system script (the same command line the SSH session would type)."""
    PRINT = re.compile(r"^(/[\w\- /]+?)\s+print(\s+terse)?(?:\s+where\s+(.*))?$")

    def __init__(self, pool, conn):
        self.pool, self.conn = pool, conn

    def close(self):
        with contextlib.suppress(Exception):
            self.pool.disconnect()

    def exec_command(self, cmd, timeout=30):
        import io
        try:
            text = self._do(cmd.strip())
        except Exception as e:                           # noqa: BLE001 — the router's refusal, as SSH would print it
            text = f"failure: {getattr(e, 'original_message', b'') or e}"
            if isinstance(text, bytes):
                text = text.decode("utf-8", "replace")
        return None, io.BytesIO(text.encode()), io.BytesIO(b"")

    def _do(self, cmd):
        m = self.PRINT.match(cmd)
        if m:
            path = "/" + "/".join(m.group(1).strip("/").split())
            query = dict(re.findall(r'([\w\-]+)="?([^"\s]*)"?', m.group(3) or ""))
            rows = list(self.conn.get_resource(path).get(**query))
            if m.group(2):
                return "\n".join(f"{i} " + " ".join(f"{k}={v}" for k, v in r.items() if k != "id")
                                 for i, r in enumerate(rows))
            return "\n".join(f"{k}: {v}" for k, v in (rows[0] if rows else {}).items())
        scripts = self.conn.get_resource("/system/script")
        name = "ehs-" + secrets.token_hex(4)
        scripts.add(name=name, source=cmd)
        try:
            sid = scripts.get(name=name)[0]["id"]
            scripts.call("run", {"number": sid})
        finally:
            with contextlib.suppress(Exception):
                scripts.remove(id=scripts.get(name=name)[0]["id"])
        return ""


def box_mac_for(ip):
    """The box's own MAC on the network it shares with `ip` — only when the router is on that same network (a MAC seen
    through a router would be that router's, and would let its whole network in)."""
    _, iface = box_address_for(ip)
    if not iface:
        return None
    with contextlib.suppress(OSError):
        mac = open(f"/sys/class/net/{iface}/address").read().strip().upper()
        if re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", mac) and mac != "00:00:00:00:00:00":
            return mac
    return None


def box_allow_for(ip, box_ip):
    """(where the box's user and the API may be used from, the box's MAC). Sharing the router's network: that network
    — the box's DHCP address may change, and the firewall rule already lets in only the box's MAC. Through a route:
    the box's address alone."""
    mac = box_mac_for(ip)
    if mac:
        for _, itf in box_networks():
            with contextlib.suppress(ValueError):
                if ipaddress.IPv4Address(ip) in itf.network and itf.network.prefixlen >= 16:
                    return str(itf.network), mac
    return f"{box_ip}/32", None


def let_in_line(box, mac=None):
    """One line for the router's terminal: its firewall lets this box in, above every other rule (MikroTik's default
    firewall drops everything that comes from its internet side — where a box upstream of the router sits) — in the
    filter and in raw (raw runs first: a box that retried a login a few times may sit on a password-guessing drop
    list, which no filter rule can undo), and the box is taken off those lists.
    By the box's MAC when they share a network: the rule keeps working when the box gets another address from DHCP
    (every reinstall does). By its address otherwise. Safe to paste again: the old rules are replaced, never doubled."""
    match = f"src-mac-address={mac}" if mac else f"src-address={box}"
    tag = 'comment="EasyHotSpot box"'
    parts = []
    for menu, chain, var in (("filter", "input", "f"), ("raw", "prerouting", "r")):
        add = f"/ip firewall {menu} add chain={chain} {match} action=accept {tag}"
        # only our own, never a dynamic rule (RouterOS 7's FastTrack counter rule is one; removing it is refused)
        parts.append(f":do {{/ip firewall {menu} remove [find where {tag} and dynamic=no]}} on-error={{}}; "
                     f":local {var} [/ip firewall {menu} find where dynamic=no]; "
                     f":if ([:len ${var}] > 0) do={{{add} place-before=[:pick ${var} 0]}} else={{{add}}}")
    if box and not str(box).startswith("<"):
        parts.append(f':do {{/ip firewall address-list remove [find where address="{box}" and '
                     f'list~"brute|scanner|blacklist|ehs-bf|ssh_stage|ehs-blocked"]}} on-error={{}}')
    return "; ".join(parts)


def why_silent(host, port, err=""):
    """SSH did not answer: say why as well as the box can tell from here, and what to paste on the router."""
    import subprocess
    box = source_address(host) or "<this box>"
    mac = box_mac_for(host) if not str(box).startswith("<") else None
    try:
        up = subprocess.run(["ping", "-c", "2", "-W", "1", host], capture_output=True, timeout=5).returncode == 0
    except Exception:                                    # noqa: BLE001
        up = False
    if not up:
        return (f"{host} does not answer at all (SSH :{port}, ping). Is it on, and is that its address? "
                f"Scan finds it by its MAC even when its address changed.")
    return (f"{host} answers ping but not SSH :{port} or the API :8728 from this box ({box}). Usually MikroTik's default firewall: it "
            f"drops everything from its internet side, and the box is there. In WinBox → New Terminal paste: "
            f"{let_in_line(box, mac)} — or plug the box into one of the router's LAN ports. Then try again.")


def _run(cli, cmd, timeout=30):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    text = (out.read() + err.read()).decode("utf-8", "replace").replace("\r", "")
    if re.search(r"(?m)^(failure|syntax error|bad command|expected end of command|input does not match|"
                 r"no such item|invalid value)", text, re.I):
        raise AdoptError(f"The router refused “{cmd[:90]}”: {text.strip()[:200]}")
    return text


def _q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'


def _kv(text):
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*([\w\-]+):\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


# ───────────────────────────────────────────────────────── adopting
def adopt(target, admin_user, admin_password, name="", mode="hotspot", ssh_port=22, placement="keep", user=None):
    """target: {ip, mac, port, ipv6, router_port, how} (a scan row, or just {ip} typed by hand).
    placement: keep (its address stays) · dhcp (it asks the box's DHCP on the port it is plugged in) · static (a free
    address on the box's network). → the saved MikroTik."""
    from ..models import MikroTik
    from agent import client as agent
    ip = (target.get("ip") or "").strip()
    port_on_box = (target.get("port") or "").strip()
    how = target.get("how") or ("lan" if ip and (box_address_for(ip)[0] or not port_on_box) else
                                "borrow" if ip else "ipv6")   # typed by hand: on a box network, or routed
    admin_user = (admin_user or "admin").strip()
    ssh_port = int(ssh_port or 22)
    if not NAME_RE.match(admin_user):
        raise AdoptError("That is not a RouterOS user name.")
    borrowed = None
    host = ip
    try:
        if how == "borrow":
            if not ip or not port_on_box:
                raise AdoptError("The box does not know which of its ports this router is on — scan again.")
            r = agent.call("mt_reach_add", iface=port_on_box, router_ip=ip, timeout=20)
            if r.get("added"):
                borrowed = (port_on_box, r["ip"], r.get("prefix", 24))
            time.sleep(1.0)
        elif how == "ipv6":
            ll = target.get("ipv6") or (eui64_link_local(target["mac"]) if target.get("mac") else "")
            if not ll or not port_on_box:
                raise AdoptError("This router has no IPv4 address and the box has no IPv6 way to it. Give it an "
                                 "address (or reset it to factory settings: 192.168.88.1), then scan again.")
            host = f"{ll}%{port_on_box}"
        elif not ip:
            raise AdoptError("Enter the router's address.")

        cli, hostkey = _ssh(host, ssh_port, admin_user, admin_password or "")
        try:
            ident = _kv(_run(cli, "/system identity print")).get("name", "")
            res = _kv(_run(cli, "/system resource print"))
            rb = _kv(_run(cli, "/system routerboard print"))
            # where the router will live on the box's network
            final_ip = ip if how == "lan" else ""
            rport = target.get("router_port") or ""
            if placement in ("dhcp", "static") or how in ("borrow", "ipv6"):
                if not rport:
                    rport = _guess_router_port(cli, target.get("mac", ""))
                final_ip = _place(cli, agent, rport, port_on_box, placement if placement != "keep" else "dhcp",
                                  target.get("mac", ""))
            box_ip = box_address_for(final_ip)[0] or source_address(final_ip)
            if not box_ip:
                raise AdoptError(f"The box has no way to {final_ip or 'the router'} — no network or route to it.")
            api_user = "easyhotspot"
            api_pw = new_password()
            allow, mac = box_allow_for(final_ip, box_ip)
            grant(cli, box_ip, api_user, api_pw, mac=mac, allow=allow)
        finally:
            with contextlib.suppress(Exception):
                cli.close()
    finally:
        if borrowed:
            with contextlib.suppress(Exception):
                agent.call("mt_reach_del", iface=borrowed[0], ip=borrowed[1], prefix=borrowed[2], timeout=10)

    mt = MikroTik.objects.filter(host=final_ip).first() or MikroTik()
    mt.name = (name or ident or "MikroTik").strip()[:60]
    mt.host, mt.api_port, mt.use_ssl = final_ip, 8728, False
    mt.username, mt.password = api_user, api_pw
    mt.mode = mode if mode in dict(MikroTik.MODES) else "hotspot"
    mt.ssh_port = ssh_port
    mt.identity, mt.version = ident[:80], res.get("version", "")[:40]
    mt.board = (res.get("board-name") or rb.get("model") or "")[:60]
    mt.setup = {**(mt.setup or {}), "adopted": {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                "via": how, "ssh_hostkey": hostkey, "serial": rb.get("serial-number", ""),
                                                "by": getattr(user, "username", "")}}
    mt.save()
    cache.delete(SCAN_CACHE)
    return mt


POLICY = "read,write,api,test,ftp,reboot,sensitive,ssh,sniff"     # sniff: Torch (Network doctor › Who uses it now)
DROP_LISTS = ("ehs-bruteforce", "ehs-scanners", "ehs-bf1", "ehs-bf2", "ehs-bf3", "ssh_blacklist", "ssh_stage1",
              "ssh_stage2", "ssh_stage3", "blacklist")


def grant(cli, box_ip, api_user, api_pw, mac=None, allow=None, saved=None):
    """On the router, logged in over SSH as its admin: the box's group and user (made, or put right — the same name
    used again gets the new password), the API on and open to the box (whoever else it was open to stays; RouterOS
    7.24 calls that available-from), SSH on, and the box taken off the drop lists failed logins put it on."""
    allow = allow or f"{box_ip}/32"
    # first the way in (firewall, drop lists): if a later line fails, the box can still reach the router
    _run(cli, let_in_line(box_ip, mac))
    for lst in DROP_LISTS:
        _run(cli, f'/ip firewall address-list remove [find list="{lst}" address="{box_ip}"]')
    _run(cli, f':if ([:len [/user group find name="easyhotspot"]] = 0) do={{/user group add name=easyhotspot '
              f'policy={POLICY} comment="EasyHotSpot box"}} else={{/user group set [find name="easyhotspot"] '
              f'policy={POLICY}}}')
    _run(cli, f':if ([:len [/user find name="{api_user}"]] = 0) do={{/user add name={api_user} group=easyhotspot '
              f'address={allow} password={_q(api_pw)} comment="EasyHotSpot box {box_ip}"}} '
              f'else={{/user set [find name="{api_user}"] group=easyhotspot address={allow} '
              f'password={_q(api_pw)} disabled=no}}')
    if saved:                       # the router has the new password now: the box keeps it at once, whatever follows
        saved(api_user, api_pw)
    text = _run(cli, "/ip service print terse where name=api")
    key = "available-from" if "available-from=" in text else "address"
    cur = re.search(rf"(?<![\w-]){key}=(\S+)", text)
    allowed = [a for a in (cur.group(1).split(",") if cur else []) if a and a != "0.0.0.0/0"]
    allowed = sorted(set(allowed) | {allow})
    _run(cli, f'/ip service set api disabled=no {key}={",".join(allowed)}')
    _run(cli, "/ip service set ssh disabled=no")


def repair_access(mt, admin_user, admin_password, user=None):
    """The box's own login on the router stopped working (wrong password, user removed, the API limited to another
    address, the box on a drop list): log in once with the router's admin login and put it all right.
    The admin password is used for this login only."""
    admin_user = (admin_user or "admin").strip()
    if not NAME_RE.match(admin_user):
        raise AdoptError("That is not a RouterOS user name.")
    box_ip = box_address_for(mt.host)[0] or source_address(mt.host)
    if not box_ip:
        raise AdoptError(f"The box has no way to {mt.host}.")
    cli, hostkey = _ssh(mt.host, mt.ssh_port or 22, admin_user, admin_password or "")
    try:
        api_user = mt.username if NAME_RE.match(mt.username or "") and mt.username not in ("admin",) else "easyhotspot"
        api_pw = new_password()
        allow, mac = box_allow_for(mt.host, box_ip)

        def saved(user, pw):        # kept the moment the router has it: a failure after this never leaves them apart
            type(mt).objects.filter(pk=mt.pk).update(username=user, password=pw)
            mt.username, mt.password = user, pw
        grant(cli, box_ip, api_user, api_pw, mac=mac, allow=allow, saved=saved)
    finally:
        with contextlib.suppress(Exception):
            cli.close()
    mt.username, mt.password = api_user, api_pw
    mt.setup = {**(mt.setup or {}), "access_fixed": {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                    "box": box_ip, "by": getattr(user, "username", ""),
                                                    "ssh_hostkey": hostkey}}
    tr = dict((mt.setup or {}).get("transport") or {})
    tr.pop("why", None)
    mt.setup["transport"] = tr
    mt.save()
    cache.delete(f"mt:ssh-off:{mt.pk}:{mt.host}")
    cache.delete(f"mt:route:{mt.pk}:{mt.host}")
    from .routeros import forget_refusal
    forget_refusal(mt)
    cache.delete(f"mt:repair:{mt.pk}")
    return box_ip


def _guess_router_port(cli, mac):
    """The router's own port with this MAC (the one the box heard it on)."""
    text = _run(cli, "/interface print terse where mac-address=" + (mac.upper() or "00:00:00:00:00:00"))
    m = re.search(r"name=(\S+)", text)
    if m:
        return m.group(1)
    text = _run(cli, "/interface bridge print terse")
    m = re.search(r"name=(\S+)", text)
    return m.group(1) if m else ""


def _place(cli, agent, rport, box_port, placement, mac):
    """Give the router an address on the box's network, on its port facing the box. → that address."""
    if not rport:
        raise AdoptError("The box could not tell which of the router's ports faces it.")
    # its port may be a member of a bridge: the address goes on the bridge
    br = re.search(r"bridge=(\S+)", _run(cli, f'/interface bridge port print terse where interface="{rport}"'))
    on = br.group(1) if br else rport
    nets = box_networks()
    mine = [(n, itf) for n, itf in nets if n == box_port] or \
        [(n, itf) for n, itf in nets if itf.network.is_private and itf.network.prefixlen < 31]
    if not mine:
        raise AdoptError("The box has no network on that port yet — finish the Setup wizard first.")
    box_port, net = mine[0]
    if placement == "dhcp":
        _run(cli, f':if ([:len [/ip dhcp-client find interface="{on}"]] = 0) do={{/ip dhcp-client add '
                  f'interface="{on}" disabled=no add-default-route=no use-peer-dns=no comment="EasyHotSpot"}} '
                  f'else={{/ip dhcp-client enable [find interface="{on}"]}}')
        for _ in range(20):
            time.sleep(1.5)
            out = _run(cli, f'/ip dhcp-client print terse where interface="{on}"')
            m = re.search(r"address=(\d+\.\d+\.\d+\.\d+)/(\d+)", out)
            if m and ipaddress.IPv4Address(m.group(1)) in net.network:
                return m.group(1)
        placement = "static"                             # no lease from the box: a fixed address instead
    taken = set()
    with contextlib.suppress(Exception):
        from apps.network.services import read_leases
        taken |= {r.get("ip") for r in read_leases()}
    cands = [str(h) for h in list(net.network.hosts())[-40:-2][::-1] if str(h) not in taken and h != net.ip]
    used = (agent.call("addr_in_use", iface=box_port, ips=cands[:40], timeout=15) or {}).get("used") or {}
    pick = next((c for c in cands if c not in used), None)
    if not pick:
        raise AdoptError("No free address on the box's network for the router.")
    _run(cli, f'/ip address add address={pick}/{net.network.prefixlen} interface="{on}" comment="EasyHotSpot"')
    return pick
