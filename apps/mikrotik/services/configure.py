"""Configure a MikroTik from the box, with the conflicts worked out before anything is sent.

Everything here is a *plan*: the box reads the router (one API session), and a recipe turns what you chose into
plain-words steps plus the RouterOS commands that do them. While it plans, it checks what would clash, and says so:

    block   it would break something and is not sent (an address that overlaps another network, the port the box
            reaches the router through, a port forward on WinBox's own port…)
    fix     a clash the plan takes care of by itself (the port leaves its bridge first, its old address goes,
            NAT and the WAN list are added when missing…)
    warn    worth knowing (the devices on that port lose their DHCP, this is the router's only internet line…)
    ok      already in place, nothing to do

A plan is applied as a ConfigJob in "script" mode: the router's configuration is recorded first (a version you can
put back), the commands go with the 5-minute safety switch, and the result is recorded again.

Recipes: the port's role (internet: DHCP, static or PPPoE · LAN · its own network · off), name & time, DNS, DHCP
server, port forward, router services, users, speed limit, address reservation, Wi-Fi, VLAN.
"""
import contextlib
import ipaddress
import re

from .routeros import api
from .versions import _q

PATHS = ["/interface", "/interface/bridge", "/interface/bridge/port", "/interface/list", "/interface/list/member",
         "/interface/vlan", "/interface/pppoe-client", "/interface/wireless", "/interface/wifi", "/ip/address",
         "/ip/dhcp-client", "/ip/dhcp-server", "/ip/dhcp-server/network", "/ip/dhcp-server/lease", "/ip/pool",
         "/ip/route", "/ip/firewall/nat", "/ip/firewall/filter", "/ip/dns", "/ip/service", "/system/identity",
         "/system/clock", "/system/resource", "/user", "/user/group", "/queue/simple", "/system/ntp/client"]
PHYSICAL = {"ether", "sfp", "sfp-sfpplus", "wlan", "wifi", "lte", "combo", "wifiwave2", "w60g", "cap"}
TAG = "EHS"
ZONES = ["Africa/Banjul", "Africa/Dakar", "Africa/Abidjan", "Africa/Accra", "Africa/Lagos", "Africa/Conakry",
         "Africa/Bamako", "Africa/Freetown", "Africa/Monrovia", "Africa/Nairobi", "Africa/Johannesburg", "Africa/Cairo",
         "Europe/London", "Europe/Paris", "Europe/Berlin", "America/New_York", "America/Chicago", "America/Los_Angeles",
         "Asia/Dubai", "Asia/Kolkata", "Asia/Shanghai", "UTC"]
SPEEDS = ["512k", "1M", "2M", "3M", "5M", "10M", "20M", "30M", "50M", "100M"]
SERVICES = [("winbox", 8291), ("ssh", 22), ("api", 8728), ("api-ssl", 8729), ("www", 80), ("www-ssl", 443),
            ("telnet", 23), ("ftp", 21)]


def yes(v):
    return str(v).lower() in ("true", "yes", "1", "on")


def read(mt):
    """One API session: everything the recipes look at."""
    raw = {}
    with api(mt, timeout=15) as c:
        for p in PATHS:
            try:
                raw[p] = list(c.get_resource(p).get())
            except Exception:                                   # noqa: BLE001 — a package this router doesn't have
                raw[p] = []
    return State(raw, mt)


