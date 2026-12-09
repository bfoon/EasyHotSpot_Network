"""Builds apps/analytics/data/ipv4-country.bin, the box's offline IP → country table (run on a developer machine):

    npm pack @ip-location-db/geo-whois-asn-country && tar xzf ip-location-db-geo-whois-asn-country-*.tgz
    python3 build_geo.py package/geo-whois-asn-country-ipv4-num.csv ../ipv4-country.bin

Data: NRO statistics + whois + ASN, via ip-location-db (CC BY 4.0, attribution to nro.net).
Format: b"EHSGEO1\\n", one JSON line (country codes, source, date), then zlib of: N uint32 LE deltas of the range
starts (every address from a start to the next start belongs to that range) followed by N uint8 country indexes
(0 = unknown).  About 400 KB for the whole IPv4 space.
"""
import csv
import datetime
import json
import struct
import sys
import zlib


def build(src, dest, version=""):
    rows = sorted((int(a), int(b), cc) for a, b, cc in csv.reader(open(src)))
    merged = []
    for a, b, cc in rows:
        if merged and merged[-1][2] == cc and merged[-1][1] + 1 >= a:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b, cc])
    codes = sorted({cc for _, _, cc in merged})
    idx = {c: i + 1 for i, c in enumerate(codes)}
    starts, cidx, end = [], [], -1
    for a, b, cc in merged:
        if a > end + 1:
            starts.append(end + 1)
            cidx.append(0)
        starts.append(a)
        cidx.append(idx[cc])
        end = b
    if end < 2 ** 32 - 1:
        starts.append(end + 1)
        cidx.append(0)
    deltas = [starts[0]] + [starts[i] - starts[i - 1] for i in range(1, len(starts))]
    body = zlib.compress(struct.pack(f"<{len(deltas)}I", *deltas) + bytes(cidx), 9)
    head = {"codes": codes, "n": len(starts), "source": "NRO via ip-location-db (CC BY 4.0, nro.net)",
            "version": version or datetime.date.today().isoformat()}
    with open(dest, "wb") as f:
        f.write(b"EHSGEO1\n" + json.dumps(head).encode() + b"\n" + body)
    return len(starts)


if __name__ == "__main__":
    print(build(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""), "ranges")
