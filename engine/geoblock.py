"""Country blocking in the firewall: its own nftables table, ``inet ehs_geo``, apart from the box's main one.

The main table is rebuilt at every Apply; this one is not touched by it, and a block takes effect the moment it is
saved (agent/geoblock.py loads it, apps/security/services/geoblock.py says what it holds):

* **knock** (prerouting, before anything else): a *new* connection from a blocked country to the box or to one of its
  port forwards is dropped. Answers to what the box or a customer opened (``ct state`` established) always pass, so
  the box keeps its updates, TapTap and DNS wherever they are.
* **going** (forward, before the main filter): a customer's *new* connection to a blocked country is refused
  (an "administratively prohibited" answer: the app gives up at once instead of waiting).
* **only**: knocks are let in from the chosen countries only.
* ``allow`` — never blocked: private networks, the admin's address, the Shield's whitelist, TapTap, the box's lines,
  its DNS, its MikroTik routers, whatever the owner adds. ``open`` ports stay reachable from everywhere (the phone
  app's WireGuard, the partners' tunnels).
* *watch*: a rule that only counts — what it would have stopped — so a block can be tried before it is made.
Every rule counts (``comment "geo:CC:in"`` …), and agent/geoblock.py reads the counters back.
IPv4 only: the country table is IPv4 (apps/analytics/geo.py).
"""
import ipaddress
import re

TABLE = "ehs_geo"
ALWAYS = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
          "192.168.0.0/16", "224.0.0.0/4", "255.255.255.255")
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_CC = re.compile(r"^[A-Z]{2}$")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_IFACE = re.compile(r"^[A-Za-z0-9_.:@*-]{1,15}$")


def _ranges(cc):
    from apps.analytics import geo
    return geo.ranges(cc)


def _els(ranges):
    out = []
    for a, b in ranges:
        x = str(ipaddress.IPv4Address(a))
        out.append(x if a == b else f"{x}-{ipaddress.IPv4Address(b)}")
    return out


def _allow(entries):
    out = list(ALWAYS)
    for e in entries or ():
        try:
            n = ipaddress.ip_network(str(e).strip(), strict=False)
        except ValueError:
            continue
        if n.version == 4:
            out.append(str(n.network_address) if n.prefixlen == 32 else str(n))
    return out


def schedule(rule):
    """nft words for "only at these hours / on these days" ('' = always). 22:00–06:00 goes over midnight."""
    out = []
    days = sorted({int(d) for d in rule.get("days") or [] if str(d).isdigit() and 0 <= int(d) <= 6})
    if days and len(days) < 7:
        out.append("meta day { " + ", ".join(f'"{DAYS[d]}"' for d in days) + " }")
    start, end = rule.get("start") or "", rule.get("end") or ""
    if _HHMM.match(start) and _HHMM.match(end) and start != end:
        out.append(f'meta hour "{start}"-"{end}"' if start < end else f'meta hour != "{end}"-"{start}"')
    return (" ".join(out) + " ") if out else ""


def _ifs(names):
    names = [n for n in names or () if _IFACE.match(str(n))]
    return "{ " + ", ".join(f'"{n}"' for n in names) + " }" if names else ""


def render(spec):
    """The whole table as an ``nft -f`` script. spec (apps/security/services/geoblock.py spec()):
    {on, allow: [addr|net], open: [[proto, port]], rules: [{cc, in, out, watch, hs_only, days, start, end}],
     only: {ccs: [...], watch} | None, hs_ifaces: [...]}  — off, or nothing to do: the table is taken away."""
    head = [f"table inet {TABLE}", f"delete table inet {TABLE}"]
    rules = [r for r in (spec.get("rules") or []) if _CC.match(str(r.get("cc", ""))) and (r.get("in") or r.get("out"))]
    only = spec.get("only") or None
    only_ccs = sorted({c for c in (only or {}).get("ccs") or [] if _CC.match(str(c))}) if only else []
    if not spec.get("on") or not (rules or only_ccs):
        return "\n".join(head) + "\n"
    L = head + [f"table inet {TABLE} {{"]
    a = L.append
    a("  set allow { type ipv4_addr; flags interval; auto-merge; elements = { " + ", ".join(_allow(spec.get("allow"))) + " } }")
    used = sorted({r["cc"] for r in rules})
    for cc in used:
        els = _els(_ranges(cc))
        a(f"  set c_{cc.lower()} {{ type ipv4_addr; flags interval;" + (f" elements = {{ {', '.join(els)} }};" if els else "") + " }")
    if only_ccs:
        merged = sorted(r for cc in only_ccs for r in _ranges(cc))
        els = _els(merged)
        a("  set only { type ipv4_addr; flags interval;" + (f" elements = {{ {', '.join(els)} }};" if els else "") + " }")

    a("  chain knock {")
    a("    type filter hook prerouting priority -170; policy accept;")
    a("    ct state != new return")
    a("    ip saddr @allow return")
    opened = {}
    for proto, port in spec.get("open") or ():
        if proto in ("tcp", "udp") and str(port).isdigit() and 0 < int(port) < 65536:
            opened.setdefault(proto, set()).add(int(port))
    for proto, ps in sorted(opened.items()):
        a(f"    {proto} dport {{ {', '.join(str(p) for p in sorted(ps))} }} return comment \"geo: open to every country\"")
    for r in rules:
        if r.get("in"):
            verdict = "" if r.get("watch") else " drop"
            a(f"    ip saddr @c_{r['cc'].lower()} {schedule(r)}counter{verdict} comment \"geo:{r['cc']}:in\"")
    if only_ccs:
        verdict = "" if only.get("watch") else " drop"
        a(f"    ip saddr != @only counter{verdict} comment \"geo:*:only\"")
    a("  }")

    hs = _ifs(spec.get("hs_ifaces"))
    going = [r for r in rules if r.get("out") and (hs or not r.get("hs_only"))]
    if going:
        a("  chain going {")
        a("    type filter hook forward priority -5; policy accept;")
        a("    ct state != new return")
        a("    ip daddr @allow return")
        for r in going:
            who = f"iifname {hs} " if r.get("hs_only") else ""
            verdict = "" if r.get("watch") else " reject with icmpx admin-prohibited"
            a(f"    {who}ip daddr @c_{r['cc'].lower()} {schedule(r)}counter{verdict} comment \"geo:{r['cc']}:out\"")
        a("  }")
    a("}")
    return "\n".join(L) + "\n"


def counters(nft_json):
    """``nft -j list chain`` output(s) → {"CN:in": packets, "*:only": packets, …}."""
    import json
    out = {}
    docs = nft_json if isinstance(nft_json, list) else [nft_json]
    for doc in docs:
        try:
            items = json.loads(doc or "{}").get("nftables") or []
        except (TypeError, ValueError):
            continue
        for it in items:
            rule = it.get("rule") if isinstance(it, dict) else None
            if not rule or not str(rule.get("comment", "")).startswith("geo:"):
                continue
            key = rule["comment"][4:]
            for e in rule.get("expr") or []:
                if isinstance(e, dict) and "counter" in e:
                    out[key] = out.get(key, 0) + int((e["counter"] or {}).get("packets") or 0)
    return out