class State:
    def __init__(self, raw, mt):
        self.raw, self.mt = raw, mt

    def rows(self, path, **match):
        return [r for r in self.raw.get(path, []) if all(r.get(k) == v for k, v in match.items())]

    def one(self, path):
        return (self.raw.get(path) or [{}])[0]

    @property
    def major(self):
        v = self.one("/system/resource").get("version") or self.mt.version or "7"
        return int(re.match(r"\d+", v).group()) if re.match(r"\d+", v) else 7

    # ------------------------------------------------------------ interfaces
    def interfaces(self):
        return [r for r in self.rows("/interface") if r.get("name")]

    def names(self):
        return {r["name"] for r in self.interfaces()}

    def ports(self):
        """The router's own ports (Ethernet, SFP, Wi-Fi, LTE), in the router's order."""
        out = []
        for r in self.interfaces():
            t = (r.get("type") or "").lower()
            if t in PHYSICAL or t.startswith(("ether", "sfp", "wlan", "wifi")):
                out.append(r)
        return out

    def bridge_of(self, port):
        b = self.rows("/interface/bridge/port", interface=port)
        return b[0].get("bridge") if b else ""

    def bridges(self):
        return [r.get("name") for r in self.rows("/interface/bridge") if r.get("name")]

    def lists(self):
        return {r.get("name") for r in self.rows("/interface/list")}

    def in_list(self, lst, iface):
        return bool(self.rows("/interface/list/member", list=lst, interface=iface))

    def addresses(self, iface=None):
        out = []
        for a in self.rows("/ip/address"):
            if yes(a.get("dynamic")) or yes(a.get("disabled")):
                continue
            if iface and a.get("interface") != iface:
                continue
            with contextlib.suppress(ValueError):
                out.append((a.get("interface"), ipaddress.ip_interface(a.get("address", ""))))
        return out

    def dynamic_addresses(self, iface):
        return [a.get("address") for a in self.rows("/ip/address", interface=iface) if yes(a.get("dynamic"))]

    def networks(self, exclude=()):
        return [(i, a.network) for i, a in self.addresses() if i not in exclude]

    def mgmt(self):
        """The interface that holds the address the box uses to reach the router."""
        for i, a in self.addresses():
            if str(a.ip) == self.mt.host:
                return i
        for a in self.rows("/ip/address"):
            if (a.get("address") or "").split("/")[0] == self.mt.host:
                return a.get("interface")
        return ""

    def wans(self):
        """{interface: {"kind", "distance"}} — like Load balancing sees them."""
        out = {}
        for d in self.rows("/ip/dhcp-client"):
            if not yes(d.get("disabled")):
                out[d.get("interface")] = {"kind": "dhcp", "distance": int(d.get("default-route-distance") or 1)}
        for p in self.rows("/interface/pppoe-client"):
            if not yes(p.get("disabled")):
                out[p.get("name")] = {"kind": "pppoe", "distance": int(p.get("default-route-distance") or 1), "on": p.get("interface")}
        for r in self.rows("/ip/route"):
            if r.get("dst-address") == "0.0.0.0/0" and not yes(r.get("dynamic")) and r.get("gateway"):
                gw = r["gateway"].split(",")[0]
                iface = self._iface_for(gw) or gw
                out.setdefault(iface, {"kind": "static", "distance": int(r.get("distance") or 1), "gateway": gw})
        for m in self.rows("/interface/list/member", list="WAN"):
            out.setdefault(m.get("interface"), {"kind": "list", "distance": 1})
        return out

    def _iface_for(self, gw):
        with contextlib.suppress(ValueError):
            ip = ipaddress.ip_address(gw)
            for i, a in self.addresses():
                if ip in a.network:
                    return i
        return ""

    def next_distance(self, port=None):
        ds = [w["distance"] for i, w in self.wans().items() if i != port and w["kind"] != "list"]
        return (max(ds) + 1) if ds else 1

    def role(self, port):
        """What a port does now: wan · lan · net (its own network) · off · free."""
        r = next((x for x in self.interfaces() if x.get("name") == port), {})
        w = self.wans()
        ppp = [p.get("name") for p in self.rows("/interface/pppoe-client", interface=port)]
        info = {"port": port, "type": r.get("type", ""), "running": yes(r.get("running")), "disabled": yes(r.get("disabled")),
                "mac": r.get("mac-address", ""), "comment": r.get("comment", ""), "bridge": self.bridge_of(port),
                "addresses": [str(a) for _i, a in self.addresses(port)] + self.dynamic_addresses(port),
                "dhcp_server": bool(self.rows("/ip/dhcp-server", interface=port)), "pppoe": ppp}
        if info["disabled"]:
            info["kind"], info["label"] = "off", "Off"
        elif port in w or any(p in w for p in ppp):
            k = w.get(port) or w.get(ppp[0])
            info["kind"], info["label"] = "wan", {"dhcp": "Internet (DHCP)", "pppoe": "Internet (PPPoE)", "static": "Internet (fixed)",
                                                  "list": "Internet"}[k["kind"]]
            info["distance"] = k["distance"]
        elif info["bridge"]:
            info["kind"], info["label"] = "lan", f"LAN ({info['bridge']})"
        elif info["addresses"]:
            info["kind"], info["label"] = "net", f"Own network {info['addresses'][0]}"
        else:
            info["kind"], info["label"] = "free", "Not used"
        info["mgmt"] = port == self.mgmt()
        return info

    def masquerade(self, port=None):
        for r in self.rows("/ip/firewall/nat"):
            if r.get("chain") == "srcnat" and r.get("action") == "masquerade" and not yes(r.get("disabled")):
                if r.get("out-interface-list") == "WAN" or (port and r.get("out-interface") == port) or \
                        (not r.get("out-interface") and not r.get("out-interface-list") and not r.get("src-address")):
                    return True
        return False

    def wan_guarded(self):
        return any(r.get("chain") == "input" and r.get("action") == "drop" and r.get("in-interface-list") in ("WAN", "!LAN")
                   and not r.get("protocol") and not yes(r.get("disabled")) for r in self.rows("/ip/firewall/filter"))

    def unique(self, base, taken):
        name, n = base, 2
        while name in taken:
            name, n = f"{base}-{n}", n + 1
        return name

    def summary(self):
        ident = self.one("/system/identity").get("name", "")
        dns = self.one("/ip/dns")
        return {"identity": ident, "zone": self.one("/system/clock").get("time-zone-name", ""),
                "dns": dns.get("servers", ""), "remote": yes(dns.get("allow-remote-requests")),
                "wans": list(self.wans()), "bridges": self.bridges(), "mgmt": self.mgmt(), "major": self.major}


# ============================================================================== a plan
class Plan:
    def __init__(self, title):
        self.title, self.steps, self.issues, self.after = title, [], [], []

    def step(self, text, *cmds):
        self.steps.append({"text": text, "cmds": [c for c in cmds if c]})

    def _i(self, level, text):
        self.issues.append({"level": level, "text": text})

    def block(self, t):
        self._i("block", t)

    def fix(self, t):
        self._i("fix", t)

    def warn(self, t):
        self._i("warn", t)

    def ok(self, t):
        self._i("ok", t)

    @property
    def empty(self):
        return not self.steps

    @property
    def blocked(self):
        return any(i["level"] == "block" for i in self.issues)

    def script(self):
        out = []
        for s in self.steps:
            out.append(f"# {s['text']}")
            out.extend(s["cmds"])
        return "\n".join(out) + ("\n" if out else "")

    def json(self):
        return {"title": self.title, "steps": self.steps, "issues": self.issues, "blocked": self.blocked,
                "script": self.script(), "after": self.after, "empty": self.empty}


def _cidr(v, what="address"):
    try:
        a = ipaddress.ip_interface((v or "").strip())
    except ValueError:
        raise ValueError(f"“{v}” is not an {what} with its size, like 192.168.20.1/24") from None
    if a.version != 4 or a.network.prefixlen > 30 or a.ip in (a.network.network_address, a.network.broadcast_address):
        raise ValueError(f"{v}: choose a host address inside a network of /30 or bigger, like 192.168.20.1/24")
    return a


def _ip(v, what="address"):
    try:
        return ipaddress.ip_address((v or "").strip())
    except ValueError:
        raise ValueError(f"“{v}” is not an IP {what}") from None


def _overlap(st, net, plan, exclude=()):
    for i, other in st.networks(exclude=exclude):
        if net.overlaps(other):
            plan.block(f"{net} overlaps {other} on {i}. Pick another network (for example {_free_net(st)}).")
            return True
    return False


def _free_net(st):
    used = [n for _i, n in st.networks()]
    for third in range(10, 250, 10):
        n = ipaddress.ip_network(f"192.168.{third}.0/24")
        if not any(n.overlaps(u) for u in used):
            return f"192.168.{third}.1/24"
    return "10.20.0.1/24"


def _leave(st, port, plan, keep):
    """Take a port out of what it did before (keep: what stays — "bridge", "address", "dhcp", "pppoe")."""
    info = st.role(port)
    q = _q(port)
    if info["bridge"] and "bridge" not in keep:
        plan.step(f"Take {port} out of bridge {info['bridge']}", f"/interface bridge port remove [find interface={q}]")
        plan.fix(f"{port} is in bridge {info['bridge']}: it leaves the bridge first.")
    if "address" not in keep and st.addresses(port):
        plan.step(f"Remove {', '.join(str(a) for _i, a in st.addresses(port))} from {port}", f"/ip address remove [find interface={q}]")
        plan.fix(f"{port} had the address {', '.join(str(a) for _i, a in st.addresses(port))}: it is taken off.")
    if st.rows("/ip/dhcp-server", interface=port) and "dhcp" not in keep:
        plan.step(f"Stop the DHCP server on {port}", f"/ip dhcp-server remove [find interface={q}]")
        plan.warn(f"The DHCP server on {port} stops: devices there get no new addresses from the router.")
    if st.rows("/ip/dhcp-client", interface=port) and "dhcp-client" not in keep:
        plan.step(f"Stop getting an address by DHCP on {port}", f"/ip dhcp-client remove [find interface={q}]")
    for p in st.rows("/interface/pppoe-client", interface=port):
        if "pppoe" not in keep:
            plan.step(f"Remove the PPPoE connection {p.get('name')}", f"/interface pppoe-client remove [find name={_q(p.get('name'))}]")
    for lst in ("WAN", "LAN"):
        if st.in_list(lst, port) and lst not in keep:
            plan.step(f"Take {port} off the {lst} list", f"/interface list member remove [find list={lst} interface={q}]")


