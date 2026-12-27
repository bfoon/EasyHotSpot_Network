"""Pipelines.  A repository with `.ehs-ci.yml` at its top gets a pipeline for every push:

    stages: [test, build, deploy]
    variables: {APP_ENV: production}
    unit tests:
      stage: test
      script: [pip install -r requirements.txt, pytest -q]
    package:
      stage: build
      script: make dist
      artifacts: [dist/]
    go live:
      stage: deploy
      only: [main]                # branches (patterns) — "tags" for tags
      when: manual                # manual | on_success (default) | on_failure | always
      environment: production     # recorded as a deployment (one-click roll back)
      backup: This box (daily)    # run this backup job first: a restore point before the change
      script: ./deploy.sh

Every step runs as the unprivileged user "ehs-ci" in a locked-down systemd unit (see agent/vault.py), in a fresh copy
of the commit, with the artifacts of earlier steps.  Secrets arrive as environment variables and are masked in logs."""
import fnmatch
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.devices.models import decrypt

from ..models import Deployment, ForgeSettings, MergeRequest, Pipeline, PJob, Repo, Secret
from . import git as G

FILE = ".ehs-ci.yml"
RESERVED = {"stages", "variables", "default", "include"}
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,60}$")


class CiError(Exception):
    pass


def data(*parts):
    p = Path(settings.DATA_DIR).joinpath("forge", *parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def log_path(job):
    return data("logs") / f"{job.pk}.log"


def parse(text):
    """-> (stages, variables, [job spec…]) or CiError with a message a person can act on."""
    import yaml
    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise CiError(f"{FILE} is not valid YAML: {str(e)[:200]}") from None
    if not isinstance(doc, dict):
        raise CiError(f"{FILE} must be a list of named steps.")
    variables = {str(k): str(v) for k, v in (doc.get("variables") or {}).items()}
    jobs = []
    for name, spec in doc.items():
        if name in RESERVED or str(name).startswith("."):
            continue
        if not isinstance(spec, dict) or ("script" not in spec and not spec.get("deploy")):
            raise CiError(f"Step “{name}” needs a script.")
        script = spec.get("script") or []
        script = script if isinstance(script, list) else [script]
        runs_on = str(spec.get("runs_on") or "").strip().lower()
        if runs_on not in ("", "box", "windows"):
            raise CiError(f"Step “{name}”: runs_on is windows (a Windows build PC) or box.")
        if runs_on == "windows" and (spec.get("image") or spec.get("deploy")):
            raise CiError(f"Step “{name}”: a Windows PC step has no image and no deploy.")
        deploy = str(spec.get("deploy") or "").strip()
        if deploy and not re.match(r"^[a-z][a-z0-9-]{1,30}$", deploy):
            raise CiError(f"Step “{name}”: deploy names a web app (Docker apps & tools › Web apps).")
        when = spec.get("when", "on_success")
        if when not in ("on_success", "on_failure", "always", "manual"):
            raise CiError(f"Step “{name}”: when must be on_success, on_failure, always or manual.")
        only = spec.get("only") or []
        jobs.append({"name": str(name)[:80], "stage": str(spec.get("stage") or "test"), "script": [str(s) for s in script],
                     "when": when, "only": [only] if isinstance(only, str) else [str(o) for o in only],
                     "except": [str(o) for o in (spec.get("except") or [])],
                     "allow_failure": bool(spec.get("allow_failure")), "timeout": int(spec.get("timeout") or 0),
                     "artifacts": [str(a) for a in (spec.get("artifacts") or [])],
                     "environment": str(spec.get("environment") or "")[:60], "url": str(spec.get("url") or "")[:200],
                     "backup": str(spec.get("backup") or "")[:80], "network": spec.get("network", True) is not False,
                     "variables": {str(k): str(v) for k, v in (spec.get("variables") or {}).items()},
                     # Docker apps & tools (apps/docker/services/pipeline.py): a build tool's image, a web app to
                     # deploy, a Windows build PC and the tools it needs there
                     "image": str(spec.get("image") or "").strip()[:200], "deploy": deploy, "runs_on": runs_on,
                     "needs": [str(n)[:30] for n in (spec.get("needs") or [])][:10],
                     "memory_mb": int(spec.get("memory_mb") or 0)})
        if deploy and not jobs[-1]["environment"]:
            jobs[-1]["environment"] = deploy
    if not jobs:
        raise CiError(f"{FILE} has no steps.")
    stages = [str(s) for s in (doc.get("stages") or [])]
    for j in jobs:
        if j["stage"] not in stages:
            stages.append(j["stage"])
    return stages, variables, jobs


def _matches(spec, ref, is_tag):
    def hit(pats):
        return any((p == "tags" and is_tag) or (p == "branches" and not is_tag) or fnmatch.fnmatch(ref, p) for p in pats)
    if spec["only"] and not hit(spec["only"]):
        return False
    return not (spec["except"] and hit(spec["except"]))


def is_protected(repo, branch):
    return any(fnmatch.fnmatch(branch, p) for p in (repo.protected or []))


def create(repo, ref, sha=None, trigger="manual", author="", variables=None, is_tag=False, start=True):
    """Make a pipeline for a commit.  Returns it (status "failed" with the reason when the file is wrong), or None
    when the commit has no pipeline file."""
    sha = sha or G.resolve(repo, ref)
    if not sha:
        raise CiError("No such branch or commit.")
    try:
        text, _n = G.blob(repo, sha, FILE)
    except G.GitError:
        return None
    c = (G.log(repo, sha, 1) or [{}])[0]
    with transaction.atomic():
        r = Repo.objects.select_for_update().get(pk=repo.pk)
        number = r.next_pipeline
        r.next_pipeline += 1
        r.save(update_fields=["next_pipeline"])
    p = Pipeline(repo=repo, number=number, ref=ref, sha=sha, message=c.get("subject", "")[:200],
                 author=author or c.get("author", ""), trigger=trigger, variables=variables or {})
    try:
        stages, gvars, jobs = parse(text.decode(errors="replace"))
    except CiError as e:
        p.status, p.error, p.finished = "failed", str(e)[:400], timezone.now()
        p.save()
        return p
    jobs = [j for j in jobs if _matches(j, ref, is_tag)]
    if not jobs:
        return None
    p.stages = [s for s in stages if any(j["stage"] == s for j in jobs)]
    p.variables = {**gvars, **(variables or {})}
    p.save()
    for i, j in enumerate(sorted(jobs, key=lambda j: p.stages.index(j["stage"]))):
        PJob.objects.create(pipeline=p, name=j["name"], stage=j["stage"], order=i, spec=j)
    if start:
        from ..tasks import run_pipeline
        transaction.on_commit(lambda: run_pipeline.delay(p.pk))
    return p


def after_push(repo, before, after, who):
    """Refs that moved: pipelines for them, merge requests whose branch was merged or deleted."""
    Repo.objects.filter(pk=repo.pk).update(last_push=timezone.now())
    made = []
    for kind, is_tag in (("heads", False), ("tags", True)):
        for name, sha in after[kind].items():
            if before[kind].get(name) != sha:
                p = create(repo, name, sha, "push", who, is_tag=is_tag)
                if p:
                    made.append(p)
    for mr in MergeRequest.objects.filter(repo=repo, status="open"):
        if mr.source not in after["heads"]:
            mr.status, mr.closed = "closed", timezone.now()
            mr.save()
    try:                                                   # web apps that deploy every push of this branch
        from apps.core.modules import is_enabled
        if is_enabled("docker"):
            from apps.docker.services.pipeline import auto_deploys
            made += auto_deploys(repo, before, after, who)
    except Exception:                                      # noqa: BLE001 — a push never fails because of it
        import logging
        logging.getLogger("ehs.forge").exception("auto deploy")
    try:                                                   # did a password come in with it?
        from django.db import transaction
        from apps.forge.tasks import look_for_leaks
        transaction.on_commit(lambda: look_for_leaks.delay(repo.pk))
    except Exception:                                      # noqa: BLE001
        import logging
        logging.getLogger("ehs.forge").exception("looking for secrets")
    try:                                                   # and is it safe? (Code security)
        from apps.core.modules import is_enabled
        if is_enabled("codeintel"):
            from django.db import transaction
            from apps.codeintel.tasks import after_push as look_at_code
            transaction.on_commit(lambda: look_at_code.delay(str(repo.pk)))
    except Exception:                                      # noqa: BLE001
        import logging
        logging.getLogger("ehs.forge").exception("code security")
    if repo.mirror_mode == "link" and repo.link_push_auto and who not in ("github", "linked", "mirror"):
        try:                                               # linked and set to push by itself: send it on now
            from django.db import transaction
            from apps.forge.tasks import link_now
            transaction.on_commit(lambda: link_now.delay(repo.pk, True))
        except Exception:                                  # noqa: BLE001 — the 15-minute round sends it anyway
            import logging
            logging.getLogger("ehs.forge").exception("linked push")
    return made


# ------------------------------------------------------------------ running
def _env(job):
    p, repo = job.pipeline, job.pipeline.repo
    env = {"CI": "true", "CI_COMMIT_SHA": p.sha, "CI_COMMIT_SHORT_SHA": p.sha[:8], "CI_COMMIT_REF_NAME": p.ref,
           "CI_COMMIT_MESSAGE": p.message, "CI_PIPELINE_ID": str(p.number), "CI_PIPELINE_SOURCE": p.trigger,
           "CI_JOB_NAME": job.name, "CI_JOB_STAGE": job.stage, "CI_PROJECT_NAME": repo.name,
           "CI_ENVIRONMENT_NAME": job.spec.get("environment", ""), "CI_COMMIT_AUTHOR": p.author}
    secrets, plain = {}, set()
    prot = is_protected(repo, p.ref)
    for s in list(Secret.objects.filter(repo=None)) + list(Secret.objects.filter(repo=repo)):
        if s.protected_only and not prot:
            continue
        if s.path:                                         # a file: run_job puts it in its place
            continue
        secrets[s.name] = decrypt(s.value_enc)
        if s.in_env and not s.note:                        # an ordinary line of the project's .env (DEBUG=1): not masked
            plain.add(secrets[s.name])
    env.update({k: v for k, v in {**p.variables, **job.spec.get("variables", {})}.items() if NAME.match(k)})
    env.update({k: v for k, v in secrets.items() if NAME.match(k)})
    return env, [v for v in secrets.values() if len(v) >= 4 and v not in plain]


def _say(job, text):
    with open(log_path(job), "a") as fh:
        fh.write(text if text.endswith("\n") else text + "\n")


def read_log(job, offset=0, mask=None):
    try:
        with open(log_path(job), "rb") as fh:
            fh.seek(offset)
            raw = fh.read(400000)
    except OSError:
        return "", offset
    text = raw.decode(errors="replace")
    for m in (mask if mask is not None else _env(job)[1]):
        text = text.replace(m, "•••")
    return text, offset + len(raw)


def _canceled(job):
    return bool(cache.get(f"forge:cancel:{job.pipeline_id}"))


def run_job(job):
    """Run one step.  Returns True when it passed."""
    cfg = ForgeSettings.get()
    p, repo, spec = job.pipeline, job.pipeline.repo, job.spec
    job.status, job.started = "running", timezone.now()
    job.save()
    work = data("work") / f"p{p.pk}-j{job.pk}"
    shutil.rmtree(work, ignore_errors=True)
    lp = log_path(job)
    lp.write_text("")
    os.chmod(lp, 0o664)
    code, note = 1, ""
    try:
        if spec.get("backup"):
            from apps.vault.models import Job as VJob
            from apps.vault.services import jobs as vjobs
            vj = VJob.objects.filter(name__iexact=spec["backup"]).first()
            if not vj:
                raise CiError(f"backup: there is no backup job named “{spec['backup']}”.")
            _say(job, f"$ backup “{vj.name}” (a restore point before this step)")
            r = vjobs.run_job(vj, trigger=f"pipeline #{p.number}")
            _say(job, r.log)
            if r.status == "failed":
                raise CiError("the backup failed — the step did not run")
        G.export(repo, p.sha, work)
        from . import leaks
        leaks.put_files(repo, work)
        for earlier in p.jobs.filter(order__lt=job.order, status="success"):
            src = data("artifacts", str(p.pk), str(earlier.pk))
            if earlier.artifacts and src.exists():
                shutil.copytree(src, work, dirs_exist_ok=True, symlinks=True)
        env, _mask = _env(job)
        inside = "/work" if spec.get("image") and spec.get("runs_on") != "windows" else str(work)   # a container: /work
        lines = ["set -e", "cd " + shlex.quote(inside)] + [f"export {k}={shlex.quote(v)}" for k, v in env.items()]
        for cmd in spec["script"]:
            lines += [f"echo {shlex.quote('$ ' + cmd)}", cmd]
        script = work / ".ehs-step.sh"
        script.write_text("\n".join(lines) + "\n")
        os.chmod(script, 0o750)
        timeout = min(spec.get("timeout") or cfg.job_timeout, 6 * 3600)
        network = spec.get("network", True) and cfg.allow_network
        code, note = 0, ""
        if spec.get("runs_on") == "windows":
            from apps.docker.services import pipeline as dp
            code, note = dp.windows_step(job, work, timeout)
        elif spec.get("script") and spec.get("image"):
            from apps.docker.services import pipeline as dp
            code, note = dp.image_step(job, work, script, lp, timeout, network)
        elif spec.get("script"):
            code, note = _execute(job, work, script, lp, timeout, cfg, network)
        if code == 0 and spec.get("deploy") and not _canceled(job):
            from apps.docker.services import pipeline as dp
            code, note = dp.deploy_step(job, work, lp, timeout, network)
        if code == 0 and spec.get("artifacts"):
            dst = data("artifacts", str(p.pk), str(job.pk))
            kept = []
            for pat in spec["artifacts"]:
                for f in sorted(work.glob(pat.rstrip("/"))):
                    rel = f.relative_to(work)
                    if ".." in rel.parts or f.is_symlink():
                        continue
                    (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                    if f.is_dir():
                        shutil.copytree(f, dst / rel, dirs_exist_ok=True, symlinks=True)
                    else:
                        shutil.copy2(f, dst / rel)
                    kept.append(str(rel))
            job.artifacts = kept[:200]
            _say(job, f"Kept {len(kept)} artifact{'s' if len(kept) != 1 else ''}.")
    except (CiError, G.GitError, OSError) as e:
        note = str(e)[:300]
        _say(job, f"ERROR: {note}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    job.exit_code, job.finished, job.note = code, timezone.now(), note
    job.status = "canceled" if _canceled(job) else "success" if code == 0 else "failed"
    job.save()
    if job.status == "success" and spec.get("environment"):
        Deployment.objects.create(repo=repo, environment=spec["environment"], url=spec.get("url", ""), sha=p.sha, ref=p.ref,
                                  pipeline=p, by=p.author)
    return job.status == "success"


def _execute(job, work, script, lp, timeout, cfg, network):
    if settings.DRY_RUN or os.environ.get("EHS_CI_DIRECT"):
        # development / tests: no root agent — run it as this user, in its own process group
        with open(lp, "a") as out:
            proc = subprocess.Popen(["/bin/bash", "-e", str(script)], cwd=work, stdout=out, stderr=subprocess.STDOUT,
                                    env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work)},
                                    start_new_session=True)
            t0 = time.time()
            while proc.poll() is None:
                if time.time() - t0 > timeout or _canceled(job):
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                    return 124, "canceled" if _canceled(job) else f"stopped after {timeout} s"
                time.sleep(0.2)
            return proc.returncode, ""
    from agent.client import AgentError, call
    unit = f"ehs-ci-{job.pk}"
    wrapper = work / ".ehs-run.sh"
    wrapper.write_text(f"/bin/bash -e {shlex.quote(str(script))}; echo $? > {shlex.quote(str(work / '.exit'))}\n")
    try:
        call("forge_job_start", unit=unit, workdir=str(work), script=str(wrapper), log=str(lp), timeout=timeout,
             memory_mb=cfg.memory_mb, cpu=cfg.cpu_percent, network=bool(network))
        t0 = time.time()
        while True:
            time.sleep(1.5)
            st = call("forge_job_status", unit=unit)
            if not st["running"]:
                break
            if _canceled(job) or time.time() - t0 > timeout + 30:
                call("forge_job_stop", unit=unit)
                return 124, "canceled" if _canceled(job) else f"stopped after {timeout} s"
    except AgentError as e:
        return 1, f"runner: {e}"
    try:
        return int((work / ".exit").read_text().strip() or 1), ""
    except (OSError, ValueError):
        return 137, "the step was stopped (time or memory limit)"


def run_pipeline(p):
    """Stage after stage; a failed stage skips the later ones (steps with when: on_failure / always still run)."""
    if not ForgeSettings.get().runner_enabled:
        p.status, p.error = "failed", "The runner is switched off (Code & pipelines › Runner & secrets)."
        p.finished = timezone.now()
        p.save()
        return p
    p.status, p.started = "running", timezone.now()
    p.save()
    failed = False
    for stage in p.stages:
        stage_failed = False
        for job in p.jobs.filter(stage=stage, status="pending"):
            when = job.spec.get("when", "on_success")
            if _canceled(job):
                job.status = "canceled"
            elif when == "manual":
                job.status = "manual" if not failed else "skipped"
            elif (failed and when == "on_success") or (not failed and when == "on_failure"):
                job.status = "skipped"
            else:
                ok = run_job(job)
                if not ok and not job.spec.get("allow_failure"):
                    stage_failed = True
                continue
            job.save()
        failed = failed or stage_failed
    p.status = "canceled" if cache.get(f"forge:cancel:{p.pk}") else "failed" if failed else "success"
    p.finished = timezone.now()
    p.save()
    cache.delete(f"forge:cancel:{p.pk}")
    if failed:
        try:
            from apps.monitoring.services import notify
            notify("warning", "forge", f"Pipeline #{p.number} of {p.repo.name} failed", f"{p.ref}: {p.message}", dedupe_minutes=5)
        except Exception:                                      # noqa: BLE001
            pass
    return p


def play(job):
    """Run a manual step (or run a finished step again)."""
    if job.status == "running":
        raise CiError("It is running already.")
    ok = run_job(job)
    p = job.pipeline
    bad = p.jobs.filter(status="failed").exclude(spec__allow_failure=True).exists()
    p.status = "failed" if bad else "success"
    p.finished = timezone.now()
    p.save()
    return ok


def status_for(repo, sha):
    p = Pipeline.objects.filter(repo=repo, sha=sha).first()
    return p.status if p else None


def cleanup():
    keep = ForgeSettings.get().keep_pipelines
    for repo in Repo.objects.all():
        for p in list(repo.pipelines.all()[keep:]):
            for j in p.jobs.all():
                log_path(j).unlink(missing_ok=True)
            shutil.rmtree(Path(settings.DATA_DIR) / "forge" / "artifacts" / str(p.pk), ignore_errors=True)
            p.delete()
