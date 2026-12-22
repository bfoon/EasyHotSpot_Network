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
        time.sleep(1.5)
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
    if not (work / df).is_file():
        return None, f"{df} is not in the commit — add one (Web apps › {app.name} › Add a Dockerfile)"
    _say(job, f"$ docker build -t {tag} -f {df} .")
    unit = f"ehs-ci-b{str(job.pk)[:30]}"
    try:
        call("docker_build", timeout=40, unit=unit, workdir=str(work), log=str(lp), tag=tag, dockerfile=df, limit=timeout,
             network=bool(network))
        stopped = _wait(job, unit, timeout)
    except DockerError as e:
        return None, f"Docker: {e}"
    code, note = stopped or _exit(work)
    (work / ".exit").unlink(missing_ok=True)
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
    if app.repo_id and app.repo_id == p.repo_id:
        image, note = build_image(job, work, lp, app, timeout, network)
        if not image:
            return 1, note
    else:
        image = (app.spec.get("services", {}).get(app.main) or {}).get("image", "")
    _say(job, f"$ deploy {image} to {app.name} ({webapps.url(app)})")
    try:
        d = webapps.deploy(app, image, sha=p.sha, ref=p.ref, message=p.message, pipeline=p, by=p.author)
    except DockerError as e:
        _say(job, f"ERROR: {e}")
        return 1, str(e)[:300]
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


def deploy_pipeline(app, sha=None, who="", trigger="manual"):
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
    if kind not in DOCKERFILES or app.repo is None:
        raise DockerError("Choose a kind of Dockerfile.")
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
