"""Community emergency › the staff's pages: the live board, phones & responders, settings, the poster, a TV screen."""
import datetime

from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from apps.core.models import audit, role_of

from .models import KINDS, LEVELS, Alert, SosDevice, SosSettings, VoiceNote
from .services import core, voice
from .services.core import SosError

ADMIN = ("superadmin", "admin")


def _net(request):
    from apps.network.models import Network
    pk = request.POST.get("network") or ""
    return Network.objects.filter(pk=pk).first() if pk else None


def board_state(staff=True):
    """The board's live data (also for the TV screen)."""
    s = core.settings()
    day = timezone.now() - datetime.timedelta(hours=24)
    alerts = Alert.objects.filter(status__in=("active", "handled")).prefetch_related("replies", "voice")[:30]
    rows = []
    for a in alerts:
        j = core.alert_json(a, None, s, staff=staff)
        j["who"] = {k: [r.name for r in a.replies.all() if r.kind == k][:30] for k in ("coming", "safe", "need")}
        j["voice"] = [core.voice_json(v) for v in a.voice.filter(expires_at__gt=timezone.now())[:10]]
        j["source"] = a.source
        j["reached"] = a.reached
        rows.append(j)
    loose = VoiceNote.objects.filter(alert__isnull=True, expires_at__gt=timezone.now())[:20]
    return {"now": timezone.now().isoformat(), "v": core.pulse()["v"], "alerts": rows,
            "voice": [core.voice_json(v) for v in loose], "listening": core.listening(),
            "today": Alert.objects.filter(created__gte=day).count()}


class Board(View):
    def get(self, request):
        if request.GET.get("format") == "json":
            return JsonResponse(board_state())
        from apps.hotspot.models import HotspotSettings
        from apps.network.models import Network
        s = core.settings()
        hist = Alert.objects.exclude(status__in=("active", "handled"))[:40]
        return render(request, "panic/board.html", {
            "s": s, "state": board_state(), "history": hist, "networks": Network.objects.order_by("name"),
            "kinds": [k for k in KINDS if k[0] in ("official", "fire", "flood", "danger", "medical", "lost", "other")],
            "levels": LEVELS, "portal": HotspotSettings.get().portal_host, "can_admin": role_of(request.user) in ADMIN,
            "apk": _apk_present()})

    def post(self, request):
        act = request.POST.get("action", "")
        js = request.headers.get("accept", "").startswith("application/json")
        try:
            msg = self._do(request, act)
        except SosError as e:
            if js:
                return JsonResponse({"ok": False, "message": str(e)}, status=400)
            messages.error(request, str(e))
            return redirect("/panic/")
        audit(request, f"panic.{act}", None, result=msg[:200])
        if js:
            return JsonResponse({"ok": True, "message": msg})
        messages.success(request, msg)
        return redirect("/panic/")

    def _do(self, request, act):
        u = request.user
        if act == "official":
            a = core.official(u, request.POST.get("title", ""), request.POST.get("text", ""),
                              level=request.POST.get("level", "warning"), kind=request.POST.get("kind", "official"),
                              network=_net(request))
            return f"Sent to every phone{' on ' + a.network_name if a.only_network else ''}: {a.title}"
        if act == "checkin":
            core.checkin(u, request.POST.get("text", ""), network=_net(request))
            return "Every phone is asked “Are you safe?” — the answers come in below."
        if act == "clear":
            core.official(u, "All clear", request.POST.get("text", "") or "The emergency is over.", level="info",
                          kind="clear")
            return "All clear sent; every open alert is closed."
        if act == "drill":
            core.official(u, request.POST.get("title", "") or "Emergency drill", request.POST.get("text", "") or
                          "This is a practice. Go to the meeting point calmly.", level="drill", kind="official")
            return "Drill sent — phones show it as practice."
        if act in ("handled", "ended", "false"):
            a = get_object_or_404(Alert, pk=request.POST.get("id"))
            core.end(a, u.get_full_name() or u.get_username(), act)
            return {"handled": "Marked: help is there.", "ended": "Closed.", "false": "Closed as a false alarm."}[act]
        if act == "coming":
            a = get_object_or_404(Alert, pk=request.POST.get("id"))
            core.reply(None, a, "coming", request.POST.get("text", ""), user=u)
            return "The phones show that the staff are coming."
        if act == "note":
            a = get_object_or_404(Alert, pk=request.POST.get("id"))
            core.reply(None, a, "note", request.POST.get("text", ""), user=u)
            return "Note added."
        if act == "voice":
            f = request.FILES.get("audio")
            if f is None:
                raise SosError("No recording.")
            a = Alert.objects.filter(pk=request.POST.get("id")).first() if request.POST.get("id") else None
            voice.store(f, user=u, alert=a, seconds=request.POST.get("seconds") or 0)
            return "Voice note sent to every phone (it is deleted after 24 hours)."
        raise SosError("Unknown action.")


