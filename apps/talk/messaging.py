"""Messages: text, voice notes, pictures and files between numbers on the box and on partner sites.

Messages wait on the box until read (the phone may be off); a message for a partner site is kept here and passed
to the partner's box over the team wire (signed and encrypted), again later if the partner was away."""
import base64
import logging
import mimetypes
import os
import uuid

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .core import allowed, kind_of, normalize
from .models import Message, PartnerRoute, TalkSettings, TalkUser

log = logging.getLogger("ehs.talk")
OK_TYPES = ("image/", "audio/", "video/", "application/pdf", "text/plain", "application/zip",
            "application/vnd.openxmlformats", "application/msword", "application/vnd.ms-")


class SendError(Exception):
    pass


def media_root():
    return os.path.join(str(settings.DATA_DIR), "talk")


def bump(*numbers):
    """Tell the apps polling for these numbers that something new is there."""
    now = timezone.now().timestamp()
    for n in numbers:
        if n:
            cache.set(f"ehs:talk:bump:{n}", now, 3600)


def changed_since(number, ts):
    return (cache.get(f"ehs:talk:bump:{number}") or 0) > ts


def _store(upload, max_mb):
    if upload.size > max_mb * 1024 * 1024:
        raise SendError(f"That file is bigger than {max_mb} MB.")
    mime = (upload.content_type or mimetypes.guess_type(upload.name)[0] or "application/octet-stream").split(";")[0]
    if not mime.startswith(OK_TYPES):
        raise SendError("That kind of file can't be sent here.")
    ext = os.path.splitext(upload.name or "")[1][:8].lower() or (mimetypes.guess_extension(mime) or ".bin")
    sub = timezone.now().strftime("%Y/%m")
    os.makedirs(os.path.join(media_root(), sub), exist_ok=True)
    rel = f"{sub}/{uuid.uuid4().hex}{ext}"
    with open(os.path.join(media_root(), rel), "wb") as f:
        for chunk in upload.chunks():
            f.write(chunk)
    return rel, mime, upload.size


def _store_bytes(data, mime, name="file"):
    ext = os.path.splitext(name)[1][:8].lower() or (mimetypes.guess_extension(mime) or ".bin")
    sub = timezone.now().strftime("%Y/%m")
    os.makedirs(os.path.join(media_root(), sub), exist_ok=True)
    rel = f"{sub}/{uuid.uuid4().hex}{ext}"
    with open(os.path.join(media_root(), rel), "wb") as f:
        f.write(data)
    return rel


def send(me, to_raw, text="", kind="text", upload=None, seconds=0, as_support=False):
    """Send from a person (or from the support line, for staff) → the Message."""
    st = TalkSettings.get()
    to = normalize(to_raw, st)
    k = kind_of(to, st)
    text = (text or "").strip()[:4000]
    if kind not in ("text", "voice", "image", "file"):
        kind = "text"
    if not text and upload is None:
        raise SendError("Nothing to send.")
    if as_support:
        if not (me.kind == "staff" or me.support):
            raise SendError("Only staff answer for the support line.")
        sender, name = st.SUPPORT, st.support_name
    else:
        sender, name = me.number, me.name
        if not allowed(me.access(st), k if k != "outside" else None):
            if k == "outside":
                raise SendError("Messages go to numbers on the Wi-Fi and partner sites, not to phone numbers.")
            if me.access(st) == "support" and k is not None:
                raise SendError(f"Your plan lets you reach {st.support_name} only.")
            raise SendError("That number can't be reached from your plan." if k else "There is no such number here.")
    if k == "local":
        dest = TalkUser.objects.filter(number=to).first()
        if dest is None or not dest.enabled:
            raise SendError("There is no such number here.")
    elif k in ("echo", "outside", None):
        raise SendError("There is no such number here." if k is None else "That number takes calls only.")
    f = mime = ""
    size = 0
    if upload is not None:
        f, mime, size = _store(upload, st.max_file_mb)
        if kind == "text":
            kind = "image" if mime.startswith("image/") else "voice" if mime.startswith("audio/") else "file"
    m = Message.objects.create(sender=sender, sender_name=name[:60], to=to, kind=kind, text=text, file=f, mime=mime,
                               size=size, seconds=max(0, min(3600, int(seconds or 0))),
                               remote=to[:2] if k == "partner" else "")
    if k == "partner":
        relay(m)
    bump(to, sender)
    if me and as_support:
        bump(me.number)
    return m


