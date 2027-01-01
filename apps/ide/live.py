"""The page beside the code shows what is live: the web apps this project was deployed as (Docker apps & build tools),
through one of the box's ports for pages (8200–8215, apps/forge/services/terminal.py), which only their own person can open."""
from django.db.models import Q

from apps.core.modules import is_enabled
from apps.forge.services import git as G
from apps.forge.services import terminal

ADMIN = ("superadmin", "admin")


def _addr(url):
    return (url or "").strip().lower().rstrip("/").removesuffix(".git")


def of(repo):
    """The web apps that run this project: built from it, from a copy of the same address elsewhere, or named like it."""
    from apps.docker.models import WebApp
    from apps.forge.models import Repo
    if not is_enabled("docker"):
        return []
    same = [repo.pk]
    if _addr(repo.mirror_url):
        same += [pk for pk, u in Repo.objects.exclude(pk=repo.pk).exclude(mirror_url="").values_list("pk", "mirror_url") if _addr(u) == _addr(repo.mirror_url)]
    rows = list(WebApp.objects.filter(Q(repo_id__in=same) | Q(repo=None, name=repo.name)).select_related("repo"))
    return sorted(rows, key=lambda a: (a.repo_id != repo.pk, a.status not in ("running", "deploying", "sleeping", "starting"), a.name != repo.name, a.name))


def others(user, but=()):
    """The other web apps of the box, for an administrator: the project may run under another name."""
    from apps.core.models import role_of
    from apps.docker.models import WebApp
    if role_of(user) not in ADMIN or not is_enabled("docker"):
        return []
    return list(WebApp.objects.exclude(pk__in=[a.pk for a in but]).exclude(status="new"))


def pick(user, repo, name):
    mine = of(repo)
    return next((a for a in mine + others(user, mine) if a.name == name), None)


def way(pk):
    """nginx asks at every request (the door is this person's own already): → (the app's address inside the box, its name) or None"""
    from apps.docker.models import WebApp
    from apps.docker.services import webapps
    app = WebApp.objects.filter(pk=pk).select_related("repo").first() if is_enabled("docker") else None
    if app is None or not app.host_port:
        return None
    return f"http://127.0.0.1:{int(app.host_port)}", app.host(webapps.domain())


def public(app):
    """Its address for everybody, while it is open: from outside, the page beside the code is this one."""
    from apps.docker.models import DockerSettings
    return app.share_url.rstrip("/") if app.shared == "site" and app.share_url.startswith("https://") and not DockerSettings.get().access_stopped else ""


def say(app):
    """How it is, for the line above the page."""
    from apps.docker.services import webapps
    lives = list(app.deploys.filter(status="live")[:2])
    if app.status == "deploying":                          # the newest is still on its way; the one before it answers
        lives = lives[1:]
    d = lives[0] if lives else None
    try:
        b = webapps.build_info(app)
    except Exception:  # noqa: BLE001 — the page is worth more than how its build goes
        b = None
    st = app.status
    state = ("building" if b and b["state"] in ("waiting", "building") or st == "deploying" else st)
    from apps.docker.services import fast
    runs = st == "running" or (st == "deploying" and d is not None)
    behind, tip = 0, ""
    if app.repo_id and d and d.sha:
        try:
            tip = G.resolve(app.repo, app.branch) or ""
            if tip and not tip.startswith(d.sha):
                behind = int(G.git(app.repo, "rev-list", "--count", f"{d.sha}..{tip}").strip() or 0)
        except (G.GitError, ValueError):
            behind = 0
    return {"name": app.name, "title": str(app), "state": state, "runs": runs, "down": st == "running" and app.health == "down", "sha": d.sha[:8] if d else "",
            "message": d.message if d else "", "at": d.created.isoformat() if d else "", "version": str(d.pk) if d else "", "kind": fast.kinds(app) if d else "", "way": fast.way(app), "branch": app.branch if app.repo_id else "", "behind": behind,
            "auto": app.auto_deploy, "build": {k: b[k] for k in ("state", "minutes", "note", "url")} if b else None, "error": app.last_error, "public": public(app), "url": f"/docker/apps/{app.name}/"}


def tick(repo):
    """Asked every second or so: has anything moved? Nothing slow in here."""
    from apps.docker.services import fast
    out = []
    for a in of(repo):
        d = a.deploys.filter(status="live").values_list("pk", flat=True)[:2]
        pks = list(d)[1 if a.status == "deploying" else 0:]
        out.append({"name": a.name, "version": str(pks[0]) if pks else "", "status": a.status, "way": fast.way(a)})
    return {"apps": out}


def rows(user, repo):
    from apps.docker.services.access import touch
    mine = of(repo)
    for a in mine:
        if a.status == "running":
            touch(a.name)                                  # someone looks at it: it does not fall asleep
    return {"apps": [say(a) for a in mine], "others": [{"name": a.name, "title": str(a), "public": public(a), "url": f"/docker/apps/{a.name}/"} for a in others(user, mine)]}


def act(user, repo, do, name):
    from apps.core.models import role_of
    app = pick(user, repo, name)
    if app is None:
        raise terminal.TerminalError("There is no such web app for this project.")
    if do == "open":
        ws = terminal.workspace(repo, user, make=True)
        number, open_ = terminal.open_app(ws, app)
        return {"door": number, "apply": not open_, "app": say(app)}
    if do == "wake":
        if app.status != "sleeping":
            return {"ok": True}
        from apps.docker.tasks import app_wake
        app_wake.delay(str(app.pk))
        return {"ok": True}
    if do == "share":                                      # from outside it can only show here when it has a public address
        if role_of(user) not in ADMIN:
            raise terminal.TerminalError("An administrator decides what is public.")
        from apps.docker.services import share
        from apps.docker.services.engine import DockerError
        try:
            app = share.set_share(app, "site", 24)
        except DockerError as e:
            raise terminal.TerminalError(str(e)[:300]) from None
        if not public(app):
            raise terminal.TerminalError(app.share_note or "TapTap gave no https address for it. The app's page says more, under Public through TapTap.")
        return {"app": say(app)}
    if do == "deploy":
        if app.repo_id is None:
            raise terminal.TerminalError("This app is not built from a project of the box.")
        if role_of(user) not in ADMIN and not app.auto_deploy:
            raise terminal.TerminalError("An administrator puts new versions of this app live.")
        from apps.docker.services import pipeline
        try:
            p = pipeline.deploy_pipeline(app, who=user.get_username(), trigger="editor")
        except Exception as e:  # noqa: BLE001 — said to the person
            raise terminal.TerminalError(str(e)[:300]) from None
        return {"number": p.number}
    raise terminal.TerminalError("Unknown.")
