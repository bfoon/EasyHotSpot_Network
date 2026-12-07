"""
AI-built dashboards.  The AI never writes code or SQL: it picks widgets from a fixed
catalogue of data sources; EasyHotSpot validates the spec and renders it.

spec = {"widgets": [{"type": "stat|line|bar|table|list", "title": str, "source": str,
                     "params": {...}, "field": str (stat), "width": 3|4|6|8|12}]}
"""
import datetime

from django.db.models import Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

TYPES = ("stat", "line", "bar", "table", "list")


def _h(p, default=24, cap=24 * 30):
    try:
        return max(1, min(int(p.get("hours", default)), cap))
    except (TypeError, ValueError):
        return default


def _lim(p, default=10):
    try:
        return max(1, min(int(p.get("limit", default)), 50))
    except (TypeError, ValueError):
        return default


def src_security_overview(p):
    from apps.security.services.analytics import overview
    return overview(_h(p))


def src_security_timeline(p):
    from apps.security.services.analytics import timeline
    t = timeline(_h(p))
    return {"series": [{"name": "Critical / high", "color": "#ce1126", "points": t["high"]},
                       {"name": "Medium", "color": "#c98900", "points": t["medium"]},
                       {"name": "Low / info", "color": "#0c4da2", "points": t["low"]}], "time": True}


def src_security_top_attackers(p):
    from apps.security.services.analytics import top_attackers
    rows = top_attackers(_h(p), _lim(p), direction=p.get("direction") or None)
    return {"columns": ["ip", "who", "worst", "events", "blocked"], "rows": rows}


def src_security_top_signatures(p):
    from apps.security.services.analytics import top_signatures
    rows = top_signatures(_h(p), _lim(p))
    return {"columns": ["signature", "severity", "events", "sources"], "rows": rows,
            "bars": [[r["signature"][:28], r["events"]] for r in rows]}


def src_security_top_ports(p):
    from apps.security.services.analytics import top_ports
    rows = top_ports(_h(p), _lim(p))
    return {"columns": ["port", "events"], "rows": rows, "bars": [[str(r["port"]), r["events"]] for r in rows]}


def src_security_by_category(p):
    from apps.security.services.analytics import by_category
    rows = by_category(_h(p), _lim(p))
    return {"columns": ["category", "events"], "rows": rows, "bars": [[r["category"][:24], r["events"]] for r in rows]}


def src_security_infected_clients(p):
    from apps.security.services.analytics import infected_clients
    return {"columns": ["ip", "who", "worst", "events", "blocked"], "rows": infected_clients(_h(p))[:_lim(p)]}


def src_security_incidents(p):
    from apps.security.models import Incident
    qs = Incident.objects.all()
    if p.get("status", "active") == "active":
        qs = qs.filter(status__in=["open", "investigating", "contained"])
    rows = [{"title": i.title, "severity": i.get_severity_display(), "status": i.get_status_display(),
             "events": i.event_count, "last_seen": timezone.localtime(i.last_seen).strftime("%d %b %H:%M"),
             "_link": f"/security/incidents/{i.pk}/"} for i in qs[:_lim(p)]]
    return {"columns": ["title", "severity", "status", "events", "last_seen"], "rows": rows}


def src_security_blocked(p):
    from apps.security.models import BlockedHost
    rows = [{"ip": b.ip, "how": b.get_kind_display(), "reason": b.reason, "by": b.get_by_display(),
             "until": timezone.localtime(b.until).strftime("%d %b %H:%M") if b.until else "—"}
            for b in BlockedHost.objects.filter(active=True)[:_lim(p, 20)]]
    return {"columns": ["ip", "how", "reason", "by", "until"], "rows": rows}


def src_security_findings(p):
    from apps.security.models import Finding
    rows = [{"finding": f.title, "severity": f.get_severity_display(), "fix": f.fix_label}
            for f in Finding.objects.filter(status="open")[:_lim(p, 20)]]
    return {"columns": ["finding", "severity", "fix"], "rows": rows}


