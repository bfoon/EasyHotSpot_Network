from celery import shared_task


@shared_task
def make_previews(blob_id):
    from .media import apply_blob_meta, build_previews
    from .models import Blob, File
    b = Blob.objects.filter(pk=blob_id).select_related("drive").first()
    if b is None or b.preview:
        return None
    f = File.objects.filter(blob=b).first()
    build_previews(b, f.name if f else "file")
    for f in File.objects.filter(blob=b):
        apply_blob_meta(f, b)
        f.save(update_fields=["width", "height", "duration", "taken_at", "meta"])
    return b.preview


@shared_task
def finish_upload(upload_id):
    from .models import Upload
    from .services.ops import finish_upload as fin
    up = Upload.objects.filter(pk=upload_id).select_related("drive", "folder", "replace", "backup").first()
    if up and up.state in ("open", "processing"):
        fin(up)


def missing_previews(most=200):
    """Photos and films whose preview never got made, because something broke that day: once more, each at most once a week."""
    import datetime
    from django.core.cache import cache
    from django.utils import timezone
    from .models import File
    n = 0
    old = timezone.now() - datetime.timedelta(minutes=30)
    for pk in File.objects.filter(kind__in=("image", "video"), blob__preview="", trashed_at=None, blob__created__lt=old).order_by().values_list("blob_id", flat=True).distinct()[:5000]:
        if cache.add(f"files:preview-again:{pk}", 1, 7 * 86400):
            make_previews.delay(str(pk))
            n += 1
            if n >= most:
                break
    return n


@shared_task
def housekeeping():
    """Hourly: make previews that are missing, empty old trash, drop abandoned uploads, check the drives, keep a year of activity."""
    import datetime
    from django.utils import timezone
    from .models import Drive, FileEvent, FileJob, FilesSettings, LinkVisit
    from .services import drives, ops
    out = {"purged": ops.purge_old(FilesSettings.get().trash_days), "stale_uploads": ops.stale_uploads(), "previews": missing_previews()}
    for d in Drive.objects.exclude(status="retired"):
        drives.check(d)
    FileEvent.objects.filter(at__lt=timezone.now() - datetime.timedelta(days=366)).delete()
    LinkVisit.objects.filter(at__lt=timezone.now() - datetime.timedelta(days=366)).delete()
    FileJob.objects.filter(updated__lt=timezone.now() - datetime.timedelta(days=7)).delete()
    FileJob.objects.filter(state__in=("waiting", "running"), updated__lt=timezone.now() - datetime.timedelta(hours=6)) \
        .update(state="failed", message="The box was restarted while this was running. Start it again.")
    return out


@shared_task
def daily():
    from .services import drives
    drives.snapshot_all()


@shared_task
def move_folder(folder_id, drive_id):
    from .models import Drive, Folder
    from .services import drives
    return drives.move_folder_to(Folder.objects.get(pk=folder_id), Drive.objects.get(pk=drive_id))


@shared_task
def evacuate(drive_id):
    from .models import Drive
    from .services import drives
    return drives.evacuate(Drive.objects.get(pk=drive_id))


@shared_task
def run_tool(job_id):
    from .services import jobs
    jobs.run(job_id)


@shared_task
def link_opened(visitor_id):
    """Tell the sender that a new device opened their link (only when they asked to hear about it)."""
    from django.utils import timezone
    from apps.core.services import mail
    from .models import LinkVisitor
    v = LinkVisitor.objects.filter(pk=visitor_id).select_related("link__file", "link__folder", "link__created_by").first()
    if v is None or not (v.link.created_by and v.link.created_by.email):
        return None
    x = v.link
    what = (x.file or x.folder).name
    device = " · ".join(t for t in (v.hostname, v.browser, v.os) if t) or "a device"
    return mail.send(v.link.created_by.email, f"Your link was opened: {what}",
                     f"“{what}” was opened from a new device.\n\n"
                     + (f"Sent to: {x.recipient}\n" if x.recipient else "") + (f"Your note: {x.label}\n" if x.label else "")
                     + f"Device: {device}\nAddress: {v.ip or 'not known'}\nWhen: {timezone.localtime(v.created):%d %b %Y, %H:%M}\n\n"
                     "See every device, block one or stop the link: Files › Share links.")[0]
