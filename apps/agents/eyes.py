"""How an agent watches without thinking: small, plain lookups (a number, a page), once a minute or less often, shared by
all who want the same one. Only when something is really the matter the AI wakes up.

    eyes = {"any": [{"m": "cpu", "op": ">", "v": 90, "for": 10}, {"m": "incidents", "op": "rises"}, {"m": "sales_today", "op": "unusual"},
                    {"web": "https://…", "want": "up" | "text" | "change", "text": "…"}, {"clock": "07:30", "days": [0, 1, …]}],
            "every": 60 (seconds), "once": false}"""
import datetime
import hashlib
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

from django.core.cache import cache
from django.db.models import Sum
from django.utils import timezone

OPS = (">", "<", "rises", "falls", "changes", "unusual")
NOW = {">": "is over", "<": "is under", "rises": "goes up", "falls": "goes down", "changes": "changes", "unusual": "is unusual for this hour"}
SAY = {">": "is over", "<": "is under", "rises": "went up", "falls": "went down", "changes": "changed", "unusual": "is unusual for this hour"}


def _brain():
    from apps.buddy import brain
    return brain


def _sys(k):
    return lambda: _brain().metrics().get(k)


def _incidents():
    from apps.security.models import Incident
    return Incident.objects.filter(status__in=("open", "investigating")).count()


def _events(minutes, **kw):
    def fn():
        from apps.security.models import SecurityEvent
        return SecurityEvent.objects.filter(ts__gte=timezone.now() - datetime.timedelta(minutes=minutes), drill=False, **kw).count()
    return fn


def _blocked():
    from apps.security.models import BlockedHost
    return BlockedHost.objects.filter(active=True).count()


def _score():
    from apps.security.models import SecuritySettings
    return SecuritySettings.get().posture_score


def _vouchers():
    from apps.hotspot.models import Voucher
    return Voucher.objects.filter(status="unused").count()


def _alerts():
    from apps.monitoring.models import Alert
    return Alert.objects.filter(level__in=("warning", "critical"), created__gte=timezone.now() - datetime.timedelta(hours=1)).exclude(source="ai").count()


def _backup():
    from apps.backup.models import BackupFile
    b = BackupFile.objects.order_by("-created").values_list("created", flat=True).first()
    return round((timezone.now() - b).total_seconds() / 86400, 1) if b else 999


def _weak():
    from apps.codeintel.models import Finding
    return Finding.objects.filter(status="open", level__in=("critical", "high")).count()


def _hour():
    from apps.billing.models import Sale
    return float(Sale.objects.filter(created__gte=timezone.now() - datetime.timedelta(hours=1)).aggregate(v=Sum("amount"))["v"] or 0)


def _pipes():
    from apps.forge.models import Pipeline
    return Pipeline.objects.filter(status="failed", created__gte=timezone.now() - datetime.timedelta(days=1)).count()


# name: (in words, unit, module it belongs to, how to look, seconds a value stays good for all)
METRICS = {
    "cpu": ("Processor load", "%", None, _sys("cpu"), 20), "mem": ("Memory in use", "%", None, _sys("mem"), 20), "disk": ("Disk in use", "%", None, _sys("disk"), 60),
    "temp": ("Temperature", "°C", None, _sys("temp"), 20),
    "online": ("People online", "", "hotspot", lambda: _brain().online(), 20), "sales_today": ("Sales today", "money", "billing", lambda: _brain().sold(_brain().day0())[0], 60),
    "sales_hour": ("Sales in the last hour", "money", "billing", _hour, 60), "vouchers_left": ("Unused vouchers", "", "hotspot", _vouchers, 60),
    "lines_down": ("Internet lines down", "", "network", lambda: sum(1 for w in _brain().wans() if not w["up"]), 15),
    "delay": ("Delay to the internet", "ms", "network", lambda: min((w["rtt"] for w in _brain().wans() if w["up"] and w["rtt"] is not None), default=None), 20),
    "devices_down": ("Devices that do not answer", "", "devices", lambda: len(_brain().devices_down()), 20),
    "incidents": ("Open security incidents", "", "security", _incidents, 20), "attacks": ("Serious security events in 15 minutes", "", "security", _events(15, severity__lte=2), 20),
    "logins_failed": ("Suspicious sign-ins in 15 minutes", "", "security", _events(15, source__in=("ssh", "admin")), 20), "infected": ("Attacks from inside in 15 minutes", "", "security", _events(15, direction="outbound", severity__lte=3), 20),
    "honeypot": ("Visits to the honeypot in 15 minutes", "", "security", _events(15, source="honeypot"), 20),
    "blocked": ("Blocked addresses", "", "security", _blocked, 30), "score": ("Security score", "", "security", _score, 60), "alerts": ("Warnings in the last hour", "", "monitoring", _alerts, 20),
    "backup_days": ("Days since the last backup", "", "backup", _backup, 600), "weak_code": ("Serious weak spots in your code", "", "codeintel", _weak, 120), "pipelines_failed": ("Failed pipelines in a day", "", "forge", _pipes, 60),
}


