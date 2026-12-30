"""The fast lane: a push that changes a few files is live in seconds.

The usual way makes a new image and a new container, whatever changed. Here the box compares the commit that is live with
the new one, reads the project's Dockerfile to see where each file ends up, and when nothing else depends on them it puts
just those files in: as a thin layer on the image (for the next start, a copy, a roll back) and into the container that
runs, whose server reads them. They are tried first; what does not pass never goes live.

    hot    pages, styles, scripts, pictures, Python code → the container that runs takes them (gunicorn: without a break;
           daphne, uvicorn: the box's Django kit starts the server again inside it, a second or two)
    layer  migrations, settings, start scripts, a server that can't take changes → the thin image, and a new start
    None   packages, the Dockerfile, anything built from the code → the whole build, as always"""
import fnmatch
import hashlib
import logging
import posixpath
import re
import shutil
import time

from django.core.cache import cache
from django.utils import timezone

from ..models import AppDeploy, WebApp
from .engine import DockerError, call

log = logging.getLogger("ehs.docker")
MOST, LAYERS = 60, 40                      # files in one go; thin layers on one image before a whole build again
STAGES = ("got", "try", "image", "start", "live")

WHOLE = re.compile(r"(^|/)(Dockerfile[^/]*|[^/]*\.dockerfile|\.dockerignore|(docker-)?compose[^/]*\.ya?ml|requirements[^/]*\.(txt|in)|requirements/.*|pyproject\.toml|"
                   r"setup\.(py|cfg)|Pipfile(\.lock)?|poetry\.lock|uv\.lock|environment\.ya?ml|package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|composer\.(json|lock)|go\.(mod|sum)|"
                   r"Gemfile(\.lock)?|Cargo\.(toml|lock)|\.gitattributes|\.gitmodules|\.env[^/]*|runtime\.txt|apt\.txt)$", re.I)
START = re.compile(r"(^|/)(migrations/[^/]+\.py|settings(/.+|[^/]*)\.py|manage\.py|[^/]*entrypoint[^/]*|[^/]+\.sh|Procfile|gunicorn[^/]*\.(py|conf)|celery(app)?\.py|[^/]*supervisor[^/]*\.conf|[^/]*nginx[^/]*\.conf|"
                   r"[^/]*\.(ini|toml|cfg))$", re.I)
# steps of a Dockerfile that do not care what is in the code
CALM = re.compile(r"^(chown|chmod|mkdir|rm|ln|touch|true|echo|exit|:|adduser|addgroup|useradd|groupadd|usermod|apt-get|apt|apk|update-ca-certificates|a2enmod|a2dismod|"
                  r"docker-php-ext-install|docker-php-ext-enable|python[\d.]*\s+-m\s+compileall|(python[\d.]*|\./?)\s*(\S*/)?manage\.py\s+collectstatic|\S*manage\.py\s+collectstatic|"
                  r"pip[\d.]*\s+install(?!.*(\s-r|\s--requirement|\s-e|\s\.(\s|$|/|\[)))|sed\s+-i|dos2unix)\b")


def stage(app, k, **more):
    """What happens to the app at this moment, for the page beside the code."""
    was = cache.get(f"docker:stage:{app.pk}") or {}
    at = time.time() if k == "got" or not was else was.get("at", time.time())
    cache.set(f"docker:stage:{app.pk}", {"k": k, "at": at, "now": time.time(), **more}, 3600)


def now(app):
    return cache.get(f"docker:stage:{app.pk}") or {}


def way(app):
    """How far a push is: {"k": got | try | image | start | live | no, "s": seconds since it came, "n": files, "why"} or None"""
    x = now(app)
    if not x:
        return None
    if x["k"] not in ("live", "no") and time.time() - x["now"] > 5400:
        return None
    end = x["now"] if x["k"] in ("live", "no") else time.time()
    if x["k"] not in ("live", "no") and app.repo_id:         # an ordinary build that failed, or was stopped, says it in its pipeline
        from apps.forge.models import PJob
        job = PJob.objects.filter(pipeline__repo_id=app.repo_id, spec__deploy=app.name).select_related("pipeline").order_by("-pipeline__created").first()
        if job is not None and job.pipeline.status in ("failed", "canceled") and job.pipeline.created.timestamp() >= x["at"] - 5:
            return {"k": "no", "s": 0, "n": 0, "why": job.note or job.pipeline.error or "", "at": x["at"]}
    return {"k": x["k"], "s": round(end - x["at"], 1), "n": x.get("n", 0), "why": x.get("why", ""), "at": x["at"]}


