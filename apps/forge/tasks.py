import datetime

from celery import shared_task
from django.utils import timezone


@shared_task(time_limit=8 * 3600, soft_time_limit=8 * 3600 - 60)
def run_pipeline(pipeline_id):
    from .models import Pipeline
    from .services import ci
    p = Pipeline.objects.select_related("repo").filter(pk=pipeline_id).first()
    return ci.run_pipeline(p).status if p and p.status == "pending" else None


@shared_task(time_limit=8 * 3600, soft_time_limit=8 * 3600 - 60)
def play_job(job_id):
    from .models import PJob
    from .services import ci
    return ci.play(PJob.objects.select_related("pipeline", "pipeline__repo").get(pk=job_id))


@shared_task
def minute():
    """Scheduled pipelines, mirrors (every 15 minutes), stuck pipelines, old logs."""
    from apps.devices.models import decrypt
    from apps.vault.services.jobs import next_run
    from .models import Pipeline, Repo, Schedule
    from .services import ci, git
    now = timezone.now()
    for s in Schedule.objects.filter(enabled=True).select_related("repo"):
        if s.next_run is None:
            s.next_run = next_run(s.schedule, now)
            s.save(update_fields=["next_run"])
        elif s.next_run <= now:
            s.next_run = next_run(s.schedule, now)
            s.save(update_fields=["next_run"])
            ci.create(s.repo, s.ref, trigger="schedule", variables=s.variables)
    Pipeline.objects.filter(status__in=("pending", "running"), created__lt=now - datetime.timedelta(hours=10)) \
        .update(status="failed", error="It never finished (the box restarted?)", finished=now)
    if now.minute % 15 == 0:
        for r in Repo.objects.exclude(mirror_mode="none").exclude(mirror_url=""):
            if r.mirror_mode == "link":
                link_sync(r, push=r.link_push_auto)
                continue
            try:
                before = git.refs(r)
                git.mirror(r, r.mirror_url, r.mirror_mode, decrypt(r.mirror_secret_enc))
                r.mirror_note, r.mirrored = "", now
                if r.mirror_mode == "pull":
                    ci.after_push(r, before, git.refs(r), "mirror")
            except git.GitError as e:
                r.mirror_note = str(e)[:300]
            r.save(update_fields=["mirror_note", "mirrored"])
    if now.hour == 3 and now.minute == 40:
        ci.cleanup()


def link_sync(r, push=False, branches=None):
    """A linked repo (GitHub and the like): its changes in, pipelines and web apps for what moved; then, when asked
    (or set to do it by itself), work done here out. Never forced, never deleting. → {"pulled": {}, "pushed": {}}"""
    from apps.devices.models import decrypt
    from .services import ci, git
    secret = decrypt(r.mirror_secret_enc) if r.mirror_secret_enc else ""
    out = {"pulled": {}, "pushed": {}}
    try:
        before = git.refs(r)
        out["pulled"] = git.link_pull(r, r.mirror_url, secret, known=r.link_state, keep=(r.default_branch,))
        after = git.refs(r)
        if after != before:
            ci.after_push(r, before, after, "github" if "github.com" in r.mirror_url else "linked")
        if push and secret:
            out["pushed"] = git.link_push(r, r.mirror_url, secret, branches, known=r.link_state)
        r.link_state = git.link_state(r, r.link_state)
        bad = [f"{b}: {v}" for b, v in out["pushed"].items() if v.startswith("refused")]
        both = [b for b, v in r.link_state.items() if v == "diverged"]
        r.mirror_note = ("; ".join(bad) or (f"Changed on both sides — merge first: {', '.join(both)}" if both else ""))[:300]
        r.mirrored = timezone.now()
    except git.GitError as e:
        r.mirror_note = str(e)[:300]
    r.save(update_fields=["mirror_note", "mirrored", "link_state"])
    out["note"] = r.mirror_note
    return out


@shared_task
def link_now(repo_id, push=False):
    from .models import Repo
    r = Repo.objects.filter(pk=repo_id, mirror_mode="link").first()
    return link_sync(r, push=push) if r else None


@shared_task
def ssh_keys_sync():
    """Once a day: the Git SSH key file again, without the keys of people who left or lost the role."""
    from .services import sshgit
    return sshgit.sync()
