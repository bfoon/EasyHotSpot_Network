"""Network doctor & tools — measured on a MikroTik, over its API (one login per job, nothing left on the router).

    examine(mt, speed=True)   board, processor (also while it downloads), its way to the internet (through the box or
                              its own lines), the port towards it (rate, errors), fasttrack, hotspot customers and the
                              speed each is held at, and two downloads: from the box (the cable/switch/radio between
                              them) and from the internet (all it really gets)
    ping(mt, target)          from the router
    torch(mt, iface)          who uses its internet now (Torch; without the "sniff" right, the hotspot's counters)
"""
import contextlib
import logging
import re
import threading
import time

from apps.mikrotik.services import routeros

log = logging.getLogger("ehs.nettools")
NET_URL = "https://speed.cloudflare.com/__down?bytes={n}"
UNIT = {"h": 3600, "m": 60, "s": 1, "ms": 0.001, "us": 0.000001}


def seconds_of(text):
    """RouterOS durations: 00:00:04.7 · 4s700ms · 1m2s · 12ms345us → seconds (None when it can't be read)."""
    t = str(text or "").strip()
    m = re.match(r"^(?:(\d+)d)?(\d+):(\d+):(\d+(?:\.\d+)?)$", t)
    if m:
        return int(m.group(1) or 0) * 86400 + int(m.group(2)) * 3600 + int(m.group(3)) * 60 + float(m.group(4))
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|us|h|m|s)", t)
    if parts and "".join(a + b for a, b in parts) == t:
        return sum(float(a) * UNIT[b] for a, b in parts)
    return None


def rate_mbps(text):
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([KMG]?)(?:bps|b)?$", str(text or "").strip(), re.I)
    if not m:
        return None
    return float(m.group(1)) * {"": 1e-6, "K": 1e-3, "M": 1, "G": 1000}[m.group(2).upper()]


def _rows(c, path, **q):
    try:
        return [{("id" if k == ".id" else k): v for k, v in r.items()} for r in c.get_resource(path).get(**q)]
    except Exception:                                     # noqa: BLE001 — a router without that menu
        return []


def _on(r):
    return str(r.get("disabled", "false")).lower() not in ("true", "yes")


def cpu(c):
    r = (_rows(c, "/system/resource") or [{}])[0]
    with contextlib.suppress(ValueError, TypeError):
        return int(r.get("cpu-load"))
    return None


def fetch(c, url, timeout=40):
    """The router downloads `url` (kept nowhere) → {"mbps", "bytes", "seconds", "error"}."""
    t0 = time.monotonic()
    rows, err = [], ""
    for args in ({"url": url, "output": "none", "check-certificate": "no"},
                 {"url": url, "keep-result": "no", "check-certificate": "no"}):
        try:
            with routeros.patient(c, timeout):
                rows = list(c.get_resource("/tool").call("fetch", args) or [])
            err = ""
            break
        except Exception as e:                            # noqa: BLE001
            err = routeros.router_message(e)
            if "output" not in err and "unknown parameter" not in err.lower():
                break
    wall = time.monotonic() - t0
    if err:
        return {"mbps": None, "bytes": 0, "seconds": round(wall, 1), "error": err[:200]}
    last = next((r for r in reversed(rows) if r.get("status") == "finished"), rows[-1] if rows else {})
    kib = 0
    with contextlib.suppress(ValueError, TypeError):
        kib = int(str(last.get("downloaded") or last.get("total") or 0))
    took = seconds_of(last.get("duration")) or wall
    if not kib or last.get("status") not in (None, "finished"):
        return {"mbps": None, "bytes": kib * 1024, "seconds": round(took, 1),
                "error": f"the download stopped ({last.get('status') or 'no answer'})"}
    return {"mbps": round(kib * 1024 * 8 / max(took, 0.05) / 1e6, 2), "bytes": kib * 1024, "seconds": round(took, 2),
            "error": ""}


def fetch_with_cpu(mt, c, url, timeout=40):
    """fetch(), with the router's processor read twice a second meanwhile (on a second login)."""
    peaks, stop = [], threading.Event()

    def watch():
        with contextlib.suppress(Exception):
            with routeros.api(mt, timeout=10) as c2:
                while not stop.is_set():
                    v = cpu(c2)
                    if v is not None:
                        peaks.append(v)
                    stop.wait(0.5)

    t = threading.Thread(target=watch, daemon=True, name="ehs-cpu-watch")
    t.start()
    try:
        r = fetch(c, url, timeout)
    finally:
        stop.set()
        t.join(5)
    r["cpu_max"] = max(peaks) if peaks else None
    return r


def adaptive(mt, c, url_for, cap_mb=25, target_s=5):
    """A small download to learn the speed, then one sized for about `target_s` seconds (at most cap_mb)."""
    first = fetch(c, url_for(2_000_000))
    if first["error"] or not first["mbps"]:
        return first
    n = int(min(cap_mb * 1e6, max(2e6, first["mbps"] * 1e6 / 8 * target_s)))
    second = fetch_with_cpu(mt, c, url_for(n))
    if second["error"]:
        return first | {"cpu_max": None}
    return second


