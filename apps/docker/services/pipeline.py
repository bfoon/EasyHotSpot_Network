"""What Docker adds to Code & pipelines (apps/forge/services/ci.py):

    android app:
      image: flutter          # a build tool of the box (or any image: node:22-alpine)
      script: [flutter build apk --release]
      artifacts: [build/app/outputs/flutter-apk/app-release.apk]
    windows app:
      runs_on: windows        # a Windows build PC
      needs: [flutter]
      script: [flutter build windows --release]
    go live:
      deploy: shop            # a web app: build its image from the commit's Dockerfile, run it, roll back if it
      only: [main]            #            does not answer

A repository linked to a web app with "deploy every push" needs no file at all: a push to its branch makes a
pipeline with one step, "deploy <app>"."""
import re
import shutil
import time
import zipfile
from pathlib import Path

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from ..models import DockerSettings, HelperJob, ToolPack, WebApp
from . import catalog
from .engine import DockerError, call

NO_PC_WAIT = 600            # a Windows step fails when no build PC asked for work for this long


PULL_EVERY = 20 * 3600      # a build asks the internet for a newer base image once a day, not at every push


def _say(job, text):
    from apps.forge.services import ci
    ci._say(job, text)


def _canceled(job):
    return bool(cache.get(f"forge:cancel:{job.pipeline_id}"))


def resolve_image(name):
    """A build tool's key (flutter) → its image (ghcr.io/cirruslabs/flutter:stable) and cache; else the image as given."""
    from agent.docker import IMAGE
    pack = ToolPack.objects.filter(key=name).first()
    if pack:
        return pack.image, pack.key, pack
    t = catalog.tool(name)
    if t:
        return f"{t['image']}:{t['tag']}", t["key"], None
    if not IMAGE.match(name or ""):
        raise DockerError(f"image: “{name}” is neither a build tool of the box nor an image name")
    return name, "", None


def _wait(job, unit, timeout):
    t0 = time.time()
    while True:
        time.sleep(0.4 if time.time() - t0 < 15 else 1.5)
        st = call("docker_job_status", unit=unit, timeout=20)
        if not st["running"]:
            return None
        if _canceled(job) or time.time() - t0 > timeout + 60:
            call("docker_job_stop", unit=unit, timeout=70)
            return 124, "canceled" if _canceled(job) else f"stopped after {timeout} s"


def _exit(work):
    try:
        return int((work / ".exit").read_text().strip() or 1), ""
    except (OSError, ValueError):
        return 137, "the step was stopped (time or memory limit)"


def image_step(job, work, script, lp, timeout, network):
    """The step's script in a build tool's container (the first use downloads the tool)."""
    s = DockerSettings.get()
    image, cache_key, pack = resolve_image(job.spec["image"])
    if pack is None or pack.status != "ready":
        _say(job, f"$ downloading {image} — only the first time; a big tool takes a while")
    else:
        _say(job, f"$ in {image}")
    unit = f"ehs-ci-{job.pk}"
    try:
        call("docker_job_start", timeout=40, unit=unit, workdir=str(work), log=str(lp), image=image, script=script.name,
             limit=timeout, memory_mb=job.spec.get("memory_mb") or s.build_memory_mb, cpu=s.build_cpu_percent,
             network=bool(network), cache=cache_key)
        stopped = _wait(job, unit, timeout)
    except DockerError as e:
        return 1, f"Docker: {e}"
    result = stopped or _exit(work)
    if pack is not None:
        ToolPack.objects.filter(pk=pack.pk).update(builds=pack.builds + 1, last_used=timezone.now())
    elif cache_key and result[0] == 0:                   # a tool's first build downloaded it: it is on the box now
        try:
            got = call("docker_image_id", ref=image, timeout=40)
        except DockerError:
            got = {}
        ToolPack.objects.update_or_create(key=cache_key, defaults={
            "image": image, "status": "ready", "image_id": (got.get("id") or "")[:80], "bytes": got.get("bytes") or 0,
            "installed_at": timezone.now(), "checked_at": timezone.now(), "builds": 1, "last_used": timezone.now()})
    return result