def relay(m):
    """Pass a message to the partner site it is for (now, or at the next try)."""
    from apps.team import wire
    route = PartnerRoute.objects.filter(site_code=m.remote, ok=True).select_related("peer").first()
    if route is None:
        Message.objects.filter(pk=m.pk).update(tries=m.tries + 1)
        return False
    st = TalkSettings.get()
    payload = {"sender": f"{st.site_code}{m.sender}", "name": m.sender_name, "to": m.to[2:], "kind": m.kind,
               "text": m.text, "seconds": m.seconds, "id": str(m.pk), "at": m.created.isoformat()}
    if m.file:
        try:
            with open(os.path.join(media_root(), m.file), "rb") as fh:
                payload["file"] = base64.b64encode(fh.read()).decode()
            payload["mime"], payload["name_file"] = m.mime, os.path.basename(m.file)
        except OSError:
            pass
    try:
        out = wire.call(route.peer, "talk/msg", payload, timeout=(3, 30))
    except wire.WireError as e:
        log.info("talk: message for site %s waits: %s", m.remote, e)
        Message.objects.filter(pk=m.pk).update(tries=m.tries + 1)
        return False
    ok = bool((out or {}).get("ok"))
    Message.objects.filter(pk=m.pk).update(relayed=ok, tries=m.tries + 1)
    return ok


def receive_remote(route, data):
    """A message from a partner site for a number here."""
    st = TalkSettings.get()
    to = normalize(str(data.get("to", "")), st)
    sender = str(data.get("sender", ""))
    if not (to and len(to) in (3, 4) and sender.isdigit() and sender[:2] == route.site_code):
        return {"ok": False, "error": "bad address"}
    if to != st.SUPPORT and not TalkUser.objects.filter(number=to, enabled=True).exists():
        return {"ok": False, "error": "no such number"}
    if Message.objects.filter(sender=sender[:8], to=to, text=data.get("text", "")[:4000],
                              created__gte=timezone.now() - timezone.timedelta(minutes=10),
                              remote=route.site_code).exists() and not data.get("file"):
        return {"ok": True, "duplicate": True}
    f = mime = ""
    size = 0
    if data.get("file"):
        raw = base64.b64decode(data["file"])
        if len(raw) > st.max_file_mb * 1024 * 1024:
            return {"ok": False, "error": "too big"}
        mime = str(data.get("mime") or "application/octet-stream")[:80]
        if not mime.startswith(OK_TYPES):
            return {"ok": False, "error": "file type"}
        f, size = _store_bytes(raw, mime, str(data.get("name_file") or "file")), len(raw)
    kind = data.get("kind") if data.get("kind") in ("text", "voice", "image", "file") else "text"
    Message.objects.create(sender=sender[:8], sender_name=str(data.get("name", ""))[:60], to=to, kind=kind,
                           text=str(data.get("text", ""))[:4000], file=f, mime=mime, size=size,
                           seconds=int(data.get("seconds") or 0), remote=route.site_code, relayed=True)
    bump(to)
    return {"ok": True}


def retry_waiting(limit=200):
    n = 0
    for m in Message.objects.filter(relayed=False).exclude(remote="").filter(
            tries__lt=50, created__gte=timezone.now() - timezone.timedelta(days=7))[:limit]:
        n += 1 if relay(m) else 0
    return n


# ------------------------------------------------------------------ reading
def names():
    return dict(TalkUser.objects.values_list("number", "name"))


def as_dict(m, me_numbers, known=None):
    known = known or {}
    mine = m.sender in me_numbers
    other = m.to if mine else m.sender
    return {"id": str(m.pk), "from": m.sender, "from_name": m.sender_name or known.get(m.sender, ""), "to": m.to,
            "mine": mine, "with": other, "kind": m.kind, "text": m.text,
            "file": f"/talk/api/file/{m.pk}" if m.file else "", "mime": m.mime, "size": m.size,
            "seconds": m.seconds, "at": m.created.isoformat(), "read": bool(m.read_at),
            "sent": (not m.remote) or m.relayed or not mine}


