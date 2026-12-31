"""
Turns the database into the engine config dict, then into an apply bundle for
the root agent.  This is the one place where "what the admin clicked" becomes
"what the kernel does".
"""
import hashlib
import ipaddress
import json

from django.conf import settings

from engine import cups, dnsmasq, networkd, nft, routing, suricata, tc

DNSMASQ_CONF = "/etc/dnsmasq.d/easyhotspot.conf"
NFT_FILE = "/etc/easyhotspot/ruleset.nft"
BLOCKLIST_FILE = "/etc/easyhotspot/dns-blocklist.conf"


def build_cfg():
    from apps.firewall.models import (
        AddressList,
        FirewallRule,
        FirewallSettings,
        PortForward,
    )
    from apps.hotspot.models import HotspotSettings, MacRule, WalledGarden
    from apps.network.models import (
        Blocklist,
        Bridge,
        DnsHost,
        Network,
        NetworkSettings,
        StaticLease,
        StaticRoute,
        Vlan,
        WanLink,
        WanPin,
    )
    from apps.taptap.models import TapTapLink
    tt = TapTapLink.get()
    ns = NetworkSettings.get()
    fs = FirewallSettings.get()
    hs = HotspotSettings.get()
    wans = list(WanLink.objects.filter(enabled=True))
    nets = list(Network.objects.all())
    total_wan_down = sum(w.down_kbps for w in wans) or 100000

    cfg = {
        "wans": [{
            "name": w.name, "iface": w.iface, "proto": w.proto, "address": w.address, "gateway": w.gateway,
            "mark": w.mark, "table": 100 + w.mark, "weight": w.weight, "priority": w.priority, "mode": w.mode,
            "up": w.is_up, "enabled": w.enabled, "sqm": w.sqm, "up_kbps": w.up_kbps, "down_kbps": w.down_kbps,
            "mtu": w.mtu, "mac_clone": w.mac_clone, "snat_ip": w.snat_ip,
            "pppoe_parent": w.pppoe_parent, "pppoe_user": w.pppoe_user, "pppoe_password": w.pppoe_password,
            "health": {"targets": [t.strip() for t in w.health_targets.split(",") if t.strip()],
                       "max_loss": w.max_loss, "max_rtt": w.max_rtt},
            "serve": _wan_serve(w),
        } for w in wans],
        "lb_mode": ns.lb_mode,
        "lans": [{
            "name": n.name, "iface": n.iface, "cidr": n.cidr, "zone": n.zone,
            "shaping": n.zone == "hotspot", "total_kbps": n.total_kbps or total_wan_down,
            "dhcp": {"enabled": n.dhcp_enabled, "start": n.dhcp_start, "end": n.dhcp_end,
                     "netmask": n.netmask, "lease": n.lease_time} if n.dhcp_enabled else None,
        } for n in nets],
        "bridges": [{"name": b.name, "ports": b.port_list(), "stp": b.stp, "isolate_ports": b.isolate_ports}
                    for b in Bridge.objects.all()],
        "vlans": [{"name": v.name, "parent": v.parent, "vid": v.vid} for v in Vlan.objects.all()],
        "hotspot": {
            "ifaces": [n.iface for n in nets if n.zone == "hotspot"],
            "redirect_port": hs.redirect_port,
            "portal_host": hs.portal_host,
            "walled_domains": [w.entry for w in WalledGarden.objects.filter(enabled=True) if not w.is_network()]
                              + _market_walled(),
            "walled_nets": [w.entry for w in WalledGarden.objects.filter(enabled=True) if w.is_network()],
            "bypass_macs": list(MacRule.objects.filter(action="bypass").values_list("mac", flat=True)),
            "blocked_macs": list(MacRule.objects.filter(action="block").values_list("mac", flat=True)),
            # on the network, never on the internet: hosted printers and the like
            "local_macs": list(MacRule.objects.filter(action="local").values_list("mac", flat=True)),
            "isolate_from_lan": fs.isolate_hotspot,
            "bind_mac": hs.bind_mac,
        },
        "mgmt": {
            "zones": ["lan", "mgmt"], "ports": [fs.ssh_port, 80, 443], "ssh_port": fs.ssh_port,
            "wan_access": fs.wan_access,
            "allow_from": [x.strip() for x in fs.mgmt_allow_from.splitlines() if x.strip()],
            "admin_seen": _admin_seen(),
        },
        "protect": {"bruteforce": fs.bruteforce, "conn_limit_per_client": fs.conn_limit_per_client},
        "rules": [r.as_cfg() for r in FirewallRule.objects.filter(enabled=True)],
        "forwards": [{"wan": f.wan.name if f.wan else "any", "proto": f.proto, "ext_port": f.ext_port,
                      "to_ip": f.to_ip, "to_port": f.to_port, "src": f.src, "comment": f.comment}
                     for f in PortForward.objects.filter(enabled=True).select_related("wan")],
        "address_lists": _address_lists(AddressList),
        "app_control": _app_control(),
        "wan_pins": [{"wan": p.wan.name, "src": p.src, "dst": p.dst, "comment": p.comment}
                     for p in WanPin.objects.filter(enabled=True).select_related("wan")],
        "dns_hijack": ns.dns_hijack,
        "dns": {
            "upstream": [s.strip() for s in ns.dns_upstream.split(",") if s.strip()],
            "cache_size": ns.dns_cache_size, "log_queries": ns.dns_log_queries, "safe_search": ns.safe_search,
            "block_doh": ns.block_doh, "local_domain": ns.local_domain,
            "static_hosts": [{"name": h.name, "ip": h.ip} for h in DnsHost.objects.all()],
            "blocked_domains": [d.strip() for d in ns.blocked_domains.splitlines() if d.strip()],
            "filter_file": BLOCKLIST_FILE if Blocklist.objects.filter(enabled=True).exists() else None,
        },
        "static_leases": [{"mac": s.mac, "ip": s.ip, "name": s.name} for s in StaticLease.objects.all()],
        "static_routes": [{"dst": r.dst, "gateway": r.gateway, "iface": r.iface, "metric": r.metric}
                          for r in StaticRoute.objects.filter(enabled=True)]
                         + [{"dst": r["cidr"], "gateway": r["via"], "iface": "", "metric": None} for r in _relayed()],
        # networks behind a MikroTik whose addresses the box hands out (the router relays DHCP: services/box_dhcp.py)
        "relayed": _relayed(),
        "rosapi": {
            "enabled": True, "port": 8728,
            "tunnel_iface": "taptap-wg" if tt.mode == "tunnel" and tt.server_ip else None,
            "tunnel_peer": tt.server_ip or None,
            "allow_from": [x.strip() for x in tt.direct_api_from.splitlines() if x.strip()],
        },
        "ids": _ids_cfg(),
        "printing": _print_cfg(),
        "link": _link_cfg(),
        "mikrotik": _mikrotik_cfg(),
        "cctv": _cctv_cfg(),
        "iot": _iot_cfg(),
        "fleet": _fleet_cfg(),
        "docker": _docker_cfg(),
        "team": {"enabled": _team_on(), "boxes": _team_boxes()},
        "proxy": _proxy_cfg(),
        "talk": _talk_cfg(),
        "cdn": _cdn_cfg(),
    }
    vm = _vm_cfg()
    if vm.get("enabled"):                                # (a box without machines keeps the settings it had)
        cfg["vm"] = {k: v for k, v in vm.items() if k != "forwards"}
        cfg["forwards"] += vm["forwards"]
    cfg["honeypot"] = _honeypot_cfg(cfg)
    return cfg


