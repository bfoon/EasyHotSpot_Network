"""Country blocking (Shield › Country blocking).

* what the firewall holds — spec() for agent/geoblock.py, which loads engine/geoblock.py's table at once;
* what is never blocked — exceptions(): the admin's own address, the Shield's whitelist, TapTap, the box's lines and
  DNS, its MikroTik routers, what the owner adds; open_ports(): the phone app's tunnel stays reachable;
* what a block would cost before it is made — impact(): knocks and attacks from there, the customers' traffic to it
  (how much, what, how many vouchers and devices), in the last 7 days, and a plain verdict;
* which countries only knock — suggestions(); what each block stopped — tick() reads the counters every minute,
  ends timed blocks and keeps the firewall in step.
"""
import collections
import datetime
import ipaddress
import logging
import re

from django.core.cache import cache
from django.db.models import Count, Sum
from django.utils import timezone

from ..models import CountryBlock, GeoSettings

log = logging.getLogger("ehs.security")
DAYS = 7
LAST_KEY = "security:geo:last"
STATS_KEY = "security:geo:world"
_CC = re.compile(r"^[A-Z]{2}$")


# ---------------------------------------------------------------------------------------------------- where we are
def home_cc():
    """The box's own country (from its time zone) — blocking it needs a second thought."""
    from django.conf import settings
    from apps.analytics import geo
    try:
        return geo.home_from_timezone(settings.TIME_ZONE)[1] or ""
    except Exception:                                       # noqa: BLE001
        return ""


def valid_cc(cc):
    from apps.analytics import geo
    cc = str(cc or "").upper().strip()
    return cc if _CC.match(cc) and cc in geo.codes() else ""


def _public4(v):
    try:
        a = ipaddress.ip_network(str(v).strip(), strict=False)
    except ValueError:
        return None
    if a.version != 4 or a.is_private or a.is_loopback or a.is_link_local or a.is_multicast:
        return None
    return a


# ---------------------------------------------------------------------------------------------------- never blocked
def exceptions(you=None):
    """[(address or network, why)] — public IPv4 only (private networks are never blocked anyway)."""
    from apps.analytics import geo
    out, seen = [], set()

    def add(v, why):
        n = _public4(v)
        if n is None:
            return
        k = str(n.network_address) if n.prefixlen == 32 else str(n)
        if k not in seen:
            seen.add(k)
            cc = geo.country(str(n.network_address))
            out.append({"addr": k, "why": why, "cc": cc if cc and cc != geo.LOCAL else ""})

    if you:
        add(you, "you, signed in now")
    try:
        from .response import ADMIN_IPS_KEY
        for ip in (cache.get(ADMIN_IPS_KEY) or {}):
            add(ip, "an administrator signed in from here lately")
    except Exception:                                       # noqa: BLE001
        pass
    for line in GeoSettings.get().allow_list():
        add(line, "you added it")
    try:
        from ..models import SecuritySettings
        for w in SecuritySettings.get().whitelist_list():
            add(w, "in the Shield whitelist")
    except Exception:                                       # noqa: BLE001
        pass
    try:
        from apps.firewall.models import FirewallSettings
        fs = FirewallSettings.get()
        for src in (getattr(fs, "mgmt_allow_from", "") or "").replace(",", "\n").splitlines():
            add(src, "management is allowed from it")
    except Exception:                                       # noqa: BLE001
        pass
    try:
        from apps.network.models import NetworkSettings, WanLink
        for w in WanLink.objects.all():
            add(w.gateway, f"the gateway of the line {w.name}")
            add((w.address or "").split("/")[0], f"the line {w.name}")
        ns = NetworkSettings.get()
        ups = getattr(ns, "dns_upstream", "") or getattr(ns, "upstream_dns", "") or ""
        for d in ups.replace(",", " ").split():
            add(d, "an upstream DNS server")
    except Exception:                                       # noqa: BLE001
        pass
    try:
        from .response import taptap_ips
        for ip in taptap_ips():
            add(ip, "TapTap (updates, Link, check-ins)")
    except Exception:                                       # noqa: BLE001
        pass
    try:
        from apps.mikrotik.models import MikroTik
        for name, host, nas_ip, setup in MikroTik.objects.values_list("name", "host", "nas_ip", "setup"):
            for h in [host, nas_ip, *(((setup or {}).get("addresses")) or [])]:
                add(str(h or "").split("/")[0], f"the MikroTik {name}")
    except Exception:                                       # noqa: BLE001
        pass
    return out


