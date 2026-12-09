"""
What the AI may look at and do.  Every tool is a narrow Python function — never a shell,
never SQL.  Action tools go through the AI action policy (off / approve / auto) and the
same guardrails as admins (protected addresses can never be blocked).
"""
import hashlib
import json
import re

from django.utils import timezone

READ, ACT = "read", "act"


class Tool:
    def __init__(self, name, description, params, fn, kind=READ, risk="low", summary=None, required=()):
        self.name, self.description, self.fn, self.kind, self.risk = name, description, fn, kind, risk
        self.params = {"type": "object", "properties": params, "required": list(required)}
        self.summary = summary or (lambda a: f"{name} {json.dumps(a)[:120]}")

    def risk_for(self, args):
        return self.risk(args) if callable(self.risk) else self.risk

    def schema(self):
        return {"name": self.name, "description": self.description, "parameters": self.params}


REGISTRY = {}


def tool(name, description, params=None, kind=READ, risk="low", summary=None, required=()):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, params or {}, fn, kind, risk, summary, required)
        return fn
    return deco


def _int(v, d, lo=1, hi=10 ** 6):
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return d


# ------------------------------------------------------------------ read tools
@tool("security_overview", "Counts for the last N hours: events by severity/source, open incidents, blocks, "
      "posture score, IDS mode.", {"hours": {"type": "integer", "description": "default 24"}})
def t_overview(ctx, hours=24):
    from apps.security.services.analytics import overview, ids_status
    ov = overview(_int(hours, 24, 1, 720))
    st = ids_status()
    ov["engine"] = {k: st.get(k) for k in ("mode", "policy", "service", "rules", "stats")}
    return ov


@tool("list_incidents", "Security incidents (correlated events per attacker).",
      {"status": {"type": "string", "enum": ["active", "open", "resolved", "false_positive", "all"]},
       "limit": {"type": "integer"}})
def t_incidents(ctx, status="active", limit=15):
    from apps.security.models import Incident
    from apps.security.services.analytics import incident_dict
    qs = Incident.objects.all()
    if status == "active":
        qs = qs.filter(status__in=["open", "investigating", "contained"])
    elif status != "all":
        qs = qs.filter(status=status)
    return [incident_dict(i) for i in qs[:_int(limit, 15, 1, 50)]]


@tool("get_incident", "One incident with its most recent events.", {"id": {"type": "string"}}, required=("id",))
def t_incident(ctx, id):
    from apps.security.models import Incident
    from apps.security.services.analytics import incident_dict
    i = Incident.objects.filter(pk=id).first()
    return incident_dict(i, events=25) if i else {"error": "no such incident"}


@tool("search_events", "Search the security log.",
      {"query": {"type": "string", "description": "text in signature / category / host / user"},
       "ip": {"type": "string"}, "min_severity": {"type": "integer", "description": "1 critical … 5 info"},
       "source": {"type": "string", "enum": ["ids", "ssh", "admin", "portal", "api", "sentinel", "response", "ai", "system"]},
       "hours": {"type": "integer"}, "limit": {"type": "integer"}})
def t_search(ctx, query="", ip=None, min_severity=None, source=None, hours=24, limit=40):
    from apps.security.services.analytics import event_dict, search
    return [event_dict(e) for e in search(query, min_severity, source, ip, _int(hours, 24, 1, 720),
                                          _int(limit, 40, 1, 100))]


@tool("top_attackers", "Addresses causing the most / worst events. direction: inbound (from internet) or "
      "outbound (local clients attacking out = likely infected).",
      {"hours": {"type": "integer"}, "direction": {"type": "string", "enum": ["inbound", "outbound", "internal", ""]},
       "limit": {"type": "integer"}})
def t_attackers(ctx, hours=24, direction="", limit=10):
    from apps.security.services.analytics import top_attackers
    return top_attackers(_int(hours, 24, 1, 720), _int(limit, 10, 1, 30), direction or None)


@tool("top_signatures", "Most frequent / severe detections.", {"hours": {"type": "integer"}, "limit": {"type": "integer"}})
def t_sigs(ctx, hours=24, limit=10):
    from apps.security.services.analytics import top_signatures
    return top_signatures(_int(hours, 24, 1, 720), _int(limit, 10, 1, 30))


