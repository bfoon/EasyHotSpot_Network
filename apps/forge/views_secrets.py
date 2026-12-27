"""Code & pipelines › a project › Secrets: passwords and keys found in the code, the project's .env on the box, and its
old versions. The work is in services/leaks.py and services/secretpurge.py; no page or answer has a value in it."""
from django.contrib import messages
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import re_path
from django.views.decorators.cache import never_cache

from apps.core.models import audit, role_of
from apps.devices.models import decrypt

from .githttp import READ_ROLES, WRITE_ROLES
from .models import Repo, Secret
from .services import git as G
from .services import leaks, secretpurge
from .services.secretscan import SIGNING, renew

ADMINS = ("superadmin", "admin")
HOW = {"code": "read from .env instead", "compose": "read from .env instead", "env": "kept on the box, out of Git",
       "file": "the file is kept on the box and put back for each build", "db": "taken out of Git", "hand": "by hand"}


@never_cache
def page(request, name):
    role = role_of(request.user)
    if role not in READ_ROLES:
        return HttpResponseForbidden("Your account cannot open this page.")
    r = get_object_or_404(Repo, name=name, is_config=False)
    if request.method == "POST":
        return _post(request, r, role)
    if not (r.leaks or {}).get("at") and not leaks.busy(r) and G.refs(r)["heads"]:
        from .tasks import look_now
        leaks.Steps(r, "Looking for passwords and keys")
        look_now.delay(str(r.pk))
        r.refresh_from_db()
    ok, L = set(r.leaks_ok or []), r.leaks or {}
    rows = [{**x, "do": HOW.get(x["how"], ""), "auto": x["how"] != "hand", "waved": x["fp"] in ok} for x in L.get("rows") or []]
    env = [{"name": s.name, "what": s.note, "public": s.was_public, "inside": leaks.inside(r, s.name), "empty": not decrypt(s.value_enc),
            "renew": renew(s.name, s.note), "signing": bool(SIGNING.search(s.name)), "updated": s.updated} for s in Secret.objects.filter(repo=r, in_env=True, path="")]
    old = [x for x in L.get("history") or [] if x["fp"] not in ok]
    now = [x for x in rows if x["sure"] and not x["waved"]]
    auto = [x for x in now if x["auto"]]
    return render(request, "forge/secrets.html", {
        "r": r, "leaks": L, "at": leaks.when(L.get("at")), "sure": now, "auto": auto, "maybe": [x for x in rows if not x["sure"] and not x["waved"]],
        "waved": [x for x in rows if x["waved"]], "env": sorted(env, key=lambda e: (not e["public"] or e["inside"], not e["empty"], not e["what"], e["name"])),
        "files": Secret.objects.filter(repo=r).exclude(path=""), "todo": sum(1 for e in env if e["public"] and not e["inside"]),
        "old": old, "history_at": leaks.when(L.get("history_at")), "progress": leaks.progress(r), "busy": leaks.busy(r),
        "held": [{**x, "branch": b} for b, rows_ in (r.held or {}).items() for x in rows_],
        "linked": r.mirror_mode == "link", "token": bool(r.mirror_secret_enc), "apps": leaks.apps_of(r),
        "to_push": [b for b, v in (r.link_state or {}).items() if v in ("ahead", "new")] if r.mirror_mode == "link" else [],
        "backups": secretpurge.backups(r) if role in ADMINS else [], "can_write": role in WRITE_ROLES, "is_admin": role in ADMINS})


def _post(request, r, role):
    if role not in WRITE_ROLES:
        return HttpResponseForbidden("Your account cannot change this project.")
    from . import tasks
    a, here = request.POST.get("a", ""), f"/forge/r/{r.name}/secrets/"
    who, mail = request.user.get_username(), request.user.email
    if leaks.busy(r) and a in ("look", "fix", "purge", "push", "release", "push_anyway"):
        messages.warning(request, "The box is still working on it: see below.")
        return redirect(here)
    try:
        if a == "look":
            leaks.Steps(r, "Looking for passwords and keys")
            tasks.look_now.delay(str(r.pk))
        elif a == "fix":
            ids = [str(x)[:40] for x in request.POST.getlist("id")][:2000]
            if not ids:
                raise leaks.LeakError("Tick what to move first.")
            leaks.Steps(r, "Moving secrets into .env")
            tasks.move_secrets.delay(str(r.pk), ids, who, mail)
        elif a in ("ok", "not_ok"):
            fp = request.POST.get("fp", "")[:40]
            have = [x for x in r.leaks_ok or [] if x != fp]
            r.leaks_ok = (have + [fp] if a == "ok" and fp else have)[-2000:]
            r.save(update_fields=["leaks_ok"])
        elif a == "value":
            leaks.set_value(r, request.POST.get("name", ""), request.POST.get("value", "").strip())
            messages.success(request, f"{request.POST.get('name')} has its new value. The app starts again with it.")
        elif a == "new_key":
            leaks.new_key(r, request.POST.get("name", ""))
            messages.success(request, f"{request.POST.get('name')} is new and only the box knows it. The app starts again; everyone signs in once more.")
        elif a == "changed":                                 # made new elsewhere, or worthless now
            Secret.objects.filter(repo=r, name=request.POST.get("name", ""), in_env=True).update(was_public=False)
        elif a == "release":
            leaks.Steps(r, "Fixing what holds back the push")
            tasks.release_held.delay(str(r.pk), who, mail)
        elif a == "push_anyway":
            res = tasks.link_sync(r, push=True, anyway=True)
            (messages.warning if res.get("note") else messages.success)(request, res.get("note") or "GitHub has the newest code.")
        elif a == "push":
            res = tasks.link_sync(r, push=True)
            (messages.warning if res.get("note") else messages.success)(request, res.get("note") or "GitHub has the newest code.")
        elif a == "purge":
            if role not in ADMINS:
                return HttpResponseForbidden("Only an administrator can clean the old versions.")
            if request.POST.get("confirm") != r.name:
                raise leaks.LeakError(f"Type {r.name} to clean its old versions.")
            leaks.Steps(r, "Cleaning the old versions")
            tasks.clean_history.delay(str(r.pk), who)
        elif a == "forget_backups":
            if role not in ADMINS:
                return HttpResponseForbidden("Only an administrator can do this.")
            for b in secretpurge.backups(r):
                (secretpurge.folder() / b["name"]).unlink(missing_ok=True)
            messages.success(request, "The copies with the old passwords are deleted.")
        elif a == "download":
            if role not in ADMINS:
                return HttpResponseForbidden("Only an administrator can take the .env with them.")
            audit(request, "forge_secrets_download", r)
            out = HttpResponse(leaks.as_zip(r), content_type="application/zip")
            out["Content-Disposition"] = f'attachment; filename="{r.name}-env.zip"'
            out["Cache-Control"] = "no-store"
            return out
    except (leaks.LeakError, G.GitError) as e:
        messages.error(request, str(e))
    if a in ("fix", "release", "push_anyway", "purge", "value", "ok", "forget_backups", "changed", "new_key"):
        audit(request, f"forge_secrets_{a}", r)
    return redirect(here)


@never_cache
def state(request, name):
    if role_of(request.user) not in READ_ROLES:
        return HttpResponseForbidden("Your account cannot open this page.")
    return JsonResponse(leaks.progress(get_object_or_404(Repo, name=name, is_config=False)))


urlpatterns = [re_path(r"^r/(?P<name>[a-z0-9][a-z0-9._-]{0,59})/secrets/$", page),
               re_path(r"^r/(?P<name>[a-z0-9][a-z0-9._-]{0,59})/secrets/state\.json$", state)]
