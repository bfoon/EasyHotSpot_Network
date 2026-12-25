"""Network doctor & tools in the terminal (`ehs doctor`, `ehs speedtest`, `ehs net …`) and on the box's own screen
(console menu › Network doctor & tools). Same measurements as the web page (apps/network/nettools.py)."""
import sys
import time

from . import nettools as nt

G, R, Y, B, D, X, BOLD = "\033[32m", "\033[31m", "\033[33m", "\033[36m", "\033[2m", "\033[0m", "\033[1m"
if not sys.stdout.isatty():
    G = R = Y = B = D = X = BOLD = ""
MARK = {"ok": f"{G}✓{X}", "info": f"{B}i{X}", "warn": f"{Y}!{X}", "fail": f"{R}✗{X}", "run": f"{Y}…{X}"}


def out(text=""):
    print(text, flush=True)


def _bar(v, top, width=24):
    n = int(round(width * min(1, (v or 0) / (top or 1))))
    return "█" * n + "·" * (width - n)


def _steps():
    seen = {}

    def step(key, text, state="run", data=None):
        if state == "run":
            seen[key] = text
            out(f"  {MARK['run']} {D}{text}{X}")
        else:
            out(f"  {MARK.get(state, MARK['info'])} {text}")
    return step


# ------------------------------------------------------------------ the doctor
def show_report(rep):
    out()
    out(f"{BOLD}The chain{X}")
    for c in rep.get("chain", []):
        flag = f"  {R}◀ narrowest point{X}" if c.get("narrowest") else ""
        col = {"fail": R, "warn": Y, "ok": G}.get(c["level"], B)
        out(f"  {col}■{X} {c['label']:<22} {BOLD}{c['value']:<14}{X} {D}{c['detail']}{X}{flag}")
    out()
    for a in rep.get("answer", []):
        out(f"  {BOLD}{a}{X}")
    out()
    probs = [f for f in rep.get("findings", []) if f["level"] != "ok"]
    good = [f for f in rep.get("findings", []) if f["level"] == "ok"]
    if probs:
        out(f"{BOLD}To look at{X}")
    for f in probs:
        out(f"  {MARK[f['level']]} {f['title']}")
        if f.get("detail"):
            for line in _wrap(f["detail"], 96):
                out(f"      {D}{line}{X}")
        if f.get("fix"):
            out(f"      {G}fix:{X} ehs doctor --fix {f['fix']}   ({f['fix_label']})")
    if good:
        out(f"{BOLD}Fine{X}")
        for f in good:
            out(f"  {MARK['ok']} {f['title']}")


def _wrap(text, width):
    words, line, lines = (text or "").split(), "", []
    for w in words:
        if len(line) + len(w) + 1 > width:
            lines.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    if line:
        lines.append(line)
    return lines


def doctor(quick=False, routers=None, fix=None, last=False, source="cli"):
    from . import slowdoctor
    from .models import NetTest
    if fix:
        t = NetTest.objects.filter(kind="doctor").first()
        if t is None:
            raise ValueError("Run `ehs doctor` first: a fix comes from its report.")
        out(f"{G}✓{X} {slowdoctor.apply_fix(t, fix)}".replace("press Apply", "run `ehs apply`"))
        return
    if last:
        t = NetTest.objects.filter(kind="doctor").first()
        if t is None:
            raise ValueError("No report yet — run `ehs doctor`.")
        out(f"{D}Report of {t.created:%d %b %Y %H:%M}{X}")
        return show_report(t.result)
    out(f"{BOLD}Network doctor{X} — why is the internet slow? {D}({'quick: no uploads, small downloads' if quick else 'about 1–3 minutes'}){X}")
    rep = slowdoctor.run(step=_steps(), routers=routers, quick=quick, source=source)
    show_report(rep)


