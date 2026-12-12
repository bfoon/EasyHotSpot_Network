"""Shield › Advisor, Threat reports and Honeypot."""
import datetime

from django.contrib import messages
from django.db.models import Count
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.core.models import audit

from .honeypot.analyse import INTENTS, exposure, fixes
from .honeypot.server import DECOYS, RECOMMENDED
from .models import Advice, HoneypotSession, HoneypotSettings, ThreatReport
from .services import actions as A
from .services import advisor, report


def _ai():
    try:
        from apps.ai.models import AiSettings
        s = AiSettings.get()
        return s.ready, s
    except Exception:
        return False, None


# ---------------------------------------------------------------------- advisor
class AdvisorView(View):
    def get(self, request):
        if (request.GET.get("refresh") and not getattr(request, "ehs_live", False)) or not Advice.objects.exists():
            advisor.scan()
        tab = request.GET.get("show", "open")
        q = Advice.objects.filter(status="open") if tab == "open" else Advice.objects.exclude(status="open")
        ready, ai = _ai()
        from apps.ai.models import Conversation
        busy = Conversation.objects.filter(title="Security advisor: study the network", busy=True).exists() if ready else False
        return render(request, "security/advisor.html", {
            "items": q.order_by("severity", "-created")[:80] if tab == "open" else q.order_by("-closed_at", "-updated")[:80],
            "tab": tab, "counts": advisor.counts(), "ai_ready": ready, "ai": ai, "ai_busy": busy,
            "last_ai": Conversation.objects.filter(title="Security advisor: study the network").first() if ready else None})

    def post(self, request):
        act = request.POST.get("action")
        who = request.user.get_username()
        if act == "take":
            a = get_object_or_404(Advice, pk=request.POST.get("id"))
            try:
                msg = advisor.take(a, request.POST.get("i"), by=who)
                audit(request, "advisor.take", None, title=a.title, result=msg[:200])
                messages.success(request, msg)
            except A.ActionError as e:
                messages.error(request, str(e))
        elif act in ("done", "dismiss", "reopen"):
            a = get_object_or_404(Advice, pk=request.POST.get("id"))
            a.status = {"done": "done", "dismiss": "dismissed", "reopen": "open"}[act]
            a.closed_by, a.closed_at = (who, timezone.now()) if act != "reopen" else ("", None)
            a.save(update_fields=["status", "closed_by", "closed_at", "updated"])
        elif act == "note":
            Advice.objects.create(kind=request.POST.get("kind") if request.POST.get("kind") in ("note", "warning") else "note",
                                  severity=int(request.POST.get("severity") or 4), title=request.POST.get("title", "")[:200] or "Note",
                                  body=request.POST.get("body", "")[:6000], source="admin", created_by=who)
            messages.success(request, "Saved.")
        elif act == "ai":
            try:
                from apps.ai.services import AiUnavailable, advise
                advise(request.user)
                messages.success(request, "The AI is studying the network — its notes appear here in a minute or two.")
            except Exception as e:
                messages.error(request, f"The AI can't start: {e}")
        elif act == "refresh":
            r = advisor.scan()
            messages.success(request, f"Checked again: {r['new']} new, {r['closed']} gone.")
        return redirect("/security/advisor/" + ("?show=" + request.POST.get("show") if request.POST.get("show") else ""))


# ---------------------------------------------------------------------- reports
class ReportsView(View):
    def get(self, request):
        ready, _ = _ai()
        from apps.ai.models import Conversation
        busy = Conversation.objects.filter(title__startswith="Threat report (", busy=True).exists() if ready else False
        return render(request, "security/reports.html", {"reports": ThreatReport.objects.all()[:50], "ai_ready": ready,
                                                         "ai_busy": busy, "periods": report.PERIODS})

    def post(self, request):
        hours = int(request.POST.get("hours") or 168)
        hours = hours if hours in report.PERIODS else 168
        if request.POST.get("action") == "ai":
            try:
                from apps.ai.services import write_report
                write_report(request.user, hours)
                messages.success(request, "The AI is writing the report — it appears in this list when it's done "
                                          "(usually within two minutes).")
            except Exception as e:
                messages.error(request, f"The AI can't start: {e}")
            return redirect("/security/reports/")
        r = report.draft(hours, by=request.user.get_username())
        audit(request, "report.draft", None, title=r.title)
        return redirect(f"/security/reports/{r.pk}/")


