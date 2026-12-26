"""systemd-networkd renderer: WAN (DHCP/static/PPPoE), LAN, bridges, VLANs."""
import ipaddress

from .util import ifname, ip4

PREFIX = "50-ehs-"


def render(cfg):
    """Returns {filename: content} for /etc/systemd/network."""
    files = {}
    for b in cfg.get("bridges", []):
        name = ifname(b["name"])
        files[f"{PREFIX}{name}.netdev"] = f"[NetDev]\nName={name}\nKind=bridge\n\n[Bridge]\nSTP={'yes' if b.get('stp') else 'no'}\n"
        for port in b.get("ports", []):
            files[f"{PREFIX}{name}-port-{port}.network"] = (
                f"[Match]\nName={ifname(port)}\n\n[Network]\nBridge={name}\nLinkLocalAddressing=no\n"
                + ("\n[Bridge]\nIsolated=yes\n" if b.get("isolate_ports") else "")
            )
    for v in cfg.get("vlans", []):
        name = ifname(v["name"])
        files[f"{PREFIX}{name}.netdev"] = f"[NetDev]\nName={name}\nKind=vlan\n\n[VLAN]\nId={int(v['vid'])}\n"
    parents = {}
    for v in cfg.get("vlans", []):
        parents.setdefault(v["parent"], []).append(v["name"])
    for w in cfg.get("wans", []):
        if w.get("proto") == "pppoe":
            continue  # handled by pppd
        dev = ifname(w["iface"])
        body = f"[Match]\nName={dev}\n\n[Network]\n"
        dynamic = w.get("proto", "dhcp") in ("dhcp", "lte")
        if dynamic:
            body += "DHCP=ipv4\n"
        else:
            body += f"Address={w['address']}\n"
        for vl in parents.get(dev, []):
            body += f"VLAN={vl}\n"
        body += "IPv6AcceptRA=no\n"
        if dynamic:
            # the lease's gateway goes into this WAN's own table and is kept current on renewals;
            # the agent derives the main default route from it. ISP DNS serves the box itself.
            t = int(w.get("table") or 100 + int(w.get("mark", 1)))
            body += ("\n[DHCPv4]\nUseRoutes=yes\nUseGateway=yes\nRouteTable=%d\nUseDNS=yes\nRouteMetric=%d\n"
                     "SendHostname=yes\n" % (t, 100 + int(w.get("mark", 1))))
        if w.get("mtu"):
            body += f"\n[Link]\nMTUBytes={int(w['mtu'])}\n"
        if w.get("mac_clone"):
            body += f"\n[Link]\nMACAddress={w['mac_clone']}\n"
        files[f"{PREFIX}{dev}.network"] = body
    for n in cfg.get("lans", []):
        dev = ifname(n["iface"])
        iface = ipaddress.IPv4Interface(n["cidr"])
        body = f"[Match]\nName={dev}\n\n[Network]\nAddress={iface}\nConfigureWithoutCarrier=yes\nIPv6AcceptRA=no\n"
        for vl in parents.get(dev, []):
            body += f"VLAN={vl}\n"
        for extra in n.get("extra_addresses", []):
            body += f"Address={extra}\n"
        files[f"{PREFIX}{dev}.network"] = body
    for n in (cfg.get("vm") or {}).get("networks", []):        # the virtual machines' own networks: a bridge without a port
        dev = ifname(n["bridge"])
        files[f"{PREFIX}{dev}.netdev"] = f"[NetDev]\nName={dev}\nKind=bridge\n\n[Bridge]\nSTP=no\n"
        files[f"{PREFIX}{dev}.network"] = (f"[Match]\nName={dev}\n\n[Network]\nAddress={ipaddress.IPv4Interface(n['cidr'])}\n"
                                           "ConfigureWithoutCarrier=yes\nIPv6AcceptRA=no\nLinkLocalAddressing=no\n")
    # trunk parents that only carry VLANs
    for parent, vls in parents.items():
        key = f"{PREFIX}{parent}.network"
        if key not in files:
            files[key] = f"[Match]\nName={ifname(parent)}\n\n[Network]\nLinkLocalAddressing=no\n" + "".join(
                f"VLAN={v}\n" for v in vls)
    return files


def render_pppoe(w):
    """/etc/ppp/peers/ehs-<name> for PPPoE WANs."""
    return (
        f"plugin pppoe.so\n{ifname(w['pppoe_parent'])}\n"
        f"user \"{w['pppoe_user']}\"\nifname {ifname(w['iface'])}\n"
        "noipdefault\nnodefaultroute\nhide-password\npersist\nmaxfail 0\nholdoff 5\n"
        "lcp-echo-interval 10\nlcp-echo-failure 4\nnoauth\nmtu 1492\n"
    ), f"\"{w['pppoe_user']}\" * \"{w['pppoe_password']}\"\n"