def src_security_top_domains(p):
    from apps.security.services.ingest import top_domains
    rows = [{"domain": d, "lookups": n} for d, n in top_domains(max(1, _h(p, 24) // 24), _lim(p, 15))]
    return {"columns": ["domain", "lookups"], "rows": rows, "bars": [[r["domain"][:26], r["lookups"]] for r in rows]}


def src_hotspot_online(p):
    from apps.hotspot.models import Session
    return {"online": Session.objects.filter(status="active").count()}


def src_hotspot_sales(p):
    from apps.billing.models import Sale
    days = max(1, min(int(p.get("days", 14) or 14), 90))
    start = timezone.localdate() - datetime.timedelta(days=days - 1)
    rows = {r["d"]: float(r["s"] or 0) for r in Sale.objects.filter(created__date__gte=start)
            .annotate(d=TruncDate("created")).values("d").annotate(s=Sum("amount"))}
    pts = [[(start + datetime.timedelta(days=i)).strftime("%d %b"), rows.get(start + datetime.timedelta(days=i), 0)]
           for i in range(days)]
    today = rows.get(timezone.localdate(), 0)
    return {"bars": pts, "today": today, "total": sum(v for _, v in pts)}


def src_network_wans(p):
    from apps.network.models import WanLink
    rows = [{"name": w.name, "iface": w.iface, "up": "up" if w.is_up else "DOWN",
             "rtt_ms": round(w.last_rtt or 0), "loss_pct": round(w.last_loss or 0)} for w in WanLink.objects.all()]
    return {"columns": ["name", "iface", "up", "rtt_ms", "loss_pct"], "rows": rows}


def src_system_metric(p):
    from apps.monitoring.services import series
    key = str(p.get("key", "cpu"))[:60]
    minutes = max(5, min(int(p.get("minutes", 1440) or 1440), 43200))
    return {"series": [{"name": key, "points": [[int(t), v] for t, v in series(key, minutes)]}], "time": True}


def src_devices_status(p):
    from apps.devices.models import Device
    rows = [{"name": d.name, "ip": d.ip or "", "status": d.status,
             "last_seen": timezone.localtime(d.last_seen).strftime("%d %b %H:%M") if d.last_seen else "—"}
            for d in Device.objects.all().order_by("status", "name")[:_lim(p, 30)]]
    return {"columns": ["name", "ip", "status", "last_seen"], "rows": rows}


SOURCES = {
    "security.overview": (src_security_overview, "stat",
                          "Fields: events, open_incidents, blocked_now, quarantined_now, dropped_in_period, "
                          "posture_score, open_findings. params: hours"),
    "security.timeline": (src_security_timeline, "line", "Events per hour by severity. params: hours"),
    "security.top_attackers": (src_security_top_attackers, "table", "params: hours, limit, direction=inbound|outbound"),
    "security.top_signatures": (src_security_top_signatures, "table|bar", "params: hours, limit"),
    "security.top_ports": (src_security_top_ports, "table|bar", "Most targeted ports. params: hours, limit"),
    "security.by_category": (src_security_by_category, "table|bar", "params: hours, limit"),
    "security.infected_clients": (src_security_infected_clients, "table", "params: hours, limit"),
    "security.incidents": (src_security_incidents, "table|list", "params: status=active|all, limit"),
    "security.blocked": (src_security_blocked, "table", "Currently blocked / quarantined"),
    "security.findings": (src_security_findings, "table|list", "Open posture findings"),
    "security.top_domains": (src_security_top_domains, "table|bar",
                             "Most looked-up domains (needs 'log protocols'). params: hours, limit"),
    "hotspot.online": (src_hotspot_online, "stat", "Field: online"),
    "hotspot.sales": (src_hotspot_sales, "bar|stat", "Daily revenue. Fields: today, total. params: days"),
    "network.wans": (src_network_wans, "table", "Internet links with latency / loss"),
    "system.metric": (src_system_metric, "line",
                      "params: key (cpu, mem, disk, sessions, wan:<name>:rtt, if:<iface>:rx), minutes"),
    "devices.status": (src_devices_status, "table", "Network devices up/down"),
}


def catalogue():
    return [{"source": k, "types": v[1], "notes": v[2]} for k, v in SOURCES.items()]


def validate(spec):
    """Returns a clean spec or raises ValueError with a message the AI can act on."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object with 'widgets'")
    ws = spec.get("widgets")
    if not isinstance(ws, list) or not ws:
        raise ValueError("spec.widgets must be a non-empty list")
    out = []
    for i, w in enumerate(ws[:24]):
        if not isinstance(w, dict):
            raise ValueError(f"widget {i} is not an object")
        src, typ = w.get("source"), w.get("type")
        if src not in SOURCES:
            raise ValueError(f"widget {i}: unknown source {src!r}; choose from {', '.join(SOURCES)}")
        if typ not in TYPES:
            raise ValueError(f"widget {i}: type must be one of {TYPES}")
        width = w.get("width", 6)
        width = width if width in (3, 4, 6, 8, 12) else 6
        params = w.get("params") if isinstance(w.get("params"), dict) else {}
        params = {str(k)[:20]: (v if isinstance(v, (int, float)) else str(v)[:60]) for k, v in list(params.items())[:6]}
        out.append({"type": typ, "title": str(w.get("title") or src)[:80], "source": src, "params": params,
                    "field": str(w.get("field") or "")[:40], "width": width})
    return {"widgets": out}


def render_data(spec):
    data = []
    for w in spec.get("widgets", []):
        try:
            d = SOURCES[w["source"]][0](w.get("params") or {})
        except Exception as e:      # one broken widget must not kill the dashboard
            d = {"error": str(e)[:200]}
        data.append({**w, "data": d})
    return data