def value(m):
    """One number, the same for everybody who asks within its time."""
    if m not in METRICS:
        return None

    def look():
        try:
            v = METRICS[m][3]()
            return "none" if v is None else v
        except Exception:                                      # noqa: BLE001 — a part of the box that is off or broken: nothing to see
            return "none"
    v = cache.get_or_set(f"agents:eye:{m}", look, METRICS[m][4])
    return None if v == "none" else v


def usable():
    from apps.core.modules import enabled_keys
    on = enabled_keys()
    return {k: v for k, v in METRICS.items() if v[2] is None or v[2] in on}


def show(m, v):
    if v is None:
        return "unknown"
    u = METRICS[m][1]
    if u == "money":
        return _brain().money(v)
    return f"{v:,.0f}" + (" " + u if u not in ("", "%") else u) if float(v) == int(float(v)) else f"{v:,.1f}" + (" " + u if u not in ("", "%") else u)


# ------------------------------------------------------------------ a page on the internet, or in the house
def _where(url):
    """The address behind a name; never the box itself nor a link-local one (that is where clouds keep secrets)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username:
        raise ValueError("an address begins with http:// or https://")
    try:
        ips = {ipaddress.ip_address(x[4][0].split("%")[0]) for x in socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise ConnectionError("its name is not known") from None
    for ip in ips:
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            raise ValueError("this address is not for agents")


def page(url):
    """→ {"ok", "code", "text", "why"}; small, quick, and kept a minute."""
    def look():
        import requests
        u = url
        try:
            for _ in range(4):
                _where(u)
                with requests.get(u, timeout=(6, 10), stream=True, allow_redirects=False, headers={"User-Agent": "EasyHotSpot agent"}) as r:
                    if r.is_redirect:
                        u = urljoin(u, r.headers.get("Location", ""))
                        continue
                    data = b""
                    for c in r.iter_content(16384):
                        data += c
                        if len(data) > 400_000:
                            break
                    text = re.sub(r"(?s)<(script|style|noscript).*?</\1>|<[^>]+>", " ", data.decode(r.encoding or "utf-8", "replace"))
                    return {"ok": r.status_code < 400, "code": r.status_code, "text": re.sub(r"\s+", " ", text).strip()[:100_000], "why": "" if r.status_code < 400 else f"it answers {r.status_code}"}
            return {"ok": False, "code": 0, "text": "", "why": "it sends in circles"}
        except (ValueError, ConnectionError) as e:
            return {"ok": False, "code": 0, "text": "", "why": str(e)[:120]}
        except (requests.RequestException, LookupError):
            return {"ok": False, "code": 0, "text": "", "why": "it does not answer"}
    return cache.get_or_set("agents:web:" + hashlib.sha1(url.encode()).hexdigest(), look, 50)


# ------------------------------------------------------------------ is this what we wait for?
def clean(eyes, web=True):
    """What a plan (or a model) wrote, in good order; what makes no sense falls out. ``web``: pages are allowed."""
    eyes = eyes if isinstance(eyes, dict) else {}
    out, can = [], usable()
    for c in (eyes.get("any") if isinstance(eyes.get("any"), list) else [])[:8]:
        if not isinstance(c, dict):
            continue
        if c.get("m") in can and c.get("op") in OPS:
            x = {"m": c["m"], "op": c["op"]}
            if c["op"] in (">", "<"):
                try:
                    x["v"] = float(c.get("v"))
                except (TypeError, ValueError):
                    continue
                try:
                    x["for"] = max(0, min(int(c.get("for") or 0), 1440))
                except (TypeError, ValueError):
                    x["for"] = 0
            out.append(x)
        elif web and str(c.get("web") or "").startswith(("http://", "https://")) and c.get("want", "up") in ("up", "text", "change"):
            x = {"web": str(c["web"])[:400], "want": c.get("want", "up")}
            if x["want"] == "text":
                x["text"] = str(c.get("text") or "")[:200]
                if not x["text"]:
                    continue
            out.append(x)
        elif re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", str(c.get("clock") or "")):
            days = [d for d in c.get("days") or [] if isinstance(d, int) and 0 <= d <= 6] if isinstance(c.get("days"), list) else []
            out.append({"clock": str(c["clock"]).zfill(5), "days": sorted(set(days))})
    try:
        every = max(30, min(int(eyes.get("every") or 60), 86400))
    except (TypeError, ValueError):
        every = 60
    if any("web" in c for c in out):
        every = max(every, 120)
    return {"any": out, "every": every, "once": bool(eyes.get("once"))}


def words(c):
    if "clock" in c:
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        return f"{c['clock']} " + ("every day" if not c["days"] or len(c["days"]) == 7 else "on " + ", ".join(names[d] for d in c["days"]))
    if "web" in c:
        host = urlparse(c["web"]).netloc
        return {"up": f"{host} does not answer", "text": f"“{c['text'][:40]}” is on {host}" if c["want"] == "text" else "", "change": f"{host} changes"}[c["want"]]
    s = f"{METRICS[c['m']][0]} {NOW[c['op']]}"
    if c["op"] in (">", "<"):
        s += f" {show(c['m'], c['v'])}" + (f" for {c['for']} min" if c.get("for") else "")
    return s


def _for(c):
    return f" for {c['for']} minutes" if c.get("for") else ""


def _one(c, mem, now):
    """→ None (all is well) or what is the matter. ``mem``: what this eye remembers of before."""
    if "clock" in c:
        t = timezone.localtime(now)
        due = t.replace(hour=int(c["clock"][:2]), minute=int(c["clock"][3:]), second=0, microsecond=0)
        day = t.date().isoformat()
        if (c["days"] and t.weekday() not in c["days"]) or t < due or mem.get("day") == day:
            return None
        first = "day" not in mem
        mem["day"] = day
        return None if (first and mem.get("born", "") > due.isoformat()) or (t - due).total_seconds() > 6 * 3600 else f"It is {c['clock']}."
    if "web" in c:
        p = page(c["web"])
        if c["want"] == "up":                                    # twice in a row: once is a hiccup
            mem["bad"] = 0 if p["ok"] else mem.get("bad", 0) + 1
            return f"{c['web']}: {p['why']}." if mem["bad"] >= 2 else None
        if not p["ok"]:
            return None
        if c["want"] == "text":
            return f"“{c['text']}” is on {c['web']} now." if c["text"].lower() in p["text"].lower() else None
        h = hashlib.sha1(re.sub(r"\d+", "", p["text"]).encode()).hexdigest()      # (clocks and counters on a page are no change)
        was, mem["hash"] = mem.get("hash"), h
        return f"{c['web']} changed." if was and was != h else None
    v = value(c["m"])
    if v is None:
        return None
    v, name, was = float(v), METRICS[c["m"]][0], mem.get("v")
    mem["v"] = v
    say = f"{name}: {show(c['m'], v)}"
    if c["op"] in (">", "<"):
        if not (v > c["v"] if c["op"] == ">" else v < c["v"]):
            mem.pop("since", None)
            return None
        mem.setdefault("since", now.timestamp())
        return f"{say} ({SAY[c['op']]} {show(c['m'], c['v'])}{_for(c)})" if now.timestamp() - mem["since"] >= 60 * c.get("for", 0) else None
    if c["op"] == "unusual":
        return _unusual(c["m"], v, say, mem, now)
    if was is None or v == was or (c["op"] == "rises" and v < was) or (c["op"] == "falls" and v > was):
        return None
    return f"{say} (before: {show(c['m'], was)})"


def _unusual(m, v, say, mem, now):
    """Learns what is normal at each hour of the day (a mean and how much it swings), and speaks up when it is far off."""
    h = str(timezone.localtime(now).hour)
    n, mean, var = mem.setdefault("usual", {}).get(h, [0, 0.0, 0.0])
    far = abs(v - mean)
    odd = n >= 30 and far > 3.5 * max(var ** .5, abs(mean) * .08, .5) and far > .35 * max(abs(mean), 1)
    k = 1 / min(n + 1, 400) * (.2 if odd else 1)                # what is odd is learned slowly: it may become the new normal
    mean2 = mean + k * (v - mean)
    mem["usual"][h] = [n + 1, round(mean2, 4), round((1 - k) * (var + k * (v - mean) ** 2), 4)]
    return f"{say} (at this hour usually about {show(m, round(mean, 1))})" if odd else None


def look(eyes, state, now=None):
    """All conditions once. → the ones that are the matter, in words. ``state`` is changed."""
    now, hit = now or timezone.now(), []
    for i, c in enumerate(eyes.get("any") or []):
        mem = state.setdefault("eye", {}).setdefault(str(i), {"born": timezone.localtime(now).isoformat()})
        w = _one(c, mem, now)
        if w:
            hit.append({"w": w, "k": "clock" if "clock" in c else "last" if lasting({"any": [c]}) else "event"})
    return hit


def lasting(eyes):
    """Conditions that stay true for a while (a limit), unlike events (something rose, a time has come)."""
    return any(c.get("op") in (">", "<", "unusual") or c.get("want") in ("up", "text") for c in eyes.get("any") or [])
