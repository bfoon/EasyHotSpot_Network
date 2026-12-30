"""Docker apps & build tools: the server monitor, web apps, build tools, Windows build PCs, containers, the engine."""
import secrets

from django.contrib import messages
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.models import audit, role_of
from apps.forge.services.git import GitError

from .models import AppDeploy, BuildHelper, DockerSettings, HelperJob, ToolPack, WebApp
from .services import catalog, djangokit, engine, helpers, monitor, pipeline, webapps
from .services.engine import DockerError

ADMINS = ("superadmin", "admin")
WRITERS = ADMINS + ("dev",)
TABS = [("monitor", "Server monitor", "bi-speedometer", "/docker/"), ("apps", "Web apps", "bi-window-stack", "/docker/apps/"),
        ("tools", "Build tools", "bi-tools", "/docker/tools/"), ("helpers", "Windows build PCs", "bi-windows", "/docker/helpers/"),
        ("access", "API & access", "bi-key", "/docker/access/"),
        ("containers", "Containers & images", "bi-boxes", "/docker/containers/"),
        ("engine", "Docker engine", "bi-gear-wide-connected", "/docker/engine/")]


def _can(request, roles):
    return role_of(request.user) in roles


def _ctx(request, tab, **kw):
    st = engine.status()
    role = role_of(request.user)
    return {"tabs": TABS, "tab": tab, "st": st, "ready": bool(st.get("installed") and st.get("running")),
            "settings": DockerSettings.get(), "progress": engine.progress(), "can_write": role in WRITERS,
            "is_admin": role in ADMINS, "domain": webapps.domain(), **kw}


def _back(request, default):
    nxt = request.POST.get("next") or default
    return redirect(nxt if nxt.startswith("/docker/") else default)


def _human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


# ─────────────────────────────── the server monitor ───────────────────────────────

def overview(request):
    ctx = _ctx(request, "monitor")
    ctx["apps"] = WebApp.objects.all()
    ctx["packs"] = ToolPack.objects.filter(status="ready")
    ctx["helpers_n"] = BuildHelper.objects.filter(enabled=True).count()
    ctx["recent"] = AppDeploy.objects.select_related("app")[:6]
    from apps.forge.models import PJob
    recent = PJob.objects.filter(status__in=("running", "success", "failed")).select_related("pipeline__repo") \
        .order_by("-started")[:80] if ctx["ready"] else []
    ctx["builds"] = [j for j in recent if j.spec.get("image") or j.spec.get("runs_on") or j.spec.get("deploy")][:8]
    ctx["req"] = _requirements()
    return render(request, "docker/monitor.html", ctx)


def _requirements():
    import platform
    import shutil

    import psutil
    vm = psutil.virtual_memory()
    du = shutil.disk_usage("/var/lib")
    arch = platform.machine()
    return [{"what": "Processor", "have": f"{psutil.cpu_count()} cores · {arch}", "ok": arch in ("x86_64", "aarch64", "amd64", "arm64"),
             "need": "64-bit (x86 or ARM)"},
            {"what": "Memory", "have": _human(vm.total), "ok": vm.total >= 3.5 * 1024 ** 3,
             "need": "4 GB for web apps · 8 GB to build Android apps"},
            {"what": "Free disk", "have": _human(du.free), "ok": du.free >= 15 * 1024 ** 3,
             "need": "15 GB · 40 GB with the Android tools"}]


def live(request):
    """The monitor's snapshot (every few seconds)."""
    snap = monitor.snapshot()
    return JsonResponse(snap)


def history(request):
    try:
        minutes = max(30, min(int(request.GET.get("m", 180)), 2880))
    except ValueError:
        minutes = 180
    return JsonResponse(monitor.history(minutes))


# ─────────────────────────────── web apps ───────────────────────────────

def apps(request):
    if request.method == "POST":
        return _new_app(request)
    ctx = _ctx(request, "apps")
    from apps.forge.models import Repo
    ctx.update(apps=[{"a": a, "url": webapps.url(a), "public": webapps.public_url(a)} for a in WebApp.objects.select_related("repo")],
               templates=catalog.current().get("apps", []), repos=Repo.objects.filter(is_config=False).order_by("name"),
               groups=list(dict.fromkeys(t.get("group", "Apps") for t in catalog.current().get("apps", []))))
    return render(request, "docker/apps.html", ctx)


