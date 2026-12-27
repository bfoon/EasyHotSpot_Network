"""Notifications (/notifications/): the table of services, the people, what was sent. And the two accounts the box writes
with: System › WhatsApp, System › Text messages."""
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_time

from apps.core.models import audit, role_of
from apps.core.services import mail

from .models import CHANNELS, LEVELS, Delivery, Person, ServiceRule, SmsSettings, WhatsAppSettings
from .services import phones, rules, sms, whatsapp
from .services.net import SendError


def _admin(fn):
    def view(request, *a, **kw):
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden("Only an administrator can change notifications.")
        return fn(request, *a, **kw)
    return view


@_admin
def page(request):
    if request.method == "POST":
        return _post(request)
    d = rules.default()
    rows = []
    for r in rules.rows():
        own = r["rule"]
        use = own or d
        rows.append({**r, "own": own is not None, "level": use.level, "channels": use.channels or [], "words": own.words if own else "",
                     "people": [p.pk for p in own.people.all()] if own else []})
    people = list(Person.objects.all())
    return render(request, "notices/index.html", {
        "rows": rows, "default": d, "default_people": [p.pk for p in d.people.all()] if d.pk else [], "people": people, "channels": rules.channel_state(), "levels": LEVELS,
        "deliveries": Delivery.objects.select_related("alert", "person")[:40], "waiting": Delivery.objects.filter(status="waiting").count(),
        "callmebot": whatsapp.account().provider == "callmebot", "wa": whatsapp.ready()})


def _post(request):
    d, a = request.POST, request.POST.get("a", "")
    here = "/notifications/"
    if a == "rules":
        known = {k for k, _ in CHANNELS}
        people = {str(p.pk): p for p in Person.objects.all()}
        for key in [x[:40] for x in d.getlist("source")][:200]:
            if key != "*" and not d.get(f"own:{key}"):
                ServiceRule.objects.filter(source=key).delete()
                continue
            r = ServiceRule.objects.filter(source=key).first() or ServiceRule(source=key)
            r.level = d.get(f"level:{key}") if d.get(f"level:{key}") in dict(LEVELS) else "warning"
            r.channels = [c for c in d.getlist(f"ch:{key}") if c in known]
            r.words = d.get(f"words:{key}", "").strip()[:200]
            r.save()
            r.people.set([people[x] for x in d.getlist(f"who:{key}") if x in people])
        audit(request, "notifications-rules")
        messages.success(request, "Saved.")
    elif a == "person":
        p = get_object_or_404(Person, pk=d["id"]) if d.get("id") else Person()
        c = whatsapp.account().country
        p.name, p.email = d.get("name", "").strip()[:60], d.get("email", "").strip()[:254]
        for f in ("phone", "whatsapp"):
            raw = d.get(f, "").strip()
            n = phones.number(raw, c)
            if raw and not n:
                messages.error(request, f"“{raw}” is no phone number. Write it like +220 300 1234.")
                return redirect(here + "#people")
            setattr(p, f, n)
        if not p.name or not (p.email or p.phone or p.whatsapp) or p.email and ("@" not in p.email or " " in p.email):
            messages.error(request, "A person needs a name, and an email address or a phone number.")
            return redirect(here + "#people")
        if d.get("whatsapp_key"):
            p.whatsapp_key = mail.lock(d["whatsapp_key"].strip()[:60])
        p.quiet_from, p.quiet_to = _time(d.get("quiet_from")), _time(d.get("quiet_to"))
        p.enabled = bool(d.get("enabled"))
        p.save()
        audit(request, "notifications-person", p)
        messages.success(request, f"{p.name} is saved.")
        here += "#people"
    elif a == "person_delete":
        p = get_object_or_404(Person, pk=d.get("id"))
        audit(request, "notifications-person-delete", p)
        p.delete()
        messages.success(request, f"{p.name} hears nothing from the box any more.")
        here += "#people"
    elif a == "test":
        p = get_object_or_404(Person, pk=d.get("id"))
        done = []
        for ch in rules.channel_state():
            to = rules.address(p, ch["key"])
            if not (to and ch["ready"]):
                continue
            ok, why = _try(ch["key"], to, f"Hello {p.name}, this is a test from your EasyHotSpot box. Alerts will reach you here.", p)
            done.append(ch["label"])
            (messages.success if ok else messages.error)(request, f"{ch['label']} to {p.name}: {'sent' if ok else why}")
        if not done:
            messages.warning(request, f"There is no way to reach {p.name} yet: set up email, WhatsApp or text messages first.")
        here += "#people"
    elif a == "again":
        n = Delivery.objects.filter(pk=d.get("id"), status__in=("failed", "skipped")).update(status="waiting", tries=0, next_try=timezone.now(), error="")
        if n:
            from .tasks import send_due
            send_due.delay()
            messages.info(request, "Trying again now.")
        here += "#sent"
    return redirect(here)


