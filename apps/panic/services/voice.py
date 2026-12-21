"""Voice notes: recorded on a phone, played on every phone, gone from the box after 24 hours.

Phones record in different formats (Android Chrome: WebM/Opus, iPhone: MP4/AAC, a phone's own recorder: AMR or
3GP). Every note is turned into one small MP3 (mono, 32 kbit/s) that every phone can play; the recording itself is
not kept. After 24 hours the note, its file and its copies in the EHS Talk app are deleted — the cleaning job runs
every 10 minutes even if the module is switched off, and a note past its time is never served.
"""
import datetime
import logging
import os
import re
import shutil
import subprocess
import uuid

from django.conf import settings as dj
from django.utils import timezone

from ..models import Alert, VoiceNote
from .core import SosError, pulse, settings

log = logging.getLogger("ehs.panic")
OK = ("audio/", "video/webm", "video/mp4", "video/3gpp", "video/ogg", "application/ogg")
EXT = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/aac": ".aac",
       "audio/mpeg": ".mp3", "audio/amr": ".amr", "audio/3gpp": ".3gp", "video/3gpp": ".3gp", "audio/wav": ".wav",
       "audio/x-wav": ".wav", "video/webm": ".webm", "video/mp4": ".mp4", "audio/flac": ".flac"}
MAX_BYTES = 12 * 1024 * 1024


def folder():
    d = os.path.join(str(dj.DATA_DIR), "sos", "voice")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def path_of(v):
    return os.path.join(folder(), os.path.basename(v.file))


def _seconds(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return max(1, int(round(float(out))))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def _to_mp3(src, dst, limit):
    """→ True when ffmpeg made the MP3 (cut at ``limit`` seconds)."""
    if not shutil.which("ffmpeg"):
        return False
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-vn",
                            "-ac", "1", "-ar", "22050", "-b:a", "32k", "-t", str(int(limit) + 1), "-f", "mp3", dst],
                           capture_output=True, timeout=90)
        return r.returncode == 0 and os.path.getsize(dst) > 200
    except (OSError, subprocess.SubprocessError):
        return False


def store(upload, *, device=None, user=None, alert=None, seconds=0, only_network=False):
    """A recording from a phone (or the staff) → the VoiceNote, sent to everyone."""
    s = settings()
    if device is not None and device.blocked:
        raise SosError("This phone may not send here.")
    size = getattr(upload, "size", 0) or 0
    if size > MAX_BYTES:
        raise SosError("That recording is too long for a voice note.")
    if size < 200:
        raise SosError("The recording is empty — hold the button while you speak.")
    mime = (getattr(upload, "content_type", "") or "").split(";")[0].strip().lower()
    name = getattr(upload, "name", "") or ""
    if not mime.startswith(OK) and not re.search(r"\.(webm|ogg|opus|m4a|mp4|aac|mp3|amr|3gp|3gpp|wav|flac)$", name, re.I):
        raise SosError("That is not a sound recording.")
    if device is not None:
        recent = VoiceNote.objects.filter(device=device, created__gte=timezone.now() - datetime.timedelta(minutes=10))
        if recent.count() >= 10:
            raise SosError("You sent many voice notes in the last minutes — wait a little.")
    uid = uuid.uuid4().hex
    ext = EXT.get(mime) or (os.path.splitext(name)[1].lower()[:6] or ".bin")
    raw = os.path.join(folder(), f"{uid}.in{ext}")
    with open(raw, "wb") as fh:
        for chunk in upload.chunks():
            fh.write(chunk)
    os.chmod(raw, 0o600)
    mp3 = os.path.join(folder(), f"{uid}.mp3")
    if _to_mp3(raw, mp3, s.voice_seconds):
        os.remove(raw)
        final, mime = mp3, "audio/mpeg"
    else:                                                  # no ffmpeg (or it could not read it): as recorded
        final = os.path.join(folder(), f"{uid}{ext}")
        os.replace(raw, final)
        mime = mime if mime.startswith("audio/") else "audio/webm"
    os.chmod(final, 0o600)
    secs = _seconds(final) or max(0, min(int(float(seconds or 0)), 3600))
    if alert is not None and not isinstance(alert, Alert):
        from django.core.exceptions import ValidationError
        try:
            alert = Alert.objects.filter(pk=alert).first()
        except (ValueError, ValidationError):
            alert = None
    if device is not None:
        sender = device.label()
        net_id, net_name = device.network_id, device.network_name
    else:
        sender = (user.get_full_name() or user.get_username()) if user is not None else "Staff"
        net_id, net_name = (alert.network_id, alert.network_name) if alert is not None and alert.only_network else (None, "")
    v = VoiceNote.objects.create(alert=alert, device=device, by=user if getattr(user, "pk", None) else None,
                                 sender=f"{sender} (staff)" if device is None and user is not None else sender,
                                 network_id=net_id, network_name=net_name,
                                 only_network=bool(only_network or (alert is not None and alert.only_network)),
                                 file=os.path.basename(final), mime=mime, seconds=min(secs, 3600),
                                 size=os.path.getsize(final))
    pulse(bump=True)                                       # every phone fetches it now
    from .. import tasks
    from .core import _later
    _later(tasks.voice_to_talk, str(v.pk))
    return v


def purge():
    """Voice notes older than 24 hours: the file, the copies in EHS Talk, the row. Also old alerts and phones."""
    from .reach import talk_delete
    now = timezone.now()
    gone = 0
    for v in VoiceNote.objects.filter(expires_at__lte=now):
        try:
            os.remove(path_of(v))
        except FileNotFoundError:
            pass
        except OSError:
            log.exception("sos voice delete %s", v.file)
            continue
        talk_delete(v.talk_ids, files=True)
        v.delete()
        gone += 1
    # files a crash left behind without a row, older than a day
    known = set(VoiceNote.objects.values_list("file", flat=True))
    try:
        for n in os.listdir(folder()):
            p = os.path.join(folder(), n)
            if n not in known and os.path.getmtime(p) < (now - datetime.timedelta(hours=24)).timestamp():
                os.remove(p)
                gone += 1
    except OSError:
        pass
    s = settings()
    day = now - datetime.timedelta(hours=24)
    spots = Alert.objects.filter(created__lt=day, spot_cleared=False)
    n_spots = spots.update(lat=None, lon=None, accuracy=None, phone="", spot_cleared=True)
    for a in Alert.objects.filter(created__lt=now - datetime.timedelta(days=max(1, s.keep_days))):
        talk_delete(a.talk_ids)
        a.delete()
    from ..models import SosDevice
    SosDevice.objects.filter(last_seen__lt=now - datetime.timedelta(days=90), responder=False).delete()
    return {"voice": gone, "spots": n_spots}
