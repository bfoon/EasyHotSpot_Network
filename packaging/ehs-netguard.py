#!/usr/bin/python3 -I
"""
EasyHotSpot Net Guard — /opt/easyhotspot/packaging/ehs-netguard.py, run by ehs-netguard.service (root, standard
library only, so it keeps working when the app's own Python, its database or the root agent is the thing that broke).

    ehs-netguard.py run          the guard (systemd keeps it running)
    ehs-netguard.py status       what it sees, what it did
    ehs-netguard.py migrate-nm   copy the uplink NetworkManager was keeping (Wi-Fi name and key, a fixed address)
                                 into systemd-networkd / wpa_supplicant (only for `nm off`)
    ehs-netguard.py nm [keep|off]   NetworkManager beside EasyHotSpot, or not
    ehs-netguard.py nm-conf      write NetworkManager's share now (what it must leave to EasyHotSpot)

NetworkManager and EasyHotSpot share the box (`nm keep`, the default wherever NetworkManager is installed):
EasyHotSpot's systemd-networkd runs every card EasyHotSpot has set up (its WANs, LANs, hotspot bridge and ports,
VLANs, tunnels); NetworkManager runs everything else — the Wi-Fi or cable the box came online with, a USB modem, a
card plugged in later — and is told, in /etc/NetworkManager/conf.d/90-easyhotspot.conf, to leave EasyHotSpot's cards
alone. The moment the Setup wizard gives a card to EasyHotSpot, NetworkManager lets go of it. Its DNS goes through
systemd-resolved, so neither overwrites the other's /etc/resolv.conf.
With `nm off` NetworkManager is kept off and only started as the last rescue for the uplink (the old way).

Every 10 seconds:

  1. The network stack is up: systemd-networkd and systemd-resolved, and NetworkManager (`nm keep`) — each is
     unmasked, enabled and started again when it stopped, whoever stopped it; NetworkManager's share is kept up to
     date; /etc/resolv.conf points somewhere that answers.
  2. The box reaches the internet. When it does not, it climbs a ladder — each step only after the one before had
     its time to work, and never while an update installs or a network change was just applied:
        30 s   ask systemd-networkd to configure the uplink again (renew DHCP)
        75 s   bring up every network card that is down, restart systemd-networkd
        120 s  rescue DHCP on cards that have a cable but no address and are not the hotspot's or a LAN's
        180 s  Wi-Fi: start wpa_supplicant for a Wi-Fi uplink it knows
        240 s  NetworkManager, as a last resort, on those uplink cards only (the hotspot's ports stay unmanaged);
               every 10 minutes it hands the network back to systemd-networkd and keeps it there when that works
  3. The box's own services run — only when the root agent is not doing that itself (its heartbeat is older than
     2 minutes): the database, Redis, nginx, dnsmasq, the agent, the web app and the workers are started again.

Everything it does is in /run/ehs-netguard/state.json (ehs netguard) and /var/lib/easyhotspot/netguard-events.jsonl,
which the box's TapTap check-in sends (kind "hardware", hw "net").
"""
import configparser
import contextlib
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