@tool("posture_findings", "The security checklist: open / fixed / accepted findings and the score.")
def t_findings(ctx):
    from apps.security.models import Finding, SecuritySettings
    return {"score": SecuritySettings.get().posture_score,
            "findings": [{"key": f.key, "severity": f.get_severity_display(), "status": f.status, "title": f.title,
                          "detail": f.detail, "auto_fix": f.auto_fix} for f in Finding.objects.all()]}


@tool("blocked_hosts", "Addresses currently blocked or quarantined.")
def t_blocked(ctx):
    from apps.security.models import BlockedHost
    return [{"ip": b.ip, "kind": b.kind, "reason": b.reason, "by": b.by, "strikes": b.strikes,
             "minutes_left": (b.seconds_left or 0) // 60 if b.until else None}
            for b in BlockedHost.objects.filter(active=True)[:100]]


@tool("network_status", "Internet links (up/down, latency, loss), users online, devices, CPU/memory/disk, recent alerts.")
def t_network(ctx):
    from apps.devices.models import Device
    from apps.hotspot.models import Session
    from apps.monitoring.models import Alert, MetricSample
    from apps.network.models import WanLink
    latest = {}
    for k in ("cpu", "mem", "disk", "temp", "load"):
        m = MetricSample.objects.filter(key=k).order_by("-ts").first()
        if m:
            latest[k] = round(m.value, 1)
    return {"wans": [{"name": w.name, "iface": w.iface, "up": w.is_up, "rtt_ms": w.last_rtt, "loss_pct": w.last_loss}
                     for w in WanLink.objects.all()],
            "online_users": Session.objects.filter(status="active").count(),
            "devices": {s: Device.objects.filter(status=s).count() for s in ("up", "down", "unknown")},
            "system": latest,
            "recent_alerts": [{"at": a.created.isoformat(), "level": a.level, "source": a.source, "title": a.title}
                              for a in Alert.objects.all()[:10]]}


@tool("hotspot_business", "Hotspot business numbers: sales, vouchers, sessions.", {"days": {"type": "integer"}})
def t_business(ctx, days=7):
    from django.db.models import Count, Sum
    from apps.billing.models import Sale
    from apps.hotspot.models import Session, Voucher
    days = _int(days, 7, 1, 90)
    since = timezone.now() - timezone.timedelta(days=days)
    sales = Sale.objects.filter(created__gte=since)
    agg = sales.aggregate(total=Sum("amount"), n=Count("id"))
    by_plan = [{"plan": r["plan__name"] or "—", "sales": r["n"], "amount": float(r["s"] or 0)}
               for r in sales.values("plan__name").annotate(n=Count("id"), s=Sum("amount")).order_by("-s")[:10]]
    from apps.core.models import ApplianceSettings
    return {"days": days, "currency": ApplianceSettings.get().currency, "revenue": float(agg["total"] or 0),
            "sales": agg["n"], "by_plan": by_plan, "online_now": Session.objects.filter(status="active").count(),
            "sessions_started": Session.objects.filter(started_at__gte=since).count(),
            "vouchers_unused": Voucher.objects.filter(status="unused").count()}


@tool("lookup_client", "Everything about one client: by IP, MAC or voucher code (session, plan, usage, security events).",
      {"ip": {"type": "string"}, "mac": {"type": "string"}, "voucher": {"type": "string"}})
def t_client(ctx, ip="", mac="", voucher=""):
    from django.db.models import Q
    from apps.hotspot.models import Session
    from apps.security.models import BlockedHost, SecurityEvent
    from apps.security.services.analytics import event_dict
    q = Q()
    if ip:
        q |= Q(ip=ip)
    if mac:
        q |= Q(mac__iexact=mac)
    if voucher:
        q |= Q(voucher__code__iexact=voucher)
    if not q:
        return {"error": "give ip, mac or voucher"}
    s = Session.objects.filter(q).select_related("voucher__plan", "member").order_by("-started_at").first()
    out = {"session": None}
    if s:
        ip = ip or s.ip
        out["session"] = {"ip": s.ip, "mac": s.mac, "who": s.label, "status": s.status,
                          "started": s.started_at.isoformat() if s.started_at else None,
                          "plan": s.voucher.plan.name if s.voucher_id and s.voucher.plan_id else None,
                          "down_kbps": s.down_kbps, "up_kbps": s.up_kbps}
    if ip:
        out["events"] = [event_dict(e) for e in SecurityEvent.objects.filter(Q(src_ip=ip) | Q(dst_ip=ip))[:20]]
        out["blocked"] = BlockedHost.objects.filter(ip=ip, active=True).exists()
    return out


@tool("top_domains", "Most looked-up domains (only when the IDS logs protocol metadata).", {"days": {"type": "integer"}})
def t_domains(ctx, days=1):
    from apps.security.services.ingest import top_domains
    return [{"domain": d, "lookups": n} for d, n in top_domains(_int(days, 1, 1, 3), 25)]


@tool("dashboard_catalogue", "Data sources and widget types available for create_dashboard.")
def t_catalogue(ctx):
    from .dashboards import TYPES, catalogue
    return {"widget_types": TYPES, "sources": catalogue(),
            "widths": [3, 4, 6, 8, 12], "example": {"widgets": [
                {"type": "stat", "title": "Open incidents", "source": "security.overview", "field": "open_incidents", "width": 3},
                {"type": "line", "title": "Threats per hour", "source": "security.timeline", "params": {"hours": 48}, "width": 8},
                {"type": "table", "title": "Top attackers", "source": "security.top_attackers", "params": {"direction": "inbound"}, "width": 6}]}}


@tool("search_manual", "Search EasyHotSpot's built-in manual for how to do something on this box: the menu path, "
      "the steps and terminal commands. Use it for every 'how do I…' question; cite the tip's url.",
      {"query": {"type": "string", "description": "the question in plain words"}}, required=("query",))
def t_manual(ctx, query=""):
    from apps.help import search
    return [{"title": r.section.title, "chapter": r.section.chapter.title, "url": r.section.url,
             "text": r.section.text[:1800]} for r in search.search(str(query)[:200], 3)]


# ---------------------------------------------------------------- action tools
def _block_risk(a):
    try:
        m = int(a.get("minutes", 60))
    except (TypeError, ValueError):
        m = 60
    return "low" if m <= 1440 else "high"


@tool("block_ip", "Block an attacker in the firewall, or quarantine a hotspot client (kicked off and told why on the "
      "login page). Management addresses, gateways, DNS servers and admins can never be blocked.",
      {"ip": {"type": "string"}, "minutes": {"type": "integer", "description": "1–1440 (24 h)"},
       "reason": {"type": "string"}, "incident_id": {"type": "string"}},
      kind=ACT, risk=_block_risk, required=("ip", "reason"),
      summary=lambda a: f"Block {a.get('ip')} for {a.get('minutes', 60)} min — {a.get('reason', '')}"[:300])
def t_block(ctx, ip, reason, minutes=60, incident_id=None):
    from apps.security.models import Incident
    from apps.security.services.response import block
    inc = Incident.objects.filter(pk=incident_id).first() if incident_id else None
    bh = block(ip, f"AI: {reason}"[:250], by="ai", minutes=_int(minutes, 60, 1, 1440), incident=inc)
    return {"ok": True, "ip": bh.ip, "how": bh.get_kind_display(), "until": bh.until.isoformat() if bh.until else None}


@tool("unblock_ip", "Release a blocked / quarantined address.", {"ip": {"type": "string"}}, kind=ACT, risk="low",
      required=("ip",), summary=lambda a: f"Release {a.get('ip')}")
def t_unblock(ctx, ip):
    from apps.security.services.response import unblock
    return {"released": unblock(ip, by="ai")}


@tool("kick_client", "Log a hotspot client off (it can log in again).", {"ip": {"type": "string"}, "reason": {"type": "string"}},
      kind=ACT, risk="low", required=("ip",), summary=lambda a: f"Log off {a.get('ip')}: {a.get('reason', '')}")
def t_kick(ctx, ip, reason="kicked by AI"):
    from apps.hotspot.services.auth import logout_ip
    logout_ip(ip, reason=f"AI: {reason}"[:100])
    return {"ok": True}


@tool("set_incident_status", "Change an incident's status and add a note.",
      {"id": {"type": "string"}, "status": {"type": "string", "enum": ["open", "investigating", "contained", "resolved",
                                                                         "false_positive"]},
       "note": {"type": "string"}}, kind=ACT, risk=lambda a: "high" if a.get("status") == "false_positive" else "low",
      required=("id", "status"), summary=lambda a: f"Incident → {a.get('status')}: {a.get('note', '')}"[:300])
def t_inc_status(ctx, id, status, note=""):
    from apps.security.models import Incident
    i = Incident.objects.filter(pk=id).first()
    if not i:
        return {"error": "no such incident"}
    i.status = status
    i.log_action(f"Status → {status}" + (f": {note}" if note else ""), by="ai")
    if note:
        i.notes = (i.notes + "\n" if i.notes else "") + f"[{timezone.localtime():%d %b %H:%M} AI] {note}"
    i.save()
    return {"ok": True}


@tool("fix_finding", "Apply the one-click fix of a posture finding (see posture_findings; only auto_fix ones). "
      "Settings changes then need Apply by an admin.", {"key": {"type": "string"}}, kind=ACT, risk="high",
      required=("key",), summary=lambda a: f"Fix security finding '{a.get('key')}'")
def t_fix(ctx, key):
    from apps.security.services.posture import fix
    return {"ok": True, "message": fix(key, by="ai")}


@tool("suppress_signature", "Silence a false-positive detection (optionally only for one source IP).",
      {"sid": {"type": "integer"}, "ip": {"type": "string"}, "reason": {"type": "string"}, "days": {"type": "integer"}},
      kind=ACT, risk="high", required=("sid", "reason"),
      summary=lambda a: f"Suppress sid {a.get('sid')}{' for ' + a['ip'] if a.get('ip') else ''} — {a.get('reason', '')}"[:300])
def t_suppress(ctx, sid, reason, ip=None, days=30):
    from django.core.cache import cache
    from apps.security.models import Suppression
    s = Suppression.objects.create(sid=int(sid), ip=ip or None, reason=f"AI: {reason}"[:200],
                                   until=timezone.now() + timezone.timedelta(days=_int(days, 30, 1, 365)))
    cache.delete("security:suppressions")
    return {"ok": True, "id": str(s.pk), "note": "Press Apply to update the engine's thresholds."}


@tool("notify_security_team", "Send an alert to the security team's channels (e-mail / Telegram / webhook).",
      {"title": {"type": "string"}, "message": {"type": "string"},
       "level": {"type": "string", "enum": ["info", "warning", "critical"]}},
      kind=ACT, risk="low", required=("title", "message"), summary=lambda a: f"Alert the security team: {a.get('title')}"[:300])
def t_notify_team(ctx, title, message, level="warning"):
    from apps.monitoring.services import notify
    notify(level if level in ("info", "warning", "critical") else "warning", "security",
           f"[AI] {title}"[:160], message[:3500], dedupe_minutes=5)
    return {"ok": True}


@tool("notify_hotspot_users", "Show a message to hotspot users on the login/status page: everyone, or one device "
      "(ip / mac) or voucher.",
      {"audience": {"type": "string", "enum": ["all", "ip", "mac", "voucher"]}, "target": {"type": "string"},
       "title": {"type": "string"}, "message": {"type": "string"},
       "level": {"type": "string", "enum": ["info", "warning", "danger"]}, "hours": {"type": "integer"}},
      kind=ACT, risk=lambda a: "high" if a.get("audience", "all") == "all" else "low", required=("title", "message"),
      summary=lambda a: f"Notice to {a.get('audience', 'all')} {a.get('target', '')}: {a.get('title')}"[:300])
def t_notice(ctx, title, message, audience="all", target="", level="info", hours=24):
    from apps.security.models import UserNotice
    n = UserNotice.objects.create(audience=audience, target=target or "", level=level, title=title[:120],
                                  message=message[:1000], created_by="ai",
                                  until=timezone.now() + timezone.timedelta(hours=_int(hours, 24, 1, 720)))
    return {"ok": True, "id": str(n.pk)}


@tool("update_threat_rules", "Download the latest Emerging Threats rules and reload the engine.", kind=ACT, risk="low",
      summary=lambda a: "Update the IDS threat rules")
def t_rules(ctx):
    from apps.security.tasks import update_rules
    update_rules.delay()
    return {"ok": True, "note": "started in the background"}


@tool("set_ids_mode", "Switch the detection engine: off, ids (passive) or ips (inline). Needs Apply by an admin.",
      {"mode": {"type": "string", "enum": ["off", "ids", "ips"]}}, kind=ACT, risk="high", required=("mode",),
      summary=lambda a: f"Switch the IDS engine to {a.get('mode')}")
def t_mode(ctx, mode):
    from apps.security.models import SecuritySettings
    ss = SecuritySettings.get()
    ss.mode = mode
    ss.save()
    return {"ok": True, "note": "An admin must press Apply."}


@tool("create_dashboard", "Build (or replace) a dashboard from widgets. Call dashboard_catalogue first.",
      {"title": {"type": "string"}, "widgets": {"type": "array", "items": {"type": "object"}},
       "replace_id": {"type": "string"}},
      kind=ACT, risk="safe", required=("title", "widgets"),
      summary=lambda a: f"Create dashboard '{a.get('title')}' ({len(a.get('widgets') or [])} widgets)")
def t_dashboard(ctx, title, widgets, replace_id=None):
    from .dashboards import validate
    from .models import AiDashboard
    spec = validate({"widgets": widgets})
    d = AiDashboard.objects.filter(pk=replace_id).first() if replace_id else None
    if d:
        d.title, d.spec = title[:120], spec
        d.save()
    else:
        d = AiDashboard.objects.create(title=title[:120], spec=spec, prompt=ctx.get("prompt", "")[:2000],
                                       created_by=ctx.get("user") or "ai")
    ctx.setdefault("dashboards", []).append(str(d.pk))
    return {"ok": True, "id": str(d.pk), "url": f"/ai/dashboards/{d.pk}/"}


@tool("create_mission", "Create a recurring AI mission (scheduled job that investigates and reports).",
      {"name": {"type": "string"}, "goal": {"type": "string"},
       "schedule": {"type": "string", "enum": ["interval", "daily", "weekly", "manual"]},
       "interval_minutes": {"type": "integer"}, "at_time": {"type": "string", "description": "HH:MM"},
       "weekday": {"type": "integer", "description": "0 Monday … 6 Sunday"},
       "notify": {"type": "string", "enum": ["app", "findings", "always"]}},
      kind=ACT, risk="high", required=("name", "goal", "schedule"),
      summary=lambda a: f"Create mission '{a.get('name')}' ({a.get('schedule')})")
def t_mission(ctx, name, goal, schedule, interval_minutes=60, at_time="07:30", weekday=0, notify="findings"):
    import datetime
    from .models import Mission
    try:
        t = datetime.time.fromisoformat(str(at_time)[:5])
    except ValueError:
        t = datetime.time(7, 30)
    m = Mission(name=name[:100], goal=goal[:4000], schedule=schedule, interval_minutes=_int(interval_minutes, 60, 5, 10080),
                at_time=t, weekday=_int(weekday, 0, 0, 6), notify=notify)
    m.next_run_at = m.compute_next()
    m.save()
    return {"ok": True, "id": str(m.pk), "next_run": m.next_run_at.isoformat() if m.next_run_at else None}


# ------------------------------------------------------------------- policy
def available(mode, may_act=True, only=None):
    out = []
    for t in REGISTRY.values():
        if only and t.name not in only:
            continue
        if t.kind == ACT and t.risk != "safe" and (mode == "off" or not may_act):
            continue
        out.append(t)
    return out


_MAC = re.compile(r"\b([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")


def mask(obj):
    """Privacy mode: hide MACs, voucher codes and user names (stable pseudonyms)."""
    def ps(s):
        return "anon-" + hashlib.sha256(s.encode()).hexdigest()[:6]

    if isinstance(obj, dict):
        return {k: (ps(str(v)) if k in ("who", "mac", "voucher", "code", "username") and v else mask(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask(x) for x in obj]
    if isinstance(obj, str):
        return _MAC.sub(lambda m: ps(m.group(0).lower()), obj)
    return obj
