"""
Suricata (IDS/IPS) configuration renderer — a pure function of the config dict, like
the other engine modules.  EasyHotSpot owns a complete, small suricata.yaml instead of
patching the distribution file, so upgrades of the suricata package never change it.

IDS mode  : af-packet on the hotspot / LAN (and optionally WAN) ports; nothing in the
            traffic path, attackers are stopped by EasyHotSpot's active response.
IPS mode  : NFQUEUE from a separate nft chain that runs *after* EasyHotSpot's own
            filter (priority 10) with `bypass`: if Suricata stops, traffic still flows.
"""
import ipaddress

BASE = "/etc/easyhotspot/suricata"
LOG_DIR = "/var/log/easyhotspot/suricata"
RULE_DIR = "/var/lib/easyhotspot/suricata/rules"
SOCKET = "/run/ehs-suricata/suricata.socket"
QUEUES = 2

PERF = {
    # max-pending-packets, detect profile, stream memcap, flow memcap, ring size
    "low": (1024, "low", "64mb", "64mb", 2048),
    "medium": (2048, "medium", "128mb", "128mb", 4096),
    "high": (4096, "high", "512mb", "256mb", 16384),
}

# Severity in EasyHotSpot terms: 1 critical · 2 high · 3 medium · 4 low · 5 info.
# Each rule: (sid, action-class, severity, rule body).  action-class "drop" rules drop in IPS mode.
LOCAL_RULES = [
    (9000001, "drop", 2, 'udp !$EHS_GATEWAYS 67 -> any 68 (msg:"EHS Rogue DHCP server answering on the network"; '
                         'content:"|02|"; offset:0; depth:1; threshold: type limit, track by_src, count 1, seconds 300; '
                         'classtype:policy-violation;'),
    (9000002, "drop", 2, 'tcp $HOME_NET any -> any [23,2323] (msg:"EHS Client scanning Telnet (IoT botnet behaviour)"; '
                         'flow:to_server; flags:S; threshold: type both, track by_src, count 20, seconds 60; classtype:trojan-activity;'),
    (9000003, "drop", 2, 'tcp $HOME_NET any -> $EXTERNAL_NET 445 (msg:"EHS Client spreading over SMB (worm behaviour)"; '
                         'flow:to_server; flags:S; threshold: type both, track by_src, count 15, seconds 60; classtype:trojan-activity;'),
    (9000004, "drop", 2, 'tcp $HOME_NET any -> $EXTERNAL_NET any (msg:"EHS Crypto-mining (stratum) from a client"; '
                         'flow:to_server,established; content:"mining.subscribe"; fast_pattern; '
                         'threshold: type limit, track by_src, count 1, seconds 600; classtype:coin-mining;'),
    (9000005, "alert", 3, 'tcp $HOME_NET any -> $EHS_GATEWAYS ![53,80,443,8880,8728,22] (msg:"EHS Client port-scanning the gateway"; '
                          'flow:to_server; flags:S; threshold: type both, track by_src, count 25, seconds 30; classtype:attempted-recon;'),
    (9000006, "alert", 3, 'tcp $EXTERNAL_NET any -> $EHS_SELF $SSH_PORTS (msg:"EHS SSH brute force against the box"; '
                          'flow:to_server; flags:S; threshold: type both, track by_src, count 12, seconds 60; classtype:attempted-admin;'),
    (9000007, "alert", 3, 'dns $HOME_NET any -> any any (msg:"EHS Possible DNS tunnelling (very long names)"; '
                          'dns.query; bsize:>110; threshold: type both, track by_src, count 25, seconds 60; '
                          'classtype:policy-violation;'),
    (9000008, "drop", 3, 'tcp $HOME_NET any -> $EXTERNAL_NET 25 (msg:"EHS Client sending mail directly (spam bot)"; '
                         'flow:to_server; flags:S; threshold: type both, track by_src, count 20, seconds 60; classtype:trojan-activity;'),
    (9000009, "drop", 3, 'http $EXTERNAL_NET any -> $EHS_SELF any (msg:"EHS Web scanner probing the box"; '
                         'flow:to_server,established; http.user_agent; '
                         'pcre:"/(sqlmap|nikto|masscan|zgrab|nmap|nuclei|dirbuster|gobuster|wpscan)/i"; '
                         'threshold: type limit, track by_src, count 1, seconds 300; classtype:web-application-attack;'),
    (9000010, "alert", 3, 'tcp $HOME_NET any -> $EXTERNAL_NET [3389,5900] (msg:"EHS Client scanning remote desktop ports"; '
                          'flow:to_server; flags:S; threshold: type both, track by_src, count 20, seconds 60; classtype:attempted-recon;'),
    (9000011, "drop", 2, 'http $HOME_NET any -> $EXTERNAL_NET any (msg:"EHS Client downloading a script from a raw IP to a shell"; '
                         'flow:to_server,established; http.user_agent; pcre:"/^(curl|wget|python-requests|busybox)/i"; '
                         'http.uri; pcre:"/\\.(sh|elf|arm7?|mips|x86)$/i"; classtype:trojan-activity;'),
    (9000012, "alert", 4, 'tcp $EXTERNAL_NET any -> $EHS_SELF [23,445,1433,3306,3389,5900,6379] '
                          '(msg:"EHS Internet scan of risky ports on the box"; flow:to_server; flags:S; '
                          'threshold: type both, track by_src, count 5, seconds 60; classtype:attempted-recon;'),
]
TORRENT_RULE = (9000020, "drop", 4, 'udp $HOME_NET any -> $EXTERNAL_NET any (msg:"EHS BitTorrent (DHT) from a hotspot client"; '
                                    'content:"d1:ad2:id20:"; depth:12; threshold: type limit, track by_src, count 1, seconds 600; '
                                    'classtype:policy-violation;')

