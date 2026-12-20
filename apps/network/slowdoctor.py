"""The network doctor: why is the internet slow? It measures every link of the chain —

    each internet line  →  the box  →  each MikroTik  →  each customer's plan

— names the narrowest point with its numbers, and says what to do. Every check is a cause that really slows a
hotspot down; some come with a fix the owner can press (nothing is changed without that press).

    run(step=None, routers=None, quick=False, by=None, source="web") → report (kept as a NetTest)
    apply_fix(test, key, by=None) → what it did (box changes then wait for Apply, like any other change)

Report: {"at", "quick", "lines": [...], "box": {...}, "share": {...}, "routers": [...], "plans": {...}, "dns": {...},
         "findings": [{"key", "area", "level" (ok · info · warn · fail), "title", "detail", "fix", "fix_label"}],
         "chain": [{"key", "label", "value", "detail", "level", "narrowest"}], "answer": [sentences]}
"""
import logging
import time

from django.utils import timezone

from . import nettools as nt
from . import routertools as rt

log = logging.getLogger("ehs.nettools")
LEVEL_ORDER = {"fail": 0, "warn": 1, "info": 2, "ok": 3}
PAUSE = 0.4                    # seconds between the doctor's ping rounds


class Doc:
    def __init__(self, step):
        self.step = step or (lambda *a, **k: None)
        self.findings = []

    def found(self, key, area, level, title, detail="", fix="", fix_label="", data=None):
        self.findings.append({"key": key, "area": area, "level": level, "title": title, "detail": detail,
                              "fix": fix, "fix_label": fix_label, "data": data or {}})


