"""An alert comes up (monitoring.Alert, whichever part of the box made it) → who is told, how → sent, and tried again
for an hour when the line is down. Nothing here may ever stop what raised the alert."""
import datetime
import logging

from django.db import transaction
from django.utils import timezone

from ..models import CHANNELS, Delivery, Person, ServiceRule, SmsSettings
from . import sms, whatsapp
from .net import SendError

log = logging.getLogger("ehs.notices")
RANK = {"info": 0, "warning": 1, "critical": 2, "off": 9}
RETRY = (1, 3, 8, 20, 30)                  # minutes; the last one about an hour after the first
# what an alert says it comes from → its line in the table. Several names of one service share a line.
SERVICES = [
    ("wan", "Internet lines", "bi-globe", ("wan", "network")), ("system", "The box itself", "bi-hdd", ("system", "health", "terminal", "backup", "vault")),
    ("team", "Boxes together", "bi-diagram-2", ("team",)), ("docker", "Web apps & Docker", "bi-boxes", ("docker",)),
    ("forge", "Code & pipelines", "bi-git", ("forge",)), ("codesec", "Code security", "bi-radar", ("codesec",)), ("device", "Devices & access points", "bi-router", ("device", "devices")),
    ("mikrotik", "MikroTik routers", "bi-diagram-3", ("mikrotik",)), ("hotspot", "Hotspot & portal", "bi-wifi", ("hotspot", "portal")),
    ("billing", "Sales & money", "bi-cash-coin", ("billing",)), ("taptap", "TapTap", "bi-cloud-check", ("taptap", "support")),
    ("security", "Security (Shield, malware)", "bi-shield-shaded", ("security",)), ("ai", "AI assistant", "bi-robot", ("ai",)),
    ("cctv", "Cameras", "bi-camera-video", ("cctv",)), ("iot", "Sensors & doors", "bi-thermometer-half", ("iot",)),
    ("printing", "Printing", "bi-printer", ("printing",)), ("vm", "Virtual machines", "bi-pc-display", ("vm",)),
    ("healing", "Self-healing", "bi-bandaid", ("healing",)), ("updates", "Updates", "bi-cloud-arrow-down", ("updates",)),
    ("forms", "Forms & office", "bi-ui-checks", ("forms", "files", "business", "easysign"))]
LINE = {name: key for key, _l, _i, names in SERVICES for name in names}


def line_of(source):
    s = (source or "").lower()
    return LINE.get(s) or LINE.get(s.split(":")[0].split(".")[0].split("-")[0]) or s[:40] or "other"


def rows():
    """The table: every known service, and any other an alert came from."""
    from apps.monitoring.models import Alert
    own = {r.source: r for r in ServiceRule.objects.prefetch_related("people")}
    out = [{"key": k, "label": lb, "icon": i, "rule": own.get(k)} for k, lb, i, _n in SERVICES]
    known = {k for k, *_ in SERVICES} | {"*", "test"}
    more = {line_of(s) for s in Alert.objects.order_by().values_list("source", flat=True).distinct()[:300]} | set(own)
    return out + [{"key": k, "label": k.replace("-", " ").capitalize(), "icon": "bi-dot", "rule": own.get(k)} for k in sorted(more - known)]


def default():
    return ServiceRule.objects.filter(source="*").first() or ServiceRule(source="*", level="warning", channels=["email"])


def rule_for(source):
    return ServiceRule.objects.filter(source=line_of(source)).first() or default()


def _on():
    from apps.core.modules import is_enabled
    return is_enabled("notices")


def on_alert(sender, instance, created, **kw):
    if not created or kw.get("raw"):
        return
    try:
        if not _on() or not Person.objects.filter(enabled=True).exists():
            return
        with transaction.atomic():                         # whatever goes wrong here undoes nothing of the caller
            plan(instance)
        from ..tasks import send_due
        transaction.on_commit(lambda: send_due.delay(), robust=True)
    except Exception:                                      # noqa: BLE001
        log.exception("notifications for %s", instance)


def plan(a, rule=None, people=None):
    """Write down who gets this alert, how. → the deliveries"""
    r = rule or rule_for(a.source)
    if RANK.get(a.level, 1) < RANK.get(r.level, 1):
        return []
    words = [w.strip().lower() for w in (r.words or "").split(",") if w.strip()]
    if words and not any(w in f"{a.title}\n{a.message}".lower() for w in words):
        return []
    who = people if people is not None else (list(r.people.filter(enabled=True)) if r.pk else [])
    if not who:
        if r.pk and people is None and r.people.exists():
            return []                                      # the chosen ones are all switched off: not suddenly everybody
        who = list(Person.objects.filter(enabled=True))
    now, out = timezone.now(), []
    for p in who:
        for ch in r.channels or []:
            to = address(p, ch)
            if not to:
                continue
            wait = None if a.level == "critical" else quiet_until(p, now)
            out.append(Delivery(alert=a, person=p, channel=ch, to=to, next_try=wait or now))
    Delivery.objects.bulk_create(out, ignore_conflicts=True)
    return out


