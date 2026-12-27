import datetime

from celery import shared_task
from django.db import transaction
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


def link_sync(r, push=False, branches=None, anyway=False, fix=True):
    """A linked repo (GitHub and the like): its changes in, pipelines and web apps for what moved; then, when asked
    (or set to do it by itself), work done here out. Never forced, never deleting. → {"pulled": {}, "pushed": {}}
    A password GitHub does not have yet is held back, and Repo.on_secret says what then. anyway: push it this once.
    fix: may start the fixing (not from the fixing itself)."""
    from apps.devices.models import decrypt
    from .services import ci, git
    secret = decrypt(r.mirror_secret_enc) if r.mirror_secret_enc else ""
    out = {"pulled": {}, "pushed": {}}
    fixing = ""
    try:
        before = git.refs(r)
        out["pulled"] = git.link_pull(r, r.mirror_url, secret, known=r.link_state, keep=(r.default_branch,))
        after = git.refs(r)
        if after != before:
            ci.after_push(r, before, after, "github" if "github.com" in r.mirror_url else "linked")
        if push and secret:
            from .services import leaks
            held, rows = {}, {}
            for b, v in git.link_state(r, r.link_state).items():
                if v in ("ahead", "new") and (not branches or b in branches) and not anyway and r.on_secret != "push":
                    found = leaks.held_rows(leaks.on_the_way(r, b))
                    if found:
                        held[b], rows[b] = leaks.reason(found), found
            go = [b for b in git.refs(r)["heads"] if b not in held and (not branches or b in branches)]
            if go:
                out["pushed"] = git.link_push(r, r.mirror_url, secret, go if held or branches else None, known=r.link_state)
            r.held = {**{b: x for b, x in (r.held or {}).items() if branches and b not in branches}, **rows}
            fixing = _fix_held(r) if rows and fix and r.on_secret == "fix" else ""
            out["pushed"].update({b: ("the box takes a password out of it, then pushes: " if fixing else "held back: ") + why for b, why in held.items()})
            if rows and not fixing and r.on_secret in ("ask", "fix"):
                _ask_about(r, rows, held)
        r.link_state = git.link_state(r, r.link_state)
        bad = [f"{b}: {v}" for b, v in out["pushed"].items() if v.startswith(("refused", "held"))]
        both = [b for b, v in r.link_state.items() if v == "diverged"]
        r.mirror_note = ("; ".join(bad) or (f"Changed on both sides — merge first: {', '.join(both)}" if both else ""))[:300]
        r.mirrored = timezone.now()
    except git.GitError as e:
        r.mirror_note = str(e)[:300]
    r.save(update_fields=["mirror_note", "mirrored", "link_state", "held"])
    if fixing == "go":                                           # after what it fixes was saved
        transaction.on_commit(lambda: release_held.delay(str(r.pk), "EasyHotSpot"))
    out["note"] = r.mirror_note
    return out


def _at(r, rows):
    from .services import git
    heads = git.refs(r)["heads"]
    return {b: heads.get(b) for b in rows}


def _fix_held(r):
    """May the box fix it by itself now? Once for the same commits: what it could not fix waits for a person."""
    from django.core.cache import cache
    from .services import leaks
    key, at = f"forge:autofix:{r.pk}", _at(r, r.held)
    if leaks.busy(r):
        return "wait"                                    # the next round, in 15 minutes
    if cache.get(key) == at:
        return ""
    cache.set(key, at, 30 * 86400)
    leaks.Steps(r, "Fixing what holds back the push")
    return "go"


def _ask_about(r, rows, why):
    """Tell the people who look after the box, once for the same commits."""
    from django.core.cache import cache
    key, at = f"forge:heldsaid:{r.pk}", _at(r, rows)
    if cache.get(key) == at:
        return
    cache.set(key, at, 30 * 86400)
    try:
        from apps.monitoring.services import notify
        notify("warning", "forge", f"A push of {r.name} to GitHub waits for you",
               f"{next(iter(why.values()))}. Code & pipelines › {r.name}: fix it, or push it as it is.", dedupe_minutes=30)
    except Exception:                                    # noqa: BLE001 — never in the way of the push of the others
        import logging
        logging.getLogger("ehs.forge").exception("notify")


@shared_task(soft_time_limit=4 * 3600, time_limit=4 * 3600 + 60)
def release_held(repo_id, by="", email=""):
    """Fix what holds back a push, then push."""
    from .models import Repo
    from .services import leaks
    r = Repo.objects.filter(pk=repo_id, mirror_mode="link").first()
    if r is None:
        return None
    try:
        return leaks.release(r, by, email)
    except Exception as e:                               # noqa: BLE001 — the page must not wait for ever
        leaks.Steps(r, "Fixing what holds back the push").end(False, f"{type(e).__name__}: {str(e)[:200]}")
        raise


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
        if r.held:                                       # changed since? then it holds back nothing, or something else
            heads = git.refs(r)["heads"]
            now = {b: x for b in r.held if b in heads and (x := leaks.held_rows(leaks.on_the_way(r, b)))}
            Repo.objects.filter(pk=r.pk).update(held=now)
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