def honeypot_ports(cfg):
    """Which decoy ports may be taken on each side: never a port the box or a port forward already uses."""
    from apps.security.honeypot.server import DECOYS
    wan_busy = {51820}
    for f in cfg.get("forwards", []):
        for part in str(f.get("ext_port", "")).split(","):
            a, _, b = part.strip().partition("-")
            if a.isdigit():
                wan_busy |= set(range(int(a), int(b or a) + 1)) if (int(b or a) - int(a)) < 5000 else set()
    mg = cfg.get("mgmt") or {}
    if mg.get("wan_access"):
        wan_busy |= {int(p) for p in mg.get("ports", [])}
    lk = cfg.get("link") or {}
    if lk.get("enabled"):
        wan_busy.add(int(lk.get("port", 0)))
    if (cfg.get("fleet") or {}).get("wan"):
        wan_busy.add(int(cfg["fleet"]["port"]))
    lan_busy = {22, 53, 67, 80, 123, 443, 631, 1812, 1813, 2055, 5353, 8728, int(mg.get("ssh_port", 22)),
                int((cfg.get("hotspot") or {}).get("redirect_port") or 8880)}
    return wan_busy, lan_busy, DECOYS


def _honeypot_cfg(cfg):
    from apps.core.modules import is_enabled
    if not is_enabled("security"):
        return {"enabled": False}
    from apps.security.honeypot.server import services
    from apps.security.models import HoneypotSettings
    st = HoneypotSettings.get()
    if not st.enabled:
        return {"enabled": False}
    wan_busy, lan_busy, decoys = honeypot_ports(cfg)
    wan, lan = {}, {}
    for name in services(st):
        d = decoys[name]
        for p in d["ports"]:
            if st.on_wan and p not in wan_busy:
                wan[str(p)] = d["listen"]
            if st.on_lan and p not in lan_busy:
                lan[str(p)] = d["listen"]
    return {"enabled": bool(wan or lan), "wan": wan, "lan": lan}