def build_image(job, work, lp, app, timeout, network=True):
    """The app's image from the commit (its Dockerfile, with the artifacts of the steps before)."""
    p = job.pipeline
    tag = f"ehs-app-{app.name}:{p.sha[:10]}-{p.number}"
    df = app.dockerfile or "Dockerfile"
    if not (work / df).is_file() and app.box_dockerfile:
        df = ".ehs-Dockerfile"                           # the box's own (the project has none): never committed
        (work / df).write_text(app.box_dockerfile)
        if not (work / ".dockerignore").exists():
            (work / ".dockerignore").write_text(DOCKERIGNORE)
        _say(job, f"$ the project has no {app.dockerfile or 'Dockerfile'}: the box's own for {app.stack or 'it'}")
    if not (work / df).is_file():
        return None, f"{df} is not in the commit — add one (Web apps › {app.name} › Add a Dockerfile)"
    _say(job, f"$ docker build -t {tag} -f {df} .")
    unit = f"ehs-ci-b{str(job.pk)[:30]}"
    fresh = f"docker:pulled:{app.name}"
    pull = not cache.get(fresh)
    try:
        call("docker_build", timeout=40, unit=unit, workdir=str(work), log=str(lp), tag=tag, dockerfile=df, limit=timeout,
             network=bool(network), pull=pull)
        stopped = _wait(job, unit, timeout)
    except DockerError as e:
        return None, f"Docker: {e}"
    code, note = stopped or _exit(work)
    (work / ".exit").unlink(missing_ok=True)
    if code == 0 and pull:
        cache.set(fresh, 1, PULL_EVERY)
    return (tag, "") if code == 0 else (None, note or f"the image build failed (exit {code})")


def deploy_step(job, work, lp, timeout, network):
    """deploy: <app>. A repository app: build its image, run it. Any other app: download its image again, run it.
    Either way: if it doesn't answer within a minute, the version before it runs again."""
    from . import webapps
    name = job.spec["deploy"]
    app = WebApp.objects.filter(name=name).first()
    if not app:
        return 1, f"deploy: there is no web app called “{name}” (Docker apps & tools › Web apps)"
    p = job.pipeline
    from . import fast
    if app.repo_id and app.repo_id == p.repo_id:
        done = fast.step(job, app, layer=True)
        if done is not None:
            return done
        fast.stage(app, "image")
        image, note = build_image(job, work, lp, app, timeout, network)
        if not image:
            return 1, note
    else:
        image = (app.spec.get("services", {}).get(app.main) or {}).get("image", "")
    if app.repo_id and app.repo_id == p.repo_id:
        try:
            got = webapps.first_look(app, p.sha)
        except (DockerError, ValueError) as e:              # never in the way of a deploy
            got = None
            _say(job, f"  (the box could not read the project's settings: {e})")
        if got is not None:
            app.refresh_from_db()
            _say(job, "$ the box looked at the project: " + (", ".join(
                ([f"{', '.join(got['parts'])} from {got['file']}"] if got["parts"] else [])
                + (["Django's migrations before every start"] if got["release"] else [])) or "nothing to add"))
    fast.stage(app, "start")
    _say(job, f"$ deploy {image} to {app.name} ({webapps.url(app)})")
    short = webapps.no_room(app)
    if short:
        _say(job, f"ERROR: {short}")
        return 1, short
    others = [k for k in (app.spec.get("services") or {}) if k != app.main]
    if others:
        _say(job, f"  with {', '.join(others)} (downloaded the first time)")
    if app.spec.get("release") == "django":
        _say(job, "  before it starts: python manage.py migrate (and a first administrator, see Settings)")
    try:
        d = webapps.deploy(app, image, sha=p.sha, ref=p.ref, message=p.message, pipeline=p, by=p.author,
                           wait=240 if app.spec.get("release") or others else 90, say=lambda t: _say(job, "  " + t))
    except DockerError as e:
        for ln in getattr(e, "log_tail", []):
            _say(job, "  | " + ln)
        _say(job, f"ERROR: {e}")
        if getattr(e, "waits", False):
            _say(job, "  It was left running. The box asks it every 2 minutes, and it goes live by itself as soon as it answers.")
        return 1, str(e)[:300]
    fast.whole(app, p.sha)
    for part in webapps.limping(app):
        _say(job, f"  NOTE: the part {part} stops again and again: see its log on the app page")
    _say(job, f"Live in {d.seconds:.0f} s: {webapps.url(app)}")
    return 0, ""


# ─────────────────────────────── Windows build PCs ───────────────────────────────

