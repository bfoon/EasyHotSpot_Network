import datetime
import json

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.core.crud import Crud
from apps.core.models import audit

from . import services
from .dashboards import render_data, validate
from .models import (BASE_URLS, PROVIDERS, ActionProposal, AiDashboard, AiSettings, Conversation, Member,
                     Mission, MissionRun)


def _msg_dict(m):
    d = {"id": str(m.pk), "role": m.role, "content": m.content, "at": timezone.localtime(m.created).strftime("%H:%M:%S"),
         "ts": m.created.timestamp()}
    if m.role == "assistant" and m.tool_calls:
        d["tools"] = [c.get("name") for c in m.tool_calls]
    if m.role == "tool":
        d["tool"] = m.tool_name
        d["content"] = m.content[:600]
    return d


class ChatView(View):
    def get(self, request, pk=None):
        s = AiSettings.get()
        conv = get_object_or_404(Conversation, pk=pk) if pk else None
        if s.ready and s.is_local and not (conv and conv.busy):
            from django.core.cache import cache

            from .local import WARM_KEY
            if not cache.get(WARM_KEY):
                from .tasks import warm
                warm.delay()
        from .skills import picks
        return render(request, "ai/chat.html", {
            "s": s, "crew": [m for m in Member.objects.filter(on=True)] if not s.local_only else [], "skills": picks(), "conv": conv, "convs": Conversation.objects.filter(kind="chat")[:40],
            "msgs": [_msg_dict(m) for m in conv.messages.all()] if conv else [],
            "pending": ActionProposal.objects.filter(status="pending").count(),
            "proposals": ActionProposal.objects.filter(conversation=conv) if conv else [],
            "suggestions": [
                "Give me a security summary of the last 24 hours",
                "Are any hotspot clients infected? What should I do?",
                "Build me a dashboard for attacks, blocked hosts and internet health",
                "What are the 3 most important security fixes right now?",
                "Who is attacking the box and should I block them?",
                "Create a mission that checks for brute-force every 15 minutes and blocks attackers",
                "How were sales and uptime this week?",
            ]})

    def post(self, request, pk=None):
        text = request.POST.get("text", "").strip()
        conv = get_object_or_404(Conversation, pk=pk) if pk else None
        if conv is not None and conv.busy:
            return JsonResponse({"error": "still answering"}, status=409) if request.headers.get("x-ehs-ajax") \
                else redirect(f"/ai/c/{conv.pk}/")
        if not text:
            return redirect(f"/ai/c/{conv.pk}/" if conv else "/ai/")
        from . import way
        said = way.answer(request.user, text) if not text.endswith("?") else None      # an order about the AI itself: the box does it, no model
        if said is not None:
            conv = conv or Conversation.objects.create(user=request.user, title=text[:80])
            from .models import Message
            Message.objects.create(conversation=conv, role="user", content=text[:8000])
            more = "".join(f"\n\n[{a}]({b})" for a, b in said["links"]) + (f"\n\nTo go on, write: “{said['chips'][0]}”" if said["chips"] and not said.get("done") else "")
            Message.objects.create(conversation=conv, role="assistant", content=said["text"] + more)
            return JsonResponse({"conversation": str(conv.pk)}) if request.headers.get("x-ehs-ajax") else redirect(f"/ai/c/{conv.pk}/")
        try:
            services.settings_ready()
        except services.AiUnavailable as e:
            messages.error(request, str(e))
            return redirect("/ai/settings/")
        conv = services.ask(request.user, text, conv, who=request.POST.get("who"))
        audit(request, "ai-ask", conv, text=text[:300])
        if request.headers.get("x-ehs-ajax"):
            return JsonResponse({"conversation": str(conv.pk)})
        return redirect(f"/ai/c/{conv.pk}/")


class PollView(View):
    def get(self, request, pk):
        conv = get_object_or_404(Conversation, pk=pk)
        after = float(request.GET.get("after") or 0)
        msgs = conv.messages.filter(created__gt=datetime.datetime.fromtimestamp(after, tz=datetime.timezone.utc)) if after \
            else conv.messages.all()
        return JsonResponse({"busy": conv.busy, "live": services.live(conv.pk) if conv.busy else {}, "error": conv.error, "messages": [_msg_dict(m) for m in msgs],
                             "proposals": [{"id": str(p.pk), "summary": p.summary, "status": p.get_status_display(),
                                            "pending": p.status == "pending", "risk": p.risk}
                                           for p in ActionProposal.objects.filter(conversation=conv)],
                             "dashboards": [str(d.pk) for d in AiDashboard.objects.filter(
                                 created__gte=conv.created).order_by("-created")[:1]] if conv.kind == "dashboard" else []})


