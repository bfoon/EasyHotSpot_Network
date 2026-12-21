import csv
import datetime
import json

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.core.crud import Crud, SingletonCrud
from apps.core.models import audit

from .models import SEV_NAME, BlockedHost, Finding, Incident, SecurityEvent, SecuritySettings, Suppression, UserNotice
from .services import analytics, posture
from .services.response import BlockRefused, block, protected_reason, unblock


def _pinned():
    try:
        from apps.ai.models import AiDashboard
        return list(AiDashboard.objects.filter(pinned=True)[:6])
    except Exception:
        return []


def _ai_on():
    try:
        from apps.ai.models import AiSettings
        return AiSettings.get().enabled
    except Exception:
        return False


class OverviewView(View):
    def get(self, request):
        hours = int(request.GET.get("hours", 24))
        if request.GET.get("format") == "json":
            return JsonResponse({"overview": analytics.overview(hours), "timeline": analytics.timeline(hours)})
        ss = SecuritySettings.get()
        if not ss.last_posture_at or ss.last_posture_at < timezone.now() - datetime.timedelta(hours=6):
            try:
                posture.scan()
                ss.refresh_from_db()
            except Exception:
                pass
        return render(request, "security/overview.html", {
            "ov": analytics.overview(hours), "hours": hours, "ids": analytics.ids_status(),
            "attackers": analytics.top_attackers(hours, 8, direction="inbound"),
            "infected": analytics.infected_clients(hours)[:8], "sigs": analytics.top_signatures(hours, 8),
            "incidents": Incident.objects.filter(status__in=["open", "investigating"])[:8],
            "findings": Finding.objects.filter(status="open")[:6], "ss": ss, "ai_on": _ai_on(),
            "grade": posture.grade(ss.posture_score), "pinned": _pinned()})


class EventsView(View):
    def get(self, request):
        g = request.GET
        hours = float(g.get("hours", 24))
        qs = analytics.search(g.get("q", "").strip(), g.get("severity") or None, g.get("source") or None,
                              g.get("ip") or None, hours, limit=int(g.get("limit", 300)))
        fmt = g.get("format")
        if fmt == "json":
            return JsonResponse({"events": [analytics.event_dict(e) for e in qs]})
        if fmt == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="security-events-{timezone.now():%Y%m%d-%H%M}.csv"'
            w = csv.writer(resp)
            w.writerow(["time", "count", "severity", "source", "category", "signature", "sid", "action", "src", "dst",
                        "protocol", "host", "direction", "who"])
            for e in analytics.search(g.get("q", "").strip(), g.get("severity") or None, g.get("source") or None,
                                      g.get("ip") or None, hours, limit=50000):
                d = analytics.event_dict(e)
                w.writerow([d["ts"], d["count"], d["severity"], d["source"], d["category"], d["signature"], d["sid"],
                            d["action"], d["src"], d["dst"], d["proto"], d["host"], d["direction"], d["who"]])
            return resp
        return render(request, "security/events.html", {
            "events": qs, "g": g, "sources": SecurityEvent.SOURCES, "severities": SEV_NAME.items(), "hours": hours})


class EventDetailView(View):
    def get(self, request, pk):
        e = get_object_or_404(SecurityEvent, pk=pk)
        return JsonResponse({**analytics.event_dict(e), "raw": e.raw})


class IncidentsView(View):
    def get(self, request):
        st = request.GET.get("status", "active")
        qs = Incident.objects.all()
        if st == "active":
            qs = qs.filter(status__in=["open", "investigating", "contained"])
        elif st != "all":
            qs = qs.filter(status=st)
        return render(request, "security/incidents.html", {"incidents": qs[:300], "status": st,
                                                           "statuses": Incident.STATUS})


class IncidentDetailView(View):
    def get(self, request, pk):
        inc = get_object_or_404(Incident, pk=pk)
        return render(request, "security/incident.html", {
            "inc": inc, "events": inc.events.all()[:200], "statuses": Incident.STATUS, "ai_on": _ai_on(),
            "blocked": BlockedHost.objects.filter(ip=inc.attacker, active=True).first() if inc.attacker else None,
            "protected": protected_reason(inc.attacker) if inc.attacker else None})

    def post(self, request, pk):
        inc = get_object_or_404(Incident, pk=pk)
        a = request.POST.get("action")
        if a == "status":
            inc.status = request.POST.get("status", inc.status)
            inc.log_action(f"Status → {inc.get_status_display()}", by=request.user.username)
            if inc.status == "false_positive":
                sids = set(inc.events.exclude(sid=None).values_list("sid", flat=True))
                for sid in sids:
                    Suppression.objects.get_or_create(sid=sid, ip=inc.attacker,
                                                      defaults={"reason": f"False positive: {inc.title}"[:200]})
                if sids:
                    messages.info(request, f"Suppressed {len(sids)} signature(s) for {inc.attacker}. Press Apply.")
            inc.save()
        elif a == "note":
            inc.notes = (inc.notes + "\n" if inc.notes else "") + \
                f"[{timezone.localtime():%d %b %H:%M} {request.user.username}] {request.POST.get('note', '').strip()}"
            inc.save(update_fields=["notes", "updated"])
        elif a == "block":
            try:
                block(inc.attacker, f"incident: {inc.title}", by="manual",
                      minutes=int(request.POST.get("minutes") or 60), incident=inc)
                messages.success(request, f"{inc.attacker} blocked.")
            except BlockRefused as e:
                messages.error(request, str(e))
        elif a == "unblock":
            unblock(inc.attacker)
            inc.log_action(f"Unblocked {inc.attacker}", by=request.user.username)
            inc.save(update_fields=["actions_taken", "updated"])
        elif a == "ai":
            from apps.ai.services import analyse_incident
            try:
                analyse_incident(inc, user=request.user)
                messages.success(request, "AI analysis added.")
            except Exception as e:
                messages.error(request, f"AI: {e}")
        audit(request, f"incident-{a}", inc)
        return redirect(f"/security/incidents/{inc.pk}/")


