"""A project's terminal (Code & pipelines › a project › Terminal), like the one in an IDE, on the box: any language, the
project's code, git that needs no password, databases beside it, and the pages you develop opened in your browser.

Each person has a workspace per project: containers the root agent checks and /usr/local/sbin/ehs-projshell starts. The
tabs are ordinary web-terminal sessions (apps/core/webterm.py) with the title proj:<key>:…"""
import base64
import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone

from agent.client import AgentError, call

from ..models import AccessToken, Workspace

HELPER = "/usr/local/sbin/ehs-projshell"
KEEP = 12 * 3600                    # a tab and what runs in it stay this long while nobody looks
TABS = 8
DOORS = range(8200, 8216)
SERVICES = {"postgres": ("PostgreSQL 16", "localhost:5432 · user, password and database: dev"),
            "redis": ("Redis 7", "localhost:6379"), "mariadb": ("MariaDB 11", "127.0.0.1:3306 · user, password and database: dev"),
            "mongo": ("MongoDB 7", "localhost:27017")}
# languages besides the build tools of the box (packaging/docker/catalog.json)
MORE = [("linux", "Linux tools", "bi-terminal", "buildpack-deps:bookworm"), ("php", "PHP + Composer", "bi-filetype-php", "composer:2"),
        ("ruby", "Ruby", "bi-gem", "ruby:3.3"), ("c", "C / C++", "bi-cpu", "gcc:14"), ("bun", "Bun", "bi-egg-fried", "oven/bun:1"),
        ("deno", "Deno", "bi-lightning", "denoland/deno:debian"), ("elixir", "Elixir", "bi-droplet", "elixir:1.17"),
        ("perl", "Perl", "bi-code", "perl:5"), ("r", "R", "bi-graph-up", "r-base:4.4.2"), ("julia", "Julia", "bi-calculator", "julia:1"),
        ("swift", "Swift", "bi-wind", "swift:6.0"), ("haskell", "Haskell", "bi-braces", "haskell:9")]
# Alpine and "slim" images lack much of what people type; these catalog tools make no sense as a shell to work in
NOT_HERE = {"innosetup"}
FIRST = ("python", "node", "php", "java", "go", "dotnet", "flutter", "ruby", "rust", "c", "linux")


class TerminalError(Exception):
    pass


def tools():
    """[{"key", "name", "icon", "image", "cache", "ready"}], the best known first."""
    from apps.docker.models import ToolPack
    from apps.docker.services import catalog
    packs = {p.key: p for p in ToolPack.objects.all()}
    out = []
    for t in catalog.current().get("tools", []):
        if t["key"] in NOT_HERE:
            continue
        p = packs.get(t["key"])
        out.append({"key": t["key"], "name": t["name"], "icon": t.get("icon") or "bi-box", "cache": t["key"],
                    "image": p.image if p else f"{t['image']}:{t['tag']}", "ready": bool(p and p.status == "ready")})
    known = {t["key"] for t in out}
    out += [{"key": k, "name": n, "icon": i, "image": im, "cache": "node" if k == "bun" else k if k == "php" else "", "ready": False}
            for k, n, i, im in MORE if k not in known]
    return sorted(out, key=lambda t: (FIRST.index(t["key"]) if t["key"] in FIRST else 99, t["name"]))


def tool(key):
    t = next((t for t in tools() if t["key"] == key), None)
    if t is None:
        raise TerminalError("There is no such language here.")
    return t


def ready():
    """'' when terminals can open, else what is missing."""
    from apps.core.modules import is_enabled
    from apps.docker.models import DockerSettings
    if not is_enabled("docker"):
        return "module"
    return "" if DockerSettings.get().installed else "engine"


def workspace(repo, user, make=False):
    ws = Workspace.objects.filter(repo=repo, user=user).first()
    if ws is None and make:
        try:
            with transaction.atomic():
                ws = Workspace.objects.create(repo=repo, user=user, key="".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(12)))
        except IntegrityError:                             # two tabs at once
            ws = Workspace.objects.get(repo=repo, user=user)
    return ws