def _ensure_list(st, plan, lst, iface):
    if lst not in st.lists():
        plan.step(f"Create the interface list {lst}", f"/interface list add name={lst}")
    if not st.in_list(lst, iface):
        plan.step(f"Put {iface} on the {lst} list", f"/interface list member add list={lst} interface={_q(iface)}")


def _mgmt_check(st, port, plan, new_role):
    info = st.role(port)
    mg = st.mgmt()
    if port == mg and new_role != info["kind"]:
        plan.block(f"The box reaches {st.mt.name} through {port} ({st.mt.host}). Changing what {port} does would cut "
                   f"the box off: move the box's cable to another LAN port first, or change it in WinBox.")
        return True
    if mg and info["bridge"] == mg and new_role in ("wan", "net", "off"):
        plan.warn(f"{port} is part of {mg}, where the box reaches the router. If the box's own cable is in {port}, it "
                  f"loses the router — the safety switch then puts everything back after 5 minutes.")
    return False


# ============================================================================== recipes
def f(name, label, type="text", value="", options=None, help="", show=None, required=False, placeholder=""):
    return {"name": name, "label": label, "type": type, "value": value, "options": options or [], "help": help,
            "show": show or {}, "required": required, "placeholder": placeholder}


def port_fields(st, port=""):
    info = st.role(port) if port else {}
    kind = info.get("kind", "lan")
    w = st.wans().get(port, {})
    addr = next((str(a) for _i, a in st.addresses(port)), "") if port else ""
    bridges = st.bridges()
    return [
        f("port", "Port", "select", port, [[p["name"], p["name"] + (f" — {p.get('comment')}" if p.get("comment") else "")] for p in st.ports()]),
        f("role", "What it is for", "select", {"free": "lan", "net": "net"}.get(kind, kind),
          [["wan", "Internet line (WAN)"], ["lan", "Part of the LAN (a bridge)"], ["net", "Its own network, with DHCP"], ["off", "Switched off"]]),
        f("method", "How it gets the internet", "select", w.get("kind") if w.get("kind") in ("dhcp", "static", "pppoe") else "dhcp",
          [["dhcp", "Automatic (DHCP from the modem)"], ["static", "Fixed address from the provider"], ["pppoe", "PPPoE (user name and password)"]],
          show={"role": "wan"}),
        f("address", "Address/size", value=addr if w.get("kind") == "static" else "", placeholder="41.223.10.2/29", show={"role": "wan", "method": "static"}),
        f("gateway", "Gateway", value=w.get("gateway", ""), placeholder="41.223.10.1", show={"role": "wan", "method": "static"}),
        f("dns", "DNS servers", value="", placeholder="1.1.1.1,8.8.8.8 (empty: keep)", show={"role": "wan", "method": "static"}),
        f("user", "PPPoE user", show={"role": "wan", "method": "pppoe"}),
        f("password", "PPPoE password", "password", show={"role": "wan", "method": "pppoe"}),
        f("guard", "Protect the router from the internet on this line (drop what comes in, except replies)", "check",
          not st.wan_guarded(), show={"role": "wan"}),
        f("balance", "I will use it for load balancing", "check", False, show={"role": "wan"},
          help="The plan gives it its own route distance; then open Load balancing to share the traffic."),
        f("bridge", "Bridge", "select", info.get("bridge") or (bridges[0] if bridges else "new"),
          [[b, b] for b in bridges] + [["new", "A new bridge"]], show={"role": "lan"}),
        f("net", "The router's address on it", value=addr if kind == "net" else _free_net(st), show={"role": "net"}),
        f("dhcp", "Hand out addresses (DHCP server)", "check", True, show={"role": "net"}),
    ]