class Phones(View):
    def get(self, request):
        q = SosDevice.objects.select_related("network")
        show = request.GET.get("show", "recent")
        if show == "responders":
            q = q.filter(responder=True)
        elif show == "blocked":
            q = q.filter(blocked=True)
        else:
            q = q.filter(last_seen__gte=timezone.now() - datetime.timedelta(days=7))
        return render(request, "panic/phones.html", {"phones": q[:500], "show": show, "listening": core.listening(),
                                                     "total": SosDevice.objects.count()})

    def post(self, request):
        d = get_object_or_404(SosDevice, pk=request.POST.get("id"))
        act = request.POST.get("action")
        if act == "responder":
            d.responder = not d.responder
            msg = f"{d.label()} {'is a responder now' if d.responder else 'is no longer a responder'}."
        elif act == "block":
            d.blocked = not d.blocked
            msg = f"{d.label()} {'may not raise alerts any more' if d.blocked else 'may raise alerts again'}."
        elif act == "name":
            d.name = request.POST.get("name", "").strip()[:60]
            msg = "Saved."
        elif act == "forget":
            d.delete()
            messages.success(request, "Forgotten.")
            return redirect("/panic/phones/")
        else:
            raise Http404()
        d.save()
        audit(request, f"panic.phone.{act}", None, result=msg[:200])
        messages.success(request, msg)
        return redirect(f"/panic/phones/?show={request.GET.get('show', 'recent')}")


