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
    from apps.billing.models import plan_label
    by_plan = [{"plan": r["plan_label"] or "—", "sales": r["n"], "amount": float(r["s"] or 0)}
               for r in sales.values(plan_label=plan_label()).annotate(n=Count("id"), s=Sum("amount")).order_by("-s")[:10]]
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


def _person(ctx):
    """Who the assistant reads for: the person chatting (a mission: nobody — only the box's facts)."""
    from django.contrib.auth import get_user_model
    name = (ctx or {}).get("user")
    return get_user_model().objects.filter(username=name).first() if name else None


CLOSED = ("The owner keeps documents with the box's own AI: you cannot read them. Tell the person that “Ask your box” (/ai/ask/) and the "
          "document assistant (/ai/docs/) answer from documents without sending them anywhere.")


def _closed():
    """Documents are only for the box's own AI, and the one who asks may be an outside one (way.py)."""
    from . import way
    from .models import AiSettings
    s = AiSettings.get()
    return not s.local_only and way.of(s, "docs") == "only"


@tool("search_box", "Search what this box knows — the office's documents, sheets, PDFs and slides on the file server, "
      "the planner, forms, the minutes of this person's meetings (decisions, who does what), and the box's own facts (plans and prices, batches and stock, sales, routers, Shield). "
      "Only what the person asking may open. Use it for questions about the office's own documents or business; "
      "cite each result's title and url.",
      {"query": {"type": "string", "description": "what to look for, in plain words"},
       "where": {"type": "string", "enum": ["all", "files", "planner", "forms", "meetings", "facts"], "description": "where to look"}},
      required=("query",))
def t_search_box(ctx, query="", where="all"):
    from . import knowledge
    user = _person(ctx)
    if _closed():
        found = knowledge.search(user, str(query)[:300], k=6, sources=["facts"]) if user is not None and where in ("", "all", "facts") else []
        return {"note": CLOSED, "facts": [{"title": f["title"], "url": f["url"], "text": f["text"][:1500]} for f in found]}
    if user is None:
        from .knowledge import facts
        return [{"title": t, "text": x[:1800]} for t, x in facts().values()]
    found = knowledge.search(user, str(query)[:300], k=6, sources=None if where in ("", "all") else [where])
    return [{"title": f["title"], "url": f["url"], "where": f["source"], "doc": f["doc"], "text": f["text"][:1500]}
            for f in found]


@tool("read_box_document", "Read the whole text of one document found by search_box (its doc id), to summarise it or "
      "answer from it.", {"doc": {"type": "string", "description": "the doc id from search_box"}}, required=("doc",))
def t_read_box_document(ctx, doc=""):
    from . import knowledge
    user = _person(ctx)
    if _closed():
        return {"error": CLOSED}
    if user is None:
        return {"error": "missions read only the box's facts"}
    d, text = knowledge.read(user, str(doc), limit=9000)
    if d is None:
        return {"error": "no such document, or this person may not open it"}
    return {"title": d.title, "url": d.url, "text": text}


@tool("hotspot_report", "The hotspot business now: every plan with its price, length and speed; batches with codes "
      "left; vouchers by state; sales today, this week and this month by plan and channel; people online.")
def t_hotspot_report(ctx):
    from apps.core.models import role_of

    from .knowledge import ROLE_FACTS, facts
    user = _person(ctx)
    role = role_of(user) if user is not None else "admin"
    return {t: x for ref, (t, x) in facts().items() if ref in ("facts:hotspot", "facts:money") and role in ROLE_FACTS[ref]}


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


@tool("start_agents", "Hand a longer job to background agents: to watch something and tell the person when it happens, to do a job of "
      "several parts, or to build software. You get a link where the person sees the team and presses Start; give it to them.",
      {"job": {"type": "string", "description": "the whole job in the person's words, with every detail they gave"}},
      kind=ACT, risk="safe", required=("job",), summary=lambda a: f"Plan agents: {a.get('job', '')}"[:300])
