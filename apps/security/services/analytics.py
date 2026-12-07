"""Read-only security analytics shared by the web UI, the CLI, dashboards and the AI."""
import datetime

from django.db.models import Count, Max, Min, Q, Sum
from django.db.models.functions import TruncHour
from django.utils import timezone

from ..models import SEV_NAME, BlockedHost, Finding, Incident, SecurityEvent, SecuritySettings


def since(hours):
    return timezone.now() - datetime.timedelta(hours=float(hours))


def ids_status():
    from django.core.cache import cache
    from agent import client as agent
    ss = SecuritySettings.get()
    st = {"mode": ss.mode, "policy": ss.policy, "service": "off" if ss.mode == "off" else "unknown",
          "rules": ss.rules_count, "rules_updated_at": ss.rules_updated_at}
    try:
        st.update(agent.call("ids_status", timeout=10))
    except agent.AgentError:
        pass
    st["stats"] = cache.get("security:ids-stats") or {}
    return st


def overview(hours=24):
    t0 = since(hours)
    qs = SecurityEvent.objects.filter(ts__gte=t0)
    by_sev = {SEV_NAME[s]: 0 for s in SEV_NAME}
    for row in qs.values("severity").annotate(n=Sum("count")):
        by_sev[SEV_NAME.get(row["severity"], "Info")] = row["n"]
    by_source = {r["source"]: r["n"] for r in qs.values("source").annotate(n=Sum("count"))}
    ss = SecuritySettings.get()
    from .posture import grade
    return {
        "hours": hours,
        "events": sum(by_sev.values()),
        "by_severity": by_sev,
        "by_source": by_source,
        "open_incidents": Incident.objects.filter(status__in=["open", "investigating"]).count(),
        "blocked_now": BlockedHost.objects.filter(active=True, kind="ip").count(),
        "quarantined_now": BlockedHost.objects.filter(active=True, kind="quarantine").count(),
        "blocked_in_period": BlockedHost.objects.filter(created__gte=t0).count(),
        "dropped_in_period": qs.filter(action="dropped").aggregate(n=Sum("count"))["n"] or 0,
        "posture_score": ss.posture_score, "posture_grade": grade(ss.posture_score),
        "open_findings": Finding.objects.filter(status="open").count(),
        "ids_mode": ss.mode,
    }


def timeline(hours=24):
    """[[epoch, n] …] per hour for each severity bucket (critical+high, medium, low+info)."""
    t0 = since(hours).replace(minute=0, second=0, microsecond=0)
    rows = (SecurityEvent.objects.filter(ts__gte=t0).annotate(h=TruncHour("ts"))
            .values("h", "severity").annotate(n=Sum("count")))
    buckets = {"high": {}, "medium": {}, "low": {}}
    for r in rows:
        b = "high" if r["severity"] <= 2 else "medium" if r["severity"] == 3 else "low"
        k = int(r["h"].timestamp())
        buckets[b][k] = buckets[b].get(k, 0) + r["n"]
    hours_list = []
    h = t0
    while h <= timezone.now():
        hours_list.append(int(h.timestamp()))
        h += datetime.timedelta(hours=1)
    return {b: [[x, buckets[b].get(x, 0)] for x in hours_list] for b in buckets}


def top_attackers(hours=24, limit=10, direction=None):
    qs = SecurityEvent.objects.filter(ts__gte=since(hours), src_ip__isnull=False).exclude(source="response")
    if direction:
        qs = qs.filter(direction=direction)
    rows = (qs.values("src_ip").annotate(n=Sum("count"), worst=Min("severity"), last=Max("ts"),
                                         sigs=Count("signature", distinct=True))
            .order_by("worst", "-n")[:limit])
    blocked = set(BlockedHost.objects.filter(active=True).values_list("ip", flat=True))
    out = []
    for r in rows:
        who = SecurityEvent.objects.filter(src_ip=r["src_ip"]).exclude(who="").values_list("who", flat=True).first()
        out.append({"ip": r["src_ip"], "events": r["n"], "worst": SEV_NAME.get(r["worst"]), "severity": r["worst"],
                    "signatures": r["sigs"], "last_seen": r["last"].isoformat(), "blocked": r["src_ip"] in blocked,
                    "who": who or ""})
    return out


def top_signatures(hours=24, limit=10):
    rows = (SecurityEvent.objects.filter(ts__gte=since(hours)).exclude(source="response")
            .values("signature", "sid", "severity", "category").annotate(n=Sum("count"), hosts=Count("src_ip", distinct=True))
            .order_by("severity", "-n")[:limit])
    return [{"signature": r["signature"], "sid": r["sid"], "severity": SEV_NAME.get(r["severity"]),
             "category": r["category"], "events": r["n"], "sources": r["hosts"]} for r in rows]


def top_ports(hours=24, limit=10):
    rows = (SecurityEvent.objects.filter(ts__gte=since(hours), dst_port__isnull=False).exclude(source="response")
            .values("dst_port").annotate(n=Sum("count")).order_by("-n")[:limit])
    return [{"port": r["dst_port"], "events": r["n"]} for r in rows]


def infected_clients(hours=24):
    """Hotspot / LAN clients that triggered outbound detections (likely malware)."""
    return top_attackers(hours, 20, direction="outbound")


def by_category(hours=24, limit=12):
    rows = (SecurityEvent.objects.filter(ts__gte=since(hours)).exclude(category="")
            .values("category").annotate(n=Sum("count")).order_by("-n")[:limit])
    return [{"category": r["category"], "events": r["n"]} for r in rows]


def search(q="", severity=None, source=None, ip=None, hours=24, limit=200):
    qs = SecurityEvent.objects.filter(ts__gte=since(hours))
    if q:
        qs = qs.filter(Q(signature__icontains=q) | Q(category__icontains=q) | Q(hostname__icontains=q)
                       | Q(who__icontains=q) | Q(src_ip__contains=q) | Q(dst_ip__contains=q))
    if severity:
        qs = qs.filter(severity__lte=int(severity))
    if source:
        qs = qs.filter(source=source)
    if ip:
        qs = qs.filter(Q(src_ip=ip) | Q(dst_ip=ip))
    return qs.order_by("-ts")[:limit]


def event_dict(e):
    return {"id": str(e.pk), "ts": e.ts.isoformat(), "count": e.count, "severity": SEV_NAME.get(e.severity),
            "source": e.source, "category": e.category, "signature": e.signature, "sid": e.sid, "action": e.action,
            "src": f"{e.src_ip or ''}{':' + str(e.src_port) if e.src_port else ''}",
            "dst": f"{e.dst_ip or ''}{':' + str(e.dst_port) if e.dst_port else ''}",
            "proto": e.app_proto or e.proto, "host": e.hostname, "direction": e.direction, "who": e.who,
            "incident": str(e.incident_id) if e.incident_id else None}


def incident_dict(i, events=0):
    d = {"id": str(i.pk), "title": i.title, "severity": SEV_NAME.get(i.severity), "status": i.status,
         "attacker": i.attacker, "first_seen": i.first_seen.isoformat(), "last_seen": i.last_seen.isoformat(),
         "events": i.event_count, "score": i.score, "summary": i.summary, "actions": i.actions_taken,
         "ai_analysis": i.ai_analysis}
    if events:
        d["recent_events"] = [event_dict(e) for e in i.events.all()[:events]]
    return d
