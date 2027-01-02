"""
`ehs` — manage EasyHotSpot from the terminal / SSH.

  ehs status                       box overview
  ehs apply [--no-safe] | confirm | rollback
  ehs setup                        interactive quick setup
  ehs gate [open|close]            a new box: the key for its first page (only the installer opens it)
  ehs menu                         console menu (runs on the box's screen)
  ehs top                          live sessions, like `top`
  ehs wan list|add|del|weight      ehs net list|add|del
  ehs plan list|add                ehs voucher gen|list|show|disable|enable
  ehs session list|kick            ehs fw list|block|unblock|forward
  ehs device list|scan|ping        ehs topology
  ehs backup create|list|restore   ehs diag ping|traceroute|dns TARGET [--iface X]
  ehs report [--day YYYY-MM-DD]    ehs passwd USER
  ehs security status|events|incidents|block IP|unblock IP|posture|fix KEY|rules|ids off|ids|ips|tail
  ehs security malware status|install|update|scan|rescan|hunt|held|release ID|frozen|unfreeze ID|rollback ID|test
  ehs sos status|alert "TITLE"|warn "TITLE"|drill|safe?|clear|close ID|phones|voice|purge|app [fetch|remove]
  ehs ai ask "question" | way [docs] outside|box|only | missions | run NAME | approvals | approve ID | reject ID | test
  ehs console status|pin|recovery-key|lock|lockdown|unlockdown   the box's own screen (Console Guard)
  ehs ip show|fixed [PORT] [ADDR/PREFIX]|dhcp|free|check   the box's own address (fixed is recommended)
  ehs serve status|scan|dhcp on|off|dns on|off   the box as main DHCP server / DNS forwarder
  ehs shell                        an `ehs>` prompt with tab completion (also in the web app: System › Terminal)
  ehs router list | router NAME active|hosts|users|leases|queues|log | kick WHO | disable|enable USER
  ehs tplink scan | list | show WHO | refresh | reboot WHO | wifi WHO 5g off | clients WHO | reach WHO | firmware | unlock WHO
  ehs q "session list where data > 2GB sort data desc top 10"   questions, sums, actions, if/then, rules
                                   (`ehs help filters`; in the terminal no `q` is needed)
  ehs heal [status|services|now|in MIN|postpone MIN|cancel|resume|approve|mode auto|ask|services|off|gap HOURS]
                                   self-healing: stopped services back, the box restarted only when it must
"""
import argparse
import getpass
import json
import sys
import time

from django.core.management.base import BaseCommand, CommandError

G, R, Y, B, D, X = "\033[32m", "\033[31m", "\033[33m", "\033[34m", "\033[2m", "\033[0m"
if not sys.stdout.isatty():
    G = R = Y = B = D = X = ""


def table(rows, headers):
    from apps.core.ehs_query import capturing
    caught = capturing()
    if caught is not None:            # a question is being asked of this list (where, sort, count…): hand it over
        caught.append(([[("" if c is None else str(c)) for c in r] for r in rows], list(headers)))
        return ""
    rows = [[("" if c is None else str(c)) for c in r] for r in rows]
    w = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    line = "  ".join(h.upper().ljust(w[i]) for i, h in enumerate(headers))
    print(D + line + X)
    for r in rows:
        print("  ".join(c.ljust(w[i]) for i, c in enumerate(r)))
    if not rows:
        print(D + "(none)" + X)
    return ""        # so `print(table(...))` does not print "None"


def argparse_hidden():
    import argparse
    return argparse.SUPPRESS



def router_q(value, names=True):
    """A router by its name, or by its address when what was typed is one. On PostgreSQL the address column only
    takes addresses: comparing it with a name ("Shop") is an error, not a miss."""
    import ipaddress

    from django.db.models import Q
    value = (value or "").strip()
    q = Q(name__iexact=value) if names else Q(pk__in=[])
    try:
        ipaddress.ip_address(value)
        q |= Q(host=value)
    except ValueError:
        pass
    return q

