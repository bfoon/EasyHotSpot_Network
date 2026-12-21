"""Beyond the emergency app: the EHS Talk app, the admins' alerts, partner sites.

* **EHS Talk** (when the module is on): every Talk user seen in the last day gets the alert — and each voice note — in
  the Support chat of their app or browser, with its sound; their answers reach the staff who answer support. The
  copies of voice notes are deleted with the note after 24 hours.
* **Admins**: Monitoring's channels (e-mail, Telegram, SMS…) — the owner hears it even far away.
* **Partner sites** (Boxes together): a panic shows on the phones of the partner boxes too, marked with this site.
"""
import datetime
import logging
import os

from django.utils import timezone

from ..models import Alert, VoiceNote
from .core import pulse, settings

log = logging.getLogger("ehs.panic")


def _talk_on():
    from apps.core.modules import is_enabled
    return is_enabled("talk") and settings().talk


def _talk_people(a=None):
    from apps.talk.models import TalkUser
    qs = TalkUser.objects.filter(enabled=True, last_seen__gte=timezone.now() - datetime.timedelta(hours=24))
    qs = qs.exclude(kind="phone")
    if a is not None and a.only_network and a.network_id:
        qs = qs.filter(network_id=a.network_id)
    return qs


def talk_text(a):
    from apps.hotspot.models import HotspotSettings
    lead = {"emergency": "🚨 EMERGENCY", "warning": "⚠️ WARNING", "info": "ℹ️", "drill": "🧪 DRILL (practice)"}[a.level]
    where = a.where()
    lines = [f"{lead} — {a.icon} {a.title}", *([where] if where else []), *([a.text] if a.text else [])]
    if a.kind not in ("clear", "checkin") and a.source == "app":
        lines.append("Reply here if you can help.")
    lines.append(f"Emergency app: http://{HotspotSettings.get().portal_host}/sos/")
    return "\n".join(lines)


def talk_alert(a):
    """→ the Talk message ids (kept on the alert, so they can be deleted later)."""
    if not _talk_on():
        return []
    from apps.talk.messaging import bump
    from apps.talk.models import Message, TalkSettings
    st = TalkSettings.get()
    text = talk_text(a)
    ids = []
    for u in _talk_people(a):
        m = Message.objects.create(sender=st.SUPPORT, sender_name=f"Emergency · {settings().area_name()}"[:60],
                                   to=u.number, kind="text", text=text[:4000])
        ids.append(str(m.pk))
        bump(u.number)
    return ids


def talk_voice(v):
    """The voice note into everyone's Talk app (one copy of the file for all)."""
    if not _talk_on():
        return []
    from apps.talk import messaging
    from apps.talk.models import Message, TalkSettings
    from .voice import path_of
    st = TalkSettings.get()
    try:
        with open(path_of(v), "rb") as fh:
            rel = messaging._store_bytes(fh.read(), v.mime, f"sos{os.path.splitext(v.file)[1]}")
    except OSError:
        return []
    ids = []
    for u in _talk_people(v.alert):
        m = Message.objects.create(sender=st.SUPPORT, sender_name=f"Emergency · {v.sender}"[:60], to=u.number,
                                   kind="voice", text="🎙 Emergency voice note", file=rel, mime=v.mime, size=v.size,
                                   seconds=v.seconds)
        ids.append(str(m.pk))
        messaging.bump(u.number)
    return ids


def talk_delete(ids, files=False):
    if not ids:
        return 0
    try:
        from apps.talk.messaging import media_root
        from apps.talk.models import Message
    except ImportError:
        return 0
    qs = Message.objects.filter(pk__in=ids)
    if files:
        for f in set(qs.exclude(file="").values_list("file", flat=True)):
            try:
                os.remove(os.path.join(media_root(), f))
            except OSError:
                pass
    n = qs.count()
    qs.delete()
    return n