DROP_CLASSTYPES = {
    "monitor": [],
    "balanced": ["trojan-activity", "exploit-kit", "command-and-control", "coin-mining", "domain-c2",
                 "targeted-activity", "shellcode-detect"],
    "strict": ["trojan-activity", "exploit-kit", "command-and-control", "coin-mining", "domain-c2",
               "targeted-activity", "shellcode-detect", "attempted-admin", "attempted-user",
               "web-application-attack", "attempted-dos", "successful-admin", "successful-user"],
}
LOCAL_DROP_POLICY = {"monitor": set(), "balanced": {"drop"}, "strict": {"drop", "alert"}}


def _group(nets):
    nets = [n for n in nets if n]
    return "[" + ",".join(nets) + "]" if nets else "any"


def local_rules(cfg):
    ids = cfg.get("ids") or {}
    mode, policy = ids.get("mode", "off"), ids.get("policy", "balanced")
    rules = list(LOCAL_RULES) + ([TORRENT_RULE] if ids.get("block_bittorrent") else [])
    out = ["# EasyHotSpot Shield — built-in detections (generated; edit in Security › IDS/IPS)"]
    for sid, cls, sev, body in rules:
        action = "drop" if mode == "ips" and cls in LOCAL_DROP_POLICY.get(policy, set()) else "alert"
        meta = f" metadata:ehs_severity {sev};"
        out.append(f"{action} {body}{meta} sid:{sid}; rev:2;)")
    return "\n".join(out) + "\n"


