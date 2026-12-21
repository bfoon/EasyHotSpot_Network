"""Where an internet address is, offline: country by IPv4 address (data/ipv4-country.bin, NRO via ip-location-db,
CC BY 4.0) and each country's name and position on the world map (data/countries.json, Natural Earth).
Nothing is looked up on the internet: the box never tells anyone which addresses its customers visit."""
import bisect
import functools
import ipaddress
import json
import math
import struct
import zlib
from array import array
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
LOCAL = "LAN"          # private, carrier-grade NAT, link-local and loopback addresses
_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
                                                "169.254.0.0/16", "127.0.0.0/8", "0.0.0.0/8", "224.0.0.0/4",
                                                "255.255.255.255/32")]


@functools.lru_cache(maxsize=1)
def _table():
    raw = (DATA / "ipv4-country.bin").read_bytes()
    if not raw.startswith(b"EHSGEO1\n"):
        raise ValueError("not an EasyHotSpot country table")
    nl = raw.index(b"\n", 8)
    head = json.loads(raw[8:nl])
    body = zlib.decompress(raw[nl + 1:])
    n = head["n"]
    deltas = struct.unpack(f"<{n}I", body[:4 * n])
    starts, s = array("I"), 0
    for d in deltas:
        s += d
        starts.append(s)
    return head, starts, body[4 * n:]


@functools.lru_cache(maxsize=1)
def _countries():
    return json.loads((DATA / "countries.json").read_text())


def info():
    head, starts, _ = _table()
    return {"ranges": len(starts), "countries": len(head["codes"]), "source": head["source"], "version": head["version"]}


@functools.lru_cache(maxsize=65536)
def country(ip):
    """Two-letter country code, LAN for local addresses, "" when unknown (or IPv6, for now)."""
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return ""
    if a.version != 4:
        return LOCAL if (a.is_private or a.is_link_local or a.is_loopback) else ""
    if any(a in n for n in _PRIVATE):
        return LOCAL
    head, starts, idx = _table()
    i = bisect.bisect_right(starts, int(a)) - 1
    k = idx[i] if i >= 0 else 0
    return head["codes"][k - 1] if k else ""


@functools.lru_cache(maxsize=64)
def ranges(cc):
    """Every IPv4 range of a country, merged: ((first, last), ...) as integers, in order — what the firewall needs to
    block it (engine/geoblock.py). () for an unknown code."""
    head, starts, idx = _table()
    try:
        k = head["codes"].index(str(cc).upper()) + 1
    except ValueError:
        return ()
    n, out = len(starts), []
    for i in range(n):
        if idx[i] != k:
            continue
        a, b = starts[i], (starts[i + 1] - 1) if i + 1 < n else 0xFFFFFFFF
        if b < a:                       # an empty entry (two starts alike): country() never lands on it either
            continue
        if out and out[-1][1] + 1 == a:
            out[-1][1] = b
        else:
            out.append([a, b])
    return tuple((a, b) for a, b in out)


def codes():
    """The country codes the table knows (two letters each)."""
    return tuple(_table()[0]["codes"])


def name(cc):
    if cc == LOCAL:
        return "Local network"
    c = _countries()["countries"].get(cc)
    return c[0] if c else (cc or "Unknown")


def flag(cc):
    """The flag emoji of a country code (shown as two letters where the system has no flag font)."""
    if not cc or len(cc) != 2 or not cc.isalpha() or cc == LOCAL:
        return ""
    return "".join(chr(0x1F1E6 + ord(ch) - 65) for ch in cc.upper())


def point(cc):
    """(x, y) of a country's centre on the world map, or None."""
    c = _countries()["countries"].get(cc)
    return (c[3], c[4]) if c and c[3] is not None else None


# Equal Earth — the projection the world map was drawn with (data/build/build_world.mjs, d3.geoEqualEarth)
_A1, _A2, _A3, _A4, _M = 1.340264, -0.081106, 0.000893, 0.003796, math.sqrt(3) / 2


def project(lat, lon):
    """(x, y) on the world map of any place, e.g. the box's own location."""
    p = _countries()["projection"]
    lam, phi = math.radians(lon), math.radians(lat)
    l = math.asin(_M * math.sin(phi))
    l2 = l * l
    l6 = l2 * l2 * l2
    x = lam * math.cos(l) / (_M * (_A1 + 3 * _A2 * l2 + l6 * (7 * _A3 + 9 * _A4 * l2)))
    y = l * (_A1 + _A2 * l2 + l6 * (_A3 + _A4 * l2))
    return round(x * p["k"] + p["t"][0], 1), round(-y * p["k"] + p["t"][1], 1)


def home_from_timezone(tz):
    """Where the box probably is, from its time zone (the system's zone1970.tab has each zone's city)."""
    for tab in ("/usr/share/zoneinfo/zone1970.tab", "/usr/share/zoneinfo/zone.tab"):
        try:
            lines = Path(tab).read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            if line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 3 and parts[2] == tz:
                return _iso6709(parts[1]), parts[0].split(",")[0]
    return None, ""


def _iso6709(s):
    """+1328-01639 → (13.47, -16.65)"""
    import re
    m = re.match(r"([+-]\d{4,6})([+-]\d{5,7})", s)
    if not m:
        return None

    def part(v, deg):
        sign = -1 if v[0] == "-" else 1
        v = v[1:]
        d, rest = int(v[:deg]), v[deg:]
        mins = int(rest[:2])
        secs = int(rest[2:4]) if len(rest) >= 4 else 0
        return sign * (d + mins / 60 + secs / 3600)
    return round(part(m.group(1), 2), 3), round(part(m.group(2), 3), 3)
