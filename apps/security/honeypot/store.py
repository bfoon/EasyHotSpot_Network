"""A finished honeypot visit → HoneypotSession + a Shield event (so it counts on the threat map, in incidents and
towards blocks like any other attack)."""
import datetime
import logging

from django.core.cache import cache
from django.utils import timezone

from ..models import HoneypotSession, HoneypotSettings
from .analyse import INTENTS, classify

log = logging.getLogger("ehs.honeypot")
RECON_PER_MINUTE = 120          # a scan storm stores the first visits of each minute, counts the rest


def _country(ip):
    try:
        from apps.analytics import geo
        return geo.country(ip)
    except Exception:
        return ""


def save(d):
    c = classify(d)
    if c["intents"] == ["recon"] and not d.get("bytes_in"):
        key = f"honeypot:recon:{timezone.now():%H%M}"
        n = 1 if cache.add(key, 1, 120) else cache.incr(key)
        if n > RECON_PER_MINUTE:
            return None
    st = HoneypotSettings.get()
    s = HoneypotSession.objects.create(
        started=d.get("started") or timezone.now(), ended=d.get("ended") or timezone.now(), service=d["service"],
        port=int(d.get("port") or 0), side=d.get("side", "wan"), src_ip=d["src_ip"], src_port=int(d.get("src_port") or 0),
        country=_country(d["src_ip"]), client=(d.get("client") or "")[:200], logins=d.get("logins") or [],
        commands=d.get("commands") or [], requests=d.get("requests") or [], transcript=(d.get("transcript") or "")[:16000],
        first_bytes=(d.get("first_bytes") or "")[:1024], bytes_in=int(d.get("bytes_in") or 0), intents=c["intents"],
        iocs={**c["iocs"], "downloads": d.get("downloads") or []}, verdict=c["verdict"], severity=c["severity"])
    try:
        from ..services.ingest import record
        main = c["intents"][0] if c["intents"][0] != "bruteforce" or len(c["intents"]) == 1 else c["intents"][1]
        record({"source": "honeypot", "severity": c["severity"], "category": f"Honeypot: {INTENTS[main]['title']}",
                "signature": f"Honeypot {d['service']} (port {d.get('port')}): {c['verdict']}"[:255],
                "action": "alert", "src_ip": d["src_ip"], "src_port": d.get("src_port"), "dst_port": d.get("port"),
                "proto": "TCP", "app_proto": d["service"], "direction": "internal" if d.get("side") == "lan" else "inbound",
                "raw": {"honeypot": str(s.pk), "intents": c["intents"]}},
               score=not st.let_study or c["severity"] <= 2)
    except Exception:
        log.exception("honeypot: Shield event not recorded")
    return s


def prune():
    st = HoneypotSettings.get()
    return HoneypotSession.objects.filter(started__lt=timezone.now() - datetime.timedelta(days=st.keep_days)).delete()[0]
