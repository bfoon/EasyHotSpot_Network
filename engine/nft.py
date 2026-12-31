"""
nftables renderer — the heart of EasyHotSpot's data plane.

Everything lives in ONE table (`inet ehs`) that is atomically replaced on apply,
so a half-applied firewall is impossible.  Dynamic state (authorised hotspot
clients, walled-garden IPs learnt by dnsmasq, brute-force offenders) lives in
named sets that the agent updates at runtime without reloading the ruleset.

Input: a plain dict produced by apps.core.services.config_builder.
Output: nft script text (feed to `nft -f -`).
"""
import ipaddress

from .util import ConfigError, comment, ifname, ifset, ip4, mac, net4, ports, q, split_addrs

TABLE = "ehs"
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _schedule_expr(sch):
    if not sch:
        return ""
    out = []
    days = sch.get("days") or []
    if days and len(days) < 7:
        out.append("meta day { " + ", ".join(f'"{DAY_NAMES[int(d)]}"' for d in days) + " }")
    start, end = sch.get("start"), sch.get("end")
    if start and end:
        out.append(f'meta hour "{start}"-"{end}"')
    return " ".join(out)


def _zone_ifaces(cfg, zone):
    return [n["iface"] for n in cfg.get("lans", []) if n.get("zone") == zone] + (
        [w["iface"] for w in cfg.get("wans", [])] if zone == "wan" else []
    )


def _rule_line(cfg, r):
    parts = []
    if r.get("src_zone"):
        s = ifset(_zone_ifaces(cfg, r["src_zone"]))
        if not s:
            return None
        parts.append(f"iifname {s}")
    if r.get("dst_zone") and r.get("chain", "forward") == "forward":
        d = ifset(_zone_ifaces(cfg, r["dst_zone"]))
        if not d:
            return None
        parts.append(f"oifname {d}")
    if r.get("src_list"):
        parts.append(f"ip saddr @al_{r['src_list']}")
    elif r.get("src"):
        parts.append(f"ip saddr {net4(r['src'])}")
    if r.get("dst_list"):
        parts.append(f"ip daddr @al_{r['dst_list']}")
    elif r.get("dst"):
        parts.append(f"ip daddr {net4(r['dst'])}")
    proto = (r.get("proto") or "").lower()
    if proto in ("tcp", "udp"):
        dp = ports(r.get("dport"))
        sp = ports(r.get("sport"))
        if dp:
            parts.append(f"{proto} dport {dp}")
        if sp:
            parts.append(f"{proto} sport {sp}")
        if not dp and not sp:
            parts.append(f"meta l4proto {proto}")
    elif proto == "icmp":
        parts.append("meta l4proto icmp")
    elif proto and proto != "any":
        raise ConfigError(f"unknown protocol {proto}")
    sch = _schedule_expr(r.get("schedule"))
    if sch:
        parts.append(sch)
    if r.get("conn_limit"):
        parts.append(f"ct count over {int(r['conn_limit'])}")
    if r.get("rate_limit"):
        parts.append(f"limit rate over {int(r['rate_limit'])}/second")
    parts.append("counter")
    if r.get("log"):
        parts.append(f'log prefix "ehs-{r.get("action", "drop")[:6]}: " level info')
    action = r.get("action", "drop")
    if action not in ("accept", "drop", "reject"):
        raise ConfigError(f"bad action {action}")
    parts.append(action)
    return " ".join(parts) + comment(r.get("comment"))