def windows_step(job, work, timeout):
    """Hand the step to a Windows build PC: its files go as a zip, its log and files come back (apps/docker/api.py)."""
    from ..models import BuildHelper
    hj, _ = HelperJob.objects.update_or_create(pjob=job, defaults={"status": "queued", "helper": None, "exit_code": None,
                                                                  "needs": [str(x) for x in job.spec.get("needs") or []]})
    src = hj.source_path()
    src.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(work.rglob("*")):
            rel = f.relative_to(work)
            if f.is_file() and not f.is_symlink() and rel.parts[0] not in (".home", ".git") and rel.name not in (".exit",):
                z.write(f, rel.as_posix())
    _say(job, f"$ waiting for a Windows build PC{' with ' + ', '.join(hj.needs) if hj.needs else ''}")
    t0 = time.time()
    try:
        while True:
            time.sleep(2)
            hj.refresh_from_db()
            if hj.status in ("success", "failed", "canceled"):
                break
            if _canceled(job):
                HelperJob.objects.filter(pk=hj.pk).update(status="canceled")
                return 124, "canceled"
            cutoff = timezone.now() - timezone.timedelta(seconds=NO_PC_WAIT)
            if hj.status == "queued" and time.time() - t0 > NO_PC_WAIT and \
                    not BuildHelper.objects.filter(enabled=True, last_seen__gte=cutoff).exists():
                HelperJob.objects.filter(pk=hj.pk).update(status="failed")
                return 1, "no Windows build PC asked for work in 10 minutes (Docker apps & tools › Windows build PCs)"
            if time.time() - t0 > timeout + NO_PC_WAIT:
                HelperJob.objects.filter(pk=hj.pk).update(status="failed")
                return 124, f"stopped after {timeout} s"
    finally:
        src.unlink(missing_ok=True)
    return (0, "") if hj.status == "success" else (hj.exit_code or 1, f"the Windows PC: exit {hj.exit_code}")


# ─────────────────────────────── pipelines without a file ───────────────────────────────

def auto_deploys(repo, before, after, who):
    """A push to a branch of a repository that web apps deploy from, and no step of its pipeline deploys them: one
    pipeline "deploy <app>" for each."""
    from apps.forge.models import Pipeline
    made = []
    for app in WebApp.objects.filter(repo=repo, auto_deploy=True):
        sha = after["heads"].get(app.branch)
        if not sha or before["heads"].get(app.branch) == sha:
            continue
        if Pipeline.objects.filter(repo=repo, sha=sha, jobs__spec__deploy=app.name).exists():
            continue                                     # the repository's own pipeline deploys it
        made.append(deploy_pipeline(app, sha=sha, who=who, trigger="push"))
    return made


def deploy_pipeline(app, sha=None, who="", trigger="manual", start=True):
    """A pipeline with one step: deploy the app from its branch."""
    from apps.forge.models import PJob, Pipeline, Repo
    from apps.forge.services import git as G
    repo = app.repo
    if repo is None:
        raise DockerError("This app is not linked to a repository.")
    sha = sha or G.resolve(repo, app.branch)
    if not sha:
        raise DockerError(f"The repository has no branch {app.branch} yet: push to it first.")
    c = (G.log(repo, sha, 1) or [{}])[0]
    with transaction.atomic():
        r = Repo.objects.select_for_update().get(pk=repo.pk)
        number = r.next_pipeline
        r.next_pipeline += 1
        r.save(update_fields=["next_pipeline"])
        p = Pipeline.objects.create(repo=repo, number=number, ref=app.branch, sha=sha, message=c.get("subject", "")[:200],
                                    author=who or c.get("author", ""), trigger=trigger, stages=["deploy"])
        PJob.objects.create(pipeline=p, name=f"deploy {app.name}", stage="deploy", order=0,
                            spec={"name": f"deploy {app.name}", "stage": "deploy", "script": [], "when": "on_success",
                                  "only": [], "except": [], "allow_failure": False, "timeout": 0, "artifacts": [],
                                  "environment": app.name, "url": "", "backup": "", "network": True, "variables": {},
                                  "deploy": app.name, "image": "", "runs_on": "", "needs": []})
    from apps.forge.tasks import run_pipeline
    from . import fast
    if start:
        fast.stage(app, "got")
        if trigger in ("push", "editor") and fast.wanted(app):   # a few changed files go live in seconds, in a queue where nothing slow runs
            from apps.docker.tasks import go_live
            transaction.on_commit(lambda: go_live.delay(str(p.pk)))
        else:
            transaction.on_commit(lambda: run_pipeline.delay(p.pk))
    return p


# ─────────────────────────────── recipes ───────────────────────────────

def add_recipe(repo, branch, text, who, email=""):
    """Add a step (a tool's recipe) to the repository's .ehs-ci.yml — made if it isn't there — as one commit."""
    import yaml

    from apps.forge.services import ci
    from apps.forge.services import git as G
    try:
        new = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise DockerError(f"The recipe is not valid: {e}") from None
    sha = G.resolve(repo, branch)
    old = ""
    if sha:
        try:
            old = G.blob(repo, sha, ci.FILE)[0].decode(errors="replace")
        except G.GitError:
            old = ""
    doc = (yaml.safe_load(old) or {}) if old else {}
    for name in new:
        if name in doc:
            raise DockerError(f"{ci.FILE} has a step called “{name}” already: rename it in the recipe.")
    body = (old.rstrip() + "\n\n" if old else "") + text.strip() + "\n"
    ci.parse(body)                                       # the same checks as a push: a bad recipe is never committed
    before = G.refs(repo)
    new_sha = G.commit_files(repo, branch, {ci.FILE: body.encode()}, f"Add {', '.join(new)} to {ci.FILE}", who, email,
                             start=repo.default_branch)
    if new_sha:
        ci.after_push(repo, before, G.refs(repo), who)
    return new_sha