def _new_app(request):
    if not _can(request, WRITERS):
        return HttpResponseForbidden("Your account cannot add apps.")
    kind = request.POST.get("kind", "template")
    name = request.POST.get("name", "")
    try:
        if kind == "github":
            app, seen = webapps.from_github(name, request.POST.get("gh_url", ""), secret=request.POST.get("gh_token", ""),
                                            branch=request.POST.get("gh_branch", ""), title=request.POST.get("title", ""),
                                            link=request.POST.get("gh_link") == "on", push_auto=request.POST.get("gh_push") == "on",
                                            by=request.user.get_username(),
                                            compose=request.POST.get("gh_compose", "on") == "on")
            audit(request, "docker_app_add", app, template="github", source=app.repo.mirror_url or "")
            if seen["stack"]:
                messages.success(request, f"{app.title}: {seen['stack']}{_project_said(seen.get('project'))} — the first "
                                          f"version is building now (a few minutes the first time). {seen['note']}".strip())
            else:
                messages.warning(request, f"{app.title} is linked to the project, but {seen['note']}")
            return redirect(f"/docker/apps/{app.name}/")
        if kind == "repo":
            from apps.forge.models import Repo
            repo = get_object_or_404(Repo, name=request.POST.get("repo", ""))
            app = webapps.create(name, title=request.POST.get("title", ""), repo=repo, branch=request.POST.get("branch") or repo.default_branch,
                                 port=int(request.POST.get("repo_port") or 80), dockerfile=request.POST.get("dockerfile") or "Dockerfile",
                                 by=request.user.get_username())
        elif kind == "image":
            env = {}
            for line in request.POST.get("env", "").splitlines():
                k, sep, v = line.partition("=")
                if sep and k.strip():
                    env[k.strip()] = v.strip()
            app = webapps.create(name, title=request.POST.get("title", ""), image=request.POST.get("image", "").strip(),
                                 port=int(request.POST.get("port") or 80), env=env,
                                 volume_path=request.POST.get("volume_path", "").strip(), by=request.user.get_username())
        else:
            app = webapps.create(name, title=request.POST.get("title", ""), template=request.POST.get("template", ""),
                                 by=request.user.get_username())
    except (DockerError, ValueError, GitError) as e:
        messages.error(request, str(e))
        from urllib.parse import urlencode
        keep = {k: request.POST.get(k, "") for k in ("kind", "name", "title", "gh_url", "gh_branch") if request.POST.get(k)}
        return redirect("/docker/apps/?" + urlencode(keep) + "#new")
    except Exception as e:                               # noqa: BLE001 — a validation error of the model
        messages.error(request, "; ".join(getattr(e, "messages", [str(e)])))
        return redirect("/docker/apps/#new")
    audit(request, "docker_app_add", app, template=app.template)
    if app.template == "repo":
        messages.success(request, f"{app.title} is linked to {app.repo.name} ({app.branch}). Push to it, or press Deploy now.")
    else:
        messages.success(request, f"{app.title} is starting: the first start downloads its images.")
    return redirect(f"/docker/apps/{app.name}/")


def app_detail(request, name):
    app = get_object_or_404(WebApp.objects.select_related("repo"), name=name)
    if request.method == "POST":
        return _app_post(request, app)
    reach = webapps.reach_for(app, getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", ""),
                              request.get_host())
    ctx = _ctx(request, "apps", app=app, url=webapps.url(app), public=webapps.public_url(app), reach=reach,
               state=webapps.state(app) if engine.status().get("running") else {"parts": []},
               deploys=app.deploys.select_related("pipeline")[:20], template=catalog.template(app.template),
               env=(app.spec.get("services", {}).get(app.main) or {}).get("env", {}),
               dockerfiles=[(k, v[0]) for k, v in pipeline.DOCKERFILES.items()],
               wan=webapps.wan_address(), staff=[n for n in webapps.staff_networks() if not n.startswith("127.")])
    ctx["pipelines"] = app.repo.pipelines.all()[:6] if app.repo else []
    ctx["has_dockerfile"] = _has_dockerfile(app)
    from .services import share
    ctx["share_line"], ctx["share_hours"], ctx["share_modes"] = share.state(), share.HOURS, WebApp.SHARE
    ctx["access"] = app.access.all()
    ctx["naps"] = [(0, "never"), (1, "1 hour"), (4, "4 hours"), (24, "a day"), (72, "3 days")]
    ctx["gh"] = github_ctx(request, app)
    ctx["build"] = webapps.build_info(app)
    from apps.team import copies
    ctx["team"] = copies.brief(app)
    ctx["unmet"] = webapps.unmet(app)
    if app.repo:
        from apps.forge.services import leaks
        ctx["leaky"], ctx["sealed"] = leaks.open_rows(app.repo), app.repo.secrets.filter(in_env=True).count()
    ctx["parts_extra"] = [(k, "the same program" if v.get("same") else v.get("image", "")) for k, v in (app.spec.get("services") or {}).items() if k != app.main]
    ctx["admin_login"] = ctx["env"].get("DJANGO_SUPERUSER_USERNAME") if app.spec.get("release") == "django" else ""
    ctx["dj"] = {"stale": djangokit.stale(app), "older": djangokit.older(app) and app.status in ("running", "sleeping"), "opts": djangokit.opts(app), "runs": sorted(djangokit.WHAT.items()),
                 "up": app.status == "running"} if djangokit.is_django(app) else None
    ctx["can_let_in"] = bool(reach["viewer"]) and not reach["in_office"] and not (reach["internet"] and reach["internet"]["ok"])
    return render(request, "docker/app.html", ctx)