class SettingsForm(forms.ModelForm):
    contacts_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4, "class": "form-control mono"}),
                                    label="Emergency numbers", help_text="One per line: name, number — e.g. Police, 117")
    places_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3, "class": "form-control"}),
                                  label="Landmarks", help_text="One per line: Main gate, Mosque, School…")

    class Meta:
        model = SosSettings
        fields = ["title", "area", "who", "scope", "exact_to", "hold_seconds", "limit", "auto_end_min", "voice_seconds",
                  "keep_days", "talk", "portal", "notify_admins", "partners", "accept_partners", "app_auto",
                  "instructions"]
        widgets = {"instructions": forms.Textarea(attrs={"rows": 3, "class": "form-control"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for name, f in self.fields.items():
            w = f.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "form-check-input")
            elif isinstance(w, forms.Select):
                w.attrs.setdefault("class", "form-select")
            else:
                w.attrs.setdefault("class", "form-control")
        inst = self.instance
        self.fields["contacts_text"].initial = "\n".join(f"{c.get('name', '')}, {c.get('number', '')}" for c in inst.contacts or [])
        self.fields["places_text"].initial = "\n".join(inst.places or [])

    def clean_contacts_text(self):
        out = []
        for ln in (self.cleaned_data.get("contacts_text") or "").splitlines():
            if not ln.strip():
                continue
            name, _, number = ln.rpartition(",")
            number = number.strip()
            if not number or not any(ch.isdigit() for ch in number):
                raise forms.ValidationError(f"“{ln.strip()}”: write the name, a comma, then the number.")
            out.append({"name": (name.strip() or number)[:40], "number": number[:20]})
        return out[:12]

    def clean_places_text(self):
        return [ln.strip()[:60] for ln in (self.cleaned_data.get("places_text") or "").splitlines() if ln.strip()][:30]

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.contacts = self.cleaned_data["contacts_text"]
        obj.places = self.cleaned_data["places_text"]
        if commit:
            obj.save()
        return obj


class Settings(View):
    def dispatch(self, request, *a, **kw):
        if role_of(request.user) not in ADMIN:
            return HttpResponseForbidden("Only an admin changes the emergency settings.")
        return super().dispatch(request, *a, **kw)

    def get(self, request):
        s = core.settings()
        return render(request, "panic/settings.html", {"form": SettingsForm(instance=s), "s": s, **_app_ctx()})

    def post(self, request):
        act = request.POST.get("action", "")
        if act.startswith("app_"):
            return self._app(request, act)
        s = core.settings()
        form = SettingsForm(request.POST, instance=s)
        if not form.is_valid():
            return render(request, "panic/settings.html", {"form": form, "s": s, **_app_ctx()}, status=400)
        form.save()
        core.pulse(bump=True)
        audit(request, "panic.settings", None)
        messages.success(request, "Emergency settings saved.")
        return redirect("/panic/settings/")

    def _app(self, request, act):
        """The phone app on the box: upload an APK, get the newest from GitHub, or take it away."""
        from .services import app as sos_app
        from .tasks import app_fetch
        if act == "app_upload":
            f = request.FILES.get("apk")
            if f is None:
                messages.error(request, "Choose the .apk file first.")
            else:
                try:
                    a = sos_app.store(f)
                except sos_app.AppError as e:
                    messages.error(request, str(e))
                else:
                    audit(request, "panic.app.upload", None, result=f"{a['mb']} MB {a['sha256'][:12]}")
                    messages.success(request, f"The SOS app is on the box ({a['mb']} MB): phones on the Wi-Fi get it "
                                              "from /sos/app.apk.")
        elif act == "app_fetch":
            sos_app.set_fetch_state(state="running")
            app_fetch.delay(force=request.POST.get("force") == "1")
            audit(request, "panic.app.fetch", None)
        elif act == "app_remove":
            sos_app.remove()
            audit(request, "panic.app.remove", None)
            messages.success(request, "The app is no longer on the box: phones use the web app (/sos/).")
        else:
            raise Http404()
        return redirect("/panic/settings/#app")


def _apk_present():
    from .services import app as sos_app
    return sos_app.present()


def _routers():
    """The MikroTiks this box runs, and whether their customers see the SOS: with the box's portal (live) or a copy
    of it they do; a router that shows its own page cannot know about the box."""
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("mikrotik"):
            return []
        from apps.mikrotik.models import MikroTik
        out = []
        for mt in MikroTik.objects.filter(enabled=True, mode="hotspot").order_by("name")[:30]:
            out.append({"pk": mt.pk, "name": mt.name, "source": mt.portal_source,
                        "ok": mt.portal_source in ("box", "copy") and bool(mt.box_address or mt.portal_source == "box")})
        return out
    except Exception:
        return []


def _app_ctx():
    from apps.hotspot.models import HotspotSettings

    from .services import app as sos_app
    return {"app": sos_app.info(), "fetch": sos_app.fetch_state(), "release": sos_app.RELEASE,
            "app_url": f"http://{HotspotSettings.get().portal_host}/sos/app.apk", "routers": _routers()}


def app_state(request):
    """The settings page asks while the box downloads the app from GitHub."""
    from .services import app as sos_app
    if role_of(request.user) not in ADMIN:
        return HttpResponseForbidden()
    return JsonResponse({"app": sos_app.info(), "fetch": sos_app.fetch_state()})


def poster(request):
    """A page to print: how to reach the emergency app (a QR code), the numbers to call, the meeting point."""
    from apps.hotspot.models import HotspotSettings
    from apps.network.models import Network
    s = core.settings()
    from django.utils.safestring import mark_safe

    from apps.network.views_tools import qr_svg
    from .services import app as sos_app
    host = HotspotSettings.get().portal_host
    url = f"http://{host}/sos/"
    a, app_url = sos_app.info(), f"http://{host}/sos/app.apk"
    return render(request, "panic/poster.html", {"s": s, "url": url, "qr": mark_safe(qr_svg(url)), "area": s.area_name(),
                                                 "networks": Network.objects.filter(zone="hotspot"), "app": a,
                                                 "app_url": app_url,
                                                 "app_qr": mark_safe(qr_svg(app_url)) if a.get("present") else ""})


def screen(request, key=""):
    """A TV or tablet at the reception: alerts full screen with the siren (staff login, or its secret link)."""
    s = core.settings()
    if not request.user.is_authenticated and key != s.screen_key:
        raise Http404()
    if request.GET.get("format") == "json":                # the secret link: no phone numbers or exact spots
        return JsonResponse(board_state(staff=request.user.is_authenticated))
    return render(request, "panic/screen.html", {"s": s, "key": key if not request.user.is_authenticated else "",
                                                 "area": s.area_name()})


def json_state(request):
    return JsonResponse(board_state())


urlpatterns = [
    path("", Board.as_view()), path("state/", json_state), path("phones/", Phones.as_view()),
    path("settings/", Settings.as_view()), path("settings/app/", app_state), path("poster/", poster),
    path("screen/", screen),
]