def suricata_yaml(cfg):
    ids = cfg.get("ids") or {}
    lans = cfg.get("lans", [])
    wans = [w for w in cfg.get("wans", []) if w.get("enabled", True)]
    perf = PERF.get(ids.get("performance", "low"), PERF["low"])
    home = [str(ipaddress.ip_interface(n["cidr"]).network) for n in lans if n.get("cidr")]
    gws = [str(ipaddress.ip_interface(n["cidr"]).ip) for n in lans if n.get("cidr")]
    self_ips = gws + [str(ipaddress.ip_interface(w["address"]).ip) for w in wans if w.get("address")]
    if any(not w.get("address") for w in wans):
        self_ips = []          # a DHCP / PPPoE WAN address is only known at run time: match any destination
    ssh_port = int((cfg.get("mgmt") or {}).get("ssh_port", 22))
    listen = [n["iface"] for n in lans]
    if ids.get("inspect_wan", True):
        listen += [w["iface"] for w in wans]
    listen = list(dict.fromkeys(listen))
    y = []
    a = y.append
    a("%YAML 1.1")
    a("---")
    a("# Generated by EasyHotSpot — do not edit (Security › IDS/IPS)")
    a("vars:")
    a("  address-groups:")
    home_s = _group(home) if home else "[10.0.0.0/8,172.16.0.0/12,192.168.0.0/16]"
    a(f'    HOME_NET: "{home_s}"')
    a('    EXTERNAL_NET: "!$HOME_NET"')
    for g in ("HTTP_SERVERS", "SMTP_SERVERS", "SQL_SERVERS", "DNS_SERVERS", "TELNET_SERVERS", "DC_SERVERS",
              "DNP3_SERVER", "DNP3_CLIENT", "MODBUS_CLIENT", "MODBUS_SERVER", "ENIP_CLIENT", "ENIP_SERVER"):
        a(f'    {g}: "$HOME_NET"')
    a('    AIM_SERVERS: "$EXTERNAL_NET"')
    a(f'    EHS_GATEWAYS: "{_group(gws)}"')
    a(f'    EHS_SELF: "{_group(self_ips)}"')
    a("  port-groups:")
    for k, v in (("HTTP_PORTS", '"80"'), ("SHELLCODE_PORTS", '"!80"'), ("ORACLE_PORTS", "1521"),
                 ("SSH_PORTS", f'"[22,{ssh_port}]"' if ssh_port != 22 else "22"), ("DNP3_PORTS", "20000"),
                 ("MODBUS_PORTS", "502"), ("FILE_DATA_PORTS", '"[$HTTP_PORTS,110,143]"'), ("FTP_PORTS", "21"),
                 ("GENEVE_PORTS", "6081"), ("VXLAN_PORTS", "4789"), ("TEREDO_PORTS", "3544")):
        a(f"    {k}: {v}")
    a(f"default-log-dir: {LOG_DIR}")
    a("stats:")
    a("  enabled: yes")
    a("  interval: 60")
    a("outputs:")
    a("  - eve-log:")
    a("      enabled: yes")
    a("      filetype: regular")
    a("      filename: eve.json")
    a("      types:")
    a("        - alert:")
    a("            tagged-packets: no")
    a("            metadata: yes")
    a("        - anomaly:")
    a("            enabled: yes")
    a("            types:")
    a("              decode: no")
    a("              stream: no")
    a("              applayer: yes")
    if ids.get("log_protocols"):
        a("        - dns:")
        a("            version: 2")
        a("            requests: no")
        a("            responses: yes")
        a("        - tls:")
        a("            extended: no")
        a("        - http:")
        a("            extended: no")
        a("        - ssh")
    a("        - stats:")
    a("            totals: yes")
    a("            threads: no")
    a("            deltas: no")
    a("logging:")
    a("  default-log-level: notice")
    a("  outputs:")
    a("    - console:")
    a("        enabled: no")
    a("    - file:")
    a("        enabled: yes")
    a("        level: info")
    a(f"        filename: {LOG_DIR}/suricata.log")
    a("af-packet:")
    for i, dev in enumerate(listen):
        a(f"  - interface: {dev}")
        a(f"    cluster-id: {98 - i}")
        a("    cluster-type: cluster_flow")
        a("    defrag: yes")
        a("    use-mmap: yes")
        a("    tpacket-v3: yes")
        a(f"    ring-size: {perf[4]}")
    a("  - interface: default")
    a("nfq:")
    a("  mode: accept")
    a("  fail-open: yes")
    a(f"max-pending-packets: {perf[0]}")
    a("runmode: workers" if ids.get("mode") != "ips" else "runmode: autofp")
    a("host-mode: router" if ids.get("mode") == "ips" else "host-mode: auto")
    a("detect:")
    a(f"  profile: {perf[1]}")
    a("  sgh-mpm-context: auto")
    a("  inspection-recursion-limit: 3000")
    a("stream:")
    a(f"  memcap: {perf[2]}")
    a("  checksum-validation: no")
    a("  reassembly:")
    a(f"    memcap: {perf[2]}")
    a("    depth: 1mb")
    a("flow:")
    a(f"  memcap: {perf[3]}")
    a("  hash-size: 65536")
    a("  prealloc: 10000")
    a("app-layer:")
    a("  protocols:")
    for proto in ("tls", "http", "dns", "ssh", "smtp", "smb", "ftp", "dhcp", "krb5", "ntp", "tftp", "snmp",
                  "rdp", "sip", "http2", "quic", "mqtt", "ike", "nfs", "dcerpc", "imap", "telnet", "pgsql",
                  "rfb", "modbus", "dnp3", "enip", "bittorrent-dht"):
        a(f"    {proto}:")
        a("      enabled: yes")
        if proto == "dns":
            a("      tcp:")
            a("        enabled: yes")
            a("        detection-ports:")
            a("          dp: 53")
            a("      udp:")
            a("        enabled: yes")
            a("        detection-ports:")
            a("          dp: 53")
        if proto in ("dnp3", "modbus", "enip"):
            a("      detection-ports:")
            a(f"        dp: {dict(dnp3=20000, modbus=502, enip=44818)[proto]}")
        if proto == "http":
            a("      libhtp:")
            a("        default-config:")
            a("          personality: IDS")
            a("          request-body-limit: 100kb")
            a("          response-body-limit: 100kb")
    a("unix-command:")
    a("  enabled: yes")
    a(f"  filename: {SOCKET}")
    a(f"default-rule-path: {RULE_DIR}")
    a("rule-files:")
    a("  - suricata.rules")
    a(f"  - {BASE}/easyhotspot.rules")
    a("classification-file: /etc/suricata/classification.config")
    a("reference-config-file: /etc/suricata/reference.config")
    a(f"threshold-file: {BASE}/threshold.config")
    return "\n".join(y) + "\n"