class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, p):
        sub = p.add_subparsers(dest="cmd")
        sub.add_parser("status")
        a = sub.add_parser("apply"); a.add_argument("--no-safe", action="store_true")
        sub.add_parser("confirm"); sub.add_parser("rollback"); sub.add_parser("setup"); sub.add_parser("menu")
        t = sub.add_parser("top"); t.add_argument("--interval", type=int, default=3)

        w = sub.add_parser("wan"); ws = w.add_subparsers(dest="sub")
        ws.add_parser("list")
        wa = ws.add_parser("add"); wa.add_argument("name"); wa.add_argument("iface")
        wa.add_argument("--proto", default="dhcp", choices=["dhcp", "static", "pppoe", "lte"])
        wa.add_argument("--address", default=""); wa.add_argument("--gateway", default="")
        wa.add_argument("--mode", default="balance", choices=["balance", "failover"])
        wa.add_argument("--weight", type=int, default=1); wa.add_argument("--priority", type=int, default=1)
        wa.add_argument("--down", type=int, default=0, help="kbps"); wa.add_argument("--up", type=int, default=0, help="kbps")
        wa.add_argument("--pppoe-user", default=""); wa.add_argument("--pppoe-password", default=""); wa.add_argument("--pppoe-parent", default="")
        wd = ws.add_parser("del"); wd.add_argument("name")
        ww = ws.add_parser("weight"); ww.add_argument("name"); ww.add_argument("weight", type=int)

        n = sub.add_parser("net"); ns = n.add_subparsers(dest="sub")
        ns.add_parser("list")
        na = ns.add_parser("add"); na.add_argument("name"); na.add_argument("iface"); na.add_argument("cidr")
        na.add_argument("--zone", default="lan", choices=["lan", "hotspot", "guest", "mgmt"]); na.add_argument("--no-dhcp", action="store_true")
        nd = ns.add_parser("del"); nd.add_argument("name")
        ns.add_parser("check", help="is this box online? routes, DNS, test downloads")
        # network doctor & tools (apps/network/cli_tools.py) — the same as Network › Doctor & tools
        x = ns.add_parser("speed", help="speed test of each line: down, up, delay when busy (grade)")
        x.add_argument("lines", nargs="*"); x.add_argument("--no-up", action="store_true"); x.add_argument("--seconds", type=int, default=8)
        x = ns.add_parser("watch", help="each second, each line's modem and the internet: who drops?")
        x.add_argument("--seconds", type=int, default=120); x.add_argument("lines", nargs="*")
        x = ns.add_parser("path", help="every hop to an address with its loss and delay"); x.add_argument("target", nargs="?", default="1.1.1.1")
        x.add_argument("--iface"); x.add_argument("--count", type=int, default=10)
        ns.add_parser("dns", help="which DNS server answers fastest from here")
        x = ns.add_parser("mtu", help="the biggest whole packet on each line"); x.add_argument("target", nargs="?", default="1.1.1.1")
        x = ns.add_parser("port", help="can a TCP port be reached through each line"); x.add_argument("host"); x.add_argument("port", type=int)
        x = ns.add_parser("top", help="who uses the internet now"); x.add_argument("--seconds", type=int, default=3)
        ns.add_parser("share", help="which line each device uses (the connection table)")
        ns.add_parser("facts", help="the box: ports, damaged packets, processor per core, queues")
        x = ns.add_parser("capture", help="a packet capture for Wireshark"); x.add_argument("iface", nargs="?", default="any")
        x.add_argument("--filter", default=""); x.add_argument("--seconds", type=int, default=10)
        x = ns.add_parser("router", help="a MikroTik: its processor, the cable to it, its real speed | who uses it")
        x.add_argument("router"); x.add_argument("what", nargs="?", default="speed", choices=["speed", "top"])
        x = sub.add_parser("doctor", help="why is the internet slow? every link measured, the narrowest named, fixes")
        x.add_argument("--quick", action="store_true", help="no uploads, smaller downloads, no DNS test")
        x.add_argument("--router", action="append", help="only these routers (name or id; repeat)")
        x.add_argument("--fix", help="apply a fix from the last report (its key, shown after 'fix:')")
        x.add_argument("--last", action="store_true", help="show the last report again")
        x = sub.add_parser("speedtest", help="speed test of each line (same as `ehs net speed`)")
        x.add_argument("lines", nargs="*"); x.add_argument("--no-up", action="store_true"); x.add_argument("--seconds", type=int, default=8)

        pl = sub.add_parser("plan"); ps = pl.add_subparsers(dest="sub")
        ps.add_parser("list")
        pa = ps.add_parser("add"); pa.add_argument("name"); pa.add_argument("price", type=float); pa.add_argument("minutes", type=int)
        pa.add_argument("--type", default="validity", choices=["uptime", "validity", "data"]); pa.add_argument("--days", type=int, default=30)
        pa.add_argument("--down", type=int, default=2048); pa.add_argument("--up", type=int, default=1024)
        pa.add_argument("--devices", type=int, default=1); pa.add_argument("--data-mb", type=int, default=0)

        v = sub.add_parser("voucher"); vs = v.add_subparsers(dest="sub")
        vg = vs.add_parser("gen"); vg.add_argument("plan", help="plan name"); vg.add_argument("qty", type=int)
        vg.add_argument("--pdf", help="write printable PDF to this path"); vg.add_argument("--name", default="")
        vl = vs.add_parser("list"); vl.add_argument("--status"); vl.add_argument("--limit", type=int, default=30)
        for nm in ("show", "disable", "enable"):
            x = vs.add_parser(nm); x.add_argument("code")
        vp = vs.add_parser("plan", help="move one voucher to another plan"); vp.add_argument("code"); vp.add_argument("plan")
        ba = sub.add_parser("batch", help="voucher batches: list | plan BATCH PLAN | plans [BATCH] | undo CHANGE")
        bas = ba.add_subparsers(dest="sub")
        bas.add_parser("list")
        bp = bas.add_parser("plan", help="move a batch to another plan"); bp.add_argument("batch"); bp.add_argument("plan")
        bh = bas.add_parser("plans", help="the plan changes (and which can be undone)"); bh.add_argument("batch", nargs="?")
        bu = bas.add_parser("undo", help="undo a plan change"); bu.add_argument("change", help="its id (the first letters)")
        for x, default in ((vp, "keep"), (bp, "stay")):
            x.add_argument("--in-use", dest="in_use", default=default, choices=["stay", "keep", "fresh"],
                           help="codes in use: stay on their plan, keep their time left, or the new plan from first login")
            x.add_argument("--keep-price", action="store_true", help="codes not sold yet keep their price")
            x.add_argument("--dry-run", action="store_true", help="only say what would change")

        bi = sub.add_parser("binding", help="IP bindings with an end, on this box and each MikroTik: list [PLACE] | "
                            "add PLACE MAC|IP [--for 2h | --until WHEN] | adopt PLACE MAC|IP --for … | end|extend|pause|resume CODE")
        bi.add_argument("sub", nargs="?", default="list", choices=["list", "add", "adopt", "end", "extend", "pause", "resume",
                                                                   "forget", "places", "check"])
        bi.add_argument("words", nargs="*", help="PLACE (box, or a router's name) and the device; or CODE [LENGTH]")
        bi.add_argument("--for", dest="dur", help="how long: 30m, 2h, 1d, 2w")
        bi.add_argument("--until", help='when it ends: "2026-12-25 18:00"')
        bi.add_argument("--from", dest="start", help="when it starts (default now)")
        bi.add_argument("--hours", help="only these hours each day: 08:00-17:00 (22:00-06:00 runs overnight)")
        bi.add_argument("--days", help="only these days: mon-fri, sat,sun …")
        bi.add_argument("--type", default="free", choices=["free", "block", "regular"])
        bi.add_argument("--ip", help="its address (with a MAC); for --type regular the address it keeps")
        bi.add_argument("--to", help="give it this address instead (to-address, regular)")
        bi.add_argument("--name", default="")
        bi.add_argument("--then", default="remove", choices=["remove", "off"], help="at the end: remove it, or switch it off")
        s = sub.add_parser("session"); ss = s.add_subparsers(dest="sub")
        ss.add_parser("list"); sk = ss.add_parser("kick"); sk.add_argument("ip")

        f = sub.add_parser("fw"); fs = f.add_subparsers(dest="sub")
        fs.add_parser("list")
        fb = fs.add_parser("block"); fb.add_argument("address"); fb.add_argument("--comment", default="blocked via CLI")
        fu = fs.add_parser("unblock"); fu.add_argument("address")
        ff = fs.add_parser("forward"); ff.add_argument("ext_port"); ff.add_argument("to_ip"); ff.add_argument("to_port", type=int, nargs="?")
        ff.add_argument("--proto", default="tcp", choices=["tcp", "udp", "both"])

        d = sub.add_parser("device"); ds = d.add_subparsers(dest="sub")
        ds.add_parser("list"); dsc = ds.add_parser("scan"); dsc.add_argument("cidr", nargs="?")
        dp = ds.add_parser("ping"); dp.add_argument("name")
        sub.add_parser("topology")

        bk = sub.add_parser("backup"); bs = bk.add_subparsers(dest="sub")
        bs.add_parser("create"); bs.add_parser("list"); br = bs.add_parser("restore"); br.add_argument("file")

        dg = sub.add_parser("diag"); dg.add_argument("kind", choices=["ping", "traceroute", "dns", "mtr", "arping"])
        dg.add_argument("target"); dg.add_argument("--iface")
        rp = sub.add_parser("report"); rp.add_argument("--day")
        gt = sub.add_parser("gate", help="a new box: the key for its first page"); gt.add_argument("sub", nargs="?", default="show", choices=["show", "open", "close"])
        gt.add_argument("--yes", action="store_true", help="open it although the box is in use")
        pw = sub.add_parser("passwd"); pw.add_argument("user", nargs="?", default="admin")
        se = sub.add_parser("security", help="EasyHotSpot Shield: IDS/IPS, events, blocks, posture, malware [status|"
                                             "install|update|scan|rescan|hunt|held|release ID|delete ID|frozen|"
                                             "unfreeze ID|rollback ID|freeze USER|findings|accept ID|test]")
        se.add_argument("sub", nargs="?", default="status")
        se.add_argument("arg", nargs="?")
        se.add_argument("more", nargs="*")
        se.add_argument("--hours", type=int, default=24)
        se.add_argument("--minutes", type=int, default=60)
        se.add_argument("--reason", default="blocked from the terminal")
        ai = sub.add_parser("ai", help="AI assistant: ask | missions | approvals | local [status|install|on|off|models|"
                                       "pull NAME|use NAME|embed NAME|rm NAME|private on|off] | index | box QUESTION | "
                                       "summarize FILE-ID")
        ai.add_argument("sub", nargs="?", default="ask")
        ai.add_argument("arg", nargs="*")
        so = sub.add_parser("sos", help="Community emergency: status | alert \"TITLE\" [TEXT] | warn \"TITLE\" [TEXT] | "
                                        "drill | safe? | clear | close ID | phones | voice | purge | "
                                        "app [status|fetch [force]|remove]")
        so.add_argument("sub", nargs="?", default="status")
        so.add_argument("arg", nargs="*")
        gi = sub.add_parser("git", help="Code: repos | ssh [status|on|off] | keys [USER] | key add USER \"ssh-ed25519 …\" | "
                                        "key rm FINGERPRINT | connect [REPO]")
        gi.add_argument("sub", nargs="?", default="repos")
        gi.add_argument("arg", nargs="*")
        gs = sub.add_parser("git-serve", help=argparse_hidden())          # what a Git SSH key runs (agent/gitssh.py)
        gs.add_argument("keyid")
        va = sub.add_parser("vault", help="Backups: status | run JOB [--full] | snapshots | check | drill | recover")
        va.add_argument("sub", nargs="?", default="status")
        va.add_argument("arg", nargs="*")
        va.add_argument("--full", action="store_true")
        cc = sub.add_parser("cctv", help="CCTV: status | cameras | events [WORDS] | arm MODE [--minutes N] | verify CAMERA")
        cc.add_argument("sub", nargs="?", default="status")
        cc.add_argument("arg", nargs="*")
        cc.add_argument("--minutes", type=int, default=0)
        cc.add_argument("--hours", type=int, default=24)
        io = sub.add_parser("iot", help="Sense: status | devices | incidents | gateways | attendance | open DEVICE | "
                                        "on DEVICE | off DEVICE | arm MODE | sync | scan [RANGE] | pair [NAME]")
        io.add_argument("sub", nargs="?", default="status")
        io.add_argument("arg", nargs="*")
        mk = sub.add_parser("mikrotik", help="MikroTik: terminal ROUTER (its own console) | versions [ROUTER] | snapshot ROUTER | "
                                              "diff ROUTER [SHA] | rollback ROUTER SHA [--mode apply|exact|load] | "
                                              "push ROUTER SHA TARGET… [--sections '/ip firewall filter,…']")
        mk.add_argument("sub", nargs="?", default="versions")
        mk.add_argument("arg", nargs="*")
        mk.add_argument("--mode", default="apply", choices=["apply", "exact", "load"])
        mk.add_argument("--sections", default="")
        mk.add_argument("--yes", action="store_true", help="do not ask before a router restarts")
        up = sub.add_parser("update", help="Automatic updates from the official EasyHotSpot source")
        up.add_argument("sub", nargs="?", default="status",
                        help="status | check | now | download | install | refresh | rollback | radius [SECS] | "
                             "history | log | mode MODE")
        up.add_argument("arg", nargs="?")
        up.add_argument("--reboot", action="store_true", help="reboot the box instead of restarting services")
        up.add_argument("--wait", action="store_true", help="follow the progress until it finishes")
        up.add_argument("--yes", action="store_true", help="`now`: install without asking")
        hl = sub.add_parser("heal", help="Self-healing: status | services | now | in MIN | postpone MIN | cancel | "
                                         "resume | approve | mode auto|ask|services|off | gap HOURS | routers | "
                                         "router NAME now|in MIN|postpone MIN|cancel|approve | "
                                         "sequence box-first|router-first NAME|all")
        hl.add_argument("sub", nargs="?", default="status")
        hl.add_argument("arg", nargs="?")
        hl.add_argument("more", nargs="*", help="router: what to do (and minutes); sequence: which router")
        hl.add_argument("--yes", action="store_true", help="`now`: restart without asking")
        er = sub.add_parser("errors", help="Recent unexpected errors: ehs errors [REF] | clear REF|older|all")
        er.add_argument("ref", nargs="?")
        er.add_argument("what", nargs="?")
        mo = sub.add_parser("module", help="Turn features on or off: ehs module list | on KEY[,KEY…] | on all | off KEY")
        mo.add_argument("sub", nargs="?", default="list")
        mo.add_argument("key", nargs="?")
        pr = sub.add_parser("print", help="Print server: status | printers | jobs | release JOB | cancel JOB | users")
        pr.add_argument("sub", nargs="?", default="status")
        pr.add_argument("arg", nargs="?")
        lb = sub.add_parser("lab", help="EasyHotSpot Lab: simulate a crowd (and attackers) on this hotspot")
        lb.add_argument("sub", nargs="?", default="status",
                        help="status | scenarios | run SCENARIO | stop | watch | cleanup | token | enable | disable")
        lb.add_argument("arg", nargs="?")
        lb.add_argument("--devices", type=int)
        lb.add_argument("--duration")
        ro = sub.add_parser("ros", help="RouterOS terminal (MikroTik commands on EasyHotSpot data)")
        ro.add_argument("script", nargs="?", help="commands to run; omit for an interactive terminal")
        cg = sub.add_parser("console", help="The box's own screen: PIN, recovery key, lock, hardware lockdown")
        cs = cg.add_subparsers(dest="sub")
        cs.add_parser("status"); cs.add_parser("pin"); cs.add_parser("recovery-key"); cs.add_parser("lock")
        cs.add_parser("lockdown"); cs.add_parser("unlockdown")
        tt = sub.add_parser("taptap"); ts = tt.add_subparsers(dest="sub")
        ts.add_parser("status"); ts.add_parser("poll"); ts.add_parser("disconnect"); ts.add_parser("tunnel")
        ts.add_parser("check", help="why the box is (not) showing on TapTap: Link, fleet check-in, both tried now")
        rd = sub.add_parser("radius", help="the RADIUS server: show [--live] [--secrets] [--router R] | check | watch [SECS]")
        rd.add_argument("sub", nargs="?", default="show", choices=["show", "check", "watch"])
        rd.add_argument("secs", nargs="?", type=int, default=60)
        rd.add_argument("--live", action="store_true"); rd.add_argument("--secrets", action="store_true")
        rd.add_argument("--router", default="")
        rdoc = sub.add_parser("router-doctor", help="test a MikroTik for what stops customers and fix it: "
                              "[ROUTER] [--symptom captive|address|internet|login|wifi|blocked] [--look|--all]")
        rdoc.add_argument("router", nargs="?", default="")
        rdoc.add_argument("--symptom", action="append", choices=["captive", "address", "internet", "login", "wifi", "blocked", "dropped"])
        rdoc.add_argument("--look", action="store_true", help="only look, change nothing")
        rdoc.add_argument("--all", action="store_true", help="also the fixes that change how the router works")
        rdoc.add_argument("--guide", action="store_true", help="the troubleshooting guide, with router commands")
        rf = sub.add_parser("router-footprint", help="everything the box put on a MikroTik, explained: ROUTER "
                            "[--symptom S] [--try KEY [--minutes N]] [--off KEY] [--on KEY] [--remove KEY]")
        rf.add_argument("router", nargs="?", default="")
        rf.add_argument("--symptom", default="", help="captive|disconnect|slow|blocked|login|address|manage|taptap")
        rf.add_argument("--try", dest="trial", default="", metavar="KEY", help="switch off for --minutes, then on again")
        rf.add_argument("--minutes", type=int, default=10)
        rf.add_argument("--off", default="", metavar="KEY"); rf.add_argument("--on", default="", metavar="KEY")
        rf.add_argument("--remove", default="", metavar="KEY")
        rf.add_argument("--brief", action="store_true", help="titles only")
        ru = sub.add_parser("router-unblock", help="what the box blocks on a MikroTik, and take it away: "
                            "ROUTER [IP|MAC|all|customers] [--list]")
        ru.add_argument("router", nargs="?", default="")
        ru.add_argument("address", nargs="?", default="")
        ru.add_argument("--list", action="store_true", help="only show what is blocked")
        rs = sub.add_parser("router-starter", help="the whole configuration for a new MikroTik: [key=value …] "
                            "[--out FILE] [--keys]  (e.g. wan1Port=ether2 hsPorts=ether3,ether4)")
        rs.add_argument("values", nargs="*", default=[])
        rs.add_argument("--out", default="")
        rs.add_argument("--keys", action="store_true", help="the settings you can change, with their defaults")
        rk = sub.add_parser("router-keeper", help="dropped customers logged back in by themselves: ROUTER [on|off]")
        rk.add_argument("router", nargs="?", default="")
        rk.add_argument("what", nargs="?", default="", choices=["", "on", "off", "status"])
        dw = sub.add_parser("dhcp-watch", help="other DHCP servers on the routers' customer networks: [ROUTER] (all if empty)")
        dw.add_argument("router", nargs="?", default="")
        dw.add_argument("--no-fix", action="store_true", help="only look, block nothing")
        dw.add_argument("--trust", default="", metavar="MAC", help="this device is not a DHCP server: never block it")
        dw.add_argument("--untrust", default="", metavar="MAC", help="watch this device again")
        dw.add_argument("--auto", default="", choices=["", "on", "off"],
                        help="on: block another DHCP server the router hears at once; off: only tell (the default)")
        dw.add_argument("--devices", action="store_true", help="list the devices each other server gave addresses to")
        gwp = sub.add_parser("gateway", help="MikroTik gateway mode: on | off ROUTER (the box decides everything)")
        gwp.add_argument("sub", choices=["on", "off"]); gwp.add_argument("router", nargs="?", default="")
        bd = sub.add_parser("hotspot-dhcp", help="who hands out a MikroTik hotspot's addresses: show | box | router")
        bd.add_argument("sub", nargs="?", default="show", choices=["show", "box", "router"])
        bd.add_argument("router", nargs="?", default="", help="router name or address (the only one if empty)")
        bd.add_argument("--from", dest="start", default=""); bd.add_argument("--to", dest="end", default="")
        bd.add_argument("--lease", default="")
        bd.add_argument("--dns", default="", choices=["", "box", "router"], help="who answers DNS after login (box)")
        tc = ts.add_parser("connect"); tc.add_argument("script", help="TapTap Link script file, or the ttl_ token")
        tc.add_argument("--url", default=None); tc.add_argument("--no-tunnel", action="store_true"); tc.add_argument("--insecure", action="store_true")
        tu = ts.add_parser("api-user"); tu.add_argument("name"); tu.add_argument("--group", default="full"); tu.add_argument("--from", dest="src", default="")
        tl = ts.add_parser("login", help="Connect with your TapTap email + password + emailed code")
        tl.add_argument("--email", default=""); tl.add_argument("--name", default=""); tl.add_argument("--url", default=None)
        tl.add_argument("--no-tunnel", action="store_true"); tl.add_argument("--insecure", action="store_true")
        ts.add_parser("id", help="Show this appliance's ID")
        ip = sub.add_parser("ip", help="The box's own address: show | fixed [PORT] [ADDR/PREFIX] | dhcp | free | check")
        ips = ip.add_subparsers(dest="sub")
        ips.add_parser("show").add_argument("port", nargs="?")
        ipf = ips.add_parser("fixed", help="give the box a fixed address (recommended)")
        ipf.add_argument("port", nargs="?"); ipf.add_argument("address", nargs="?")
        ipf.add_argument("--gateway"); ipf.add_argument("--dns"); ipf.add_argument("--yes", action="store_true")
        ipf.add_argument("--no-apply", action="store_true")
        ipd = ips.add_parser("dhcp", help="get the address from DHCP again")
        ipd.add_argument("port", nargs="?"); ipd.add_argument("--yes", action="store_true")
        ipd.add_argument("--no-apply", action="store_true")
        ips.add_parser("free", help="free addresses to fix the box on").add_argument("port", nargs="?")
        ipc = ips.add_parser("check", help="is this address free?"); ipc.add_argument("port"); ipc.add_argument("ip")
        sv = sub.add_parser("serve", help="The box as DHCP server / DNS forwarder: status | scan | dhcp on|off | dns on|off")
        svs = sv.add_subparsers(dest="sub")
        svs.add_parser("status").add_argument("port", nargs="?")
        svs.add_parser("scan", help="who hands out addresses on this network?").add_argument("port", nargs="?")
        svd = svs.add_parser("dhcp", help="be the main DHCP server: on|off PORT")
        svd.add_argument("state", choices=["on", "off"]); svd.add_argument("port", nargs="?")
        svd.add_argument("--range", dest="rng", help="A-B, e.g. 192.168.1.100-192.168.1.199")
        svd.add_argument("--lease", default="12h"); svd.add_argument("--gateway", default="")
        svd.add_argument("--dns", default="box", help="box | router | 1.1.1.1,8.8.8.8")
        svd.add_argument("--no-reserve", action="store_true", help="don't reserve MikroTiks'/devices' addresses")
        svd.add_argument("--apply", action="store_true"); svd.add_argument("--ask", action="store_true")
        svn = svs.add_parser("dns", help="be the DNS forwarder: on|off PORT")
        svn.add_argument("state", choices=["on", "off"]); svn.add_argument("port", nargs="?")
        svn.add_argument("--apply", action="store_true")
        he = sub.add_parser("health", help="Did the box sleep, freeze or stop — why, and its protections: "
                                          "ehs health | fix [KEY…] | off KEY | events")
        hes = he.add_subparsers(dest="sub")
        hef = hes.add_parser("fix", help="switch protections on (all recommended, or the ones named)")
        hef.add_argument("keys", nargs="*", help="sleep screen usb nic services panic journal watchdog cstate aspm")
        heo = hes.add_parser("off", help="switch a protection off again (watchdog, cstate, aspm)")
        heo.add_argument("key", choices=["watchdog", "cstate", "aspm"])
        hes.add_parser("events", help="every event with its advice")
        lx = sub.add_parser("linux", help="Linux tools as root: ping, ip, ss, tcpdump, journalctl, top… "
                                          "(with the box's Linux tools subscription)")
        lx.add_argument("tool", nargs="?", help="the tool; none: list them")
        lx.add_argument("tool_args", nargs=argparse.REMAINDER, metavar="ARGS",
                        help="its arguments (`--help`: what it takes)")
        rt = sub.add_parser("root", help="A root shell, recorded (with the box's root shell subscription; asks your "
                                         "password again)")
        rt.add_argument("--web-user", default="", help=argparse_hidden())
        sh = sub.add_parser("shell", help="An `ehs>` prompt: tab completion, history, every command (also on the web)")
        sh.add_argument("--web-user", default="", help=argparse_hidden())
        x = sub.add_parser("router", help="a MikroTik's live lists: router list | router NAME active|hosts|users|leases|"
                                          "queues|log | kick WHO | disable USER | enable USER")
        x.add_argument("words", nargs="*")
        x = sub.add_parser("tplink", help="the TP-Link fleet: scan | list | show WHO | refresh WHO|all | reboot WHO | "
                                          "wifi WHO 2g|5g|guest2g on|off | clients WHO | reach WHO | firmware | "
                                          "unlock WHO | kind WHO NAME | password | library")
        x.add_argument("words", nargs="*")
        x.add_argument("--force", action="store_true", help="send a password the router refused, once (one router)")
        x = sub.add_parser("cleanup", help="stale codes, router leftovers and old files: cleanup | look | show ID | "
                                           "run ID --yes | safe --yes | auto on|off | history")
        x.add_argument("words", nargs="*")
        x.add_argument("--yes", action="store_true", help="clear without asking")
        x = sub.add_parser("q", help="ask a list a question: ehs q \"session list where data > 2GB sort data desc\" "
                                     "(in the terminal just type it; `help filters`)")
        x.add_argument("line", nargs="*")
        x.add_argument("--yes", action="store_true", help="act on every row without asking (each, kick, …)")
        hp = sub.add_parser("help", help="Search the built-in manual: ehs help QUESTION | --pdf FILE")
        hp.add_argument("query", nargs="*", help="what you want to do, in your own words")
        hp.add_argument("--pdf", help="write the whole manual as a PDF to this file")
        hp.add_argument("--all", action="store_true", help="print every matching tip in full")

    def handle(self, *args, **o):
        cmd = o.get("cmd") or "status"
        fn = getattr(self, "c_" + cmd.replace("-", "_"))
        try:
            fn(o)
        except (ValueError, LookupError) as e:
            raise CommandError(str(e))

    # ---------------------------------------------------------------- CCTV
    def c_vault(self, o):
        """ehs vault recover: on a fresh box, open a repository that is already on a disk / share / folder and
        bring the box back."""
        import getpass

        from apps.vault.models import Destination, Job, Snap
        from apps.vault.services import dest as D
        from apps.vault.services import jobs as J
        w = self.stdout.write
        if o.sub == "status":
            r = J.readiness()
            w(f"Ready for a disaster: {r['score']} / 100")
            for i in r["items"]:
                w(f"  [{'x' if i['ok'] else ' '}] {i['title']}" + ("" if i["ok"] else f" — {i['hint']}"))
            for j in Job.objects.select_related("destination"):
                w(f"  {j.name}: {j.last_status or 'never ran'} — {j.last_note} ({J.schedule_text(j.schedule)})")
        elif o.sub == "run":
            j = Job.objects.filter(name__icontains=" ".join(o.arg)).first() if o.arg else None
            if not j:
                raise ValueError("ehs vault run JOB-NAME [--full]   (jobs: " + ", ".join(Job.objects.values_list("name", flat=True)) + ")")
            run = J.run_job(j, "full" if o.full else "auto", trigger="terminal")
            w(run.log)
        elif o.sub == "snapshots":
            for s in Snap.objects.select_related("destination")[:60]:
                w(f"{s.sid}  {timezone_local(s.time)}  {s.job_name:<28} {s.stats.get('files', 0):>7} files  {s.destination.name}")
        elif o.sub in ("check", "drill"):
            for d in Destination.objects.filter(status="ok"):
                run = J.check(d, read=100, trigger="terminal") if o.sub == "check" else J.drill(d, trigger="terminal")[0]
                w(f"{d.name}: {run.status}\n{run.log}")
        elif o.sub == "recover":
            w("Recover this box from backups that already exist.")
            path = (o.arg[0] if o.arg else input("Folder that holds the repository (it contains 'config' and 'data'): ")).strip()
            secret = getpass.getpass("Password (empty to use the recovery key): ")
            rec = "" if secret else input("Recovery key: ").strip()
            from apps.vault.engine.backends import LocalBackend
            from apps.vault.engine.repo import Repo
            r = Repo.open(LocalBackend(path), password=secret or None, recovery=rec or None)
            if not secret:
                secret = getpass.getpass("Choose a new password for it (8+ characters): ")
                r.change_password(secret)
            d = Destination.objects.filter(repo_id=r.id, path=path).first() or Destination(name="Recovered backups", kind="local", path=path)
            d.repo_id, d.password_enc, d.recovery_saved = r.id, D.encrypt(secret), True
            d.save()
            r.close()
            J.sync_catalogue(d)
            snaps = [s for s in Snap.objects.filter(destination=d) if "state" in (s.roots or {})]
            if not snaps:
                w("Connected. No snapshot there holds a box's state — restore files from Backup › Snapshots & restore.")
                return
            for i, s in enumerate(snaps[:15]):
                w(f"  {i + 1}. {timezone_local(s.time)}  {s.job_name} ({s.host})")
            n = int(input("Which one [1]: ").strip() or 1)
            what = (input("settings (works across versions) or database (everything, same version) [settings]: ").strip() or "settings")
            if input(f"Replace this box's {what} now? Type RECOVER: ").strip() != "RECOVER":
                w("Nothing was changed.")
                return
            run = J.restore_state(d, snaps[n - 1].sid, what, user="terminal")
            w(run.log)
        else:
            raise ValueError("ehs vault status | run JOB [--full] | snapshots | check | drill | recover [FOLDER]")

    def c_mikrotik(self, o):
        import datetime

        from apps.mikrotik.models import ConfigJob, MikroTik
        from apps.mikrotik.services import versions as V
        sub, args, w = o.get("sub") or "versions", o.get("arg") or [], self.stdout.write

        def router(name):
            mt = (MikroTik.objects.filter(name__iexact=name).first() or MikroTik.objects.filter(router_q(name, names=False)).first()
                  or MikroTik.objects.filter(name__icontains=name).first())
            if not mt:
                raise ValueError(f"no MikroTik called {name!r} (ehs mikrotik versions lists them)")
            return mt

        def when(t):
            return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
        if sub == "terminal":
            if not args:
                raise ValueError("ehs mikrotik terminal ROUTER")
            import getpass
            import os

            from apps.mikrotik.services import rosterm
            rosterm.run(router(args[0]), os.environ.get("EHS_WEB_USER") or getpass.getuser())
            return
        if sub == "versions" and not args:
            for mt in MikroTik.objects.all():
                st = mt.versions or {}
                w(f"{mt.name:22} {mt.host:16} {'on ' if mt.versions_on else 'off'} {st.get('count', 0):4} versions  "
                  f"{(st.get('error') or st.get('summary') or '')[:70]}")
        elif sub == "versions":
            mt = router(args[0])
            _r, commits, _t = V.listing(mt, n=40)
            for c in commits:
                tags = " ".join(f"[{t}]" for t in c["tags"])
                w(f"{c['sha'][:8]}  {when(c['time'])}  {c['author'][:14]:14} {c['subject'][:90]} {tags}")
            if not commits:
                w("No version yet: ehs mikrotik snapshot " + mt.name)
        elif sub == "snapshot":
            mt = router(args[0])
            r = V.capture(mt, reason=" ".join(args[1:]) or "Recorded from the terminal", by="terminal", force=True)
            w(f"recorded {r['sha'][:8]}" if r.get("sha") else "nothing new on the router" if not r.get("busy") else "busy, try again")
        elif sub == "diff":
            mt = router(args[0])
            r, commits, _t = V.listing(mt, n=2)
            if not commits:
                raise ValueError("no version yet")
            sha = args[1] if len(args) > 1 else commits[0]["sha"]
            d = V.compare(mt, sha, "now")
            w("the router has exactly this version" if d["same"] else d["patch"])
        elif sub in ("rollback", "push"):
            if len(args) < 2 or (sub == "push" and len(args) < 3):
                raise ValueError(f"ehs mikrotik {sub} ROUTER SHA" + (" TARGET…" if sub == "push" else ""))
            mt = router(args[0])
            r = V.repo_for(mt)
            from apps.forge.services import git as G
            sha = G.resolve(r, args[1])
            if not sha:
                raise ValueError(f"no version {args[1]} of {mt.name}")
            targets = [mt] if sub == "rollback" else [router(x) for x in args[2:]]
            if o["mode"] != "apply" and not o.get("yes"):
                if input(f"{', '.join(t.name for t in targets)} will restart. Type yes: ").strip().lower() != "yes":
                    return
            secs = [x.strip() for x in o.get("sections", "").split(",") if x.strip()]
            for t in targets:
                job = ConfigJob.objects.create(router=t, source=None if t == mt else mt, repo=r.name, sha=sha,
                                               mode=o["mode"], sections=secs, by="terminal")
                w(f"→ {t.name}")
                V.run(job)
                w(job.log.rstrip())
                w(f"  {job.get_state_display()}")
        else:
            raise ValueError("ehs mikrotik versions | snapshot | diff | rollback | push")

    def c_cctv(self, o):
        import datetime

        from django.core.cache import cache
        from django.utils import timezone

        from apps.cctv import integrity
        from apps.cctv.models import Camera, Event
        from apps.cctv.services import alarms, search
        sub, args, w = o.get("sub") or "status", o.get("arg") or [], self.stdout.write
        if sub == "status":
            hb = cache.get("cctv:nvr") or {}
            eng = hb.get("engine") or {}
            w(f"recorder   {'running' if hb else 'NOT RUNNING (systemctl status ehs-nvr)'}"
              f" · engine {'go2rtc' if eng.get('running') else 'direct (no live video)'}")
            w(f"mode       {alarms.effective_mode()}")
            w(f"cameras    {Camera.objects.filter(status='online').count()} online of {Camera.objects.count()}")
            w(f"alarms     {Event.objects.filter(alarm=True, acknowledged_at=None, false_alarm=False).count()} not seen")
        elif sub == "cameras":
            for c in Camera.objects.all():
                w(f"{c.status:8} {'REC ' if (c.stats or {}).get('recording') else '    '}{'ARMED ' if c.armed() else '      '}"
                  f"{c.name:24} {c.host or c.main_url[:40]}  {c.status_note[:60]}")
        elif sub == "events":
            rows, total = search.run(search.parse(" ".join(args)), limit=30)
            for s, e in rows:
                w(f"{timezone.localtime(e.start):%Y-%m-%d %H:%M:%S}  {e.camera.name:18} {'ALARM ' if e.alarm else '      '}{e.label}")
            w(f"({total} found)")
        elif sub == "arm":
            if not args:
                raise ValueError("ehs cctv arm disarmed|home|away|night [--minutes N]")
            until = timezone.now() + datetime.timedelta(minutes=o["minutes"]) if o.get("minutes") else None
            alarms.set_mode(args[0], "terminal", until)
            w(f"CCTV mode: {alarms.effective_mode()}")
        elif sub == "verify":
            cams = Camera.objects.filter(name__iexact=" ".join(args)) if args else Camera.objects.all()
            for c in cams:
                r = integrity.verify(c, timezone.now() - datetime.timedelta(hours=o.get("hours") or 24))
                w(f"{c.name:24} {'OK' if r['ok'] else 'PROBLEMS'}  {r['checked']} recordings, {r['files_checked']} files"
                  f" re-hashed, {len(r['gaps'])} gaps")
                for p in r["problems"][:10]:
                    w(f"    {p['at']}  {p['what']}")
        else:
            raise ValueError("ehs cctv status | cameras | events [WORDS] | arm MODE | verify [CAMERA]")

    # ---------------------------------------------------------------- Sense (IoT, access, attendance)
    def c_iot(self, o):
        import time

        from django.core.cache import cache
        from django.utils import timezone

        from apps.iot.catalog import say
        from apps.iot.gateways import command
        from apps.iot.models import Gateway, Incident, Thing
        from apps.iot.services import arming, attendance
        sub, args, w = o.get("sub") or "status", o.get("arg") or [], self.stdout.write
        if sub == "status":
            hb = cache.get("iot:engine") or {}
            w(f"service    {'running' if hb and time.time() - hb.get('at', 0) < 30 else 'NOT RUNNING (systemctl status ehs-iot)'}")
            w(f"mode       {arming.mode()}")
            w(f"gateways   {Gateway.objects.filter(status='ok').count()} connected of {Gateway.objects.count()}")
            w(f"devices    {Thing.objects.filter(enabled=True).count()} ({Thing.objects.filter(reviewed=False).count()} new)")
            w(f"incidents  {Incident.objects.filter(acknowledged_at=None).count()} not seen")
            s = attendance.summary(attendance.day_sheet())
            w(f"attendance {s['in_now']} in now · {s['late']} late · {s['absent']} absent")
        elif sub == "devices":
            for t in Thing.objects.select_related("gateway"):
                st = " ".join(f"{p}={say(p, v)}" for p, v in (t.state or {}).items())[:70]
                w(f"{'ALARM ' if t.alarm_active else '      '}{t.name[:24]:24} {t.area[:16]:16} {t.kind:10} {st}")
        elif sub == "incidents":
            for i in Incident.objects.all()[:30]:
                w(f"{timezone.localtime(i.created):%Y-%m-%d %H:%M:%S}  {'      ' if i.acknowledged_at else 'NEW   '}{i.title}")
        elif sub == "gateways":
            for g in Gateway.objects.all():
                w(f"{g.status:8} {g.name[:28]:28} {g.kind:10} {g.status_note[:70]}")
        elif sub == "attendance":
            for r in attendance.day_sheet():
                fi = timezone.localtime(r["first_in"]).strftime("%H:%M") if r["first_in"] else "  -  "
                w(f"{r['status']:8} {r['person'].name[:28]:28} in {fi}  {r['hours']:5.1f} h  {r['late'] or '':>3}")
        elif sub in ("open", "on", "off", "lock", "unlock"):
            t = Thing.objects.filter(name__iexact=" ".join(args)).first()
            if not t:
                raise ValueError(f"ehs iot {sub} DEVICE-NAME")
            w(command(t, sub))
        elif sub == "arm":
            if not args:
                raise ValueError("ehs iot arm disarmed|home|away|night")
            arming.set_mode(args[0], "terminal")
            w(f"mode: {arming.mode()}")
        elif sub == "sync":
            w(f"{attendance.sync_people()} updates queued for the attendance machines")
        elif sub == "scan":
            from apps.iot.gateways import zklan
            r = zklan.scan(" ".join(args))
            w(f"{r['scanned']} addresses, {r['open']} with TCP 4370 open")
            for m in r["machines"]:
                w(f"  {m['host']:15} {m.get('model') or '?':14} {m.get('serial') or '':16} "
                  f"{'Comm Key needed' if m.get('locked') else str(m.get('users')) + ' staff, ' + str(m.get('records')) + ' punches'}"
                  f"{'  (added)' if m.get('added') else ''}")
        elif sub == "pair":
            from apps.iot.models import IotSettings
            IotSettings.get()
            IotSettings.objects.update(zk_pair_until=timezone.now() + timezone.timedelta(minutes=10),
                                       zk_pair_name=" ".join(args)[:80], zk_pair_area="")
            w("Waiting 10 minutes: the first attendance machine that calls the box is accepted"
              + (f" as “{' '.join(args)}”." if args else "."))
        else:
            raise ValueError("ehs iot status | devices | incidents | gateways | attendance | open|on|off DEVICE | arm MODE | "
                             "sync | scan [RANGE] | pair [NAME]")

    # ---------------------------------------------------------------- box health (sleep, freezes, stops)
    def c_health(self, o):
        from apps.core import console_health as H
        sub = o.get("sub")
        if sub == "fix":
            H.fix(o.get("keys") or None)
        elif sub == "off":
            H.undo(o["key"])
        else:
            H.show(events=60 if sub == "events" else 12, verbose=sub == "events")

    # ---------------------------------------------------------------- the box's address, DHCP, DNS
    def c_ip(self, o):
        from apps.core import console_net as N
        sub = o.get("sub") or "show"
        if sub == "show":
            N.show(o.get("port"))
        elif sub == "fixed":
            N.fixed(o.get("port"), o.get("address"), o.get("gateway"), o.get("dns"), o.get("yes"),
                    apply=not o.get("no_apply"))
        elif sub == "dhcp":
            N.dhcp(o.get("port"), o.get("yes"), apply=not o.get("no_apply"))
        elif sub == "free":
            N.free(o.get("port"))
        elif sub == "check":
            N.check(o["port"], o["ip"])

    def c_serve(self, o):
        from apps.core import console_net as N
        sub = o.get("sub") or "status"
        if sub == "status":
            N.show(o.get("port"))
        elif sub == "scan":
            N.scan(o.get("port"))
        elif sub == "dhcp" and o["state"] == "on":
            N.serve_dhcp(o.get("port"), o.get("rng"), o.get("lease") or "12h", o.get("gateway") or "",
                         o.get("dns") or "box", not o.get("no_reserve"), interactive=bool(o.get("ask")),
                         apply=bool(o.get("apply")))
        elif sub == "dhcp":
            N.stop_dhcp(o.get("port"), apply=bool(o.get("apply")))
        elif sub == "dns":
            N.serve_dns(o.get("port"), o["state"] == "on", apply=bool(o.get("apply")))

    def c_shell(self, o):
        from apps.core.ehs_shell import run_shell
        run_shell(self, web_user=o.get("web_user") or "")

    def c_errors(self, o):
        from apps.core.errors import clear, grouped, recent
        if (o.get("ref") or "").lower() == "clear":
            what = (o.get("what") or "").strip()
            if not what:
                raise ValueError("ehs errors clear REF | older | all")
            n = clear(older=what == "older", everything=what == "all",
                      refs=() if what in ("older", "all") else [what])
            print(f"  {G}✓{X} {n} error{'s' if n != 1 else ''} cleared from the log")
            return
        items = recent(100)
        if o.get("ref"):
            e = next((x for x in items if x["ref"].lower() == o["ref"].lower()), None)
            if not e:
                raise ValueError("no such error reference")
            print(f"{e['ref']}  {e['at']}  {e['method']} {e['path']}  user={e['user']}  v{e['version']}\n{e['traceback']}")
            return
        if not items:
            print("  No errors recorded.")
        groups, _code = grouped()
        for g in groups[:30]:
            tag = f"  {D}×{g['count']}{X}" if g["count"] > 1 else ""
            old = f"  {D}(older code){X}" if g["older"] else ""
            print(f"  {R if not g['older'] else Y}{g['ref']}{X}{tag}{old}  {g['at'][:19]}  {g['method']} {g['path']}\n"
                  f"      {g['error'][:150]}")
        if items:
            print("\n  Full traceback: ehs errors <REF>   ·   clear: ehs errors clear <REF>|older|all")

    # ---------------------------------------------------------------- modules & printing
    def c_module(self, o):
        from apps.core.models import Module, audit
        from apps.core.modules import BY_KEY, MODULES, enabled_keys, invalidate
        sub = o.get("sub") or "list"
        if sub in ("on", "off"):
            arg = (o.get("key") or "").strip()
            keys = [m["key"] for m in MODULES] if arg == "all" and sub == "on" else [k.strip() for k in arg.split(",") if k.strip()]
            bad = [k for k in keys if k not in BY_KEY]
            if not keys or bad:
                raise ValueError(f"unknown module {', '.join(bad) or arg!r}: {', '.join(BY_KEY)} (or: on all)")
            service = False
            for key in keys:
                Module.objects.update_or_create(key=key, defaults={"enabled": sub == "on"})
                print(f"  {BY_KEY[key]['label']}: {G if sub == 'on' else Y}{sub}{X}")
                service = service or bool(BY_KEY[key].get("service"))
            invalidate()
            audit(None, "modules", None, changed={k: sub == "on" for k in keys}, via="cli")
            from apps.core.modules import locked
            for key in keys:
                why = locked(key) if sub == "on" else None
                if why:
                    print(f"  {Y}{BY_KEY[key]['label']}: switched on, but TapTap's license holds it — System › Modules{X}")
            if service:
                from apps.core.services.apply import recheck_dirty
                recheck_dirty()
                print("  Some of these run a service — run `sudo ehs apply` to start or stop them.")
            return
        on = enabled_keys(use_cache=False)
        table([[("%s●%s" % (G, X) if m["key"] in on else "%s○%s" % (R, X)) + " " + m["key"], m["label"],
                "service" if m.get("service") else ("pages only" if m.get("core") else "")] for m in MODULES],
              ["module", "what", ""])

    def c_print(self, o):
        from agent.client import call
        from apps.printing.models import PrintJob, Printer, PrintUser
        from apps.printing.services import pipeline
        sub, arg = o.get("sub") or "status", o.get("arg")
        if sub == "status":
            st = call("print_status")
            print(f"  CUPS {'%srunning%s' % (G, X) if st.get('running') else '%sstopped%s' % (R, X)} {st.get('version', '')}"
                  f"  · page counter {'pdfinfo' if st.get('pdfinfo') else 'basic'}"
                  f"  · ink measurement {'on' if st.get('gs') else 'off (install ghostscript)'}"
                  f"  · release guard {'on' if st.get('backend') else '%sMISSING%s' % (R, X)}")
            print(f"  waiting {PrintJob.objects.filter(state='waiting').count()}  printers {Printer.objects.count()}")
        elif sub == "printers":
            table([[p.name, p.display_name, p.get_mode_display().split(' —')[0], p.state or "?", p.state_message[:40],
                    " ".join(f"{m.get('name', '')[:8]}:{m.get('level')}%" for m in p.markers or [])]
                   for p in Printer.objects.all()], ["queue", "name", "mode", "state", "message", "supplies"])
        elif sub == "jobs":
            table([[j.cups_id, j.created.strftime("%d %H:%M"), j.state, j.username, j.queue, j.impressions,
                    f"{j.price:.2f}", j.pin if j.state == "waiting" else "", j.title[:30]]
                   for j in PrintJob.objects.all()[:40]], ["#", "time", "state", "user", "printer", "pages", "price", "pin", "document"])
        elif sub in ("release", "cancel"):
            j = PrintJob.objects.filter(cups_id=int(arg or 0)).order_by("-created").first()
            if not j:
                raise ValueError("no such job")
            if sub == "release":
                pipeline.release(j, by="cli", override=True)
            else:
                pipeline.cancel(j, by="cli")
            print(f"  job {j.cups_id}: {sub}d")
        elif sub == "users":
            table([[u.username, u.full_name, u.department or "", u.pin, f"{u.balance:.2f}", u.get_billing_display()]
                   for u in PrintUser.objects.select_related("department")[:200]],
                  ["user", "name", "department", "pin", "balance", "billing"])
        else:
            raise ValueError("ehs print status | printers | jobs | release JOB | cancel JOB | users")

    # ---------------------------------------------------------------- core
    def c_status(self, o):
        from django.conf import settings
        from django.db.models import Sum
        from django.utils import timezone
        import psutil
        from agent import client as agent
        from apps.billing.models import Sale
        from apps.core.models import ApplianceSettings
        from apps.devices.models import Device
        from apps.hotspot.models import Session, Voucher
        from apps.network.models import Network, WanLink
        s = ApplianceSettings.get()
        ok = agent.available()
        print(f"\n  {G}EasyHotSpot{X} v{settings.VERSION} · {s.hostname} · {s.business_name}")
        print(f"  agent {'%sonline%s' % (G, X) if ok else '%sOFFLINE%s' % (R, X)}"
              f"{'  · %sDRY-RUN%s' % (Y, X) if settings.DRY_RUN else ''}"
              f"{'  · %sunapplied changes (ehs apply)%s' % (Y, X) if s.config_dirty else ''}")
        print(f"  cpu {psutil.cpu_percent(0.3):.0f}%  mem {psutil.virtual_memory().percent:.0f}%  disk {psutil.disk_usage('/').percent:.0f}%\n")
        from apps.network import myaddress
        from apps.outside import door
        here = [p for p in myaddress.now(0) if p["opens"]][:3]
        print("  admin page  " + ("   ".join(f"{G if i == 0 else ''}{p['url']}{X if i == 0 else ''} {myaddress.where(p)}" for i, p in enumerate(here)) or "no address opens it now"))
        print(f"  from anywhere  {door.address() or 'closed'}\n")
        table([[("%s●%s" % (G, X) if w.is_up else "%s●%s" % (R, X)) + " " + w.name, w.iface, w.proto, w.mode,
                w.weight, f"{w.last_rtt or '-'} ms", f"{w.last_loss or 0:.0f}%"] for w in WanLink.objects.all()],
              ["wan", "iface", "proto", "mode", "weight", "latency", "loss"])
        print()
        table([[n.name, n.iface, n.cidr, n.zone, f"{n.dhcp_start}-{n.dhcp_end}" if n.dhcp_enabled else "off"]
               for n in Network.objects.all()], ["network", "iface", "address", "zone", "dhcp"])
        today = timezone.localdate()
        total = Sale.objects.filter(created__date=today).aggregate(t=Sum("amount"))["t"] or 0
        print(f"\n  online {G}{Session.objects.filter(status='active').count()}{X}   sales today {Y}{total:,.2f} {s.currency}{X}"
              f"   vouchers in stock {Voucher.objects.filter(status='unused').count()}"
              f"   devices down {R if Device.objects.filter(status='down').exists() else ''}{Device.objects.filter(status='down').count()}{X}\n")

    def c_apply(self, o):
        from apps.core.services.apply import apply_config
        from apps.core.models import ApplianceSettings
        safe = not o["no_safe"]
        rec = apply_config(safe=safe)
        if rec.status == "failed":
            raise CommandError(rec.error)
        if safe and rec.safe_seconds:
            print(f"{Y}Applied.{X} Run {B}ehs confirm{X} within {rec.safe_seconds}s or it rolls back automatically.")
        else:
            summ = dict(rec.summary or {})
            reach = summ.pop("admin page", "")
            print(f"{G}Applied.{X} " + " · ".join(f"{k}: {v}" for k, v in summ.items()))
            if reach:
                print(f"  The admin page opens from: {B}{reach}{X}")

    def c_confirm(self, o):
        from apps.core.services.apply import confirm
        print(confirm())

    def c_rollback(self, o):
        from apps.core.services.apply import rollback
        print(rollback())

    def c_passwd(self, o):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        u = User.objects.filter(username=o["user"]).first()
        pw = getpass.getpass(f"New password for {o['user']}: ")
        if len(pw) < 8:
            raise CommandError("At least 8 characters")
        if getpass.getpass("Again: ") != pw:
            raise CommandError("Passwords differ")
        if not u:
            u = User.objects.create_superuser(o["user"], "", pw)
            print(f"Created super admin {o['user']}.")
        else:
            u.set_password(pw)
            u.is_active = True
            u.save()
            print("Password changed.")

    def c_gate(self, o):
        from django.contrib.auth import get_user_model

        from apps.core import gate
        if o["sub"] == "open":
            used = get_user_model().objects.filter(last_login__isnull=False).exists()
            if used and not gate.is_open() and not o["yes"]:
                raise CommandError("People work with this box already. While the gate is open nobody can sign in, and who sets "
                                   "the box up becomes its only super user. If you want that: ehs gate open --yes")
            gate.open_gate()
        elif o["sub"] == "close":
            gate.close_gate()
        st = gate.state()
        print(f"\n  This box is new. Its key: {B}{st['code']}{X}\n  Open the box in a browser, or in the EHS Connect app, and type it there.\n" if st.get("open")
              else "The gate is closed: the box is set up. Sign in on its admin page.")

    def c_setup(self, o):
        from apps.network.services import detect_interfaces, quick_setup
        ifs = detect_interfaces()
        print(f"\n{G}EasyHotSpot quick setup{X}\n")
        table([[i["name"], i["mac"], "link" if i["up"] else "-", ",".join(i["ipv4"])] for i in ifs], ["port", "mac", "link", "ip"])
        ask = lambda q, d="": input(f"{q} [{d}]: ").strip() or d
        names = [i["name"] for i in ifs]
        wan = ask("Internet (WAN) port(s), comma separated", names[0] if names else "").split(",")
        hs = ask("Hotspot port(s)", ",".join(names[1:2])).split(",")
        lan = [x for x in ask("Office LAN port(s) (blank = none)", "").split(",") if x]
        business = ask("Business name", "My Hotspot")
        hcidr, lcidr = ask("Hotspot network", "10.20.0.1/22"), ask("LAN network", "10.10.0.1/24")
        fixed, sdhcp, sdns = None, False, False
        wans = [x.strip() for x in wan if x]
        if wans:
            from apps.network.address import lease
            now = lease(wans[0])
            print(f"\n  {wans[0]} has {now['address'] or 'no address'} now"
                  + (f", gateway {now['router']}" if now["router"] else "") + ".")
            print(f"  {Y}A fixed address is recommended{X}: MikroTik routers, phones and printers point at the box.")
            if ask("Give the box a fixed address on it? (y/n)", "y" if now["address"] else "n").lower().startswith("y"):
                fixed = {"address": ask("Address/prefix", now["address"]), "gateway": ask("Gateway", now["router"]),
                         "dns": ask("DNS servers", ",".join(now["dns"]) or "1.1.1.1,8.8.8.8")}
                sdhcp = ask("Be the main DHCP server on that network too? (y/n)", "n").lower().startswith("y")
                sdns = sdhcp or ask("Be its DNS forwarder? (y/n)", "n").lower().startswith("y")
        quick_setup(business=business, wan_ifaces=wans, hotspot_ifaces=[x.strip() for x in hs if x], lan_ifaces=lan,
                    hotspot_cidr=hcidr, lan_cidr=lcidr, wan_fixed=fixed, serve_dhcp=sdhcp, serve_dns=sdns)
        if ask("Apply now? (y/n)", "y").lower().startswith("y"):
            self.c_apply({"no_safe": True})

    # ---------------------------------------------------------------- wan
    def c_wan(self, o):
        from apps.network.models import WanLink
        sub = o.get("sub") or "list"
        if sub == "list":
            table([[w.name, w.iface, w.proto, w.mode, w.weight, w.priority, "up" if w.is_up else "DOWN", w.last_rtt,
                     f"{w.down_kbps}/{w.up_kbps}"] for w in WanLink.objects.all()],
                  ["name", "iface", "proto", "mode", "weight", "prio", "state", "rtt", "kbps d/u"])
        elif sub == "add":
            w = WanLink(name=o["name"], iface=o["iface"], proto=o["proto"], address=o["address"], gateway=o["gateway"],
                        mode=o["mode"], weight=o["weight"], priority=o["priority"], down_kbps=o["down"], up_kbps=o["up"],
                        pppoe_user=o["pppoe_user"], pppoe_password=o["pppoe_password"], pppoe_parent=o["pppoe_parent"])
            w.full_clean(); w.save(); print(f"WAN {w.name} added (mark {w.mark}). Run `ehs apply`.")
        elif sub == "del":
            WanLink.objects.get(name=o["name"]).delete(); print("Deleted. Run `ehs apply`.")
        elif sub == "weight":
            w = WanLink.objects.get(name=o["name"]); w.weight = o["weight"]; w.save(); print("Updated. Run `ehs apply`.")

    def c_doctor(self, o):
        from apps.network import cli_tools as T
        T.doctor(quick=o.get("quick"), routers=o.get("router"), fix=o.get("fix"), last=o.get("last"))

    def c_speedtest(self, o):
        from apps.network import cli_tools as T
        T.speedtest(o.get("lines") or None, up=not o.get("no_up"), seconds=o.get("seconds") or 8)

    def c_net(self, o):
        from apps.network import cli_tools as T
        from apps.network import nettools as nt
        from apps.network.models import Network
        sub = o.get("sub") or "list"
        if sub == "check":
            return self._net_check()
        tools = {"speed": lambda: T.speedtest(o.get("lines") or None, up=not o.get("no_up"), seconds=o["seconds"]),
                 "watch": lambda: T.watch(o["seconds"], o.get("lines") or None),
                 "path": lambda: T.path(o["target"], o.get("iface"), o["count"]), "dns": T.dns,
                 "mtu": lambda: T.mtu(o["target"]), "port": lambda: T.port(o["host"], o["port"]),
                 "top": lambda: T.top(o["seconds"]), "share": T.share, "facts": T.facts,
                 "capture": lambda: T.capture(o["iface"], o["filter"], o["seconds"]),
                 "router": lambda: T.router(o["router"], o["what"])}
        if sub in tools:
            try:
                return tools[sub]()
            except nt.ToolError as e:
                raise ValueError(str(e))
        if sub == "list":
            table([[n.name, n.iface, n.cidr, n.zone, f"{n.dhcp_start}-{n.dhcp_end}" if n.dhcp_enabled else "off"]
                   for n in Network.objects.all()], ["name", "iface", "address", "zone", "dhcp"])
        elif sub == "add":
            n = Network(name=o["name"], iface=o["iface"], cidr=o["cidr"], zone=o["zone"], dhcp_enabled=not o["no_dhcp"])
            n.full_clean(); n.save(); print(f"Network {n} added. Run `ehs apply`.")
        elif sub == "del":
            Network.objects.get(name=o["name"]).delete(); print("Deleted. Run `ehs apply`.")

    def _net_check(self):
        import socket
        import subprocess
        from agent import client as agent
        try:
            st = agent.call("refresh_routes") and agent.call("net_status")
        except agent.AgentError as e:
            st = {}
            print(f"{R}agent:{X} {e}")
        for k in ("links", "routes", "rules", "dns"):
            if st.get(k):
                print(f"{B}{k}{X}\n{st[k]}\n")
        ok_route = "default" in st.get("routes", "")
        print(("%s✓%s default route" % (G, X)) if ok_route else ("%s✗ no default route%s — is the WAN cable in / DHCP answering?" % (R, X)))
        try:
            socket.setdefaulttimeout(5)
            ip = socket.gethostbyname("archive.ubuntu.com")
            print(f"{G}✓{X} DNS works (archive.ubuntu.com → {ip})")
        except OSError as e:
            print(f"{R}✗ DNS failed:{X} {e}")
        for url in ("http://archive.ubuntu.com/ubuntu/", "https://taptapnetwork.com/"):
            r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-m", "10", "-w", "%{http_code}", url], capture_output=True, text=True)
            code = r.stdout.strip()
            print((f"{G}✓{X} " if code and code != "000" else f"{R}✗{X} ") + f"{url} → HTTP {code or 'no answer'}")

    # -------------------------------------------------------------- plans
    def c_plan(self, o):
        from apps.hotspot.models import Plan
        sub = o.get("sub") or "list"
        if sub == "list":
            table([[p.name, p.price, p.get_plan_type_display().split(" (")[0], p.duration_label(), p.speed_label(),
                    p.data_label(), p.max_devices, p.vouchers.filter(status="unused").count()] for p in Plan.objects.all()],
                  ["plan", "price", "type", "duration", "speed", "data", "devices", "in stock"])
        else:
            p = Plan(name=o["name"], price=o["price"], minutes=o["minutes"], plan_type=o["type"], validity_days=o["days"],
                     down_kbps=o["down"], up_kbps=o["up"], max_devices=o["devices"], data_mb=o["data_mb"])
            p.full_clean(); p.save(); print(f"Plan {p} created.")

    # ----------------------------------------------------------- vouchers
    def c_voucher(self, o):
        from apps.hotspot.models import Plan, Voucher
        from apps.hotspot.services.vouchers import create_batch
        from apps.hotspot.views import human_bytes, human_secs
        sub = o.get("sub") or "list"
        if sub == "gen":
            plan = Plan.objects.filter(name__iexact=o["plan"]).first() or Plan.objects.get(name__icontains=o["plan"])
            b = create_batch(plan=plan, quantity=o["qty"], name=o["name"] or "CLI batch")
            codes = list(b.vouchers.values_list("code", flat=True))
            if o.get("pdf"):
                from apps.core.models import ApplianceSettings
                from apps.hotspot.services.printing import render_pdf
                with open(o["pdf"], "wb") as fh:
                    fh.write(render_pdf(list(b.vouchers.select_related("plan")), ApplianceSettings.get().business_name))
                print(f"PDF written to {o['pdf']}")
            for i in range(0, len(codes), 6):
                print("  ".join(codes[i:i + 6]))
            print(f"{G}{len(codes)} × {plan.name}{X}")
        elif sub == "list":
            qs = Voucher.objects.select_related("plan")
            if o.get("status"):
                qs = qs.filter(status=o["status"])
            table([[v.code, v.plan.name, v.status, v.first_used_at and v.first_used_at.strftime("%d %b %H:%M"),
                    human_secs(v.seconds_left()) if v.first_used_at else "-", human_bytes(v.used_bytes)]
                   for v in qs[:o["limit"]]], ["code", "plan", "status", "first use", "left", "used"])
        elif sub == "plan":
            v = Voucher.objects.select_related("plan").filter(code__iexact=o["code"]).first()
            if v is None:
                raise CommandError(f"No voucher {o['code']}.")
            self._plan_change([v], self._plan_named(o["plan"]), None, o)
        else:
            v = Voucher.objects.get(code=o["code"].upper())
            if sub == "show":
                print(json.dumps({"code": v.code, "plan": v.plan.name, "status": v.status, "first_used": str(v.first_used_at),
                                  "expires": str(v.expires_at), "seconds_left": v.seconds_left(), "used_bytes": v.used_bytes,
                                  "devices": v.bound_macs}, indent=2))
            else:
                v.status = "disabled" if sub == "disable" else ("active" if v.first_used_at else "unused")
                v.save()
                if sub == "disable":
                    from apps.hotspot.services.auth import close_session
                    for s in v.sessions.filter(status="active"):
                        close_session(s, "disabled via CLI")
                print(f"{v.code}: {v.status}")

    # ----------------------------------------------------------- batches and plan changes
    def _plan_named(self, name):
        from apps.hotspot.models import Plan
        p = Plan.objects.filter(name__iexact=name).first()
        if p is None:
            hits = list(Plan.objects.filter(name__icontains=name))
            if len(hits) != 1:
                raise CommandError(f"No single plan called {name!r}. Plans: " + ", ".join(Plan.objects.values_list("name", flat=True)))
            p = hits[0]
        return p

    def _batch_named(self, name):
        from apps.hotspot.models import VoucherBatch
        b = VoucherBatch.objects.filter(name__iexact=name).first()
        if b is None:
            hits = [x for x in VoucherBatch.objects.all() if name.lower() in x.name.lower() or x.pk.hex.startswith(name.lower())]
            if len(hits) != 1:
                raise CommandError(f"No single batch called {name!r} (see `ehs batch list`).")
            b = hits[0]
        return b

    def _plan_change(self, vouchers, dst, batch, o):
        from apps.hotspot.services import plan_swap as PS
        reprice = not o.get("keep_price")
        d = PS.preview(vouchers, dst, o["in_use"], reprice)
        print(f"{B}{d['moved']} voucher{'s' if d['moved'] != 1 else ''}{X} → {dst.name} ({dst.duration_label()}, "
              f"{dst.speed_label()}, {dst.price:.2f})  ·  not used yet {d['unused']} · in use {d['in_use']} · new price {d['repriced']}")
        for x in d["skipped_words"]:
            print(f"  {D}left as they are: {x['n']} {x['text']}{X}")
        for x in d["samples"]:
            print(f"  {x['code']}: {x['now']} left → {x['after']}")
        if d["value_before"] != d["value_after"]:
            print(f"  unsold stock {d['value_before']:.2f} → {d['value_after']:.2f}")
        if o.get("dry_run"):
            print(f"{D}Dry run: nothing changed.{X}")
            return
        try:
            sw = PS.apply(vouchers, dst, by="terminal", in_use=o["in_use"], reprice=reprice, batch=batch, where="terminal")
        except PS.SwapError as e:
            raise CommandError(str(e))
        print(f"{G}Done{X} — change {sw.pk.hex[:8]} (undo: ehs batch undo {sw.pk.hex[:8]})")

    def c_batch(self, o):
        from apps.hotspot.models import PlanSwap, VoucherBatch
        from apps.hotspot.services import plan_swap as PS
        sub = o.get("sub") or "list"
        if sub == "list":
            from django.db.models import Count, Q
            qs = VoucherBatch.objects.select_related("plan").annotate(
                n=Count("vouchers"), unused=Count("vouchers", filter=Q(vouchers__status="unused")))[:50]
            table([[b.name, b.plan.name, b.n, b.unused, f"{b.price_each:.2f}", b.created.strftime("%d %b %Y")] for b in qs],
                  ["batch", "plan", "codes", "unused", "price", "made"])
        elif sub == "plan":
            b = self._batch_named(o["batch"])
            self._plan_change(list(b.vouchers.select_related("plan")), self._plan_named(o["plan"]), b, o)
        elif sub == "plans":
            qs = PlanSwap.objects.select_related("batch")
            if o.get("batch"):
                qs = qs.filter(batch=self._batch_named(o["batch"]))
            rows = []
            for sw in qs[:30]:
                ok, why = PS.can_undo(sw)
                rows.append([sw.pk.hex[:8], sw.created.strftime("%d %b %H:%M"), sw.batch.name if sw.batch else "—",
                             f"{sw.from_name} → {sw.to_name}", sw.moved, sw.by,
                             "undone" if sw.undone_at else ("can undo" if ok else why)])
            table(rows, ["change", "when", "batch", "plan", "moved", "by", "undo"])
        elif sub == "undo":
            sw = next((x for x in PlanSwap.objects.all() if x.pk.hex.startswith(o["change"].lower().replace("-", ""))), None)
            if sw is None:
                raise CommandError(f"No plan change {o['change']} (see `ehs batch plans`).")
            try:
                n = PS.undo(sw, by="terminal")
            except PS.SwapError as e:
                raise CommandError(str(e))
            print(f"{G}Undone{X}: {n} voucher{'s' if n != 1 else ''} back on {sw.from_name}.")

    # ----------------------------------------------------------- IP bindings
    def c_binding(self, o):
        """ehs binding: the same IP bindings as Hotspot › IP bindings — what is on this box and each MikroTik, who made
        it, how long it has left; make one with an end, give one made elsewhere an end, extend, pause, end."""
        import re

        from django.utils import timezone

        from apps.hotspot.models import IpBinding
        from apps.hotspot.services import bindings as BS
        sub, words = o.get("sub") or "list", list(o.get("words") or [])
        made = {"ehs": "here", "taptap": "TapTap", "router": "router"}
        kinds = {"free": "bypassed", "block": "blocked", "regular": "regular"}

        def where(name):
            ps = BS.places()
            name = (name or "").strip().lower()
            for p in ps:
                if name in (p["key"], p["name"].lower()) or (name in ("box", "here", "this") and p["key"] == "box"):
                    return p
            hits = [p for p in ps if name and name in p["name"].lower()]
            if len(hits) == 1:
                return hits[0]
            raise ValueError(f"No place called {name!r}. Places: " + ", ".join(["box"] + [p["name"] for p in ps if p["key"] != "box"]))

        def rec(code):
            code = (code or "").strip().upper().lstrip("#")
            b = IpBinding.objects.filter(code=code).first()
            if b is None and len(code) >= 4:
                b = next((x for x in IpBinding.objects.all() if str(x.pk).upper().startswith(code)), None)
            if b is None:
                raise ValueError(f"No binding {code} (see `ehs binding list`).")
            return b

        def days_of(text):
            if not text:
                return None
            names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            text = text.lower().replace(" ", "")
            if text in ("all", "every", "daily"):
                return list(range(7))
            out = set()
            for part in text.split(","):
                a, _, z = part.partition("-")
                if a[:3] not in names or (z and z[:3] not in names):
                    raise ValueError(f"{part}: days are mon tue wed thu fri sat sun (mon-fri, sat,sun).")
                i, j = names.index(a[:3]), names.index((z or a)[:3])
                out.update(range(i, j + 1) if i <= j else list(range(i, 7)) + list(range(0, j + 1)))
            return sorted(out)

        def when_args(d):
            if o.get("dur"):
                d["duration"] = o["dur"]
            if o.get("until"):
                d["ends_at"] = o["until"].replace(" ", "T", 1)
            if o.get("start"):
                d["starts_at"] = o["start"].replace(" ", "T", 1)
            if o.get("hours"):
                m = re.match(r"^\s*(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\s*$", o["hours"])
                if not m:
                    raise ValueError("--hours 08:00-17:00")
                d["time_from"], d["time_to"] = m.group(1).zfill(5), m.group(2).zfill(5)
                d["days"] = days_of(o.get("days")) or list(range(7))
            elif o.get("days"):
                raise ValueError("--days goes with --hours (e.g. --hours 08:00-17:00 --days mon-fri).")
            return d

        def device(d, text):
            text = (text or "").strip()
            if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", text):
                d["address"] = text
            else:
                d["mac"] = text
            if o.get("ip"):
                d["address"] = o["ip"]
            if o.get("to"):
                d["to_address"] = o["to"]
            return d

        def left(b):
            if not b or not b.ends_at:
                return "no end"
            s = int((b.ends_at - timezone.now()).total_seconds())
            if s <= 0:
                return "ending"
            d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
            return f"{d}d {h}h" if d else (f"{h}h {m:02d}m" if h else f"{m}m")

        def said(b):
            colour = R if b.state in ("failed", "gone") else (G if b.state == "on" else Y)
            print(f"{colour}{b.code}{X}  {b.name or b.mac or b.address} — {BS.KIND_WORDS.get(b.kind, b.kind).lower()} on "
                  f"{b.where}, {BS.when_text(b)}  [{b.get_state_display()}]" + (f"\n  {R}{b.error}{X}" if b.error else ""))

        try:
            if sub == "places":
                table([[p["key"] if p["key"] == "box" else p["name"], "watch-only" if not p["can_change"] else "changes"]
                       for p in BS.places()], ["place", ""])
            elif sub == "list":
                rows, ps = [], ([where(words[0])] if words else BS.places())
                for p in ps:
                    d = BS.read(p["key"])
                    if not d["ok"]:
                        print(f"{R}{p['name']}: {d['error']}{X}")
                    for r in d["rows"]:
                        b = r.get("record")
                        rows.append([b.code if b else "", p["name"], r.get("mac") or "", r.get("address") or "",
                                     BS.KIND_WORDS.get(r["type"], r["type"]), made.get(r["origin"], r["origin"]),
                                     ("off " if r.get("disabled") else "") + (b.get_state_display().lower() if b else "on"),
                                     left(b), (b.name if b else "") or r.get("comment") or ""])
                    for b in d["waiting"]:
                        rows.append([b.code, p["name"], b.mac, b.address, BS.KIND_WORDS.get(b.kind, b.kind), made.get(b.source),
                                     b.get_state_display().lower(), left(b), b.name])
                table(rows, ["code", "where", "mac", "address", "type", "made", "state", "left", "name / comment"])
                print(f"{D}Give a binding made elsewhere an end: ehs binding adopt PLACE MAC --for 1d{X}")
            elif sub == "add":
                if len(words) < 2:
                    raise ValueError("ehs binding add PLACE MAC|IP [--type free|block|regular] [--for 2h | --until \"2026-12-25 18:00\"] "
                                     "[--from …] [--hours 08:00-17:00 --days mon-fri] [--name …] [--then remove|off]")
                d = when_args(device({"place": where(words[0])["key"], "kind": kinds[o["type"]], "name": o.get("name") or "",
                                      "at_end": "disable" if o.get("then") == "off" else "remove"}, words[1]))
                b = BS.create(d)
                said(b)
            elif sub == "adopt":
                if len(words) < 2 or not (o.get("dur") or o.get("until")):
                    raise ValueError("ehs binding adopt PLACE MAC|IP --for 1d | --until \"2026-12-25 18:00\" [--then remove|off]")
                p, who = where(words[0]), words[1].strip().upper()
                d = BS.read(p["key"])
                if not d["ok"]:
                    raise ValueError(d["error"])
                row = next((r for r in d["rows"] if who in ((r.get("mac") or "").upper(), r.get("address") or "")), None)
                if row is None:
                    raise ValueError(f"{p['name']} has no binding for {words[1]}.")
                b = BS.adopt(p["key"], row["id"], ends_at=o.get("until") and o["until"].replace(" ", "T", 1),
                             duration=o.get("dur"), at_end="disable" if o.get("then") == "off" else "remove")
                said(b)
            elif sub == "check":
                print(BS.tick())
            else:
                if not words:
                    raise ValueError(f"ehs binding {sub} CODE" + (" LENGTH (e.g. 1h, 1d)" if sub == "extend" else ""))
                b = rec(words[0])
                if sub == "end":
                    BS.end_now(b, reason="Ended in the terminal")
                elif sub == "extend":
                    BS.extend(b, words[1] if len(words) > 1 else (o.get("dur") or "1h"))
                elif sub == "pause":
                    BS.pause(b)
                elif sub == "resume":
                    BS.resume(b)
                elif sub == "forget":
                    BS.forget(b)
                    print("Deleted." if b.source == "ehs" else "Forgotten: it stays on the router, with no end.")
                    return
                b.refresh_from_db()
                said(b)
        except BS.BindingError as e:
            raise CommandError(str(e))

    def c_session(self, o):
        from apps.hotspot.models import Session
        from apps.hotspot.services.auth import close_session
        from apps.hotspot.views import human_bytes, human_secs
        if (o.get("sub") or "list") == "list":
            table([[s.label, s.ip, s.mac, human_secs(s.seconds), human_bytes(s.bytes_down + s.bytes_up), f"{s.down_kbps}k"]
                   for s in Session.objects.filter(status="active").select_related("voucher", "member")],
                  ["who", "ip", "mac", "time", "data", "speed"])
        else:
            s = Session.objects.get(status="active", ip=o["ip"]); close_session(s, "kicked via CLI"); print("Disconnected.")

    def c_top(self, o):
        from apps.hotspot.models import Session
        from apps.hotspot.views import human_bytes
        try:
            while True:
                rows = Session.objects.filter(status="active").order_by("-rate_down_bps")[:30]
                print("\033[2J\033[H" + f"{G}EasyHotSpot top{X} — {Session.objects.filter(status='active').count()} online  (Ctrl-C to quit)\n")
                table([[s.label, s.ip, f"{s.rate_down_bps / 1e6:.2f}", f"{s.rate_up_bps / 1e6:.2f}",
                        human_bytes(s.bytes_down + s.bytes_up), f"{s.down_kbps}k" + (" FUP" if s.throttled else "")] for s in rows],
                      ["who", "ip", "Mbps ↓", "Mbps ↑", "total", "limit"])
                time.sleep(o["interval"])
        except KeyboardInterrupt:
            print()

    # ----------------------------------------------------------- firewall
    def c_fw(self, o):
        from apps.firewall.models import AddressList, FirewallRule, PortForward
        sub = o.get("sub") or "list"
        if sub == "list":
            table([[r.position, "on" if r.enabled else "off", r.action, f"{r.src_zone or '*'}>{r.dst_zone or '*'}",
                    r.src or (r.src_list and "@" + r.src_list.name) or "", r.dst or "", f"{r.proto}:{r.dport}", r.comment]
                   for r in FirewallRule.objects.all()], ["#", "", "action", "zones", "src", "dst", "proto", "comment"])
            print()
            table([[f.ext_port, f.proto, f.to_ip, f.to_port, f.comment] for f in PortForward.objects.all()],
                  ["port", "proto", "to ip", "to port", "comment"])
        elif sub in ("block", "unblock"):
            al, _ = AddressList.objects.get_or_create(name="blocked", defaults={"description": "Blocked from CLI/UI"})
            entries = [e for e in al.entries.splitlines() if e.strip() and e.split("#")[0].strip() != o["address"]]
            if sub == "block":
                entries.append(f"{o['address']}  # {o['comment']}")
            al.entries = "\n".join(entries); al.full_clean(); al.save()
            for chain, field in (("forward", "src_list"), ("forward", "dst_list"), ("input", "src_list")):
                FirewallRule.objects.get_or_create(chain=chain, action="drop", **{field: al},
                                                   defaults={"position": 1, "comment": f"blocked list ({chain})"})
            print(f"{sub}ed {o['address']}. Run `ehs apply`.")
        elif sub == "forward":
            f = PortForward(ext_port=o["ext_port"], to_ip=o["to_ip"], to_port=o["to_port"], proto=o["proto"], comment="CLI")
            f.full_clean(); f.save(); print(f"{f} added. Run `ehs apply`.")

    # ------------------------------------------------------------ devices
    def c_device(self, o):
        from apps.devices.models import Device
        from apps.devices.services import discovery
        sub = o.get("sub") or "list"
        if sub == "list":
            table([[("%s●%s" % (G, X) if d.status == "up" else "%s●%s" % (R, X) if d.status == "down" else "○") + " " + d.name,
                    d.get_kind_display(), d.ip, d.mac, d.vendor, d.parent, d.latency_ms] for d in Device.objects.exclude(kind="client")],
                  ["device", "type", "ip", "mac", "vendor", "uplink", "ms"])
        elif sub == "scan":
            if o.get("cidr"):
                print(f"{len(discovery.active_sweep(o['cidr']))} hosts answered.")
            print(f"{discovery.passive_discovery()} new devices.")
        elif sub == "ping":
            d = Device.objects.get(name=o["name"]); print(discovery.ping(d.ip, count=4))

    def c_topology(self, o):
        from apps.devices.models import Device
        from apps.devices.services.discovery import gateway_device
        gw = gateway_device()
        kids = {}
        for d in Device.objects.exclude(kind__in=["client"]).exclude(pk=gw.pk):
            kids.setdefault(d.parent_id or gw.pk, []).append(d)

        def walk(d, prefix="", last=True):
            mark = {"up": G + "●" + X, "down": R + "●" + X, "warn": Y + "●" + X}.get(d.status, "○")
            lat = f" {D}{d.latency_ms:.0f}ms{X}" if d.latency_ms else ""
            print(f"{prefix}{'└── ' if last else '├── '}{mark} {d.name} {D}{d.ip or ''} {d.get_kind_display()}{X}{lat}")
            ch = kids.get(d.pk, [])
            for i, c in enumerate(ch):
                walk(c, prefix + ("    " if last else "│   "), i == len(ch) - 1)
        from apps.network.models import WanLink
        for w in WanLink.objects.all():
            print(f"{B}☁ {w.name}{X} ({w.iface}) {'up' if w.is_up else R + 'DOWN' + X}")
        print(f"{G}■ {gw.name}{X} (this box)")
        ch = kids.get(gw.pk, [])
        for i, c in enumerate(ch):
            walk(c, "", i == len(ch) - 1)

    # ------------------------------------------------------------- backup
    def c_backup(self, o):
        from apps.backup.models import BackupFile
        from apps.backup.services import backup_dir, create_backup, restore_backup
        sub = o.get("sub") or "list"
        if sub == "create":
            print(f"Created {backup_dir() / create_backup(note='CLI').filename}")
        elif sub == "list":
            table([[b.filename, b.created.strftime("%Y-%m-%d %H:%M"), b.kind, f"{b.size // 1024} KB"] for b in BackupFile.objects.all()],
                  ["file", "when", "type", "size"])
        else:
            path = o["file"] if "/" in o["file"] else str(backup_dir() / o["file"])
            if input(f"Restore {path}? This replaces the configuration. Type RESTORE: ") != "RESTORE":
                return
            meta = restore_backup(path, getpass.getpass("Passphrase (blank if none): ") or None)
            print(f"{G}Restored{X} backup from {meta.get('hostname')} {meta.get('created')}")

    def c_linux(self, o):
        """ehs linux TOOL ARGS — a Linux tool as root (the box's subscription decides; agent/shell.py the rules)."""
        from apps.core import rootshell as RS
        tool, args = o.get("tool"), list(o.get("tool_args") or [])
        if not tool or tool in ("-h", "--help", "list"):
            print(f"  Linux tools — {'included in this box' if RS.allows('tools') else 'need a TapTap subscription'}"
                  " (System › Modules). They look; they never change anything.\n")
            for name, text in RS.tools():
                print(f"  {name:<12} {text}")
            return
        if args[:1] in (["--help"], ["-h"]):
            print("  " + dict(RS.tools()).get(tool, "unknown tool — `linux` lists them"))
            return
        try:
            r = RS.run_tool(tool, args, o.get("web_user") or "")
        except RS.NotIncluded as e:
            raise CommandError(str(e))
        print(r.get("output", "").rstrip("\n"))
        if r.get("rc") not in (0, None):
            print(f"  (exit {r['rc']})")

    def c_root(self, o):
        """ehs root — a recorded root shell after the password is typed again."""
        import getpass

        from apps.core import rootshell as RS
        from apps.core.models import audit
        try:
            RS.need("root")
        except RS.NotIncluded as e:
            raise CommandError(str(e))
        web_user = o.get("web_user") or ""
        username = web_user or input("  Admin username: ").strip()
        ok, user = RS.check_admin_password(username, getpass.getpass(f"  Password for {username} (again, for root): "))
        if not ok:
            raise CommandError("Wrong password — or not an administrator.")
        via = "web" if web_user else RS.via()
        audit(user, "terminal.root", None, via=via)
        try:
            RS.open_root(username, via)
        except ValueError as e:
            raise CommandError(str(e))
        print("  Root shell closed.")

    def c_diag(self, o):
        from agent import client as agent
        print(agent.call("diag", kind=o["kind"], target=o["target"], iface=o.get("iface"), timeout=90)["output"])

    def c_report(self, o):
        import datetime
        from apps.billing.tasks import day_summary
        day = datetime.date.fromisoformat(o["day"]) if o.get("day") else None
        print(json.dumps(day_summary(day), indent=2, default=str))

    # ------------------------------------------------------------- security
    def c_security(self, o):
        from apps.security.models import SEV_NAME, BlockedHost, Finding, Incident, SecuritySettings
        from apps.security.services import analytics, posture
        from apps.security.services.response import BlockRefused, block, unblock
        sub, arg = o.get("sub") or "status", o.get("arg")
        sevc = {1: R, 2: R, 3: Y, 4: B, 5: D}
        if sub == "status":
            ov, st = analytics.overview(o["hours"]), analytics.ids_status()
            ss = SecuritySettings.get()
            print(f"{B}EasyHotSpot Shield{X}  engine {st['mode'].upper()} ({st.get('service')}) · "
                  f"{st.get('rules') or 0} rules · policy {ss.policy}")
            print(f"Security score {ov['posture_score']}/100 ({ov['posture_grade']}) · {ov['open_findings']} to fix")
            print(f"Last {o['hours']} h: {ov['events']} events " +
                  " ".join(f"{k.lower()}={v}" for k, v in ov['by_severity'].items() if v) +
                  f" · {ov['open_incidents']} open incidents · blocked {ov['blocked_now']} · paused {ov['quarantined_now']}")
            rows = [[a["ip"], a["who"], a["worst"], a["events"], "yes" if a["blocked"] else ""]
                    for a in analytics.top_attackers(o["hours"], 8)]
            if rows:
                print(table(rows, ["attacker", "who", "worst", "events", "blocked"]))
        elif sub in ("events", "tail"):
            seen = set()
            while True:
                evs = list(analytics.search(arg or "", None, None, None, o["hours"], 40))[::-1]
                for e in evs:
                    if e.pk in seen:
                        continue
                    seen.add(e.pk)
                    print(f"{e.ts:%d %b %H:%M:%S} {sevc.get(e.severity, '')}{SEV_NAME[e.severity]:<8}{X} "
                          f"{(e.src_ip or ''):>15} → {(e.dst_ip or ''):<15} {e.signature}{' ×' + str(e.count) if e.count > 1 else ''}")
                if sub != "tail":
                    break
                time.sleep(3)
        elif sub == "incidents":
            print(table([[str(i.pk)[:8], SEV_NAME[i.severity], i.get_status_display(), i.event_count, i.title[:70]]
                         for i in Incident.objects.exclude(status__in=["resolved", "false_positive"])[:30]],
                        ["id", "severity", "status", "events", "title"]))
        elif sub == "block":
            try:
                b = block(arg, o["reason"], by="manual", minutes=o["minutes"])
                print(f"{G}{b.get_kind_display()}{X}: {b.ip} until {b.until:%d %b %H:%M}")
            except BlockRefused as e:
                raise ValueError(str(e))
        elif sub == "unblock":
            if arg in ("all", "auto", "scans"):
                from apps.security.models import BlockedHost
                q = BlockedHost.objects.filter(active=True)
                if arg != "all":
                    q = q.filter(by="auto")
                if arg == "scans":
                    q = q.filter(reason__contains="Port scan")
                print(f"released {sum(unblock(b) for b in list(q))}")
            else:
                print(f"released {unblock(arg)}")
        elif sub == "blocked":
            print(table([[b.ip, b.kind, b.by, b.until and f"{b.until:%d %b %H:%M}", b.reason[:60]]
                         for b in BlockedHost.objects.filter(active=True)], ["ip", "kind", "by", "until", "reason"]))
        elif sub == "posture":
            s = posture.scan()
            print(f"Security score {s}/100 ({posture.grade(s)})")
            print(table([[f.key, SEV_NAME[f.severity], f.title[:70], "auto" if f.auto_fix else f.fix_url]
                         for f in Finding.objects.filter(status="open")], ["key", "severity", "finding", "fix"]))
        elif sub == "fix":
            print(posture.fix(arg, by="terminal"))
        elif sub == "rules":
            from apps.security.tasks import update_rules
            print("Updating threat rules (needs internet)…")
            r = update_rules()
            print(f"{G if r.get('ok') else R}{r.get('rules', 0)} rules{X}")
        elif sub == "ids":
            ss = SecuritySettings.get()
            ss.mode = arg if arg in ("off", "ids", "ips") else "ids"
            ss.save()
            print(f"Engine mode {ss.mode} — applying…")
            self.c_apply({"no_safe": False})
        elif sub == "malware":
            self._malware(arg or "status", o.get("more") or [])
        else:
            raise ValueError("ehs security status|events|tail|incidents|block IP|unblock IP|blocked|posture|fix KEY|rules|"
                             "ids off|ids|ips|malware …")

    def _malware(self, what, more):
        """ehs security malware …: the virus engine, the quarantine, the ransomware shield, the box itself."""
        from apps.security.models import SEV_NAME, IntegrityItem, MalwareSettings, Quarantine, RansomwareAlarm
        from apps.security.services import antimalware as av
        from apps.security.services import integrity, ransomware
        from apps.security import tasks as T
        who = "terminal"
        one = more[0] if more else ""

        def pick(model, short):
            if not short:
                raise ValueError("Which one? Give the first characters of its id.")
            x = [m for m in model.objects.all()[:2000] if str(m.pk).startswith(short.lower())]
            if len(x) != 1:
                raise ValueError(f"{len(x)} match {short!r}.")
            return x[0]
        s = MalwareSettings.get()
        if what == "status":
            e = av.engine_status(refresh=True)
            print(f"{B}Malware protection{X}")
            print(f"virus engine   {G + 'on' + X if e['ready'] else (Y + 'installed, not answering' + X if e.get('installed') else R + 'not installed' + X + ' (files checked by type)')}"
                  + (f"  ClamAV {e.get('version')} · signatures {e.get('signatures')} {e.get('signatures_date', '')}" if e.get("installed") else ""))
            print(f"uploads        {'checked' if s.scan_uploads else 'not checked'}{' · risky files refused in shared folders' if s.block_risky else ''}")
            r = s.last_rescan or {}
            print(f"weekly rescan  {'on' if s.weekly_rescan else 'off'}" + (f" · {r.get('scanned', 0)}/{r.get('total', '?')} this round" if r else ""))
            held = Quarantine.objects.filter(status="held").count()
            print(f"quarantine     {R if held else G}{held} held{X}")
            fr = RansomwareAlarm.objects.filter(frozen=True, released_at=None).count()
            print(f"ransomware     {'watching' if s.ransomware else 'off'} · {s.ransom_threshold} signs in {s.ransom_window_min} min"
                  f" · {R if fr else G}{fr} frozen{X} · versions kept {s.safe_days} days")
            op = IntegrityItem.objects.exclude(state="ok").count()
            print(f"the box        {IntegrityItem.objects.count()} watched · {Y if op else G}{op} to check{X}"
                  + (f" · last check {s.last_hunt_at:%d %b %H:%M}" if s.last_hunt_at else ""))
        elif what == "install":
            print("Installing ClamAV and its signatures (a few minutes)…")
            r = T.av_install()
            print(f"{G}done{X}" if r.get("installed") or r.get("daemon") else f"{R}{r.get('error', r)}{X}")
        elif what == "update":
            r = T.av_update()
            print(f"{G}signatures updated{X}" if r.get("ok") else f"{R}{r.get('error')}{X}")
        elif what == "scan":
            print("Scanning the box's own folders…")
            r = integrity.system_scan()
            print(f"{R if r['found'] else G}{r['found']} found{X} in {', '.join(r['scanned'])} {r.get('error', '')}")
        elif what == "rescan":
            r = av.rescan(budget=int(one or 3600), force=True)
            print(r.get("skipped") or f"{r['scanned']} scanned, {r['found']} infected" + ("" if r["finished"] else " (goes on tonight)"))
        elif what == "hunt":
            r = integrity.hunt()
            print(f"{'learnt the box' if r['first'] else str(r['new']) + ' new'} · {r['open']} to check · {r['procs']} suspicious program(s)")
            what = "findings"
        if what == "held":
            print(table([[str(q.pk)[:8], q.get_where_display(), q.signature[:40], q.name[:40],
                          q.user.get_username() if q.user_id else "", f"{q.created:%d %b %H:%M}"]
                         for q in Quarantine.objects.filter(status="held").select_related("user")[:60]],
                        ["id", "where", "found", "file", "from", "when"]))
        elif what in ("release", "delete"):
            q = pick(Quarantine, one)
            (av.release if what == "release" else av.delete)(q, who)
            print(f"{G}{q.name}: {what}d{X}")
        elif what == "frozen":
            print(table([[str(a.pk)[:8], a.who, a.hits, "yes" if a.frozen else "", f"{a.first_at:%d %b %H:%M}",
                          (a.reasons[-1]["why"] if a.reasons else "")[:50]]
                         for a in RansomwareAlarm.objects.filter(released_at=None)[:30]],
                        ["id", "who", "signs", "frozen", "since", "last sign"]))
        elif what == "unfreeze":
            a = pick(RansomwareAlarm, one)
            ransomware.unfreeze(a, who)
            print(f"{G}{a.who} can save again{X}")
        elif what == "rollback":
            from django.contrib.auth import get_user_model
            a = pick(RansomwareAlarm, one)
            admin = get_user_model().objects.filter(is_superuser=True).order_by("pk").first()
            r = ransomware.rollback(a, admin)
            print(f"{G}{r['restored']} restored · {r['untrashed']} back from the trash · {r['trashed']} to the trash{X}")
        elif what == "freeze":
            from django.contrib.auth import get_user_model
            u = get_user_model().objects.get(username=one)
            ransomware.freeze(u, who)
            print(f"{Y}{u.username} frozen on the file server{X}")
        elif what == "findings":
            print(table([[str(i.pk)[:8], SEV_NAME[i.severity], i.get_state_display(), integrity.TITLES.get(i.kind, i.kind),
                          i.path[:60], i.why[:40]] for i in IntegrityItem.objects.exclude(state="ok")[:60]],
                        ["id", "severity", "state", "what", "path", "why"]))
        elif what == "accept":
            it = pick(IntegrityItem, one)
            integrity.accept(it, who)
            print(f"{G}{it.path} is expected now{X}")
        elif what == "test":
            from apps.security.views_malware import self_test
            for ok, label, detail in self_test():
                print(f"{G + '✓' if ok else R + '✗'}{X} {label}  {D}{detail}{X}")
        elif what not in ("status", "install", "update", "scan", "rescan", "hunt"):
            raise ValueError("ehs security malware status|install|update|scan|rescan|hunt|held|release ID|delete ID|"
                             "frozen|unfreeze ID|rollback ID|freeze USER|findings|accept ID|test")

    def c_sos(self, o):
        """ehs sos …: the community emergency from the console — also when the web pages are down."""
        from django.utils import timezone as tz

        from apps.panic.models import Alert, SosDevice, VoiceNote
        from apps.panic.services import core as sos
        from apps.panic.services import voice as sosvoice
        sub, args = o.get("sub") or "status", o.get("arg") or []

        class Console:                                    # who sent it, for the record
            pk = None

            def get_full_name(self):
                return "Console"

            def get_username(self):
                return "console"
        me = Console()

        def pick(short):
            x = [a for a in Alert.objects.filter(status__in=("active", "handled"))[:200] if str(a.pk).startswith(short.lower())]
            if len(x) != 1:
                raise ValueError(f"{len(x)} open alerts match {short!r}.")
            return x[0]
        if sub == "status":
            li = sos.listening()
            act = Alert.objects.filter(status__in=("active", "handled"))
            print(f"{B}Community emergency{X}  {li['total']} phone(s) listening · {li['responders']} responder(s)"
                  f" · {SosDevice.objects.count()} known")
            for n in li["by_network"]:
                print(f"  {n['network_name'] or 'other':<20} {n['n']}")
            if not act.exists():
                print(f"{G}All quiet.{X}")
            for a in act:
                c = {k: a.replies.filter(kind=k).count() for k in ("coming", "safe", "need")}
                print(f"{R if a.level == 'emergency' else Y}{a.icon} {a.title}{X}  {D}{str(a.pk)[:8]}{X}  {a.where() or '—'}"
                      f"  {tz.localtime(a.created):%H:%M}  coming {c['coming']} · safe {c['safe']} · need {c['need']}"
                      + (f"  ☎ {a.phone}" if a.phone else ""))
        elif sub in ("alert", "warn", "info"):
            if not args:
                raise ValueError('ehs sos alert "TITLE" [TEXT]')
            a = sos.official(me, args[0], " ".join(args[1:]), level={"alert": "emergency", "warn": "warning"}.get(sub, "info"))
            Alert.objects.filter(pk=a.pk).update(source="terminal")
            print(f"{G}sent to every phone{X}: {a.title}")
        elif sub == "drill":
            sos.official(me, " ".join(args) or "Emergency drill", "This is a practice.", level="drill")
            print(f"{G}drill sent{X}")
        elif sub in ("safe?", "checkin", "safe"):
            sos.checkin(me, " ".join(args))
            print(f"{G}every phone is asked: are you safe?{X}")
        elif sub == "clear":
            sos.official(me, "All clear", " ".join(args) or "The emergency is over.", level="info", kind="clear")
            print(f"{G}all clear — every open alert is closed{X}")
        elif sub == "close" and args:
            a = pick(args[0])
            sos.end(a, "console", args[1] if len(args) > 1 and args[1] in ("handled", "false") else "ended")
            print(f"{G}closed{X}: {a.title}")
        elif sub == "phones":
            print(table([[d.label(), d.phone, d.network_name, "responder" if d.responder else "", "blocked" if d.blocked else "",
                          "now" if d.online else f"{tz.localtime(d.last_seen):%d %b %H:%M}"]
                         for d in SosDevice.objects.all()[:80]], ["phone", "number", "network", "", "", "seen"]))
        elif sub == "voice":
            print(table([[v.sender, f"{v.seconds}s", f"{tz.localtime(v.created):%H:%M}",
                          f"{max(0, int((v.expires_at - tz.now()).total_seconds() // 3600))} h left"]
                         for v in VoiceNote.objects.filter(expires_at__gt=tz.now())[:60]], ["from", "length", "sent", "deleted in"]))
        elif sub == "purge":
            r = sosvoice.purge()
            print(f"{r['voice']} voice note(s) deleted, {r['spots']} exact spot(s) forgotten")
        elif sub == "app":                                # the Android app phones download from the box
            from apps.panic.services import app as sosapp
            what = args[0] if args else "status"
            if what in ("fetch", "update"):
                try:
                    cur, changed = sosapp.fetch(force="force" in args[1:])
                except sosapp.AppError as e:
                    raise ValueError(str(e)) from None
                print(f"{G}{'downloaded' if changed else 'already the newest'}{X}: "
                      f"{cur.get('version') or cur['sha256'][:12]} · {cur['mb']} MB")
            elif what == "remove":
                sosapp.remove()
                print(f"{G}the app is off the box{X} — phones use the web app (/sos/)")
            elif what == "status":
                a = sosapp.info()
                if not a.get("present"):
                    print(f"{Y}No SOS app on the box{X} — ehs sos app fetch (GitHub) or upload it on Emergency › Settings")
                else:
                    build = f" (build {a['build']})" if a.get("build") else ""
                    print(f"{B}EHS SOS app{X}  {a.get('version') or '?'}{build} · {a['mb']} MB · {a['source']} · "
                          f"{a['at'][:16].replace('T', ' ')}")
                    print(f"  {sosapp.apk_path()}\n  sha256 {a['sha256'] or '?'}")
            else:
                raise ValueError("ehs sos app [status | fetch [force] | remove]")
        else:
            raise ValueError('ehs sos status | alert "TITLE" [TEXT] | warn "TITLE" | drill | safe? | clear | close ID | '
                             "phones | voice | purge | app [fetch|remove]")

    def c_git_serve(self, o):
        """Run by sshd for a Git key: only git's transfer programs, with the key owner's rights."""
        import os
        from apps.forge.services.sshgit import serve
        sys.stdout.flush()
        rc = serve(o["keyid"], os.environ.get("SSH_ORIGINAL_COMMAND", ""), os.environ.get("SSH_CONNECTION", ""))
        sys.stderr.flush()
        os._exit(rc)

    def c_git(self, o):
        from django.contrib.auth import get_user_model

        from apps.forge.models import ForgeSettings, Repo, SshKey
        from apps.forge.services import sshgit, trust
        sub, args = o.get("sub") or "repos", o.get("arg") or []
        s = ForgeSettings.get()
        if sub == "repos":
            print(table([[r.name, r.default_branch, "public" if r.public else "", f"{r.last_push:%d %b %H:%M}" if r.last_push else "",
                          r.description[:50]] for r in Repo.objects.all()], ["repository", "branch", "", "last push", "about"]))
        elif sub == "ssh":
            what = (args[0] if args else "status").lower()
            if what in ("on", "off"):
                print(("Turning Git over SSH on…" if what == "on" else "Turning Git over SSH off…"))
                sshgit.enable(what == "on")
            st = sshgit.status(refresh=True)
            print(f"Git over SSH  {G + 'on' + X if st.get('enabled') and st.get('effective') else (Y + 'set up, not active' + X if st.get('enabled') else D + 'off' + X)}"
                  f"  user {st.get('user', s.ssh_user)} · port {', '.join(str(p) for p in st.get('ports') or [22])} · {st.get('keys', 0)} key(s)")
            if st.get("blocked"):
                print(f"{R}  sshd shuts it out: {st['blocked']}{X}")
            for h in st.get("host_keys") or []:
                print(f"  host key {h['type']:<8} {h['fingerprint']}")
        elif sub == "keys":
            q = SshKey.objects.select_related("user", "repo")
            if args:
                q = q.filter(user__username=args[0])
            print(table([[k.user.get_username() if k.user_id else f"deploy: {k.repo.name}" + (" (push)" if k.write else ""),
                          k.name, sshgit.TYPES.get(k.kind, k.kind), k.fingerprint,
                          f"{k.last_used:%d %b %H:%M}" if k.last_used else "never"] for k in q],
                        ["who", "name", "type", "fingerprint", "last used"]))
        elif sub == "key" and len(args) >= 3 and args[0] == "add":
            u = get_user_model().objects.get(username=args[1])
            k = sshgit.add(u, " ".join(args[2:]))
            print(f"{G}added{X} {k.name} {k.fingerprint}")
        elif sub == "key" and len(args) == 2 and args[0] in ("rm", "remove", "delete"):
            k = SshKey.objects.filter(fingerprint=args[1]).first() or SshKey.objects.filter(keyid=args[1]).first()
            if k is None:
                raise ValueError("No such key.")
            sshgit.remove(k)
            print(f"{G}removed{X} {k.fingerprint}")
        elif sub == "connect":
            st = sshgit.status()
            name = args[0] if args else (Repo.objects.values_list("name", flat=True).first() or "name")
            port = s.ssh_public_port or (st.get("ports") or [22])[0]
            print(f"{B}Clone {name}{X}")
            for a in sshgit.addresses():
                print(f"  {a['label']:<36} {sshgit.ssh_url(name, a['host'], s.ssh_user, port) if s.ssh_enabled else ''}"
                      f"{'  ' if s.ssh_enabled else ''}https://{a['host']}/git/{name}.git"
                      + (f"  {D}({a['note']}){X}" if a.get("note") else ""))
            known = [c for a in sshgit.addresses() for c in trust.commands(a["host"])]
            if known:
                print(f"{B}Once on each computer, so git knows this box{X}")
                print("\n".join(f"  {c}" for c in known))
            print(f"{D}Editors and the tunnel for this computer: the web page Code › Connect & editors.{X}")
        else:
            raise ValueError("ehs git repos | ssh [status|on|off] | keys [USER] | key add USER KEY | key rm FINGERPRINT | "
                             "connect [REPO]")

    def _ai_local(self, args):
        """ehs ai local …: the box's own AI engine (Ollama, sealed from the internet)."""
        from agent import client as agent
        from apps.ai import local as L
        from apps.ai.models import AiSettings
        s = AiSettings.get()
        what = (args[0] if args else "status").lower()
        name = args[1] if len(args) > 1 else ""
        if what == "status":
            st = L.status()
            hw = L.hardware()
            chat, emb, why = L.recommend(hw)
            print(f"engine     {G + 'running ' + st['version_live'] + X if st['version_live'] else (Y + 'installed, off' + X if st.get('installed') else R + 'not installed' + X)}"
                  + (f"  {G}sealed{X} (127.0.0.1 only)" if st.get("sealed") else f"  {Y}online for a download{X}"))
            print(f"answers    {s.local_chat_model or '—'}\nsearch     {s.local_embed_model or '—'}\n"
                  f"private    {'everything stays in the box' if s.local_only else 'cloud provider allowed for the assistant'}")
            print(f"this box   {hw['ram_gb']} GB, {hw['cores']} cores — fits {chat} + {emb} ({why})")
            p = st.get("pull")
            if p and p.get("state") not in ("success",):
                print(f"download   {p['name']}: {p.get('state')} {p.get('pct') or 0}% {p.get('error', '')}")
        elif what == "install":
            threads, mem = L.limits()
            agent.call("localai_install", threads=threads, memory_mb=mem, timeout=2000)
            chat, emb, _ = L.recommend()
            AiSettings.objects.filter(pk=s.pk).update(local_chat_model=chat, local_embed_model=emb)
            print(f"downloading {chat} and {emb}, one after the other…")
            if L.pull_all([chat, emb]) == "queued":
                print(f"{Y}another download is running: these follow it (ehs ai local status){X}")
            else:
                print(f"{G}Ready{X}: {chat} answers, {emb} searches. Sealed from the internet.")
        elif what in ("on", "off"):
            agent.call("localai_service", on=what == "on", timeout=120)
            print(f"local AI engine {what}")
        elif what == "models":
            table([[m["name"], f"{m['size'] / 1e9:.1f} GB", m.get("params", ""),
                    "answers" if m["name"] == s.local_chat_model else ("search" if m["name"] == s.local_embed_model else "")]
                   for m in L.models()], ["model", "size", "params", "used for"])
        elif what == "pull":
            print(f"downloading {name} (the engine is online only for this)…")
            print(f"{Y}another download is running: this one follows it{X}" if L.pull_all([name]) == "queued"
                  else f"{G}done{X}")
        elif what in ("use", "embed"):
            field = "local_chat_model" if what == "use" else "local_embed_model"
            old = s.local_chat_model
            AiSettings.objects.filter(pk=s.pk).update(**{field: name})
            if what == "use":
                from apps.ai import way
                way.sync(AiSettings.get(), old)
            print(f"{name} now {'answers' if what == 'use' else 'builds the search index'}")
        elif what == "rm":
            L.remove(name)
            print(f"{name} removed")
        elif what == "private":
            AiSettings.objects.filter(pk=s.pk).update(local_only=(name == "on"), enabled=True if name == "on" else s.enabled)
            print("everything stays in the box" if name == "on" else "the assistant may use its cloud provider again")
        else:
            raise ValueError("ehs ai local status|install|on|off|models|pull NAME|use NAME|embed NAME|rm NAME|private on|off")

    def _ai_way(self, args):
        """ehs ai way [docs] [outside|box|only|advice|patience SECONDS]: which AI goes first."""
        from apps.ai import way
        from apps.ai.models import AiSettings
        args = [a.lower() for a in args]
        what = "docs" if args[:1] == ["docs"] else "all"
        args = args[1:] if what == "docs" else args
        if not args or args[0] == "advice":
            d = way.advice()
            if not args:
                print(way.said(AiSettings.get()))
            print(f"{d['title']} {d['text']}")
            for h in d["hints"]:
                print(f"  - {h}")
            return
        if args[0] == "patience":
            n = int(args[1]) if len(args) > 1 and args[1].isdigit() else -1
            if not 0 <= n <= 7200:
                raise ValueError("ehs ai way patience SECONDS (0: as long as the box likes)")
            AiSettings.objects.filter(pk=AiSettings.get().pk).update(patience=n)
            print(f"the box may take {way.wait_words(n) if n else 'as long as it likes'} when it goes first")
            return
        if args[0] not in way.NAMES:
            raise ValueError("ehs ai way [docs] outside|box|only · ehs ai way advice · ehs ai way patience SECONDS")
        if way.risky(AiSettings.get(), what, args[0]) and "yes" not in args:
            print(way.warn(AiSettings.get(), what, args[0]))
            if input("Open it? [y/N] ").strip().lower() not in ("y", "yes"):
                return
        print(way.done(way.choose(what, args[0]), what, args[0]))

    def _ai_job(self, kind, title, params):
        """Run a box AI job here and print it as it is written."""
        from django.contrib.auth import get_user_model

        from apps.ai import docs as ai_docs
        from apps.ai.models import AiJob
        user = get_user_model().objects.filter(is_superuser=True).order_by("pk").first()
        job = AiJob.objects.create(user=user, kind=kind, title=title[:200], params=params, task=params.get("task", ""))
        ai_docs.run(str(job.pk))
        job.refresh_from_db()
        if job.status == "failed":
            raise ValueError(job.error)
        print(job.result)
        for src in job.sources:
            print(f"{D}[{src['n']}] {src['title']}  {src['url']}{X}")

    def c_ai(self, o):
        from apps.ai import services
        from apps.ai.models import ActionProposal, Conversation, Mission
        sub, args = o.get("sub") or "ask", o.get("arg") or []
        if sub == "local":
            return self._ai_local(args)
        if sub == "way":
            return self._ai_way(args)
        if sub == "index":
            from apps.ai import knowledge as K
            r = K.index(budget=3600)
            st = K.stats()
            print(f"read {r['read']} new or changed, {r['same']} unchanged, {r['gone']} gone — {st['docs']} things, "
                  f"{st['chunks']} pieces ({st['with_vectors']} with meaning)")
            return
        if sub == "box":
            q = " ".join(args).strip() or input("Ask your box: ")
            return self._ai_job("ask", q, {"question": q})
        if sub in ("summarize", "summarise"):
            if not args:
                raise ValueError("ehs ai summarize FILE-ID")
            return self._ai_job("doc", "Summary", {"task": "summary", "file": args[0]})
        if sub == "ask":
            from django.contrib.auth import get_user_model
            q = " ".join(args).strip() or input("Ask: ")
            services.settings_ready()
            from apps.ai.models import Message
            conv = Conversation.objects.create(title=q[:80], user=get_user_model().objects.filter(is_superuser=True).first())
            Message.objects.create(conversation=conv, role="user", content=q)
            print(f"{D}thinking…{X}")
            text = services.run_turn(conv)
            print(text)
            for p in ActionProposal.objects.filter(conversation=conv, status="pending"):
                print(f"{Y}needs approval{X} [{str(p.pk)[:8]}] {p.summary}   → ehs ai approve {str(p.pk)[:8]}")
        elif sub == "missions":
            print(table([[m.name, m.schedule, m.last_status, m.last_run_at and f"{m.last_run_at:%d %b %H:%M}",
                          (m.last_headline or "")[:60]] for m in Mission.objects.all()],
                        ["mission", "schedule", "status", "last run", "headline"]))
        elif sub == "run":
            m = Mission.objects.filter(name__iexact=" ".join(args)).first() or Mission.objects.filter(
                name__icontains=" ".join(args)).first()
            if not m:
                raise ValueError("no such mission")
            run = services.run_mission(m, triggered_by="terminal")
            print(f"STATUS {run.status.upper()} — {run.headline}\n\n{run.report}")
        elif sub == "approvals":
            print(table([[str(p.pk)[:8], p.risk, p.summary[:80]] for p in ActionProposal.objects.filter(status="pending")],
                        ["id", "risk", "action"]))
        elif sub in ("approve", "reject"):
            p = next((x for x in ActionProposal.objects.filter(status="pending") if str(x.pk).startswith(args[0])), None)
            if not p:
                raise ValueError("no such pending proposal")
            (services.approve if sub == "approve" else services.reject)(p, "terminal")
            print(f"{p.summary}: {p.get_status_display()} {p.result[:200]}")
        elif sub == "test":
            print(services.test_connection())
        else:
            raise ValueError("ehs ai ask \"…\" | way | missions | run NAME | approvals | approve ID | reject ID | test")

    def _heal_routers(self, sub, arg, more, o):
        """ehs heal routers | router NAME now|in MIN|postpone MIN|cancel|approve | sequence ORDER NAME|all."""
        import datetime as _dt

        from apps.healing import routers as RT
        from apps.mikrotik.models import MikroTik
        at = lambda ts: _dt.datetime.fromtimestamp(ts).strftime("%d %b %H:%M")      # noqa: E731

        def find(name):
            mt = MikroTik.objects.filter(name__iexact=name or "").first() or \
                MikroTik.objects.filter(router_q(name or "", names=False)).first()
            if mt is None:
                raise ValueError(f"no router called {name!r} — ehs heal routers lists them")
            return mt
        if sub == "routers":
            ov = RT.overview()
            print(ov["verdict"]["text"])
            rows = []
            for r in ov["routers"]:
                mt, p, need = r["mt"], r["pending"], r["need"]
                state = (f"{R}restarting{X}" if r["rebooting"] else f"{R}restart {at(p['at'])}{X}" if p else
                         f"{Y}needs a restart ({need['level']}){X}" if need else f"{Y}look: {', '.join(r['alerts'])}{X}"
                         if r["alerts"] else f"{G}well{X}" if mt.status == "online" else f"{R}{mt.status}{X}")
                rows.append([mt.name, mt.host, f"{mt.cpu} %", f"{mt.mem} %", mt.hotspot_users, state, r["rh"].mode,
                             "yes" if r["can"] else "no" if r["can"] is False else "?"])
            table(rows, ["router", "address", "cpu", "memory", "on it", "state", "mode", "may restart"])
            for r in ov["routers"]:
                for x in (r["need"] or {}).get("reasons", []) + r["alert_info"]:
                    print(f"   {r['mt'].name}: {x['title']}")
            return
        if sub == "router":
            mt, what = find(arg), (more[0] if more else "")
            mins = int(more[1]) if len(more) > 1 and more[1].isdigit() else None
            if what not in ("now", "in", "postpone", "cancel", "resume", "approve"):
                raise ValueError("ehs heal router NAME now | in MIN | postpone MIN | cancel | resume | approve")
            if what == "now" and not o.get("yes") and not input(
                    f"Restart {mt.name} now? Customers on it lose the connection for a minute or two. (y/N) "
            ).strip().lower().startswith("y"):
                print("Not restarted.")
                return
            RT.action(mt, what, minutes=mins or (5 if what == "in" else 60))
            print({"now": f"{mt.name} is restarting.", "in": f"{mt.name} restarts in {mins or 5} min.",
                   "postpone": "Postponed.", "cancel": "Cancelled (no automatic restart of it for 6 hours).",
                   "resume": "Allowed again.", "approve": "Approved."}[what])
            return
        order = {"box-first": "box_first", "router-first": "router_first"}.get(arg or "")
        if not order or not more:
            raise ValueError("ehs heal sequence box-first|router-first NAME|all")
        rts = list(MikroTik.objects.filter(enabled=True)) if more[0] == "all" else [find(more[0])]
        RT.sequence(order, rts, minutes=1)
        names = ", ".join(m.name for m in rts)
        print(f"In sequence: {'the box, then ' + names if order == 'box_first' else names + ', then the box'} — "
              "the second as soon as the first is back.")

    def c_heal(self, o):
        import datetime as _dt
        from apps.healing import services as H
        from apps.healing.models import HealSettings
        sub, arg = o.get("sub") or "status", o.get("arg")
        s = HealSettings.get()
        at = lambda ts: _dt.datetime.fromtimestamp(ts).strftime("%d %b %H:%M")      # noqa: E731
        if sub in ("routers", "router", "sequence"):
            return self._heal_routers(sub, arg, o.get("more") or [], o)
        if sub in ("mode", "gap"):
            if sub == "mode":
                if arg not in dict(HealSettings.MODES):
                    raise ValueError("ehs heal mode auto | ask | services | off")
                s.mode = arg
            else:
                if not arg or not arg.isdigit() or int(arg) not in dict(HealSettings.GAPS):
                    raise ValueError("ehs heal gap " + " | ".join(str(h) for h, _ in HealSettings.GAPS))
                s.gap_hours = int(arg)
            s.save()
            H.push(s)
            print(f"Self-healing: {s.get_mode_display()} · at most one automatic restart every {s.gap_hours} h")
            return
        if sub == "now":
            if not o.get("yes") and not input("Restart the box now? Customers lose the connection for about two "
                                              "minutes. (y/N) ").strip().lower().startswith("y"):
                print("Not restarted.")
                return
            H.action("restart_now")
            print("Restarting the box…")
            return
        if sub in ("in", "postpone", "cancel", "resume", "approve"):
            name = {"in": "restart_at"}.get(sub, sub)
            st = H.action(name, minutes=int(arg) if arg and arg.isdigit() else 60)
            p = st.get("pending")
            print(f"{sub.capitalize()}: " + (f"restart at {at(p['at'])} — {p.get('why') or 'by hand'}" if p else "no restart planned"))
            return
        st = H.status(fresh=True)
        if st.get("error"):
            raise ValueError(f"the agent doesn't answer: {st['error']}")
        if sub == "services":
            table([[u, d.get("name", ""), d.get("state", ""), (f"{R}won't start{X}" if d.get("gave_up") else
                                                               f"{Y}stopped{X}" if d.get("down_since") else
                                                               f"{G}ok{X}" if d.get("state") == "active" else "—"),
                    d.get("healed") or ""] for u, d in sorted((st.get("units") or {}).items())],
                  ["service", "what", "state", "", "put back"])
            return
        if sub != "status":
            raise ValueError("ehs heal status | services | now | in MIN | postpone MIN | cancel | resume | approve | "
                             "mode M | gap H")
        up = st.get("uptime") or 0
        print(f"Mode      : {s.get_mode_display()} · at most one automatic restart every {s.gap_hours} h")
        print(f"Up for    : {up // 86400} d {up % 86400 // 3600} h {up % 3600 // 60} min"
              + (f" · last restart {at(st['last_restart']['at'])} ({st['last_restart'].get('why') or 'by hand'})"
                 if st.get("last_restart") else ""))
        p, need = st.get("pending"), st.get("need")
        if p:
            print(f"{R}Restart   : {at(p['at'])} — {p.get('why') or p.get('kind')}{X}  (ehs heal postpone 60 | cancel)")
        elif need:
            print(f"{Y}Needs a restart ({need['level']}):{X}")
            for r in need.get("reasons", []):
                print(f"   • {r['title']}")
            if s.mode == "auto" and (st.get("earliest") or 0) > (st.get("now") or 0):
                print(f"   not before {at(st['earliest'])} ({s.gap_hours} h after the last start)")
        else:
            print(f"{G}All good — nothing to fix{X}")
        for e in (st.get("log") or [])[-8:]:
            print(f"   {at(e['at'])}  {e['title']}")

    def c_update(self, o):
        import time as _t
        from apps.updates import services as U
        from apps.updates.models import Release, UpdateRun, UpdateSettings
        sub, arg = o.get("sub") or "status", o.get("arg")
        st = U.sync_status()
        s = UpdateSettings.get()
        rel = Release.objects.exclude(status__in=["superseded", "installed"]).order_by("-created").first()
        if sub == "status":
            cur = U.installed()
            print(f"Installed : {(cur.get('sha') or 'unknown')[:10]}  (v{__import__('django.conf').conf.settings.VERSION})")
            src = U.source()
            where = (f"developer source github.com/{src['repo']} · {src['branch']}" if src["developer"]
                     else "official EasyHotSpot updates (built in)")
            print(f"Source    : {where} · mode {s.mode} · maintenance {s.window:%H:%M}")
            print(f"Checked   : {s.last_check:%d %b %H:%M}" if s.last_check else "Checked   : never")
            if s.last_error:
                print(f"{R}Problem   : {s.last_error}{X}")
            if rel:
                print(f"Newest    : {rel.short} {rel.title} — {rel.get_status_display()}"
                      + (f" · {rel.get_urgency_display()}" if rel.urgent else "")
                      + (f" · installs {U.next_window(s):%d %b %H:%M}" if rel.status == "staged" and s.mode == "auto" else ""))
            else:
                print(f"{G}Up to date{X}")
            if st.get("state"):
                print(f"Updater   : {st.get('action')} {str(st.get('sha') or '')[:10]} — {st.get('state')} {st.get('phase') or ''}")
            return
        if sub == "check":
            r = U.check(force=True)
            print(f"New version {r.short}: {r.title} ({r.get_urgency_display()})" if r else f"{G}Up to date{X}")
            return
        if sub == "mode":
            if arg not in dict(UpdateSettings.MODES):
                raise ValueError("mode: auto | download | notify | off")
            s.mode = arg
            s.save()
            print(f"Update mode: {arg}")
            return
        if sub == "history":
            table([[f"{r.created:%d %b %H:%M}", r.action, r.trigger, (r.from_sha[:8] + " → " if r.from_sha else "") + r.to_sha[:8],
                    r.status] for r in UpdateRun.objects.all()[:15]], ["when", "what", "trigger", "version", "result"])
            return
        if sub == "log":
            print(U.log_tail(st.get("log"), 400) or "(no log)")
            return
        if sub == "radius":
            from django.core.management import call_command
            call_command("ehs_radius_check", watch=int(arg or 0))
            return
        before = U.updater_status().get("started")
        if sub == "now":                          # check → show → ask → install → follow, in one go
            print("Asking GitHub for the newest version…", flush=True)
            r = U.check(force=True)
            rel = r or rel
            if not rel:
                print(f"{G}Up to date.{X} Installed {(U.installed().get('sha') or 'unknown')[:10]}.")
                return
            print(f"\nNew version {rel.short}: {rel.title}  ({rel.get_urgency_display()})")
            for c in (rel.commits or [])[:12]:
                t = (c.get("msg") or c.get("title") or "") if isinstance(c, dict) else str(c)
                print(f"   • {t[:100]}")
            if len(rel.commits or []) > 12:
                print(f"   … and {len(rel.commits) - 12} more")
            if rel.notes:
                print("\n".join("   " + ln for ln in rel.notes.strip().splitlines()[:8]))
            if rel.migrations:
                print(f"   database changes: {len(rel.migrations)}")
            print("\nA snapshot is taken first; if the self-test fails, the box goes back by itself.")
            if not o.get("yes") and not input("Install it now? (y/N) ").strip().lower().startswith("y"):
                print("Not installed.")
                return
            U.install(rel, trigger="cli", reboot=True if o.get("reboot") else None)
            o["wait"] = True
        elif sub in ("download", "install"):
            if not rel:
                r = U.check(force=True)
                rel = r
            if not rel:
                print(f"{G}Up to date{X} — nothing to {sub}")
                return
            if sub == "download":
                U.stage(rel)
            else:
                U.install(rel, trigger="cli", reboot=True if o.get("reboot") else None)
            print(f"{sub.capitalize()} of {rel.short} started.")
        elif sub == "refresh":
            U.refresh()
            print("Finishing the hand update (service files, packages, migrations, restart, self-test)…")
            o["wait"] = True
        elif sub == "rollback":
            U.rollback()
            print("Rollback started.")
        else:
            raise ValueError("ehs update status | check | now [--yes] | download | install [--reboot] | refresh | "
                             "rollback | radius [SECONDS] | history | log | mode M")
        if o.get("wait"):
            st = U.follow(before, out=lambda ln: print("   " + ln, flush=True))
            state = st.get("state")
            if state in ("done", "staged"):
                print(f"\n{G}✔ {st.get('action')} finished: {state}.{X}")
            elif state == "rebooting":
                pass
            else:
                print(f"\n{R}✘ {st.get('action')} {state}: {st.get('error') or ''}{X}")
                if state == "rolled_back":
                    print("The box went back to the version before; nothing else changed.")

    def c_lab(self, o):
        import time as _t
        from apps.lab import services
        from apps.lab.models import LabRun, LabSettings
        from apps.lab.views import _sim, start_builtin
        sub, arg = o.get("sub") or "status", o.get("arg")
        ls = LabSettings.get()
        if sub in ("enable", "disable"):
            ls.enabled = sub == "enable"
            ls.save()
            if ls.enabled:
                services.lab_user()
            print(f"Lab {'enabled' if ls.enabled else 'disabled'}.")
        elif sub == "token":
            print(services.lab_user()[1])
        elif sub == "scenarios":
            scenario, _ = _sim()
            print(table([[s["icon"] + " " + s["key"], s["devices"], s["duration"], s["description"][:70]]
                         for s in scenario.catalogue()], ["scenario", "devices", "length", "what"]))
        elif sub == "run":
            if not ls.enabled:
                raise ValueError("the lab is disabled: ehs lab enable")
            start_builtin(None, arg or "smoke-test", o.get("devices"), o.get("duration"))
            print(f"{G}started{X} — watch it in the web UI (Lab → live view) or here:")
            sub = "watch"
        elif sub == "stop":
            services.engine_call("POST", "/api/stop", {})
            print("stopping — devices are leaving")
        elif sub == "cleanup":
            print(services.cleanup())
        if sub == "watch":
            last = ""
            while True:
                try:
                    st = services.engine_call("GET", "/api/state", timeout=5)
                except services.EngineError as e:
                    print(e)
                    break
                t, k = st["totals"], st["kpis"]
                tti = (k.get("internet_ms") or {}).get("p50")
                line = (f"[{int(st['elapsed']):>4}s] {st['phase'][:36]:<36} online {t['online']:>4}/{t['devices']:<4} "
                        f"joining {t['joining']:>3} failed {t['states'].get('failed', 0):>3} blocked {t['blocked']:>2}"
                        + (f"  time-to-internet {tti / 1000:.1f}s" if tti else ""))
                if line != last:
                    print(line, flush=True)
                    last = line
                if st["status"] in ("done", "error", "idle"):
                    g = st.get("grade") or {}
                    if g:
                        print(f"\nGrade {g.get('letter')} ({g.get('score')}/100)")
                    for f in st.get("findings") or []:
                        print(f"  [{f['level']:>4}] {f['title']} — {f['detail']}")
                    break
                _t.sleep(3)
        elif sub == "status":
            up = services.engine_up()
            print(f"Lab {'enabled' if ls.enabled else 'disabled'} · engine {'running' if up else 'idle'}")
            print(table([[f"{r.started_at:%d %b %H:%M}", r.scenario, r.devices, r.get_status_display(),
                          f"{r.grade} {r.score or ''}".strip() or "–"] for r in LabRun.objects.all()[:10]],
                        ["started", "scenario", "devices", "status", "grade"]))
            print("left over:", services.leftovers())
        elif sub not in ("enable", "disable", "token", "scenarios", "run", "stop", "cleanup"):
            raise ValueError("ehs lab status | scenarios | run SCENARIO [--devices N --duration 5m] | watch | stop | "
                             "cleanup | token | enable | disable")

    def c_ros(self, o):
        from apps.taptap.link import run_console
        if o.get("script"):
            src = open(o["script"][1:]).read() if o["script"].startswith("@") else o["script"]
            self.stdout.write(run_console(src))
            return
        try:
            import readline  # noqa: F401  (history and line editing)
        except ImportError:
            pass
        self.stdout.write("EasyHotSpot RouterOS terminal — MikroTik commands on this box's hotspot. "
                          "End a line with \\ to continue it; 'quit' leaves.")
        buf = ""
        while True:
            try:
                line = input("[admin@EasyHotSpot] > " if not buf else "... ")
            except (EOFError, KeyboardInterrupt):
                self.stdout.write("")
                return
            if not buf and line.strip() in ("quit", "exit", "/quit"):
                return
            if line.endswith("\\"):
                buf += line[:-1] + "\n"
                continue
            src, buf = buf + line, ""
            if src.strip():
                out = run_console(src)
                if out:
                    self.stdout.write(out)

    def _taptap_check(self):
        """Two separate things put the box on TapTap: the Link (the box as a router of a business, every ~20 s) and
        the fleet check-in (the box on TapTap's platform console, every 10 min). Both are tried now."""
        from apps.taptap import fleet
        from apps.taptap import link as tt
        from apps.taptap.models import FleetCheckin, TapTapLink
        link = TapTapLink.get()
        print(f"Appliance id   {tt.appliance_id()}")
        print(f"TapTap server  {link.base_url}  (verify TLS: {link.verify_tls})")
        print("\nTapTap Link (the box as a router in your business)")
        if not (link.enabled and link.token):
            print(f"  {R}not connected{X} — ehs taptap login   (or paste the Link script: ehs taptap connect FILE)")
        else:
            print(f"  mode {link.mode} · router name {link.router_name or '-'} · {link.polls} check-ins")
            print(f"  last check-in {link.last_poll_at or 'never'} — {'ok' if link.last_poll_ok else R + 'FAILED' + X}")
            if link.last_error:
                print(f"  last error: {link.last_error[:300]}")
            print("  trying a check-in now …", end=" ", flush=True)
            ok = tt.poll(link)
            link.refresh_from_db()
            print(f"{G}ok{X}" if ok else (f"{Y}skipped: another check-in is running (that is fine){X}" if ok is None
                                            and link.last_poll_ok else f"{R}failed{X}: {link.last_error[:300]}"))
            print(f"  check-in lane (ehs-rosapi): {'running' if tt.lane_alive() else R + 'NOT running' + X + ' — systemctl restart ehs-rosapi'}")
        fc = FleetCheckin.get()
        print("\nFleet check-in (the box on TapTap's platform console)")
        print(f"  {'on' if fc.enabled else R + 'OFF' + X} · {fc.checkins} check-ins · last {fc.last_at or 'never'} "
              f"{'ok' if fc.last_ok else R + 'FAILED' + X}{' · ' + fc.last_error if fc.last_error else ''}")
        if fc.seen_as:
            print(f"  TapTap sees it as: {fc.seen_as}")
        if not fc.enabled:
            fc.enabled = True
            fc.save(update_fields=["enabled"])
            print(f"  {Y}switched it on{X}")
        print("  trying a check-in now …", end=" ", flush=True)
        try:
            fleet.checkin(force=True)
            fc.refresh_from_db()
            print(f"{G}ok{X}" if fc.last_ok else f"{R}failed{X}: {fc.last_error}")
        except Exception as e:                              # noqa: BLE001
            print(f"{R}failed{X}: {e.__class__.__name__}: {e}")
        if "old key" in (fc.last_error or ""):
            print(f"\n{Y}This box was reinstalled{X}: TapTap still has its old key. Connect it to its TapTap account "
                  "once and the new key is accepted at the next check-in:\n    sudo ehs taptap login\n    sudo ehs taptap check")
        print("\nIf both say ok and the box is still not listed, it belongs to another TapTap account or was "
              "released: ehs taptap login (it shows who holds it).")

    def c_router_doctor(self, o):
        """ehs router-doctor "TapTap K": the captive page, addresses, internet lines, vouchers and Wi-Fi tested on the
        router; the safe fixes made (--all: every fix, --look: none). --guide prints the troubleshooting guide."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import router_doctor as rd
        if o.get("guide"):
            for g in rd.GUIDE:
                print(f"\n{B}{g['title']}{X}  (ehs router-doctor --symptom {g['symptom']})")
                for w in g["why"]:
                    print(f"  · {w}")
                print("  On the router:")
                for cmd in g["router"]:
                    print(f"    {cmd}")
            return
        q = MikroTik.objects.filter(enabled=True).order_by("name")
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        policy = "none" if o.get("look") else "all" if o.get("all") else "safe"
        icon = {"ok": f"{G}✔{X}", "fixed": f"{G}✔ fixed{X}", "warn": f"{Y}!{X}", "fail": f"{R}✘{X}", "info": "·"}
        for mt in q:
            print(f"\n{B}{mt.name}{X} ({mt.host})" + ("  — watch only: nothing is changed" if mt.mode == "monitor" else ""))
            try:
                rep = rd.examine(mt, symptoms=o.get("symptom"), policy=policy)
            except Exception as e:                          # noqa: BLE001
                print(f"  {R}✘{X} cannot ask the router: {e}")
                continue
            area = ""
            for f in rep["findings"]:
                if f["area"] != area:
                    area = f["area"]
                    print(f"  {B}{rd.SYMPTOMS.get(area, area)}{X}")
                print(f"    {icon.get(f['level'], '·')} {f['title']}")
                for line in (f.get("done") or f.get("detail") or "", f.get("error", ""), f.get("howto", "")):
                    if line:
                        print(f"        {line}")
                if f["fixable"] and not f["fixed"] and f["level"] in ("warn", "fail") and not f.get("error"):
                    print("        (watch only: the box changes nothing on this router)" if mt.mode == "monitor"
                          else f"        fix: ehs router-doctor \"{mt.name}\"" + (" --all" if not f["safe"] else ""))
            print(f"  → {rep['verdict']}  ({rep['secs']} s)")

    def c_router_footprint(self, o):
        """ehs router-footprint "TapTap K": every rule, list and script the box put on the router — what it does, why,
        what it can break; --symptom ranks the likely causes; --try/--off/--on/--remove KEY act on one (KEY from the
        list, e.g. /ip/firewall/mangle:*1A)."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import footprint as fp
        q = MikroTik.objects.filter(enabled=True).order_by("name")
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        for act, key in (("try", o.get("trial")), ("disable", o.get("off")), ("enable", o.get("on")),
                         ("remove", o.get("remove"))):
            if key:
                for mt in q:
                    try:
                        for line in fp.act(mt, act, [key], minutes=o.get("minutes") or 10, by="ehs cli"):
                            print(f"{G}✔{X} {mt.name}: {line}")
                    except Exception as e:                  # noqa: BLE001
                        print(f"{R}✘{X} {mt.name}: {e}")
                return
        sym = o.get("symptom") or ""
        for mt in q:
            print(f"\n{B}{mt.name}{X} ({mt.host})" + ("  — watch only" if mt.mode == "monitor" else ""))
            try:
                rep = fp.scan(mt)
            except Exception as e:                          # noqa: BLE001
                print(f"  {R}✘{X} cannot ask the router: {e}")
                continue
            if sym:
                sus = fp.suspects(rep, sym)
                print(f"  Likely causes of: {fp.SYMPTOMS.get(sym, sym)}")
                for i in sus[:10]:
                    print(f"   {Y}•{X} {i['title']}" + (f"  {R}+{i['delta']} dropped{X}" if i["hot"] else "")
                          + f"\n       {D}{i['risk']}{X}\n       try: sudo ehs router-footprint \"{mt.name}\" --try {i['key']}")
                if not sus:
                    print(f"   {G}✔{X} nothing the box put here is known to cause that")
                continue
            for f in rep["families"]:
                print(f"  {B}{f['title']}{X} ({f['count']})")
                for i in f["items"]:
                    flags = (" [off]" if i["disabled"] else "") + (" [keep]" if i["keep"] else "") + \
                        (f" {R}+{i['delta']} dropped{X}" if i["hot"] else "") + (f" ×{i['count']}" if i["count"] > 1 else "")
                    print(f"    • {i['title']}{flags}   {D}{i['key']}{X}")
                    if not o.get("brief"):
                        print(f"        what: {i['what']}")
                        if i["why"]:
                            print(f"        why:  {i['why']}")
                        if i["risk"]:
                            print(f"        {Y}risk:{X} {i['risk']}")
                        if i["cmd_disable"] or i["cmd_remove"]:
                            print(f"        {D}{i['cmd_disable'] or i['cmd_remove']}{X}")
            print(f"  {rep['count']} item(s) from the box · page: /mikrotik/{mt.pk}/footprint/")

    def c_router_starter(self, o):
        """ehs router-starter wan1Port=ether2 hsPorts=ether3,ether4 --out /tmp/ehs-starter.rsc — the starter
        configuration for a new MikroTik with your ports (apps/mikrotik/services/starter.py)."""
        from apps.mikrotik.services import starter
        if o.get("keys"):
            for k, label, d, hint in starter.FIELDS:
                print(f"  {B}{k}{X}={d!s:<32} {D}{label}{' - ' + hint if hint else ''}{X}")
            return
        vals = {}
        for kv in o.get("values") or []:
            k, eq, v = kv.partition("=")
            if not eq or k not in starter.DEFAULTS:
                print(f"{R}✘{X} {kv!r}: write key=value; the keys: sudo ehs router-starter --keys")
                return
            vals[k] = v
        try:
            script = starter.render(vals)
        except starter.StarterError as e:
            print(f"{R}✘{X} {e}")
            return
        if o.get("out"):
            with open(o["out"], "w") as f:
                f.write(script)
            n = starter.notes(vals)
            print(f"{G}✔{X} {o['out']}  — upload it to the router as ehs-starter.rsc, then in its terminal:\n"
                  "  /system reset-configuration no-defaults=yes skip-backup=yes run-after-reset=ehs-starter.rsc\n"
                  f"  {n['laptop']}\n  {n['box']}")
        else:
            print(script)

    def c_router_keeper(self, o):
        """ehs router-keeper "TapTap K" [on|off]: the session keeper — customers whose session dropped are logged back
        in by themselves (apps/mikrotik/services/keeper.py). No word: how it stands on every router."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import keeper
        q = MikroTik.objects.filter(enabled=True).order_by("name")
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        if not q.exists():
            print(f"{R}✘{X} no router called {o.get('router')!r}")
            return
        for mt in q:
            print(f"\n{B}{mt.name}{X} ({mt.host})" + ("  — watch only" if mt.mode == "monitor" else ""))
            try:
                if o.get("what") == "on":
                    for d in keeper.enable(mt) or ["already in place"]:
                        print(f"  {G}✔{X} {d}")
                elif o.get("what") == "off":
                    keeper.disable(mt)
                    print(f"  {G}✔{X} off — the router's settings are back as they were (stays off until switched on)")
            except Exception as e:                          # noqa: BLE001
                print(f"  {R}✘{X} {e}")
                continue
            st = keeper.status(mt)
            if st["error"]:
                print(f"  {Y}!{X} cannot ask the router: {st['error']}")
                continue
            run = st["runs"] and st["runs"] != "off"
            print(f"  session keeper: " + (f"{G}on{X}" if run else f"{Y}off{X}")
                  + (" · instant MAC login (RADIUS)" if st["radius"] and run else "")
                  + f" · online {st['online']} · remembered {st['cookies']} · waiting to get back in {st['waiting']}")

    def c_router_unblock(self, o):
        """ehs router-unblock "TapTap K" 172.16.2.29 | all | customers — the Shield and DHCP watch blocks the box keeps
        on a router, listed and taken away (also on a watch-only router: only what the box put there goes)."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import protect
        q = MikroTik.objects.filter(enabled=True).order_by("name")
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        if not q.exists():
            print(f"{R}✘{X} no router called {o.get('router')!r}")
            return
        want = (o.get("address") or "").strip()
        for mt in q:
            print(f"\n{B}{mt.name}{X} ({mt.host})" + ("  — watch only" if mt.mode == "monitor" else ""))
            try:
                rows = protect.blocked_on(mt)
            except Exception as e:                          # noqa: BLE001
                print(f"  {R}✘{X} cannot ask the router: {e}")
                continue
            if not rows:
                print(f"  {G}✔{X} nothing blocked by the box")
                continue
            if o.get("list") or not want:
                for r in rows:
                    print(f"  {r['address']:<20} {r['why']}" + (f"  ({r['timeout']} left)" if r["timeout"] else "")
                          + (f"  {Y}← the router's own customer{X}" if r["customer"] else ""))
                if not want:
                    print(f"  unblock: sudo ehs router-unblock \"{mt.name}\" IP   (or: all · customers)")
                continue
            if want == "customers":
                gone = []
                for r in rows:
                    if r["customer"]:
                        gone += protect.unblock_on(mt, r["address"], by="ehs cli")
            else:
                gone = protect.unblock_on(mt, want, by="ehs cli")
            print(f"  {G}✔{X} unblocked: {', '.join(gone)}" if gone else f"  {Y}!{X} {want} was not blocked here")

    def c_dhcp_watch(self, o):
        """ehs dhcp-watch: every hotspot router — who else answers DHCP to its customers, where, and blocked."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import dhcp_watch
        mac = o.get("trust") or o.get("untrust")
        q = MikroTik.objects.filter(enabled=True).order_by("name")
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        elif not mac:
            q = q.filter(mode="hotspot")
        if mac:
            for mt in q:
                try:
                    for line in dhcp_watch.trust(mt, mac, on=bool(o.get("trust"))):
                        print(f"{G}✔{X} {mt.name}: {line}")
                except Exception as e:                      # noqa: BLE001
                    print(f"{R}✘{X} {mt.name}: {e}")
            return
        if o.get("auto"):
            for mt in q.filter(mode="hotspot"):
                for line in dhcp_watch.set_auto(mt, o["auto"] == "on"):
                    print(f"{G}✔{X} {mt.name}: {line}")
            return
        bad = 0
        for mt in q:
            try:
                r = dhcp_watch.scan(mt, fix=not o.get("no_fix") and mt.mode == "hotspot")
            except Exception as e:                          # noqa: BLE001
                print(f"{Y}!{X} {mt.name:24} cannot ask the router: {e}")
                continue
            if not r["rogues"]:
                print(f"{G}✔{X} {mt.name:24} none" + (f" · snooping on {', '.join(r['guarded'])}" if r["guarded"] else ""))
            for x in r["rogues"]:
                bad += 1
                print(f"{R}✘{X} {mt.name:24} {x['mac']}  {x['vendor'] or '?':12} port {B}{x['port']}{X}"
                      f"  {x['ip'] or ''}  {x['phones']} device(s)  "
                      + ("blocked" if x.get("blocked") else "reported, not blocked")
                      + ("" if x.get("blocked") else f"   (not a DHCP server? sudo ehs dhcp-watch \"{mt.name}\" --trust {x['mac']})"))
                for d in (x.get("devices") or []) if o.get("devices") else []:
                    print(f"      {d['ip']:16} {d['mac']}  {d['name'] or d['vendor'] or ''}")
            for x in r.get("known") or []:
                print(f"{Y}·{X} {mt.name:24} {x['mac']}  {x['ours']} answers DHCP here too ({x['phones']} device(s)) — never blocked")
            if r.get("sources"):
                print("    addresses from: " + ", ".join(f"{dhcp_watch.SOURCES.get(k, k)} {n}" for k, n in r["sources"].items()))
            print(f"    {'blocks automatically' if dhcp_watch.auto_block(mt) else 'tells only'}")
            for ch in r["changes"]:
                print(f"    · {ch}")
        print(f"\n{(R + str(bad) + ' other DHCP server(s)') if bad else (G + 'No other DHCP servers')}{X}")

    def c_gateway(self, o):
        """ehs gateway on "TapTap K": addresses, logins and the login page from the box; the router only connects."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import gateway
        q = MikroTik.objects.filter(enabled=True)
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        routers = list(q)
        if len(routers) != 1:
            raise ValueError("Name the router: " + ", ".join(m.name for m in MikroTik.objects.filter(enabled=True)))

        class Step:
            def __call__(self, name):
                print(f"  · {name}")

            def note(self, text):
                print(f"      {text}")
        fn = gateway.on if o["sub"] == "on" else gateway.off
        msg, _ = fn(routers[0], step=Step())
        print(f"{G}{msg}{X}")

    def c_hotspot_dhcp(self, o):
        """ehs hotspot-dhcp box "TapTap K": the router relays DHCP and the box hands out the hotspot's addresses."""
        from django.db.models import Q

        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import box_dhcp
        q = MikroTik.objects.filter(enabled=True)
        if o.get("router"):
            q = q.filter(router_q(o["router"]))
        routers = list(q)
        if len(routers) != 1:
            raise ValueError("Name the router: " + ", ".join(m.name for m in MikroTik.objects.filter(enabled=True)))
        mt = routers[0]
        step = lambda name: print(f"  · {name}")  # noqa: E731
        sub = o.get("sub") or "show"
        if sub == "box":
            msg, _ = box_dhcp.enable(mt, step=step, start=o.get("start") or "", end=o.get("end") or "",
                                     lease=o.get("lease") or "", dns=o.get("dns") or "")
            print(f"{G}{msg}{X}")
        elif sub == "router":
            msg, _ = box_dhcp.disable(mt, step=step)
            print(f"{G}{msg}{X}")
        else:
            p = (mt.setup or {}).get("box_dhcp") or {}
            if p.get("on"):
                print(f"{mt.name}: the box hands out {p['start']} – {p['end']} on {p['iface']} (gateway/DNS {p['gw']}, "
                      f"lease {p.get('lease')}); the router relays to {p.get('box')}.")
            else:
                print(f"{mt.name}: the router hands out its hotspot's addresses.  ehs hotspot-dhcp box \"{mt.name}\" "
                      "to let the box do it.")

    def c_radius(self, o):
        from django.core.management import call_command
        sub = o.get("sub") or "show"
        if sub == "show":
            call_command("ehs_radius_show", live=o.get("live"), secrets=o.get("secrets"), router=o.get("router") or "")
        elif sub == "check":
            call_command("ehs_radius_check")
        else:
            call_command("ehs_radius_check", watch=int(o.get("secs") or 60))

    def c_taptap(self, o):
        import os
        from apps.taptap import link as tt
        from apps.taptap.models import RosApiUser, TapTapLink
        sub = o.get("sub") or "status"
        if sub == "check":
            return self._taptap_check()
        if sub == "connect":
            text = open(o["script"]).read() if os.path.exists(o["script"]) else o["script"]
            res = tt.connect(text, base_url=o.get("url"), verify_tls=not o.get("insecure"), tunnel=not o.get("no_tunnel"))
            print(f"{G}Connected{X} as {res['router'] or '(router)'}")
            if res.get("tunnel"):
                print(f"Tunnel address {res['tunnel']['myAddr']} → applying firewall …")
                self.c_apply({"no_safe": True})
            elif res.get("tunnel_error"):
                print(f"{Y}Tunnel not set up:{X} {res['tunnel_error']}")
        elif sub == "poll":
            print("ok" if tt.poll() else "failed: " + TapTapLink.get().last_error)
        elif sub == "tunnel":
            print(tt.setup_tunnel(TapTapLink.get()))
        elif sub == "disconnect":
            r = tt.disconnect()
            print("Disconnected." + (" The appliance is released on TapTap." if r.get("released") else
                                     f" {Y}TapTap was not told:{X} {r['release_error']} — release it in TapTap."
                                     if r.get("released") is False else ""))
        elif sub == "id":
            print(tt.appliance_id())
        elif sub == "login":
            print(f"Appliance {tt.appliance_id()}")
            email = o.get("email") or input("TapTap email: ").strip()
            pw = getpass.getpass("TapTap password: ")
            try:
                d = tt.account_start(email, pw, router_name=o.get("name") or "", base_url=o.get("url"),
                                     verify_tls=not o.get("insecure"))
            except tt.AccountError as e:
                print(f"{R}{e}{X}")
                if e.code in ("claimed_same_account", "claimed_other_account") and \
                        input("Ask the owner to release it? [y/N] ").strip().lower() == "y":
                    note = input("Message for the owner (optional): ")
                    print(tt.account_request_release(note).get("message", ""))
                    print("When the owner approves, run 'ehs taptap login' again.")
                return
            print(d.get("message", "Code sent."))
            for _ in range(5):
                code = input("6-digit code (or 'r' to resend): ").strip()
                if code.lower() == "r":
                    print(tt.account_resend().get("message", "")); continue
                try:
                    res = tt.account_verify(code, tunnel=not o.get("no_tunnel"))
                    break
                except tt.AccountError as e:
                    print(f"{R}{e}{X}")
                    if e.code == "challenge_gone":
                        return
            else:
                return
            print(f"{G}Connected{X} to {res.get('business') or 'TapTap'} as {res.get('router')}"
                  + (" (same router as before)" if res.get("reused") else ""))
            try:                                 # a reinstalled box: the Link token vouches for its new key — at once
                from apps.taptap import fleet as _fleet
                from apps.taptap.models import FleetCheckin as _FC
                _fleet.checkin(force=True)
                _fc = _FC.get()
                print(f"  TapTap platform: {G + 'listed' + X if _fc.last_ok else R + _fc.last_error + X}")
            except Exception as e:               # noqa: BLE001
                print(f"  TapTap platform: next check-in in a few minutes ({e.__class__.__name__})")
            if res.get("tunnel"):
                print(f"Tunnel address {res['tunnel']['myAddr']} → applying firewall …")
                self.c_apply({"no_safe": True})
            elif res.get("tunnel_error"):
                print(f"{Y}Tunnel not set up:{X} {res['tunnel_error']}")
        elif sub == "api-user":
            pw = getpass.getpass(f"Password for API user {o['name']}: ")
            u, _ = RosApiUser.objects.get_or_create(name=o["name"])
            u.set_password(pw); u.group, u.address, u.disabled = o["group"], o["src"], False; u.save()
            print(f"API user {u.name} ({u.group}) saved.")
        else:
            lk = TapTapLink.get()
            print(f"enabled={lk.enabled} mode={lk.mode} router={lk.router_name!r} server={lk.base_url}")
            print(f"last heartbeat={lk.last_poll_at} ok={lk.last_poll_ok} polls={lk.polls} commands answered={lk.commands_seen}")
            print(f"tunnel={lk.tunnel_address or '-'} peer={lk.server_ip or '-'} registered={lk.registered_at}")
            print(f"last TapTap API login={lk.last_api_login_at} from {lk.last_api_peer or '-'}")
            if lk.last_error:
                print(f"{Y}last error:{X} {lk.last_error}")

    def c_console(self, o):
        """Console Guard from SSH (or the unlocked console): the PIN, the recovery key, lock now, hardware lockdown."""
        from apps.core.services import console_guard as cg
        sub = o.get("sub") or "status"
        if sub == "status":
            st = cg.status()
            print(f"  Console PIN        {G + 'set' + X if st['pin'] else R + 'NOT SET — an admin login unlocks the screen' + X}")
            print(f"  Recovery key       {'made' if st['recovery'] else 'none'}")
            print(f"  Locks after        {st['idle_minutes']} idle minutes")
            print(f"  Last unlocked      {st['last_unlock_at'] or 'never'} {('(' + st['last_unlock_by'] + ')') if st['last_unlock_by'] else ''}")
            print(f"  Wrong tries        {st['failures']}{'  (waits ' + str(st['wait']) + ' s)' if st['wait'] else ''}")
            print(f"  Hardware lockdown  {G + 'on' + X if st['hardware_locked'] else Y + 'off' + X}")
        elif sub == "pin":
            pin = getpass.getpass("New console PIN (6-12 digits): ").strip()
            if getpass.getpass("Again: ").strip() != pin:
                raise CommandError("The two PINs differ")
            try:
                cg.set_pin(pin, by="ehs console")
            except cg.GuardError as e:
                raise CommandError(str(e))
            print(f"{G}Console PIN saved.{X}")
            if not cg.guard().recovery_hash:
                self._show_key(cg.new_recovery_key(by="ehs console"))
        elif sub == "recovery-key":
            self._show_key(cg.new_recovery_key(by="ehs console"))
        elif sub == "lock":
            cg.request_lock(by="ehs console")
            print("The box's console locks within a few seconds.")
        elif sub in ("lockdown", "unlockdown"):
            try:
                if sub == "lockdown":
                    res = cg.lockdown(True, key=getpass.getpass("Recovery key: "), by="ehs console")
                else:
                    res = cg.lockdown(False, by="ehs console")
            except cg.GuardError as e:
                raise CommandError(str(e))
            for n in res.get("notes", []):
                print(f"  · {n}")

    def _show_key(self, key):
        print(f"\n  Recovery key (shown once — write it down, keep it away from the box):\n\n      {Y}{key}{X}\n")
        print("  It unlocks the console if the PIN is forgotten, and is the boot-menu password (user ehs, the 24 digits")
        print("  without dashes) when the hardware is locked down.")

    # ---------------------------------------------------------------- the manual
    def c_router(self, o):
        from apps.mikrotik.services import cli_router
        cli_router.command(o.get("words") or [], table, print)

    def c_tplink(self, o):
        from apps.devices.services.tplink import cli
        cli.command(list(o.get("words") or []) + (["--force"] if o.get("force") else []), table, print)

    def c_cleanup(self, o):
        from apps.core import cleanup
        cleanup.command(o.get("words") or [], table, print, yes=bool(o.get("yes")))

    def c_q(self, o):
        """ehs q "LINE": the terminal's questions from a plain shell (SSH, scripts, cron)."""
        from django.core.management import call_command

        from apps.core import ehs_query
        from apps.core.ehs_shell import tree
        line = " ".join(o.get("line") or []).strip()
        if not line or line in ("help", "-h"):
            print(ehs_query.CHEATSHEET)
            return
        yes = bool(o.get("yes"))
        import os
        sess = ehs_query.Session(lambda args: call_command("ehs", *args), set(tree(self)),
                                 user=os.environ.get("EHS_WEB_USER") or os.environ.get("USER") or "console",
                                 interactive=sys.stdin.isatty() and not yes, ask=input, allow_act=yes)
        try:
            sess.run(line)
        except ehs_query.QueryError as e:
            raise CommandError(str(e))

    def c_help(self, o):
        import shutil
        import textwrap
        from apps.help import manual as man
        from apps.help import search
        m = man.get()
        if o.get("pdf"):
            from apps.help import pdf
            shutil.copyfile(pdf.path(m), o["pdf"])
            print(f"  {G}✓{X} The whole manual ({len(m.sections)} tips) → {o['pdf']}")
            return
        q = " ".join(o.get("query") or []).strip()
        if q.lower() in ("filters", "filter", "where", "query", "queries", "questions", "rules", "if", "pipes"):
            from apps.core.ehs_query import CHEATSHEET
            print(CHEATSHEET)
            return
        if not q and o.get("ask"):
            q = input("  What do you want to do? (e.g. print vouchers, add an internet link): ").strip()
        if not q:
            for c in m.chapters:
                print(f"  {B}{c.title}{X}  {D}{len(c.sections)} tips · /help/{c.slug}/{X}")
            print(f"\n  Ask a question: {G}ehs help \"print vouchers\"{X}   The whole manual: {G}ehs help --pdf /tmp/manual.pdf{X}")
            return
        res = search.search(q, 6)
        if not res:
            print(f"  Nothing in the manual for \"{q}\". Try other words, or see the chapters: ehs help")
            return
        width = min(shutil.get_terminal_size((100, 20)).columns, 110) - 4
        for k, r in enumerate(res):
            s = r.section
            if k == 0 or o.get("all"):
                print(f"\n  {G}■ {s.title}{X}  {D}{s.chapter.title} · {s.url}{X}\n")
                for para in s.text.split("\n"):
                    lead = len(para) - len(para.lstrip())
                    hang = 2 if para.lstrip()[:2] == "- " else (3 if para.lstrip()[:3].rstrip(" ").rstrip(".").isdigit() else 0)
                    print(textwrap.fill(para.strip(), width, initial_indent="  " + " " * lead,
                                        subsequent_indent="  " + " " * (lead + hang)) if para.strip() else "")
                if not o.get("all") and len(res) > 1:
                    print(f"\n  {D}Also:{X}")
            else:
                print(f"   {B}{s.title}{X}  {D}{s.chapter.title}{X}\n     {textwrap.shorten(r.snippet, width - 6)}")
        if not o.get("all"):
            print(f"\n  {D}Read one in full: ehs help \"{res[min(1, len(res) - 1)].section.title}\"  ·  every match: --all{X}")

    def c_menu(self, o):
        from apps.core.console import run_console
        run_console(self)          # locked first (Console Guard), then the menu


def timezone_local(dt):
    from django.utils import timezone
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M")