def wanted(app):
    return (app.spec or {}).get("fast") != "off"


# ─────────────────────────────── the project's Dockerfile ───────────────────────────────

class Whole(Exception):
    """Only the whole build is right. Its text says why."""


def _lines(text):
    out, part = [], ""
    for ln in text.replace("\r\n", "\n").split("\n"):
        if not part and re.match(r"^\s*(#|$)", ln):
            continue
        if part and re.match(r"^\s*#", ln):
            continue
        ln = part + ln.strip()
        if ln.endswith("\\"):
            part = ln[:-1].rstrip() + " "
            continue
        part = ""
        out.append(ln.strip())
    return out


def _words(rest):
    import json
    import shlex
    rest = rest.strip()
    if rest.startswith("["):
        try:
            return [str(x) for x in json.loads(rest)]
        except ValueError:
            raise Whole("its Dockerfile is unusual") from None
    try:
        return shlex.split(rest)
    except ValueError:
        raise Whole("its Dockerfile is unusual") from None


def read_dockerfile(text):
    """→ [step] of what ends up in the image, in their order:
    ("copy", [sources], target, None) | ("copy", …, [steps of the stage it comes from]) | ("run", text) """
    stages, names, cur = [], {}, None
    for ln in _lines(text):
        word, _, rest = ln.partition(" ")
        word, rest = word.upper(), rest.strip()
        if "<<" in rest and word in ("RUN", "COPY", "ADD"):
            raise Whole("its Dockerfile is unusual")
        if word == "FROM":
            m = re.match(r"^(?:--\S+\s+)*(\S+)(?:\s+as\s+(\S+))?$", rest, re.I)
            if not m:
                raise Whole("its Dockerfile is unusual")
            base = names.get(m.group(1).lower())
            cur = {"steps": list(base["steps"]) if base else [], "dir": base["dir"] if base else "/", "env": dict(base["env"]) if base else {}}
            stages.append(cur)
            names[str(len(stages) - 1)] = cur
            if m.group(2):
                names[m.group(2).lower()] = cur
            continue
        if cur is None:                                  # ARG before the first FROM
            continue

        def full(t, env=cur["env"]):
            return re.sub(r"\$(?:\{(\w+)(?::-([^}]*))?\}|(\w+))", lambda m: env.get(m.group(1) or m.group(3), m.group(2) or "\0"), t)
        if word in ("ENV", "ARG"):
            for k, v in re.findall(r"(\w+)=(\"[^\"]*\"|'[^']*'|\S+)", rest) or [tuple((rest.split(None, 1) + [""])[:2])]:
                cur["env"][k] = full(v.strip("\"'"))
        elif word == "WORKDIR":
            cur["dir"] = posixpath.join(cur["dir"], full(rest.strip("\"'")))
        elif word in ("COPY", "ADD"):
            flags = re.match(r"^((?:--\S+\s+)*)(.*)$", rest)
            words = [full(w) for w in _words(flags.group(2))]
            came = re.search(r"--from=(\S+)", flags.group(1))
            if len(words) < 2 or any("\0" in w for w in words) or "--exclude" in flags.group(1) or "--parents" in flags.group(1):
                raise Whole("its Dockerfile is unusual")
            to = posixpath.join(cur["dir"], words[-1]) + ("/" if words[-1].endswith(("/", ".")) or len(words) > 2 else "")
            src = names.get(came.group(1).lower()) if came else None
            if came and src is None:                     # from another image: nothing of the project
                continue
            cur["steps"].append(("copy", words[:-1], to, list(src["steps"]) if src else None))
        elif word == "RUN":
            cur["steps"].append(("run", rest))
        elif word == "ONBUILD":
            raise Whole("its Dockerfile is unusual")
    if not stages:
        raise Whole("its Dockerfile could not be read")
    return stages[-1]["steps"]