LINK_WORDS = {"same": ("in step", "ok"), "ahead": ("work here, not on GitHub yet", "busy"),
              "new": ("made here, not on GitHub yet", "busy"), "behind": ("newer on GitHub: comes in at the next pull", ""),
              "theirs": ("new on GitHub: comes in at the next pull", ""), "diverged": ("changed on both sides: merge", "bad"),
              "gone": ("deleted on GitHub, kept here", "warn")}


def github_ctx(request, app):
    """The app's project and GitHub, for its card: linked or not, each branch against GitHub, what to press."""
    r = app.repo
    if r is None:
        return None
    from apps.forge.api import link_web
    linked = r.mirror_mode == "link" and bool(r.mirror_url)
    st = r.link_state or {}
    rows = [{"name": b, "state": v, "text": LINK_WORDS.get(v, (v, ""))[0], "tone": LINK_WORDS.get(v, ("", ""))[1],
             "mine": b == app.branch} for b, v in sorted(st.items(), key=lambda kv: (kv[0] != app.branch, kv[0]))]
    web = link_web(r.mirror_url) if linked else ""
    return {"linked": linked, "other": r.mirror_mode in ("pull", "push") and bool(r.mirror_url), "url": r.mirror_url,
            "web": web, "short": web.split("://", 1)[-1].removeprefix("github.com/") if web else "",
            "github": "github.com" in (r.mirror_url or ""), "rows": rows[:12], "more": max(0, len(rows) - 12),
            "to_push": sum(1 for x in rows if x["state"] in ("ahead", "new")),
            "both": [x["name"] for x in rows if x["state"] == "diverged"],
            "token": bool(r.mirror_secret_enc), "auto": r.link_push_auto, "note": r.mirror_note, "held": bool(r.held), "when": r.mirrored,
            "branch": st.get(app.branch, ""), "clone": request.build_absolute_uri(f"/git/{r.name}.git"),
            "token_page": "https://github.com/settings/personal-access-tokens/new"}


def _has_dockerfile(app):
    if not app.repo:
        return None
    from apps.forge.services import git as G
    sha = G.resolve(app.repo, app.branch)
    if not sha:
        return False
    try:
        G.blob(app.repo, sha, app.dockerfile or "Dockerfile")
        return True
    except G.GitError:
        return False