def _app_lines(cfg):
    """TapTap App & site control (apps/taptap/appctl.py) → the app_ctl chain, jumped to from forward before
    established traffic is accepted (a block or a slow-down holds for connections already open too).
    allow: return (skips the app blocks; the hotspot login still applies after) · block: drop both ways ·
    quic: UDP 443 off · slow: each device policed to its rate, download and upload."""
    ac = cfg.get("app_control") or {}
    have = set((cfg.get("address_lists") or {}).keys())
    lines, meters = [], []
    for i, r in enumerate(ac.get("rules") or []):
        kind, lst = r.get("kind"), r.get("list") or ""
        if kind != "quic" and lst not in have:
            continue                                     # the list is not on the box (yet)
        sch = _schedule_expr(r.get("schedule"))
        sch = f" {sch}" if sch else ""
        up_auth = " ip saddr @hs_auth" if r.get("auth") else ""
        dn_auth = " ip daddr @hs_auth" if r.get("auth") else ""
        tag = comment(f"TapTap app control: {kind} {lst}".strip())
        if kind == "allow":
            lines += [f"ip daddr @al_{lst}{up_auth}{sch} return", f"ip saddr @al_{lst}{dn_auth}{sch} return"]
        elif kind == "block":
            lines += [f"ip daddr @al_{lst}{up_auth}{sch} counter drop{tag}",
                      f"ip saddr @al_{lst}{dn_auth}{sch} counter drop{tag}"]
        elif kind == "quic":
            lines.append(f"udp dport 443{up_auth}{sch} counter drop{tag}")
        elif kind == "slow":
            for way, kbit, peer, dev in (("d", r.get("down_kbit"), "saddr", "daddr"),
                                         ("u", r.get("up_kbit"), "daddr", "saddr")):
                if not kbit:
                    continue
                kbytes = max(1, int(kbit) // 8)
                m = f"app_{i}_{way}"
                meters.append(m)
                auth = f" ip {dev} @hs_auth" if r.get("auth") else ""
                lines.append(f"ip {peer} @al_{lst} ip {dev} @local_nets{auth}{sch} add @{m} "
                             f"{{ ip {dev} limit rate over {kbytes} kbytes/second burst {kbytes} kbytes }} counter drop{tag}")
    return {"lines": lines, "meters": meters}


_PX_PORTS = "{ 3128, 3129, 3130 }"


def _proxy_ifaces(px):
    return list(dict.fromkeys((px.get("web") or []) + (px.get("tls") or []) + (px.get("office") or [])))


def _proxy_redirects(cfg, ifaces, hotspot):
    """Web (80) and secure sites (443) from the chosen networks into the proxy — never traffic to the box itself or
    to the local networks; on hotspot networks only logged-in customers (the others still meet the portal)."""
    px = cfg.get("proxy") or {}
    if not px.get("enabled"):
        return []
    out = []
    for kind, dport, to in (("web", 80, int(px.get("port_web", 3129))), ("tls", 443, int(px.get("port_tls", 3130)))):
        ifs = [i for i in (px.get(kind) or []) if i in ifaces]
        if not ifs:
            continue
        who = "ip saddr @hs_auth" if hotspot else "ether saddr != @no_inet_mac fib daddr type != local"
        out.append(f"    iifname {ifset(ifs)} {who} ip daddr != @local_nets tcp dport {dport} counter "
                   f"redirect to :{to} comment \"proxy: {'web' if kind == 'web' else 'secure sites by name'}\"")
    return out


def _proxy_input(cfg, hs_ifaces, hs):
    """The proxy's own ports, only from the networks it serves (quarantined and no-internet devices were already
    dropped at the top of the input chain)."""
    px = cfg.get("proxy") or {}
    if not px.get("enabled"):
        return []
    out = []
    px_hs = sorted(set(_proxy_ifaces(px)) & set(hs_ifaces))
    if px_hs:
        if hs.get("bind_mac", True):
            out.append(f"    iifname {ifset(px_hs)} ip saddr @hs_bind_ip ip saddr . ether saddr != @hs_bind "
                       f"tcp dport {_PX_PORTS} counter drop comment \"proxy: paid address used by another device\"")
        out.append(f"    iifname {ifset(px_hs)} tcp dport {_PX_PORTS} ip saddr @hs_auth counter accept"
                   " comment \"proxy: logged-in customers\"")
    redirected = [i for i in (px.get("web") or []) + (px.get("tls") or []) if i not in hs_ifaces]
    if redirected:
        out.append(f"    iifname {ifset(sorted(set(redirected)))} tcp dport {{ 3129, 3130 }} ct status dnat counter "
                   "accept comment \"proxy: web and secure sites\"")
    office = [i for i in (px.get("office") or []) if i not in hs_ifaces]
    if office:
        out.append(f"    iifname {ifset(office)} tcp dport 3128 counter accept comment \"proxy: office proxy\"")
    return out


PRIVATE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")


def lifeline(cfg):
    """Where the admin page must stay reachable from whatever the networks say — the box never locks its owner out.

    * the private addresses admins signed in from lately (`mgmt.admin_seen`) — never a hotspot network's;
    * the private network above the box (its WAN side) when the box has no office network of its own (every LAN is a
      hotspot, or there is none) and remote management is off: that is where its owner sits.
    → (sources, why) — sources is a list of addresses / networks; why says it in words."""
    mgmt = cfg.get("mgmt") or {}
    hs_ifaces = set((cfg.get("hotspot") or {}).get("ifaces") or [])
    lans = cfg.get("lans", [])
    zones = mgmt.get("zones", ["lan", "mgmt"])
    office = [n for n in lans if n.get("zone") in zones and n["iface"] not in hs_ifaces]
    hs_nets = []
    for n in lans:
        if n["iface"] in hs_ifaces:
            try:
                hs_nets.append(ipaddress.ip_interface(n["cidr"]).network)
            except ValueError:
                pass
    seen = []
    for ip in mgmt.get("admin_seen") or []:
        try:
            a = ipaddress.ip_address(str(ip))
        except ValueError:
            continue
        # private only: a public address was let in by remote management, which its owner may have switched off
        if a.version == 4 and a.is_private and not a.is_loopback and not any(a in n for n in hs_nets):
            seen.append(str(a))
    sources, why = sorted(set(seen))[:64], []
    if seen:
        why.append("where admins signed in lately")
    if not office and not mgmt.get("wan_access") and [w for w in cfg.get("wans", []) if w.get("enabled", True)]:
        sources = list(PRIVATE) + [s for s in sources if not any(ipaddress.ip_address(s) in ipaddress.ip_network(p)
                                                                  for p in PRIVATE)]
        why.append("the network above the box (no office network, no remote management)")
    return sources, why


def render(cfg):
    wans = [w for w in cfg.get("wans", []) if w.get("enabled", True)]
    lans = cfg.get("lans", [])
    hs = cfg.get("hotspot") or {}
    hs_ifaces = hs.get("ifaces") or []
    mgmt = cfg.get("mgmt") or {}
    prot = cfg.get("protect") or {}
    wan_if = [w["iface"] for w in wans]
    lan_if = [n["iface"] for n in lans]
    local_nets = [net4(n["cidr"]) for n in lans] + [net4(x) for x in cfg.get("extra_local_nets", [])]
    local_nets += [net4(n["cidr"]) for n in (cfg.get("vm") or {}).get("networks") or []]

    L = []
    a = L.append
    a(f"table inet {TABLE}")
    a(f"delete table inet {TABLE}")
    a(f"table inet {TABLE} {{")

    # ---------------------------------------------------------------- sets
    life, _ = lifeline(cfg)
    a("  set admin_lifeline { type ipv4_addr; flags interval; auto-merge;"
      + (f" elements = {{ {', '.join(life)} }};" if life else "") + " }")
    a("  set hs_metered { type ipv4_addr; }")
    a("  set hs_auth { type ipv4_addr; flags timeout; counter; }")
    a("  set hs_acct_dl { type ipv4_addr; flags timeout; counter; }")
    a("  set hs_walled { type ipv4_addr; flags timeout; }")
    # session <-> device binding (filled by the agent at login): stops another device copying a paid IP
    a("  set hs_bind { type ipv4_addr . ether_addr; flags timeout; }")
    a("  set hs_bind_ip { type ipv4_addr; flags timeout; }")
    walled_nets = [net4(x) for x in hs.get("walled_nets", [])]
    a("  set hs_walled_net { type ipv4_addr; flags interval; auto-merge;"
      + (f" elements = {{ {', '.join(walled_nets)} }};" if walled_nets else "") + " }")
    bypass = [mac(m) for m in hs.get("bypass_macs", [])]
    a("  set hs_bypass_mac { type ether_addr;" + (f" elements = {{ {', '.join(bypass)} }};" if bypass else "") + " }")
    local_only = [mac(m) for m in hs.get("local_macs", [])]
    a("  set no_inet_mac { type ether_addr;" + (f" elements = {{ {', '.join(local_only)} }};" if local_only else "") + " }")
    blocked = [mac(m) for m in hs.get("blocked_macs", [])]
    a("  set hs_blocked_mac { type ether_addr;" + (f" elements = {{ {', '.join(blocked)} }};" if blocked else "") + " }")
    a("  set local_nets { type ipv4_addr; flags interval; auto-merge;"
      + (f" elements = {{ {', '.join(local_nets)} }};" if local_nets else "") + " }")
    a("  set bf_offenders { type ipv4_addr; flags dynamic, timeout; timeout 15m; }")
    a("  set bf_meter { type ipv4_addr; flags dynamic, timeout; timeout 1m; }")
    a("  set conn_meter { type ipv4_addr; flags dynamic; }")
    a("  set hp_meter { type ipv4_addr; flags dynamic; }")
    # EasyHotSpot Shield: attackers blocked by active response / admins / AI (filled at run time)
    a("  set ids_block { type ipv4_addr; flags timeout; counter; }")
    a("  set ids_quarantine { type ipv4_addr; flags timeout; counter; }")
    # MikroTik routers: their addresses (and the DHCP networks they get them from) — the agent refreshes these
    # live when a router's address changes, so RADIUS and Traffic Flow never wait for an Apply
    mk = cfg.get("mikrotik") or {}
    for name, key in (("mt_nas", "nas"), ("mt_flows", "flows"), ("mt_cache", "cache"), ("mt_hs", "customers")):
        els = [net4(x).removesuffix("/32") for x in (mk.get(key) or [])] if mk.get("enabled") else []
        a(f"  set {name} {{ type ipv4_addr; flags interval; auto-merge;"
          + (f" elements = {{ {', '.join(els)} }};" if els else "") + " }")
    for name, entries in sorted((cfg.get("address_lists") or {}).items()):
        els, _ = split_addrs(entries)                    # site names: dnsmasq adds their addresses (engine/dnsmasq.py)
        a(f"  set al_{name} {{ type ipv4_addr; flags interval; auto-merge;"
          + (f" elements = {{ {', '.join(els)} }};" if els else "") + " }")
    app = _app_lines(cfg)
    for m in app["meters"]:
        a(f"  set {m} {{ type ipv4_addr; flags dynamic, timeout; timeout 1m; }}")

    # ------------------------------------------------- mangle / multi-WAN
    a("  chain mangle_pre {")
    a("    type filter hook prerouting priority mangle; policy accept;")
    if len(wans) > 1:
        a("    meta mark set ct mark")
        for w in wans:  # inbound connections stick to the WAN they came in on
            a(f"    iifname {q(w['iface'])} ct state new ct mark set {int(w['mark']):#x}")
        up = [w for w in wans if w.get("up", True)] or wans
        balance = [w for w in up if w.get("mode", "balance") == "balance"]
        if not balance:  # pure failover: lowest priority number that is up
            best = sorted(up, key=lambda w: w.get("priority", 1))[0]
            pick = f"{int(best['mark']):#x}"
        else:
            total, entries, cur = 0, [], 0
            for w in balance:
                weight = max(1, int(w.get("weight", 1)))
                entries.append(f"{cur}-{cur + weight - 1} : {int(w['mark']):#x}" if weight > 1
                               else f"{cur} : {int(w['mark']):#x}")
                cur += weight
            total = cur
            hasher = "jhash ip saddr" if cfg.get("lb_mode") == "host" else "numgen random"
            pick = f"{hasher} mod {total} map {{ {', '.join(entries)} }}" if len(balance) > 1 \
                else f"{int(balance[0]['mark']):#x}"
        lan_set = ifset(lan_if)
        if lan_set:
            a(f"    iifname {lan_set} ct state new ip daddr != @local_nets ct mark 0 ct mark set {pick}")
            # per-host / per-destination pinning rules (e.g. banking site always via wan1)
            for pin in cfg.get("wan_pins", []):
                m = next((w for w in wans if w["name"] == pin["wan"]), None)
                if not m:
                    continue
                cond = f"ip saddr {net4(pin['src'])}" if pin.get("src") else f"ip daddr {net4(pin['dst'])}"
                a(f"    iifname {lan_set} ct state new {cond} ct mark set {int(m['mark']):#x}"
                  + comment(pin.get("comment")))
        a("    meta mark set ct mark")
    a("  }")

    # --------------------------------------------------- dstnat (captive)
    a("  chain dstnat {")
    a("    type nat hook prerouting priority dstnat; policy accept;")
    for f in cfg.get("forwards", []):
        proto = f.get("proto", "tcp")
        protos = ["tcp", "udp"] if proto == "both" else [proto]
        src = f" ip saddr {net4(f['src'])}" if f.get("src") else ""
        wif = ifset([w["iface"] for w in wans if f.get("wan") in (None, "", "any", w["name"])]) or ifset(wan_if)
        if not wif:
            continue
        to_port = f":{int(f['to_port'])}" if f.get("to_port") else ""
        for p in protos:
            a(f"    iifname {wif}{src} {p} dport {ports(f['ext_port'])} counter dnat ip to {ip4(f['to_ip'])}{to_port}"
              + comment(f.get("comment")))
    hp = cfg.get("honeypot") or {}
    if hp.get("enabled"):
        # decoys, before the hotspot's own rules so infected customers' devices are caught too: the attacker's
        # port → the honeypot's listener (SO_ORIGINAL_DST tells it which port was hit)
        for side, ifs in (("wan", wan_if), ("lan", lan_if)):
            mapping = hp.get(side) or {}
            if not ifs or not mapping:
                continue
            local = " fib daddr type local" if side == "lan" else ""
            for ext, listen in sorted(mapping.items(), key=lambda kv: int(kv[0])):
                a(f"    iifname {ifset(ifs)}{local} tcp dport {int(ext)} counter redirect to :{int(listen)}"
                  f" comment \"honeypot {side} {int(ext)}\"")
    hsi = ifset(hs_ifaces)
    if hsi:
        rport = int(hs.get("redirect_port", 8880))
        a(f"    iifname {hsi} ether saddr @hs_bypass_mac return")
        a(f"    iifname {hsi} ether saddr @no_inet_mac return comment \"hosted device: no login page\"")
        a(f"    iifname {hsi} meta l4proto {{ tcp, udp }} th dport 53 counter redirect to :53")
        a(f"    iifname {hsi} fib daddr type local return")  # the portal itself
        for line in _proxy_redirects(cfg, [i for i in hs_ifaces], hotspot=True):
            a(line)
        a(f"    iifname {hsi} ip saddr @hs_auth return")
        a(f"    iifname {hsi} ip daddr @hs_walled return")
        a(f"    iifname {hsi} ip daddr @hs_walled_net return")
        a(f"    iifname {hsi} tcp dport 80 counter redirect to :{rport}")
    for line in _proxy_redirects(cfg, [i for i in lan_if if i not in hs_ifaces], hotspot=False):
        a(line)
    if cfg.get("dns_hijack") and lan_if:
        nh = [i for i in lan_if if i not in hs_ifaces]
        if nh:
            a(f"    iifname {ifset(nh)} meta l4proto {{ tcp, udp }} th dport 53 counter redirect to :53")
    a("  }")

    # ---------------------------------------------------------- shield
    a("  chain ids_guard {")
    a("    type filter hook prerouting priority -160; policy accept;")
    a("    ip saddr @ids_block counter drop comment \"Shield: blocked attacker\"")
    a("    ip daddr @ids_block counter drop comment \"Shield: blocked destination\"")
    a("  }")

    # ------------------------------------------------------------- input
    a("  chain input {")
    a("    type filter hook input priority filter; policy drop;")
    a("    iif lo accept")
    px = cfg.get("proxy") or {}
    px_hs = sorted(set(_proxy_ifaces(px)) & set(hs_ifaces)) if px.get("enabled") else []
    if px_hs:
        a(f"    iifname {ifset(px_hs)} tcp dport {_PX_PORTS} ip saddr @hs_auth comment \"proxy: customer upload\"")
    if px.get("enabled"):                                # before "established": cuts open proxy connections too
        a(f"    ip saddr @ids_quarantine tcp dport {_PX_PORTS} counter drop comment \"proxy: Shield quarantine\"")
        a(f"    ether saddr @no_inet_mac tcp dport {_PX_PORTS} counter drop comment \"proxy: no-internet device\"")
    a("    ip saddr @bf_offenders counter drop")
    a("    ct state invalid drop")
    a("    ct state established,related accept")
    a("    meta l4proto icmp icmp type { echo-request, destination-unreachable, time-exceeded } limit rate 20/second accept")
    a("    meta l4proto ipv6-icmp accept")
    if hsi:
        a(f"    iifname {hsi} ether saddr @hs_blocked_mac drop")
    hp_ports = sorted({int(p) for side in ("wan", "lan") for p in ((cfg.get("honeypot") or {}).get(side) or {}).values()})
    if (cfg.get("honeypot") or {}).get("enabled") and hp_ports:
        hpp = "{ " + ", ".join(str(p) for p in hp_ports) + " }"
        a(f"    ct status dnat tcp dport {hpp} ct state new add @hp_meter {{ ip saddr ct count over 8 }} counter drop"
          " comment \"honeypot: at most 8 visits per address\"")
        a(f"    ct status dnat tcp dport {hpp} counter accept comment \"honeypot decoys\"")
    if lan_if:
        li = ifset(lan_if)
        a(f"    iifname {li} udp dport {{ 53, 67, 123 }} accept")
        a(f"    iifname {li} tcp dport 53 accept")
    # the network behind a WAN line, when the box is its DHCP server / DNS forwarder: only from that network
    for w in wans:
        sv = w.get("serve")
        if not sv or w.get("proto") == "pppoe":
            continue
        dev, net = ifname(w["iface"]), net4(sv["cidr"])
        if sv.get("dhcp"):
            a(f"    iifname \"{dev}\" udp sport 68 udp dport 67 counter accept comment \"DHCP server for the main network\"")
        if sv.get("dns"):
            a(f"    iifname \"{dev}\" ip saddr {net} meta l4proto {{ tcp, udp }} th dport 53 counter accept"
              " comment \"DNS forwarder for the main network\"")
    if hsi:
        rport = int(hs.get("redirect_port", 8880))
        a(f"    iifname {hsi} tcp dport {{ 80, 443, {rport} }} accept")
    L.extend(_proxy_input(cfg, hs_ifaces, hs))
    # print server: IPP / IPPS / AirPrint / Mopria and mDNS discovery, only from the zones allowed to print
    pr = cfg.get("printing") or {}
    if pr.get("enabled"):
        pif = [n["iface"] for n in lans if n.get("zone") in pr.get("zones", [])]
        if pif:
            a(f"    iifname {ifset(pif)} tcp dport 631 counter accept comment \"print server (IPP)\"")
            a(f"    iifname {ifset(pif)} udp dport 5353 accept comment \"printer discovery (mDNS)\"")
    # MikroTik controller: RADIUS (login 1812, usage 1813) only from the routers registered on the box (the
    # mt_nas set: their addresses, and the DHCP network of a router that gets its address by DHCP)
    mk = cfg.get("mikrotik") or {}
    if mk.get("enabled"):
        a("    ip saddr @mt_nas udp dport { 1812, 1813 } counter accept comment \"MikroTik RADIUS\"")
        # the router's customers reach the box's portal through the router (NAT: they arrive as the router's own
        # address, on whatever port links them — often the box's internet side, shared with the router): the live
        # portal, printed QR codes, the router's page downloads. Without this their phones met nothing at all.
        a("    ip saddr @mt_nas tcp dport { 80, 443 } counter accept comment \"MikroTik customers: the box's portal\"")
        # …and those the router routes to the box without NAT (their own 172.16.x.x): before any voucher too — the
        # emergency app is for exactly then (locate.customer_nets: the routers' hotspot networks)
        a("    ip saddr @mt_hs tcp dport { 80, 443 } counter accept comment \"MikroTik customers with their own address: portal and SOS\"")
        if cfg.get("relayed"):
            a("    ip saddr @mt_nas udp dport 67 counter accept comment \"MikroTik DHCP relay: the box hands out addresses\"")
        if any(r.get("dns_box") for r in cfg.get("relayed", [])):
            a("    ip saddr @mt_nas meta l4proto { tcp, udp } th dport 53 counter accept comment \"MikroTik customers: the box answers DNS\"")
        a("    ip saddr @mt_flows udp dport 2055 counter accept comment \"MikroTik Traffic Flow\"")
        if (cfg.get("proxy") or {}).get("enabled"):
            # a router sends its logged-in customers' web here (dst-nat, services/router_cache.py): from their own
            # addresses, or from the router's when it masquerades towards the box
            port = int((cfg.get("proxy") or {}).get("port_web", 3129))
            for src in ("@mt_cache", "@mt_nas"):
                a(f"    ip saddr {src} tcp dport {port} counter accept comment \"MikroTik customers: web through the box's cache\"")
    # MikroTik discovery answers ("where are you?" — the controller's Scan, and finding a router that changed
    # address) from any port but the internet: a router plugged into a hotspot port or a port not set up yet is
    # found too
    wan_if = [w["iface"] for w in wans]
    a(("    iifname != " + ifset(wan_if) + " " if wan_if else "    ") +
      "udp sport 5678 udp dport 5678 accept comment \"MikroTik discovery\"")
    # EHS Connect (the desktop app) finds the box: UDP 5680 from private addresses, never on a hotspot network
    hs_if = list((cfg.get("hotspot") or {}).get("ifaces") or [])
    a(("    iifname != " + ifset(hs_if) + " " if hs_if else "    ") +
      "ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } udp dport 5680 accept comment \"EHS Connect discovery\"")
    # phone app tunnel (WireGuard): the port from the internet and the office; the box's pages through it
    lk = cfg.get("link") or {}
    if lk.get("enabled"):
        lk_from = [w["iface"] for w in wans] + [n["iface"] for n in lans if n.get("zone") in ("lan", "mgmt")]
        if lk_from:
            a(f"    iifname {ifset(lk_from)} udp dport {int(lk['port'])} counter accept comment \"phone app tunnel\"")
        lk_ssh = int((cfg.get("mgmt") or {}).get("ssh_port", 22))       # Git over SSH and the console use it too
        a(f"    iifname {q(lk['iface'])} tcp dport {{ {'22' if lk_ssh == 22 else f'22, {lk_ssh}'}, 80, 443 }} accept "
          "comment \"phone app: management\"")
        a(f"    iifname {q(lk['iface'])} meta l4proto icmp accept")
    # partner boxes through a relay (apps/team: one WireGuard interface per partner, ehs-p…): the box-to-box page only
    if (cfg.get("team") or {}).get("enabled"):
        a("    iifname \"ehs-p*\" tcp dport { 80, 443 } counter accept comment \"partner boxes (relay tunnel)\"")
        a("    iifname \"ehs-p*\" meta l4proto icmp accept")
    # EHS Talk: SIP (desk phones) and voice (RTP) from the networks where people may call, the phone app's tunnel,
    # partner boxes' tunnels; the outside line only from its provider's addresses. The apps' signalling comes over
    # https (wss://box/talk/ws), already open where the box's pages are.
    tk = cfg.get("talk") or {}
    if tk.get("enabled"):
        rtp = "{}-{}".format(*[int(x) for x in (tk.get("rtp") or (10000, 10999))])
        tk_if = [i for i in (tk.get("ifaces") or []) if i in lan_if]
        if lk.get("enabled"):
            tk_if.append(lk["iface"])
        if tk_if:
            a(f"    iifname {ifset(tk_if)} meta l4proto {{ tcp, udp }} th dport 5060 counter accept"
              " comment \"calls: phones and apps (SIP)\"")
            a(f"    iifname {ifset(tk_if)} udp dport {rtp} counter accept comment \"calls: voice\"")
            guest = [n["iface"] for n in lans if n.get("zone") == "guest" and n["iface"] in tk_if]
            if guest:
                a(f"    iifname {ifset(guest)} tcp dport {{ 80, 443 }} counter accept"
                  " comment \"calls: the Talk app on guest networks\"")
        if tk.get("partners"):
            a(f"    iifname \"ehs-p*\" udp dport {{ 5060, {rtp} }} counter accept comment \"calls: partner boxes\"")
        if tk.get("trunk_ips") and wan_if:
            ips = ", ".join(ip4(x) for x in tk["trunk_ips"])
            a(f"    iifname {ifset(wan_if)} ip saddr {{ {ips} }} udp dport {{ 5060, {rtp} }} counter accept"
              " comment \"calls: outside line\"")
    # CCTV live view over WebRTC (media on UDP/TCP 8555): the office / management networks and the phone tunnel
    cc = cfg.get("cctv") or {}
    if cc.get("enabled") and cc.get("webrtc"):
        cc_if = [n["iface"] for n in lans if n.get("zone") in cc.get("zones", ["lan", "mgmt"])]
        if (cfg.get("link") or {}).get("enabled"):
            cc_if.append(cfg["link"]["iface"])
        if cc_if:
            a(f"    iifname {ifset(cc_if)} meta l4proto {{ tcp, udp }} th dport 8555 counter accept"
              " comment \"CCTV live view (WebRTC)\"")
    # Sense: the MQTT broker (sensors, Zigbee2MQTT, Tasmota, Shelly) and attendance machines (8081), office side only
    io = cfg.get("iot") or {}
    if io.get("enabled"):
        io_if = [n["iface"] for n in lans if n.get("zone") in io.get("zones", ["lan", "mgmt"])]
        if (cfg.get("link") or {}).get("enabled"):
            io_if.append(cfg["link"]["iface"])
        if io_if and io.get("broker"):
            a(f"    iifname {ifset(io_if)} tcp dport 1883 counter accept comment \"Sense MQTT broker\"")
        if io_if and io.get("zk_port"):
            a(f"    iifname {ifset(io_if)} tcp dport 8081 counter accept comment \"Sense attendance machines\"")
        if io.get("zk_online") and wan_if:
            src = io.get("zk_online_from") or []
            sad = f"ip saddr {{ {', '.join(src)} }} " if src else ""
            a(f"    iifname {ifset(wan_if)} {sad}tcp dport 8081 counter accept "
              f"comment \"Sense attendance machines over the internet\"")
    # the fleet: GPS trackers call in at one port
    fl = cfg.get("fleet") or {}
    if fl.get("enabled"):
        fl_if = [n["iface"] for n in lans if n.get("zone") in ("lan", "mgmt")] + (list(wan_if) if fl.get("wan") and wan_if else [])
        if fl_if:
            a(f"    iifname {ifset(fl_if)} tcp dport {int(fl['port'])} counter accept comment \"vehicle trackers\"")
    # boxes of a team with copies of web apps: their private line (packaging/ehs-pipe), from those boxes only
    tm = [ip4(x) for x in (cfg.get("team") or {}).get("boxes") or []]
    if tm:
        a(f"    ip saddr {{ {', '.join(tm)} }} tcp dport 8092 counter accept comment \"boxes together: copies of web apps\"")
    # the virtual machines' networks: an address, names and an answer to ping from the box — never its pages
    vm_nets = (cfg.get("vm") or {}).get("networks") or []
    for n in vm_nets:
        a(f"    iifname {q(n['bridge'])} udp dport {'67' if n.get('kind') == 'isolated' else '{ 53, 67 }'} accept comment \"virtual machines: addresses and names\"")
        if n.get("kind") != "isolated":
            a(f"    iifname {q(n['bridge'])} tcp dport 53 accept")
        a(f"    iifname {q(n['bridge'])} meta l4proto icmp accept")
        a(f"    iifname {q(n['bridge'])} counter drop comment \"virtual machines: nothing else of the box\"")
    # Docker web apps that answer on the internet: one port each (8100–8199), nginx in front of the app
    dk = cfg.get("docker") or {}
    if dk.get("enabled") and wan_if:
        for pub in dk.get("public", []):
            port = int(pub.get("port") or 0)
            if not 8100 <= port <= 8199:
                raise ConfigError(f"bad public port for a web app: {port}")
            src = [net4(x) for x in pub.get("from") or []]
            sad = f"ip saddr {{ {', '.join(src)} }} " if src else ""
            a(f"    iifname {ifset(wan_if)} {sad}tcp dport {port} counter accept"
              f"{comment('web app ' + str(pub.get('name', ''))[:30] + ' on the internet')}")
    # management access (web UI / SSH / SNMP / API)
    mgmt_zones = mgmt.get("zones", ["lan", "mgmt"])
    mgmt_if = [n["iface"] for n in lans if n.get("zone") in mgmt_zones]
    svc = ports(",".join(str(p) for p in mgmt.get("ports", [22, 80, 443])))
    ssh_port = int(mgmt.get("ssh_port", 22))
    if prot.get("bruteforce", True):
        a(f"    tcp dport {ssh_port} ct state new add @bf_meter {{ ip saddr limit rate over 6/minute burst 4 packets }}"
          " add @bf_offenders { ip saddr } counter drop")
    if mgmt_if and svc:
        a(f"    iifname {ifset(mgmt_if)} tcp dport {svc} accept")
    for src in mgmt.get("allow_from", []):
        a(f"    ip saddr {net4(src)} tcp dport {svc} accept")
    if mgmt.get("wan_access") and wan_if and svc:
        a(f"    iifname {ifset(wan_if)} tcp dport {svc} counter accept comment \"remote management\"")
    if dk.get("enabled"):
        # pages being developed in a project's terminal: whoever may open the box's pages (nginx asks the box who it is)
        if mgmt_if:
            a(f"    iifname {ifset(mgmt_if)} tcp dport 8200-8215 accept comment \"project terminals: pages in development\"")
        for src in mgmt.get("allow_from", []):
            a(f"    ip saddr {net4(src)} tcp dport 8200-8215 accept")
        if mgmt.get("wan_access") and wan_if:
            a(f"    iifname {ifset(wan_if)} tcp dport 8200-8215 counter accept")
        a("    ip saddr @admin_lifeline tcp dport 8200-8215 counter accept")
    # the admin page is never shut off by an Apply (the web guardian checks this set is there)
    a("    ip saddr @admin_lifeline tcp dport { 80, 443 } counter accept comment \"admin lifeline\"")
    if wan_if:
        a(f"    iifname {ifset(wan_if)} udp dport {{ 51820 }} accept comment \"wireguard remote access\"")
    cdn = cfg.get("cdn") or {}
    if wan_if and cdn.get("peers"):
        a(f"    iifname {ifset(wan_if)} tcp dport {int(cdn.get('port', 7480))} ct state new "
          "limit rate 1200/minute burst 300 packets accept comment \"TapTap CDN: other boxes\"")
    ros = cfg.get("rosapi") or {}
    if ros.get("enabled"):
        rport = int(ros.get("port", 8728))
        if ros.get("tunnel_iface") and ros.get("tunnel_peer"):
            a(f"    iifname {q(ros['tunnel_iface'])} ip saddr {ip4(ros['tunnel_peer'])} tcp dport {rport} accept"
              " comment \"TapTap tunnel API\"")
        if mgmt_if:
            a(f"    iifname {ifset(mgmt_if)} tcp dport {rport} accept comment \"RouterOS-compatible API (LAN)\"")
        for src in ros.get("allow_from", []):
            a(f"    ip saddr {net4(src)} tcp dport {rport} accept comment \"RouterOS-compatible API (direct)\"")
    for r in cfg.get("rules", []):
        if r.get("chain") == "input":
            line = _rule_line(cfg, r)
            if line:
                a("    " + line)
    if lan_if:
        a(f"    iifname {ifset([i for i in lan_if if i not in hs_ifaces]) or ifset(lan_if)} meta l4proto icmp accept")
    a("    counter comment \"input default drop\"")
    a("  }")

    # ------------------------------------------------------- TapTap App control
    if app["lines"]:
        a("  chain app_ctl {")
        for line in app["lines"]:
            a("    " + line)
        a("  }")

    # ----------------------------------------------------------- forward
    a("  chain forward {")
    a("    type filter hook forward priority filter; policy drop;")
    if hsi:
        # Existing flows must not outlive the timed authorization.
        a(f"    iifname {hsi} ether saddr @hs_blocked_mac counter drop")
        a(f"    iifname {hsi} ct state established ip saddr @hs_metered ip saddr != @hs_auth counter drop")
        a(f"    oifname {hsi} ct state established ip daddr @hs_metered ip daddr != @hs_auth counter drop")
        # accounting first so established traffic is counted too
        a(f"    oifname {hsi} ip daddr @hs_acct_dl")
        a(f"    iifname {hsi} ip saddr @hs_auth")
    a("    ip saddr @ids_quarantine counter drop comment \"Shield: quarantined client\"")
    a("    ip daddr @ids_quarantine counter drop")
    a("    tcp flags syn tcp option maxseg size set rt mtu")
    a("    ct state invalid counter drop")
    if app["lines"]:
        a("    jump app_ctl")
    if px.get("enabled") and px.get("quic"):
        a(f"    iifname {ifset(px['quic'])} udp dport 443 counter reject comment \"proxy: QUIC back to TCP\"")
    a("    ct state established,related accept")
    lk = cfg.get("link") or {}
    if (cfg.get("team") or {}).get("enabled"):
        a("    iifname \"ehs-p*\" counter drop comment \"partner tunnels: never past the box\"")
    lk_lan = [n["iface"] for n in lans if n.get("zone") in ("lan", "mgmt")]
    if lk.get("enabled") and lk.get("allow_lan") and lk_lan:
        a(f"    iifname {q(lk['iface'])} oifname {ifset(lk_lan)} counter accept comment \"phone app: office network\"")
    if local_only and wan_if:
        a(f"    ether saddr @no_inet_mac oifname {ifset(wan_if)} counter drop"
          " comment \"hosted device: on the network, no internet\"")
    if (cfg.get("docker") or {}).get("enabled") and wan_if:
        # Docker's bridges: the default one (pipeline steps) and each app's own dk-… — out to the internet only
        for br in ('"docker0"', '"dk-*"'):
            a(f"    iifname {br} oifname {ifset(wan_if)} counter accept comment \"Docker: apps and builds to the internet\"")
    if vm_nets:
        vm_if = [n["bridge"] for n in vm_nets]
        office = [n["iface"] for n in lans if n.get("zone") in ("lan", "mgmt") and n["iface"] not in hs_ifaces]
        visitors = office + ([lk["iface"]] if lk.get("enabled") and lk.get("allow_lan") else [])
        for n in vm_nets:
            br = q(n["bridge"])
            a(f"    iifname {br} oifname {br} accept comment \"virtual machines: among themselves\"")
            if n.get("kind") == "isolated":
                continue
            if wan_if:
                a(f"    iifname {br} oifname {ifset(wan_if)} counter accept comment \"virtual machines: to the internet\"")
                a(f"    iifname {ifset(wan_if)} oifname {br} ct status dnat counter accept comment \"virtual machines: opened ports\"")
            if n.get("to_office") and office:
                a(f"    iifname {br} oifname {ifset(office)} counter accept comment \"virtual machines: may open the office\"")
            if n.get("kind") == "office" and visitors:
                a(f"    iifname {ifset(visitors)} oifname {br} counter accept comment \"office: opens its virtual machines\"")
        # nobody else: not a hotspot customer who is logged in, not another machines' network
        a(f"    iifname {ifset(vm_if)} counter drop comment \"virtual machines: nowhere else\"")
        a(f"    oifname {ifset(vm_if)} counter drop comment \"virtual machines: from nowhere else\"")
    if prot.get("conn_limit_per_client") and lan_if:
        a(f"    iifname {ifset(lan_if)} ct state new add @conn_meter {{ ip saddr ct count over {int(prot['conn_limit_per_client'])} }}"
          " counter reject comment \"per-client connection limit\"")
    for r in cfg.get("rules", []):
        if r.get("chain", "forward") == "forward":
            line = _rule_line(cfg, r)
            if line:
                a("    " + line)
    if hsi:
        if hs.get("isolate_from_lan", True):
            others = [i for i in lan_if if i not in hs_ifaces]
            if others:
                a(f"    iifname {hsi} oifname {ifset(others)} counter drop comment \"hotspot isolated from LAN\"")
        a(f"    iifname {hsi} ether saddr @hs_bypass_mac accept")
        if hs.get("bind_mac", True):
            a(f"    iifname {hsi} ip saddr @hs_bind_ip ip saddr . ether saddr != @hs_bind counter drop"
              " comment \"session hijack: paid IP used by another device\"")
        a(f"    iifname {hsi} ip saddr @hs_auth accept")
        a(f"    iifname {hsi} ip daddr @hs_walled accept")
        a(f"    iifname {hsi} ip daddr @hs_walled_net accept")
        a(f"    iifname {hsi} counter reject with icmp type admin-prohibited comment \"not logged in\"")
    zone_policy = cfg.get("zone_policy") or {"lan": ["wan"], "mgmt": ["wan", "lan"], "guest": ["wan"]}
    for zone, dsts in zone_policy.items():
        src = ifset([n["iface"] for n in lans if n.get("zone") == zone and n["iface"] not in hs_ifaces])
        if not src:
            continue
        for dz in dsts:
            dst = ifset(_zone_ifaces(cfg, dz))
            if dst:
                a(f"    iifname {src} oifname {dst} accept")
    a("    ct status dnat accept")
    a("    counter comment \"forward default drop\"")
    a("  }")

    if px_hs:
        a("  chain output {")
        a("    type filter hook output priority filter; policy accept;")
        a(f"    oifname {ifset(px_hs)} meta l4proto tcp ct reply proto-src {_PX_PORTS} ip daddr @hs_acct_dl"
          " comment \"proxy: customer download\"")
        a("  }")

    # ------------------------------------------------------------ srcnat
    a("  chain srcnat {")
    a("    type nat hook postrouting priority srcnat; policy accept;")
    if lk.get("enabled") and lk.get("allow_lan") and lk_lan:
        a(f"    ip saddr {net4(lk['subnet'])} oifname {ifset(lk_lan)} masquerade comment \"phone app: office network\"")
    for w in wans:
        if w.get("snat_ip"):
            a(f"    oifname {q(w['iface'])} snat ip to {ip4(w['snat_ip'])}")
        else:
            a(f"    oifname {q(w['iface'])} masquerade")
    a("  }")
    from . import suricata
    L.extend(suricata.nft_ips_chain(cfg))
    a("}")
    return "\n".join(L) + "\n"