# ------------------------------------------------------------------ speed
def speedtest(names=None, up=True, seconds=8):
    out(f"{BOLD}Speed test{X} — each line through its own port {D}(several downloads at once, a ping alongside){X}")
    r = nt.speed(names=names, up=up, seconds=seconds, source="cli", step=_steps())
    top = max([x.get("down") or 0 for x in r["lines"]] + [x.get("up") or 0 for x in r["lines"]] + [1])
    out()
    for x in r["lines"]:
        if x.get("down_error"):
            out(f"  {R}✗{X} {x['line']:<12} {x['down_error']}")
            continue
        loaded = max([v for v in (x.get("loaded_ms"), x.get("up_loaded_ms")) if v is not None] or [0])
        out(f"  {BOLD}{x['line']:<12}{X} down {G}{_bar(x['down'], top)}{X} {nt.fmt(x['down']):>11}")
        if x.get("up") is not None:
            out(f"  {'':<12} up   {Y}{_bar(x['up'], top)}{X} {nt.fmt(x['up']):>11}")
        out(f"  {'':<12} {D}delay {x.get('idle_ms') or 0:.0f} ms quiet → {loaded:.0f} ms busy · grade {x.get('grade') or '?'}"
            f" · {x.get('mb', 0)} MB used · {x.get('server') or ''}{X}")
    if len(r["lines"]) > 1:
        out(f"  {'together':<12} {BOLD}{nt.fmt(r['total_down'])}{X} down, {nt.fmt(r['total_up'])} up")


def watch(seconds=120, names=None):
    out(f"{BOLD}Line watch{X} — each second: the line's modem, then the internet behind it. Ctrl+C stops.")
    head = None
    stop = {"now": False}

    def on_round(r, n):
        nonlocal head
        names_ = list(r["lines"])
        if head is None:
            head = names_
            out("  " + "  ".join(f"{n_:<26}" for n_ in head))
        cells = []
        for n_ in head:
            v = r["lines"].get(n_, {})
            gw = v.get("gw")
            net = [x for k, x in v.items() if k != "gw" and x is not None]
            g = (f"{R}modem ✗{X}" if "gw" in v and gw is None else f"modem {gw:>5.1f}") if "gw" in v else "modem   — "
            i = f"{R}internet ✗{X}" if not net else f"net {min(net):>6.1f} ms"
            cells.append(f"{g}  {i}")
        out(f"  {D}{n:>4}{X} " + "  ".join(f"{c:<26}" for c in cells))
    import signal
    old = None
    with __import__("contextlib").suppress(ValueError):       # Ctrl+C ends the watch and still gives the verdict
        old = signal.signal(signal.SIGINT, lambda *a: stop.__setitem__("now", True))
    try:
        res = nt.watch(seconds, names, on_round=on_round, stop=lambda: stop["now"])
    finally:
        if old is not None:
            signal.signal(signal.SIGINT, old)
    out()
    for x in res["lines"]:
        col = G if x["verdict"] == "steady" else (R if x["verdict"] == "local" else Y)
        out(f"  {col}■{X} {BOLD}{x['line']}{X}: {nt.WATCH_WORDS[x['verdict']]}")
        out(f"      {D}modem lost {x['gw_loss']}% · internet lost {x['net_loss']}% · typical {x['median_ms'] or 0} ms · "
            f"worst {x['max_ms'] or 0} ms over {x['rounds']} s{X}")
    nt.save_test("watch", " · ".join(f"{x['line']}: {x['verdict']}" for x in res["lines"]), res, source="cli")


# ------------------------------------------------------------------ the small tools
def path(target, iface=None, count=10):
    r = nt.path(target, iface, count)
    out(f"{BOLD}Path to {target}{X}" + (f" out of {iface}" if iface else ""))
    for h in r["hops"]:
        col = R if h["loss"] >= 5 else ""
        out(f"  {h['hop']:>2}. {h['host']:<40} {col}{h['loss']:>5.1f}% lost{X}  {h['avg']:>7.1f} ms  (best {h['best']}, worst {h['worst']})")
    out(f"  {Y}Loss starts at {r['loss_from']} and lasts to the end.{X}" if r["loss_from"] else f"  {G}No loss that lasts to the end.{X}")