def _app_post(request, app):
    if not _can(request, WRITERS):
        return HttpResponseForbidden("Your account cannot change apps.")
    a = request.POST.get("a", "")
    here = f"/docker/apps/{app.name}/"
    try:
        if a in ("start", "stop", "restart"):
            if a == "start" and app.repo_id and not app.image_tag:      # nothing built yet: build it first
                p = pipeline.deploy_pipeline(app, who=request.user.get_username())
                messages.success(request, f"Nothing was built yet: pipeline #{p.number} builds {app.branch} and runs it.")
            elif a != "stop" and app.image_tag and (djangokit.stale(app) or djangokit.older(app)):   # made again, so it gets the kit of now
                from .tasks import app_start
                app_start.delay(str(app.pk))
                messages.success(request, "Starting again with the box's newest Django kit; its data comes along.")
            elif a == "start" and app.status in ("new", "failed"):
                from .tasks import app_start
                app_start.delay(str(app.pk), True)
                messages.success(request, f"{app.title} is starting.")
            elif a == "start" and app.status == "sleeping":
                webapps.wake(app, wait=30)
                messages.success(request, "Awake again.")
            else:
                webapps.action(app, a)
                messages.success(request, {"start": "Started.", "stop": "Stopped.", "restart": "Restarted."}[a])
        elif a == "why":                                # it runs, nobody gets an answer: look, and put right what the box can
            from .services import doctor
            found = doctor.look(app)
            if app.status == "failed" and found["kind"] == "ok" and webapps.late(app):
                messages.success(request, f"{app.title} answers now: it is live.")
            elif found["kind"] == "ok":
                webapps.check_health(app)
                messages.success(request, f"{app.title} answers now.")
            elif found["fix"]:
                from .tasks import app_heal
                app_heal.delay(str(app.pk))
                messages.info(request, f"Found: {found['say']}. The box puts it right and starts the app again; look here in a minute.")
            else:
                more = webapps.why_down(app)
                messages.warning(request, f"Found: {found['say']}." + (f" And {more}" if more else ""))
        elif a == "update":
            from .tasks import app_update
            WebApp.objects.filter(pk=app.pk).update(status="deploying")
            app_update.delay(str(app.pk))
            messages.success(request, "Downloading newer images; the version before runs again if they don't answer.")
        elif a == "deploy":
            p = pipeline.deploy_pipeline(app, who=request.user.get_username())
            messages.success(request, f"Pipeline #{p.number} deploys {app.branch} now.")
        elif a == "rollback":                           # runs here: a minute at most
            d = webapps.roll_back(app, request.POST.get("deploy"), by=request.user.get_username())
            messages.success(request, f"Back to {d.sha[:8] or d.image}.")
        elif a == "internet":
            webapps.set_internet(app, request.POST.get("on") == "1", request.POST.get("port") or None,
                                 request.POST.get("allow", "").strip())
            messages.success(request, "Saved. Press Apply (top bar) so the firewall opens or closes the port."
                             if request.POST.get("on") == "1" else "It no longer answers on the internet once you press Apply.")
        elif a == "settings":
            env = {}
            for line in request.POST.get("env", "").splitlines():
                k, sep, v = line.partition("=")
                if sep and k.strip():
                    env[k.strip()] = v.strip()
            spec = app.spec
            spec.setdefault("services", {}).setdefault(app.main, {})["env"] = env
            app.spec = spec
            app.title = request.POST.get("title", app.title)[:80] or app.title
            app.memory_mb = max(0, int(request.POST.get("memory_mb") or 0))
            app.cpus = max(0.0, float(request.POST.get("cpus") or 0))
            app.upload_mb = max(1, min(int(request.POST.get("upload_mb") or 64), 2048))
            if app.repo:
                app.branch = request.POST.get("branch") or app.branch
                app.dockerfile = request.POST.get("dockerfile") or app.dockerfile
                app.auto_deploy = request.POST.get("auto_deploy") == "1"
                app.spec = {**app.spec, "fast": "" if request.POST.get("fast") == "1" else "off"}
                app.port = int(request.POST.get("port") or app.port)
            app.save()
            if app.status != "new" and (app.template != "repo" or app.image_tag):
                from .tasks import app_start
                app_start.delay(str(app.pk))
            messages.success(request, "Saved; the app restarts with it.")
        elif a == "dockerfile" and request.POST.get("where") == "box":
            kind = request.POST.get("kind", "")
            if kind == "detect":
                sha = app.repo and _branch_sha(app)
                seen = pipeline.detect(app.repo, sha) if sha else None
                if not seen:
                    raise DockerError(f"The branch {app.branch} is empty.")
                if seen["own"]:
                    WebApp.objects.filter(pk=app.pk).update(box_dockerfile="", stack=seen["stack"], port=seen["port"],
                                                            dockerfile=seen["own"])
                else:
                    WebApp.objects.filter(pk=app.pk).update(box_dockerfile=seen["dockerfile"], stack=seen["stack"][:60],
                                                            port=seen["port"])
                label = seen["stack"]
            elif kind in pipeline.DOCKERFILES:
                label, text, port = pipeline.DOCKERFILES[kind]
                WebApp.objects.filter(pk=app.pk).update(box_dockerfile=text, stack=label[:60], port=port)
            else:
                raise DockerError("Choose a kind of Dockerfile.")
            app.refresh_from_db()
            p = pipeline.deploy_pipeline(app, who=request.user.get_username())
            messages.success(request, f"{label}: the box keeps this Dockerfile itself (the project is not changed). "
                                      f"Pipeline #{p.number} builds it now.")
        elif a == "dockerfile":
            pipeline.add_dockerfile(app, request.POST.get("kind", ""), request.user.get_username(), request.user.email)
            WebApp.objects.filter(pk=app.pk).update(box_dockerfile="")
            messages.success(request, "A Dockerfile was committed; its pipeline deploys it.")
        elif a.startswith("gh_"):
            _github_post(request, app, a)
        elif a == "share":                              # its public address through TapTap
            from .services import share
            mode = request.POST.get("share", "off")
            share.set_share(app, mode, request.POST.get("hours") or 0)
            app.refresh_from_db()
            where = app.share_url or app.share_api
            messages.success(request, "Closed: nobody reaches it from the internet through TapTap any more." if mode == "off" else
                             f"Public now{': ' + where if where else ''}. The first line to TapTap takes a few seconds.")
        elif a in ("dj_debug", "dj_key"):               # switches of the Django kit: it starts again with them
            if not djangokit.is_django(app):
                raise DockerError("This is not a Django app.")
            if a == "dj_debug":
                v = request.POST.get("debug", "")
                djangokit.change(app, debug=v if v in ("0", "1") else "")
                said = {"0": "DEBUG is off", "1": "DEBUG is on"}.get(v, "DEBUG is as the project says")
            else:
                djangokit.own_key(app)
                said = "It has its own SECRET_KEY, kept on the box only (everyone signs in again)"
            from .tasks import app_start
            app_start.delay(str(app.pk))
            messages.success(request, f"{said}. The app starts again with it.")
        elif a == "sleep":
            app.sleep_hours = max(0, min(int(request.POST.get("hours") or 0), 720))
            app.save(update_fields=["sleep_hours", "updated"])
            messages.success(request, f"Sleeps after {app.sleep_hours} h without visitors." if app.sleep_hours else "It never sleeps now.")
        elif a == "rescan":                             # look at the project again: its Dockerfile, its compose file
            sha = app.repo and _branch_sha(app)
            if not sha:
                raise DockerError(f"The branch {app.branch} is empty.")
            seen = pipeline.detect(app.repo, sha)
            WebApp.objects.filter(pk=app.pk).update(
                box_dockerfile=seen["dockerfile"], stack=seen["stack"][:60], port=seen["port"],
                dockerfile=seen["own"] or app.dockerfile)
            app.refresh_from_db()
            got = webapps.project_parts(app, sha, seen, compose=request.POST.get("compose") == "on")
            p = pipeline.deploy_pipeline(app, sha=sha, who=request.user.get_username())
            messages.success(request, f"Looked again: {seen['stack']}, port {seen['port']}{_project_said(got)}. "
                                      f"Pipeline #{p.number} builds and runs it now.")
        elif a == "let_me_in":                          # this computer, on the internet side: its own way in
            ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")
            port, changed = webapps.let_in(app, ip)
            messages.success(request, f"Port {port} of the internet side lets in {ip}"
                                      + (" — Apply opens it in the firewall." if changed else "."))
        elif a == "delete":
            if request.POST.get("confirm") != app.name:
                messages.error(request, f"Type {app.name} to remove the app.")
                return redirect(here + "#danger")
            webapps.remove(app, data=request.POST.get("data") == "1")
            audit(request, "docker_app_remove", None, app=app.name)
            messages.success(request, f"{app.title} was removed.")
            return redirect("/docker/apps/")
    except (DockerError, ValueError, GitError) as e:
        messages.error(request, str(e))
    audit(request, f"docker_app_{a}", app)
    return redirect(here + ("#github" if a.startswith("gh_") else ""))