def _safe(fn, default, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception as e:                                # noqa: BLE001 — one tool failing never stops the doctor
        log.info("doctor: %s failed: %s", getattr(fn, "__name__", fn), e)
        return default


# ------------------------------------------------------------------ 1. the box
def check_box(d, f, measured_max):
    cpu = f.get("cpu") or {}
    hot = max(cpu.get("cores") or [{"busy": cpu.get("busy") or 0, "cpu": "cpu"}], key=lambda c: c["busy"])
    if cpu.get("busy") is not None:
        if cpu["busy"] > 85 or hot["busy"] > 95:
            why = ("Shield's IPS checks every packet on this processor (switch Shield to IDS — alerts only — "
                   "if speed matters more)" if f.get("ips_inline") else "something on the box is busy: see System › Box health")
            d.found("box-cpu", "box", "warn", f"The box's processor is nearly full ({cpu['busy']:.0f}%, "
                    f"{hot['cpu']} at {hot['busy']:.0f}%)", f"A full processor slows every packet: {why}.")
        else:
            d.found("box-cpu", "box", "ok", f"The box's processor has room ({cpu['busy']:.0f}% busy)")
    ct = f.get("conntrack") or {}
    if ct.get("max") and ct["count"] > 0.8 * ct["max"]:
        d.found("box-conntrack", "box", "warn", f"The connection table is nearly full ({ct['count']}/{ct['max']})",
                "New connections get refused: one device opening thousands (a virus, a torrent) is the usual cause — "
                "see Who uses the internet.")
    mem = f.get("mem") or {}
    if mem.get("MemTotal") and mem.get("MemAvailable", 0) < 0.08 * mem["MemTotal"]:
        d.found("box-mem", "box", "warn", "The box is short of memory",
                f"{mem['MemAvailable'] // 1048576} MB free of {mem['MemTotal'] // 1048576} MB.")
    for name, i in sorted((f.get("ifaces") or {}).items()):
        if i.get("virtual") or i.get("wireless") or not i.get("carrier"):
            continue
        sp = i.get("speed")
        if sp in (10, 100):
            level = "warn" if sp == 10 or measured_max > 0.7 * sp else "info"
            d.found(f"port:{name}", "box", level, f"Port {name} links at only {sp} Mb/s",
                    f"Nothing through it can go faster. {'Your lines already reach that. ' if level == 'warn' else ''}"
                    "A cable with a broken pair, an old switch or the other side's port: change the cable first.")
        if i.get("duplex") == "half":
            d.found(f"duplex:{name}", "box", "warn", f"Port {name} runs half-duplex",
                    "It can only send or receive at one time — usually a forced speed on the other side. Set both "
                    "sides to automatic.")
        pk = max(1, (i.get("rx_bytes", 0) + i.get("tx_bytes", 0)) // 800)
        bad = i.get("rx_errors", 0) + i.get("tx_errors", 0) + i.get("rx_crc_errors", 0)
        if bad > 100 and bad > pk * 0.0005:
            d.found(f"errors:{name}", "box", "warn", f"Port {name} has {bad} damaged packets",
                    "Damaged packets are sent again, which slows everything on that cable: a bad cable or connector, "
                    "or a cable run next to power lines.")


# ------------------------------------------------------------------ 2. the lines
def check_lines(d, ls, speeds, rounds, ns):
    by = {r["line"]: r for r in speeds}
    usable = []
    for ln in ls:
        s = by.get(ln["name"])
        if not s:
            continue
        name = ln["name"]
        if s.get("down_error"):
            d.found(f"line:{name}", "lines", "fail", f"{name}: no test server answered through it",
                    "The line is down, or its ISP blocks the test. Customers sent to it get nothing.")
            continue
        usable.append((ln, s))
        down, up = s.get("down") or 0, s.get("up")
        d.found(f"line:{name}", "lines", "ok", f"{name} gives {nt.fmt(down)} down" + (f", {nt.fmt(up)} up" if up else ""),
                f"Latency {s['idle_ms']:.0f} ms when quiet." if s.get("idle_ms") else "", data=s)
        # loss: at the gateway (local) or beyond it (the ISP)
        rr = [r.get(name, {}) for r in rounds]
        if rr:
            gw_lost = sum(1 for r in rr if ln["gw"] and r.get("gw") is None)
            net_lost = sum(1 for r in rr if all(v is None for k, v in r.items() if k != "gw"))
            if ln["gw"] and gw_lost >= 2:
                d.found(f"loss:{name}", "lines", "fail", f"{name}: even its modem misses pings ({gw_lost}/{len(rr)})",
                        "The trouble is between the box and the line's modem: the cable, the modem itself, or a radio "
                        "link (a Wi-Fi bridge or a dish). Run Line watch for a few minutes to see it happen.")
            elif net_lost >= 2:
                d.found(f"loss:{name}", "lines", "warn", f"{name}: the internet behind its modem drops ({net_lost}/{len(rr)})",
                        "The modem answers every time, the internet behind it does not: that is the ISP. Line watch "
                        "gives you the times to show them.")
        if s.get("loss") and s["loss"] >= 5:
            d.found(f"qloss:{name}", "lines", "warn", f"{name} loses {s['loss']:.0f}% of packets even when quiet",
                    "Lost packets make pages stall and calls break up, however fast the line is.")
        # bufferbloat
        loaded = max([x for x in (s.get("loaded_ms"), s.get("up_loaded_ms")) if x is not None] or [None]) \
            if s.get("idle_ms") is not None else None
        if loaded is not None and loaded - s["idle_ms"] > 150:
            fix = f"sqm:{name}" if s.get("up") else ""
            d.found(f"bloat:{name}", "lines", "warn",
                    f"{name}: the delay jumps from {s['idle_ms']:.0f} ms to {loaded:.0f} ms when it is busy (grade {s['grade']})",
                    "When one person downloads, everyone else's pages and WhatsApp calls wait in the modem's queue. "
                    "The smart queue (CAKE) set just below the line's real upload speed cures it."
                    + ("" if ln["sqm"] else " It is off on this line."), fix=fix,
                    fix_label=f"Smart queue at {nt.fmt((s.get('up') or 0) * 0.9)} up" if fix else "")
        # the speed stated for the line
        if ln["down_kbps"] and down < 0.6 * nt.mbps(ln["down_kbps"]):
            d.found(f"short:{name}", "lines", "warn",
                    f"{name} gives {nt.fmt(down)} of the {nt.fmt(nt.mbps(ln['down_kbps']))} you entered for it",
                    "Either the ISP gives less than you pay for (keep the speed tests: they are dated), or the line is "
                    "busy right now with your customers' traffic — compare with a test late at night.")
        if not ln["down_kbps"] or not ln["up_kbps"]:
            d.found(f"speeds:{name}", "lines", "info", f"{name}'s speeds are not filled in",
                    "The box uses them for the smart queue and to judge the line. Fill them in from this test.",
                    fix=f"speeds:{name}", fix_label="Fill in the measured speeds")
        elif ln["sqm"] and up and ln["up_kbps"] and up >= 0.85 * nt.mbps(ln["up_kbps"]):
            d.found(f"cap:{name}", "lines", "info", f"{name}'s upload is held at {nt.fmt(nt.mbps(ln['up_kbps']))} by its "
                    "smart queue", "That is on purpose (no bufferbloat). If the ISP raised your speed, raise it in "
                    "Network › WAN & load balancing too.")
    return usable


def check_balance(d, usable, ls, share, routers, lb_mode):
    balance = [(ln, s) for ln, s in usable if ln["mode"] == "balance"]
    if len(balance) < 2:
        return
    total = sum(s["down"] or 0 for _, s in balance) or 1
    wsum = sum(ln["weight"] for ln, _ in balance) or 1
    gap = max(abs(ln["weight"] / wsum - (s["down"] or 0) / total) for ln, s in balance)
    slowest = min(s["down"] or 0 for _, s in balance) or 0.1
    want = {ln["name"]: max(1, min(10, round((s["down"] or 0) / slowest))) for ln, s in balance}
    now = " : ".join(f"{ln['name']} {ln['weight']}" for ln, _ in balance)
    sug = " : ".join(f"{n} {w}" for n, w in want.items())
    if gap > 0.15:
        d.found("weights", "balance", "warn", f"The lines share the work by {now}, but their speeds are "
                + " : ".join(nt.fmt(s["down"]) for _, s in balance),
                f"The slow line gets as many connections as its weight says, so those customers crawl while the fast "
                f"line has room. Weights {sug} follow the speeds.", fix="weights", fix_label=f"Set the weights {sug}",
                data={"weights": want})
    else:
        d.found("weights", "balance", "ok", f"The lines' weights follow their speeds ({now})")
    tiny = [ln["name"] for ln, s in balance if (s["down"] or 0) < 0.12 * total]
    if tiny:
        d.found("tiny", "balance", "info", f"{', '.join(tiny)} carries little next to the others",
                "A line this much slower helps little and slows the customers it gets. Making it a backup only "
                "(Network › WAN & load balancing › Failover) keeps everyone on the fast line until it fails.")
    # per-client balancing behind a router = one line for all its customers
    lines_of = {}
    for name, info in (share.get("lines") or {}).items():
        for ip, n in info.get("top") or []:
            lines_of.setdefault(ip, {})[name] = lines_of.get(ip, {}).get(name, 0) + n
    stuck = []
    for r in routers:
        seen = lines_of.get(r["host"], {})
        if seen and lb_mode == "host" and len(seen) == 1:
            stuck.append((r["name"], next(iter(seen))))
    if stuck:
        for name, line in stuck:
            d.found(f"stuck:{name}", "balance", "fail", f"All of {name}'s customers go out {line} only",
                    "The box shares the lines per device (‘Per client’), and the router hides all its customers behind "
                    "one address — so for the box they are one device, and one device gets one line. Share per "
                    "connection instead: every customer then uses every line (a few banking sites may ask to log in "
                    "again — pin them to one line in Routes & WAN pins).", fix="lb_connection",
                    fix_label="Share the lines per connection")
    elif lb_mode == "host" and share.get("lines"):
        sources = sum(x.get("sources", 0) for x in share["lines"].values())
        if sources and sources <= 3:
            d.found("few-sources", "balance", "warn", f"Only {sources} device(s) behind the box, and lines shared per device",
                    "Each device gets one line, so most lines stay idle. Share per connection instead.",
                    fix="lb_connection", fix_label="Share the lines per connection")
    if share.get("lines"):
        tot = sum(x["conns"] for x in share["lines"].values()) or 1
        split = " · ".join(f"{k} {100 * v['conns'] // tot}%" for k, v in sorted(share["lines"].items()))
        d.found("share-now", "balance", "info", f"Connections right now: {split}")


# ------------------------------------------------------------------ 3. plans and the customers' side
def check_plans(d, capacity, lans):
    from django.db.models import Count, Sum

    from apps.hotspot.models import Plan, Session
    act = Session.objects.filter(status="active")
    online = act.count()
    groups = list(act.values("down_kbps").annotate(n=Count("id")).order_by("-n"))
    use = act.aggregate(d=Sum("rate_down_bps"))["d"] or 0
    out = {"online": online, "groups": groups, "in_use_mbps": round(use / 1e6, 1)}
    cap = None
    if groups and groups[0]["down_kbps"]:
        cap = nt.plan_mbps(groups[0]["down_kbps"])
    else:                                  # nobody online: the speed most plans sell
        common = Plan.objects.values("down_kbps").annotate(n=Count("id")).order_by("-n").first()
        cap = nt.plan_mbps(common["down_kbps"]) if common else None
    out["cap_mbps"] = cap
    if cap:
        burst = Plan.objects.filter(down_kbps=(groups[0]["down_kbps"] if groups else int(cap * 1024)),
                                    burst_down_kbps__gt=0).exists()
        d.found("plan-cap", "plans", "info", f"One device never gets more than {nt.fmt(cap)}: that is the plan, not the line",
                f"A speed test on a customer's phone shows {nt.fmt(cap)} at best, however fast your lines are"
                + (f" ({nt.fmt(capacity)} together)" if capacity else "") + ". "
                + ("" if burst else f"A burst (for example {nt.fmt(cap)} with bursts to {nt.fmt(cap * 4)} for the first "
                   "8 seconds) makes pages and WhatsApp open fast, while videos and downloads stay at the plan's speed: "
                   "Hotspot › Plans › Burst."), data={"cap": cap, "burst": burst})
        if online and capacity:
            ask = sum((g["down_kbps"] or 0) * g["n"] for g in groups) / 1024
            if ask > capacity:
                each = capacity / online
                d.found("contention", "plans", "info",
                        f"{online} customers online could ask for {nt.fmt(ask)} at once; the lines give {nt.fmt(capacity)}",
                        f"When everyone pulls at the same moment, each gets about {nt.fmt(each)}. That is normal for a "
                        "shared hotspot (few pull at once); it is the busy-hour slowness when they all do.")
    if capacity and out["in_use_mbps"] > 0.85 * capacity:
        d.found("full", "plans", "warn", f"The lines are full right now ({nt.fmt(out['in_use_mbps'])} of {nt.fmt(capacity)})",
                "This is the slowness people feel at busy hours: more customers than the lines can carry. More "
                "bandwidth, a lower plan speed, or a fair-use limit for the heaviest users (Hotspot › Plans › FUP).")
    for n in lans:                     # a shaped hotspot network is held at its total (or the lines' stated speeds)
        held = n["total_kbps"] or n["stated_kbps"] or 100000
        if capacity and nt.mbps(held) < 0.8 * capacity:
            if n["total_kbps"]:
                d.found(f"lan:{n['name']}", "plans", "warn",
                        f"Network {n['name']} shares only {nt.fmt(nt.mbps(held))} among all its customers",
                        f"Its total shaped bandwidth is below what the lines give ({nt.fmt(capacity)}).",
                        fix=f"lan_total:{n['pk']}", fix_label="Let it use the whole line")
            else:
                d.found(f"lan:{n['name']}", "plans", "fail",
                        f"Network {n['name']} is held at {nt.fmt(nt.mbps(held))}, the lines give {nt.fmt(capacity)}",
                        "The box shares a hotspot network's bandwidth out of the speeds entered for the lines"
                        + (" (none entered: 100 Mbps)" if not n["stated_kbps"] else
                           f" ({nt.fmt(nt.mbps(n['stated_kbps']))} together)") + ", so its customers can never have more.",
                        fix="speeds_all", fix_label="Fill in the measured speeds of every line")
    return out


# ------------------------------------------------------------------ 4. the routers
def check_routers(d, results, capacity):
    for r in results:
        name = r["name"]
        if not r.get("ok"):
            d.found(f"mt:{name}", "routers", "warn", f"{name} did not answer the box", r.get("error", ""))
            continue
        cpu = r.get("cpu_load") if r.get("cpu_load") is not None else r.get("cpu_idle")
        if cpu is not None and cpu >= 85:
            d.found(f"mt-cpu:{name}", "routers", "fail", f"{name}'s processor is full ({cpu}% while it downloads)",
                    f"A {r.get('board') or 'small'} router running a hotspot does every packet by hand (the hotspot "
                    "turns fasttrack off). It can't push more: fewer simple queues (one PCQ queue for everyone), or a "
                    "stronger router (hEX S, RB5009, CCR) for this many customers.")
        elif cpu is not None:
            d.found(f"mt-cpu:{name}", "routers", "ok", f"{name}'s processor has room ({cpu}% at most)")
        rate = rt.rate_mbps(r.get("uplink_rate"))
        if rate and rate <= 100:
            d.found(f"mt-port:{name}", "routers", "warn" if capacity and capacity > 0.7 * rate else "info",
                    f"{name}'s port {r.get('uplink')} links at only {r.get('uplink_rate')}",
                    "Nothing it carries can go faster. Change the cable, or use a gigabit port on both sides.")
        if r.get("uplink_errors") and r["uplink_errors"] > 100 and r["uplink_errors"] > 0.0005 * (r.get("uplink_packets") or 1):
            d.found(f"mt-err:{name}", "routers", "warn", f"{name}'s port {r.get('uplink')} has {r['uplink_errors']} damaged packets",
                    "A bad cable or connector between it and the next device.")
        fb, fn = r.get("from_box") or {}, r.get("from_net") or {}
        if fb.get("mbps") and r.get("via_box"):
            if capacity and fb["mbps"] < 0.7 * capacity and fb["mbps"] < 300:
                d.found(f"mt-lan:{name}", "routers", "fail", f"Between the box and {name} only {nt.fmt(fb['mbps'])}",
                        f"Your lines give {nt.fmt(capacity)}, but the link to the router carries less: the cable, a "
                        "switch, a radio link, or the router's processor (see above).")
            else:
                d.found(f"mt-lan:{name}", "routers", "ok", f"Box → {name}: {nt.fmt(fb['mbps'])}")
        if fn.get("mbps"):
            d.found(f"mt-net:{name}", "routers", "ok" if not capacity or fn["mbps"] >= 0.6 * capacity else "warn",
                    f"{name} itself gets {nt.fmt(fn['mbps'])} from the internet",
                    "" if not capacity or fn["mbps"] >= 0.6 * capacity else
                    f"Less than your lines give ({nt.fmt(capacity)}) — see the box's line sharing and the router's "
                    "processor above.", data={"mbps": fn["mbps"]})
        elif fn.get("error"):
            d.found(f"mt-net:{name}", "routers", "warn", f"{name} could not download a test file", fn["error"])
        if r.get("limits"):
            lim, n = next(iter(r["limits"].items()))
            d.found(f"mt-q:{name}", "routers", "info", f"{name}: {r.get('online', n)} customers online, {n} held at {lim} "
                    "(upload/download)", "Each customer's speed is their plan's, set by the box through RADIUS.")
        if r.get("ping", {}).get("loss", 0) >= 20:
            d.found(f"mt-ping:{name}", "routers", "warn", f"{name} loses {r['ping']['loss']:.0f}% of pings to the internet")


# ------------------------------------------------------------------ the verdict
def verdict(rep):
    cap, total = rep["plans"].get("cap_mbps"), rep.get("capacity") or 0
    chain = []
    ls = [s for s in rep["speeds"] if not s.get("down_error")]
    stuck = [f for f in rep["findings"] if f["key"].startswith("stuck:")]
    lines_level = "fail" if any(f["level"] == "fail" and f["area"] == "lines" for f in rep["findings"]) else (
        "warn" if any(f["level"] == "warn" and f["area"] in ("lines", "balance") for f in rep["findings"]) else "ok")
    chain.append({"key": "lines", "label": "Internet lines", "value": nt.fmt(total) if ls else "—",
                  "detail": " · ".join(f"{s['line']} {nt.fmt(s['down'])}" for s in ls) or "not measured",
                  "level": lines_level, "mbps": total})
    box_level = "warn" if any(f["level"] in ("warn", "fail") and f["area"] == "box" for f in rep["findings"]) else "ok"
    cpu = (rep["box"].get("cpu") or {}).get("busy")
    chain.append({"key": "box", "label": "The box", "value": f"{cpu:.0f}% busy" if cpu is not None else "—",
                  "detail": "processor · ports · queues", "level": box_level, "mbps": None})
    for r in rep["routers"]:
        fn = (r.get("from_net") or {}).get("mbps")
        bad = [f for f in rep["findings"] if f["area"] == "routers" and f["key"].endswith(":" + r["name"])
               and f["level"] in ("warn", "fail")]
        chain.append({"key": f"mt:{r['name']}", "label": r["name"], "value": nt.fmt(fn) if fn else ("unreachable" if not r.get("ok") else "—"),
                      "detail": f"CPU {r.get('cpu_load', r.get('cpu_idle', '—'))}% · {r.get('online', 0)} online"
                      if r.get("ok") else r.get("error", "")[:60],
                      "level": "fail" if any(f["level"] == "fail" for f in bad) else ("warn" if bad else "ok"), "mbps": fn})
    chain.append({"key": "customers", "label": "Each customer", "value": nt.fmt(cap) if cap else "—",
                  "detail": f"plan · {rep['plans'].get('online', 0)} online", "level": "info", "mbps": cap})
    # the narrowest point for everyone together
    shared = [c for c in chain[:-1] if c["mbps"]]
    narrow = min(shared, key=lambda c: c["mbps"]) if shared else None
    if narrow:
        narrow["narrowest"] = True
    answer = []
    if cap:
        answer.append(f"One phone gets at most {nt.fmt(cap)} — its plan. A speed test on a customer's phone will never show "
                      "more, whatever the lines give.")
    if narrow and total:
        why = ""
        if stuck:
            why = f" — because {stuck[0]['title'][0].lower() + stuck[0]['title'][1:]}"
        elif narrow["key"].startswith("mt:"):
            worst = [f for f in rep["findings"] if f["key"].endswith(":" + narrow["label"]) and f["level"] in ("fail", "warn")]
            why = f" — {worst[0]['title'][0].lower() + worst[0]['title'][1:]}" if worst else ""
        answer.append(f"All customers together get at most {nt.fmt(narrow['mbps'])}; the narrowest point is "
                      f"{narrow['label'] if narrow['key'] != 'lines' else 'the internet lines themselves'}{why}.")
    top = sorted([f for f in rep["findings"] if f["level"] in ("fail", "warn")], key=lambda f: LEVEL_ORDER[f["level"]])
    if top:
        first = top[0]
        answer.append(f"First thing to do: {first['fix_label'] or first['title']}.")
    elif not answer:
        answer.append("Nothing found that slows the network: the lines, the box and the routers all have room.")
    return chain, answer


def run(step=None, routers=None, quick=False, by=None, source="web", save=True):
    from apps.mikrotik.models import MikroTik
    from apps.network.models import Network, NetworkSettings
    d = Doc(step)
    ns = NetworkSettings.get()
    t0 = time.monotonic()
    d.step("box", "Looking at the box: ports, processor, queues…", "run")
    f = _safe(nt.facts, {})
    ls = nt.lines(f)
    d.step("box", f"The box: {len(f.get('ifaces') or {})} ports, processor {((f.get('cpu') or {}).get('busy') or 0):.0f}% busy",
           "ok" if f else "warn")
    d.step("watch", "Pinging each line's modem and the internet…", "run")
    rounds = []
    for _ in range(3 if quick else 6):
        rounds.append(_safe(nt.watch_round, {}, ls))
        time.sleep(PAUSE)
    d.step("watch", f"{len(ls)} line(s) pinged {len(rounds)} times", "ok")
    speeds = []
    for ln in ls:
        d.step(f"speed:{ln['name']}", f"Speed test on {ln['name']}…", "run")
        s = _safe(nt.speed_one, {"line": ln["name"], "down": None, "down_error": "the test did not run", "up": None},
                  ln, up=not quick, seconds=6 if quick else 8)
        speeds.append(s)
        d.step(f"speed:{ln['name']}", f"{ln['name']}: {nt.fmt(s.get('down'))} down" + (f", {nt.fmt(s['up'])} up" if s.get("up") else ""),
               "fail" if s.get("down_error") else "ok")
    measured_max = max([s.get("down") or 0 for s in speeds] + [0])
    capacity = round(sum(s.get("down") or 0 for s in speeds if not s.get("down_error")), 1)
    check_box(d, f, measured_max)
    usable = check_lines(d, ls, speeds, rounds, ns)
    d.step("share", "Which devices go out which line…", "run")
    share = _safe(nt.share, {}, ls)
    d.step("share", f"{share.get('total', 0)} connections looked at", "ok")
    mts = list(MikroTik.objects.filter(enabled=True))
    if routers:
        mts = [m for m in mts if str(m.pk) in routers or m.name in routers]
    box_ips = {ip for ips in (f.get("addrs") or {}).values() for ip in ips}
    router_rs = []
    for m in mts[:8]:
        d.step(f"mt:{m.name}", f"Measuring {m.name}: processor, port, downloads from the box and the internet…", "run")
        r = _safe(rt.examine, {"name": m.name, "host": m.host, "ok": False, "error": "could not be examined"},
                  m, speed=True, cap_mb=10 if quick else ns.speedtest_mb or 25, box_ips=box_ips)
        router_rs.append(r)
        fn = (r.get("from_net") or {}).get("mbps")
        d.step(f"mt:{m.name}", f"{m.name}: " + (f"{nt.fmt(fn)} from the internet, CPU {r.get('cpu_load')}%" if r.get("ok")
                                                  else r.get("error", "no answer")), "ok" if r.get("ok") else "warn")
    check_balance(d, usable, ls, share, [{"name": r["name"], "host": r["host"]} for r in router_rs], ns.lb_mode)
    stated = sum(ln["down_kbps"] for ln in ls)
    lans = [{"name": n.name, "pk": str(n.pk), "total_kbps": n.total_kbps, "stated_kbps": stated}
            for n in Network.objects.filter(zone="hotspot")]
    plans = check_plans(d, capacity, lans)
    check_routers(d, router_rs, capacity)
    dns = {}
    if not quick:
        d.step("dns", "How fast the DNS servers answer…", "run")
        dns = _safe(nt.dns_bench, {})
        box_dns = next((s for s in dns.get("servers", []) if s["server"] == "127.0.0.1"), None)
        if box_dns and (box_dns["failed"] or (box_dns["median_ms"] or 0) > 150):
            fast = dns.get("fastest") or []
            d.found("dns", "dns", "warn", "Names are slow to look up" + (f" ({box_dns['median_ms']:.0f} ms)" if box_dns["median_ms"] else ""),
                    "Every new page waits for its name first. " + (f"The fastest servers from here: {', '.join(fast)}." if fast else ""),
                    fix="dns" if fast else "", fix_label=f"Use {', '.join(fast)}" if fast else "", data={"fastest": fast})
        elif box_dns:
            d.found("dns", "dns", "ok", f"Names are looked up quickly ({box_dns['median_ms'] or 0:.0f} ms)")
        d.step("dns", "DNS measured", "ok")
    rep = {"at": timezone.now().isoformat(), "quick": quick, "lines": ls, "speeds": speeds, "rounds": rounds,
           "box": {"cpu": f.get("cpu"), "conntrack": f.get("conntrack"), "ips_inline": f.get("ips_inline"),
                   "ifaces": f.get("ifaces"), "qdisc": f.get("qdisc")},
           "share": share, "routers": router_rs, "plans": plans, "dns": dns, "capacity": capacity,
           "lb_mode": ns.lb_mode, "seconds": round(time.monotonic() - t0)}
    rep["findings"] = sorted(d.findings, key=lambda x: LEVEL_ORDER.get(x["level"], 9))
    rep["chain"], rep["answer"] = verdict(rep)
    if save:
        t = nt.save_test("doctor", rep["answer"][0] if rep["answer"] else "Network doctor", rep, by=by, source=source,
                         summary={"capacity": capacity, "problems": sum(1 for x in rep["findings"] if x["level"] in ("warn", "fail")),
                                  "lines": {s["line"]: s.get("down") for s in speeds}})
        rep["id"] = str(t.pk) if t else ""
    d.step("done", "Done", "ok")
    return rep


# ------------------------------------------------------------------ fixes (only when someone presses them)
def apply_fix(test, key, by=None):
    from apps.network.models import Network, NetworkSettings, WanLink
    rep = test.result or {}
    f = next((x for x in rep.get("findings", []) if x.get("fix") == key), None)
    if f is None:
        raise ValueError("That fix is not part of this report.")
    speeds = {s["line"]: s for s in rep.get("speeds", [])}
    if key == "weights":
        did = []
        for name, w in (f.get("data") or {}).get("weights", {}).items():
            WanLink.objects.filter(name=name).update(weight=int(w))
            did.append(f"{name} {w}")
        return "Weights " + " : ".join(did) + " saved — press Apply to put them on."
    if key == "lb_connection":
        ns = NetworkSettings.get()
        ns.lb_mode = "connection"
        ns.save()
        return "The lines are now shared per connection — press Apply to put it on."
    if key == "speeds_all":
        did = []
        for name, s in speeds.items():
            if s.get("down") and not s.get("down_error"):
                w = WanLink.objects.filter(name=name).first()
                if w:
                    w.down_kbps = int(s["down"] * 1000)
                    if s.get("up"):
                        w.up_kbps = int(s["up"] * 1000)
                    w.save()
                    did.append(f"{name} {nt.fmt(s['down'])}")
        if not did:
            raise ValueError("No line was measured in this report.")
        return "Speeds saved: " + ", ".join(did) + " — press Apply to put them on."
    if key.startswith(("speeds:", "sqm:")):
        name = key.split(":", 1)[1]
        s, w = speeds.get(name), WanLink.objects.filter(name=name).first()
        if not s or not w or not s.get("down"):
            raise ValueError("No measurement for that line in this report.")
        w.down_kbps = int((s["down"] or 0) * 1000)
        if s.get("up"):
            w.up_kbps = int(s["up"] * 1000 * (0.9 if key.startswith("sqm:") else 1))
        if key.startswith("sqm:"):
            w.sqm = True
        w.save()
        return (f"{name}: {nt.fmt(s['down'])} down, {nt.fmt(w.up_kbps / 1000)} up"
                + (", smart queue on" if key.startswith("sqm:") else "") + " — press Apply to put it on.")
    if key == "dns":
        fast = (f.get("data") or {}).get("fastest") or []
        if not fast:
            raise ValueError("No faster DNS server was found.")
        ns = NetworkSettings.get()
        ns.dns_upstream = ",".join(fast)
        ns.save()
        return f"Upstream DNS: {', '.join(fast)} — press Apply to put it on."
    if key.startswith("lan_total:"):
        n = Network.objects.filter(pk=key.split(":", 1)[1]).first()
        if not n:
            raise ValueError("That network is gone.")
        n.total_kbps = 0
        n.save()
        return f"{n.name} may use the whole line — press Apply to put it on."
    raise ValueError("Unknown fix.")