def open_ports():
    """[(proto, port, why)] reachable from every country whatever is blocked."""
    out = []
    try:
        from apps.core.modules import is_enabled
        if is_enabled("link"):
            from apps.link.models import LinkSettings
            out.append(("udp", int(LinkSettings.get().port), "the phone app's tunnel (EHS Link)"))
    except Exception:                                       # noqa: BLE001
        pass
    return out


# ---------------------------------------------------------------------------------------------------- the firewall
def live(now=None):
    now = now or timezone.now()
    return CountryBlock.objects.exclude(until__lte=now)


def spec(you=None, now=None):
    from apps.core.modules import is_enabled
    from apps.network.models import Network
    ss = GeoSettings.get()
    rules = [{"cc": b.cc, "in": b.knocks, "out": b.going, "watch": b.watch, "hs_only": b.who == "hotspot",
              "days": sorted(int(d) for d in b.days or []), "start": b.start, "end": b.end}
             for b in live(now)]
    only = ({"ccs": sorted(ss.only), "watch": ss.only_mode == "watch"} if ss.only_on and ss.only else None)
    return {"on": bool(not ss.paused and is_enabled("security")),
            "allow": sorted(e["addr"] for e in exceptions(you)),
            "open": [[p, n] for p, n, _ in open_ports()], "rules": rules, "only": only,
            "hs_ifaces": sorted(set(Network.objects.filter(zone="hotspot").values_list("iface", flat=True)))}


def sync(you=None, force=False):
    """Make the firewall hold what the database says. → the agent's answer, or {"error": ...}."""
    from agent import client as agent
    ss = GeoSettings.get()
    try:
        res = agent.call("geo_apply", spec=spec(you), force=force, timeout=300)
    except agent.AgentError as e:
        GeoSettings.objects.filter(pk=ss.pk).update(error=str(e)[:300])
        log.warning("country blocks: %s", e)
        return {"error": str(e)}
    upd = {"error": ""}
    if res.get("changed"):
        upd["applied_at"] = timezone.now()
    GeoSettings.objects.filter(pk=ss.pk).update(**upd)
    return res


def tick(now=None):
    """Every minute: timed blocks end, the counters are added up, the firewall kept in step."""
    from agent import client as agent
    now = now or timezone.now()
    ended = list(CountryBlock.objects.filter(until__lte=now).values_list("cc", flat=True))
    if ended:
        CountryBlock.objects.filter(cc__in=ended).delete()
        log.info("country blocks ended: %s", ", ".join(ended))
    try:
        st = agent.call("geo_status", timeout=30)
    except agent.AgentError:
        st = {}
    count(st)
    res = sync()
    return {"ended": ended, "sync": res}