def _wan_serve(w):
    """The box as DHCP server / DNS forwarder on the network behind this line (only fixed, private addresses)."""
    if w.proto != "static" or not (w.serve_dhcp or w.serve_dns) or not w.private:
        return None
    out = {"cidr": w.address, "dns": bool(w.serve_dns or (w.serve_dhcp and w.dhcp_dns == "box"))}
    if w.serve_dhcp:
        out["dhcp"] = {"start": w.dhcp_start, "end": w.dhcp_end, "lease": w.dhcp_lease or "12h",
                       "netmask": str(w.network.netmask), "router": w.dhcp_router or w.gateway,
                       "dns": w.dns_handed()}
    return out


def _relayed():
    try:
        from apps.mikrotik.services.box_dhcp import cfg
        return cfg()
    except Exception:                                       # noqa: BLE001
        return []


def _mikrotik_cfg():
    from apps.core.modules import is_enabled
    if not is_enabled("mikrotik"):
        return {"enabled": False}
    from apps.mikrotik.services.locate import cache_nets, customer_nets, customer_routes, firewall_sets
    nas, flows = firewall_sets()        # also pushed live when a router's address changes (no Apply needed)
    # customers: routers' hotspot networks (phones reach the portal and the emergency app with their own address);
    # routes: replies to them go back through their router (also pushed live: locate.sync_firewall)
    return {"enabled": True, "nas": nas, "flows": flows, "cache": cache_nets(), "customers": customer_nets(),
            "routes": customer_routes()}


def _cdn_cfg():
    """TapTap CDN: whether its service runs, and the port other boxes reach it on (open on the WAN)."""
    from apps.core.modules import is_enabled
    if not is_enabled("cdn"):
        return {"enabled": False}
    from apps.cdn.models import CdnSettings
    s = CdnSettings.get()
    return {"enabled": s.enabled, "port": int(s.port), "peers": bool(s.enabled and s.serve_peers)}


def _proxy_cfg():
    """Which networks' web / secure sites go through the proxy, and where the office proxy is offered."""
    from apps.core.modules import is_enabled
    if not is_enabled("proxy"):
        return {"enabled": False}
    from apps.network.models import Network
    from apps.proxy.models import ProxySettings
    st = ProxySettings.get()
    nets = {str(n.pk): n.iface for n in Network.objects.all()}

    def ifs(ids):
        return sorted({nets[str(i)] for i in ids or [] if str(i) in nets})
    web, tls, office = ifs(st.web_networks), ifs(st.tls_networks), ifs(st.office_networks)
    return {"enabled": True, "web": web, "tls": tls, "office": office, "quic": tls if st.steer_quic else [],
            "wpad": bool(st.wpad and office), "port_explicit": st.PORT_EXPLICIT, "port_web": st.PORT_WEB,
            "port_tls": st.PORT_TLS, "metered": bool(st.metered)}


def _talk_cfg():
    """Where people may call from (networks, the phone app's tunnel, partner tunnels) and the outside line."""
    from apps.core.modules import is_enabled
    if not is_enabled("talk"):
        return {"enabled": False}
    import socket

    from apps.network.models import Network
    from apps.talk.models import TalkSettings, Trunk
    st = TalkSettings.get()
    nets = Network.objects.all()
    if st.networks:
        nets = nets.filter(pk__in=st.networks)
    t = Trunk.get()
    trunk_ips = []
    if t.ready():
        try:
            trunk_ips = sorted({i[4][0] for i in socket.getaddrinfo(t.host, t.port, socket.AF_INET)})
        except OSError:
            trunk_ips = []
    return {"enabled": True, "ifaces": sorted({n.iface for n in nets}), "rtp": [st.rtp_start, st.rtp_end],
            "trunk_ips": trunk_ips, "partners": is_enabled("team")}


