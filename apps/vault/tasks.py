"""Background work of the vault.  Backups may run for hours: these tasks lift the usual 30-minute limit."""
import datetime

from celery import shared_task
from django.utils import timezone

LONG = {"time_limit": 24 * 3600, "soft_time_limit": 24 * 3600 - 60}


def _run(run_id):
    from .models import Run
    r = Run.objects.filter(pk=run_id).first() if run_id else None
    if r:
        r.status, r.started = "running", timezone.now()
        r.save(update_fields=["status", "started"])
    return r


@shared_task(**LONG)
def run_job_task(job_id, mode="auto", run_id=None, trigger="manual"):
    from .models import Job
    from .services import jobs
    job = Job.objects.select_related("destination", "machine").get(pk=job_id)
    run = _run(run_id)
    try:
        return jobs.run_job(job, mode, trigger=trigger, run=run).status
    except jobs.Busy as e:
        if run:
            run.finish("failed", str(e))
        return "busy"


@shared_task(**LONG)
def check_task(dest_id, read=None, run_id=None):
    from .models import Destination
    from .services import jobs
    run = _run(run_id)
    try:
        return jobs.check(Destination.objects.get(pk=dest_id), read, run=run, trigger="manual" if run else "schedule").status
    except jobs.Busy as e:
        if run:
            run.finish("failed", str(e))
        return "busy"


@shared_task(**LONG)
def prune_task(dest_id, run_id=None):
    from .models import Destination
    from .services import jobs
    run = _run(run_id)
    try:
        return jobs.prune(Destination.objects.get(pk=dest_id), run=run, trigger="manual" if run else "schedule").status
    except jobs.Busy as e:
        if run:
            run.finish("failed", str(e))
        return "busy"


@shared_task(**LONG)
def restore_task(dest_id, sid, paths, mode, folder, run_id=None):
    from .models import Destination
    from .services import jobs
    return jobs.restore(Destination.objects.get(pk=dest_id), sid, paths, mode, folder, run=_run(run_id)).status


@shared_task
def minute():
    """Start what is due; notice a removable disk that came back; give up on runs that died with a restart."""
    from .models import Destination, Job, Run
    from .services import dest as D
    from .services import jobs
    now = timezone.now()
    Run.objects.filter(status__in=("running", "queued"), started__lt=now - datetime.timedelta(hours=26)) \
        .update(status="failed", ended=now)
    started = []
    for d in Destination.objects.filter(removable=True):
        was = d.status
        D.refresh(d)
        if was != "ok" and d.status == "ok":                  # the disk was plugged in
            for j in Job.objects.filter(destination=d, enabled=True):
                if j.schedule.get("on_connect") or (j.next_run and j.next_run <= now):
                    run_job_task.delay(j.pk, "auto", None, "plugged in")
                    started.append(j.pk)
    for j in jobs.due_jobs(now):
        if j.pk in started or j.destination.status != "ok" and j.destination.removable:
            continue
        Job.objects.filter(pk=j.pk).update(next_run=jobs.next_run(j.schedule, now))
        run_job_task.delay(j.pk, "auto", None, "schedule")
        started.append(j.pk)
    return {"started": started}


@shared_task(**LONG)
def nightly():
    """Read part of every repository back, give deleted snapshots' room back, try a restore once a week, and
    say so when a job has been without a good backup for too long."""
    from .models import Destination, VaultSettings
    from .services import jobs
    s = VaultSettings.get()
    out = {}
    for d in Destination.objects.filter(status="ok"):
        try:
            if not d.mirror_of_id:
                jobs.prune(d)
            out[d.name] = jobs.check(d).status
        except jobs.Busy:
            out[d.name] = "busy"
    if s.drill_weekly and timezone.localtime().weekday() == 6:
        jobs.drill()
    r = jobs.readiness()
    if r["late"]:
        from .models import Job
        names = ", ".join(Job.objects.filter(pk__in=r["late"]).values_list("name", flat=True)[:6])
        jobs.alert("warning", "Backups are late or failing", f"No good backup lately for: {names}.", dedupe=20 * 60)
    return out
