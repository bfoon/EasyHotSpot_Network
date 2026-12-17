"""TapTap App & site control on EasyHotSpot.

TapTap sends a MikroTik the same thing every time (its core/app_control.py): an address list per rule with the
service's site names (TT-APP-<n>), filter rules tagged "TT-APP …" (allow / block by that list or by the HTTPS server
name, QUIC off), mangle marks + PCQ queue types for "slow down", and a few FastTrack guards. The box keeps those rows
as TapTap wrote them (so TapTap's own remove/print/find work) and turns them into its own firewall here:

* the lists' site names are filled in by the box's DNS as clients look them up (dnsmasq nftset — like the router
  resolving the names itself); HTTPS server-name rows add their names to the same list (a name covers its
  sub-domains, the way the server-name patterns do);
* Allow skips the app blocks (the hotspot login still applies), Block drops both ways, QUIC drops UDP 443;
* Slow down polices each device to the queue type's PCQ rate, download and upload separately;
* times (RouterOS time=) become the firewall's own day/hour match, so schedules hold without TapTap.

build() → {"rules": [...], "domains": {address list: [names]}} for the config builder (engine/nft.py renders it).
"""
import re

TAG = "TT-APP"
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def al_name(ros_list):
    """A RouterOS list name as the box's address list (lowercase, digits, _)."""
    return re.sub(r"[^a-z0-9_]", "_", str(ros_list or "").strip().lower())[:30].strip("_") or "taptap"


def schedule(t):
    """RouterOS time= ("08:00:00-17:00:00,mon,tue" · "mon,fri" · "") → the box's schedule, or None (always)."""
    t = str(t or "").strip()
    if not t:
        return None
    days, start, end = [], None, None
    for part in t.split(","):
        part = part.strip().lower()
        if part in DAYS:
            days.append(DAYS[part])
        else:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?-(\d{1,2}):(\d{2})(?::(\d{2}))?", part.replace("h", ":00"))
            if m:
                start = f"{int(m.group(1)):02d}:{m.group(2)}"
                end = f"{int(m.group(4)):02d}:{m.group(5)}"
                if m.group(6) and m.group(6) != "00":   # 23:59:59 → up to the end of the minute
                    end += f":{m.group(6)}"
    if not days and not start:
        return None
    return {"days": sorted(set(days)), "start": start, "end": end}


def _rate_kbit(v):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmMgG]?)\s*", str(v or ""))
    if not m:
        return 0
    n = float(m.group(1))
    return int(n * {"": 0.001, "k": 1, "m": 1000, "g": 1000000}[m.group(2).lower()])


def _on(row):
    return str(row.get("disabled", "false")).lower() not in ("true", "yes")


def _site(pattern):
    """An HTTPS server-name pattern ("*.facebook.com", "*fbcdn.net") as the site name it covers, or ""."""
    p = str(pattern or "").strip().lower().lstrip("*").lstrip(".")
    return p if re.fullmatch(r"([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", p) else ""


def build(rows_filter=None, rows_mangle=None, rows_qtype=None):
    if rows_filter is None:
        from .models import RosObject
        rows_filter = [o.data for o in RosObject.objects.filter(path="/ip/firewall/filter")]
        rows_mangle = [o.data for o in RosObject.objects.filter(path="/ip/firewall/mangle")]
        rows_qtype = [o.data for o in RosObject.objects.filter(path="/queue/type")]
    mine = lambda rows: [r for r in rows or [] if str(r.get("comment", "")).startswith(TAG) and _on(r)]  # noqa: E731
    flt, mng = mine(rows_filter), mine(rows_mangle)
    rates = {str(q.get("name", "")): _rate_kbit(q.get("pcq-rate") or q.get("rate")) for q in rows_qtype or []}

    # which list each TapTap rule (by its comment) works on: server-name rows add their names to it
    list_of = {}
    for r in flt + mng:
        lst = r.get("dst-address-list")
        if lst and lst != "TT-APP-LAN":
            list_of.setdefault(r.get("comment"), al_name(lst))
    domains = {}
    rules, seen = [], set()

    def add(rule):
        key = tuple(sorted((k, str(v)) for k, v in rule.items()))
        if key not in seen:
            seen.add(key)
            rules.append(rule)

    for r in flt:
        if r.get("chain", "forward") != "forward" or r.get("connection-bytes") or r.get("connection-mark"):
            continue                                     # FastTrack guards: the box has no FastTrack
        act = {"accept": "allow", "drop": "block", "reject": "block"}.get(r.get("action"))
        if not act:
            continue
        base = {"schedule": schedule(r.get("time")), "auth": r.get("hotspot") == "auth"}
        if r.get("tls-host"):
            name, lst = _site(r["tls-host"]), list_of.get(r.get("comment"))
            if name and lst:
                domains.setdefault(lst, set()).add(name)
            continue
        if r.get("dst-address-list"):
            add({"kind": act, "list": al_name(r["dst-address-list"]), **base})
        elif act == "block" and r.get("protocol") == "udp" and str(r.get("dst-port")) == "443":
            add({"kind": "quic", **base})

    for r in mng:
        if r.get("action") != "mark-connection" or not r.get("dst-address-list"):
            continue
        mark = str(r.get("new-connection-mark") or "")
        down, up = rates.get(mark + "-d", 0), rates.get(mark + "-u", 0)
        if down or up:
            add({"kind": "slow", "list": al_name(r["dst-address-list"]), "down_kbit": down, "up_kbit": up,
                 "schedule": schedule(r.get("time")), "auth": r.get("hotspot") == "auth"})

    order = {"allow": 0, "block": 1, "quic": 2, "slow": 3}
    rules.sort(key=lambda x: order[x["kind"]])
    return {"rules": rules, "domains": {k: sorted(v) for k, v in domains.items()}}
