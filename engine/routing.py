"""
Multi-WAN policy routing.

Each WAN gets its own routing table (100+mark) and fwmark (mark).  nftables picks a
mark per new connection (weighted random or sticky per-host hash) and the kernel
routes by mark.  `suppress_prefixlength 0` lets LAN/connected routes in `main`
win before the per-WAN tables are consulted.

DHCP / LTE WANs: systemd-networkd writes the DHCP gateway into the WAN's own table
(RouteTable=100+mark) and keeps it current on every lease renewal.  The main
default route and the "replies leave by the WAN they arrived on" rule are then
derived from those tables at run time (shell), so a gateway learnt by DHCP — or
changed by the ISP — is always used.  Static WANs use the configured gateway;
PPPoE is point-to-point and needs none.
"""
from .util import ifname, ip4, net4

RULE_PREF_SUPPRESS = 900
RULE_PREF_BASE = 1000
RULE_PREF_FROM = 2000


def wan_table(w):
    return int(w.get("table") or 100 + int(w["mark"]))


def is_dynamic(w):
    """Gateway learnt at run time (DHCP / LTE) instead of configured."""
    return not w.get("gateway") and w.get("proto", "dhcp") in ("dhcp", "lte")


def _gw_var(w):
    return f"G{int(w['mark'])}"


def _gw_probe(w):
    """Shell: put this WAN's current gateway in $G<mark> (empty if none yet)."""
    t = wan_table(w)
    dev = ifname(w["iface"])
    return (f"{_gw_var(w)}=$(ip -4 route show table {t} default 2>/dev/null | awk '/via/{{print $3; exit}}'); "
            f"[ -n \"${_gw_var(w)}\" ] || {_gw_var(w)}=$(ip -4 route show default dev {dev} 2>/dev/null | awk '/via/{{print $3; exit}}')")


def _hop(w, weight=True):
    dev = ifname(w["iface"])
    wt = f" weight {max(1, int(w.get('weight', 1)))}" if weight else ""
    if w.get("gateway"):
        return f"nexthop via {ip4(w['gateway'])} dev {dev} onlink{wt}"
    if is_dynamic(w):
        return f"nexthop via ${_gw_var(w)} dev {dev} onlink{wt}"
    return f"nexthop dev {dev}{wt}"   # point-to-point (PPPoE)


def render_cmds(cfg):
    wans = [w for w in cfg.get("wans", []) if w.get("enabled", True)]
    cmds = [
        "sysctl -qw net.ipv4.ip_forward=1",
        "sysctl -qw net.ipv4.conf.all.rp_filter=2",
        "sysctl -qw net.ipv4.conf.default.rp_filter=2",
        "sysctl -qw net.netfilter.nf_conntrack_max=262144",
        f"ip rule del pref {RULE_PREF_SUPPRESS} 2>/dev/null || true",
        f"ip rule add pref {RULE_PREF_SUPPRESS} lookup main suppress_prefixlength 0",
    ]
    for w in wans:
        dev = ifname(w["iface"])
        t = wan_table(w)
        mark = int(w["mark"])
        cmds.append(f"ip rule del pref {RULE_PREF_BASE + mark} 2>/dev/null || true")
        cmds.append(f"ip rule add pref {RULE_PREF_BASE + mark} fwmark {mark:#x}/0xff lookup {t}")
        if w.get("gateway"):
            cmds.append(f"ip route replace default via {ip4(w['gateway'])} dev {dev} table {t} onlink")
        elif not is_dynamic(w):
            cmds.append(f"ip route replace default dev {dev} table {t}")
        # dynamic: networkd fills table t from the DHCP lease
    return cmds + refresh_cmds(cfg)


