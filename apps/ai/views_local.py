"""The box's own AI — pages.

/ai/local/          the engine: install, on/off, models (download, use, remove), privacy, the index   (admins)
/ai/ask/            Ask your box: questions answered from what you may read, with sources            (everyone with /ai/)
/ai/docs/           the document assistant: summary, key points, actions, reply, rewrite, translate, facts, a question;
                    or write a new document — saved as an EasyOffice document
/ai/jobs/<id>/      a job as it is written (GET), save it as a document (POST)
/ai/docs/files/     your readable files, for the picker
"""
import json

from django.contrib import messages
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views.decorators.http import require_GET, require_POST

from apps.core.models import audit, role_of

from . import docs as D
from . import knowledge as K
from . import local as L
from .models import AiJob, AiSettings

ADMINS = ("superadmin", "admin")


def _admin(request):
    return role_of(request.user) in ADMINS


def _body(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or b"{}")
        except ValueError:
            return {}
    return request.POST


# ------------------------------------------------------------------ the engine page
def local_page(request):
    if not _admin(request):
        return HttpResponseForbidden("Only admins manage the box's AI engine.")
    s = AiSettings.get()
    if request.method == "POST":
        return _local_post(request, s)
    st = L.status()
    hw = L.hardware()
    chat, emb, why = L.recommend(hw)
    have = {m["name"] for m in st.get("models", [])}
    have |= {n.split(":")[0] for n in have if n.endswith(":latest")}
    cat = [{**m, "installed": m["name"] in have or f"{m['name']}:latest" in have,
            # an "8 GB" box reports about 7.6–7.8 GB: a model for 8 GB fits it (and what the box recommends always does)
            "fits": m["ram"] <= hw["ram_gb"] + 0.6 or m["name"] in (chat, emb),
            "speed": (sp := L.rates(m["name"]))["known"] and sp, "recommended": m["name"] in (chat, emb)} for m in L.CATALOGUE]
    threads, mem = L.limits(hw)
    return render(request, "ai/local.html", {"st": st, "hw": hw, "rec": {"chat": chat, "embed": emb, "why": why},
                                             "cat": cat, "s": s, "k": K.stats(), "lim": {"threads": threads, "memory_mb": mem},
                                             "title": "Local AI engine"})