def _time(v):
    try:
        return parse_time(v or "")
    except ValueError:
        return None


def _try(ch, to, text, p=None):
    try:
        if ch == "email":
            return mail.send(to, "Test from your EasyHotSpot box", text)
        if ch == "whatsapp":
            whatsapp.send(to, text, key=mail.unlock(p.whatsapp_key) if p else "")
        else:
            sms.send(to, text)
        return True, ""
    except SendError as e:
        return False, str(e)


# ------------------------------------------------------------------ the two accounts
FIELDS = {"whatsapp": ("provider", "account", "business", "sender", "template", "language", "country"),
          "sms": ("provider", "account", "sender", "url", "body", "country")}


def _account(request, kind, model, svc, title, icon):
    s = model.get()
    here = f"/system/{kind}/"
    if request.method != "POST":
        me = Person.objects.filter(email__iexact=request.user.email).first() if request.user.email else None
        me = me or Person.objects.exclude(phone="").first()
        return render(request, "notices/account.html", {
            "s": s, "kind": kind, "title": title, "icon": icon, "presets": svc.PRESETS, "preset": svc.PRESETS[s.provider], "ready": svc.ready(s), "has_secret": bool(s.secret_enc),
            "me": rules.address(me, kind) if me else "", "body_text": whatsapp.TEMPLATE_BODY})
    d, a = request.POST, request.POST.get("a", "save")
    if a == "off":
        s.enabled = False
        s.save(update_fields=["enabled", "updated"])
        messages.success(request, "The box stopped using this account.")
        return redirect(here)
    if a in ("save", "test", "template"):
        if d.get("provider") in svc.PRESETS and d["provider"] != s.provider:
            s.provider, s.account, s.sender, s.secret_enc = d["provider"], "", "", ""       # another service: its own account
            for f in ("template", "business", "url", "body"):
                if hasattr(s, f):
                    setattr(s, f, "")
        for f in FIELDS[kind][1:]:
            if f in d:
                v = d[f].strip()
                setattr(s, f, "".join(c for c in v if c.isdigit())[:5] if f == "country" else v[:s._meta.get_field(f).max_length or 2000])
        if kind == "sms" and d.get("per_hour", "").isdigit():
            s.per_hour = min(int(d["per_hour"]), 999)
        if d.get("secret"):
            s.secret = d["secret"].strip()
        s.enabled = bool(d.get("enabled"))
        s.save()
        audit(request, f"system.{kind}", provider=s.provider, enabled=s.enabled)
    if a == "template":
        try:
            ok, said = whatsapp.make_template(s)
            (messages.success if ok else messages.info)(request, said)
        except SendError as e:
            messages.error(request, str(e))
    elif a == "test":
        to = phones.number(d.get("test_to", ""), s.country)
        if not to:
            messages.error(request, "Type the phone number to send the test to, like +220 300 1234.")
            return redirect(here)
        was, s.enabled = s.enabled, True
        try:
            if kind == "whatsapp":
                key = next((mail.unlock(p.whatsapp_key) for p in Person.objects.exclude(whatsapp_key="") if to in (p.whatsapp, p.phone)), "")
                key = d.get("test_key", "").strip() or key
                whatsapp.send(to, "This is a test from your EasyHotSpot box. If you can read it, WhatsApp works.", key=key, s=s)
            else:
                sms.send(to, "This is a test from your EasyHotSpot box. If you can read it, text messages work.", s=s)
            ok, why = True, ""
        except SendError as e:
            ok, why = False, str(e)
        model.objects.filter(pk=s.pk).update(last_test_at=timezone.now(), last_test_ok=ok, last_error=why[:300], enabled=was or ok)
        if ok:
            messages.success(request, f"Test sent to {to}. The box uses this account now.")
        else:
            messages.error(request, f"The test failed: {why}")
    else:
        messages.success(request, "Saved." + ("" if s.enabled else " Switch it on, or send a test: that switches it on too."))
    return redirect(here)


@_admin
def whatsapp_page(request):
    return _account(request, "whatsapp", WhatsAppSettings, whatsapp, "WhatsApp", "bi-whatsapp")


@_admin
def sms_page(request):
    return _account(request, "sms", SmsSettings, sms, "Text messages", "bi-chat-dots")


urlpatterns = [path("notifications/", page), path("system/whatsapp/", whatsapp_page), path("system/sms/", sms_page)]
