"""Web apps: a template, an image or a repository becomes a compose project on the box (agent/docker.py writes it),
reachable as <name>.apps.<domain> from the staff networks and, if asked, on one port of the internet side.

Deploys keep every image: a deploy that does not answer within a minute is rolled back to the version before it."""
import ipaddress
import logging
import re
import time

import requests
from django.db import transaction
from django.utils import timezone

from ..models import AppDeploy, WebApp
from . import catalog, djangokit
from .engine import DockerError, _needs_apply, call

log = logging.getLogger("ehs.docker")
LOCAL = range(20000, 30000)
PUBLIC = range(8100, 8200)
RESERVED = {"www", "box", "admin", "api", "login", "portal", "git", "mail", "apps", "file-vouchers"}


def domain():
    from apps.network.models import NetworkSettings
    return (NetworkSettings.get().local_domain or "lan").strip(".").lower()


def url(app):
    return f"http://{app.host(domain())}"


def public_url(app):
    if not (app.internet and app.public_port):
        return ""
    return f"http://{wan_address() or 'YOUR-PUBLIC-ADDRESS'}:{app.public_port}"


def wan_address():
    """The address of the first internet line: its static address, or what its interface has now (a private one
    when the box sits behind another router — forward the app's port there too)."""
    try:
        import socket

        import psutil

        from apps.network.models import WanLink
        w = WanLink.objects.filter(enabled=True).order_by("priority").first()
        if w is None:
            return ""
        if w.address:
            return w.address.split("/")[0]
        dev = "ppp0" if w.proto == "pppoe" else w.iface
        for a in psutil.net_if_addrs().get(dev, []):
            if a.family == socket.AF_INET:
                return a.address
    except Exception:                                    # noqa: BLE001
        pass
    return ""


def staff_networks():
    """Who may open the apps: the box's LAN and management networks, the phone app's tunnel, the extra
    management addresses of the firewall settings. Never the hotspot or guest networks."""
    out = []
    try:
        from apps.network.models import Network
        out += [str(ipaddress.IPv4Interface(n.cidr).network) for n in Network.objects.filter(zone__in=("lan", "mgmt"))]
    except Exception:                                    # noqa: BLE001
        pass
    try:
        from apps.core.modules import is_enabled
        if is_enabled("link"):
            from apps.link.models import LinkSettings
            out.append(str(ipaddress.ip_network(LinkSettings.get().subnet, strict=False)))
    except Exception:                                    # noqa: BLE001
        pass
    try:
        from apps.firewall.models import FirewallSettings
        for line in (FirewallSettings.get().mgmt_allow_from or "").splitlines():
            try:
                out.append(str(ipaddress.ip_network(line.strip(), strict=False)))
            except ValueError:
                continue
    except Exception:                                    # noqa: BLE001
        pass
    return sorted({n for n in out if ":" not in n} | {"127.0.0.0/8"})


def _names_ready():
    """Does the box's DNS know <app>.apps.<domain> yet? Only after an Apply made since Docker was installed."""
    try:
        from apps.core.models import ApplianceSettings, ApplyRecord

        from ..models import DockerSettings
        if not ApplianceSettings.get().config_dirty:
            return True
        last = ApplyRecord.objects.filter(status__in=("applied", "confirmed")).first()
        return bool(last and last.created >= DockerSettings.get().updated)
    except Exception:                                    # noqa: BLE001
        return True


def reach_for(app, viewer_ip, host=""):
    """From the computer looking at the page (viewer_ip, and the address it used for the box): which of the app's
    addresses opens, which does not, and why — and the one "Open" should use.

    {"viewer", "best", "office": {"url", "ok", "why"}, "internet": {"url", "ok", "why"} | None, "tips": [...]}"""
    office = url(app)
    try:
        ip = ipaddress.ip_address((viewer_ip or "").split("%")[0])
    except ValueError:
        ip = None
    staff = [ipaddress.ip_network(n) for n in staff_networks()]
    in_staff = bool(ip and ip.version == 4 and any(ip in n for n in staff))
    net = None
    try:
        from apps.network.models import Network
        for n in Network.objects.all():
            iface = ipaddress.IPv4Interface(n.cidr)
            if ip and ip.version == 4 and ip in iface.network:
                net = (n, str(iface.ip))
                break
    except Exception:                                    # noqa: BLE001
        net = None
    tips, o_ok, o_why = [], True, ""
    hostname = (host or "").rsplit(":", 1)[0].strip("[]")
    if ip is not None and ip.is_loopback:
        o_ok, o_why = True, ""
    elif not in_staff:
        o_ok = False
        o_why = (f"This computer ({ip}) is not on the office networks the address is for "
                 f"({', '.join(str(n) for n in staff if not n.is_loopback) or 'none yet'}).")
    else:
        if not _names_ready():
            o_ok, o_why = False, "The box's name service learns the apps' names at the next Apply: press Apply once."
            tips.append({"kind": "apply", "text": "Press Apply (top of the page) once: then the office address opens."})
        if net and not net[0].dhcp_enabled:
            tips.append({"kind": "hosts", "text": f"This computer's network ({net[0].name}) does not get its addresses "
                                                  "from the box, so it may not ask the box for names. Add this line to "
                                                  "the computer's hosts file — or set its DNS to the box:",
                         "line": f"{net[1]}  {app.host(domain())}"})
    inet = None
    if app.internet and app.public_port:
        direct = hostname if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", hostname or "") else ""
        wan = wan_address()
        addr = direct if (direct and not in_staff) else (wan or direct or "YOUR-PUBLIC-ADDRESS")
        allow = [ipaddress.ip_network(x, strict=False) for x in app.public_from_list()]
        if in_staff:
            i_ok, i_why = False, "From the office, use the office address (the internet port is for the internet side)."
        elif ip and allow and not any(ip in n for n in allow):
            i_ok, i_why = False, f"Its internet port lets in only {', '.join(app.public_from_list())}."
        else:
            i_ok, i_why = True, ""
        inet = {"url": f"http://{addr}:{app.public_port}", "ok": i_ok, "why": i_why}
    elif not in_staff and ip is not None and not ip.is_loopback:
        tips.append({"kind": "internet", "text": "To open it from this side of the box, switch on “Answer on the "
                                                 "internet too” below (you can let in only this computer)."})
    best = office if o_ok or not (inet and inet["ok"]) else inet["url"]
    return {"viewer": str(ip or viewer_ip or ""), "best": best, "in_office": in_staff,
            "office": {"url": office, "ok": o_ok, "why": o_why}, "internet": inet, "tips": tips}


