"""
Traffic shaping renderer (Linux tc).

* WAN egress gets CAKE with the provisioned line rate — kills bufferbloat, which
  is the #1 reason shared hotspots "feel slow" even when the line isn't full.
* Every hotspot/LAN interface gets an HTB tree:  1:1 = whole pipe,
  1:9999 = default (unshaped LAN traffic, e.g. local portal), and one class per
  logged-in client created at runtime by the agent (`client_add_cmds`).
* Upload is shaped on an IFB mirror of the interface's ingress.
"""
from .util import ifname, ip4

DEFAULT_MINOR = 0x9999


def ifb_name(iface):
    return ("ifb_" + iface.replace("-", "").replace(".", ""))[:15]


def base_cmds(cfg):
    cmds = []
    for w in cfg.get("wans", []):
        if not w.get("enabled", True):
            continue
        dev = ifname(w["iface"])
        up = int(w.get("up_kbps") or 0)
        if w.get("sqm") and up:
            cmds.append(f"tc qdisc replace dev {dev} root cake bandwidth {up}kbit nat dual-srchost")
        else:
            cmds.append(f"tc qdisc replace dev {dev} root fq_codel")
    for n in cfg.get("lans", []):
        if not n.get("shaping", n.get("zone") == "hotspot"):
            continue
        dev = ifname(n["iface"])
        ifb = ifb_name(dev)
        total = int(n.get("total_kbps") or 1000000)
        cmds += [
            f"tc qdisc del dev {dev} root || true",
            f"tc qdisc add dev {dev} root handle 1: htb default {DEFAULT_MINOR:x} r2q 100",
            f"tc class add dev {dev} parent 1: classid 1:1 htb rate {total}kbit ceil {total}kbit",
            f"tc class add dev {dev} parent 1:1 classid 1:{DEFAULT_MINOR:x} htb rate {max(total // 10, 1000)}kbit ceil {total}kbit prio 7",
            f"tc qdisc add dev {dev} parent 1:{DEFAULT_MINOR:x} fq_codel",
            # upload path via IFB
            f"ip link add {ifb} type ifb || true",
            f"ip link set {ifb} up",
            f"tc qdisc del dev {dev} ingress || true",
            f"tc qdisc add dev {dev} handle ffff: ingress",
            f"tc filter add dev {dev} parent ffff: protocol ip u32 match u32 0 0 action mirred egress redirect dev {ifb}",
            f"tc qdisc del dev {ifb} root || true",
            f"tc qdisc add dev {ifb} root handle 1: htb default {DEFAULT_MINOR:x} r2q 100",
            f"tc class add dev {ifb} parent 1: classid 1:1 htb rate {total}kbit ceil {total}kbit",
            f"tc class add dev {ifb} parent 1:1 classid 1:{DEFAULT_MINOR:x} htb rate {max(total // 10, 1000)}kbit ceil {total}kbit prio 7",
            f"tc qdisc add dev {ifb} parent 1:{DEFAULT_MINOR:x} fq_codel",
        ]
    return cmds


def client_add_cmds(dev, minor, ip, down_kbps, up_kbps, burst_down_kbps=0, burst_up_kbps=0, prio=4):
    """Per-client classes. `minor` is allocated by the agent (1..0x9998)."""
    dev = ifname(dev)
    ip = ip4(ip)
    ifb = ifb_name(dev)
    cid = f"1:{minor:x}"
    cmds = []
    if down_kbps:
        ceil = max(burst_down_kbps or down_kbps, down_kbps)
        cmds += [
            f"tc class replace dev {dev} parent 1:1 classid {cid} htb rate {down_kbps}kbit ceil {ceil}kbit prio {prio}",
            f"tc qdisc replace dev {dev} parent {cid} handle {minor:x}: fq_codel",
            f"tc filter replace dev {dev} parent 1: protocol ip prio 1 handle 800::{minor:x} u32 match ip dst {ip}/32 flowid {cid}",
        ]
    if up_kbps:
        ceil = max(burst_up_kbps or up_kbps, up_kbps)
        cmds += [
            f"tc class replace dev {ifb} parent 1:1 classid {cid} htb rate {up_kbps}kbit ceil {ceil}kbit prio {prio}",
            f"tc qdisc replace dev {ifb} parent {cid} handle {minor:x}: fq_codel",
            f"tc filter replace dev {ifb} parent 1: protocol ip prio 1 handle 800::{minor:x} u32 match ip src {ip}/32 flowid {cid}",
        ]
    return cmds


def client_del_cmds(dev, minor):
    dev = ifname(dev)
    ifb = ifb_name(dev)
    cid = f"1:{minor:x}"
    out = []
    for d in (dev, ifb):
        out += [
            f"tc filter del dev {d} parent 1: protocol ip prio 1 handle 800::{minor:x} u32 || true",
            f"tc qdisc del dev {d} parent {cid} || true",
            f"tc class del dev {d} classid {cid} || true",
        ]
    return out