def _team_on():
    from apps.core.modules import is_enabled
    return is_enabled("team")


def _team_boxes():
    """The other boxes of the team that share web apps with this one: they reach its private line (port 8092)."""
    if not _team_on():
        return []
    from urllib.parse import urlsplit

    from apps.team.models import AppCopy, Peer
    if not AppCopy.objects.exists():
        return []
    hosts = {urlsplit(p.url).hostname for p in Peer.objects.filter(kind="member", enabled=True)}
    return sorted(h for h in hosts if h and _is_ip4(h))


def _is_ip4(a):
    import ipaddress
    try:
        ipaddress.IPv4Address(str(a))
        return True
    except ValueError:
        return False


def _cctv_cfg():
    """CCTV: the recorder service, and WebRTC live view (UDP 8555) from the management networks and the phone tunnel."""
    from apps.core.modules import is_enabled
    if not is_enabled("cctv"):
        return {"enabled": False}
    try:
        from apps.cctv.models import CctvSettings
        webrtc = CctvSettings.get().webrtc
    except Exception:
        webrtc = True
    return {"enabled": True, "webrtc": webrtc, "zones": ["lan", "mgmt"]}


def _vm_cfg():
    """The virtual machines' networks (apps/vm/services/net.py): bridges with addresses, names, and what they reach."""
    try:
        from apps.vm.services import net
        return net.cfg()
    except Exception:                                    # noqa: BLE001 — a migration not applied yet
        return {"enabled": False}


def _docker_cfg():
    """Docker: its bridges may reach the internet (apps and pipeline steps), and an app that asks for it answers on one
    port of the internet side. Nothing else of Docker is reachable: apps listen only on 127.0.0.1, behind nginx."""
    from apps.core.modules import is_enabled
    if not is_enabled("docker"):
        return {"enabled": False}
    try:
        from apps.docker.models import DockerSettings, WebApp
        if not DockerSettings.get().installed:
            return {"enabled": False}
        public = [{"name": a.name, "port": a.public_port, "from": a.public_from_list()}
                  for a in WebApp.objects.filter(internet=True, public_port__isnull=False).order_by("public_port")]
        return {"enabled": True, "public": public}
    except Exception:                                    # noqa: BLE001 — a migration not applied yet
        return {"enabled": False}


def _fleet_cfg():
    """The fleet: the port where trackers call in, from the office networks and, if its owner says so, from the internet."""
    from apps.core.modules import is_enabled
    if not is_enabled("fleet"):
        return {"enabled": False}
    try:
        from apps.fleet.models import FleetSettings
        s = FleetSettings.get()
        return {"enabled": True, "port": s.port, "wan": s.wan}
    except Exception:                                    # noqa: BLE001 — a migration not applied yet
        return {"enabled": False}


def _iot_cfg():
    """Sense: the ehs-iot service, the box's MQTT broker (1883) and the attendance machines' port (8081), both only
    from the office / management networks."""
    from apps.core.modules import is_enabled
    if not is_enabled("iot"):
        return {"enabled": False}
    try:
        from apps.iot.models import IotSettings
        s = IotSettings.get()
        import hashlib
        pw = s.broker_password()
        salt = hashlib.sha256(f"ehs-mqtt:{settings.SECRET_KEY}:{s.broker_user}".encode()).digest()[:12]
        online_from = []
        for n in (s.zk_online_from or "").replace(",", "\n").splitlines():
            try:
                online_from.append(str(ipaddress.ip_network(n.strip(), strict=False)))
            except ValueError:
                continue
        return {"enabled": True, "broker": s.broker, "anonymous": s.broker_anonymous, "zk_port": s.zk_port,
                "passwd": mosquitto_passwd(s.broker_user, pw, salt=salt), "zones": ["lan", "mgmt"],
                "zk_online": bool(s.zk_online), "zk_online_from": [x for x in online_from if ":" not in x]}
    except Exception:
        return {"enabled": True, "broker": False, "zk_port": True, "zones": ["lan", "mgmt"]}


def mosquitto_passwd(user, password, salt=None, iterations=101):
    """A mosquitto 2 password-file line ($7$ = PBKDF2-SHA512), made here so no password goes on a command line."""
    import base64
    import hashlib
    import os
    salt = salt or os.urandom(12)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, iterations, 64)
    return f"{user}:$7${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}\n"