def address(p, ch):
    return {"email": p.email, "sms": p.phone, "whatsapp": p.whatsapp or p.phone}.get(ch) or ""


def quiet_until(p, now):
    """The end of this person's quiet hours, when it is in them."""
    if not (p.quiet_from and p.quiet_to) or p.quiet_from == p.quiet_to:
        return None
    here = timezone.localtime(now)
    t = here.time()
    inside = p.quiet_from <= t < p.quiet_to if p.quiet_from < p.quiet_to else t >= p.quiet_from or t < p.quiet_to
    if not inside:
        return None
    end = here.replace(hour=p.quiet_to.hour, minute=p.quiet_to.minute, second=0, microsecond=0)
    return end if end > here else end + datetime.timedelta(days=1)


def text_of(a, late=False):
    from apps.core.models import ApplianceSettings
    try:
        s = ApplianceSettings.get()
        box = s.business_name or s.hostname
    except Exception:                                      # noqa: BLE001
        box = ""
    mark = {"critical": "🚨 ", "warning": "⚠️ "}.get(a.level, "")
    when = f" ({timezone.localtime(a.created):%d %b %H:%M})" if late else ""
    return f"{mark}{box + ': ' if box else ''}{a.title}{when}" + (f"\n{a.message}" if a.message else "")


def deliver(d):
    """One message to one person."""
    a, p = d.alert, d.person
    if a is None or p is None or not p.enabled:
        return _done(d, "skipped", "This person or alert is gone.")
    late = (timezone.now() - a.created).total_seconds() > 600
    text = text_of(a, late)
    try:
        if d.channel == "email":
            from apps.core.services import mail
            ok, err = mail.send(d.to, text.split("\n")[0].lstrip("🚨⚠️ "), (a.message or a.title) + f"\n\n{timezone.localtime(a.created):%d %b %Y %H:%M}")
            if not ok:
                raise SendError(err, again="not set up" not in err and "refused the user name" not in err)
        elif d.channel == "whatsapp":
            from apps.core.services import mail
            whatsapp.send(d.to, text, key=mail.unlock(p.whatsapp_key))
        else:
            limit = SmsSettings.get().per_hour
            hour = timezone.now() - datetime.timedelta(hours=1)
            if limit and a.level != "critical" and Delivery.objects.filter(person=p, channel="sms", status="sent", sent_at__gte=hour).count() >= limit:
                return _done(d, "skipped", f"Already {limit} texts to {p.name} in this hour.")
            sms.send(d.to, text)
    except SendError as e:
        if e.again and d.tries < len(RETRY):
            wait = RETRY[d.tries]
            d.tries += 1
            d.next_try, d.error = timezone.now() + datetime.timedelta(minutes=wait), f"{e} Trying again."[:300]
            d.save(update_fields=["tries", "next_try", "error", "updated"])
            return False
        return _done(d, "failed", str(e))
    except Exception as e:                                 # noqa: BLE001 — one odd answer never stops the others
        log.exception("delivery %s", d.pk)
        return _done(d, "failed", type(e).__name__)
    return _done(d, "sent", "")


def _done(d, status, why):
    d.status, d.error, d.next_try = status, why[:300], None
    if status == "sent":
        d.sent_at = timezone.now()
    d.tries += 1
    d.save(update_fields=["status", "error", "next_try", "sent_at", "tries", "updated"])
    return status == "sent"


def send_due(limit=200):
    """Everything whose time has come. Each is taken first, so two workers never send it twice."""
    n = 0
    for pk in list(Delivery.objects.filter(status="waiting", next_try__lte=timezone.now()).order_by("next_try").values_list("pk", flat=True)[:limit]):
        # taken for 5 minutes: a worker that dies in the middle does not lose it
        if Delivery.objects.filter(pk=pk, status="waiting", next_try__lte=timezone.now()).update(next_try=timezone.now() + datetime.timedelta(minutes=5)):
            deliver(Delivery.objects.select_related("alert", "person").get(pk=pk))
            n += 1
    return n


def channel_state():
    from apps.core.services import mail
    return [{"key": k, "label": lb, "ready": {"email": mail.ready, "whatsapp": whatsapp.ready, "sms": sms.ready}[k](),
             "icon": {"email": "bi-envelope-at", "whatsapp": "bi-whatsapp", "sms": "bi-chat-dots"}[k], "url": {"email": "/system/email/", "whatsapp": "/system/whatsapp/", "sms": "/system/sms/"}[k]}
            for k, lb in CHANNELS]


def tidy():
    Delivery.objects.filter(created__lt=timezone.now() - datetime.timedelta(days=60)).exclude(status="waiting").delete()