def dns():
    r = nt.dns_bench()
    out(f"{BOLD}DNS servers{X} {D}(each asked for {', '.join(r['names'])}){X}")
    top = max([s["median_ms"] or 0 for s in r["servers"]] + [1])
    for s in r["servers"]:
        ms = f"{s['median_ms']:.0f} ms" if s["median_ms"] is not None else "no answer"
        out(f"  {s['name']:<22} {s['server']:<16} {_bar(s['median_ms'], top, 18)} {ms:>9}"
            + (f"  {R}{s['failed']}/{s['asked']} failed{X}" if s["failed"] else ""))
    if r["fastest"]:
        out(f"  Fastest from here: {BOLD}{', '.join(r['fastest'])}{X}")


def mtu(target="1.1.1.1"):
    for x in nt.mtu(target):
        m = x.get("mtu")
        note = x.get("error", "") if m is None else ("normal" if m >= 1500 else "PPPoE — normal" if m >= 1492 else
                                                      f"{Y}small: clamp the MSS (Router Doctor) or set the line's MTU{X}")
        out(f"  {x['line']:<12} {m or '—':>5}  {note}")


def port(host, number):
    for x in nt.port(host, number):
        out(f"  {x['line']:<12} " + (f"{G}open{X} {x['ms']} ms" if x.get("open") else f"{R}closed{X} {x.get('error', '')}"))


def top(seconds=3):
    r = nt.top(seconds)
    out(f"{BOLD}Who uses the internet now{X} — {r['online']} online · {nt.fmt(r['total_down'])} down · {nt.fmt(r['total_up'])} up")
    for x in r["rows"][:25]:
        out(f"  {x['ip']:<16} {x['who'][:22]:<22} {x['where'][:14]:<14} {nt.fmt(x['down_mbps']):>11} ↓ {nt.fmt(x['up_mbps']):>11} ↑"
            + (f"  {D}plan {nt.fmt(x['plan_mbps'])}{X}" if x.get("plan_mbps") else ""))


def share():
    r = nt.share()
    out(f"{BOLD}Which line each device uses{X} — {r['total']} connections")
    for name, d in sorted(r["lines"].items()):
        out(f"  {name:<20} {d['conns']:>6} connections · {d['sources']:>4} devices   {D}"
            + ", ".join(f"{ip} {n}" for ip, n in d["top"][:6]) + X)


def facts():
    f = nt.facts()
    c = f.get("cpu") or {}
    out(f"{BOLD}The box{X} — processor {c.get('busy', 0):.0f}% busy ({c.get('count')} cores) · connections "
        f"{(f.get('conntrack') or {}).get('count')}/{(f.get('conntrack') or {}).get('max')}" + (" · Shield IPS inline" if f.get("ips_inline") else ""))
    for core in c.get("cores", []):
        out(f"  {core['cpu']:<6} {_bar(core['busy'], 100, 20)} {core['busy']:>5.1f}%  {D}softirq {core['softirq']}%{X}")
    for name, i in sorted((f.get("ifaces") or {}).items()):
        bad = i["rx_errors"] + i["tx_errors"] + i.get("rx_crc_errors", 0)
        q = (f.get("qdisc") or {}).get(name)
        out(f"  {name:<14} {i['state']:<6} {str(i['speed'] or '—') + ' Mb/s':<12} {i['duplex'] or '':<6} damaged {bad:<6} "
            f"dropped {i['rx_dropped'] + i['tx_dropped']:<6} {D}{(q['kind'] + ' ' + q['bandwidth']) if q else ''}{X}")


def capture(iface="any", flt="", seconds=10):
    r = nt.capture(iface, flt, seconds, source="cli")
    from agent.nettools import CAPTURE_DIR
    out(f"{G}✓{X} {CAPTURE_DIR}/{r['name']} — {r['bytes'] // 1024} KB" + (f", {r['packets']} packets" if r.get("packets") else ""))