def _local_post(request, s):
    from agent import client as agent
    a = request.POST.get("action", "")
    try:
        if a == "install":
            threads, mem = L.limits()
            chat, emb, _ = L.recommend()
            from .tasks import local_install
            AiSettings.objects.filter(pk=s.pk).update(local_chat_model=chat, local_embed_model=emb)
            local_install.delay(threads, mem, [chat, emb])     # the engine, then the models one after the other
            messages.success(request, f"Installing the engine, then {chat} and {emb} — this page shows how far. "
                                      "It can take a while on a slow line; you can leave this page.")
        elif a in ("on", "off"):
            agent.call("localai_service", on=(a == "on"), timeout=120)
            messages.success(request, "The local AI engine is on." if a == "on" else "The local AI engine is off.")
        elif a == "limits":
            agent.call("localai_service", on=True, threads=int(request.POST.get("threads") or 0),
                       memory_mb=int(request.POST.get("memory_mb") or 0), timeout=120)
            messages.success(request, "New limits saved; the engine restarted with them.")
        elif a == "pull":
            from .tasks import local_pull_all
            name = request.POST.get("name", "").strip()
            if not L.NAME_RE.match(name):
                raise ValueError("That is not a model name (e.g. qwen3:1.7b).")
            local_pull_all.delay([name])
            messages.success(request, f"Downloading {name}. The engine is online only for this download.")
        elif a == "remove":
            L.remove(request.POST.get("name", ""))
            name = request.POST.get("name", "")
            if s.local_chat_model == name:
                AiSettings.objects.filter(pk=s.pk).update(local_chat_model="")
            if s.local_quick_model == name:
                AiSettings.objects.filter(pk=s.pk).update(local_quick_model="")
            if s.local_embed_model == name:
                AiSettings.objects.filter(pk=s.pk).update(local_embed_model="")
            messages.success(request, f"{name} removed from the box.")
        elif a in ("use_chat", "use_embed"):
            name = request.POST.get("name", "").strip()
            field = "local_chat_model" if a == "use_chat" else "local_embed_model"
            old = s.local_chat_model
            AiSettings.objects.filter(pk=s.pk).update(**{field: name})
            if a == "use_chat":
                from . import way
                way.sync(AiSettings.get(), old)
            messages.success(request, f"{name} now {'answers and writes' if a == 'use_chat' else 'builds the search index'}.")
            if a == "use_embed":
                from .tasks import knowledge_index
                knowledge_index.delay()
        elif a in ("use_quick", "no_quick"):
            name = request.POST.get("name", "").strip() if a == "use_quick" else ""
            AiSettings.objects.filter(pk=s.pk).update(local_quick_model=name)
            messages.success(request, f"{name} does the short things now: formulas, one-line answers, small agents." if name else "One model does everything again.")
        elif a == "privacy":
            s.local_only = request.POST.get("local_only") == "on"
            s.allow_cloud_docs = request.POST.get("allow_cloud_docs") == "on" and not s.local_only
            if s.allow_cloud_docs and s.docs_first == "only" or not s.allow_cloud_docs and not s.local_only and s.docs_first in ("box", "outside"):
                s.docs_first = ""                          # (this switch and the door say the same)
            s.index_files = request.POST.get("index_files") == "on"
            s.index_planner = request.POST.get("index_planner") == "on"
            s.index_encrypted = request.POST.get("index_encrypted") == "on"
            s.index_max_mb = max(1, min(200, int(request.POST.get("index_max_mb") or 20)))
            if s.local_only and not s.enabled:
                s.enabled = True
            s.save()
            messages.success(request, "Saved." + (" Everything stays in the box." if s.local_only else ""))
        elif a == "index":
            from .tasks import knowledge_index
            knowledge_index.delay(600)
            messages.success(request, "Reading the box now — the counts below grow as it goes.")
        elif a == "uninstall":
            agent.call("localai_remove", keep_models=request.POST.get("keep") == "on", timeout=300)
            AiSettings.objects.filter(pk=s.pk).update(local_only=False)
            messages.success(request, "The local AI engine is removed.")
        else:
            raise ValueError("Unknown action.")
    except (L.LocalError, ValueError) as e:
        messages.error(request, str(e))
    except Exception as e:                                 # noqa: BLE001 - the root helper said why
        messages.error(request, f"The box could not do it: {e}")
    audit(request, f"ai.local.{a}", None, name=request.POST.get("name", ""))
    return redirect("/ai/local/")


@require_GET
def local_status(request):
    if not _admin(request):
        return HttpResponseForbidden()
    from django.core.cache import cache
    return JsonResponse({"running": L.running(), "pull": cache.get(L.PULL_KEY), "loaded": L.loaded(),
                         "index": K.stats()["last"]})


# ------------------------------------------------------------------ Ask your box
def _engine_note():
    try:
        where, model = D.engine()
        helper = where == "box" and D._helper() is not None
        return {"ok": True, "where": where, "model": model if where == "box" else model.get("model", ""), "helper": helper}
    except D.NoEngine as e:
        return {"ok": False, "error": str(e)}


def ask_page(request):
    if request.method == "POST":
        b = _body(request)
        q = (b.get("question") or "").strip()[:1000]
        if not q:
            return JsonResponse({"ok": False, "error": "Ask a question."}, status=400)
        src = b.get("sources") if isinstance(b, dict) else request.POST.getlist("sources")
        job = D.start(request.user, "ask", q, {"question": q, "sources": [x for x in (src or []) if x in
                                                                          ("files", "planner", "forms", "facts", "manual")]})
        return JsonResponse({"ok": True, "job": D.live(job)})
    jobs = AiJob.objects.filter(user=request.user, kind="ask")[:12]
    return render(request, "ai/ask.html", {"jobs": jobs, "engine": _engine_note(), "k": K.allowed(request.user).count(),
                                           "title": "Ask your box", "is_admin": _admin(request)})


