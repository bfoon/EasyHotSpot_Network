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


@shared_task
def housekeeping():
    """Hourly: empty old trash, drop abandoned uploads, check the drives, keep a year of activity."""
    import datetime
    from django.utils import timezone
    from .models import Drive, FileEvent, FilesSettings
    from .services import drives, ops
    out = {"purged": ops.purge_old(FilesSettings.get().trash_days), "stale_uploads": ops.stale_uploads()}
    for d in Drive.objects.exclude(status="retired"):
        drives.check(d)
    FileEvent.objects.filter(at__lt=timezone.now() - datetime.timedelta(days=366)).delete()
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