def tell_admins(a):
    if not settings().notify_admins or (a.source == "partner" and a.level != "emergency"):
        return
    from apps.monitoring.services import notify
    level = {"emergency": "critical", "warning": "warning"}.get(a.level, "info")
    where = a.where()
    msg = "\n".join(x for x in [a.text, f"Where: {where}" if where else "", f"From: {a.sender}" if a.sender else "",
                                f"Phone: {a.phone}" if a.phone else "",
                                f"Map: https://www.openstreetmap.org/?mlat={a.lat}&mlon={a.lon}#map=18/{a.lat}/{a.lon}"
                                if a.lat is not None else "", "Board: Community emergency › Emergency board"] if x)
    notify(level, "panic", f"{a.icon} {a.title}"[:150], msg, dedupe_minutes=0)


# ------------------------------------------------------------------ partner sites
def _payload(a):
    return {"id": str(a.pk), "kind": a.kind, "level": a.level, "status": a.status, "title": a.title, "text": a.text,
            "place": a.place, "area": settings().area_name(), "at": a.created.isoformat()}


def to_partners(a):
    """A panic (or its end) to the partner boxes. → how many took it."""
    if not settings().partners or a.source == "partner" or a.level == "drill":
        return 0
    from apps.team import wire
    from apps.team.models import Peer
    n = 0
    for peer in Peer.objects.filter(enabled=True).exclude(url=""):
        try:
            got = wire.call(peer, "sos/alert", _payload(a), timeout=(3, 10))
            n += 1 if got.get("ok") else 0
        except wire.WireError as e:
            log.info("sos to %s: %s", peer.name, e)
    return n


def on_partner(request, peer, data):
    """A partner box's panic: shown here, marked with its site."""
    from apps.core.modules import is_enabled
    if not is_enabled("panic") or not settings().accept_partners:
        return {"ok": False, "error": "off"}
    rid = str(data.get("id") or "")[:40]
    if not rid:
        return {"ok": False, "error": "id"}
    status = data.get("status") if data.get("status") in ("active", "handled", "ended", "false") else "active"
    a, made = Alert.objects.update_or_create(
        remote_id=rid, source="partner",
        defaults={"kind": data.get("kind") if data.get("kind") in dict(Alert._meta.get_field("kind").choices) else "help",
                  "level": data.get("level") if data.get("level") in ("emergency", "warning", "info") else "warning",
                  "status": status, "title": str(data.get("title") or "Emergency")[:120],
                  "text": str(data.get("text") or "")[:2000], "place": str(data.get("place") or "")[:120],
                  "partner": str(data.get("area") or peer.name)[:60], "sender": peer.name[:80],
                  "ended_at": timezone.now() if status in ("ended", "false") else None})
    pulse(bump=True)
    if made:
        try:
            tell_admins(a)
        except Exception:                                  # noqa: BLE001
            log.exception("sos partner alert")
    return {"ok": True}


def deliver(a):
    """After a new alert: Talk, admins, partners (in the background)."""
    out = {}
    try:
        ids = talk_alert(a)
        if ids:
            Alert.objects.filter(pk=a.pk).update(talk_ids=ids)
        out["talk"] = len(ids)
    except Exception:                                      # noqa: BLE001 - one channel must not stop the others
        log.exception("sos → talk")
    try:
        tell_admins(a)
    except Exception:                                      # noqa: BLE001
        log.exception("sos → admins")
    try:
        out["partners"] = to_partners(a)
    except Exception:                                      # noqa: BLE001
        log.exception("sos → partners")
    from .core import listening
    Alert.objects.filter(pk=a.pk).update(reached=listening(5)["total"] + out.get("talk", 0))
    return out


def deliver_voice(v):
    try:
        ids = talk_voice(v)
        if ids:
            VoiceNote.objects.filter(pk=v.pk).update(talk_ids=ids)
        return len(ids)
    except Exception:                                      # noqa: BLE001
        log.exception("sos voice → talk")
        return 0