def _project_said(got):
    """ · with db (postgres:15) from docker-compose.yml · migrations before it starts"""
    if not got:
        return ""
    out = ""
    if got.get("parts"):
        out += f" · with {', '.join(got['parts'])} from {got['file']}"
    if got.get("release") == "django":
        out += " · the database is brought up to date before it starts (first sign-in: admin, password in Settings)"
    return out


def _branch_sha(app):
    from apps.forge.services import git as G
    return G.resolve(app.repo, app.branch)


def _github_post(request, app, a):
    """The app's project and GitHub: link it, pull, push, the token, push by itself, unlink."""
    from apps.devices.models import encrypt
    from apps.forge.services import git as G
    from apps.forge.tasks import link_sync
    r = app.repo
    if r is None:
        raise DockerError("This app is not built from a repository.")
    token = request.POST.get("gh_token", "").strip()
    checked = ""
    if a == "gh_link":
        url, _b = G.remote_url(request.POST.get("gh_url", ""))
        G.remote_heads(url, token)                      # reachable, and the token may read it: before anything changes
        r.mirror_url, r.mirror_mode, r.link_state = url, "link", {}
        if token:
            r.mirror_secret_enc = encrypt(token)
        r.link_push_auto = request.POST.get("gh_push") == "on" and bool(r.mirror_secret_enc)
        r.save()
        checked = token
        res = link_sync(r, push=r.link_push_auto)
        messages.success(request, f"Linked to {url.removesuffix('.git')}. " + _said(res))
    elif r.mirror_mode != "link":
        raise DockerError("Link the project to GitHub first.")
    elif a in ("gh_pull", "gh_push"):
        if token:
            r.mirror_secret_enc = encrypt(token)
            r.save(update_fields=["mirror_secret_enc"])
        if a == "gh_push" and not r.mirror_secret_enc:
            raise DockerError("Pushing needs a GitHub token that may write to the project: paste one first.")
        res = link_sync(r, push=a == "gh_push")
        (messages.warning if res.get("note") else messages.success)(request, _said(res) or "Nothing new on either side.")
    elif a == "gh_settings":
        if token:
            r.mirror_secret_enc = encrypt(token)
            checked = token
        if request.POST.get("forget") == "1":
            r.mirror_secret_enc = ""
        r.link_push_auto = request.POST.get("gh_push") == "on" and bool(r.mirror_secret_enc)
        r.save(update_fields=["mirror_secret_enc", "link_push_auto"])
        messages.success(request, "Saved." + ("" if r.mirror_secret_enc or not request.POST.get("gh_push") else
                                              " Pushing by itself needs a token: paste one."))
    elif a == "gh_unlink":
        r.mirror_mode, r.link_push_auto = "none", False
        r.save(update_fields=["mirror_mode", "link_push_auto"])
        messages.success(request, "No longer linked: the code stays on the box, GitHub is not changed.")
    if checked:                                             # a new token: may it write? Asked now, not at the first push
        why = G.may_push(r, r.mirror_url, checked)
        if why:
            messages.error(request, f"The token is saved, and the box can read with it, but not push. {why}")
        else:
            messages.success(request, "The token works: the box may push to the project.")