def plan_port(st, v):
    port, role = v.get("port", ""), v.get("role", "")
    p = Plan(f"{port}: {dict(wan='internet line', lan='LAN', net='its own network', off='off').get(role, role)}")
    if port not in st.names():
        p.block(f"{st.mt.name} has no port {port or '(none chosen)'}.")
        return p
    if _mgmt_check(st, port, p, role):
        return p
    info, q = st.role(port), _q(port)
    if info["disabled"] and role != "off":
        p.step(f"Switch {port} on", f"/interface set [find name={q}] disabled=no")
    if role == "wan":
        method = v.get("method", "dhcp")
        keep = {"dhcp-client"} if method == "dhcp" else {"pppoe"} if method == "pppoe" else set()
        _leave(st, port, p, keep | {"WAN"})
        old = st.wans().get(port, {})
        if old.get("kind") == "static" and old.get("gateway"):
            p.step(f"Remove the old route through {old['gateway']}",
                   f"/ip route remove [find dst-address=0.0.0.0/0 gateway={old['gateway']}]")
        wans = {i: w for i, w in st.wans().items() if i not in (port, *info["pppoe"])}
        dist = st.next_distance(port) if wans else 1
        if wans:
            p.ok(f"{len(wans)} other internet line(s) ({', '.join(wans)}): this one gets route distance {dist}, so they "
                 f"don't fight over the default route{' — Load balancing then shares the traffic' if yes(v.get('balance')) else ' (the first is used, this one takes over when it fails)'}.")
        iface = port
        if method == "dhcp":
            if st.rows("/ip/dhcp-client", interface=port):
                p.step(f"Get the internet address on {port} by DHCP (route distance {dist})",
                       f"/ip dhcp-client set [find interface={q}] add-default-route=yes default-route-distance={dist} use-peer-dns=yes disabled=no")
            else:
                p.step(f"Get the internet address on {port} by DHCP (route distance {dist})",
                       f"/ip dhcp-client add interface={q} add-default-route=yes default-route-distance={dist} use-peer-dns=yes disabled=no comment={_q(TAG + ' WAN')}")
        elif method == "static":
            try:
                a, gw = _cidr(v.get("address")), _ip(v.get("gateway"), "gateway")
            except ValueError as e:
                p.block(str(e))
                return p
            if gw not in a.network or gw == a.ip:
                p.block(f"The gateway {gw} must be another address inside {a.network}.")
                return p
            if _overlap(st, a.network, p, exclude=(port,)):
                return p
            p.step(f"Give {port} the address {a}", f"/ip address add address={a} interface={q} comment={_q(TAG + ' WAN')}")
            p.step(f"Send the internet through {gw} (distance {dist})",
                   f"/ip route add dst-address=0.0.0.0/0 gateway={gw} distance={dist} comment={_q(TAG + ' WAN ' + port)}")
            dns = [x.strip() for x in (v.get("dns") or "").split(",") if x.strip()]
            if dns:
                try:
                    [_ip(x, "DNS server") for x in dns]
                except ValueError as e:
                    p.block(str(e))
                    return p
                p.step(f"Use the DNS servers {', '.join(dns)}", f"/ip dns set servers={','.join(dns)}")
        elif method == "pppoe":
            if not v.get("user"):
                p.block("Type the PPPoE user name the provider gave you.")
                return p
            iface = st.unique(f"pppoe-{port}", st.names()) if not info["pppoe"] else info["pppoe"][0]
            cmd = "set [find name=%s]" % _q(iface) if info["pppoe"] else f"add name={_q(iface)}"
            p.step(f"Dial PPPoE on {port} as {v['user']} (distance {dist})",
                   f"/interface pppoe-client {cmd} interface={q} user={_q(v['user'])} password={_q(v.get('password', ''))} "
                   f"add-default-route=yes default-route-distance={dist} use-peer-dns=yes disabled=no")
        _ensure_list(st, p, "WAN", iface)
        if st.masquerade(iface):
            p.ok("NAT already lets the LANs out through internet lines.")
        else:
            p.step("Let the LANs out to the internet (NAT)",
                   f"/ip firewall nat add chain=srcnat out-interface-list=WAN action=masquerade comment={_q(TAG + ': internet for the LANs')}")
            p.fix("There was no NAT for this line: it is added.")
        if yes(v.get("guard")) and not st.wan_guarded():
            box = st.mt.box_address
            p.step("Protect the router from the internet", *(
                ([f"/ip firewall filter add chain=input src-address={box} action=accept comment={_q(TAG + ': the box')}"] if box else []) + [
                    f"/ip firewall filter add chain=input in-interface-list=WAN connection-state=established,related action=accept comment={_q(TAG + ': replies')}",
                    f"/ip firewall filter add chain=input in-interface-list=WAN action=drop comment={_q(TAG + ': nothing else from the internet')}"]))
        elif st.wan_guarded():
            p.ok("The router already drops what the internet sends it.")
        if yes(v.get("balance")):
            p.after.append({"text": "Open Load balancing to share the traffic over the lines", "url": f"/mikrotik/{st.mt.pk}/balance/"})
        if info["kind"] == "lan":
            p.warn(f"The devices plugged into {port} leave the LAN.")
    elif role == "lan":
        b = v.get("bridge") or "new"
        if b == "new" or b not in st.bridges():
            b = st.unique("bridge-lan", st.names())
            p.step(f"Create the bridge {b}", f"/interface bridge add name={b} comment={_q(TAG + ' LAN')}")
            p.warn(f"The new bridge {b} has no address yet: give it one with “Its own network” on the bridge, or pick an existing bridge.")
        if info["bridge"] == b:
            p.ok(f"{port} is already part of {b}.")
        _leave(st, port, p, {"bridge"} if info["bridge"] == b else set())
        if info["bridge"] != b:
            p.step(f"Put {port} into {b}", f"/interface bridge port add bridge={_q(b)} interface={q}")
        if info["kind"] == "wan":
            p.warn(f"{port} stops being an internet line" + (" — it is the router's only one." if len(st.wans()) == 1 else "."))
        if "LAN" in st.lists() or "WAN" in st.lists():
            _ensure_list(st, p, "LAN", b)
    elif role == "net":
        try:
            a = _cidr(v.get("net"))
        except ValueError as e:
            p.block(str(e))
            return p
        if _overlap(st, a.network, p, exclude=(port,)):
            return p
        _leave(st, port, p, set())
        p.step(f"Give {port} the address {a}", f"/ip address add address={a} interface={q} comment={_q(TAG + ' network')}")
        if yes(v.get("dhcp", True)):
            _dhcp_steps(st, p, port, a, "1h", str(a.ip))
        _ensure_list(st, p, "LAN", port)
        if info["kind"] == "wan":
            p.warn(f"{port} stops being an internet line.")
    elif role == "off":
        _leave(st, port, p, {"bridge", "address", "dhcp", "dhcp-client", "pppoe", "WAN", "LAN"})
        if info["disabled"]:
            p.ok(f"{port} is already off.")
        else:
            p.step(f"Switch {port} off", f"/interface set [find name={q}] disabled=yes")
            if info["kind"] == "wan":
                p.warn(f"{port} is an internet line: it stops carrying traffic.")
    else:
        p.block("Choose what the port is for.")
    return p