DOCKERFILES = {
    "node": ("Node.js", "FROM node:22-alpine\nWORKDIR /app\nCOPY package*.json ./\nRUN npm ci --omit=dev\nCOPY . .\n"
                        "ENV PORT=3000\nEXPOSE 3000\nCMD [\"npm\", \"start\"]\n", 3000),
    "python": ("Python (gunicorn)", "FROM python:3.12-slim\nWORKDIR /app\nCOPY requirements.txt .\n"
                                    "RUN pip install --no-cache-dir -r requirements.txt gunicorn\nCOPY . .\nEXPOSE 8000\n"
                                    "CMD [\"gunicorn\", \"--bind\", \"0.0.0.0:8000\", \"--workers\", \"3\", \"app:app\"]\n", 8000),
    "php": ("PHP + Apache", "FROM php:8.3-apache\nCOPY . /var/www/html/\nEXPOSE 80\n", 80),
    "static": ("A static site (nginx)", "FROM nginx:1.27-alpine\nCOPY . /usr/share/nginx/html\nEXPOSE 80\n", 80),
    "built": ("A built site (dist/ from the step before)", "FROM nginx:1.27-alpine\nCOPY dist/ /usr/share/nginx/html\nEXPOSE 80\n", 80),
}


def add_dockerfile(app, kind, who, email=""):
    from apps.forge.services import ci
    from apps.forge.services import git as G
    if kind == "detect" and app.repo is not None:      # what the box would choose, committed
        sha = G.resolve(app.repo, app.branch)
        seen = detect(app.repo, sha) if sha else None
        if not seen:
            raise DockerError(f"The branch {app.branch} is empty.")
        if seen["own"]:
            raise DockerError(f"The project has its own {seen['own']} already.")
        _label, text, port = seen["stack"], seen["dockerfile"], seen["port"]
    elif kind not in DOCKERFILES or app.repo is None:
        raise DockerError("Choose a kind of Dockerfile.")
    else:
        _label, text, port = DOCKERFILES[kind]
    before = G.refs(app.repo)
    sha = G.commit_files(app.repo, app.branch, {app.dockerfile or "Dockerfile": text.encode()},
                         f"Add a Dockerfile ({_label}) for the web app {app.name}", who, email, start=app.repo.default_branch)
    WebApp.objects.filter(pk=app.pk).update(port=port)
    if sha:
        ci.after_push(app.repo, before, G.refs(app.repo), who)
    return sha


def clean_work(path):
    shutil.rmtree(Path(path), ignore_errors=True)


# ─────────────────────────────── what a project is (from GitHub, say) ───────────────────────────────
SPA = '''FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN {install}
COPY . .
RUN npm run build && mkdir -p /out && for d in dist/*/browser dist build out public; do \\
      if [ -f "$d/index.html" ]; then cp -r "$d"/. /out/ && break; fi; done && test -f /out/index.html

FROM nginx:1.27-alpine
COPY --from=build /out /usr/share/nginx/html
RUN printf 'server {{\\n  listen 80;\\n  root /usr/share/nginx/html;\\n  location / {{ try_files $uri $uri/ /index.html; }}\\n}}\\n' \\
      > /etc/nginx/conf.d/default.conf
EXPOSE 80
'''
NODE = '''FROM node:22-alpine
WORKDIR /app
COPY package*.json ./
RUN {install}
COPY . .
{build}ENV PORT={port} HOST=0.0.0.0 NODE_ENV=production
EXPOSE {port}
CMD {cmd}
'''
PY = '''FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
{system}{deps}COPY . .
{extra}EXPOSE 8000
CMD {cmd}
'''
PHP = '''{deps}FROM php:8.3-apache
RUN a2enmod rewrite
{root}COPY . /var/www/html/
{vendor}EXPOSE 80
'''
GO = '''FROM golang:1.23-alpine AS build
WORKDIR /src
COPY . .
RUN CGO_ENABLED=0 go build -o /app .

FROM alpine:3.20
COPY --from=build /app /app
ENV PORT=8080
EXPOSE 8080
CMD ["/app"]
'''
STATIC = '''FROM nginx:1.27-alpine
COPY {src} /usr/share/nginx/html
EXPOSE 80
'''
DOCKERIGNORE = ".git\n.ehs-*\n.exit\n.home\nnode_modules\n__pycache__\n*.pyc\n.venv\nvenv\n.env\n"
FIRST_PORT = re.compile(r"(?:listen\(\s*|PORT\s*(?:\|\||\?\?|or)\s*|port\s*[:=]\s*)(\d{4,5})\b")