def _title(ws):
    return f"proj:{ws.key}:"


def tabs(ws, user):
    from apps.core import webterm
    return [{"sid": s["sid"], "tool": s["title"].split(":")[2], "label": s["title"].split(":", 3)[3]}
            for s in webterm.sessions(user) if s["alive"] and s["title"].startswith(_title(ws))]


def _run(user, plan, kind, title, cols, rows):
    from apps.core import webterm
    if len([s for s in webterm.sessions(user) if s["alive"] and s["title"].startswith("proj:")]) >= TABS:
        raise TerminalError(f"You have {TABS} project terminals open: close one first.")
    try:
        t = call("ws_ticket", kind=kind, user=user.get_username(), plan=plan, timeout=30)
    except AgentError as e:
        raise TerminalError(str(e)) from None
    # (a small shell in between: the terminal's keeper may not signal a process of root)
    cmd = ["/bin/sh", "-c", "echo 'This box only pretends (dry run): no container was started.'"] if t.get("dry") else \
        ["/bin/sh", "-c", 'sudo -n "$0" "$1"; exit $?', HELPER, t["ticket"]]
    return webterm.start(user, cols, rows, cmd=cmd, title=title, keep=KEEP, group="proj:", limit=TABS)


def open_tab(repo, user, key="", cols=100, rows=30):
    """A new tab in this language (the project's own when none is named) → (session, language)."""
    from apps.docker.models import DockerSettings
    if repo.is_config:
        raise TerminalError("The box's configuration has no terminal.")
    ws = workspace(repo, user, make=True)
    if not key:
        from . import projscan
        key = projscan.scan(repo)["tool"] or ws.tool or "linux"      # what the project is now, not what it was at first
    t = tool(key)
    # a new key for git each time; the container never sees it (packaging/ehs-wsrelay), and it ends with the workspace
    tok, h = AccessToken.make()
    if ws.token_id:
        AccessToken.objects.filter(pk=ws.token_id).update(token_hash=h)
    else:
        ws.token = AccessToken.objects.create(repo=repo, name=f"terminal {user.get_username()}"[:60], write=True, token_hash=h)
    s = DockerSettings.get()
    sid = _run(user, {"id": ws.key, "repo": repo.name, "branch": repo.default_branch, "tool": t, "services": ws.services,
                      "token": base64.b64encode(f"terminal:{tok}".encode()).decode(), "email": user.email,
                      "memory_mb": s.build_memory_mb, "cpus": s.build_cpu_percent / 100}, "project", f"{_title(ws)}{key}:{t['name']}", cols, rows)
    if not ws.tool:
        ws.tool = key
    ws.running, ws.last_used = True, timezone.now()
    ws.save()
    return sid, t


def live_parts(repo):
    """The running web apps of this project, for a shell inside them: [{"app", "title", "part"}]."""
    out = []
    for a in repo.web_apps.filter(status="running"):
        out += [{"app": a.name, "title": str(a), "part": p} for p in sorted(a.spec.get("services") or {}, key=lambda p: p != a.main)]
    return out


def open_live(repo, user, app, part, cols=100, rows=30):
    if not any(p["app"] == app and p["part"] == part for p in live_parts(repo)):
        raise TerminalError("This app is not running, or not of this project.")
    ws = workspace(repo, user, make=True)
    return _run(user, {"app": app, "part": part}, "live", f"{_title(ws)}live:{app} · {part}", cols, rows)


def state(ws, user):
    r = {"on": False, "tools": [], "services": [], "ports": []}
    if ws is not None:
        try:
            r = call("ws_state", id=ws.key, timeout=25)
        except AgentError as e:
            r["note"] = str(e)[:200]
    doors = {int(v): int(k) for k, v in (ws.doors if ws else {}).items() if str(v).isdigit()}
    return {**r, "wanted": ws.services if ws else [], "ports": [{"port": p, "door": doors.get(p)} for p in r["ports"]]}