def _said(res):
    words = {"arrived": "new from GitHub", "pulled": "brought up to date", "pushed": "sent to GitHub"}
    out = []
    for side in ("pulled", "pushed"):
        for b, what in (res.get(side) or {}).items():
            if what in words:
                out.append(f"{b}: {words[what]}")
            elif what.startswith(("refused", "deleted", "changed on both", "held back")):
                out.append(f"{b}: {what}")
    note = res.get("note") or ""
    return ("; ".join(out) + (". " if out else "") + (note if note and note not in "; ".join(out) else "")).strip()


def app_upload(request, name):
    app = get_object_or_404(WebApp, name=name)
    if request.method != "POST" or not _can(request, WRITERS):
        return HttpResponseForbidden("Your account cannot change apps.")
    f = request.FILES.get("site")
    if not f:
        messages.error(request, "Choose a .zip of the website.")
    else:
        try:
            r = webapps.upload_site(app, f)
            messages.success(request, f"{r.get('files', 0)} files are live.")
        except DockerError as e:
            messages.error(request, str(e))
    return redirect(f"/docker/apps/{app.name}/")


def app_django(request, name):
    """The Django card: GET its check-up, POST one of its buttons (JSON, so a password is in no page or log)."""
    app = get_object_or_404(WebApp, name=name)
    if not djangokit.is_django(app):
        raise Http404
    try:
        if request.method == "POST":
            if not _can(request, WRITERS):
                return HttpResponseForbidden("Your account cannot change apps.")
            what = request.POST.get("what", "")
            if what == "person":
                r = djangokit.person(app, request.POST.get("username", ""), request.POST.get("password", ""),
                                     request.POST.get("email", ""), create=request.POST.get("create") == "1")
                audit(request, "docker_app_django_person", app, username=request.POST.get("username", "")[:150])
                return JsonResponse({"ok": True, "text": "Made: sign in at /admin/." if r.get("new") else "Its password is changed."})
            if what not in djangokit.WHAT:
                raise DockerError("Choose what to run.")
            r = djangokit.ask(app, what)
            djangokit.forget(app)
            audit(request, "docker_app_django_run", app, what=what)
            return JsonResponse({"ok": bool(r.get("ok")), "text": r.get("text", "").strip() or "Done."})
        if app.status != "running" or not app.spec.get("kit"):
            return JsonResponse({"ok": False, "text": "It answers when it runs with the box's Django kit."})
        r = djangokit.report(app, fresh=request.GET.get("fresh") == "1")
        return JsonResponse({"ok": True, "rows": djangokit.rows(app, r), "about": f"Django {r.get('django', '?')} · Python "
                             f"{r.get('python', '?')} · {r.get('settings', '')}"
                             + (f" · {r['users']} user{'s' if r['users'] != 1 else ''}" if "users" in r else "")})
    except DockerError as e:
        return JsonResponse({"ok": False, "text": str(e)})


def app_logs(request, name):
    app = get_object_or_404(WebApp, name=name)
    part = request.GET.get("part") or app.main
    if part == "build":                                  # the latest build of a repository app
        from apps.forge.models import PJob
        from apps.forge.services import ci
        job = (PJob.objects.filter(pipeline__repo_id=app.repo_id, spec__deploy=app.name).order_by("-pipeline__created")
               .first() if app.repo_id else None)
        if job is None:
            return JsonResponse({"text": "No build yet.", "ok": True})
        text, _ = ci.read_log(job)
        lines = text.rstrip().splitlines()[-int(request.GET.get("tail") or 300):]
        head = f"pipeline #{job.pipeline.number} · {job.status}{' · ' + job.note if job.note else ''}"
        return JsonResponse({"text": head + "\n\n" + ("\n".join(lines) or "Waiting for the build to start…"), "ok": True,
                             "status": job.status})
    if app.status == "new" and part in (app.spec.get("services") or {}):
        return JsonResponse({"text": "Nothing runs yet." + (" Its build is under “build” in this list." if app.repo_id else ""),
                             "ok": True})
    if part not in (app.spec.get("services") or {}):
        raise Http404
    try:
        r = engine.call("docker_logs", name=f"ehs-{app.name}-{part}", tail=int(request.GET.get("tail") or 300), timeout=40)
    except DockerError as e:
        r = {"text": str(e), "ok": False}
    return JsonResponse(r)


def app_live(request, name):
    app = get_object_or_404(WebApp, name=name)
    ct = [c for c in monitor.containers() if c["app"] == app.name]
    return JsonResponse({"status": app.status, "health": app.health, "health_ms": app.health_ms, "parts": ct,
                         "error": app.last_error})


# ─────────────────────────────── build tools ───────────────────────────────