def _files(repo, sha):
    from apps.forge.services import git as G
    out = G.git(repo, "ls-tree", "-r", "--name-only", "-z", sha, timeout=60).split("\0")
    return [f for f in out if f][:20000]


def _read(repo, sha, path, limit=200_000):
    from apps.forge.services import git as G
    try:
        data = G.blob(repo, sha, path)[0]
    except G.GitError:
        return ""
    return data[:limit].decode(errors="replace")


def _cmd(*argv):
    import json
    return json.dumps(list(argv))


# packages of the system that Python packages need: (what requirements.txt names, what apt installs)
PY_SYSTEM = ((r"weasyprint", "libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core"),
             (r"psycopg2(?!-binary)|psycopg(?!2)(?!\[binary)", "gcc libpq-dev"), (r"mysqlclient", "gcc pkg-config default-libmysqlclient-dev"),
             (r"django-?gis|django\.contrib\.gis|\bgdal\b", "gdal-bin libgdal-dev"), (r"python-magic", "libmagic1"),
             (r"pdf2image", "poppler-utils"), (r"pytesseract", "tesseract-ocr"), (r"opencv-python(?!-headless)", "libgl1 libglib2.0-0"),
             (r"python-ldap", "gcc libldap2-dev libsasl2-dev"), (r"xmlsec", "gcc pkg-config libxmlsec1-dev"), (r"pydub|ffmpeg", "ffmpeg"))


def _py_system(reqs):
    want = " ".join(pk for pat, pk in PY_SYSTEM if re.search(rf"(?m)^[\s\"']*(?:{pat})", reqs)).split()
    return (f"RUN apt-get update && apt-get install -y --no-install-recommends {' '.join(dict.fromkeys(want))} "
            "&& rm -rf /var/lib/apt/lists/*\n") if want else ""