def refresh_cmds(cfg):
    """Re-derived every few seconds by the agent: per-WAN source rules + main default route."""
    wans = [w for w in cfg.get("wans", []) if w.get("enabled", True)]
    out = []
    for w in wans:
        dev = ifname(w["iface"])
        mark = int(w["mark"])
        t = wan_table(w)
        if is_dynamic(w):
            # DHCP gave no route to our table yet (old lease / networkd restart): copy it from main
            out.append(f"{_gw_probe(w)}; [ -n \"${_gw_var(w)}\" ] && ip route replace default via ${_gw_var(w)} dev {dev} "
                       f"table {t} onlink 2>/dev/null; true")
        # traffic sourced from this WAN's address (health checks, replies) leaves by this WAN, and the
        # WAN's own subnet stays reachable from main (DHCP put it only in table t)
        out.append(f"WCIDR=$(ip -4 -o addr show dev {dev} 2>/dev/null | awk '{{print $4}}' | head -1); WIP=${{WCIDR%/*}}; "
                   f"ip rule del pref {RULE_PREF_FROM + mark} 2>/dev/null; "
                   f"[ -n \"$WIP\" ] && ip rule add pref {RULE_PREF_FROM + mark} from $WIP lookup {t}; "
                   f"[ -n \"$WCIDR\" ] && ip route replace $(ip -4 route show table {t} proto dhcp scope link 2>/dev/null | "
                   f"awk '/\\//{{print $1; exit}}') dev {dev} src $WIP 2>/dev/null; true")
    return out + default_route_cmds(cfg)


def default_route_cmds(cfg):
    """Main-table default = ECMP over healthy balance WANs, else the best failover WAN that has a gateway."""
    wans = [w for w in cfg.get("wans", []) if w.get("enabled", True)]
    up = [w for w in wans if w.get("up", True)] or wans
    if not up:
        return []
    balance = [w for w in up if w.get("mode", "balance") == "balance"]
    order = balance if balance else sorted(up, key=lambda w: w.get("priority", 1))
    probes = [_gw_probe(w) for w in order if is_dynamic(w)]
    if len(balance) > 1:
        parts = []
        for w in balance:
            cond = f"[ -n \"${_gw_var(w)}\" ] && " if is_dynamic(w) else ""
            parts.append(f"{cond}H=\"$H {_hop(w)}\"")
        script = "; ".join(probes + ['H=""'] + parts + ['[ -n "$H" ] && ip route replace default $H; true'])
        return [script]
    # single / failover: first candidate that has a usable gateway right now
    chain = []
    for w in (order + [x for x in up if x not in order]):
        dev = ifname(w["iface"])
        if w.get("gateway"):
            chain.append(f"ip route replace default via {ip4(w['gateway'])} dev {dev} onlink")
            break
        if is_dynamic(w):
            chain.append(f"{{ [ -n \"${_gw_var(w)}\" ] && ip route replace default via ${_gw_var(w)} dev {dev} onlink; }}")
        else:
            chain.append(f"ip route replace default dev {dev}")
            break
    probes = [_gw_probe(w) for w in (order + [x for x in up if x not in order]) if is_dynamic(w)]
    return ["; ".join(probes + [" || ".join(chain) + "; true"])]


def static_route_cmds(routes):
    out = []
    for r in routes:
        via = f" via {ip4(r['gateway'])}" if r.get("gateway") else ""
        dev = f" dev {ifname(r['iface'])}" if r.get("iface") else ""
        metric = f" metric {int(r['metric'])}" if r.get("metric") else ""
        out.append(f"ip route replace {r['dst']}{via}{dev}{metric}")
    return out


# Routes the box keeps for its MikroTiks' customers (proto 186 marks them as the box's; metric 450 leaves any route
# the owner made first)
ROUTER_PROTO = 186
ROUTER_METRIC = 450


def router_route_cmds(routes):
    """Replies to a MikroTik's customers (172.16.0.0/21 …) go back through that router — a box whose own default
    route is its internet line otherwise answered a phone on the router's Wi-Fi out of the wrong door, and the phone
    never heard the box (the emergency app: "the box does not answer"). The old ones go first; each is added only
    when the router is on a network the box is on itself (the kernel refuses a gateway it can't reach directly)."""
    out = [f"ip -4 route flush proto {ROUTER_PROTO} 2>/dev/null || true"]
    for r in routes:
        out.append(f"ip -4 route replace {net4(r['dst'])} via {ip4(r['via'])} proto {ROUTER_PROTO} "
                   f"metric {ROUTER_METRIC} 2>/dev/null || true")
    return out