def tools(request):
    if request.method == "POST":
        return _tools_post(request)
    cat = catalog.current()
    have = {p.key: p for p in ToolPack.objects.all()}
    groups = {}
    for t in cat.get("tools", []):
        p = have.get(t["key"])
        newer = bool(p and p.status == "ready" and p.tag not in t["tags"])
        groups.setdefault(t.get("group", "Tools"), []).append({"t": t, "p": p, "size": _human(p.bytes) if p and p.bytes else "",
                                                               "newer": newer})
    from apps.forge.models import Repo
    ctx = _ctx(request, "tools", groups=groups, cat=cat, repos=Repo.objects.filter(is_config=False).order_by("name"),
               used=sum(p.bytes for p in have.values()), used_h=_human(sum(p.bytes for p in have.values())),
               windows=cat.get("windows_pc") or {})
    return render(request, "docker/tools.html", ctx)


def _tools_post(request):
    a, key = request.POST.get("a", ""), request.POST.get("key", "")
    if a == "recipe":
        if not _can(request, WRITERS):
            return HttpResponseForbidden("Your account cannot change repositories.")
        from apps.forge.models import Repo
        repo = get_object_or_404(Repo, name=request.POST.get("repo", ""))
        text = request.POST.get("recipe", "")
        try:
            sha = pipeline.add_recipe(repo, request.POST.get("branch") or repo.default_branch, text, request.user.get_username(),
                                      request.user.email)
            messages.success(request, f"Added to {repo.name}'s .ehs-ci.yml ({(sha or '')[:8]}); its pipeline runs now.")
        except Exception as e:                           # noqa: BLE001 — CiError, GitError, DockerError
            messages.error(request, str(e))
        return redirect("/docker/tools/")
    if not _can(request, ADMINS):
        return HttpResponseForbidden("Only an admin installs tools.")
    from . import tasks
    if a in ("install", "update"):
        t = catalog.tool(key)
        tag = request.POST.get("tag", "")
        if t is None or (tag and tag not in t["tags"]):
            messages.error(request, "That tool or version is not in the catalog.")
        else:
            ToolPack.objects.update_or_create(key=key, defaults={"image": f"{t['image']}:{tag or t['tag']}"})
            ToolPack.objects.filter(key=key).update(status="installing" if a == "install" else "updating")
            tasks.tool_install.delay(key, tag)
            messages.success(request, f"{t['name']}: downloading. It keeps its own version; the box's updates don't touch it.")
    elif a == "remove":
        tasks.tool_remove.delay(key)
        messages.success(request, "Removing the tool and its build cache.")
    elif a == "update_all":
        for p in ToolPack.objects.filter(status="ready"):
            tasks.tool_install.delay(p.key)
        messages.success(request, "Checking every tool for a newer build.")
    elif a == "catalog":
        doc = catalog.refresh()
        if doc:
            messages.success(request, f"The catalog is up to date (version {doc.get('version')}, {doc.get('updated', '')}).")
        else:
            messages.error(request, DockerSettings.get().catalog_note or "Could not read the catalog.")
    elif a == "auto":
        DockerSettings.objects.update(auto_update_tools=request.POST.get("on") == "1")
        messages.success(request, "Saved.")
    audit(request, f"docker_tool_{a}", None, tool=key)
    return redirect("/docker/tools/")


# ─────────────────────────────── Windows build PCs ───────────────────────────────

def helpers_page(request):
    if request.method == "POST":
        if not _can(request, ADMINS):
            return HttpResponseForbidden("Only an admin adds build PCs.")
        a = request.POST.get("a", "")
        if a == "add":
            name = request.POST.get("name", "").strip() or f"Windows PC {BuildHelper.objects.count() + 1}"
            if BuildHelper.objects.filter(name=name).exists():
                messages.error(request, f"There is a PC called {name} already.")
                return redirect("/docker/helpers/")
            h, token = helpers.add(name)
            code = secrets.token_urlsafe(16)
            cache.set(f"docker:helper:dl:{code}", {"id": str(h.pk), "token": token}, 1800)
            audit(request, "docker_helper_add", h)
            return redirect(f"/docker/helpers/?new={h.pk}&dl={code}")
        h = get_object_or_404(BuildHelper, pk=request.POST.get("id"))
        if a == "key":
            token = helpers.new_token(h)
            code = secrets.token_urlsafe(16)
            cache.set(f"docker:helper:dl:{code}", {"id": str(h.pk), "token": token}, 1800)
            messages.success(request, f"{h.name} has a new key: download its helper again (the old one stops working).")
            return redirect(f"/docker/helpers/?new={h.pk}&dl={code}")
        if a == "toggle":
            BuildHelper.objects.filter(pk=h.pk).update(enabled=not h.enabled)
        elif a == "delete":
            h.delete()
            messages.success(request, "Removed.")
        return redirect("/docker/helpers/")
    rows = [{"h": h, "online": helpers.online(h), "running": h.jobs.filter(status="running").select_related("pjob__pipeline__repo").first()}
            for h in BuildHelper.objects.all()]
    ctx = _ctx(request, "helpers", rows=rows, queued=HelperJob.objects.filter(status="queued").select_related("pjob__pipeline__repo"),
               recent=HelperJob.objects.exclude(status="queued").select_related("pjob__pipeline__repo", "helper").order_by("-created")[:10],
               new=request.GET.get("new", ""), dl=request.GET.get("dl", ""), recipe=(catalog.current().get("windows_pc") or {}).get("recipe", ""))
    return render(request, "docker/helpers.html", ctx)