def count(status):
    """Adds what the rules stopped since the last look (the counters start again when the table is reloaded)."""
    now = (status or {}).get("counters") or {}
    last = cache.get(LAST_KEY) or {}
    same_load = last.get("_at") == (status or {}).get("at")
    blocks = {b.cc: b for b in CountryBlock.objects.all()}
    ss = GeoSettings.get()
    changed = set()
    for key, n in now.items():
        before = (last.get(key) or 0) if same_load else 0
        d = n - before if n >= before else n
        if d <= 0:
            continue
        cc, _, side = key.partition(":")
        if cc == "*" and side == "only":
            ss.stopped_only += d
            changed.add("only")
        elif cc in blocks:
            b = blocks[cc]
            if side == "in":
                b.stopped_in += d
            elif side == "out":
                b.stopped_out += d
            changed.add(cc)
    for cc in changed - {"only"}:
        blocks[cc].save(update_fields=["stopped_in", "stopped_out", "updated"])
    if "only" in changed:
        ss.save(update_fields=["stopped_only", "updated"])
    cache.set(LAST_KEY, {**now, "_at": (status or {}).get("at")}, 86400)
    return changed


# ---------------------------------------------------------------------------------------------------- what it costs
def _rows(kind, now):
    from apps.analytics import queries
    return queries._rows(kind, f"{DAYS}d", "all", now)


def world(now=None):
    """Per country, the last 7 days: knocks (connections the flow meter saw coming in), attacks (the Shield's events)
    and the customers' traffic to it — for the map and the suggestions. Kept 5 minutes."""
    hit = cache.get(STATS_KEY)
    if hit is not None and now is None:
        return hit
    from apps.analytics import geo, threats
    now = now or timezone.now()
    out = collections.defaultdict(lambda: {"knocks": 0, "attacks": 0, "bytes": 0})
    tot = {"knocks": 0, "attacks": 0, "bytes": 0}
    try:
        for cc, n in _rows("in_country", now).values("key").annotate(n=Sum("flows")).values_list("key", "n"):
            if _CC.match(cc or ""):
                out[cc]["knocks"] += n or 0
                tot["knocks"] += n or 0
        for cc, b in _rows("country", now).values("key").annotate(b=Sum("bytes")).values_list("key", "b"):
            if _CC.match(cc or ""):
                out[cc]["bytes"] += b or 0
        tot["bytes"] = sum(_rows("total", now).values_list("bytes", flat=True)) or sum(v["bytes"] for v in out.values())
    except Exception:                                       # noqa: BLE001 - no traffic analytics: attacks only
        log.debug("geo world: no traffic numbers", exc_info=True)
    since = now - datetime.timedelta(days=DAYS)
    for ip, n in (threats._threats().filter(ts__gte=since).values("src_ip").annotate(n=Count("id"))
                  .values_list("src_ip", "n")[:20000]):
        cc = geo.country(ip)
        if _CC.match(cc or ""):
            out[cc]["attacks"] += n
            tot["attacks"] += n
    res = {"countries": dict(out), "total": tot, "days": DAYS}
    cache.set(STATS_KEY, res, 300)
    return res


def impact(cc, now=None):
    """What blocking ``cc`` would have done in the last 7 days, and a verdict in words."""
    from apps.analytics import geo, queries
    now = now or timezone.now()
    w = world(now)
    c = w["countries"].get(cc, {"knocks": 0, "attacks": 0, "bytes": 0})
    t = w["total"]
    services, vouchers, devices = [], 0, 0
    try:
        svc = collections.Counter()
        for key, b in (_rows("svc_cc", now).filter(key__endswith="|" + cc).values("key").annotate(b=Sum("bytes"))
                       .values_list("key", "b")):
            svc[key.rpartition("|")[0]] += b or 0
        services = [{"name": k, "bytes": v} for k, v in svc.most_common(3)]
        who, dev = set(), set()
        for key in (_rows("cube", now).filter(key__regex=r"^[^|]*\|[^|]*\|" + cc + r"\|").values_list("key", flat=True)
                    .distinct()):
            parts = key.split("|")
            if parts[0] not in ("-", "*"):
                who.add(parts[0])
            if parts[1] != "*":
                dev.add(parts[1])
        vouchers, devices = len(who), len(dev)
    except Exception:                                       # noqa: BLE001
        pass
    share = round(100 * c["bytes"] / t["bytes"], 2) if t["bytes"] else 0
    knock_share = round(100 * c["knocks"] / t["knocks"], 1) if t["knocks"] else 0
    home = home_cc()
    verdict, tone = _verdict(cc, home, c, share, services, vouchers)
    return {"cc": cc, "name": geo.name(cc), "flag": geo.flag(cc), "days": DAYS, "knocks": c["knocks"],
            "knock_share": knock_share, "attacks": c["attacks"], "bytes": c["bytes"], "share": share,
            "bytes_text": queries._human(c["bytes"]), "services": services, "vouchers": vouchers, "devices": devices,
            "home": cc == home, "verdict": verdict, "tone": tone}