def detect(repo, sha):
    """What the commit is and how the box would run it: {"stack", "port", "dockerfile" (the box's own, "" when the
    project has one), "own" (its Dockerfile's path), "note"}. Raises DockerError when it can't tell."""
    import json
    files = _files(repo, sha)
    top = {f for f in files if "/" not in f}
    if "Dockerfile" in top:
        m = re.findall(r"(?im)^\s*EXPOSE\s+(\d+)", _read(repo, sha, "Dockerfile"))
        return {"stack": "its own Dockerfile", "port": int(m[-1]) if m else 80, "dockerfile": "", "own": "Dockerfile",
                "note": "" if m else "Its Dockerfile has no EXPOSE line: the box guessed port 80 — change it on the app page if needed."}
    if "package.json" in top:
        try:
            pkg = json.loads(_read(repo, sha, "package.json") or "{}")
        except ValueError:
            raise DockerError("package.json is not valid JSON.") from None
        deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
        scripts = pkg.get("scripts") or {}
        install = "npm ci" if "package-lock.json" in top else "npm install"
        if "next" in deps:
            return {"stack": "Node.js (Next.js)", "port": 3000, "own": "", "note": "",
                    "dockerfile": NODE.format(install=install, build="RUN npm run build\n", port=3000,
                                              cmd=_cmd("npm", "start", "--", "-p", "3000", "-H", "0.0.0.0"))}
        spa = next((n for k, n in (("vite", "Vite"), ("react-scripts", "Create React App"), ("@angular/cli", "Angular"),
                                    ("@vue/cli-service", "Vue"), ("astro", "Astro"), ("parcel", "Parcel"),
                                    ("@sveltejs/kit", "SvelteKit")) if k in deps), "")
        server = any(k in deps for k in ("express", "fastify", "koa", "@nestjs/core", "@hapi/hapi"))
        if spa and scripts.get("build") and not server:
            return {"stack": f"Node.js ({spa}, built)", "port": 80, "own": "", "note": "Built once, served by nginx.",
                    "dockerfile": SPA.format(install=install)}
        if scripts.get("start") or pkg.get("main") or "server.js" in top or "index.js" in top:
            main = pkg.get("main") or ("server.js" if "server.js" in top else "index.js")
            hint = FIRST_PORT.search(_read(repo, sha, main.lstrip("./")) if main else "")
            port = int(hint.group(1)) if hint else 3000
            install = install + (" --omit=dev" if not scripts.get("build") else "")
            build = "RUN npm run build\n" if scripts.get("build") else ""
            cmd = _cmd("npm", "start") if scripts.get("start") else _cmd("node", main)
            return {"stack": "Node.js", "port": port, "own": "", "dockerfile": NODE.format(install=install, build=build, port=port, cmd=cmd),
                    "note": "" if hint else "It listens on $PORT (3000), the usual way: change the port on the app page if it uses another."}
        raise DockerError("package.json has no start script, main file or build: add a Dockerfile to the project.")
    if top & {"requirements.txt", "pyproject.toml", "Pipfile", "manage.py"}:
        reqs = (_read(repo, sha, "requirements.txt") + _read(repo, sha, "pyproject.toml")).lower()
        deps = ("COPY requirements.txt .\nRUN pip install --no-cache-dir -r requirements.txt {x}\n" if "requirements.txt" in top
                else "COPY . .\nRUN pip install --no-cache-dir . {x}\n" if "pyproject.toml" in top else "RUN pip install --no-cache-dir {x}\n")
        system = _py_system(reqs)
        if "manage.py" in top:
            asgi = next((f.split("/")[0] for f in files if f.count("/") == 1 and f.endswith("/asgi.py")), "")
            if asgi and re.search(r"(?m)^[\s\"']*(channels|daphne)\b", reqs):      # live pages (WebSockets) need an ASGI server
                return {"stack": "Python (Django, live)", "port": 8000, "own": "", "note": "",
                        "dockerfile": PY.format(system=system, deps=deps.format(x="'uvicorn[standard]'"), extra="",
                                                cmd=_cmd("uvicorn", f"{asgi}.asgi:application", "--host", "0.0.0.0", "--port", "8000",
                                                         "--proxy-headers", "--forwarded-allow-ips", "*"))}
            wsgi = next((f.split("/")[0] for f in files if f.count("/") == 1 and f.endswith("/wsgi.py")), "")
            if not wsgi:
                raise DockerError("A Django project without a wsgi.py next to its settings: add a Dockerfile to the project.")
            return {"stack": "Python (Django)", "port": 8000, "own": "",
                    "dockerfile": PY.format(system=system, deps=deps.format(x="gunicorn" + ("" if "django" in reqs else " django")),
                                            extra="RUN python manage.py collectstatic --noinput || true\n",
                                            cmd=_cmd("gunicorn", "--bind", "0.0.0.0:8000", "--workers", "3", f"{wsgi}.wsgi:application")),
                    "note": ""}                           # its hosts, CSS and uploads: the Django kit sees to them
        entry, var, kind = "", "app", ""
        for f in ("app.py", "main.py", "wsgi.py", "asgi.py", "server.py", "run.py", "application.py", "api.py"):
            if f in top:
                src = _read(repo, sha, f)
                m = re.search(r"(?m)^(\w+)\s*=\s*(FastAPI|Flask|Starlette|Quart|Sanic)\s*\(", src)
                if m or not entry:
                    entry, var, kind = f[:-3], (m.group(1) if m else "app"), (m.group(2) if m else kind)
                if m:
                    break
        if not entry:
            raise DockerError("A Python project, but no app.py / main.py to start: add a Dockerfile to the project.")
        if kind in ("FastAPI", "Starlette", "Quart") or "fastapi" in reqs and not kind:
            return {"stack": f"Python ({kind or 'FastAPI'})", "port": 8000, "own": "", "note": "",
                    "dockerfile": PY.format(system=system, deps=deps.format(x="uvicorn"), extra="",
                                            cmd=_cmd("uvicorn", f"{entry}:{var}", "--host", "0.0.0.0", "--port", "8000"))}
        return {"stack": f"Python ({kind or 'WSGI'})", "port": 8000, "own": "", "note": "",
                "dockerfile": PY.format(system=system, deps=deps.format(x="gunicorn"), extra="",
                                        cmd=_cmd("gunicorn", "--bind", "0.0.0.0:8000", "--workers", "3", f"{entry}:{var}"))}
    if "composer.json" in top or "index.php" in top or any(f.startswith("public/index.php") for f in files):
        laravel = "artisan" in top or "public/index.php" in files
        root = ("ENV APACHE_DOCUMENT_ROOT=/var/www/html/public\nRUN sed -ri 's!/var/www/html!${APACHE_DOCUMENT_ROOT}!g' "
                "/etc/apache2/sites-available/*.conf /etc/apache2/apache2.conf\n") if laravel else ""
        deps = ("FROM composer:2 AS deps\nWORKDIR /app\nCOPY composer.* ./\nRUN composer install --no-dev --no-scripts "
                "--ignore-platform-reqs --no-interaction\n\n") if "composer.json" in top else ""
        vendor = "COPY --from=deps /app/vendor /var/www/html/vendor\n" if deps else ""
        return {"stack": "PHP" + (" (Laravel)" if laravel else ""), "port": 80, "own": "",
                "dockerfile": PHP.format(deps=deps, root=root, vendor=vendor),
                "note": "Laravel needs its .env settings (APP_KEY…) on the app page." if laravel else ""}
    if "go.mod" in top:
        return {"stack": "Go", "port": 8080, "own": "", "dockerfile": GO,
                "note": "It should listen on $PORT (8080): change the port on the app page if it uses another."}
    for d in ("", "public/", "docs/", "site/", "dist/", "build/", "www/", "html/"):
        if f"{d}index.html" in files:
            return {"stack": "A static site" + (f" ({d.rstrip('/')}/)" if d else ""), "port": 80, "own": "", "note": "",
                    "dockerfile": STATIC.format(src=d or ".")}
    raise DockerError("The box can't tell what this project is (no Dockerfile, package.json, requirements.txt, "
                      "composer.json, go.mod or index.html at the top): add a Dockerfile to it.")