def mosquitto_conf(io):
    return ("# Generated by EasyHotSpot (Sense): the box's MQTT broker for sensors and gateways\n"
            "per_listener_settings false\n"
            "listener 1883\n"
            f"allow_anonymous {'true' if io.get('anonymous') else 'false'}\n"
            "password_file /etc/mosquitto/ehs-passwd\n"
            "max_keepalive 300\n")


def _link_cfg():
    from apps.core.modules import is_enabled
    if not is_enabled("link"):
        return {"enabled": False}
    from apps.link.models import LinkSettings
    s = LinkSettings.get()
    return {"enabled": True, "iface": "ehs-link", "port": s.port, "subnet": s.subnet, "allow_lan": s.allow_lan}


def _market_walled():
    """Print near you: map pictures for customers who are not logged in yet (when the owner allows it)."""
    try:
        from apps.core.modules import is_enabled
        from apps.printing.models import PrintMarketSettings
        if not is_enabled("printing"):
            return []
        ms = PrintMarketSettings.objects.first()
        return ["tile.openstreetmap.org"] if ms and ms.enabled and ms.street_map else []
    except Exception:
        return []


def _print_cfg():
    from apps.core.modules import is_enabled
    if not is_enabled("printing"):
        return {"enabled": False}
    from apps.core.models import ApplianceSettings
    from apps.printing.models import PrintSettings
    ps = PrintSettings.get()
    return {"enabled": True, "zones": sorted(ps.zone_list()),
            "allow_from": [x.strip() for x in ps.allow_from.splitlines() if x.strip()],
            "hostname": ApplianceSettings.get().hostname, "history_days": 30, "keep_files_hours": 24}


def _ids_cfg():
    try:
        from apps.security.models import SecuritySettings, Suppression
    except ImportError:
        return {"mode": "off"}
    from apps.core.modules import is_enabled
    if not is_enabled("security"):
        return {"mode": "off"}
    ss = SecuritySettings.get()
    from django.db.models import Q
    from django.utils import timezone
    sup = [{"sid": x.sid, "ip": x.ip} for x in
           Suppression.objects.filter(sid__isnull=False).filter(Q(until__isnull=True) | Q(until__gt=timezone.now()))
           .order_by("sid", "ip")]
    return {"mode": ss.mode, "policy": ss.policy, "performance": ss.performance, "inspect_wan": ss.inspect_wan,
            "log_protocols": ss.log_protocols, "block_bittorrent": ss.block_bittorrent, "suppress": sup}