def ping(c, address, count=5):
    """→ {"loss", "avg", "min", "max"} (ms) from the router."""
    try:
        with routeros.patient(c, count * 3 + 15):
            rows = list(c.get_resource("/").call("ping", {"address": address, "count": str(int(count))}) or [])
    except Exception as e:                                # noqa: BLE001
        return {"loss": 100.0, "avg": None, "error": routeros.router_message(e)}
    times = [seconds_of(r.get("time")) for r in rows if r.get("time")]
    times = [t * 1000 for t in times if t is not None]
    sent = max([int(r.get("sent") or 0) for r in rows if str(r.get("sent", "")).isdigit()] or [count])
    got = len(times)
    return {"loss": round(100 * (1 - got / max(sent, 1)), 1), "avg": round(sum(times) / got, 1) if got else None,
            "min": round(min(times), 1) if got else None, "max": round(max(times), 1) if got else None}


def uplink(routes):
    """The port the router reaches the internet by, from its active default route."""
    for r in routes:
        if r.get("dst-address") != "0.0.0.0/0" or not _on(r):
            continue
        if str(r.get("active", "true")).lower() not in ("true", "yes"):
            continue
        ig = r.get("immediate-gw") or ""
        if "%" in ig:
            return ig.split("%")[-1], (r.get("gateway") or "").split("%")[0]
        m = re.search(r"via\s+(\S+)", r.get("gateway-status") or "")
        if m:
            return m.group(1), (r.get("gateway") or "").split("%")[0]
    return "", ""


def box_url(mt, n):
    host = mt.box_address or routeros.box_address(mt)
    return f"http://{host}/speed/blob/?bytes={int(n)}"


def examine(mt, speed=True, cap_mb=25, box_ips=()):
    out = {"pk": str(mt.pk), "name": mt.name, "host": mt.host, "ok": False}
    try:
        with routeros.api(mt, timeout=20) as c:
            res = (_rows(c, "/system/resource") or [{}])[0]
            out.update(ok=True, board=res.get("board-name", ""), version=res.get("version", ""),
                       cpu_count=res.get("cpu-count"), cpu_idle=cpu(c))
            routes = _rows(c, "/ip/route")
            port, gw = uplink(routes)
            out.update(uplink=port, gateway=gw, via_box=bool(gw and (gw in box_ips or gw == (mt.box_address or ""))))
            if port:
                mon = []
                with contextlib.suppress(Exception):
                    mon = list(c.get_resource("/interface/ethernet").call("monitor", {"numbers": port, "once": ""}) or [])
                m0 = (mon or [{}])[0] or {}
                out["uplink_rate"] = m0.get("rate", "")
                out["uplink_duplex"] = m0.get("full-duplex", "")
                st = (_rows(c, "/interface", name=port) or [{}])[0]
                errs = 0
                for k in ("rx-error", "tx-error", "rx-fcs-error", "rx-drop", "tx-drop"):
                    with contextlib.suppress(ValueError, TypeError):
                        errs += int(st.get(k) or 0)
                out["uplink_errors"] = errs
                with contextlib.suppress(ValueError, TypeError):
                    out["uplink_packets"] = int(st.get("rx-packet") or 0) + int(st.get("tx-packet") or 0)
            filt = _rows(c, "/ip/firewall/filter")
            out["fasttrack"] = any(r.get("action") == "fasttrack-connection" and _on(r) for r in filt)
            out["hotspot"] = any(_on(r) for r in _rows(c, "/ip/hotspot"))
            active = 0
            with contextlib.suppress(Exception):
                ret = list(c.get_resource("/ip/hotspot/active").call("print", {"count-only": ""}) or [])
                active = int((ret[0] or {}).get("ret") or 0) if ret else 0
            out["online"] = active or len(_rows(c, "/ip/hotspot/active"))
            queues = _rows(c, "/queue/simple")
            limits = {}
            for q in queues:
                if str(q.get("dynamic", "")).lower() in ("true", "yes") and q.get("max-limit"):
                    limits[q["max-limit"]] = limits.get(q["max-limit"], 0) + 1
            out["queues"] = len(queues)
            out["limits"] = dict(sorted(limits.items(), key=lambda x: -x[1])[:5])
            out["pcc"] = any("per-connection-classifier" in r for r in _rows(c, "/ip/firewall/mangle") if _on(r))
            out["ping"] = ping(c, "1.1.1.1", 5)
            if speed:
                out["from_box"] = adaptive(mt, c, lambda n: box_url(mt, n), cap_mb=cap_mb)
                out["from_net"] = adaptive(mt, c, lambda n: NET_URL.format(n=n), cap_mb=cap_mb)
                out["cpu_load"] = max([x for x in (out["from_box"].get("cpu_max"), out["from_net"].get("cpu_max"))
                                       if x is not None] or [out.get("cpu_idle")])
    except Exception as e:                                # noqa: BLE001
        out["error"] = routeros.router_message(e)
    if mt.balance:
        out["balance"] = {"method": mt.balance.get("method"),
                          "wans": [{"iface": w["iface"], "weight": w.get("weight", 1)} for w in mt.balance.get("wans", [])]}
    return out