class ReportView(View):
    def get(self, request, pk):
        r = get_object_or_404(ThreatReport, pk=pk)
        if request.GET.get("format") == "pdf":
            resp = HttpResponse(report.pdf(r), content_type="application/pdf")
            name = f"threat-report-{timezone.localtime(r.created):%Y-%m-%d}.pdf"
            resp["Content-Disposition"] = f'{"inline" if request.GET.get("view") else "attachment"}; filename="{name}"'
            return resp
        if request.GET.get("format") == "md":
            resp = HttpResponse(f"# {r.title}\n\n{r.body}", content_type="text/markdown; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="threat-report-{timezone.localtime(r.created):%Y-%m-%d}.md"'
            return resp
        return render(request, "security/report.html", {"r": r, "html": report.html(r), "edit": request.GET.get("edit")})

    def post(self, request, pk):
        r = get_object_or_404(ThreatReport, pk=pk)
        act = request.POST.get("action")
        if act == "save":
            r.title = request.POST.get("title", r.title)[:200]
            r.body = request.POST.get("body", r.body)[:60000]
            r.save(update_fields=["title", "body", "updated"])
            messages.success(request, "Saved.")
        elif act == "final":
            r.status = "final" if r.status == "draft" else "draft"
            r.save(update_fields=["status", "updated"])
        elif act == "delete":
            r.delete()
            return redirect("/security/reports/")
        return redirect(f"/security/reports/{r.pk}/")


# ---------------------------------------------------------------------- honeypot
class HoneypotView(View):
    def get(self, request):
        st = HoneypotSettings.get()
        hours = int(request.GET.get("hours") or 24)
        hours = hours if hours in (1, 24, 168, 720) else 24
        since = timezone.now() - datetime.timedelta(hours=hours)
        q = HoneypotSession.objects.filter(started__gte=since)
        intent = request.GET.get("intent", "")
        if request.GET.get("format") == "json":
            return JsonResponse(_live(q))
        ints, creds, cmds, iocs = {}, {}, {}, {"ips": {}, "domains": {}, "urls": {}}
        for x in q.only("intents", "logins", "commands", "iocs")[:5000]:
            for i in x.intents:
                ints[i] = ints.get(i, 0) + 1
            for u, p, *_ in x.logins or []:
                creds[(u, p)] = creds.get((u, p), 0) + 1
            for c in x.commands or []:
                c = c[:80]
                cmds[c] = cmds.get(c, 0) + 1
            for k in iocs:
                for v in (x.iocs or {}).get(k, []):
                    iocs[k][v] = iocs[k].get(v, 0) + 1
        shown = q.filter(intents__contains=[intent]) if intent and _json_contains() else q
        if intent and not _json_contains():
            shown = [s for s in q[:2000] if intent in s.intents]
        studied = [{"key": i, **INTENTS[i], "n": n} for i, n in sorted(ints.items(), key=lambda kv: -kv[1])]
        from apps.core.services.config_builder import build_cfg
        try:
            hp_cfg = build_cfg().get("honeypot") or {}
        except Exception:
            hp_cfg = {}
        return render(request, "security/honeypot.html", {
            "st": st, "decoys": [(k, d, k in (st.services or RECOMMENDED)) for k, d in DECOYS.items()],
            "sessions": list(shown[:60]), "total": q.count(), "addresses": q.values("src_ip").distinct().count(),
            "serious": q.filter(severity__lte=2).count(), "studied": studied, "intent": intent, "hours": hours,
            "creds": sorted(creds.items(), key=lambda kv: -kv[1])[:12], "cmds": sorted(cmds.items(), key=lambda kv: -kv[1])[:12],
            "iocs": {k: sorted(v.items(), key=lambda kv: -kv[1])[:10] for k, v in iocs.items()},
            "by_service": list(q.values("service").annotate(n=Count("id")).order_by("-n")),
            "listening": hp_cfg, "intents": INTENTS, "spans": [(1, "1h"), (24, "24h"), (168, "7d"), (720, "30d")]})

    def post(self, request):
        st = HoneypotSettings.get()
        act = request.POST.get("action")
        if act == "save":
            st.enabled = bool(request.POST.get("enabled"))
            st.on_wan = bool(request.POST.get("on_wan"))
            st.on_lan = bool(request.POST.get("on_lan"))
            st.let_study = bool(request.POST.get("let_study"))
            st.services = [k for k in DECOYS if request.POST.get(f"svc_{k}")] or list(RECOMMENDED)
            try:
                st.keep_days = max(7, min(int(request.POST.get("keep_days") or 60), 365))
            except ValueError:
                pass
            st.save()
            from apps.core.models import ApplianceSettings
            ApplianceSettings.objects.update(config_dirty=True)
            audit(request, "honeypot", None, enabled=st.enabled, services=st.services)
            messages.success(request, ("Honeypot on. " if st.enabled else "Honeypot off. ") +
                             "Press Apply: the firewall sends (or stops sending) attackers to the decoys.")
        elif act == "take":
            try:
                msg = A.run(request.POST.get("a"), _args(request.POST), by=request.user.get_username())
                messages.success(request, msg)
            except A.ActionError as e:
                messages.error(request, str(e))
            if request.POST.get("next", "").startswith("/security/honeypot/"):
                return redirect(request.POST["next"])
        return redirect("/security/honeypot/")


def _args(post):
    import json
    try:
        return json.loads(post.get("args") or "{}")
    except ValueError:
        return {}


def _json_contains():
    from django.db import connection
    return connection.vendor == "postgresql"


def _live(q):
    return {"sessions": [{"id": str(s.pk), "at": s.started.isoformat(), "service": s.service, "port": s.port,
                          "ip": s.src_ip, "cc": s.country, "verdict": s.verdict, "severity": s.sev_slug}
                         for s in q[:20]]}


class HoneypotSessionView(View):
    def get(self, request, pk):
        s = get_object_or_404(HoneypotSession, pk=pk)
        flag = ""
        try:
            from apps.analytics import geo
            flag = geo.flag(s.country)
            cname = geo.name(s.country)
        except Exception:
            cname = s.country
        acts = fixes(s.intents, s.iocs)
        acts.insert(0, {"action": "block_ip", "args": {"ip": s.src_ip, "minutes": 1440, "reason": f"honeypot: {s.verdict[:120]}"},
                        "label": f"Block {s.src_ip} on the box and every router (24 h)"})
        return render(request, "security/honeypot_session.html", {
            "s": s, "flag": flag, "country": cname, "intents": [{"key": i, **INTENTS[i]} for i in s.intents],
            "exposure": exposure(s.intents, s.iocs, [s.service]), "actions": acts,
            "decoy": DECOYS.get(s.service, {}), "others": HoneypotSession.objects.filter(src_ip=s.src_ip).exclude(pk=s.pk)[:10]})