def t_agents(ctx, job=""):
    from apps.agents import crew, plan
    from apps.core.modules import is_enabled
    user = _person(ctx)
    if user is None or ctx.get("agent") or not crew.may(user) or not is_enabled("agents"):
        return {"error": "only an administrator can start agents, from the chat"}
    if len(str(job).strip()) < 4:
        return {"error": "say what the job is"}
    o = plan.ask(user, str(job))
    return {"ok": True, "url": f"/agents/{o.pk}/", "note": "The team is being planned. It begins when the person presses Start on that page."}


# ------------------------------------------------- traffic, honeypot, routers (advisor and reports)
@tool("traffic_summary", "Traffic analytics for a period: totals (bytes down/up, peak speed, devices, countries, "
      "knocks from the internet), top devices / services / countries, and plain-language findings.",
      {"range": {"type": "string", "enum": ["1h", "6h", "24h", "7d", "30d"]}})
def t_traffic(ctx, range="24h"):
    from apps.core.modules import is_enabled
    if not is_enabled("analytics"):
        return {"error": "Traffic analytics is off (System › Modules)."}
    from apps.analytics import queries
    r = queries.rng(range)
    devs = queries.top("device", r, "all", 10)
    names = queries.device_names([d["key"] for d in devs])
    for d in devs:
        d["name"] = (names.get(d["key"]) or {}).get("label", "")
    return {"range": r, "totals": queries.totals(r), "devices": devs, "services": queries.top("service", r, "all", 8),
            "countries": queries.top("country", r, "all", 8), "knocks_from": queries.top("in_country", r, "all", 8),
            "insights": [i["text"] for i in queries.insights(r)]}


@tool("threat_map", "The threat map for the last N hours: attack events by severity, top attackers (with country "
      "and whether blocked), countries, kinds of attack, targeted ports, and customers' devices that misbehaved.",
      {"hours": {"type": "integer", "description": "1, 6, 24, 168 or 720"}})
def t_threat_map(ctx, hours=24):
    from apps.analytics import threats
    s = threats.summary(_int(hours, 24, 1, 720))
    s.pop("timeline", None)
    s["countries"] = s["countries"][:15]
    return s


@tool("honeypot_sessions", "What the honeypot recorded: visits to the decoys with what each attacker wanted "
      "(intents), passwords tried, commands typed, download addresses (IOCs) and the verdict.",
      {"hours": {"type": "integer"}, "min_severity": {"type": "integer", "description": "1 = only the worst"},
       "limit": {"type": "integer"}})
def t_honeypot(ctx, hours=24, min_severity=4, limit=25):
    from apps.security.models import HoneypotSession, HoneypotSettings
    st = HoneypotSettings.get()
    since = timezone.now() - timezone.timedelta(hours=_int(hours, 24, 1, 720))
    q = HoneypotSession.objects.filter(started__gte=since, severity__lte=_int(min_severity, 4, 1, 5))
    return {"enabled": st.enabled, "total": q.count(), "sessions": [
        {"id": str(x.pk), "at": x.started.isoformat(), "service": x.service, "port": x.port, "src_ip": x.src_ip,
         "country": x.country, "intents": x.intents, "verdict": x.verdict, "severity": x.severity,
         "logins": x.logins[:5], "commands": x.commands[:12], "requests": [r.get("path") for r in x.requests[:5]],
         "iocs": {k: v for k, v in (x.iocs or {}).items() if k in ("urls", "ips", "domains") and v}}
        for x in q[:_int(limit, 25, 1, 100)]]}


@tool("router_security", "Each MikroTik's last security check: score, grade, RouterOS version and findings (with the "
      "key to fix each one), plus load-balancing state.", {})
def t_routers(ctx):
    from apps.core.modules import is_enabled
    if not is_enabled("mikrotik"):
        return {"routers": [], "note": "MikroTik controller is off"}
    from apps.mikrotik.models import MikroTik
    out = []
    for mt in MikroTik.objects.filter(enabled=True):
        sec = mt.security or {}
        out.append({"id": str(mt.pk), "name": mt.name, "version": sec.get("version") or mt.version,
                    "checked": sec.get("at"), "score": sec.get("score"), "grade": sec.get("grade"),
                    "findings": [{"key": f["key"], "severity": f["level"], "title": f["title"], "safe_fix": f["safe"],
                                  "fix": f["fix_label"]} for f in sec.get("findings", [])],
                    "load_balancing": {"method": (mt.balance or {}).get("method"),
                                       "lines": [w["iface"] for w in (mt.balance or {}).get("wans", [])],
                                       "last_test": (mt.balance_state or {}).get("test")}})
    return {"routers": out}