def free_port(rng, taken):
    for p in rng:
        if p not in taken:
            return p
    raise DockerError("no free port left for another app")


def check_name(name):
    name = (name or "").strip().lower()
    if not WebApp._meta.get_field("name").validators[0].regex.match(name):
        raise DockerError("The name: 2–31 small letters, digits or dashes, starting with a letter.")
    if name in RESERVED:
        raise DockerError(f"“{name}” is kept for the box. Choose another name.")
    if WebApp.objects.filter(name=name).exists():
        raise DockerError(f"There is an app called “{name}” already.")
    return name


def create(name, title="", template="", image="", port=80, env=None, volume_path="", repo=None, branch="main",
           dockerfile="Dockerfile", by="", start=True):
    """One web app, from a catalog template, any image, or a Forge repository (its Dockerfile)."""
    name = check_name(name)
    with transaction.atomic():
        from apps.team.copies import taken as used
        taken = used()                                   # also by copies of apps that live on another box
        host_port = free_port(LOCAL, taken)
        ctx = {"url": f"http://{name}.apps.{domain()}", "host": f"{name}.apps.{domain()}", "tz": timezone.get_current_timezone_name()}
        made = {}
        if template:
            t = catalog.template(template)
            if not t:
                raise DockerError("That template is not in the catalog.")
            services = {}
            for part, s in t["services"].items():
                services[part] = {**{k: v for k, v in s.items() if k != "env"},
                                  "env": {k: catalog.fill(v, ctx, made) for k, v in (s.get("env") or {}).items()}}
            app = WebApp(name=name, title=title or t["name"], template=template, icon=t.get("icon", "bi-box-seam"),
                         main=t.get("main", "web"), port=int(t.get("port") or 80), upload_mb=int(t.get("upload_mb") or 64),
                         memory_mb=int(t.get("memory_mb") or 0), spec={"services": services})
        elif repo is not None:
            app = WebApp(name=name, title=title or repo.name, template="repo", icon="bi-git", main="web", port=int(port or 80),
                         repo=repo, branch=branch or repo.default_branch, dockerfile=dockerfile or "Dockerfile",
                         spec={"services": {"web": {"image": f"ehs-app-{name}:none", "port": int(port or 80),
                                                    "env": dict(env or {})}}})
        else:
            from agent.docker import IMAGE
            if not IMAGE.match(image or ""):
                raise DockerError("The image: a name like nginx:1.27-alpine or ghcr.io/owner/app:tag.")
            vols = [{"name": "data", "path": volume_path}] if volume_path else []
            app = WebApp(name=name, title=title or image, template="image", icon="bi-box-seam", main="web", port=int(port or 80),
                         spec={"services": {"web": {"image": image, "port": int(port or 80), "env": dict(env or {}),
                                                    "volumes": vols}}})
        app.host_port, app.created_by = host_port, by
        app.full_clean()
        app.save()
    if start and app.template != "repo":
        from ..tasks import app_start
        transaction.on_commit(lambda: app_start.delay(str(app.pk), True))
    return app