def denied(e):
    """RouterOS's "not enough permissions (9)": the box's user lacks a right (a policy of its group)."""
    return "not enough permissions" in str(e).lower()


def rights(mt, c, need="sniff"):
    """What the box's user may not do, and how to give it: {"group", "missing", "line"} (line: paste as admin)."""
    users = [u for u in _rows(c, "/user") if u.get("name") == (mt.username or "")]
    group = (users[0].get("group") if users else "") or "easyhotspot"
    groups = [g for g in _rows(c, "/user/group") if g.get("name") == group]
    have = [p for p in str(groups[0].get("policy", "") if groups else "").split(",") if p and not p.startswith("!")]
    from apps.mikrotik.services.adopt import POLICY
    want = sorted(set(have or POLICY.split(",")) | {need})
    return {"group": group, "missing": need,
            "line": f'/user group set [find name="{group}"] policy={",".join(want)}'}


def counters(c, seconds=3):
    """Who uses it now without the sniff right: the hotspot's own counters read twice, else the simple queues' rates.
    Per customer: down (what the router sends them) and up, in Mbit/s."""
    def read():
        return {r.get("id"): r for r in _rows(c, "/ip/hotspot/active")}
    first = read()
    if first:
        t0 = time.monotonic()
        time.sleep(max(1, min(int(seconds), 10)))
        second, took = read(), max(0.5, time.monotonic() - t0)
        out = []
        for k, r in second.items():
            a = first.get(k)
            if not a:
                continue
            d_out, d_in = (max(0, int(r.get(f) or 0) - int(a.get(f) or 0)) for f in ("bytes-out", "bytes-in"))
            out.append({"ip": r.get("address", ""), "who": r.get("user", ""),
                        "down_mbps": round(d_out * 8 / took / 1e6, 2), "up_mbps": round(d_in * 8 / took / 1e6, 2)})
        return "hotspot", [x for x in out if x["down_mbps"] or x["up_mbps"]]
    out = []
    for q in _rows(c, "/queue/simple"):
        up, _, down = str(q.get("rate") or "0/0").partition("/")
        up, down = (int(x) if x.isdigit() else 0 for x in (up, down))
        if up or down:
            out.append({"ip": str(q.get("target", "")).split(",")[0].replace("/32", ""), "who": q.get("name", ""),
                        "down_mbps": round(down / 1e6, 2), "up_mbps": round(up / 1e6, 2)})
    return "queues", out


def torch(mt, iface="", seconds=3):
    """Who uses the router's internet now: per customer address, the speed in and out. Torch needs the "sniff" right;
    without it, the hotspot's own counters (or the simple queues) answer instead, and the page says how to grant it."""
    with routeros.api(mt, timeout=20) as c:
        if not iface:
            hs = [r for r in _rows(c, "/ip/hotspot") if _on(r)]
            iface = hs[0].get("interface", "") if hs else uplink(_rows(c, "/ip/route"))[0]
        try:
            with routeros.patient(c, seconds + 15):
                rows = list(c.get_resource("/tool").call("torch", {"interface": iface, "src-address": "0.0.0.0/0",
                                                                   "duration": str(int(seconds))}) or [])
        except Exception as e:                            # noqa: BLE001 — RouterOS's trap, whatever its class
            if not denied(e):
                raise
            how, got = counters(c, seconds)
            need = rights(mt, c)
            return {"iface": iface, "how": how, "rows": sorted(got, key=lambda r: -(r["down_mbps"] + r["up_mbps"]))[:40],
                    "note": ("The box's user on this router has no “sniff” right, which Torch needs, so this is "
                             + ("the hotspot's own counters (hotspot customers only)." if how == "hotspot"
                                else "the speed of its simple queues.")),
                    "grant": need}
    by = {}
    for r in rows:
        ip = r.get("src-address") or ""
        if not ip or ip.startswith("0.0.0.0"):
            continue
        tx, rx = (int(r.get(k) or 0) if str(r.get(k) or "0").isdigit() else 0 for k in ("tx", "rx"))
        cur = by.setdefault(ip, [0, 0])
        cur[0], cur[1] = max(cur[0], tx), max(cur[1], rx)
    # on the customers' side, what the router sends them (tx) is their download
    out = [{"ip": ip, "down_mbps": round(v[0] / 1e6, 2), "up_mbps": round(v[1] / 1e6, 2)} for ip, v in by.items()]
    return {"iface": iface, "how": "torch", "rows": sorted(out, key=lambda r: -(r["down_mbps"] + r["up_mbps"]))[:40]}