RUN = "/run/ehs-netguard"
STATE = os.path.join(RUN, "state.json")
DATA = os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot")
EVENTS = os.path.join(DATA, "netguard-events.jsonl")
BEAT = os.path.join(DATA, "heartbeat.json")
UPD = "/var/lib/easyhotspot-updates/status.json"
NETWORKD = "/etc/systemd/network"
RESCUE = "/run/systemd/network/05-ehs-rescue-{}.network"
NM_RESCUE = "/run/NetworkManager/conf.d/90-ehs-rescue.conf"
NM_CONF = "/etc/NetworkManager/conf.d/90-easyhotspot.conf"
NM_POLICY = "/etc/easyhotspot/networkmanager"          # keep (default where it is installed) · off
BOOTSTRAP = os.path.join(NETWORKD, "10-ehs-bootstrap.network")
TICK = 10
STEPS = [(30, "renew"), (75, "restart"), (120, "rescue_dhcp"), (180, "wifi"), (240, "nm_rescue")]
HANDBACK = 600                                         # NetworkManager rescue: try networkd again this often
PROBES = [("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443), ("208.67.222.222", 443)]
NAMES = ("deb.debian.org", "taptapnetwork.com", "cloudflare.com")
FALLBACK_DNS = ["1.1.1.1", "8.8.8.8", "9.9.9.9"]
# the box's own services, in start order. Only started when systemd says they are enabled (a module that is off
# stays off) and the root agent's own healing is not running.
CORE = ["postgresql", "redis-server", "ehs-agent", "dnsmasq", "nginx", "ehs-web", "ehs-worker-fast", "ehs-worker",
        "ehs-beat", "ehs-rosapi"]
VIRTUAL = re.compile(r"^(lo|br|ehs|wg|veth|docker|ifb|tun|tap|virbr|vnet|dummy|bond|team|sit|ip6tnl|gre|ppp|"
                     r"zt|tailscale|lxc|vxlan|macvlan|p2p)|\.")


# ───────────────────────────────────────────────────────── helpers
def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (subprocess.TimeoutExpired, OSError) as e:
        return 124, str(e)


def unit_state(unit):
    rc, out = sh(["systemctl", "show", unit, "-p", "ActiveState", "-p", "UnitFileState", "-p", "LoadState"], 10)
    d = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    return d.get("ActiveState", ""), d.get("UnitFileState", ""), d.get("LoadState", "")


def has_unit(unit):
    return unit_state(unit)[2] not in ("", "not-found")


def log_event(title, detail="", severity="warning", step=""):
    e = {"id": f"net-{int(time.time())}", "at": int(time.time()), "kind": "net", "severity": severity,
         "title": title[:200], "advice": detail[:300], "step": step}
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(EVENTS, "a") as f:
            f.write(json.dumps(e) + "\n")
        lines = open(EVENTS).read().splitlines()
        if len(lines) > 400:
            with open(EVENTS, "w") as f:
                f.write("\n".join(lines[-300:]) + "\n")
    except OSError:
        pass
    print(f"netguard: {title} {('— ' + detail) if detail else ''}", flush=True)


def links():
    """{name: {"up": admin up, "carrier": bool, "v4": [cidr], "wifi": bool}} for physical cards."""
    rc, out = sh(["ip", "-j", "addr"], 10)
    try:
        data = json.loads(out) if rc == 0 else []
    except ValueError:
        data = []
    res = {}
    for d in data:
        n = d.get("ifname", "")
        if not n or VIRTUAL.match(n) or not os.path.exists(f"/sys/class/net/{n}/device"):
            continue
        flags = d.get("flags", [])
        res[n] = {"up": "UP" in flags, "carrier": "LOWER_UP" in flags,
                  "v4": [f"{a['local']}/{a['prefixlen']}" for a in d.get("addr_info", []) if a.get("family") == "inet"],
                  "wifi": os.path.isdir(f"/sys/class/net/{n}/wireless")}
    return res


def ehs_roles():
    """What EasyHotSpot made of each card: {"name": "wan"|"lan"|"port"}. A port or LAN never gets a DHCP client."""
    roles = {}
    for f in glob.glob(os.path.join(NETWORKD, "50-ehs-*.network")):
        try:
            cp = configparser.ConfigParser(strict=False)
            cp.read_string(open(f).read())
        except (OSError, configparser.Error):
            continue
        name = cp.get("Match", "Name", fallback="").strip()
        if not name:
            continue
        net = cp["Network"] if cp.has_section("Network") else {}
        if net.get("Bridge"):
            roles[name] = "port"
        elif net.get("DHCP"):
            roles[name] = "wan"
        elif net.get("Address"):
            roles[name] = "lan"
        else:
            roles.setdefault(name, "trunk")
    return roles


def default_route():
    rc, out = sh(["ip", "-4", "route", "show", "default"], 10)
    m = re.search(r"dev (\S+)", out)
    return m.group(1) if m else ""


def reach():
    """(internet, dns): a TCP handshake to any of several well-known addresses; a name that resolves."""
    net = False
    for host, port in PROBES:
        try:
            with socket.create_connection((host, port), timeout=3):
                net = True
                break
        except OSError:
            continue
    dns = False
    if net:
        for n in NAMES:
            try:
                socket.getaddrinfo(n, 443)
                dns = True
                break
            except OSError:
                continue
    return net, dns


def busy():
    """An update installs, or someone changed the network in the last 3 minutes: the ladder waits."""
    try:
        if json.load(open(UPD)).get("state") in ("running", "rebooting"):
            return "an update is installing"
    except (OSError, ValueError):
        pass
    newest = 0
    for f in glob.glob(os.path.join(NETWORKD, "*")) + ["/etc/dnsmasq.d/easyhotspot.conf"]:
        try:
            newest = max(newest, os.path.getmtime(f))
        except OSError:
            pass
    if time.time() - newest < 180:
        return "a network change was just applied"
    return ""


def agent_alive():
    try:
        b = json.load(open(BEAT))
        return not b.get("stopped") and time.time() - float(b.get("t", 0)) < 120
    except (OSError, ValueError, TypeError):
        return False


# ───────────────────────────────────────────────────────── 1. the stack
def ensure_unit(unit, why=""):
    active, ufs, load = unit_state(unit)
    if load in ("", "not-found"):
        return False
    did = []
    if ufs == "masked":
        sh(["systemctl", "unmask", unit])
        did.append("unmasked")
    if ufs in ("disabled", "masked"):
        sh(["systemctl", "enable", unit])
        did.append("enabled")
    if active != "active":
        sh(["systemctl", "reset-failed", unit])
        rc, out = sh(["systemctl", "start", unit], 60)
        did.append("started" if rc == 0 else f"would not start ({out.strip()[-120:]})")
    if did:
        log_event(f"{unit}: {', '.join(did)}", why, "warning" if "started" in did else "critical")
        return True
    return False


def nm_policy():
    try:
        p = open(NM_POLICY).read().strip()
        if p in ("keep", "off"):
            return p
    except OSError:
        pass
    return "keep" if has_unit("NetworkManager") else "off"


def ehs_ifaces():
    """Every card systemd-networkd has a file for (EasyHotSpot's own, the boot-time uplink file, a Net Guard
    rescue): NetworkManager must leave these alone, or the two fight over them."""
    names = set()
    for f in glob.glob(os.path.join(NETWORKD, "*.network")) + glob.glob(os.path.join(NETWORKD, "*.netdev")) + \
            glob.glob("/run/systemd/network/05-ehs-rescue-*.network"):
        try:
            cp = configparser.ConfigParser(strict=False)
            cp.read_string(open(f).read())
        except (OSError, configparser.Error):
            continue
        for sec, key in (("Match", "Name"), ("NetDev", "Name"), ("Network", "Bridge")):
            v = cp.get(sec, key, fallback="").strip()
            names |= {n for n in v.split() if n and "*" not in n}
    return sorted(names)


def nm_conf():
    """NetworkManager's share of the box. → True when the file changed."""
    unmanaged = ["interface-name:br*", "interface-name:ehs*", "interface-name:wg*", "interface-name:ifb*",
                 "interface-name:veth*", "interface-name:ppp*"] + [f"interface-name:{n}" for n in ehs_ifaces()]
    dns = "systemd-resolved" if unit_state("systemd-resolved")[0] == "active" else "default"
    body = ("# EasyHotSpot Net Guard: NetworkManager runs beside EasyHotSpot. The cards below are EasyHotSpot's\n"
            "# (systemd-networkd's) — NetworkManager leaves them alone. Rewritten by itself; `ehs netguard nm off`\n"
            "# keeps NetworkManager off instead.\n"
            f"[keyfile]\nunmanaged-devices={';'.join(dict.fromkeys(unmanaged))}\n\n"
            f"[main]\ndns={dns}\n" + ("rc-manager=unmanaged\n" if dns == "systemd-resolved" else "") +
            "\n[connectivity]\nenabled=false\n")
    try:
        if open(NM_CONF).read() == body:
            return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(NM_CONF), exist_ok=True)
    with open(NM_CONF, "w") as f:
        f.write(body)
    if unit_state("NetworkManager")[0] == "active":
        sh(["systemctl", "reload", "NetworkManager"], 30)
        for n in ehs_ifaces():                           # let go now, not at the next restart
            if os.path.isdir(f"/sys/class/net/{n}"):
                sh(["nmcli", "device", "set", n, "managed", "no"], 15)
    return True


def hand_uplink_to_nm(st):
    """The boot-time uplink file (10-ehs-bootstrap: the cable the box was installed over, kept up by
    systemd-networkd while NetworkManager was off) goes back to NetworkManager — a cable only (NetworkManager gives a
    cable DHCP by itself), and only if the internet still works 40 s later; otherwise the file comes back."""
    if st.get("bootstrap_done") or not os.path.exists(BOOTSTRAP) or os.path.exists(BOOTSTRAP + ".keep"):
        return
    st["bootstrap_done"] = True
    try:
        cp = configparser.ConfigParser(strict=False)
        cp.read_string(open(BOOTSTRAP).read())
        dev = cp.get("Match", "Name", fallback="").strip()
    except (OSError, configparser.Error):
        return
    if not dev or os.path.isdir(f"/sys/class/net/{dev}/wireless") or busy():
        return
    if any(dev == cp2 for cp2 in _ehs_wan_names()):
        return                                          # the Setup wizard made it a WAN: EasyHotSpot's own now
    saved = open(BOOTSTRAP).read()
    os.replace(BOOTSTRAP, BOOTSTRAP + ".nm")
    sh(["networkctl", "reload"], 20)
    nm_conf()
    sh(["nmcli", "device", "set", dev, "managed", "yes"], 15)
    sh(["nmcli", "device", "connect", dev], 45)
    for _ in range(8):
        time.sleep(5)
        if reach()[0]:
            log_event(f"{dev}: the uplink is NetworkManager's again", "systemd-networkd's boot-time file retired",
                      "info", step="handover")
            return
    with open(BOOTSTRAP, "w") as f:                     # it did not come back: as it was (and never tried again)
        f.write(saved)
    open(BOOTSTRAP + ".keep", "w").close()
    with contextlib.suppress(OSError):
        os.remove(BOOTSTRAP + ".nm")
    sh(["nmcli", "device", "set", dev, "managed", "no"], 15)
    sh(["networkctl", "reload"], 20)
    sh(["networkctl", "reconfigure", dev], 20)
    nm_conf()
    log_event(f"{dev}: NetworkManager did not bring the uplink back — systemd-networkd keeps it", severity="warning",
              step="handover")


def _ehs_wan_names():
    return [n for n, r in ehs_roles().items() if r == "wan"]


def ensure_stack(st):
    policy = nm_policy()
    nm_active = unit_state("NetworkManager")[0] == "active"
    if policy == "keep" and has_unit("NetworkManager"):
        if nm_conf():
            log_event("NetworkManager's share updated", f"it leaves alone: {', '.join(ehs_ifaces()) or 'nothing yet'}",
                      "info")
        # NetworkManager runs, whoever stopped it — after its share is written, so it never grabs a hotspot port.
        # One that keeps falling over is started at most 3 times in 5 minutes, and why it stops is logged.
        if not nm_active:
            now_t = time.time()
            starts = [t for t in st.get("nm_starts", []) if now_t - t < 300]
            if len(starts) < 3:
                starts.append(now_t)
                ensure_unit("NetworkManager", "NetworkManager runs beside EasyHotSpot (ehs netguard nm off to change)")
            elif not st.get("nm_flap_logged"):
                rc, why = sh(["journalctl", "-u", "NetworkManager", "-n", "6", "--no-pager", "-o", "cat"], 15)
                log_event("NetworkManager keeps stopping — waiting 5 minutes before starting it again",
                          why.strip()[-280:], "critical", step="nm")
                st["nm_flap_logged"] = True
            st["nm_starts"] = starts
        else:
            st.pop("nm_flap_logged", None)
        st["nm_rescue"] = False
        hand_uplink_to_nm(st)
    elif nm_active and not st.get("nm_rescue"):
        # `nm off`: NetworkManager running on its own fights systemd-networkd over every card
        sh(["systemctl", "stop", "NetworkManager"], 60)
        sh(["systemctl", "disable", "NetworkManager"])
        log_event("NetworkManager was running beside systemd-networkd: stopped",
                  "this box is set to `ehs netguard nm off` — `ehs netguard nm keep` lets it run")
    if not st.get("nm_rescue"):
        ensure_unit("systemd-networkd", "the box's network manager must run")
    elif not nm_active:
        sh(["systemctl", "start", "NetworkManager"], 60)          # the rescue itself fell over: up again
    if os.path.exists("/etc/systemd/resolved.conf.d/easyhotspot.conf") or has_unit("systemd-resolved"):
        ensure_unit("systemd-resolved", "the box's own DNS resolver")
    fix_resolv()


def fix_resolv():
    path = "/etc/resolv.conf"
    stub = "/run/systemd/resolve/stub-resolv.conf"
    target = os.path.realpath(path) if os.path.islink(path) else ""
    resolved = unit_state("systemd-resolved")[0] == "active"
    ok = False
    try:
        ok = any(l.strip().startswith("nameserver") for l in open(path))
    except OSError:
        ok = False
    if resolved and os.path.exists(stub):
        if not (os.path.islink(path) and target in (os.path.realpath(stub), "/run/systemd/resolve/resolv.conf")):
            _replace_resolv(lambda: os.symlink(stub, path))
            log_event("/etc/resolv.conf pointed elsewhere: now systemd-resolved", target or "a file")
        return
    if ok and not (target and "NetworkManager" in target and unit_state("NetworkManager")[0] != "active"):
        return
    servers = []
    rc, out = sh(["networkctl", "status", "--no-pager"], 10)
    for m in re.finditer(r"DNS:\s*([\d.\s]+)", out):
        servers += [s for s in m.group(1).split() if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", s)]
    servers = list(dict.fromkeys(servers + FALLBACK_DNS))[:3]

    def write():
        with open(path, "w") as f:
            f.write("# EasyHotSpot Net Guard (no resolver was running)\n" + "".join(f"nameserver {s}\n" for s in servers))
    _replace_resolv(write)
    log_event("/etc/resolv.conf had no working name server: written", ", ".join(servers))


def _replace_resolv(make):
    try:
        if os.path.islink("/etc/resolv.conf") or os.path.exists("/etc/resolv.conf"):
            os.remove("/etc/resolv.conf")
        make()
    except OSError as e:
        log_event("could not fix /etc/resolv.conf", str(e), "critical")


# ───────────────────────────────────────────────────────── 2. the ladder
def candidates(ls=None):
    """Cards that may carry the internet: the box's WANs, and cards EasyHotSpot has not given another role."""
    ls = ls or links()
    roles = ehs_roles()
    return [n for n in ls if roles.get(n) in (None, "wan")]


def nm_keeps():
    return nm_policy() == "keep" and unit_state("NetworkManager")[0] == "active"


def step_renew(st):
    if nm_keeps():                                       # NetworkManager's cards: it reconnects them
        mine = set(ehs_ifaces())
        for n in candidates():
            if n not in mine:
                sh(["nmcli", "device", "connect", n], 40)
    for n in candidates():
        sh(["networkctl", "reconfigure", n], 20)
    sh(["networkctl", "renew"] + candidates(), 20)
    return "asked systemd-networkd to configure the uplink again"


def step_restart(st):
    ls = links()
    up = []
    for n, l in ls.items():
        if not l["up"] and ehs_roles().get(n) != "port":
            sh(["ip", "link", "set", n, "up"])
            up.append(n)
    sh(["systemctl", "restart", "systemd-networkd"], 60)
    return "restarted systemd-networkd" + (f", brought up {', '.join(up)}" if up else "")


def step_rescue_dhcp(st):
    if nm_keeps():
        return "skipped: NetworkManager looks after the cards that are not EasyHotSpot's"
    ls = links()
    done = []
    os.makedirs("/run/systemd/network", exist_ok=True)
    for n in candidates(ls):
        l = ls[n]
        if l["wifi"] or not l["carrier"] or l["v4"]:
            continue
        with open(RESCUE.format(n), "w") as f:
            f.write(f"# EasyHotSpot Net Guard rescue (gone at the next restart)\n[Match]\nName={n}\n\n[Network]\n"
                    "DHCP=ipv4\nIPv6AcceptRA=no\n\n[DHCPv4]\nRouteMetric=900\nUseDNS=yes\n")
        done.append(n)
    if done:
        sh(["networkctl", "reload"], 20)
        for n in done:
            sh(["networkctl", "reconfigure", n], 20)
        st.setdefault("rescued", []).extend(x for x in done if x not in st.get("rescued", []))
        return f"rescue DHCP on {', '.join(done)}"
    return "no free card with a cable to try DHCP on"


def step_wifi(st):
    started = []
    for conf in glob.glob("/etc/wpa_supplicant/wpa_supplicant-*.conf"):
        n = os.path.basename(conf)[len("wpa_supplicant-"):-len(".conf")]
        if os.path.isdir(f"/sys/class/net/{n}") and ehs_roles().get(n) in (None, "wan"):
            sh(["rfkill", "unblock", "wifi"])
            if ensure_unit(f"wpa_supplicant@{n}.service", "Wi-Fi uplink"):
                started.append(n)
            sh(["networkctl", "reconfigure", n], 20)
    return f"Wi-Fi uplink started on {', '.join(started)}" if started else "no Wi-Fi uplink known"


def step_nm_rescue(st):
    if nm_policy() == "keep" and has_unit("NetworkManager"):
        sh(["systemctl", "restart", "NetworkManager"], 60)
        sh(["nmcli", "networking", "on"], 15)
        sh(["nmcli", "radio", "wifi", "on"], 15)
        done = []
        for n in candidates():
            if n not in ehs_ifaces():
                sh(["nmcli", "device", "connect", n], 40)
                done.append(n)
        return "NetworkManager restarted" + (f", reconnecting {', '.join(done)}" if done else "")
    if not has_unit("NetworkManager"):
        return "NetworkManager is not installed — nothing more to try here"
    ls = links()
    roles = ehs_roles()
    keep_away = [n for n in ls if roles.get(n) in ("port", "lan", "trunk")]
    os.makedirs(os.path.dirname(NM_RESCUE), exist_ok=True)
    unmanaged = ";".join(["interface-name:br*", "interface-name:ehs*", "interface-name:wg*", "interface-name:ifb*",
                          "interface-name:veth*"] + [f"interface-name:{n}" for n in keep_away])
    with open(NM_RESCUE, "w") as f:
        f.write(f"# EasyHotSpot Net Guard: NetworkManager as a rescue, uplink cards only\n[keyfile]\n"
                f"unmanaged-devices={unmanaged}\n[main]\ndns=default\n")
    for n in candidates(ls):                            # networkd lets go of the uplink while NetworkManager has it
        sh(["networkctl", "down", n], 15)
    sh(["systemctl", "stop", "systemd-networkd.socket", "systemd-networkd"], 30)
    sh(["systemctl", "unmask", "NetworkManager"])
    rc, out = sh(["systemctl", "start", "NetworkManager"], 60)
    if rc != 0:
        sh(["systemctl", "start", "systemd-networkd"], 30)
        return f"NetworkManager would not start: {out.strip()[-120:]}"
    st["nm_rescue"], st["nm_since"] = True, time.time()
    for n in candidates(ls):
        sh(["nmcli", "device", "set", n, "managed", "yes"], 15)
        sh(["nmcli", "device", "connect", n], 40)
    return "NetworkManager started as a rescue on the uplink cards (hotspot ports left alone)"


def handback(st):
    """In NetworkManager rescue: give systemd-networkd another chance, keep it if it works."""
    sh(["systemctl", "stop", "NetworkManager"], 60)
    sh(["systemctl", "start", "systemd-networkd"], 30)
    for n in candidates():
        sh(["networkctl", "up", n], 15)
        sh(["networkctl", "reconfigure", n], 15)
    for _ in range(9):
        time.sleep(5)
        if reach()[0]:
            st["nm_rescue"] = False
            try:
                os.remove(NM_RESCUE)
            except OSError:
                pass
            sh(["systemctl", "disable", "NetworkManager"])
            log_event("internet back on systemd-networkd: NetworkManager rescue ended", severity="info", step="handback")
            return True
    sh(["systemctl", "stop", "systemd-networkd.socket", "systemd-networkd"], 30)
    sh(["systemctl", "start", "NetworkManager"], 60)
    st["nm_since"] = time.time()
    return False


STEP_FN = {"renew": step_renew, "restart": step_restart, "rescue_dhcp": step_rescue_dhcp, "wifi": step_wifi,
           "nm_rescue": step_nm_rescue}


# ───────────────────────────────────────────────────────── 3. the box's services
def ensure_services(st):
    if agent_alive():
        return
    tries = st.setdefault("svc_tries", {})
    nowt = time.time()
    for u in CORE:
        active, ufs, load = unit_state(u)
        if load in ("", "not-found") or ufs not in ("enabled", "enabled-runtime", "static", "alias") or \
                active in ("active", "activating", "reloading"):
            continue
        t = [x for x in tries.get(u, []) if nowt - x < 900]
        if len(t) >= 3:
            continue                                    # three tries in 15 minutes: leave it to the owner / TapTap
        t.append(nowt)
        tries[u] = t
        sh(["systemctl", "reset-failed", u])
        rc, out = sh(["systemctl", "start", u], 90)
        log_event(f"{u} was {active or 'down'}: {'started' if rc == 0 else 'would not start'}",
                  "the root agent was silent, so Net Guard did it" + ("" if rc == 0 else f" — {out.strip()[-160:]}"),
                  "warning" if rc == 0 else "critical", step="service")


# ───────────────────────────────────────────────────────── the loop
def save(st):
    os.makedirs(RUN, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATE)


def cmd_run():
    st = {"started": time.time(), "online": None, "down_since": None, "done": [], "nm_rescue": False, "log": []}
    try:
        old = json.load(open(STATE))
        st["nm_rescue"], st["nm_since"] = old.get("nm_rescue", False), old.get("nm_since")
    except (OSError, ValueError):
        pass
    # the first minutes after boot: links come up slowly — let them
    first = time.time()
    while True:
        t = time.time()
        try:
            ensure_stack(st)
            net, dns = reach()
            st["online"], st["dns"], st["uplink"], st["at"] = net, dns, default_route(), t
            if net:
                if st["down_since"]:
                    took = int(t - st["down_since"])
                    log_event(f"internet back after {took} s", "what worked: " + (st["done"][-1] if st["done"]
                                                                                  else "it came back by itself"),
                              "info", step=(st["done"] or ["self"])[-1].split(":")[0])
                st["down_since"], st["done"], st["cycle_start"] = None, [], None
                if not dns:
                    fix_resolv()
                if st.get("nm_rescue") and t - (st.get("nm_since") or t) > HANDBACK:
                    handback(st)
            else:
                if not st["down_since"]:
                    st["down_since"] = t
                    if t - first > 60:
                        log_event("internet lost", f"uplink {st['uplink'] or 'none'}")
                if not st.get("cycle_start") or st["cycle_start"] < st["down_since"]:
                    st["cycle_start"], st["done"] = st["down_since"], []
                down, rel = t - st["down_since"], t - st["cycle_start"]
                why = busy()
                st["waiting"] = why
                if not why and t - first > 45:
                    for after, name in STEPS:
                        if rel >= after and not any(d.startswith(name + ":") for d in st["done"]):
                            if name == "nm_rescue" and st.get("nm_rescue"):
                                st["done"].append(f"{name}: already in NetworkManager rescue")
                                continue
                            what = STEP_FN[name](st)
                            st["done"].append(f"{name}: {what}")
                            st["last_step"] = t
                            log_event(f"no internet for {int(down)} s — {what}", step=name)
                            break
                    # every step tried and still nothing: the whole ladder again 15 minutes after its last step
                    if len(st["done"]) >= len(STEPS) and t - st.get("last_step", t) > 900:
                        st["cycle_start"], st["done"] = t, []
            ensure_services(st)
        except Exception as e:                          # noqa: BLE001 — the guard never dies of its own bug
            print(f"netguard: {e.__class__.__name__}: {e}", flush=True)
        st["log"] = [l for l in st.get("log", [])][-20:]
        save(st)
        time.sleep(max(1, TICK - (time.time() - t)))


def cmd_status():
    try:
        st = json.load(open(STATE))
    except (OSError, ValueError):
        print("Net Guard has not run yet (systemctl status ehs-netguard).")
        return 1
    print(f"\n  Internet  {'yes' if st.get('online') else 'NO'}   DNS {'yes' if st.get('dns') else 'no'}   "
          f"uplink {st.get('uplink') or '—'}" + ("   (NetworkManager rescue)" if st.get("nm_rescue") else ""))
    if st.get("down_since"):
        print(f"  Down for  {int(time.time() - st['down_since'])} s" + (f" — waiting: {st['waiting']}"
                                                                         if st.get("waiting") else ""))
    for d in st.get("done", []):
        print(f"   · {d}")
    try:
        lines = open(EVENTS).read().splitlines()[-8:]
        if lines:
            print("\n  Last events")
        for l in lines:
            e = json.loads(l)
            print(f"   {time.strftime('%d %b %H:%M', time.localtime(e['at']))}  {e['title']}")
    except (OSError, ValueError):
        pass
    print()
    return 0


# ───────────────────────────────────────────────────────── NetworkManager → systemd-networkd
def _nm_keyfiles():
    out = []
    for f in sorted(glob.glob("/etc/NetworkManager/system-connections/*")):
        cp = configparser.ConfigParser(strict=False, interpolation=None)
        try:
            cp.read_string(open(f, errors="replace").read())
        except (OSError, configparser.Error):
            continue
        out.append(cp)
    return out


def cmd_migrate_nm():
    """The connection NetworkManager is using for the internet, copied for systemd-networkd (10-ehs-bootstrap — the
    box's first Apply retires that file, as it always did) and, for Wi-Fi, wpa_supplicant. Run while NM still runs."""
    up = default_route()
    active = {}
    rc, out = sh(["nmcli", "-t", "-f", "NAME,DEVICE,TYPE", "connection", "show", "--active"], 15)
    for line in out.splitlines():
        bits = line.split(":")
        if len(bits) >= 3 and bits[1]:
            active[bits[0]] = (bits[1], bits[2])
    moved = []
    for cp in _nm_keyfiles():
        if not cp.has_section("connection"):
            continue
        name = cp.get("connection", "id", fallback="")
        ctype = cp.get("connection", "type", fallback="")
        dev = active.get(name, ("", ""))[0] or cp.get("connection", "interface-name", fallback="")
        if ctype in ("wifi", "802-11-wireless") and not dev:
            dev = next((n for n in links() if links()[n]["wifi"]), "")
        if not dev or (up and dev != up and name not in active):
            continue                                    # only the uplink (or what NM has up right now)
        if ctype not in ("ethernet", "802-3-ethernet", "wifi", "802-11-wireless"):
            continue
        net = f"# EasyHotSpot: copied from NetworkManager's \"{name}\" ({time.strftime('%Y-%m-%d')})\n" \
              f"[Match]\nName={dev}\n\n[Network]\n"
        method = cp.get("ipv4", "method", fallback="auto")
        if method == "manual":
            addrs, gw = [], cp.get("ipv4", "gateway", fallback="")
            for k, v in cp.items("ipv4"):
                if re.fullmatch(r"address\d+|addresses\d*", k):
                    a = v.split(",")
                    addrs.append(a[0].strip())
                    if len(a) > 1 and not gw:
                        gw = a[1].strip()
            net += "".join(f"Address={a}\n" for a in addrs if a) + (f"Gateway={gw}\n" if gw else "")
            for d in re.split(r"[;,\s]+", cp.get("ipv4", "dns", fallback="")):
                if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", d):
                    net += f"DNS={d}\n"
        else:
            net += "DHCP=ipv4\n"
        net += "IPv6AcceptRA=no\n"
        if ctype in ("wifi", "802-11-wireless"):
            ssid = cp.get("wifi", "ssid", fallback="") or cp.get("802-11-wireless", "ssid", fallback="")
            sec = "wifi-security" if cp.has_section("wifi-security") else "802-11-wireless-security"
            mgmt = cp.get(sec, "key-mgmt", fallback="none") if cp.has_section(sec) else "none"
            psk = cp.get(sec, "psk", fallback="") if cp.has_section(sec) else ""
            if not ssid or mgmt not in ("none", "wpa-psk", "sae"):
                print(f"  skipped Wi-Fi \"{name}\": {mgmt} is not something the box can copy (enterprise Wi-Fi?)")
                continue
            os.makedirs("/etc/wpa_supplicant", exist_ok=True)
            conf = f"/etc/wpa_supplicant/wpa_supplicant-{dev}.conf"
            import hashlib
            # the name as hex, the key as its 256-bit hash (what wpa_passphrase writes): any character works, and
            # the Wi-Fi password itself is not kept in a file
            body = "ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev\nupdate_config=0\n\nnetwork={\n" \
                   f"    ssid={ssid.encode().hex()}\n"
            if mgmt == "none":
                body += "    key_mgmt=NONE\n"
            elif mgmt == "sae":
                body += f"    key_mgmt=SAE\n    sae_password=\"{psk.replace(chr(34), '')}\"\n    ieee80211w=2\n"
            elif re.fullmatch(r"[0-9a-fA-F]{64}", psk):
                body += f"    key_mgmt=WPA-PSK\n    psk={psk.lower()}\n"
            else:
                raw = hashlib.pbkdf2_hmac("sha1", psk.encode(), ssid.encode(), 4096, 32).hex()
                body += f"    key_mgmt=WPA-PSK\n    psk={raw}\n"
            body += "}\n"
            with open(conf, "w") as f:
                f.write(body)
            os.chmod(conf, 0o600)
            sh(["systemctl", "enable", f"wpa_supplicant@{dev}.service"])
        with open(BOOTSTRAP, "w") as f:
            f.write(net)
        moved.append(f"{name} → {dev} ({'Wi-Fi ' if 'wi' in ctype else ''}{'fixed address' if method == 'manual' else 'DHCP'})")
        break                                           # one uplink is all the box needs to come up
    for m in moved:
        print(f"  copied {m}")
    if not moved:
        print("  nothing to copy (no NetworkManager connection carries the internet)")
    return 0


def cmd_nm(arg=""):
    if arg in ("keep", "off"):
        os.makedirs(os.path.dirname(NM_POLICY), exist_ok=True)
        with open(NM_POLICY, "w") as f:
            f.write(arg + "\n")
        if arg == "keep":
            nm_conf()
            sh(["systemctl", "unmask", "NetworkManager"])
            sh(["systemctl", "enable", "--now", "NetworkManager"], 60)
            print("NetworkManager runs beside EasyHotSpot and is started again whenever it stops.\n"
                  f"It leaves alone: {', '.join(ehs_ifaces()) or '(no EasyHotSpot cards yet)'}")
        else:
            print("NetworkManager is kept off; Net Guard starts it only as the last rescue for the uplink.\n"
                  "Make sure the uplink has a systemd-networkd file first: ehs-netguard.py migrate-nm")
    else:
        print(f"NetworkManager: {nm_policy()} · {unit_state('NetworkManager')[0] or 'not installed'}\n"
              f"EasyHotSpot's cards (NetworkManager leaves them alone): {', '.join(ehs_ifaces()) or '—'}")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    read_only = cmd == "status" or (cmd == "nm" and len(sys.argv) < 3)
    if not read_only and os.geteuid() != 0:
        sys.exit("ehs-netguard must run as root")
    if cmd == "nm":
        return cmd_nm(sys.argv[2] if len(sys.argv) > 2 else "")
    if cmd == "nm-conf":
        print("changed" if nm_conf() else "unchanged")
        return 0
    return {"run": cmd_run, "status": cmd_status, "migrate-nm": cmd_migrate_nm}.get(cmd, cmd_status)() or 0


if __name__ == "__main__":
    sys.exit(main())