def _dhcp_range(a):
    """A sensible range in a's network that leaves the router's own address (and the first few) out."""
    hosts = list(a.network.hosts())
    if len(hosts) < 3:
        return None
    first, last = hosts[0], hosts[-1]
    skip = 9 if len(hosts) > 40 else 1
    if a.ip <= hosts[skip]:                                  # router at the start (.1): hand out .10 … .254
        return hosts[max(skip, hosts.index(a.ip) + 1)], last
    if a.ip == last:                                         # router at the end (.254): .10 … .253
        return hosts[skip], hosts[-2]
    mid = hosts[len(hosts) // 2]
    return (a.ip + 1, last) if a.ip < mid else (first + skip, a.ip - 1)


def _dhcp_steps(st, p, iface, a, lease, dns):
    rng = _dhcp_range(a)
    if not rng:
        p.warn(f"{a.network} is too small for a DHCP server: give devices addresses by hand.")
        return
    lo, hi = rng
    pool = st.unique(f"ehs-{iface}", {x.get("name") for x in st.rows("/ip/pool")})
    srv = st.unique(f"ehs-{iface}", {x.get("name") for x in st.rows("/ip/dhcp-server")})
    p.step(f"Hand out {lo}-{hi} on {iface} for {lease}",
           f"/ip pool add name={pool} ranges={lo}-{hi}",
           f"/ip dhcp-server add name={srv} interface={_q(iface)} address-pool={pool} lease-time={lease} disabled=no",
           f"/ip dhcp-server network add address={a.network} gateway={a.ip} dns-server={dns} comment={_q(TAG)}")


# ------------------------------------------------------------------ the other recipes
def identity_fields(st):
    s = st.summary()
    ntp = st.one("/system/ntp/client")
    zones = ZONES if s["zone"] in ZONES or not s["zone"] else [s["zone"]] + ZONES
    return [f("name", "Router name", value=s["identity"], required=True),
            f("zone", "Time zone", "select", s["zone"] or "Africa/Banjul", [[z, z] for z in zones]),
            f("ntp", "Time servers", value=ntp.get("servers") or "pool.ntp.org", help="Names or addresses, comma between")]


def plan_identity(st, v):
    p = Plan("Name & time")
    name = (v.get("name") or "").strip()
    if not re.match(r"^[\w .-]{1,60}$", name):
        p.block("Use letters, digits, spaces, dots or dashes for the name.")
        return p
    if name != st.summary()["identity"]:
        p.step(f"Call the router “{name}”", f"/system identity set name={_q(name)}")
    if v.get("zone") and v["zone"] != st.summary()["zone"]:
        p.step(f"Use the time zone {v['zone']}", f"/system clock set time-zone-autodetect=no time-zone-name={v['zone']}")
    servers = [x.strip() for x in (v.get("ntp") or "").split(",") if x.strip()]
    if servers:
        if st.major >= 7:
            p.step(f"Keep the clock right from {', '.join(servers)}", f"/system ntp client set enabled=yes servers={','.join(servers)}")
        else:
            ips = [x for x in servers if re.match(r"^\d+\.\d+\.\d+\.\d+$", x)]
            if not ips:
                p.block("RouterOS 6 needs time servers as IP addresses (for example 162.159.200.1).")
                return p
            p.step(f"Keep the clock right from {', '.join(ips[:2])}",
                   f"/system ntp client set enabled=yes primary-ntp={ips[0]}" + (f" secondary-ntp={ips[1]}" if len(ips) > 1 else ""))
    if not p.steps:
        p.ok("Already set like this.")
    return p


def dns_fields(st):
    s = st.summary()
    return [f("servers", "DNS servers", value=s["dns"] or "1.1.1.1,8.8.8.8"),
            f("remote", "Devices may use the router as their DNS (cache)", "check", s["remote"])]


def plan_dns(st, v):
    p = Plan("DNS")
    servers = [x.strip() for x in (v.get("servers") or "").split(",") if x.strip()]
    try:
        [_ip(x, "DNS server") for x in servers]
    except ValueError as e:
        p.block(str(e))
        return p
    remote = yes(v.get("remote"))
    p.step(f"Use {', '.join(servers) or 'the provider’s DNS'}" + (", and answer devices on the LAN" if remote else ""),
           f"/ip dns set servers={','.join(servers)} allow-remote-requests={'yes' if remote else 'no'}")
    if remote and st.wans() and not st.wan_guarded():
        if not any(r.get("dst-port") == "53" and r.get("in-interface-list") == "WAN" for r in st.rows("/ip/firewall/filter")):
            p.step("Keep the DNS closed to the internet",
                   f"/ip firewall filter add chain=input in-interface-list=WAN protocol=udp dst-port=53 action=drop comment={_q(TAG + ': no open DNS')}",
                   f"/ip firewall filter add chain=input in-interface-list=WAN protocol=tcp dst-port=53 action=drop comment={_q(TAG + ': no open DNS')}")
            p.fix("The router would answer DNS from the internet too (attackers use open resolvers): port 53 is closed on the WAN.")
    return p


def _lan_ifaces(st):
    wans = set(st.wans())
    return [(i, a) for i, a in st.addresses() if i not in wans]


def dhcp_fields(st):
    lans = _lan_ifaces(st)
    return [f("iface", "Network", "select", lans[0][0] if lans else "", [[i, f"{i} — {a}"] for i, a in lans]),
            f("start", "From", placeholder="(automatic)"), f("end", "To", placeholder="(automatic)"),
            f("lease", "Each address for", "select", "1h", [["30m", "30 minutes"], ["1h", "1 hour"], ["12h", "12 hours"], ["1d", "1 day"], ["3d", "3 days"]]),
            f("dns", "DNS the devices get", "select", "router", [["router", "The router"], ["box", "This box"], ["custom", "Other…"]]),
            f("dns_custom", "DNS servers", placeholder="1.1.1.1,8.8.8.8", show={"dns": "custom"})]


def plan_dhcp(st, v):
    iface = v.get("iface", "")
    p = Plan(f"DHCP on {iface}")
    addrs = [a for i, a in st.addresses(iface)]
    if not addrs:
        p.block(f"{iface or 'That network'} has no address: give it one first (Ports, “Its own network”).")
        return p
    a = addrs[0]
    dns = {"router": str(a.ip), "box": st.mt.box_address or str(a.ip)}.get(v.get("dns"), (v.get("dns_custom") or "").replace(" ", ""))
    try:
        [_ip(x, "DNS server") for x in dns.split(",") if x]
        lo = _ip(v["start"]) if v.get("start") else None
        hi = _ip(v["end"]) if v.get("end") else None
    except ValueError as e:
        p.block(str(e))
        return p
    for x in (lo, hi):
        if x and x not in a.network:
            p.block(f"{x} is not inside {a.network}.")
            return p
    if lo and hi and lo > hi:
        p.block("The range must start before it ends.")
        return p
    if lo and hi and lo <= a.ip <= hi:
        p.block(f"The router's own address {a.ip} is inside the range: start after it or end before it.")
        return p
    for sl in st.rows("/ip/dhcp-server/lease"):
        with contextlib.suppress(ValueError):
            ip = ipaddress.ip_address(sl.get("address", ""))
            if lo and hi and lo <= ip <= hi and not yes(sl.get("dynamic")):
                p.warn(f"{ip} ({sl.get('host-name') or sl.get('mac-address')}) is reserved inside the range: fine, the router skips it.")
    srv = st.rows("/ip/dhcp-server", interface=iface)
    if srv:
        s = srv[0]
        if lo and hi:
            p.step(f"Hand out {lo}-{hi}", f"/ip pool set [find name={_q(s.get('address-pool'))}] ranges={lo}-{hi}")
        p.step(f"Lease time {v.get('lease', '1h')}", f"/ip dhcp-server set [find interface={_q(iface)}] lease-time={v.get('lease', '1h')} disabled=no")
        if st.rows("/ip/dhcp-server/network", address=str(a.network)):
            p.step(f"Give devices the DNS {dns}", f"/ip dhcp-server network set [find address={a.network}] gateway={a.ip} dns-server={dns}")
        else:
            p.step(f"Give devices the gateway {a.ip} and the DNS {dns}", f"/ip dhcp-server network add address={a.network} gateway={a.ip} dns-server={dns}")
        p.ok(f"{iface} already has a DHCP server: it is updated, not doubled.")
    else:
        if lo and hi:
            pool = st.unique(f"ehs-{iface}", {x.get("name") for x in st.rows("/ip/pool")})
            name = st.unique(f"ehs-{iface}", {x.get("name") for x in st.rows("/ip/dhcp-server")})
            p.step(f"Hand out {lo}-{hi} on {iface} for {v.get('lease', '1h')}", f"/ip pool add name={pool} ranges={lo}-{hi}",
                   f"/ip dhcp-server add name={name} interface={_q(iface)} address-pool={pool} lease-time={v.get('lease', '1h')} disabled=no",
                   f"/ip dhcp-server network add address={a.network} gateway={a.ip} dns-server={dns}")
        else:
            _dhcp_steps(st, p, iface, a, v.get("lease", "1h"), dns)
    others = [r for r in st.rows("/ip/dhcp-server") if r.get("interface") != iface and yes(r.get("disabled")) is False]
    if others:
        p.ok(f"Other DHCP servers stay as they are ({', '.join(r.get('interface') for r in others)}).")
    return p


def forward_fields(st):
    return [f("proto", "Protocol", "select", "tcp", [["tcp", "TCP"], ["udp", "UDP"], ["both", "Both"]]),
            f("ext", "Port on the internet side", "number", "", placeholder="8080", required=True),
            f("to", "To the device", placeholder="192.168.88.20", required=True,
              options=[[lease.get("address"), f"{lease.get('address')} — {lease.get('host-name') or lease.get('mac-address')}"]
                       for lease in st.rows("/ip/dhcp-server/lease") if lease.get("address")][:60]),
            f("port", "Its port", "number", "", placeholder="(same)"),
            f("name", "What is it", placeholder="Camera recorder")]


def plan_forward(st, v):
    p = Plan("Port forward")
    try:
        ext = int(v.get("ext") or 0)
        to = _ip(v.get("to"), "device address")
        port = int(v.get("port") or ext)
    except ValueError as e:
        p.block(str(e) if "address" in str(e) else "Ports are numbers from 1 to 65535.")
        return p
    if not (0 < ext < 65536 and 0 < port < 65536):
        p.block("Ports are numbers from 1 to 65535.")
        return p
    if "WAN" not in st.lists():
        p.block("Mark the internet port first (Ports above: “Internet line”): a forward needs to know which side is the internet.")
        return p
    protos = ["tcp", "udp"] if v.get("proto") == "both" else [v.get("proto") or "tcp"]
    svc = {n: int(s.get("port") or d) for n, d in SERVICES for s in st.rows("/ip/service", name=n) if not yes(s.get("disabled"))}
    for n, sp in svc.items():
        if sp == ext and "tcp" in protos:
            p.block(f"The router's own {n} listens on {ext}: forwarding it would take {n} away from the internet side "
                    f"(or worse, from you). Use another outside port, like {ext + 10000 if ext < 55535 else ext - 1000}.")
            return p
    for r in st.rows("/ip/firewall/nat", chain="dstnat"):
        if r.get("dst-port") == str(ext) and r.get("protocol") in protos and not yes(r.get("disabled")):
            p.block(f"{r.get('protocol').upper()} {ext} is already forwarded to {r.get('to-addresses')}"
                    f"{' (' + r.get('comment') + ')' if r.get('comment') else ''}. Pick another outside port, or remove that one in WinBox.")
            return p
    if not any(to in n for _i, n in _lan_ifaces_nets(st)):
        p.warn(f"{to} is in none of the router's LANs: check the address.")
    name = (v.get("name") or f"to {to}:{port}").strip()[:60]
    p.step(f"Forward {'/'.join(x.upper() for x in protos)} {ext} from the internet to {to}:{port}", *[
        f"/ip firewall nat add chain=dstnat in-interface-list=WAN protocol={pr} dst-port={ext} action=dst-nat "
        f"to-addresses={to} to-ports={port} comment={_q(TAG + ': ' + name)}" for pr in protos])
    if st.wan_guarded():
        p.ok("The router stays closed to the internet: a forward goes to the device, not to the router.")
    if not st.masquerade():
        p.warn("There is no NAT out to the internet: the device's replies may not get out.")
    return p


def _lan_ifaces_nets(st):
    return [(i, a.network) for i, a in _lan_ifaces(st)]


def services_fields(st):
    out = []
    for n, d in SERVICES:
        row = (st.rows("/ip/service", name=n) or [None])[0]
        if row is None:
            continue
        cur = "off" if yes(row.get("disabled")) else ("lan" if row.get("address") else "any")
        out.append(f(n, f"{n} (port {row.get('port') or d})", "select", cur,
                     [["any", "On, from anywhere"], ["lan", "On, from the LANs and this box only"], ["off", "Off"]]))
    return out


def plan_services(st, v):
    p = Plan("Router services")
    lans = ",".join(sorted({str(n) for _i, n in _lan_ifaces_nets(st)} | ({f"{st.mt.box_address}/32"} if st.mt.box_address else set())))
    for n, _d in SERVICES:
        row = (st.rows("/ip/service", name=n) or [None])[0]
        want = v.get(n)
        if row is None or not want:
            continue
        cur = "off" if yes(row.get("disabled")) else ("lan" if row.get("address") else "any")
        if want == cur:
            continue
        if n in ("api", "ssh") and want == "off":
            p.block(f"The box talks to the router over {n} ({'everything' if n == 'api' else 'versions and the terminal'}): it stays on. "
                    f"Choose “from the LANs and this box only” to close it to the internet.")
            continue
        if want == "off":
            p.step(f"Switch {n} off", f"/ip service set [find name={n}] disabled=yes")
        elif want == "any":
            p.step(f"Let {n} in from anywhere", f"/ip service set [find name={n}] disabled=no address=\"\"")
            if n in ("telnet", "ftp", "www"):
                p.warn(f"{n} sends passwords unencrypted.")
        else:
            if not lans:
                p.block("The router has no LAN address to allow.")
                continue
            p.step(f"Let {n} in from {lans} only", f"/ip service set [find name={n}] disabled=no address={lans}")
            if n == "winbox" and st.mt.box_address is None:
                p.warn("WinBox from the internet stops: use it from the LAN.")
    if not p.steps and not p.blocked:
        p.ok("Already set like this.")
    return p


def user_fields(st):
    groups = [g.get("name") for g in st.rows("/user/group") if g.get("name")] or ["full", "write", "read"]
    return [f("name", "User name", required=True), f("group", "Can", "select", "read" if "read" in groups else groups[0],
                                                     [[g, {"full": "everything (full)", "write": "change settings (write)", "read": "only look (read)"}.get(g, g)] for g in groups]),
            f("password", "Password", "password", required=True, help="At least 10 characters")]


def plan_user(st, v):
    p = Plan("A user on the router")
    name, pw = (v.get("name") or "").strip(), v.get("password") or ""
    if not re.match(r"^[\w.-]{1,32}$", name):
        p.block("Use letters, digits, dots or dashes for the user name.")
        return p
    if name == st.mt.username:
        p.block(f"{name} is the box's own login on this router: change it under Overview, or the box loses the router.")
        return p
    if len(pw) < 10:
        p.block("Use a password of at least 10 characters.")
        return p
    if st.rows("/user", name=name):
        p.step(f"Change {name}'s password and rights ({v.get('group')})", f"/user set [find name={_q(name)}] group={v.get('group')} password={_q(pw)}")
        p.warn(f"{name} already exists: its password changes.")
    else:
        p.step(f"Add the user {name} ({v.get('group')})", f"/user add name={_q(name)} group={v.get('group')} password={_q(pw)}")
    return p


def queue_fields(st):
    opts = [[str(n), f"{n} — everyone on {i}"] for i, n in _lan_ifaces_nets(st)]
    opts += [[f"{lease.get('address')}/32", f"{lease.get('address')} — {lease.get('host-name') or lease.get('mac-address')}"]
             for lease in st.rows("/ip/dhcp-server/lease") if lease.get("address")][:60]
    return [f("target", "Who", "select", opts[0][0] if opts else "", opts),
            f("down", "Download at most", "select", "10M", [[s, s + "bit/s"] for s in SPEEDS]),
            f("up", "Upload at most", "select", "5M", [[s, s + "bit/s"] for s in SPEEDS]),
            f("name", "Name", placeholder="(from who)")]


def plan_queue(st, v):
    p = Plan("Speed limit")
    try:
        target = ipaddress.ip_network(v.get("target") or "", strict=False)
    except ValueError:
        p.block("Choose who to limit.")
        return p
    for s in (v.get("down"), v.get("up")):
        if s not in SPEEDS:
            p.block("Choose the speeds from the lists.")
            return p
    name = (v.get("name") or f"limit {target}").strip()[:50]
    same = [q for q in st.rows("/queue/simple") if (q.get("target") or "").split(",")[0] in (str(target), str(target.network_address))]
    if same:
        p.step(f"Change {same[0].get('name')}: {v['down']} down, {v['up']} up",
               f"/queue simple set [find name={_q(same[0].get('name'))}] max-limit={v['up']}/{v['down']}")
        p.fix(f"{target} already had a limit ({same[0].get('max-limit')}): it is changed, not doubled.")
    else:
        if any(q.get("name") == name for q in st.rows("/queue/simple")):
            name = st.unique(name, {q.get("name") for q in st.rows("/queue/simple")})
        p.step(f"Limit {target}: {v['down']} down, {v['up']} up",
               f"/queue simple add name={_q(name)} target={target} max-limit={v['up']}/{v['down']} comment={_q(TAG)}")
        wide = [q for q in st.rows("/queue/simple") if q.get("target") and not yes(q.get("disabled"))]
        for q in wide:
            with contextlib.suppress(ValueError):
                if target.subnet_of(ipaddress.ip_network(q["target"].split(",")[0], strict=False)) and str(target) != q["target"]:
                    p.warn(f"{q.get('name')} ({q.get('target')}) comes first and covers {target}: the router uses the first queue that matches.")
    return p


def reserve_fields(st):
    leases = [lease for lease in st.rows("/ip/dhcp-server/lease") if yes(lease.get("dynamic")) and lease.get("address")]
    return [f("lease", "Device", "select", leases[0]["address"] if leases else "",
              [[lease["address"], f"{lease['address']} — {lease.get('host-name') or ''} {lease.get('mac-address', '')}"] for lease in leases]),
            f("name", "Name it", placeholder="Reception printer")]


def plan_reserve(st, v):
    p = Plan("Keep a device on its address")
    lease = next((x for x in st.rows("/ip/dhcp-server/lease") if x.get("address") == v.get("lease")), None)
    if not lease:
        p.block("Choose a device that got its address from the router.")
        return p
    p.step(f"Keep {lease.get('host-name') or lease.get('mac-address')} on {lease['address']}",
           f"/ip dhcp-server lease make-static [find address={lease['address']} dynamic=yes]",
           f"/ip dhcp-server lease set [find address={lease['address']}] comment={_q(v.get('name') or lease.get('host-name') or 'kept')}")
    return p


def wifi_fields(st):
    radios = [(r.get("name"), r.get("configuration.ssid") or r.get("ssid") or "") for r in st.rows("/interface/wifi")] or \
             [(r.get("name"), r.get("ssid", "")) for r in st.rows("/interface/wireless")]
    return [f("iface", "Radio", "select", radios[0][0] if radios else "", [[n, f"{n} — {s or 'no name'}"] for n, s in radios]),
            f("ssid", "Wi-Fi name", value=radios[0][1] if radios else "", required=True),
            f("password", "Password", "password", help="8 to 63 characters (WPA2/WPA3)")]


def plan_wifi(st, v):
    p = Plan("Wi-Fi")
    iface, ssid, pw = v.get("iface", ""), (v.get("ssid") or "").strip(), v.get("password") or ""
    new = [r for r in st.rows("/interface/wifi") if r.get("name") == iface]
    old = [r for r in st.rows("/interface/wireless") if r.get("name") == iface]
    if not (new or old):
        p.block("This router has no Wi-Fi radio the box can set.")
        return p
    if not 1 <= len(ssid) <= 32:
        p.block("The Wi-Fi name is 1 to 32 characters.")
        return p
    if pw and not 8 <= len(pw) <= 63:
        p.block("A Wi-Fi password is 8 to 63 characters.")
        return p
    if new:
        p.step(f"Name {iface} “{ssid}”" + (" with a new password" if pw else ""),
               f"/interface wifi set [find name={_q(iface)}] configuration.ssid={_q(ssid)}"
               + (f" security.authentication-types=wpa2-psk,wpa3-psk security.passphrase={_q(pw)}" if pw else ""))
    else:
        prof = old[0].get("security-profile") or "default"
        p.step(f"Name {iface} “{ssid}”", f"/interface wireless set [find name={_q(iface)}] ssid={_q(ssid)}")
        if pw:
            p.step(f"New password (profile {prof})",
                   f"/interface wireless security-profiles set [find name={_q(prof)}] mode=dynamic-keys authentication-types=wpa2-psk "
                   f"wpa2-pre-shared-key={_q(pw)}")
            others = [r.get("name") for r in st.rows("/interface/wireless") if (r.get("security-profile") or "default") == prof and r.get("name") != iface]
            if others:
                p.warn(f"The profile {prof} is shared with {', '.join(others)}: their password changes too.")
    if pw:
        p.warn("Phones and laptops on this Wi-Fi need the new password to reconnect.")
    return p


def vlan_fields(st):
    return [f("parent", "On the port or bridge", "select", (st.bridges() or [p["name"] for p in st.ports()] or [""])[0],
              [[n, n] for n in st.bridges() + [p["name"] for p in st.ports()]]),
            f("vid", "VLAN number", "number", "", placeholder="20", required=True),
            f("name", "Name", placeholder="vlan20 (automatic)"),
            f("net", "The router's address on it", value=_free_net(st)),
            f("dhcp", "Hand out addresses (DHCP server)", "check", True)]


def plan_vlan(st, v):
    p = Plan("VLAN")
    try:
        vid = int(v.get("vid") or 0)
    except ValueError:
        vid = 0
    if not 1 <= vid <= 4094:
        p.block("A VLAN number is 1 to 4094.")
        return p
    parent = v.get("parent", "")
    if parent not in st.names():
        p.block("Choose the port or bridge the VLAN runs on.")
        return p
    for r in st.rows("/interface/vlan"):
        if r.get("interface") == parent and str(r.get("vlan-id")) == str(vid):
            p.block(f"{parent} already carries VLAN {vid} ({r.get('name')}).")
            return p
    name = (v.get("name") or f"vlan{vid}").strip()
    if name in st.names():
        p.block(f"There is already an interface called {name}.")
        return p
    p.step(f"Make VLAN {vid} on {parent} ({name})", f"/interface vlan add interface={_q(parent)} vlan-id={vid} name={_q(name)}")
    if v.get("net"):
        try:
            a = _cidr(v.get("net"))
        except ValueError as e:
            p.block(str(e))
            return p
        if _overlap(st, a.network, p):
            return p
        p.step(f"Give {name} the address {a}", f"/ip address add address={a} interface={_q(name)}")
        if yes(v.get("dhcp")):
            _dhcp_steps(st, p, name, a, "1h", str(a.ip))
        _ensure_list(st, p, "LAN", name)
    if st.bridge_of(parent) or parent in st.bridges():
        p.warn("On a bridge, the switch ports must also be told to carry this VLAN (bridge VLAN filtering) — the box leaves that to you.")
    return p


def summary_port(st):
    return ", ".join(f"{i} ({w['kind']})" for i, w in st.wans().items()) or "no internet line set"


RECIPES = {
    "port": {"title": "A port's job", "icon": "bi-ethernet", "fields": port_fields, "plan": plan_port, "summary": summary_port},
    "identity": {"title": "Name & time", "icon": "bi-clock", "fields": identity_fields, "plan": plan_identity,
                 "summary": lambda st: f"{st.summary()['identity']} · {st.summary()['zone'] or 'time zone not set'}"},
    "dns": {"title": "DNS", "icon": "bi-signpost-split", "fields": dns_fields, "plan": plan_dns,
            "summary": lambda st: (st.summary()["dns"] or "from the provider") + (" · answers the LAN" if st.summary()["remote"] else "")},
    "dhcp": {"title": "Hand out addresses", "icon": "bi-diagram-2", "fields": dhcp_fields, "plan": plan_dhcp,
             "summary": lambda st: ", ".join(r.get("interface") for r in st.rows("/ip/dhcp-server")) or "no DHCP server"},
    "forward": {"title": "Open a port to a device", "icon": "bi-box-arrow-in-right", "fields": forward_fields, "plan": plan_forward,
                "summary": lambda st: f"{len(st.rows('/ip/firewall/nat', chain='dstnat'))} forward(s)"},
    "services": {"title": "Router services", "icon": "bi-door-closed", "fields": services_fields, "plan": plan_services,
                 "summary": lambda st: ", ".join(r.get("name") for r in st.rows("/ip/service") if not yes(r.get("disabled"))) or "all off"},
    "user": {"title": "Users", "icon": "bi-person-badge", "fields": user_fields, "plan": plan_user,
             "summary": lambda st: ", ".join(u.get("name") for u in st.rows("/user"))[:80]},
    "queue": {"title": "Speed limit", "icon": "bi-speedometer", "fields": queue_fields, "plan": plan_queue,
              "summary": lambda st: f"{len(st.rows('/queue/simple'))} limit(s)"},
    "reserve": {"title": "Keep a device's address", "icon": "bi-pin-angle", "fields": reserve_fields, "plan": plan_reserve,
                "summary": lambda st: f"{sum(1 for x in st.rows('/ip/dhcp-server/lease') if not yes(x.get('dynamic')))} kept"},
    "wifi": {"title": "Wi-Fi name & password", "icon": "bi-wifi", "fields": wifi_fields, "plan": plan_wifi,
             "summary": lambda st: ", ".join((r.get("configuration.ssid") or r.get("ssid") or r.get("name")) for r in
                                             st.rows("/interface/wifi") + st.rows("/interface/wireless")) or "no Wi-Fi radio"},
    "vlan": {"title": "VLAN", "icon": "bi-diagram-3", "fields": vlan_fields, "plan": plan_vlan,
             "summary": lambda st: ", ".join(f"{r.get('name')} ({r.get('vlan-id')})" for r in st.rows("/interface/vlan")) or "none"},
}


def plan(st, recipe, values):
    r = RECIPES.get(recipe)
    if not r:
        raise ValueError("no such recipe")
    try:
        return r["plan"](st, values or {})
    except ValueError as e:
        p = Plan(r["title"])
        p.block(f"Check the form: {e}")
        return p
    except Exception as e:                                       # noqa: BLE001 — a bug: say so, never send half a plan
        import logging
        logging.getLogger("ehs.mikrotik.configure").exception("plan %s", recipe)
        p = Plan(r["title"])
        p.block(f"The box could not plan this ({type(e).__name__}: {e}). Nothing was sent.")
        return p


def overview(st):
    """What the page draws: the ports with their jobs, and each recipe's current state."""
    ports = [st.role(p["name"]) for p in st.ports()]
    cards = []
    for k, r in RECIPES.items():
        if k == "port":
            continue
        try:
            s = r["summary"](st)
        except Exception:                                     # noqa: BLE001
            s = ""
        cards.append({"key": k, "title": r["title"], "icon": r["icon"], "summary": s})
    return {"ports": ports, "cards": cards, "summary": st.summary(), "wans": st.wans()}