def threshold_config(cfg):
    ids = cfg.get("ids") or {}
    out = ["# Generated by EasyHotSpot: suppressions (Security › Suppressions)"]
    for s in ids.get("suppress", []):
        if s.get("sid"):
            if s.get("ip"):
                out.append(f"suppress gen_id 1, sig_id {int(s['sid'])}, track by_src, ip {ipaddress.ip_address(s['ip'])}")
            else:
                out.append(f"suppress gen_id 1, sig_id {int(s['sid'])}")
    return "\n".join(out) + "\n"


def update_files(cfg):
    """suricata-update configuration: sources, what to disable and (IPS) what to turn into drop."""
    ids = cfg.get("ids") or {}
    policy = ids.get("policy", "balanced")
    upd = [
        "# Generated by EasyHotSpot",
        f"data-directory: {RULE_DIR}/..",
        f"disable-conf: {BASE}/disable.conf",
        f"drop-conf: {BASE}/drop.conf",
        "reload-command: suricatasc -c reload-rules " + SOCKET + " || true",
        "ignore:",
        '  - "*deleted.rules"',
        "sources:",
        "  - et/open",
    ]
    drop = ["# Rules turned into drop in IPS mode (policy: %s)" % policy]
    if ids.get("mode") == "ips":
        drop += [f"re:classtype:{c}" for c in DROP_CLASSTYPES.get(policy, [])]
    disable = ["# Noisy on hotspots — disabled by default",
               "group:emerging-info.rules", "group:emerging-games.rules", "group:emerging-chat.rules",
               "re:ET INFO", "re:ET POLICY Spotify", "re:ET POLICY Dropbox"]
    return {f"{BASE}/update.yaml": "\n".join(upd) + "\n", f"{BASE}/drop.conf": "\n".join(drop) + "\n",
            f"{BASE}/disable.conf": "\n".join(disable) + "\n"}


def env_file(cfg):
    ids = cfg.get("ids") or {}
    if ids.get("mode") == "ips":
        args = " ".join(f"-q {i}" for i in range(QUEUES))
    else:
        args = "--af-packet"
    return f'SURICATA_ARGS="{args}"\n'


def render(cfg):
    """Files for the apply bundle (all None when the IDS is off, so they are removed)."""
    ids = cfg.get("ids") or {}
    on = ids.get("mode", "off") in ("ids", "ips")
    files = {f"{BASE}/suricata.yaml": suricata_yaml(cfg) if on else None,
             f"{BASE}/easyhotspot.rules": local_rules(cfg) if on else None,
             f"{BASE}/threshold.config": threshold_config(cfg) if on else None,
             f"{BASE}/mode.env": env_file(cfg) if on else None}
    for k, v in update_files(cfg).items():
        files[k] = v if on else None
    return files


def nft_ips_chain(cfg):
    """Extra nft lines for the inet ehs table (empty unless IPS mode)."""
    ids = cfg.get("ids") or {}
    if ids.get("mode") != "ips":
        return []
    lan_if = [n["iface"] for n in cfg.get("lans", [])]
    if not lan_if:
        return []
    s = "{ " + ", ".join(f'"{i}"' for i in lan_if) + " }"
    q = f"0-{QUEUES - 1}" if QUEUES > 1 else "0"
    out = [
        "  chain ips {",
        "    type filter hook forward priority 10; policy accept;",
        "    # runs after EasyHotSpot's filter: only allowed traffic is inspected; bypass = fail-open",
        f"    iifname {s} counter queue flags bypass,fanout to {q}",
        f"    oifname {s} counter queue flags bypass,fanout to {q}",
        "  }",
    ]
    out += [
        # Customers talking to the box itself (DHCP, DNS, the portal — and scans of it).  Before the input
        # filter, so a scan of closed ports or a rogue DHCP server is seen even though the filter drops it.
        # Found with EasyHotSpot Lab: in IPS mode these rules never fired.
        "  chain ips_lan_input {",
        "    type filter hook input priority -5; policy accept;",
        f"    iifname {s} counter queue flags bypass,fanout to {q}",
        "  }",
        "  chain ips_lan_output {",
        "    type filter hook output priority 10; policy accept;",
        f"    oifname {s} counter queue flags bypass,fanout to {q}",
        "  }",
    ]
    wan_if = [w["iface"] for w in cfg.get("wans", []) if w.get("enabled", True)]
    if ids.get("inspect_wan", True) and wan_if:
        w = "{ " + ", ".join(f'"{i}"' for i in wan_if) + " }"
        out += [
            "  chain ips_input {",
            "    type filter hook input priority 10; policy accept;",
            "    # attacks on the box itself (web UI, SSH, API) — after the input filter, fail-open",
            f"    iifname {w} counter queue flags bypass,fanout to {q}",
            "  }",
            "  chain ips_output {",
            "    type filter hook output priority 10; policy accept;",
            "    # the box's replies: Suricata needs both directions to follow TCP / HTTP",
            f"    oifname {w} counter queue flags bypass,fanout to {q}",
            "  }",
        ]
    return out