def _lands(path, sources, to):
    """Where a file of the project goes with one COPY, or None."""
    for s in sources:
        s = posixpath.normpath(s.lstrip("/")) if s.strip("./") else "."
        if re.search(r"[*?\[]", s):
            if fnmatch.fnmatch(path, s) and path.count("/") == s.count("/"):
                return posixpath.join(to, posixpath.basename(path))
            if any(fnmatch.fnmatch("/".join(path.split("/")[:n]), s) for n in range(1, path.count("/") + 1)):
                raise Whole("its Dockerfile is unusual")
        elif s == ".":
            return posixpath.normpath(posixpath.join(to, path))
        elif path == s:
            return posixpath.normpath(to + posixpath.basename(path) if to.endswith("/") else to)
        elif path.startswith(s + "/"):
            return posixpath.normpath(posixpath.join(to, path[len(s) + 1:]))
    return None


def _calm(run, changed):
    """Would this step do the same with the changed files?"""
    if "--mount=type=bind" in run:
        return False
    run = re.sub(r"^(--\S+\s+)+", "", run)
    if run.startswith("["):
        run = " ".join(_words(run))
    for one in re.split(r"&&|\|\||;", run):
        one = re.sub(r"^\s*(?:(?:[A-Z_][A-Z0-9_]*=(?:\"[^\"]*\"|'[^']*'|\S*)|set\s+-\w+)\s*)*", "", one.strip()).strip("() ")
        if one and not CALM.match(one):
            return False
        if re.match(r"^(sed|dos2unix)\b", one) and any(posixpath.basename(c) in one for c in changed):
            return False
        if re.search(r"[*]", one) and re.match(r"^(sed|dos2unix)\b", one):
            return False
    return True


def ignored(text):
    """.dockerignore → does it leave this file out?"""
    rules = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        no = ln.startswith("!")
        pat = ln.lstrip("!").strip().strip("/")
        rx = re.escape(pat).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        try:
            rules.append((no, re.compile(rf"^{rx}(/.*)?$")))
        except re.error:
            continue

    def out(path):
        left = False
        for no, rx in rules:
            if rx.match(path):
                left = not no
        return left
    return out


# ─────────────────────────────── what a push changes ───────────────────────────────

def changed(repo, a, b):
    """[(A | M | D, path, git's mode)] between two commits."""
    from apps.forge.services import git as G
    raw = G.git(repo, "diff-tree", "-r", "--raw", "-z", "--no-renames", "--end-of-options", G.rev_ok(a), G.rev_ok(b), timeout=60).split("\0")
    out = []
    for head, path in zip(raw[::2], raw[1::2]):
        _m1, m2, _s1, _s2, st = head.lstrip(":").split(" ")
        out.append((st[0], path, m2 if st[0] != "D" else head.lstrip(":").split(" ")[0]))
    return out


def dockerfile_of(app, sha):
    from .pipeline import DOCKERIGNORE, _read
    text, ign = _read(app.repo, sha, app.dockerfile or "Dockerfile"), _read(app.repo, sha, ".dockerignore")
    if not text and app.box_dockerfile:
        text, ign = app.box_dockerfile, ign or DOCKERIGNORE
    return text, ign