def from_github(name, address, secret="", branch="", title="", link=True, push_auto=False, by="", deploy_now=True,
                compose=True):
    """A web app from a project on GitHub (or any Git host), in one go: the project becomes a repository of the box
    (Code & pipelines) — linked, so its changes come in every 15 minutes and deploy by themselves —, the box sees what it
    is (Node, Python, PHP, Go, a static site, its own Dockerfile…), and the first version builds. The project there is
    never changed: a Dockerfile it lacks lives on the box only. → (app, what the box saw)"""
    from apps.forge.services import git as G
    from apps.forge.services import linked

    from . import pipeline
    name = check_name(name)
    if WebApp.objects.filter(name=name).exists():
        raise DockerError(f"There is a web app called {name} already: choose another name.")
    try:
        repo = linked.adopt(address, secret, name=name, link=link, push_auto=push_auto)
    except G.GitError as e:
        raise DockerError(str(e)) from None
    try:
        _url, asked = G.remote_url(address)
        br = (branch or "").strip() or G.pick_branch(asked, G.refs(repo)["heads"], repo.default_branch)
        sha = G.resolve(repo, br)
        if not sha:
            raise DockerError(f"The project has no branch “{br}”." if br else "The project is empty: push something to it first.")
        try:
            seen = pipeline.detect(repo, sha)
        except DockerError as e:
            seen = {"stack": "", "port": 80, "dockerfile": "", "own": "", "note": str(e)}
        app = create(name, title=title or repo.name, repo=repo, branch=br, port=seen["port"],
                     dockerfile=seen["own"] or "Dockerfile", by=by)
    except Exception:
        G.delete(repo)
        repo.delete()
        raise
    WebApp.objects.filter(pk=app.pk).update(box_dockerfile=seen["dockerfile"], stack=seen["stack"][:60],
                                            icon=_stack_icon(seen["stack"]),
                                            last_error="" if seen["stack"] else seen["note"][:400])
    app.refresh_from_db()
    seen["project"] = project_parts(app, sha, seen, compose=compose) if seen["stack"] else {}
    if deploy_now and seen["stack"]:
        pipeline.deploy_pipeline(app, sha=sha, who=by, trigger="github")
    return app, seen


# what the app starts with when the Django kit is switched off; with it, djangokit.fit() starts it through the kit
DJANGO_RELEASE = ("i=0; until python manage.py migrate --noinput; do i=$((i+1)); if [ $i -ge 30 ]; then break; fi; "
                  "sleep 2; done; python manage.py createsuperuser --noinput >/dev/null 2>&1 || true; exec ")


def first_look(app, sha):
    """An app from a repository that the box has not looked at yet (made before it read docker-compose.yml and ran
    Django's migrations): look now, before it deploys. One that never ran gets everything (its database too: no data
    to lose); one that already ran keeps its parts and only gets its migrations. → what project_parts says, or None"""
    if not app.repo_id or "release" in (app.spec or {}):
        return None
    seen = {"stack": app.stack, "dockerfile": app.box_dockerfile, "own": "" if app.box_dockerfile else app.dockerfile}
    ran = app.deploys.filter(status__in=("live", "old")).exists()
    return project_parts(app, sha, seen, compose=not ran, keep_parts=ran)


OWN_SECRET = re.compile(r"(^|_)(DB|DATABASE|POSTGRES|PG|MYSQL|MARIADB|REDIS|APP|WEBHOOK|INGEST|JWT|SESSION|ENCRYPTION|SIGNING)_?\w*(PASS|PASSWORD|SECRET|KEY)$")
OWN_URL = re.compile(r"(^|_)(SITE|BASE|APP|PUBLIC|FRONTEND|SERVER)_?(URL|URI)$")