@tool("advisor_items", "The security advisor's open notes and warnings (so you don't repeat them), with their buttons.",
      {"status": {"type": "string", "enum": ["open", "done", "dismissed", "all"]}})
def t_advice(ctx, status="open"):
    from apps.security.models import Advice
    q = Advice.objects.all() if status == "all" else Advice.objects.filter(status=status)
    return [{"id": str(a.pk), "kind": a.kind, "severity": a.severity, "title": a.title, "source": a.source,
             "actions": [x.get("label") for x in a.actions]} for a in q[:40]]


def _action_risk(a):
    from apps.security.services import actions
    return actions.risk(a.get("action", ""), a.get("args") or {})


@tool("record_note", "Write a note or a warning on the security advisor for the owner: a clear title, what you found "
      "(with the numbers), numbered steps, and optional buttons — each one of take_action's actions with its args. "
      "Buttons are pressed by a person; recording the note changes nothing on the network.",
      {"kind": {"type": "string", "enum": ["warning", "note"]}, "severity": {"type": "integer", "description": "1 critical … 5 info"},
       "title": {"type": "string"}, "body": {"type": "string", "description": "Markdown"},
       "steps": {"type": "array", "items": {"type": "string"}},
       "actions": {"type": "array", "items": {"type": "object", "properties": {
           "action": {"type": "string"}, "args": {"type": "object"}, "label": {"type": "string"}}}}},
      kind=ACT, risk="safe", required=("kind", "title", "body"),
      summary=lambda a: f"Note: {a.get('title', '')}"[:300])
def t_note(ctx, kind, title, body, severity=3, steps=None, actions=None):
    from apps.security.models import Advice
    from apps.security.services import actions as A
    acts = []
    for x in (actions or [])[:8]:
        if isinstance(x, dict) and x.get("action") in A.ACTIONS:
            args = x.get("args") if isinstance(x.get("args"), dict) else {}
            acts.append({"action": x["action"], "args": args, "label": str(x.get("label") or x["action"])[:120],
                         "risk": A.risk(x["action"], args)})
    a = Advice.objects.create(kind="warning" if kind == "warning" else "note", severity=_int(severity, 3, 1, 5),
                              title=str(title)[:200], body=str(body)[:6000], steps=[str(s)[:300] for s in (steps or [])][:10],
                              actions=acts, source="ai", created_by="ai", key=f"ai:{hashlib.sha1(str(title).encode()).hexdigest()[:12]}")
    return {"ok": True, "id": str(a.pk), "buttons": len(acts)}


@tool("save_report", "Save a threat report you wrote (Markdown: ## sections, lists, tables). It is saved as a draft "
      "for the owner to read, edit and download as a PDF.",
      {"title": {"type": "string"}, "body": {"type": "string"}, "hours": {"type": "integer"}},
      kind=ACT, risk="safe", required=("title", "body"), summary=lambda a: f"Save report: {a.get('title', '')}"[:300])
def t_report(ctx, title, body, hours=168):
    from apps.security.models import ThreatReport
    now = timezone.now()
    r = ThreatReport.objects.create(title=str(title)[:200], body=str(body)[:60000], source="ai", created_by="ai",
                                    period_start=now - timezone.timedelta(hours=_int(hours, 168, 1, 720)), period_end=now,
                                    ai_conversation=str(ctx.get("conversation") or ""))
    ctx["report"] = str(r.pk)
    return {"ok": True, "id": str(r.pk)}


@tool("take_action", "Do one of the box's security actions: block_ip {ip, minutes, reason} · unblock_ip {ip} · "
      "dns_block {domains:[…]} · router_fix {router, key} (a key from router_security) · router_fix_safe {router} · "
      "router_check {router} · router_shield {router} · posture_fix {key} · forward_off {id} · honeypot_on {} · kick {ip}.",
      {"action": {"type": "string"}, "args": {"type": "object"}, "reason": {"type": "string"}},
      kind=ACT, risk=_action_risk, required=("action",),
      summary=lambda a: f"{a.get('action')} {json.dumps(a.get('args') or {})[:150]}"[:300])