# ------------------------------------------------------------------ the document assistant
def docs_page(request):
    if request.method == "POST":
        b = _body(request)
        kind = "draft" if b.get("task") == "draft" else "doc"
        if kind == "draft":
            prompt = (b.get("prompt") or "").strip()[:4000]
            job = D.start(request.user, "draft", prompt[:120] or "New document",
                          {"task": "draft", "prompt": prompt, "use_box": str(b.get("use_box")) in ("1", "true", "on", "True")})
            return JsonResponse({"ok": True, "job": D.live(job)})
        task = b.get("task") or "summary"
        if task not in D.TASKS:
            return JsonResponse({"ok": False, "error": "Unknown task."}, status=400)
        params = {"task": task, "lang": b.get("lang") or "English", "question": (b.get("question") or "")[:1000],
                  "title": (b.get("title") or "")[:200]}
        if b.get("file"):
            params["file"] = str(b["file"])
        elif (b.get("text") or "").strip():
            params["text"] = b["text"][:400000]
        else:
            return JsonResponse({"ok": False, "error": "Choose a document or paste some text."}, status=400)
        label = D.TASKS[task][0] + (f" → {params['lang']}" if task == "translate" else "")
        job = D.start(request.user, "doc", f"{label}: {params['title'] or 'pasted text'}", params)
        return JsonResponse({"ok": True, "job": D.live(job)})
    pre = None
    fid = request.GET.get("file")
    if fid:
        from apps.files import access
        from apps.files.models import File
        f = File.objects.filter(pk=fid, trashed_at=None).first() if _uuid(fid) else None
        if f is not None and access.can(access.file_level(request.user, f), "view"):
            pre = {"id": str(f.pk), "name": f.name}
    jobs = AiJob.objects.filter(user=request.user, kind__in=("doc", "draft"))[:12]
    return render(request, "ai/docs.html", {"jobs": jobs, "engine": _engine_note(), "tasks": D.TASKS, "langs": D.LANGS,
                                            "pre": pre, "title": "Document assistant", "is_admin": _admin(request)})


def _uuid(v):
    import uuid
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


@require_GET
def docs_files(request):
    from apps.files import access, media
    q = request.GET.get("q", "").strip()
    try:
        qs = access.visible_files(request.user).select_related("folder")
    except Exception:                                      # noqa: BLE001 - no file server for this person
        return JsonResponse({"files": []})
    if q:
        qs = qs.filter(name__icontains=q)
    out = []
    for f in qs.order_by("-updated")[:200]:
        if media.ext_of(f.name) in K.READABLE:
            out.append({"id": str(f.pk), "name": f.name, "folder": f.folder.name, "size": f.size,
                        "updated": f.updated.strftime("%d %b %Y")})
        if len(out) >= 30:
            break
    return JsonResponse({"files": out})


def job_view(request, pk):
    job = get_object_or_404(AiJob, pk=pk)
    if job.user_id != request.user.pk:
        raise Http404
    if request.method == "POST":
        try:
            f = D.save_as_document(job, request.user, (_body(request).get("name") or "").strip()[:80])
        except (ValueError, Exception) as e:                # noqa: BLE001 - the page says why
            return JsonResponse({"ok": False, "error": str(e)}, status=400)
        from apps.office import store
        audit(request, "ai.document.saved", f, job=str(job.pk))
        return JsonResponse({"ok": True, "url": store.editor_url(f), "name": f.name})
    return JsonResponse({"ok": True, "job": D.live(job)})


@require_POST
def job_delete(request, pk):
    AiJob.objects.filter(pk=pk, user=request.user).delete()
    return JsonResponse({"ok": True})


urlpatterns = [
    path("local/", local_page),
    path("local/status/", local_status),
    path("ask/", ask_page),
    path("docs/", docs_page),
    path("docs/files/", docs_files),
    path("jobs/<uuid:pk>/", job_view),
    path("jobs/<uuid:pk>/delete/", job_delete),
]