# ─────────────────────────────── the project's docker-compose.yml ───────────────────────────────
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
DEV_COMMAND = re.compile(r"runserver|npm run dev|yarn dev|pnpm dev|nodemon|--reload|flask run|vite\b|next dev|watch")
NEVER = ("privileged", "network_mode", "pid", "ipc", "devices", "cap_add", "userns_mode", "cgroup_parent")


def _env_of(raw, known=None):
    """compose environment: a dict or a list of NAME=value; ${NAME:-default} becomes its default."""
    out, known = {}, known or {}                          # known: the project's .env, kept on the box
    items = raw.items() if isinstance(raw, dict) else (str(x).partition("=")[::2] for x in raw or [])
    for k, v in items:
        k = str(k).strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,60}$", k):
            continue
        v = "" if v is None else str(v)
        v = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?-([^}]*)|:?\?[^}]*)?\}|\$\$",
                   lambda m: "$" if m.group(0) == "$$" else known.get(m.group(1), m.group(2) or ""), v)
        out[k] = v[:4000]
    return out


def _volumes_of(raw, named, notes, who):
    """Named volumes (name:/path) stay, as the app's own; folders of the project's machine (./x:/y) can't."""
    out = []
    for v in raw or []:
        src, path = ((v.get("source") or ""), (v.get("target") or "")) if isinstance(v, dict) else \
            (str(v).split(":") + [""])[:2]
        path = path.split(":")[0]
        if not src or not path.startswith("/"):
            continue
        if src.startswith((".", "/", "~", "$")) or src not in named:
            notes.append(f"{who}: the folder {src} of the developer's computer is left out")
            continue
        name = re.sub(r"[^a-z0-9_-]", "-", src.lower()).strip("-")[:31] or "data"
        if not name[0].isalpha():
            name = "v" + name[:30]
        out.append({"name": name, "path": path})
    return out


SAMPLES = ("{}.example", "{}.sample", "{}.template", "{}.dist", ".env.example", ".env.sample", "env.example", "example.env", ".env.template", ".env.dist")


def env_files(repo, sha):
    """The settings files the docker-compose.yml reads (env_file:) → [(path, text, is it only a sample)]. The real one is
    normally not in Git, and shouldn't be; its sample says what the project needs."""
    import yaml
    name = next((f for f in COMPOSE_FILES if _read(repo, sha, f)), "")
    try:
        doc = yaml.safe_load(_read(repo, sha, name)) if name else {}
    except yaml.YAMLError:
        return []
    want = []
    for svc in ((doc or {}).get("services") or {}).values() if isinstance(doc, dict) else []:
        raw = svc.get("env_file") if isinstance(svc, dict) and not svc.get("profiles") else None
        for f in raw if isinstance(raw, list) else [raw] if raw else []:
            p = str(f.get("path") if isinstance(f, dict) else f).removeprefix("./")
            if p not in want and not p.startswith(("/", "..")):
                want.append(p)
    out = []
    for p in want[:5]:
        text = _read(repo, sha, p)
        if text:
            out.append((p, text, False))
            continue
        s = next((x for x in (t.format(p) for t in SAMPLES) if _read(repo, sha, x)), "")
        if s and all(s != o[0] for o in out):
            out.append((s, _read(repo, sha, s), True))
    return out