def helper_script(request, code):
    """The helper for one PC with its key in it — downloadable once, for 30 minutes after it was made."""
    if not _can(request, ADMINS):
        return HttpResponseForbidden("Only an admin downloads build PC helpers.")
    got = cache.get(f"docker:helper:dl:{code}")
    if not got:
        return HttpResponse("This download expired. Press “New key” on the PC to make another.", status=410, content_type="text/plain")
    h = get_object_or_404(BuildHelper, pk=got["id"])
    box = request.build_absolute_uri("/").rstrip("/")
    text = helpers.script(box, got["token"], h.name)
    resp = HttpResponse(text.replace("\n", "\r\n").encode("utf-8-sig"), content_type="text/plain; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="ehs-build-helper.ps1"'
    return resp


# ─────────────────────────────── containers & images ───────────────────────────────

def containers(request):
    if request.method == "POST":
        if not _can(request, ADMINS):
            return HttpResponseForbidden("Only an admin manages containers.")
        a, target = request.POST.get("a", ""), request.POST.get("name", "")
        try:
            if a in ("start", "stop", "restart", "remove"):
                engine.call("docker_container", name=target, action=a, timeout=130)
                messages.success(request, f"{target}: {a}.")
            elif a == "rmi":
                engine.call("docker_image_rm", ref=target, timeout=130)
                messages.success(request, "Image removed.")
            elif a in ("prune", "prune_images"):
                r = engine.call("docker_prune", what="images" if a == "prune_images" else "safe", timeout=1000)
                messages.success(request, "Freed: " + ", ".join(r.get("reclaimed", [])))
            elif a == "cache":
                engine.call("docker_volume_rm", name=target, timeout=130)
                messages.success(request, "The build cache was emptied.")
        except DockerError as e:
            messages.error(request, str(e))
        cache.delete_many(["docker:mon:ps", "docker:mon:stats"])
        audit(request, f"docker_{a}", None, target=target)
        return redirect("/docker/containers/")
    ctx = _ctx(request, "containers")
    if ctx["ready"]:
        try:
            im = engine.call("docker_images", timeout=90)
        except DockerError:
            im = {"images": [], "usage": [], "volumes": []}
        ctx.update(containers=monitor.containers(), images=im.get("images", []), usage=im.get("usage", []),
                   caches=[v for v in im.get("volumes", []) if v.startswith("ehs-cache-")],
                   packs={p.image: p for p in ToolPack.objects.all()})
    return render(request, "docker/containers.html", ctx)


def container_logs(request):
    from agent.docker import CTR
    name = request.GET.get("name", "")
    if not CTR.match(name):
        raise Http404
    try:
        r = engine.call("docker_logs", name=name, tail=400, timeout=40)
    except DockerError as e:
        r = {"text": str(e), "ok": False}
    return JsonResponse(r)


# ─────────────────────────────── the engine ───────────────────────────────

def engine_page(request):
    s = DockerSettings.get()
    if request.method == "POST":
        if not _can(request, ADMINS):
            return HttpResponseForbidden("Only an admin changes the engine.")
        a = request.POST.get("a", "")
        from . import tasks
        if a == "install":
            engine.say("running", "Starting the install…")
            tasks.install_engine.delay(request.POST.get("source", "docker"))
            messages.success(request, "Installing Docker: this takes a few minutes. The page follows it.")
        elif a in ("start", "stop", "restart", "update"):
            engine.say("running", {"update": "Updating Docker…", "restart": "Restarting Docker…", "start": "Starting Docker…",
                                   "stop": "Stopping Docker…"}[a])
            tasks.engine_action.delay(a)
        elif a == "settings":
            s.mirror = request.POST.get("mirror", "").strip()
            s.data_root = request.POST.get("data_root", "").strip()
            s.build_memory_mb = max(512, min(int(request.POST.get("build_memory_mb") or 4096), 262144))
            s.build_cpu_percent = max(50, min(int(request.POST.get("build_cpu_percent") or 200), 6400))
            s.auto_clean = request.POST.get("auto_clean") == "1"
            s.auto_update_tools = request.POST.get("auto_update_tools") == "1"
            s.save()
            if s.installed:
                try:
                    engine.save_settings(restart=request.POST.get("restart") == "1")
                except DockerError as e:
                    messages.error(request, str(e))
                    return redirect("/docker/engine/")
            messages.success(request, "Saved.")
        audit(request, f"docker_engine_{a}", None)
        return redirect("/docker/engine/")
    ctx = _ctx(request, "engine", st=engine.status(fresh=True), req=_requirements(), pool=s.pool or engine.free_pool())
    return render(request, "docker/engine.html", ctx)


def progress(request):
    return JsonResponse({**engine.progress(), "status": engine.status()})
