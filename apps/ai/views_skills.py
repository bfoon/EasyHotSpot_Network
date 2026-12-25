"""AI › Skills & tools: what the owner teaches the AI, the APIs it may call, and the projects it was let into."""
import json

from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify

from apps.core.models import audit, role_of
from apps.core.modules import is_enabled

from . import builder, skills
from .models import AiSettings, AiSkill, AiTool
from .tools import REGISTRY


def _may(request):
    return role_of(request.user) in ("admin", "superadmin")


def index(request):
    if request.method == "POST":
        if not _may(request):
            return HttpResponseForbidden("Only an administrator can change what the AI may do.")
        a, pk = request.POST.get("a", ""), request.POST.get("pk") or None
        if a == "starter":
            t = next((x for x in skills.STARTERS if x["slug"] == request.POST.get("slug")), None)
            if t:
                AiSkill.objects.get_or_create(slug=t["slug"], defaults={**t, "created_by": request.user.get_username()})
                messages.success(request, f"Added. Type /{t['slug']} in the chat, or just ask: the AI uses it when it fits.")
        elif a in ("skill_toggle", "skill_delete", "tool_toggle", "tool_delete"):
            model = AiSkill if a.startswith("skill") else AiTool
            row = get_object_or_404(model, pk=pk)
            if a.endswith("delete"):
                row.delete()
            else:
                model.objects.filter(pk=row.pk).update(enabled=not row.enabled)
            messages.success(request, f"{row}: {'removed' if a.endswith('delete') else 'off' if row.enabled else 'on'}.")
            audit(request, f"ai_{a}", None, name=str(row))
        return redirect("/ai/skills/")
    access = []
    if is_enabled("docker"):
        from apps.docker.models import AppAccess
        access = AppAccess.objects.filter(kind="ai").select_related("app", "repo")
    have = set(AiSkill.objects.values_list("slug", flat=True))
    return render(request, "ai/skills.html", {"skills": AiSkill.objects.all(), "tools": AiTool.objects.all(), "access": access,
                                              "starters": [s for s in skills.STARTERS if s["slug"] not in have], "docker": is_enabled("docker"),
                                              "s": AiSettings.get(), "can": _may(request)})


def skill(request, pk=None):
    if not _may(request):
        return HttpResponseForbidden("Only an administrator can change what the AI may do.")
    row = get_object_or_404(AiSkill, pk=pk) if pk else AiSkill()
    if request.method == "POST":
        p = request.POST
        row.title, row.when = p.get("title", "").strip()[:80], p.get("when", "").strip()[:240]
        row.slug = slugify(p.get("slug") or row.title)[:40]
        row.instructions, row.tools = p.get("instructions", "").strip()[:12000], p.getlist("tool")[:60]
        if not (len(row.slug) > 1 and row.when and row.instructions):
            messages.error(request, "A skill needs a title, when to use it, and its steps.")
        elif AiSkill.objects.filter(slug=row.slug).exclude(pk=row.pk).exists():
            messages.error(request, f"There is a skill /{row.slug} already.")
        else:
            row.created_by = row.created_by or request.user.get_username()
            row.save()
            audit(request, "ai_skill", None, name=row.slug)
            messages.success(request, f"Saved. Type /{row.slug} in the chat to use it.")
            return redirect("/ai/skills/")
    extra = sorted({t.name for t in builder.tools()} | set(row.tools) - set(REGISTRY))
    return render(request, "ai/skill_form.html", {"row": row, "names": [n for n in extra if n not in ("use_skill", "save_skill")] + sorted(REGISTRY)})


def tool(request, pk=None):
    if not _may(request):
        return HttpResponseForbidden("Only an administrator can change what the AI may do.")
    row = get_object_or_404(AiTool, pk=pk) if pk else AiTool()
    heads, tried = {}, None
    if request.method == "POST":
        p, a = request.POST, request.POST.get("a", "save")
        try:
            if a == "curl":
                got = builder.from_curl(p.get("curl", ""))
                heads = got.pop("headers")
                for k, v in got.items():
                    setattr(row, k, v)
                messages.info(request, "Read. Say what it does, look at the parameters, and save.")
            else:
                row.slug, row.description = p.get("slug", "").strip().lower(), p.get("description", "").strip()[:400]
                row.method, row.url, row.body = p.get("method", "GET"), p.get("url", "").strip()[:500], p.get("body", "").strip()[:8000]
                row.acts = p.get("acts") == "on"
                row.params = [{"name": n.strip(), "type": t, "about": b.strip()[:200], "required": f"{i}" in p.getlist("p_req")}
                              for i, (n, t, b) in enumerate(zip(p.getlist("p_name"), p.getlist("p_type"), p.getlist("p_about"))) if n.strip()][:20]
                heads = builder.header_lines(p.get("headers", ""))
                if heads or p.get("clear_headers") == "on":
                    builder.set_headers(row, heads)
                if AiTool.objects.filter(slug=row.slug).exclude(pk=row.pk).exists():
                    raise builder.ToolError("There is a tool with that name already.")
                builder.check(row)
                row.created_by = row.created_by or request.user.get_username()
                row.save()
                audit(request, "ai_tool", None, name=row.slug, url=row.url)
                if a == "try":
                    vals = json.loads(p.get("try_with") or "{}")
                    tried = json.dumps(builder.call(row, vals if isinstance(vals, dict) else {}), indent=1, default=str, ensure_ascii=False)[:6000]
                    messages.success(request, "Saved, and tried just now.")
                else:
                    messages.success(request, f"Saved. The AI can use {row.slug} from its next answer.")
                    return redirect("/ai/skills/")
        except ValueError as e:
            messages.error(request, str(e))
    saved = AiTool.objects.filter(pk=row.pk).exists()
    params = row.params + [{"name": "", "type": "string", "about": "", "required": False}] * 2
    apps = []
    if is_enabled("docker"):
        from apps.docker.models import WebApp
        apps = WebApp.objects.values_list("name", flat=True)
    return render(request, "ai/tool_form.html", {
        "row": row, "saved": saved, "params": params, "types": builder.TYPES, "methods": ("GET", "POST", "PUT", "PATCH", "DELETE"),
        "headers": "\n".join(f"{k}: {v}" for k, v in heads.items()), "has_headers": sorted(builder.headers(row)), "tried": tried, "apps": apps,
        "example": json.dumps({x["name"]: "" for x in row.params})})
