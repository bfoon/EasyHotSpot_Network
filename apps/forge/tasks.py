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
    new = Repo.objects.filter(is_config=False, leaks={}).exclude(last_push=None, mirror_url="").order_by("created").first()
    if new is not None:                                        # one a minute: projects the box never looked at for passwords
        look_for_leaks.delay(str(new.pk))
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
        from .services import secretpurge
        secretpurge.cleanup()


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
            from .services import leaks
            held = {}
            for b, v in git.link_state(r, r.link_state).items():
                if v in ("ahead", "new") and (not branches or b in branches):
                    why = leaks.holds(r, b)
                    if why:
                        held[b] = why
            go = [b for b in git.refs(r)["heads"] if b not in held and (not branches or b in branches)]
            if go:
                out["pushed"] = git.link_push(r, r.mirror_url, secret, go if held or branches else None, known=r.link_state)
            out["pushed"].update({b: f"held back: {why}" for b, why in held.items()})
        r.link_state = git.link_state(r, r.link_state)
        bad = [f"{b}: {v}" for b, v in out["pushed"].items() if v.startswith(("refused", "held"))]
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


@shared_task(soft_time_limit=1800, time_limit=1860)
def look_for_leaks(repo_id, history=False):
    """After a push, or when asked: passwords and keys in the code."""
    from .models import Repo
    from .services import git, leaks
    r = Repo.objects.filter(pk=repo_id, is_config=False).first()
    if r is None or leaks.busy(r):
        return None
    try:
        return len(leaks.look(r, history=history, alert=True)["rows"])
    except (git.GitError, leaks.LeakError) as e:
        import logging
        logging.getLogger("ehs.forge").warning("secrets of %s: %s", r.name, e)
        return None


@shared_task(soft_time_limit=1800, time_limit=1860)
def look_now(repo_id):
    from .models import Repo
    from .services import leaks
    r = Repo.objects.filter(pk=repo_id, is_config=False).first()
    return leaks.look_now(r) if r else None


@shared_task(soft_time_limit=4 * 3600, time_limit=4 * 3600 + 60)
def move_secrets(repo_id, ids, by="", email=""):
    from .models import Repo
    from .services import leaks
    r = Repo.objects.filter(pk=repo_id).first()
    return leaks.fix(r, ids, by, email) if r else None


@shared_task(soft_time_limit=4 * 3600, time_limit=4 * 3600 + 60)
def clean_history(repo_id, by=""):
    from .models import Repo
    from .services import secretpurge
    r = Repo.objects.filter(pk=repo_id).first()
    return secretpurge.purge(r, by) if r else None


@shared_task
def ssh_keys_sync():
    """Once a day: the Git SSH key file again, without the keys of people who left or lost the role."""
    from .services import sshgit
    return sshgit.sync()


@shared_task
def workspaces_rest():
    """A project's terminal nobody has open rests: its containers stop, its files stay."""
    from .services import terminal
    terminal.rest()