def _pct(share):
    return f"{share:.0f}" if share >= 10 else f"{share:.1f}" if share >= 1 else f"{share:.2g}"


def _verdict(cc, home, c, share, services, vouchers):
    what = services[0]["name"] if services else ""
    if cc == home:
        return ("This is the box's own country. Its knocks include your own phone on mobile data and anyone you "
                "work with nearby; blocking customers going there cuts local sites, banks and mobile money."), "bad"
    if share >= 5:
        return (f"Careful: {_pct(share)}% of your customers' traffic goes there"
                + (f" — mostly {what}" if what else "")
                + (f", for {vouchers} voucher{'s' if vouchers != 1 else ''}" if vouchers else "")
                + ". Block its knocks if you like; keep customers going there."), "bad"
    if c["knocks"] or c["attacks"]:
        if share < 0.05:
            return "Safe to block: it knocks, and your customers hardly ever go there.", "good"
        return (f"It knocks, and {_pct(share)}% of your customers' traffic goes there"
                + (f" ({what})" if what else "") + ": block its knocks, think twice about customers going there."), "warn"
    if share:
        return (f"No knocks from there; {_pct(share)}% of your customers' traffic goes there"
                + (f" ({what})" if what else "") + "."), "warn"
    return "Nothing from or to there in the last 7 days.", "info"


def suggestions(limit=12, now=None):
    """Countries that knock (or attack) and that customers hardly use — the ones to block first."""
    from apps.analytics import geo
    w = world(now)
    t = w["total"]
    blocked = set(CountryBlock.objects.filter(knocks=True).values_list("cc", flat=True))
    home = home_cc()
    rows = []
    for cc, c in w["countries"].items():
        if cc in blocked or cc == home:
            continue
        share = 100 * c["bytes"] / t["bytes"] if t["bytes"] else 0
        if (c["knocks"] >= 20 or c["attacks"] >= 3) and share < 0.05:
            rows.append({"cc": cc, "name": geo.name(cc), "flag": geo.flag(cc), "knocks": c["knocks"],
                         "attacks": c["attacks"], "share": round(share, 3)})
    rows.sort(key=lambda r: -(r["knocks"] + 50 * r["attacks"]))
    return rows[:limit]


# ---------------------------------------------------------------------------------------------------- the web cache
def proxy_rules(now=None):
    """For the web cache (apps/proxy): the countries customers may not go to right now — the cache fetches pages for
    them, so the firewall never sees those connections. {cc: {"hs_only"}}; {} when paused."""
    from apps.core.modules import is_enabled
    ss = GeoSettings.get()
    if ss.paused or not is_enabled("security"):
        return {}
    now = timezone.localtime(now or timezone.now())
    out = {}
    for b in live(now).filter(going=True, mode="block"):
        if active(b, now):
            out[b.cc] = {"hs_only": b.who == "hotspot"}
    return out


def active(b, now):
    """Is a block's schedule on at this moment (local time)?"""
    days = [int(d) for d in b.days or []]
    if days and len(days) < 7 and now.weekday() not in days:
        return False
    if b.start and b.end and b.start != b.end:
        hm = now.strftime("%H:%M")
        return b.start <= hm <= b.end if b.start < b.end else (hm >= b.start or hm <= b.end)
    return True