def router(name, what="speed"):
    from apps.mikrotik.models import MikroTik

    from . import routertools as rt
    mt = MikroTik.objects.filter(name__iexact=name).first() or MikroTik.objects.filter(host=name).first()
    if mt is None:
        raise ValueError(f"No router called {name!r} — see `ehs mikrotik versions`.")
    if what == "top":
        r = rt.torch(mt)
        out(f"{BOLD}{mt.name}{X} — who uses it now (on {r['iface']})")
        for x in r["rows"]:
            out(f"  {x['ip']:<16} {nt.fmt(x['down_mbps']):>11} ↓ {nt.fmt(x['up_mbps']):>11} ↑  {D}{x.get('who', '')}{X}")
        if r.get("note"):
            out(f"{D}{r['note']}{X}")
            if r.get("grant"):
                out(f"{D}Give it the right (router page › Fix the box's login), or paste as admin:{X} {r['grant']['line']}")
        return
    out(f"{BOLD}{mt.name}{X} — downloads from the box and from the internet, processor watched…")
    r = rt.examine(mt, speed=True)
    if not r.get("ok"):
        raise ValueError(r.get("error") or "The router did not answer.")
    fb, fn = r.get("from_box") or {}, r.get("from_net") or {}
    out(f"  board {r.get('board')} · RouterOS {r.get('version')} · {r.get('online', 0)} customers online")
    out(f"  box → router   {BOLD}{nt.fmt(fb.get('mbps'))}{X} {D}{fb.get('error', '')}{X}")
    out(f"  internet       {BOLD}{nt.fmt(fn.get('mbps'))}{X} {D}{fn.get('error', '')}{X}"
        f" {D}({'through the box' if r.get('via_box') else 'its own lines'}){X}")
    out(f"  processor      {r.get('cpu_idle')}% quiet → {BOLD}{r.get('cpu_load')}%{X} busy")
    out(f"  port {r.get('uplink') or '?'}       {r.get('uplink_rate') or '—'} · {r.get('uplink_errors', 0)} damaged packets")
    if r.get("limits"):
        out("  customers held at " + ", ".join(f"{k} ({v})" for k, v in r["limits"].items()))
    nt.save_test("router", f"{mt.name}: box → router {nt.fmt(fb.get('mbps'))}, internet {nt.fmt(fn.get('mbps'))}", r,
                 source="cli", summary={"router": mt.name, "box": fb.get("mbps"), "net": fn.get("mbps"), "cpu": r.get("cpu_load")})


# ------------------------------------------------------------------ the console menu
MENU = [
    ("1", "Why is the internet slow? (the network doctor)", lambda: doctor(source="console")),
    ("2", "Quick check (no uploads, 30 seconds)", lambda: doctor(quick=True, source="console")),
    ("3", "Speed test of each line", lambda: speedtest()),
    ("4", "Line watch: drops at the modem or at the ISP? (3 minutes)", lambda: watch(180)),
    ("5", "Path to an address (every hop's loss)", None),
    ("6", "DNS servers: which is fastest", lambda: dns()),
    ("7", "Biggest whole packet on each line (MTU)", lambda: mtu()),
    ("8", "Who uses the internet now", lambda: top()),
    ("9", "Which line each device uses", lambda: share()),
    ("10", "The box: ports, errors, processor, queues", lambda: facts()),
    ("11", "A MikroTik: its processor, the cable to it, its real speed", None),
    ("12", "The last doctor's report", lambda: doctor(last=True)),
]


def menu():
    while True:
        out()
        out(f"{BOLD}Network doctor & tools{X}")
        for k, label, _ in MENU:
            out(f"  {k:>2}) {label}")
        out("   0) Back")
        try:
            choice = input("  Choose: ").strip()
        except EOFError:
            return
        if choice in ("0", ""):
            return
        item = next((m for m in MENU if m[0] == choice), None)
        if not item:
            continue
        try:
            if choice == "5":
                path(input("  Address [1.1.1.1]: ").strip() or "1.1.1.1")
            elif choice == "11":
                from apps.mikrotik.models import MikroTik
                names = list(MikroTik.objects.filter(enabled=True).values_list("name", flat=True))
                if not names:
                    out("  No MikroTik on the box.")
                    continue
                out("  " + " · ".join(names))
                router(input(f"  Which [{names[0]}]: ").strip() or names[0])
            else:
                item[2]()
        except KeyboardInterrupt:
            out("  Stopped.")
        except (nt.ToolError, ValueError) as e:
            out(f"  {R}{e}{X}")
        try:
            input(f"  {D}Enter to go on{X}")
        except EOFError:
            return
        time.sleep(0)