def fill_env(app, sha):
    """The project reads a .env that is not in Git (as it should be): make it on the box from its sample. Keys only this
    app uses are made here, its own address is filled in, and what comes from somewhere else (Twilio, a mail password)
    stays empty for the owner to fill in. What the box has already is never changed.
    → {"from", "made": [...], "blank": [...], "n"} or {}"""
    import secrets

    from apps.devices.models import encrypt
    from apps.forge.models import Secret
    from apps.forge.services import secretscan as S

    from . import pipeline
    have = set(Secret.objects.filter(repo=app.repo, path="").values_list("name", flat=True))
    services = (app.spec or {}).get("services") or {}
    mine = (services.get(app.main) or {}).get("env") or {}
    parts = {k: v for n, s in services.items() if n != app.main for k, v in (s.get("env") or {}).items()}
    out = {"from": "", "made": [], "blank": [], "n": 0}
    for path, text, sample in pipeline.env_files(app.repo, sha):
        out["from"] = out["from"] or path
        for k, v in S.parse_env(text).items():
            if k in have or k in mine:
                continue
            have.add(k)
            secret = bool(S.NAME.search(k) and not S.NAME_NOT.search(k))
            if k in parts:                                   # its database was made with this: they must agree
                v = parts[k]
            elif sample and (S.SIGNING.search(k) or secret and OWN_SECRET.search(k)) and (not v or S.FAKE.search(v)):
                v = secrets.token_urlsafe(40)
                out["made"].append(k)
            elif sample and secret and S.FAKE.search(v):
                v = ""
            elif OWN_URL.search(k) and re.match(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?/?$", v):
                v = url(app)
            if not v and (secret or re.search(r"(_ID|_SID|_USER|_HOST|_KEY|_FROM(_NUMBER)?)$", k)):
                out["blank"].append(k)
            Secret.objects.create(repo=app.repo, name=k, value_enc=encrypt(v[:4000]), in_env=True, note="password or key" if secret else "")
            out["n"] += 1
    return out if out["from"] else {}


def unmet(app):
    """What the project asks for and the box does not run yet (an app from before the box could): its other parts, its
    settings. → {"parts": [...], "env": ".env.example" | ""} or None"""
    from django.core.cache import cache

    from apps.forge.models import Secret

    from . import pipeline
    d = app.deploys.filter(status="live").first() if app.repo_id else None
    if d is None or not d.sha:
        return None
    key = f"docker:unmet:{app.pk}:{d.sha}:{app.updated.timestamp()}"
    got = cache.get(key)
    if got is None:
        got = {}
        try:
            plan = pipeline.compose_plan(app.repo, d.sha) or {"parts": {}}
            have = (app.spec or {}).get("services") or {}
            parts = sorted(k for k, v in plan["parts"].items() if k not in have and v.get("same"))
            files = pipeline.env_files(app.repo, d.sha)
            asked = ((app.spec or {}).get("compose") or {}).get("env")
            env = files[0][0] if files and not asked and not Secret.objects.filter(repo=app.repo, in_env=True).exists() else ""
            if parts or env:
                got = {"parts": parts, "env": env}
        except Exception:                                    # noqa: BLE001 — a hint, never in the way of the page
            log.exception("unmet %s", app.name)
        cache.set(key, got, 3600)
    return got or None


def project_parts(app, sha, seen, compose=True, keep_parts=False):
    """The app's parts from what the box saw in the project: what its docker-compose.yml runs next to it (a database,
    a cache…, with their settings and data kept across versions), and for Django the database brought up to date
    before every start, with a first administrator. Settings changed on the box stay as they are.
    → {"parts": [...], "notes": [...], "release": "django" | "", "file": "docker-compose.yml" | ""}"""
    import secrets
    import shlex

    from . import pipeline
    filled = fill_env(app, sha) if compose else {}
    plan = pipeline.compose_plan(app.repo, sha) if compose else None
    spec = dict(app.spec or {})
    old = spec.get("services") or {}
    web = dict(old.get(app.main) or {"image": f"ehs-app-{app.name}:none", "port": app.port})
    env = dict(web.get("env") or {})
    services = {k: v for k, v in old.items() if k != app.main} if keep_parts else {}
    services[app.main] = web
    if plan:
        for k, v in plan["web"].get("env", {}).items():
            env.setdefault(k, v)
        have = {v["path"] for v in web.get("volumes") or []}
        web["volumes"] = list(web.get("volumes") or []) + [v for v in plan["web"].get("volumes", []) if v["path"] not in have]
        if plan["web"].get("command"):
            web["command"] = plan["web"]["command"]
        for part, ps in plan["parts"].items():
            mine = old.get(part) or {}
            services[part] = {**ps, "env": {**ps["env"], **(mine.get("env") or {})}}
        web["depends_on"] = sorted(k for k, v in plan["parts"].items() if not v.get("same"))
        for part, ps in plan["parts"].items():
            if ps.get("same"):
                services[part]["depends_on"] = web["depends_on"]
    elif not keep_parts:
        web.pop("depends_on", None)
    release = ""
    top = {f for f in pipeline._files(app.repo, sha) if "/" not in f}
    if "manage.py" in top and (seen.get("stack", "").startswith("Python (Django") or seen.get("own")):
        mine = web.get("command") or []
        if mine[:2] == ["sh", "-c"] and str(mine[-1]).startswith(DJANGO_RELEASE):
            mine = []                                      # ours from before: made again below
        cmd = (plan or {}).get("web", {}).get("command") or mine or pipeline.start_command(app.repo, sha, seen)
        if cmd:
            web["command"] = ["sh", "-c", DJANGO_RELEASE + shlex.join(cmd)]
            env.setdefault("DJANGO_SUPERUSER_USERNAME", "admin")
            env.setdefault("DJANGO_SUPERUSER_EMAIL", "admin@example.com")
            env.setdefault("DJANGO_SUPERUSER_PASSWORD", secrets.token_urlsafe(12))
            release = "django"
    elif web.get("command", [""])[:2] == ["sh", "-c"] and str(web["command"][-1]).startswith(DJANGO_RELEASE):
        web.pop("command")
    web["env"] = env
    spec["services"] = services
    spec["release"] = release
    if plan or not keep_parts:
        spec["compose"] = {"file": plan["file"], "parts": sorted(plan["parts"]), "notes": plan["notes"][:12],
                           "renamed": plan["renamed"], "env": filled,
                           # what only the web part gets there (RUN_MIGRATIONS=1): not for the worker
                           "web_only": sorted(plan["web"].get("env") or {})} if plan else {}
    WebApp.objects.filter(pk=app.pk).update(spec=spec)
    app.spec = spec
    return {"parts": sorted(plan["parts"]) if plan else [], "notes": plan["notes"] if plan else [], "release": release,
            "file": plan["file"] if plan else ""}


def build_info(app):
    """The latest build of a repository app (its "deploy" step) when it says more than "running": waiting, building,
    or failed — with how long, the reason and the end of its log. None when there is nothing to say."""
    if not app.repo_id:
        return None
    from apps.forge.models import PJob
    from apps.forge.services import ci
    job = (PJob.objects.filter(pipeline__repo_id=app.repo_id, spec__deploy=app.name).select_related("pipeline")
           .order_by("-pipeline__created").first())
    if job is None:
        return None
    p = job.pipeline
    live = app.deploys.filter(status__in=("live", "old")).first()
    if job.status == "success" or (live and live.created > p.created):
        return None
    if job.status in ("skipped", "manual", "canceled") and p.status != "pending":
        return None
    since = p.started or p.created
    minutes = int((timezone.now() - since).total_seconds() // 60)
    state = ("waiting" if job.status == "pending" else "building" if job.status == "running" else "failed")
    tail = ""
    if state != "waiting":
        text, _ = ci.read_log(job)
        tail = "\n".join(text.rstrip().splitlines()[-40:])
    return {"state": state, "number": p.number, "pipeline": p.pk, "minutes": minutes, "branch": p.ref,
            "sha": p.sha[:8], "note": (job.note or p.error or "")[:400], "tail": tail, "first": live is None,
            "url": f"/forge/r/{app.repo.name}/#tab=pipelines&p={p.pk}", "stuck": state == "waiting" and minutes >= 3}


def let_in(app, ip):
    """The internet port of the app for one more computer (the one looking at the page): switched on if it was off,
    only that address if it let everyone in before it had a list. Apply opens the firewall."""
    addr = ipaddress.ip_address(ip)
    if addr.version != 4 or addr.is_loopback:
        raise DockerError("This computer's address can't be let in.")
    mine = f"{addr}/32"
    have = app.public_from_list() if app.internet else []
    if app.internet and not have:
        return app.public_port, False                   # everyone may come in already
    allow = "\n".join(dict.fromkeys(have + [mine]))
    set_internet(app, True, app.public_port, allow)
    return app.public_port, True


def _stack_icon(stack):
    s = (stack or "").lower()
    return ("bi-filetype-js" if "node" in s else "bi-filetype-py" if "python" in s else "bi-filetype-php" if "php" in s
            else "bi-filetype-html" if "static" in s else "bi-github")


def spec_for(app, image=None):
    """The spec the agent gets: the stored one, the main part's port on 127.0.0.1:<host_port>, limits."""
    services = {}
    for part, s in (app.spec.get("services") or {}).items():
        s = dict(s)
        if part == app.main:
            s["port"], s["host_port"] = app.port, app.host_port
            if image:
                s["image"] = image
            if app.memory_mb:
                s["memory_mb"] = app.memory_mb
            if app.cpus:
                s["cpus"] = app.cpus
            if app.repo_id:                              # the project's .env, kept sealed on the box; the app's own settings win
                from apps.forge.services.leaks import env_of
                s["env"] = {**env_of(app.repo), **(s.get("env") or {})}
            s = djangokit.fit(app, s)
        else:
            s.pop("port", None)
        services[part] = s
    web = services.get(app.main) or {}
    skip = set(((app.spec.get("compose") or {}).get("web_only")) or [])
    for part, s in services.items():                         # a worker, a scheduler: the same program, another command
        if s.pop("same", False):
            s["image"] = web.get("image", "")
            s["env"] = {**{k: v for k, v in (web.get("env") or {}).items() if k not in skip and not k.startswith("DJANGO_SUPERUSER_")},
                        **(s.get("env") or {})}
            services[part] = djangokit.beside(app, s, web)
    return {"services": services}


def start(app, pull=False):
    """Bring the app up as it is stored (a first start downloads its images)."""
    if app.template == "repo" and (not app.image_tag or app.image_tag.endswith(":none")):
        raise DockerError("Nothing to run yet: push to the repository, or press Deploy now.")
    _lives_here(app)
    djangokit.before_first(app)                          # raises before anything is touched
    WebApp.objects.filter(pk=app.pk).update(status="starting", last_error="")
    try:
        call("docker_app_up", timeout=1900, name=app.name, spec=spec_for(app, app.image_tag or None), pull=pull)
    except DockerError as e:
        WebApp.objects.filter(pk=app.pk).update(status="failed", last_error=str(e)[:400])
        raise
    WebApp.objects.filter(pk=app.pk).update(status="running")
    djangokit.runs(app)
    sync_proxy()
    check_health(WebApp.objects.get(pk=app.pk), wait=45)
    return True


def _lives_here(app):
    from apps.team.copies import guard
    guard(app)


def action(app, what):
    _lives_here(app)
    st = call("docker_app_action", timeout=320, name=app.name, action=what)
    WebApp.objects.filter(pk=app.pk).update(status="stopped" if what == "stop" else "running")
    return st


def nap(app):
    """Nobody opened it for a while: stop its parts (their data stays) and give the memory back until someone does."""
    from apps.team.models import AppCopy
    if AppCopy.objects.filter(pk=app.pk).exists():       # other boxes follow it, or send it their visitors
        return False
    if not WebApp.objects.filter(pk=app.pk, status="running").update(status="sleeping", health=""):
        return False
    try:
        call("docker_app_action", timeout=320, name=app.name, action="stop")
    except DockerError:
        WebApp.objects.filter(pk=app.pk).update(status="running")
        raise
    return True


def wake(app, wait=0):
    """Someone opened a sleeping app. Only the first one starts it; the others wait with it. → does it answer?"""
    if WebApp.objects.filter(pk=app.pk, status="sleeping").update(status="starting"):
        try:
            call("docker_app_action", timeout=320, name=app.name, action="start")
        except DockerError as e:
            WebApp.objects.filter(pk=app.pk).update(status="failed", last_error=f"It could not wake up: {e}"[:400])
            raise
        WebApp.objects.filter(pk=app.pk).update(status="running")
        from .access import touch
        touch(app.name)
    app.refresh_from_db()
    return check_health(app, wait=wait) if wait else True


def remove(app, data=False):
    _lives_here(app)
    if app.share != "off":
        WebApp.objects.filter(pk=app.pk).update(share="off")
        from . import share
        share.changed()
    call("docker_app_down", timeout=320, name=app.name, remove_data=bool(data))
    for d in app.deploys.all():
        if d.image.startswith("ehs-app-"):
            try:
                call("docker_image_rm", ref=d.image, timeout=130)
            except DockerError:
                pass
    internet = app.internet
    app.delete()
    sync_proxy()
    if internet:
        _needs_apply()


def state(app):
    try:
        return call("docker_app_state", name=app.name, timeout=40)
    except DockerError as e:
        return {"parts": [], "running": False, "error": str(e)}


PROXY_REV = 3          # the box's nginx sites for apps changed (2: the port the browser used; 3: sleeping apps wake up)


def sync_proxy():
    """nginx sites for every app: its name for the staff networks, its internet port if it has one."""
    djangokit.sync_hosts()
    staff = staff_networks()
    d = domain()
    apps = [{"name": a.name, "port": a.host_port, "hosts": [a.host(d)], "allow": staff, "upload_mb": a.upload_mb,
             "public_port": a.public_port if a.internet else None, "public_allow": a.public_from_list()}
            for a in WebApp.objects.exclude(status="new")]
    try:
        from apps.team.copies import routes
        way = routes()                                   # apps that more than one box of the team has
    except Exception:                                    # noqa: BLE001 — the other apps get their sites anyway
        log.exception("team routes")
        way = {}
    for a in apps:
        w = way.pop(a["name"], None)
        if w:
            a["ports"] = w["ports"]
            if not w["here"]:
                a["public_port"] = None                  # it answers the internet at its home
    apps += [{"name": n, "port": w["ports"][0], "ports": w["ports"], "hosts": [f"{n}.apps.{d}"], "allow": staff, "upload_mb": w["upload_mb"],
              "public_port": None, "public_allow": []} for n, w in way.items()]
    return call("docker_proxy", timeout=60, apps=apps)


def set_internet(app, on, port=None, allow=""):
    """Its own port on the internet side (8100–8199), or none. The firewall opens it at the next Apply."""
    if on:
        taken = set(WebApp.objects.exclude(pk=app.pk).exclude(public_port=None).values_list("public_port", flat=True))
        port = int(port or app.public_port or free_port(PUBLIC, taken))
        if port not in PUBLIC or port in taken:
            raise DockerError("Choose a free port from 8100 to 8199.")
        app.public_port = port
    app.internet, app.public_from = bool(on), allow if on else app.public_from
    app.save(update_fields=["internet", "public_port", "public_from", "updated"])
    sync_proxy()
    _needs_apply()


LONGEST = 1200               # an app that visibly works at its start gets up to this long


class Progress:
    """Is an app that doesn't answer yet still getting there? Seen from outside: its processor time and its log."""
    def __init__(self, app):
        self.app, self.at, self.cpu, self.last, self.moved, self.restarts, self.why = app, 0.0, None, None, time.time(), None, ""
        self.born = self.asked = time.time()
        self.found = {}

    def look(self):
        """→ "wait" (it works), "idle" (nothing happens), "stop" (it stops again and again: waiting is no use)"""
        if time.time() - self.at < 8:
            return "wait" if time.time() - self.moved < 45 else "idle"
        self.at = time.time()
        try:
            p = call("docker_app_pulse", name=self.app.name, part=self.app.main, timeout=40)
        except DockerError:
            return "idle"
        if not p.get("there"):
            return "idle"
        if self.restarts is None:
            self.restarts = p.get("restarts", 0)
        if p.get("oom"):
            self.why = "it ran out of memory: give it more under Settings, or stop another app"
        if p.get("restarts", 0) - self.restarts >= 4:
            self.why = self.why or f"it stops again and again (exit {p.get('exit')})"
            return "stop"
        if self.cpu is None or p["cpu_ms"] - self.cpu > 400 or p["last"] != self.last:
            self.moved = time.time()
        self.cpu, self.last = p["cpu_ms"], p["last"]
        return "wait" if time.time() - self.moved < 45 else "idle"


    def broken(self):
        """Its program is up, but the box asks the wrong door (port, network): seen twice in a row, so not just a moment of
        its start. → True: stop waiting, `found` says what to do."""
        if time.time() - self.asked < 10 or time.time() - self.born < 12:
            return False
        self.asked = time.time()
        from . import doctor
        before, self.found = self.found, doctor.look(self.app)
        return bool(self.found["fix"]) and before.get("kind") == self.found["kind"]


def no_room(app):
    """A new version is not started on a box that has nothing left: it would take the other apps down with it."""
    import psutil
    free = psutil.virtual_memory().available // 1048576
    disk = psutil.disk_usage("/").free // 1048576
    if free < 150:
        return (f"The box has only {free} MB of memory free, so {app.title} was not started: the other apps would suffer. Stop an app, or let "
                "one sleep when nobody uses it (its Settings).")
    if disk < 500:
        return f"The disk has only {disk} MB free, so {app.title} was not started. System › Clean-up makes room."
    return ""


def limping(app):
    """Parts of the app that keep stopping."""
    out = []
    for part in (app.spec.get("services") or {}):
        try:
            p = call("docker_app_pulse", name=app.name, part=part, timeout=40)
        except DockerError:
            continue
        if p.get("there") and (p.get("restarting") or p.get("restarts", 0) >= 3):
            out.append(part)
    return out


def _ask(app):
    """→ (does it answer, what it says when not)"""
    try:
        with requests.Session() as s:
            s.trust_env = False                          # never through a proxy the box itself may use for the internet
            r = s.get(f"http://127.0.0.1:{app.host_port}/", timeout=5, allow_redirects=False, stream=True,
                      headers={"Host": app.host(domain()), "User-Agent": "EasyHotSpot health check"})
        return r.status_code < 500, f"it answers with an error (HTTP {r.status_code})"
    except requests.RequestException as e:
        return False, "" if not isinstance(e, requests.Timeout) else "it takes the call but never answers"


def check_health(app, wait=0, progress=None):
    """Ask the app for its page through 127.0.0.1 (what nginx asks). Anything but an error from the server counts.
    With `progress`, the wait follows the app: longer while it visibly works at its start, shorter when it only stops again."""
    t0, said = time.time(), ""
    while True:
        t1 = time.time()
        ok, said = _ask(app)
        over = time.time() - t0 >= wait
        if progress is not None and not ok:
            how = progress.look()
            progress.said = said
            if how == "stop" or progress.broken():       # waiting is no use: the doctor knows what is wrong
                over = True
            elif over and not said and how == "wait" and time.time() - t0 < LONGEST:
                over = False
        if ok or over:                                   # (asked often at first: a new version is there in seconds)
            WebApp.objects.filter(pk=app.pk).update(health="ok" if ok else "down", health_at=timezone.now(),
                                                    health_ms=int((time.time() - t1) * 1000))
            return ok
        time.sleep(0.4 if time.time() - t0 < 15 else 3)


HINTS = (
    (r"no such table|relation \S+ does not exist|Table \S+ doesn't exist|has no column named|no such column",
     "its migrations never ran: press “Bring its database up to date” (Django)."),
    (r"could not connect to server|Connection refused|could not translate host name|Name or service not known|"
     r"Can't connect to MySQL", "it can't reach its database: is that part running, and are its address and password right?"),
    (r"DisallowedHost|Invalid HTTP_HOST", "Django answers only the names in ALLOWED_HOSTS: add the app's addresses (or *)."),
    (r"ModuleNotFoundError|No module named|Cannot find module", "a package it needs is missing from the image "
                                                                 "(requirements.txt, package.json)."),
    (r"SECRET_KEY|ImproperlyConfigured", "a setting it needs is missing: add it under Settings."),
    (r"Permission denied|EACCES", "it may not write where it tries to: a folder of the image belongs to another user."),
)
ERROR_LINE = re.compile(r"\b((?:[A-Za-z_][\w.]*)?(?:Error|Exception|Exit|ERROR|FATAL))\b[:\s]+(.{3,240})$")


def why_down(app):
    """What the app's own log says when it doesn't answer: its last error line, and what usually helps. "" if none."""
    try:
        text = call("docker_logs", name=f"ehs-{app.name}-{app.main}", tail=120, timeout=40).get("text", "")
    except DockerError:
        return ""
    lines = [re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s*", "", ln).strip() for ln in (text or "").splitlines()]
    last = next((ln for ln in reversed(lines) if ERROR_LINE.search(ln) and not ln.startswith(("File ", "^", "~"))), "")
    if not last:
        return ""
    hint = next((h for pat, h in HINTS if re.search(pat, "\n".join(lines[-120:]))), "")
    if hint.startswith("its migrations never ran") and (app.spec or {}).get("release") == "django":
        hint = "tables are missing although migrate runs first: are all migrations/ folders committed?"
    return f"its log says: {last[:150]}" + (f" — {hint}" if hint else "")


def log_tail(app, n=40):
    try:
        text = call("docker_logs", name=f"ehs-{app.name}-{app.main}", tail=n, timeout=40).get("text", "")
    except DockerError:
        return []
    return [re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s*", "", ln)[:300] for ln in text.splitlines()][-n:]


def _wait_and_heal(app, image, wait, say):
    """Wait for the new version; when the box is what stands in its way (wrong port, listens for itself only, a broken
    network), put that right and wait again. → (does it answer, the last Progress, what was put right)"""
    from . import doctor
    healed, tried = [], set()
    while True:
        prog = Progress(app)
        if check_health(app, wait=wait, progress=prog):
            return True, prog, healed
        found = prog.found = doctor.look(app)            # a last look, and it may have come up this very moment
        if found["kind"] == "ok" and check_health(app, wait=10):
            return True, prog, healed
        if prog.why or not found["fix"] or found["fix"] in tried:
            return False, prog, healed
        tried.add(found["fix"])
        say(f"the box looked why: {found['say']}")
        done = doctor.heal(app, found, image)
        healed.append(done)
        say(f"put right: {done}")


def _live(app, d, image):
    """This version is the one that runs."""
    AppDeploy.objects.filter(app=app, status="live").exclude(pk=d.pk).update(status="old")
    WebApp.objects.filter(pk=app.pk).update(status="running", image_tag=image, last_error="")
    app.refresh_from_db()
    djangokit.runs(app)
    sync_proxy()
    _prune_images(app)
    from . import fast
    fast.stage(app, "live")


def image_of(app):
    """The image in the app's containers: of the version that is live, else of the last one that was tried. None: its spec's."""
    if app.image_tag and not app.image_tag.endswith(":none"):
        return app.image_tag
    d = app.deploys.first()
    return d.image if d else None


def late(app):
    """A first version that was given up on, but whose containers were left running: does it answer by now? Then it is live
    after all. (Only when nothing ran before it: otherwise the version before took its place.) → True when it is"""
    d = app.deploys.first()
    first = not app.image_tag or app.image_tag.endswith(":none")
    if d is None or d.status != "failed" or not (first or (app.spec or {}).get("left_running") == d.image):
        return False
    if not check_health(app):
        from . import doctor
        if not doctor.heal_running(app) or not check_health(app, wait=60, progress=Progress(app)):
            return False
    AppDeploy.objects.filter(pk=d.pk).update(status="live", note="it needed longer than usual")
    _left(app, "")
    _live(app, d, d.image)
    return True


def _left(app, image):
    app.refresh_from_db()
    spec = {k: v for k, v in (app.spec or {}).items() if k != "left_running"}
    if image:
        spec["left_running"] = image
    WebApp.objects.filter(pk=app.pk).update(spec=spec)
    app.spec = spec


def deploy(app, image, sha="", ref="", message="", pipeline=None, by="", wait=60, say=lambda text: None):
    """Run a new image of the app; if it doesn't answer within `wait` seconds, the version before it runs again."""
    _lives_here(app)
    t0 = time.time()
    prev = app.image_tag
    was = (app.port, app.spec)
    djangokit.before_first(app)                          # raises before anything is touched: the version before runs on
    WebApp.objects.filter(pk=app.pk).update(status="deploying", last_error="")
    _left(app, "")
    d = AppDeploy.objects.create(app=app, image=image, sha=sha[:40], ref=ref[:200], message=message[:200], pipeline=pipeline,
                                 by=by[:150], status="live")
    try:
        call("docker_app_up", timeout=1900, name=app.name, spec=spec_for(app, image), pull=not image.startswith("ehs-app-"))
        t1 = time.time()
        ok, prog, healed = _wait_and_heal(app, image, wait, say)
        if not ok:
            found = prog.found if prog.found.get("kind") not in (None, "ok", "unknown", "quiet") else {}
            said = "; ".join(x for x in (prog.why, found.get("say") or getattr(prog, "said", ""), why_down(app)) if x)
            if not said and prog.found.get("kind") == "quiet":
                said = prog.found["say"]
            err = DockerError(f"the new version did not answer within {time.time() - t1:.0f} s" + (f" — {said}" if said else ""))
            err.waits = not prog.why
            err.log_tail = log_tail(app)                 # before the version before takes its place, and its log with it
            raise err
    except DockerError as e:
        d.status, d.note, d.seconds = "failed", str(e)[:300], time.time() - t0
        d.save()
        if prev and not prev.endswith(":none"):
            WebApp.objects.filter(pk=app.pk).update(port=was[0], spec=was[1])     # what was tried for the new one is not for this one
            app.refresh_from_db()
            try:
                call("docker_app_up", timeout=1900, name=app.name, spec=spec_for(app, prev))
                WebApp.objects.filter(pk=app.pk).update(status="running", last_error=f"Rolled back: {e}"[:400])
            except DockerError as e2:
                WebApp.objects.filter(pk=app.pk).update(status="failed", last_error=f"{e}; the roll back failed too: {e2}"[:400])
        else:
            WebApp.objects.filter(pk=app.pk).update(status="failed", last_error=str(e)[:400])
            if getattr(e, "waits", False):
                _left(app, image)                        # it still runs: when it answers after all, it goes live by itself
        out = DockerError(f"{e} — {'the version before it runs again' if prev else 'nothing ran before it'}")
        out.log_tail, out.waits = getattr(e, "log_tail", []), getattr(e, "waits", False) and not prev
        raise out from None
    d.seconds, d.note = time.time() - t0, "; ".join(healed)[:300]
    d.save(update_fields=["seconds", "note", "updated"])
    _live(app, d, image)
    return d


def roll_back(app, deploy_id, by=""):
    d = app.deploys.get(pk=deploy_id)
    nd = deploy(app, d.image, sha=d.sha, ref=d.ref, message=f"roll back to {d.sha[:8] or d.image}", by=by)
    AppDeploy.objects.filter(pk=d.pk).update(note="rolled back to this version")
    return nd


def _prune_images(app, keep=5):
    """Keep the last few images of a repository app for roll back; remove older ones."""
    old = [d.image for d in app.deploys.filter(image__startswith="ehs-app-").order_by("-created")]
    seen, extra = [], []
    for img in old:
        if img not in seen:
            seen.append(img)
        if len(seen) > keep and img not in seen[:keep]:
            extra.append(img)
    for img in set(extra):
        try:
            call("docker_image_rm", ref=img, timeout=130)
        except DockerError:
            pass


def upload_site(app, f):
    """A .zip of a website into the app's site folder (it replaces what was there)."""
    import uuid
    from pathlib import Path

    from django.conf import settings
    t = catalog.template(app.template) or {}
    vol = t.get("upload") or next((v["name"] for s in app.spec.get("services", {}).values() for v in s.get("volumes") or []), "")
    if not vol:
        raise DockerError("This app has no folder for files.")
    up = Path(settings.DATA_DIR) / "docker" / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    path = up / f"{uuid.uuid4().hex[:24]}.zip"
    with open(path, "wb") as out:
        for chunk in f.chunks():
            out.write(chunk)
    try:
        import zipfile
        if not zipfile.is_zipfile(path):
            raise DockerError("That is not a .zip file.")
        return call("docker_app_files", timeout=300, name=app.name, vol=vol, archive=str(path))
    finally:
        path.unlink(missing_ok=True)