class ConvDeleteView(View):
    def post(self, request, pk):
        Conversation.objects.filter(pk=pk).delete()
        return redirect("/ai/")


class ApprovalsView(View):
    def get(self, request):
        return render(request, "ai/approvals.html", {
            "pending": ActionProposal.objects.filter(status="pending"),
            "done": ActionProposal.objects.exclude(status="pending")[:60]})

    def post(self, request):
        p = get_object_or_404(ActionProposal, pk=request.POST.get("pk"), status="pending")
        if request.POST.get("action") == "approve":
            services.approve(p, request.user)
            (messages.success if p.status == "executed" else messages.error)(
                request, f"{p.summary}: {p.get_status_display()}{' — ' + p.result[:200] if p.status == 'failed' else ''}")
        else:
            services.reject(p, request.user)
            messages.info(request, "Rejected.")
        audit(request, f"ai-proposal-{p.status}", p, tool=p.tool)
        nxt = request.POST.get("next") or "/ai/approvals/"
        return redirect(nxt if nxt.startswith("/") else "/ai/approvals/")


class MissionsView(View):
    def get(self, request):
        return render(request, "ai/missions.html", {
            "missions": Mission.objects.all(), "templates": services.MISSION_TEMPLATES, "s": AiSettings.get(),
            "runs": MissionRun.objects.select_related("mission")[:15]})

    def post(self, request):
        a = request.POST.get("action")
        if a == "template":
            t = next((x for x in services.MISSION_TEMPLATES if x["key"] == request.POST.get("key")), None)
            if t:
                import datetime
                m = Mission(name=t["name"], goal=t["goal"], schedule=t["schedule"],
                            interval_minutes=t.get("interval_minutes", 60), notify=t.get("notify", "findings"),
                            at_time=datetime.time.fromisoformat(t.get("at_time", "07:30")), weekday=t.get("weekday", 0))
                m.next_run_at = m.compute_next()
                m.save()
                messages.success(request, f"Mission '{m.name}' added.")
        elif a == "run":
            m = get_object_or_404(Mission, pk=request.POST.get("pk"))
            try:
                services.settings_ready()
                from .tasks import run_mission_now
                run_mission_now.delay(str(m.pk), request.user.username)
                messages.info(request, f"'{m.name}' is running — the report appears here in a minute.")
            except services.AiUnavailable as e:
                messages.error(request, str(e))
        elif a == "toggle":
            m = get_object_or_404(Mission, pk=request.POST.get("pk"))
            m.enabled = not m.enabled
            m.next_run_at = m.compute_next() if m.enabled else None
            m.save()
        audit(request, f"ai-mission-{a}", None)
        return redirect(request.POST.get("next") or "/ai/missions/")


class MissionDetailView(View):
    def get(self, request, pk):
        m = get_object_or_404(Mission, pk=pk)
        return render(request, "ai/mission.html", {"m": m, "runs": m.runs.all()[:50]})


class RunView(View):
    def get(self, request, pk):
        run = get_object_or_404(MissionRun, pk=pk)
        msgs = [_msg_dict(x) for x in run.conversation.messages.all()] if run.conversation_id else []
        return render(request, "ai/run.html", {"run": run, "msgs": msgs,
                                               "proposals": ActionProposal.objects.filter(mission_run=run)})


class MissionCrud(Crud):
    model = Mission
    slug = "missions/manage"
    title = "Mission"
    icon = "bi-rocket-takeoff"
    fields = ["name", "goal", "schedule", "interval_minutes", "at_time", "weekday", "may_act", "notify", "enabled"]
    columns = ["name", "schedule", "notify", "enabled", "last_status"]

    @classmethod
    def base_url(cls):
        return "/ai/missions/manage/"

    @classmethod
    def after_save(cls, request, obj, created):
        obj.next_run_at = obj.compute_next() if obj.enabled else None
        Mission.objects.filter(pk=obj.pk).update(next_run_at=obj.next_run_at)


