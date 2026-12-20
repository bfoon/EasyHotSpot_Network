"""Network doctor & tools — what the web page, the console menu and `ehs` all call. The measuring is done by the
root agent (agent/nettools.py); this side knows the lines by name, keeps the results (NetTest) and turns numbers
into words.

    lines()            the enabled internet lines with their gateway, weight and stated speeds
    speed(...)         a speed test of one line or all of them (down, up, latency idle and loaded, a grade)
    watch_round(ls)    one round of the line watch
    dns_bench()        each DNS server's speed for well-known names
    mtu(), port()      the biggest whole packet, and a TCP port, through each line
    path(target)       the hops to a target with their loss and delay (mtr)
    facts(), share()   the box's ports/CPU/queues, and which devices go out which line
    top(seconds)       who uses the internet right now
    capture(...)       a packet capture for Wireshark
"""
import logging
import re
import statistics
import time

from agent import client as agent

log = logging.getLogger("ehs.nettools")
POPULAR = ["google.com", "facebook.com", "whatsapp.net", "youtube.com", "tiktok.com", "instagram.com"]
PUBLIC_DNS = {"1.1.1.1": "Cloudflare", "8.8.8.8": "Google", "9.9.9.9": "Quad9", "208.67.222.222": "OpenDNS"}


WATCH_MIN = 5                  # seconds: the shortest line watch (tests make it shorter)
ROUND = 1.0                    # seconds between two rounds of the line watch


class ToolError(Exception):
    pass


def call(cmd, timeout=60, **kw):
    try:
        return agent.call(cmd, timeout=timeout, **kw)
    except agent.AgentError as e:
        raise ToolError(f"The box's helper did not answer ({e}).")


def mbps(kbps):
    return round((kbps or 0) / 1000, 1)


def plan_mbps(kbps):
    """A plan's speed as the plan pages show it (2048 kbps = 2 Mbps)."""
    return round((kbps or 0) / 1024, 1)


def fmt(v, unit="Mbps"):
    if v is None:
        return "—"
    if v >= 100 or float(v).is_integer():
        return f"{v:.0f} {unit}"
    return f"{v:.1f} {unit}"


# ------------------------------------------------------------------ the lines
def gateways(facts):
    """{iface: gateway} from the default routes of every table (each line has its own table)."""
    out = {}
    for r in sorted((facts or {}).get("routes", []), key=lambda r: r.get("table") == "main"):
        if r.get("gateway") and r.get("dev"):
            out.setdefault(r["dev"], r["gateway"])
    return out


def lines(facts=None, names=None):
    from apps.network.models import WanLink
    qs = WanLink.objects.filter(enabled=True).order_by("priority", "name")
    try:
        state = call("wan_state", timeout=5) or {}
    except ToolError:
        state = {}
    gws = gateways(facts) if facts is not None else {}
    out = []
    for w in qs:
        if names and w.name not in names and w.iface not in names:
            continue
        st = state.get(w.name, {})
        out.append({"name": w.name, "iface": w.iface, "mark": w.mark, "weight": w.weight, "mode": w.mode,
                    "down_kbps": w.down_kbps, "up_kbps": w.up_kbps, "sqm": w.sqm, "proto": w.proto,
                    "gw": gws.get(w.iface) or w.gateway or "", "up": st.get("up", True), "rtt": st.get("rtt"),
                    "loss": st.get("loss"), "pk": str(w.pk)})
    return out


def grade(idle, loaded):
    """Bufferbloat: how much the delay grows when the line is full → A (fine) … F (calls and games break)."""
    if idle is None or loaded is None:
        return ""
    extra = loaded - idle
    for g, lim in (("A", 30), ("B", 60), ("C", 150), ("D", 300)):
        if extra < lim:
            return g
    return "F"


def _settings():
    from apps.network.models import NetworkSettings
    return NetworkSettings.get()