def t_take_action(ctx, action, args=None, reason=""):
    from apps.security.services import actions as A
    try:
        return {"ok": True, "message": A.run(action, args or {}, by="ai")}
    except A.ActionError as e:
        return {"error": str(e)}


# ------------------------------------------------------------------- policy
@tool("who_uses_the_box", "Which programs use the processor and the memory: now, or at a time in the last two days "
      "(after that, the hour it was in).", {"at": {"type": "string", "description": "ISO time; empty = now"}})
def t_who_uses(ctx, at=""):
    from django.utils.dateparse import parse_datetime

    from apps.explore import load
    t = parse_datetime(str(at)) if at else None
    if t is not None:
        t = timezone.make_aware(t) if timezone.is_naive(t) else t
        m, exact = load.at(t)
        if m is None:
            return {"error": "nothing was written down for that time"}
        r = {"cpu": m.cpu, "rows": m.top, "time": (m.ts if exact else m.hour).isoformat()}
    else:
        r = load.now()
    return {**{k: r[k] for k in ("cpu", "mem", "time") if k in r}, "programs": [{"name": load.label(k)[0], "processor_pct": c, "memory_mb": mb} for k, c, mb in r["rows"]]}


@tool("find_on_the_box", "Find a router, device, internet line, voucher, member, web app, camera, printer, file, alert or page of this "
      "box by name, address or number. Gives details and the page's url, to link to.", {"what": {"type": "string"}}, required=("what",))
def t_find(ctx, what=""):
    from apps.buddy.brain import Ask
    from apps.explore.find import find as look
    user = _person(ctx)
    if user is None:
        return {"error": "only for a person who asks"}
    return [{k: h[k] for k in ("kind", "name", "say", "url", "look")} for h in look(Ask(user, str(what)), str(what)[:80])]


@tool("deep_analysis", "Look at one thing from every side and compare with what is usual: findings with reasons, a score, facts. "
      "of: 'box:', 'taptap:', or the 'look' value from find_on_the_box ('router:<id>', 'device:<id>', 'line:<id>'). Takes up to a minute. It changes nothing.",
      {"of": {"type": "string"}}, required=("of",))
def t_deep(ctx, of="box:"):
    from apps.explore import deep, words
    from apps.explore.models import Analysis
    p = words.clean([{"view": "deep", "of": str(of)}])
    kind, _, ref = p[0]["of"].partition(":") if p else ("", "", "")
    title = deep.title_of(kind, ref) if kind else None
    if not title:
        return {"error": "unknown: use find_on_the_box first"}
    a = deep.run(Analysis.objects.create(user=_person(ctx), kind=kind, ref=ref, title=title[:120]))
    return {"text": deep.in_words(a), "url": f"/explore/?look={a.pk}"}


@tool("open_workbench", "A link to a page with charts, a playable network, a map, files or a deep look, from a question in plain English, "
      "like 'processor and memory last 7 days' or 'play the network of the last 24 hours'. Give the person the link.", {"question": {"type": "string"}}, required=("question",))
def t_workbench(ctx, question=""):
    from urllib.parse import quote

    from apps.buddy.brain import Ask
    from apps.explore import words
    user = _person(ctx)
    if user is None:
        return {"error": "only for a person who asks"}
    got = words.read(Ask(user, str(question)), str(question)[:300])
    return {"url": "/explore/?q=" + quote(str(question)[:300]), "shows": [p["view"] for p in got["panels"]]} if got["panels"] else {"error": "not understood: name a metric, a router, 'network', 'map' or 'files', and a time"}


def _extra():
    """Tools that come and go: the owner's own (AI › Skills & tools) and the projects the AI was let into."""
    from . import builder
    return builder.tools()


def find(name):
    return REGISTRY.get(name) or next((t for t in _extra() if t.name == name), None)


def short(args):
    """Arguments for a log: long texts (a file's content) cut."""
    txt = json.dumps(args, default=str)
    return args if len(txt) < 1500 else {"cut": txt[:1500]}


def available(mode, may_act=True, only=None):
    out = []
    for t in [*REGISTRY.values(), *_extra()]:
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