class BlockedView(View):
    def get(self, request):
        from .services.geoblock import live
        return render(request, "security/blocked.html", {
            "active": BlockedHost.objects.filter(active=True),
            "history": BlockedHost.objects.filter(active=False)[:100], "countries": live().count()})

    def post(self, request):
        a = request.POST.get("action")
        if a == "block":
            ip = request.POST.get("ip", "").strip()
            try:
                bh = block(ip, request.POST.get("reason", "").strip() or "blocked by admin", by="manual",
                           minutes=int(request.POST.get("minutes") or 60),
                           kind=request.POST.get("kind") or None)
                messages.success(request, f"{bh.ip}: {bh.get_kind_display()} until {timezone.localtime(bh.until):%H:%M}.")
                audit(request, "security-block", bh, ip=ip)
            except (BlockRefused, ValueError) as e:
                messages.error(request, str(e))
        elif a == "unblock":
            n = unblock(BlockedHost.objects.filter(pk=request.POST.get("pk")).first() or request.POST.get("ip", ""))
            messages.success(request, f"Released {n}.")
            audit(request, "security-unblock", None, pk=request.POST.get("pk"))
        return redirect("/security/blocked/")


class PostureView(View):
    def get(self, request):
        ss = SecuritySettings.get()
        return render(request, "security/posture.html", {
            "findings": Finding.objects.all(), "score": ss.posture_score, "grade": posture.grade(ss.posture_score),
            "checked": ss.last_posture_at})

    def post(self, request):
        a = request.POST.get("action")
        if a == "scan":
            s = posture.scan()
            messages.success(request, f"Security score: {s}/100.")
        elif a == "fix":
            try:
                messages.success(request, posture.fix(request.POST.get("key"), by=request.user.username))
                audit(request, "posture-fix", None, key=request.POST.get("key"))
            except Exception as e:
                messages.error(request, str(e))
            posture.scan()
        elif a == "accept":
            Finding.objects.filter(key=request.POST.get("key")).update(status="accepted")
            SecuritySettings.objects.update(posture_score=posture.score())
        elif a == "reopen":
            Finding.objects.filter(key=request.POST.get("key")).update(status="open")
            posture.scan()
        return redirect("/security/posture/")


class IdsView(View):
    def get(self, request):
        from engine import suricata
        from apps.core.services.config_builder import build_cfg
        try:
            rules = suricata.local_rules({"ids": {**build_cfg()["ids"], "mode": SecuritySettings.get().mode}})
        except Exception:
            rules = ""
        return render(request, "security/ids.html", {"ss": SecuritySettings.get(), "ids": analytics.ids_status(),
                                                      "local_rules": rules,
                                                      "suppressions": Suppression.objects.all()[:50]})

    def post(self, request):
        a = request.POST.get("action")
        if a == "update_rules":
            from .tasks import update_rules
            update_rules.delay()
            messages.info(request, "Rule update started. It takes a minute or two (needs internet).")
        elif a == "mode":
            ss = SecuritySettings.get()
            ss.mode = request.POST.get("mode", "off")
            ss.save()
            messages.info(request, "Mode changed — press Apply to start/stop the engine.")
        audit(request, f"ids-{a}", None)
        return redirect("/security/ids/")


class SettingsCrud(SingletonCrud):
    model = SecuritySettings
    slug = "settings"
    title = "Shield settings"
    icon = "bi-shield-lock"
    sections = [
        ("Engine", ["mode", "policy", "performance", "inspect_wan", "log_protocols", "block_bittorrent"]),
        ("Active response", ["auto_block", "block_score", "block_minutes", "quarantine_clients", "whitelist"]),
        ("Alerts & retention", ["alert_min_severity", "retention_days"]),
    ]
    fields = [f for _, fs in sections for f in fs]
    help = ("IDS watches copies of the traffic and blocks attackers through the firewall (safe on any box). "
            "IPS puts the engine inline: attacks are dropped before they arrive; if the engine stops, traffic "
            "still flows (fail-open). Press Apply after changing the engine.")


class SuppressionCrud(Crud):
    model = Suppression
    slug = "suppressions"
    title = "Suppressions (false positives)"
    icon = "bi-volume-mute"
    fields = ["sid", "signature", "ip", "reason", "until"]
    columns = ["sid", "signature", "ip", "reason", "hits", "until"]

    @classmethod
    def base_url(cls):
        return "/security/suppressions/"

    @classmethod
    def after_save(cls, request, obj, created):
        from django.core.cache import cache
        cache.delete("security:suppressions")


class NoticeCrud(Crud):
    model = UserNotice
    slug = "notices"
    title = "Notices to hotspot users"
    icon = "bi-megaphone"
    fields = ["audience", "target", "level", "title", "message", "until"]
    columns = ["title", "audience", "target", "level", "until", "created_by"]
    help = "Shown on the hotspot login and status pages — to everyone, or to one device / voucher."

    @classmethod
    def base_url(cls):
        return "/security/notices/"


class ScoreApi(View):
    """Small JSON for the dashboard widget."""
    def get(self, request):
        ov = analytics.overview(24)
        return JsonResponse({"score": ov["posture_score"], "grade": ov["posture_grade"], "events": ov["events"],
                             "incidents": ov["open_incidents"], "blocked": ov["blocked_now"] + ov["quarantined_now"],
                             "mode": ov["ids_mode"]})


def json_safe(v):
    return json.loads(json.dumps(v, default=str))