def _print(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def whole(app, sha):
    """A whole build went live: this Dockerfile made it, and there are no thin layers on it."""
    app.refresh_from_db()
    spec = {**(app.spec or {}), "made": _print(dockerfile_of(app, sha)[0]), "thin": 0}
    WebApp.objects.filter(pk=app.pk).update(spec=spec)
    app.spec = spec


def plan(app, sha):
    """→ {"how": "hot" | "layer", "put": [(path, where, exec bit)], "drop": [where], "was": …, "after": [RUN …], "files": n}. Raises Whole."""
    if not wanted(app):
        raise Whole("the fast lane is switched off for this app")
    d = app.deploys.filter(status="live").first()
    if d is None or not d.sha or d.image != app.image_tag or not app.image_tag.startswith("ehs-app-") or app.status != "running":
        raise Whole("nothing of it runs yet")
    if (app.spec or {}).get("thin", 0) >= LAYERS:
        raise Whole(f"{LAYERS} small changes went in without a whole build: it is time for one")
    text, ign = dockerfile_of(app, sha)
    if not text or (app.spec or {}).get("made", _print(text)) != _print(text):
        raise Whole("how it is built changed")
    rows, left_out = changed(app.repo, d.sha, sha), ignored(ign)
    steps, how = read_dockerfile(text), "hot"
    for _st, path, mode in rows:
        if WHOLE.search(path):
            raise Whole(f"{path} changed")
        if mode in ("120000", "160000"):
            raise Whole(f"{path} is a link")
    rows = [r for r in rows if not left_out(r[1])]
    if len(rows) > MOST:
        raise Whole(f"{len(rows)} files changed")
    names = [r[1] for r in rows]
    put, drop, was_put, was_drop, after = [], [], [], [], []
    for st, path, mode in rows:
        at = None
        for i, step in enumerate(steps):
            if step[0] != "copy":
                continue
            if step[3] is not None:                      # built in a stage of its own: from this file?
                if any(s[0] == "copy" and _lands(path, s[1], s[2]) for s in step[3]):
                    raise Whole("the project builds something from its code")
                continue
            here = _lands(path, step[1], step[2])
            if here is None:
                continue
            for later in steps[i + 1:]:
                if later[0] == "run" and not _calm(later[1], names):
                    raise Whole("a step of its Dockerfile uses the code")
            if at is not None and at != here:
                raise Whole("its Dockerfile puts a file in two places")
            at = here
        if at is None:                                   # a README, a test plan: not in the image at all
            continue
        if START.search(path):
            how = "layer"
        x = "x" if mode == "100755" else ""
        if st == "D":
            drop.append(at)
            was_put.append((path, at, x))
        else:
            put.append((path, at, x))
            (was_drop if st == "A" else was_put).append(at if st == "A" else (path, at, x))
    if any("/static" in "/" + n and not n.endswith(".py") for n in names):
        after = [f"RUN {s[1]}" for s in steps if s[0] == "run" and "collectstatic" in s[1] and _calm(s[1], names)][:5]
    return {"how": how, "put": put, "drop": drop, "was_put": was_put, "was_drop": was_drop, "after": after, "files": len(put) + len(drop), "from": d}


def beside(app):
    """The parts that run the same program (a worker, a scheduler)."""
    return [k for k, s in ((app.spec or {}).get("services") or {}).items() if k != app.main and s.get("same")]


# ─────────────────────────────── doing it ───────────────────────────────

def _lay_out(app, pl, sha, work):
    """The files, new and as they were, in work/q for the agent → what to tell it"""
    from apps.forge.services import git as G
    out = {}
    for key, folder, rev in (("put", "n", sha), ("was_put", "o", pl["from"].sha)):
        (work / "q" / folder).mkdir(parents=True, exist_ok=True)
        out[key] = []
        for i, (path, at, x) in enumerate(pl[key]):
            (work / "q" / folder / str(i)).write_bytes(G.blob(app.repo, rev, path, None)[0])
            out[key].append([f"{folder}/{i}", at, x])
    return {**out, "drop": pl["drop"], "was_drop": pl["was_drop"]}


def step(job, app, layer=False):
    """The deploy step of a pipeline, the short way. → (exit code, note) when it is done, None when it has to go another way
    (layer: a new start with a thin image is fine too; without it only what goes in while the app runs)."""
    from apps.forge.services import ci

    from . import webapps
    p, t0, say = job.pipeline, time.time(), lambda t: ci._say(job, t)
    if p.jobs.filter(order__lt=job.order).exclude(artifacts=[]).exists():
        return None                                      # it deploys what the steps before made
    app = WebApp.objects.select_related("repo").get(pk=app.pk)
    try:
        pl = plan(app, p.sha)
    except (Whole, DockerError) as e:
        if layer:
            say(f"$ the whole build: {e}")
        return None
    except Exception:                                    # noqa: BLE001 — the whole build is always right
        log.exception("fast lane of %s", app.name)
        return None
    if pl["how"] != "hot" and not layer:
        return None
    if not cache.add(f"docker:fast:{app.pk}", 1, 300):
        return None
    work = ci.data("work") / f"p{p.pk}-j{job.pk}-q"
    try:
        shutil.rmtree(work, ignore_errors=True)
        ask = _lay_out(app, pl, p.sha, work)
        tag, others = f"ehs-app-{app.name}:{p.sha[:10]}-{p.number}", beside(app)
        stage(app, "try", n=pl["files"])
        say(f"$ the fast lane: {pl['files']} changed file{'s' if pl['files'] != 1 else ''}, the rest stays as it is")
        for _path, at, _x in pl["put"][:20]:
            say(f"  {at}")
        webapps._lives_here(app)
        if not pl["files"]:
            tag = app.image_tag

        def image():
            if pl["files"]:
                call("docker_app_layer", timeout=320, name=app.name, tag=tag, base=pl["from"].image, workdir=str(work), put=ask["put"], drop=ask["drop"],
                     after=pl["after"])
        no = f"docker:fast:no:{p.pk}"                    # tried already, a moment ago in the other queue
        if pl["how"] == "hot" and not cache.get(no):
            got = _hot(app, pl, ask, work, tag, others, p, t0, say, image) if pl["files"] else _done(app, tag, pl, p, t0)[:2]
            if got is not None:
                return got
            cache.set(no, 1, 3600)
        if not layer:
            return None
        image()
        return _again(app, pl, tag, p, say)
    except DockerError as e:
        say(f"  the fast lane did not work ({e}): the whole build instead")
        return None
    finally:
        cache.delete(f"docker:fast:{app.pk}")
        shutil.rmtree(work, ignore_errors=True)


def _hot(app, pl, ask, work, tag, others, p, t0, say, image):
    from . import webapps
    r = call("docker_app_patch", timeout=300, name=app.name, part=app.main, others=others, workdir=str(work), **ask)
    if r.get("refused"):
        say(f"ERROR: {r['refused']}")
        say("  It was tried before anybody saw it. The version of before runs on. (Deploy now on the app's page builds it whole all the same.)")
        WebApp.objects.filter(pk=app.pk).update(last_error=f"Not put live: {r['refused']}"[:400])
        AppDeploy.objects.create(app=app, image="", sha=p.sha, ref=p.ref[:200], message=p.message[:200], pipeline=p, by=p.author[:150], status="failed",
                                 note=r["refused"][:300], seconds=time.time() - t0)
        return 1, r["refused"][:300]
    if r.get("need"):
        say(f"  not while it runs: {r['need']}")
        return None
    if not webapps.check_health(app, wait=25):
        call("docker_app_patch_back", timeout=200, name=app.name, part=app.main, others=others)
        webapps.check_health(app, wait=25)
        say("  it did not answer well with them, so they were taken out again")
        return None
    out = _done(app, tag, pl, p, t0)
    say(f"Live in {out[2]:.1f} s: {webapps.url(app)}")
    try:
        image()                                          # nobody waits for it: it is for the next start
    except DockerError:                                  # then what runs has no image: the version before is the last whole one
        AppDeploy.objects.filter(app=app, sha=p.sha, image=tag, status="live").update(status="failed", note="its image could not be made")
        AppDeploy.objects.filter(pk=pl["from"].pk).update(status="live")
        WebApp.objects.filter(pk=app.pk).update(image_tag=pl["from"].image)
        raise
    if any("/static" not in "/" + path for path, _a, _x in pl["put"] + pl["was_put"]):
        for part in others:                              # a worker reads its code and its pages at its start only
            try:
                call("docker_container", name=f"ehs-{app.name}-{part}", action="restart", timeout=120)
            except DockerError as e:
                say(f"  the part {part}: {e}")
    return out[:2]


def _done(app, tag, pl, p, t0):
    from . import webapps
    s = time.time() - t0
    d = AppDeploy.objects.create(app=app, image=tag, sha=p.sha, ref=p.ref[:200], message=p.message[:200], pipeline=p, by=p.author[:150], status="live", seconds=s,
                                 note=f"The fast lane: {pl['files']} file{'s' if pl['files'] != 1 else ''}")
    app.refresh_from_db()
    app.spec = {**(app.spec or {}), "thin": (app.spec or {}).get("thin", 0) + (1 if pl["files"] else 0)}
    WebApp.objects.filter(pk=app.pk).update(spec=app.spec)
    webapps._live(app, d, tag)
    return 0, "", s


def _again(app, pl, tag, p, say):
    """A new start with the thin image: a few seconds instead of a build."""
    from . import webapps
    stage(app, "start", n=pl["files"])
    say(f"$ start {tag}")
    try:
        d = webapps.deploy(app, tag, sha=p.sha, ref=p.ref, message=p.message, pipeline=p, by=p.author, wait=240 if (app.spec or {}).get("release") else 90, say=lambda t: say("  " + t))
    except DockerError as e:
        for ln in getattr(e, "log_tail", []):
            say("  | " + ln)
        say(f"ERROR: {e}")
        return 1, str(e)[:300]
    app.refresh_from_db()
    WebApp.objects.filter(pk=app.pk).update(spec={**(app.spec or {}), "thin": (app.spec or {}).get("thin", 0) + 1})
    say(f"Live in {d.seconds:.0f} s: {webapps.url(app)}")
    return 0, ""


def run(p):
    """A whole pipeline that is only "deploy <app>", when that can go in while the app runs. → is it done?"""
    from apps.forge.models import Deployment, ForgeSettings
    from apps.forge.services import ci
    jobs = list(p.jobs.all())
    if len(jobs) != 1 or not jobs[0].spec.get("deploy") or jobs[0].spec.get("script") or not ForgeSettings.get().runner_enabled:
        return False
    job = jobs[0]
    app = WebApp.objects.filter(name=job.spec["deploy"], repo=p.repo).first()
    busy = type(job).objects.filter(spec__deploy=job.spec["deploy"], status="running", pipeline__status="running").exclude(pk=job.pk).exists()
    if app is None or busy:                              # a build of it is on its way: one after the other
        return False
    at = timezone.now()
    lp = ci.log_path(job)
    lp.write_text("")
    lp.chmod(0o664)
    type(job).objects.filter(pk=job.pk).update(status="running", started=at)
    type(p).objects.filter(pk=p.pk).update(status="running", started=at)
    try:
        got = step(job, app)
    except Exception:                                    # noqa: BLE001 — then the usual way
        log.exception("fast lane of %s", app.name)
        got = None
    if got is None:
        type(job).objects.filter(pk=job.pk).update(status="pending", started=None)
        type(p).objects.filter(pk=p.pk).update(status="pending", started=None)
        return False
    ok, end = got[0] == 0, timezone.now()
    type(job).objects.filter(pk=job.pk).update(status="success" if ok else "failed", exit_code=got[0], note=got[1][:300], finished=end)
    type(p).objects.filter(pk=p.pk).update(status="success" if ok else "failed", finished=end)
    if ok:
        Deployment.objects.create(repo=p.repo, environment=job.spec.get("environment") or app.name, url="", sha=p.sha, ref=p.ref, pipeline=p, by=p.author)
    else:
        stage(app, "no", why=got[1])
        from apps.monitoring.services import notify
        try:
            notify("warning", "forge", f"Pipeline #{p.number} of {p.repo.name} failed", f"{p.ref}: {p.message}", dedupe_minutes=5)
        except Exception:                                # noqa: BLE001
            log.exception("notice")
    return True


# ─────────────────────────────── for the page beside the code ───────────────────────────────

def kinds(app):
    """What differs between the version that is live and the one before: "css" (only style sheets), "page" or "" (unknown)."""
    lives = list(app.deploys.filter(status__in=("live", "old")).values_list("pk", "sha")[:2])
    if len(lives) < 2 or not app.repo_id or not all(s for _p, s in lives):
        return ""
    k = f"docker:kinds:{lives[0][0]}:{lives[1][0]}"
    out = cache.get(k)
    if out is None:
        try:
            names = [r[1] for r in changed(app.repo, lives[1][1], lives[0][1])]
            out = "css" if names and all(n.endswith(".css") for n in names) else "page"
        except Exception:                                # noqa: BLE001
            out = "page"
        cache.set(k, out, 86400)
    return out


__all__ = ["stage", "now", "wanted", "plan", "step", "run", "whole", "kinds", "way", "Whole", "STAGES"]