def _mine(me):
    out = [me.number]
    if me.support or me.kind == "staff":
        out.append(TalkSettings.get().SUPPORT)
    return out


def chats(me, limit=3000):
    """One row per person this number talks with: the last message, how many are unread."""
    from django.db.models import Q
    st = TalkSettings.get()
    numbers = _mine(me)
    rows = {}
    known = names()
    qs = Message.objects.filter(Q(sender__in=numbers) | Q(to__in=numbers)).order_by("-created")[:limit]
    for m in qs:
        mine = m.sender in numbers
        other = m.to if mine else m.sender
        via = m.sender if mine else m.to                    # which of my numbers: me, or the support line
        key = (via if via == st.SUPPORT else me.number, other)
        r = rows.get(key)
        if r is None:
            r = rows[key] = {"with": other, "name": known.get(other) or ("" if mine else m.sender_name),
                             "support": key[0] == st.SUPPORT and other != st.SUPPORT, "last": as_dict(m, numbers, known),
                             "unread": 0}
        if not r["name"] and not mine and m.sender_name:
            r["name"] = m.sender_name
        if not mine and m.read_at is None:
            r["unread"] += 1
    for r in rows.values():
        if r["with"] == st.SUPPORT:
            r["name"] = st.support_name
        r["partner"] = len(r["with"]) in (5, 6)
    return sorted(rows.values(), key=lambda r: r["last"]["at"], reverse=True)


def thread(me, other, after=None, before=None, limit=80, as_support=False):
    from django.db.models import Q
    st = TalkSettings.get()
    mine = st.SUPPORT if (as_support and (me.support or me.kind == "staff")) else me.number
    other = normalize(other, st) or other
    qs = Message.objects.filter(Q(sender=mine, to=other) | Q(sender=other, to=mine))
    if after:
        qs = qs.filter(created__gt=after)
    if before:
        qs = qs.filter(created__lt=before)
    items = list(qs.order_by("-created")[:limit])[::-1]
    known = names()
    return [as_dict(m, [mine], known) for m in items]


def mark_read(me, other, as_support=False):
    st = TalkSettings.get()
    mine = st.SUPPORT if (as_support and (me.support or me.kind == "staff")) else me.number
    n = Message.objects.filter(sender=normalize(other, st) or other, to=mine, read_at__isnull=True).update(
        read_at=timezone.now())
    if n:
        bump(other)
    return n


def broadcast(me, text, to="online"):
    """Staff: one message from the support line to every customer online now (or every customer)."""
    from apps.hotspot.models import Session
    if not (me.kind == "staff"):
        raise SendError("Only staff can send to everyone.")
    qs = TalkUser.objects.filter(enabled=True, kind__in=("member", "voucher", "guest"))
    if to == "online":
        live = Session.objects.filter(status="active")
        qs = qs.filter(Q_online(live))
    st = TalkSettings.get()
    n = 0
    for u in qs:
        Message.objects.create(sender=st.SUPPORT, sender_name=st.support_name, to=u.number, kind="text",
                               text=text[:4000])
        bump(u.number)
        n += 1
    return n


def Q_online(live):
    from django.db.models import Q
    return (Q(member__in=live.exclude(member__isnull=True).values("member"))
            | Q(voucher__in=live.exclude(voucher__isnull=True).values("voucher"))
            | Q(mac__in=[m.lower() for m in live.values_list("mac", flat=True)]))


def prune():
    st = TalkSettings.get()
    cut = timezone.now() - timezone.timedelta(days=max(1, st.keep_days))
    gone = 0
    for m in Message.objects.filter(created__lt=cut).exclude(file="").only("file"):
        try:
            os.remove(os.path.join(media_root(), m.file))
        except OSError:
            pass
    gone = Message.objects.filter(created__lt=cut).delete()[0]
    return gone