def open_door(ws, port):
    """One of the box's ports 8200–8215 for a page being developed, for this person only → (the port, does the
    firewall let it in yet)."""
    port = int(port)
    if not 1 <= port <= 65535 or port == 7979:
        raise TerminalError("There is no such port.")
    return _door(ws, port)


def open_app(ws, app):
    """The same for a web app that is live (apps/ide/live.py says who may)."""
    return _door(ws, f"app:{app.pk}")


def _door(ws, to):
    try:
        r = call("ws_doors", timeout=60)
    except AgentError as e:
        raise TerminalError(f"The page could not be opened: {e}") from None
    ports = r["ports"]
    have = next((int(k) for k, v in ws.doors.items() if v == to), None)
    if have:
        return have, r["open"]
    with transaction.atomic():
        rows = list(Workspace.objects.select_for_update().exclude(doors={}))
        taken = {int(k) for w in rows for k in w.doors}
        free = next((p for p in ports if p not in taken), None)
        if free is None:                                   # the one nobody has used for longest gives way
            old = next((w for w in sorted(rows, key=lambda w: w.last_used) if not w.running and w.pk != ws.pk), None)
            if old is None:
                raise TerminalError(f"All {len(DOORS)} ports for pages are in use: close one first.")
            free = int(next(iter(old.doors)))
            old.doors.pop(str(free))
            old.save(update_fields=["doors"])
        ws.refresh_from_db()
        ws.doors = {**ws.doors, str(free): to}
        ws.save(update_fields=["doors"])
    return free, r["open"]


def close_door(ws, port):
    ws.doors = {k: v for k, v in ws.doors.items() if str(v) != str(port)}
    ws.save(update_fields=["doors"])


def door(user, number):
    """nginx asks: who comes to this port, and where does it lead? → (workspace key, port or "app:<id>") or None."""
    ws = Workspace.objects.filter(user=user, doors__has_key=str(number)).first() if str(number).isdigit() and int(number) in DOORS else None
    return (ws.key, ws.doors[str(number)]) if ws else None


def service(ws, name, on):
    if name not in SERVICES:
        raise TerminalError("There is no such database here.")
    ws.services = sorted((set(ws.services) | {name}) if on else (set(ws.services) - {name}))
    ws.save(update_fields=["services"])
    if not on:
        try:
            call("ws_service_stop", id=ws.key, service=name, timeout=70)
        except AgentError as e:
            raise TerminalError(str(e)) from None


def stop(ws, remove=False):
    from apps.core import webterm
    for t in tabs(ws, ws.user):
        try:
            webterm.stop(webterm.own(t["sid"], ws.user))
        except LookupError:
            pass
    try:
        call("ws_stop", id=ws.key, remove=bool(remove), timeout=300)
    except AgentError as e:
        raise TerminalError(str(e)) from None
    if ws.token_id:                                        # no terminal, no key to the box's Git
        AccessToken.objects.filter(pk=ws.token_id).delete()
        ws.token = None
    if remove:
        ws.delete()
    else:
        ws.running, ws.doors = False, {}
        ws.save()


def rest():
    """Every few minutes: a workspace with no tab open for half an hour rests (its files stay)."""
    ago = timezone.now() - timezone.timedelta(minutes=30)
    for ws in Workspace.objects.filter(running=True).select_related("user", "repo", "token"):
        if tabs(ws, ws.user):
            Workspace.objects.filter(pk=ws.pk).update(last_used=timezone.now())
        elif ws.last_used < ago:
            try:
                stop(ws)
            except TerminalError:
                continue


def leaving(repo):
    """The project is being deleted: its workspaces go first (their containers and volumes)."""
    for ws in Workspace.objects.filter(repo=repo).select_related("user"):
        try:
            stop(ws, remove=True)
        except TerminalError:
            continue