class DashboardsView(View):
    def get(self, request):
        return render(request, "ai/dashboards.html", {"dashboards": AiDashboard.objects.all(), "s": AiSettings.get()})

    def post(self, request):
        prompt = request.POST.get("prompt", "").strip()
        replace = AiDashboard.objects.filter(pk=request.POST.get("replace")).first() if request.POST.get("replace") else None
        try:
            services.settings_ready()
        except services.AiUnavailable as e:
            messages.error(request, str(e))
            return redirect("/ai/dashboards/")
        conv = services.build_dashboard(request.user, prompt, replace)
        return redirect(f"/ai/dashboards/building/{conv.pk}/")


class DashboardBuildingView(View):
    def get(self, request, pk):
        return render(request, "ai/building.html", {"conv": get_object_or_404(Conversation, pk=pk)})


class DashboardView(View):
    def get(self, request, pk):
        d = get_object_or_404(AiDashboard, pk=pk)
        if request.GET.get("format") == "json":
            return JsonResponse({"title": d.title, "widgets": render_data(d.spec)}, json_dumps_params={"default": str})
        return render(request, "ai/dashboard.html", {"d": d, "spec_json": json.dumps(d.spec, indent=2)})

    def post(self, request, pk):
        d = get_object_or_404(AiDashboard, pk=pk)
        a = request.POST.get("action")
        if a == "delete":
            d.delete()
            return redirect("/ai/dashboards/")
        if a == "pin":
            d.pinned = not d.pinned
            d.save(update_fields=["pinned", "updated"])
        elif a == "spec":
            try:
                d.spec = validate(json.loads(request.POST.get("spec", "")))
                d.title = request.POST.get("title", d.title)[:120]
                d.save()
                messages.success(request, "Dashboard saved.")
            except (ValueError, TypeError) as e:
                messages.error(request, f"Not saved: {e}")
        return redirect(f"/ai/dashboards/{d.pk}/")


class SettingsView(View):
    def get(self, request):
        s = AiSettings.get()
        return render(request, "ai/settings.html", {"s": s, "providers": PROVIDERS, "base_urls": json.dumps(BASE_URLS),
                                                    "modes": AiSettings.MODES, "privacy": AiSettings.PRIVACY})

    def post(self, request):
        s = AiSettings.get()
        p = request.POST
        if p.get("action") == "test":
            try:
                messages.success(request, f"Connected — the model replied: {services.test_connection()[:200]}")
            except Exception as e:
                AiSettings.objects.update(last_error=str(e)[:1000])
                messages.error(request, f"Connection failed: {e}")
            return redirect("/ai/settings/")
        if p.get("action") == "forget_key":
            s.api_key_enc = ""
            s.save()
            from . import team
            team.from_settings(s)
            messages.info(request, "API key removed.")
            return redirect("/ai/settings/")
        s.enabled = p.get("enabled") == "on"
        s.provider = p.get("provider", s.provider)
        s.base_url = p.get("base_url", "").strip()
        s.model = p.get("model", "").strip()
        if p.get("api_key", "").strip():
            s.set_key(p["api_key"])
        s.assistant_name = p.get("assistant_name", "").strip()[:40] or "Shield AI"
        try:
            s.temperature = max(0.0, min(float(p.get("temperature", 0.2)), 1.5))
            s.max_tokens = max(256, min(int(p.get("max_tokens", 1800)), 16000))
            s.daily_token_budget = max(0, int(p.get("daily_token_budget", 300000)))
        except ValueError:
            messages.error(request, "Numbers please.")
            return redirect("/ai/settings/")
        s.action_mode = p.get("action_mode", "approve")
        s.privacy = p.get("privacy", "full")
        s.extra_instructions = p.get("extra_instructions", "")[:3000]
        s.save()
        from . import team
        team.from_settings(s)
        audit(request, "ai-settings", s, provider=s.provider, model=s.model, mode=s.action_mode, enabled=s.enabled)
        messages.success(request, "AI settings saved." + (" Press 'Test connection' to check the key." if s.enabled else ""))
        return redirect("/ai/settings/")