def build_bundle(cfg=None):
    cfg = cfg or build_cfg()
    files = {}
    for name, content in networkd.render(cfg).items():
        files[f"/etc/systemd/network/{name}"] = content
    for w in cfg["wans"]:
        if w["proto"] == "pppoe":
            peer, secret = networkd.render_pppoe(w)
            files[f"/etc/ppp/peers/ehs-{w['name']}"] = peer
            files[f"/etc/ppp/chap-secrets.d/ehs-{w['name']}"] = secret
    files[DNSMASQ_CONF] = dnsmasq.render(cfg)
    # EasyHotSpot now owns every port: retire the boot-time "DHCP on all ports" file
    files["/etc/systemd/network/10-ehs-bootstrap.network"] = None
    # the box's own resolver: configured upstreams first, the ISP's (from DHCP) as well
    up = " ".join(cfg["dns"]["upstream"])
    files["/etc/systemd/resolved.conf.d/easyhotspot.conf"] = (
        f"# Generated by EasyHotSpot\n[Resolve]\nDNS={up}\nFallbackDNS=1.1.1.1 9.9.9.9\nDNSStubListener=yes\n")
    ruleset = nft.render(cfg)
    files[NFT_FILE] = ruleset
    ids_files = suricata.render(cfg)
    files.update(ids_files)
    cmds = []
    cmds += [f"ip link set {b['name']} up || true" for b in cfg["bridges"]]
    cmds += routing.render_cmds(cfg)
    cmds += routing.static_route_cmds(cfg["static_routes"])
    cmds += routing.router_route_cmds((cfg.get("mikrotik") or {}).get("routes") or [])
    cmds += tc.base_cmds(cfg)
    for w in cfg["wans"]:
        if w["proto"] == "pppoe":
            cmds.append(f"pgrep -f 'call ehs-{w['name']}' >/dev/null || pppd call ehs-{w['name']}")
    # tc trees were rebuilt -> agent re-adds per-client classes in _restore_clients via nft step;
    # run it again after tc so classes exist on the fresh qdisc
    cmds.append("true # clients restored by agent")
    restart_if_changed = {}
    if (cfg.get("printing") or {}).get("enabled"):
        files[cups.CUPSD_CONF] = cups.render(cfg)
        files["/etc/easyhotspot/print-enabled"] = "1\n"     # updates keep CUPS running
        cmds.append("install -d -m 0700 /var/spool/ehs-print/release; "
                    "systemctl enable avahi-daemon cups ehs-printd >/dev/null 2>&1; "
                    "systemctl start avahi-daemon cups ehs-printd || true")
        restart_if_changed["cups"] = [cups.CUPSD_CONF]
    else:
        files["/etc/easyhotspot/print-enabled"] = None
        cmds.append("systemctl disable --now ehs-printd >/dev/null 2>&1; "
                    "systemctl disable --now cups.path cups.socket cups >/dev/null 2>&1 || true")
    if (cfg.get("mikrotik") or {}).get("enabled"):
        # boxes updated by hand (git pull / git am) never got the unit: install it when missing or changed
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-radius.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-radius.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-radius.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-radius >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now ehs-radius >/dev/null 2>&1 || true")
    files["/etc/easyhotspot/cctv-enabled"] = "1\n" if (cfg.get("cctv") or {}).get("enabled") else None
    if (cfg.get("cctv") or {}).get("enabled"):
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-nvr.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-nvr.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-nvr.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-nvr >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now ehs-nvr >/dev/null 2>&1 || true")
    if (cfg.get("team") or {}).get("enabled"):            # RADIUS team & partners: heartbeats, copies, failover
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-team.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-team.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-team.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-team >/dev/null 2>&1 || true")
    else:                                                   # off: the service and the partner tunnels (ehs-p…) stop
        cmds.append("systemctl disable --now ehs-team >/dev/null 2>&1 || true")
        cmds.append("for f in /etc/wireguard/ehs-p*.conf; do [ -e \"$f\" ] && systemctl disable --now "
                    "\"wg-quick@$(basename \"$f\" .conf)\" >/dev/null 2>&1; done; true")
    if (cfg.get("talk") or {}).get("enabled"):           # EHS Talk: the call server and its files
        try:
            from apps.talk import core as talk
            for name, content in talk.files().items():
                files[f"/etc/asterisk/{name}"] = content
        except Exception:                                  # noqa: BLE001 — the runtime sync writes them anyway
            pass
        # start it if it is not running; else reload what changed — calls going on are never cut by an Apply
        cmds.append("install -d -o asterisk -g asterisk /var/log/asterisk/cdr-custom 2>/dev/null; "
                    "chgrp asterisk /etc/asterisk/pjsip.conf /etc/asterisk/extensions.conf 2>/dev/null; "
                    "if systemctl is-active --quiet asterisk; then asterisk -rx 'module reload res_pjsip.so' "
                    ">/dev/null; asterisk -rx 'dialplan reload' >/dev/null; asterisk -rx 'module reload http' "
                    ">/dev/null; else systemctl enable --now asterisk >/dev/null 2>&1; fi; true")
    else:
        cmds.append("systemctl disable --now asterisk >/dev/null 2>&1 || true")
    if (cfg.get("proxy") or {}).get("enabled"):          # proxy & cache: web, secure sites by name, office proxy
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-proxy.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-proxy.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-proxy.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-proxy >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now ehs-proxy >/dev/null 2>&1 || true")
    if (cfg.get("cdn") or {}).get("enabled"):            # TapTap CDN: serves its customers and other boxes
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-cdn.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-cdn.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-cdn.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-cdn >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now ehs-cdn >/dev/null 2>&1 || true")
    fl = cfg.get("fleet") or {}
    if fl.get("enabled"):
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-fleet.service"
        port = f"/etc/easyhotspot/fleet-port-{int(fl['port'])}"          # another port: the service begins anew with it
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-fleet.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-fleet.service && systemctl daemon-reload; "
                    f"systemctl enable --now ehs-fleet >/dev/null 2>&1; [ -e {port} ] || {{ rm -f /etc/easyhotspot/fleet-port-*; touch {port}; systemctl restart ehs-fleet; }} || true")
    else:
        cmds.append("systemctl disable --now ehs-fleet >/dev/null 2>&1 || true")
    io = cfg.get("iot") or {}
    files["/etc/easyhotspot/iot-enabled"] = "1\n" if io.get("enabled") else None
    if io.get("enabled"):
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-iot.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-iot.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-iot.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-iot >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now ehs-iot >/dev/null 2>&1 || true")
    if io.get("enabled") and io.get("broker"):
        files["/etc/easyhotspot/mosquitto-secret-passwd"] = io.get("passwd", "")
        files["/etc/easyhotspot/mosquitto.conf"] = mosquitto_conf(io)
        cmds.append("command -v mosquitto >/dev/null && { "
                    "C=0; cmp -s /etc/easyhotspot/mosquitto.conf /etc/mosquitto/conf.d/easyhotspot.conf || C=1; "
                    "cmp -s /etc/easyhotspot/mosquitto-secret-passwd /etc/mosquitto/ehs-passwd || C=1; "
                    "install -m 0644 /etc/easyhotspot/mosquitto.conf /etc/mosquitto/conf.d/easyhotspot.conf; "
                    "install -m 0640 -o root -g mosquitto /etc/easyhotspot/mosquitto-secret-passwd /etc/mosquitto/ehs-passwd; "
                    "systemctl enable mosquitto >/dev/null 2>&1; "
                    "if [ $C = 1 ]; then systemctl restart mosquitto; else systemctl start mosquitto; fi; } || true")
    else:
        files["/etc/easyhotspot/mosquitto.conf"] = None
        files["/etc/easyhotspot/mosquitto-secret-passwd"] = None
        cmds.append("rm -f /etc/mosquitto/conf.d/easyhotspot.conf /etc/mosquitto/ehs-passwd; "
                    "systemctl disable --now mosquitto >/dev/null 2>&1 || true")
    if (cfg.get("link") or {}).get("enabled"):
        cmds.append("[ -f /etc/wireguard/ehs-link.conf ] && systemctl enable --now wg-quick@ehs-link >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now wg-quick@ehs-link >/dev/null 2>&1 || true")
    if (cfg.get("honeypot") or {}).get("enabled"):
        unit = f"{settings.BASE_DIR}/packaging/systemd/ehs-honeypot.service"
        cmds.append(f"[ -f {unit} ] && ! cmp -s {unit} /etc/systemd/system/ehs-honeypot.service && "
                    f"install -m 0644 {unit} /etc/systemd/system/ehs-honeypot.service && systemctl daemon-reload; "
                    "systemctl enable --now ehs-honeypot >/dev/null 2>&1 || true")
    else:
        cmds.append("systemctl disable --now ehs-honeypot >/dev/null 2>&1 || true")
    ids_on = cfg.get("ids", {}).get("mode", "off") != "off"
    if ids_on:
        cmds.append("systemctl enable ehs-suricata >/dev/null 2>&1; systemctl start ehs-suricata || true")
    else:
        cmds.append("systemctl disable --now ehs-suricata >/dev/null 2>&1 || true")
    return {
        "files": files,
        "nft": ruleset,
        "cmds": cmds,
        "reload": ["dnsmasq", "systemd-resolved"],
        "networkd_ifaces": sorted({w["iface"] for w in cfg["wans"] if w["proto"] != "pppoe"}
                                  | {n["iface"] for n in cfg["lans"]}
                                  | {p for b in cfg["bridges"] for p in b["ports"]}
                                  | {v["parent"] for v in cfg["vlans"]}),
        "route_refresh": routing.refresh_cmds(cfg),
        "remove_glob": [("/etc/systemd/network", "50-ehs-")],
        # a HUP (reload) re-reads only dnsmasq's host files: a changed configuration needs a restart, which with the
        # box's dnsmasq unit (foreground, guarded) takes a second and can't hang
        "restart_if_changed": {**restart_if_changed, "dnsmasq": [DNSMASQ_CONF],
                               **({"ehs-suricata": [p for p in ids_files if not p.endswith((".conf", "update.yaml"))]}
                                  if ids_on else {})},
        "meta": {"cfg": cfg, "version": settings.VERSION},
    }