def speed_one(line, up=True, seconds=8, max_mb=None):
    ns = _settings()
    max_mb = max_mb or ns.speedtest_mb or 25
    d = call("speedtest", timeout=seconds + 60, iface=line["iface"], direction="down", seconds=seconds,
             max_mb=max_mb, url=ns.speedtest_url or "")
    r = {"line": line["name"], "iface": line["iface"], "down": d.get("mbps"), "down_error": d.get("error", ""),
         "idle_ms": d.get("idle_ms"), "loaded_ms": d.get("loaded_ms"), "loss": d.get("idle_loss"),
         "loaded_loss": d.get("loaded_loss"), "jitter_ms": d.get("jitter_ms"), "server": d.get("server"),
         "mb": round((d.get("bytes") or 0) / 1e6, 1), "up": None, "up_loaded_ms": None}
    if up and not d.get("error"):
        u = call("speedtest", timeout=seconds + 60, iface=line["iface"], direction="up", seconds=seconds,
                 max_mb=max(5, max_mb // 2))
        r.update(up=u.get("mbps"), up_error=u.get("error", ""), up_loaded_ms=u.get("loaded_ms"),
                 mb=round(r["mb"] + (u.get("bytes") or 0) / 1e6, 1))
    loaded = [x for x in (r["loaded_ms"], r["up_loaded_ms"]) if x is not None]
    r["grade"] = grade(r["idle_ms"], max(loaded) if loaded else None)
    return r


def speed(names=None, up=True, seconds=8, by=None, source="web", step=None, save=True):
    step = step or (lambda *a, **k: None)
    found = lines(names=names)
    if not found:
        raise ToolError("No internet line to test — add one in Network › WAN & load balancing.")
    res = []
    for ln in found:
        step(f"speed:{ln['name']}", f"Testing {ln['name']} ({ln['iface']})…", "run")
        r = speed_one(ln, up=up, seconds=seconds)
        res.append(r)
        step(f"speed:{ln['name']}", f"{ln['name']}: {fmt(r['down'])} down" + (f", {fmt(r['up'])} up" if r["up"] else "")
             + (f" · latency {r['idle_ms']:.0f} ms" if r["idle_ms"] else ""), "fail" if r["down_error"] else "ok", r)
    out = {"lines": res, "total_down": round(sum(r["down"] or 0 for r in res), 1),
           "total_up": round(sum(r["up"] or 0 for r in res), 1)}
    if save:
        save_test("speed", " · ".join(f"{r['line']} {fmt(r['down'])}" for r in res), out, by=by, source=source,
                  summary={"lines": {r["line"]: [r["down"], r["up"], r["idle_ms"], r["grade"]] for r in res},
                           "total": out["total_down"]})
    return out


def watch_round(found):
    raw = call("line_round", timeout=10, lines=[{"iface": ln["iface"], "gw": ln["gw"]} for ln in found])
    return {ln["name"]: raw.get(ln["iface"], {}) for ln in found}


def watch(seconds=60, names=None, on_round=None, stop=None):
    """Ping each line's gateway and two public addresses once a second for `seconds` → a verdict per line."""
    facts_ = facts()
    found = lines(facts_, names)
    if not found:
        raise ToolError("No internet line to watch.")
    rounds = []
    end = time.monotonic() + max(WATCH_MIN, min(int(seconds), 1800))
    while time.monotonic() < end and not (stop and stop()):
        t0 = time.monotonic()
        r = watch_round(found)
        rounds.append({"t": round(time.time(), 1), "lines": r})
        if on_round:
            on_round(rounds[-1], len(rounds))
        time.sleep(max(0.0, ROUND - (time.monotonic() - t0)))
    return judge_watch(found, rounds)


def judge_watch(found, rounds):
    out = []
    for ln in found:
        gw = [r["lines"].get(ln["name"], {}).get("gw") for r in rounds]
        net = [[v for k, v in r["lines"].get(ln["name"], {}).items() if k != "gw"] for r in rounds]
        n = len(rounds) or 1
        gw_lost = sum(1 for v in gw if v is None) if ln["gw"] else 0
        net_lost = sum(1 for vs in net if vs and all(v is None for v in vs))
        ms = [v for vs in net for v in vs if v is not None]
        spikes = sum(1 for v in ms if ms and v > 3 * (statistics.median(ms) or 1) and v > 150)
        verdict = "steady"
        if ln["gw"] and gw_lost > 0.02 * n:
            verdict = "local"      # even the modem/gateway misses: the cable, the modem or the radio link
        elif net_lost > 0.02 * n:
            verdict = "isp"        # the gateway answers, the internet behind it does not
        elif spikes > 0.05 * n:
            verdict = "spiky"
        out.append({"line": ln["name"], "rounds": n, "gw_loss": round(100 * gw_lost / n, 1),
                    "net_loss": round(100 * net_lost / n, 1), "median_ms": round(statistics.median(ms), 1) if ms else None,
                    "max_ms": max(ms) if ms else None, "spikes": spikes, "verdict": verdict})
    return {"lines": out, "rounds": rounds[-600:]}


WATCH_WORDS = {"steady": "steady — no drops", "local": "drops between the box and the line's modem: the cable, the "
               "modem or a radio link", "isp": "the modem answers but the internet behind it drops: the ISP",
               "spiky": "no drops, but the delay jumps now and then (busy line or a radio link)"}


# ------------------------------------------------------------------ the other tools
def dns_bench(names=None):
    ns = _settings()
    servers = ["127.0.0.1"]
    for s in re.split(r"[,\s]+", ns.dns_upstream or ""):
        if re.match(r"^\d+\.\d+\.\d+\.\d+$", s) and s not in servers:
            servers.append(s)
    for s in PUBLIC_DNS:
        if s not in servers:
            servers.append(s)
    raw = call("dns_bench", timeout=60, servers=servers[:8], names=names or POPULAR)
    by = {}
    for r in raw.get("rows", []):
        by.setdefault(r["server"], []).append(r)
    out = []
    for s in servers[:8]:
        rows = by.get(s, [])
        ok = [r["ms"] for r in rows if r["ms"] is not None and r["status"] == "NOERROR"]
        out.append({"server": s, "name": "This box (its cache)" if s == "127.0.0.1" else PUBLIC_DNS.get(s, "Your upstream"),
                    "median_ms": statistics.median(ok) if ok else None, "max_ms": max(ok) if ok else None,
                    "failed": len(rows) - len(ok), "asked": len(rows)})
    best = sorted([r for r in out if r["server"] != "127.0.0.1" and r["median_ms"] is not None and not r["failed"]],
                  key=lambda r: r["median_ms"])
    return {"servers": out, "fastest": [r["server"] for r in best[:2]], "names": names or POPULAR}


def mtu(target="1.1.1.1", names=None):
    return [{"line": ln["name"], **call("mtu_probe", timeout=60, target=target, iface=ln["iface"])}
            for ln in lines(names=names)]


def port(host, port_no, names=None):
    found = lines(names=names) or [{"name": "default", "iface": None}]
    return [{"line": ln["name"], **call("port_check", timeout=15, host=host, port=int(port_no), iface=ln["iface"])}
            for ln in found]


HOP_RE = re.compile(r"^\s*(\d+)\.\|--\s+(\S+)\s+([\d.]+)%\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)")


def parse_mtr(text):
    hops = []
    for line in (text or "").splitlines():
        m = HOP_RE.match(line)
        if m:
            hops.append({"hop": int(m.group(1)), "host": m.group(2), "loss": float(m.group(3)), "sent": int(m.group(4)),
                         "last": float(m.group(5)), "avg": float(m.group(6)), "best": float(m.group(7)),
                         "worst": float(m.group(8))})
    return hops


def path(target, iface=None, count=10):
    raw = call("diag", timeout=120, kind="mtr", target=target, iface=iface, count=count)
    hops = parse_mtr(raw.get("output", ""))
    where = ""
    for i, h in enumerate(hops):          # loss that carries on to the end starts at this hop
        if h["loss"] >= 5 and all(x["loss"] >= 3 for x in hops[i:]) and h["host"] != "???":
            where = f"hop {h['hop']} ({h['host']})"
            break
    return {"target": target, "hops": hops, "loss_from": where, "output": raw.get("output", "")}


def facts():
    return call("net_facts", timeout=40)


def share(found=None):
    """Which devices go out which line now (the connection table)."""
    raw = call("wan_share", timeout=60)
    found = found if found is not None else lines()
    by_mark = {str(ln["mark"] & 0xff): ln["name"] for ln in found if ln.get("mark")}
    out = {"total": raw.get("total", 0), "lines": {}}
    for mark, d in (raw.get("marks") or {}).items():
        name = by_mark.get(mark) or ("not shared (one line)" if mark == "0" else f"mark {mark}")
        cur = out["lines"].setdefault(name, {"conns": 0, "sources": 0, "top": []})
        cur["conns"] += d["conns"]
        cur["sources"] += d["sources"]
        cur["top"] += d["top"]
    return out


def top(seconds=3):
    """Who is using the internet right now: the box's own hotspot customers (by their counters) and, for routers'
    customers, the live rates their routers report through RADIUS."""
    from apps.hotspot.models import Session
    a = call("hs_counters", timeout=10)
    t0 = time.monotonic()
    time.sleep(max(1, min(int(seconds), 10)))
    b = call("hs_counters", timeout=10)
    dt = time.monotonic() - t0
    sessions = {s.ip: s for s in Session.objects.filter(status="active").select_related("voucher", "member", "nas")}
    rows = []
    for ip, now in b.items():
        before = a.get(ip, {"up": 0, "down": 0})
        down = max(0, now["down"] - before["down"]) * 8 / dt
        up = max(0, now["up"] - before["up"]) * 8 / dt
        s = sessions.get(ip)
        if down + up > 0:
            rows.append({"ip": ip, "who": s.label if s else "", "where": "this box", "down_mbps": round(down / 1e6, 2),
                         "up_mbps": round(up / 1e6, 2), "plan_mbps": plan_mbps(s.down_kbps) if s else None})
    for s in sessions.values():
        if s.nas_id and (s.rate_down_bps or s.rate_up_bps):
            rows.append({"ip": s.ip, "who": s.label, "where": s.nas.name if s.nas else "", "down_mbps":
                         round(s.rate_down_bps / 1e6, 2), "up_mbps": round(s.rate_up_bps / 1e6, 2),
                         "plan_mbps": plan_mbps(s.down_kbps), "reported": True})
    rows.sort(key=lambda r: -(r["down_mbps"] + r["up_mbps"]))
    return {"rows": rows[:50], "online": len(sessions), "total_down": round(sum(r["down_mbps"] for r in rows), 1),
            "total_up": round(sum(r["up_mbps"] for r in rows), 1)}


def capture(iface, flt="", seconds=10, by=None, source="web"):
    r = call("capture", timeout=int(seconds) + 30, iface=iface, flt=flt, seconds=int(seconds))
    if r.get("error"):
        raise ToolError(r["error"])
    save_test("capture", f"{iface} · {flt or 'everything'} · {seconds} s", r, by=by, source=source,
              summary={"name": r.get("name"), "bytes": r.get("bytes")})
    return r


# ------------------------------------------------------------------ history
def save_test(kind, title, result, by=None, source="web", summary=None):
    from apps.network.models import NetTest
    try:
        return NetTest.objects.create(kind=kind, title=title[:160], result=result, summary=summary or {},
                                      by=by if getattr(by, "pk", None) else None, source=source)
    except Exception:                                    # noqa: BLE001 — a result is never lost over the history
        log.exception("could not keep the %s result", kind)
        return None


def history(kind="speed", days=30):
    from django.utils import timezone

    from apps.network.models import NetTest
    since = timezone.now() - timezone.timedelta(days=days)
    return list(NetTest.objects.filter(kind=kind, created__gte=since).order_by("created"))