def compose_plan(repo, sha):
    """What the project's docker-compose.yml asks for besides the app itself: its other parts (a database, a cache…)
    with their settings and data, and the settings and data of the part the box builds. Never its published ports,
    never folders of the developer's computer, never what the box does not allow. None when there is no file."""
    import shlex

    import yaml
    name = next((f for f in COMPOSE_FILES if _read(repo, sha, f)), "")
    if not name:
        return None
    try:
        doc = yaml.safe_load(_read(repo, sha, name)) or {}
    except yaml.YAMLError:
        return {"file": name, "parts": {}, "web": {}, "notes": [f"{name} could not be read"], "renamed": {}}
    services = doc.get("services") if isinstance(doc.get("services"), dict) else {}
    from apps.forge.services.leaks import env_of
    known = env_of(repo)
    named = set((doc.get("volumes") or {}).keys()) if isinstance(doc.get("volumes"), dict) else set()
    built = [k for k, v in services.items() if isinstance(v, dict) and v.get("build") is not None]

    def at_top(svc):                                     # build: . (or context: .) — the project the box builds
        b = svc.get("build")
        return str((b.get("context") if isinstance(b, dict) else b) or ".").strip().rstrip("/") in (".", "")
    def rank(k):                                         # the part people open: it has ports, or its name says so
        svc = services[k]
        text = str(svc.get("command") or "")
        return (not at_top(svc), bool(svc.get("profiles")), not svc.get("ports"), k.lower() not in ("web", "app", "django", "backend", "server", "api"),
                bool(re.search(r"celery|worker|beat|queue|cron|scheduler", k + " " + text, re.I)))
    web_key = min(built, key=lambda k: (rank(k), built.index(k))) if built else ""

    def file_of(svc):
        b = svc.get("build")
        return str((b.get("dockerfile") if isinstance(b, dict) else "") or "Dockerfile")
    notes, parts, renamed = [], {}, {}
    for key, svc in services.items():
        if key == web_key or not isinstance(svc, dict):
            continue
        if svc.get("profiles"):
            notes.append(f"{key}: only runs when asked for (profile {', '.join(map(str, svc['profiles']))[:40]}) — not started")
            continue
        same = svc.get("build") is not None and at_top(svc) and web_key and at_top(services[web_key]) \
            and file_of(svc) == file_of(services[web_key])
        if same and not svc.get("command"):
            notes.append(f"{key}: the same program as {web_key} — once is enough")
            continue
        if not same and (svc.get("build") is not None or not svc.get("image")):
            notes.append(f"{key}: built from its own folder — not brought")
            continue
        bad = [k for k in NEVER if svc.get(k)]
        if bad:
            notes.append(f"{key}: not allowed on the box ({', '.join(bad)})")
            continue
        part = re.sub(r"[^a-z0-9-]", "-", str(key).lower()).strip("-")[:31] or "part"
        if not part[0].isalpha():
            part = "p" + part[:30]
        if part in parts or part == "web" or len(parts) >= 9:
            notes.append(f"{key}: left out (too many parts)")
            continue
        if part != key:
            renamed[str(key)] = part
        spec = {**({"same": True, "image": ""} if same else {"image": str(svc["image"]).strip()}), "env": _env_of(svc.get("environment"), known),
                "volumes": _volumes_of(svc.get("volumes"), named, notes, key)}
        cmd = svc.get("command")
        if cmd:
            spec["command"] = [str(x) for x in cmd] if isinstance(cmd, list) else shlex.split(str(cmd))
        parts[part] = spec
    web = {}
    if web_key:
        w = services[web_key]
        web = {"env": _env_of(w.get("environment"), known), "volumes": _volumes_of(w.get("volumes"), named, notes, web_key)}
        cmd = w.get("command")
        if cmd:
            text = " ".join(map(str, cmd)) if isinstance(cmd, list) else str(cmd)
            if DEV_COMMAND.search(text):
                notes.append(f"{web_key}: its command ({text[:60]}) starts a development server — the Dockerfile's own start is used")
            else:
                web["command"] = [str(x) for x in cmd] if isinstance(cmd, list) else shlex.split(text)
    for old, new in renamed.items():                      # its settings point at the parts by their names
        for spec in [web, *parts.values()]:
            for k, v in (spec.get("env") or {}).items():
                spec["env"][k] = re.sub(rf"(?<![\w.-]){re.escape(old)}(?![\w-])", new, v)
    web["depends_on"] = sorted(parts)
    return {"file": name, "parts": parts, "web": web, "notes": notes, "renamed": renamed}


def start_command(repo, sha, seen):
    """The command the image starts with (its CMD), as a list. An ENTRYPOINT stays in front of it (agent: _before_entrypoint)."""
    import json
    import shlex
    text = seen.get("dockerfile") or (_read(repo, sha, seen["own"]) if seen.get("own") else "")
    m = re.findall(r"(?ims)^\s*CMD\s+(.+?)\s*$", text)
    if not m:
        return []
    last = m[-1].strip()
    try:
        cmd = json.loads(last) if last.startswith("[") else ["sh", "-c", last]
    except ValueError:
        cmd = shlex.split(last)
    return [str(x) for x in cmd] if isinstance(cmd, list) else []