def _admin_seen():
    from ..models import AdminSeen
    return AdminSeen.recent()


def admin_reach(cfg):
    """Where the admin page can be opened after this Apply, in words (the console and the Apply page say it)."""
    from engine.nft import lifeline
    hs = set(cfg["hotspot"]["ifaces"])
    mg = cfg["mgmt"]
    out = [f"{n['name']} ({n['cidr']})" for n in cfg["lans"] if n["zone"] in mg.get("zones", ["lan", "mgmt"])
           and n["iface"] not in hs]
    out += [f"{n['name']} ({n['cidr']}, hotspot: by the box's address)" for n in cfg["lans"]
            if n["zone"] in mg.get("zones", ["lan", "mgmt"]) and n["iface"] in hs]
    if mg.get("wan_access"):
        out.append("the internet (remote management is on)")
    out += [f"{x} (allowed by hand)" for x in mg.get("allow_from") or []]
    sources, why = lifeline(cfg)
    if sources:
        out.append("lifeline — " + " and ".join(why))
    return out


def summarize(cfg):
    return {
        "wans": len(cfg["wans"]), "networks": len(cfg["lans"]),
        "hotspot_networks": len(cfg["hotspot"]["ifaces"]), "rules": len(cfg["rules"]),
        "forwards": len(cfg["forwards"]), "walled": len(cfg["hotspot"]["walled_domains"]) + len(cfg["hotspot"]["walled_nets"]),
    }


def validate_cfg(cfg):
    """Human-friendly sanity checks before we hand anything to the kernel."""
    problems = []
    if not cfg["wans"]:
        problems.append("No WAN link is enabled — clients will have no internet.")
    names = [n["iface"] for n in cfg["lans"]]
    if len(names) != len(set(names)):
        problems.append("Two networks use the same interface.")
    wan_ifs = {w["iface"] for w in cfg["wans"]}
    for n in cfg["lans"]:
        if n["iface"] in wan_ifs:
            problems.append(f"Network {n['name']} uses WAN interface {n['iface']}.")
    for w in cfg["wans"]:
        sv = w.get("serve") or {}
        if sv.get("dhcp"):
            net = ipaddress.IPv4Interface(sv["cidr"]).network
            for n in cfg["lans"]:
                if ipaddress.IPv4Interface(n["cidr"]).network.overlaps(net):
                    problems.append(f"The network behind {w['name']} ({net}) overlaps {n['name']}: the box can't "
                                    "hand out addresses on both.")
    for n in cfg["lans"]:
        try:
            ipaddress.IPv4Interface(n["cidr"])
        except ValueError:
            problems.append(f"Network {n['name']} has an invalid address.")
    from engine.nft import lifeline
    if not any(n["zone"] in ("lan", "mgmt") for n in cfg["lans"]) and not cfg["mgmt"]["wan_access"] \
            and not cfg["mgmt"]["allow_from"] and not lifeline(cfg)[0]:
        problems.append("No LAN/management network and no remote access — you could lock yourself out.")
    return problems


# Live status the monitor writes every few seconds; the running system already follows it,
# so it is never a reason to Apply.
VOLATILE_WAN_KEYS = {"up"}


def _canonical(v):
    if isinstance(v, dict):
        return {k: _canonical(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        items = [_canonical(x) for x in v]
        if all(not isinstance(x, (dict, list)) for x in items):
            return sorted(items, key=lambda x: (x is None, str(x)))    # sets (MACs, domains…): order is noise
        return items                                                    # rules, WANs…: order matters
    return v


def fingerprint(cfg=None):
    """sha256 of what Apply would push, minus live status.  Equal fingerprints = nothing to apply."""
    cfg = dict(cfg if cfg is not None else build_cfg())
    cfg["wans"] = [{k: v for k, v in w.items() if k not in VOLATILE_WAN_KEYS} for w in cfg.get("wans", [])]
    if isinstance(cfg.get("mikrotik"), dict):    # routers' addresses are kept up to date live (mt_sets)
        cfg["mikrotik"] = {k: v for k, v in cfg["mikrotik"].items() if k not in ("nas", "flows", "customers", "routes")}
    blob = json.dumps(_canonical(cfg), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _app_control():
    """TapTap App & site control (apps/taptap/appctl.py); never stops a config from being built."""
    try:
        from apps.taptap.appctl import build
        return build()
    except Exception:                                   # noqa: BLE001
        import logging
        logging.getLogger("ehs.config").exception("app control skipped")
        return {"rules": [], "domains": {}}


def _address_lists(AddressList):
    lists = {a.name: a.entry_list() for a in AddressList.objects.all()}
    for name, names in (_app_control().get("domains") or {}).items():
        if name in lists:
            lists[name] = list(dict.fromkeys(lists[name] + names))
    return lists
