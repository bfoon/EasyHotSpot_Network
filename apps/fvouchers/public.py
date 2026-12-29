"""/fv/… — what partners' phones and customers reach, on the office network and through TapTap's relay.

    GET  /fv/app/                 the partner app in a browser (iPhones, computers)
    GET  /fv/get/<setup code>     how to install; …/app.apk the Android app, set up for this partner
    GET  /fv/v/<code>             a customer's voucher: what is left on it, where it works
    POST /fv/api/pair             {setup, name} → the phone's own key
    POST /fv/api/{me,look,take,undo,history,leave}     Authorization: Bearer fvt_…

A phone's key only works here and only for its partner; the box can switch each phone off."""
import hashlib
import io
import json
import mimetypes
import secrets

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.db.models import Count, F, Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import apk, redeem, relay
from .models import Redemption, SetupCode, Till
from .redeem import RedeemError

VERSION = "1.0"
APP_FILES = {"app.js", "app.css", "jsQR.js", "icon.svg", "manifest.webmanifest"}


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _via(request):
    return "relay" if request.headers.get("X-EHS-Public") else "network"


def _slow(key, most, seconds=600):
    """Too many wrong codes from one phone or address: guessing."""
    k = f"fv:wrong:{hashlib.sha256(key.encode()).hexdigest()[:24]}"
    return (cache.get(k) or 0) >= most, lambda: (cache.add(k, 0, seconds), cache.incr(k))


def _fail(text, code="no", status=400, **extra):
    r = JsonResponse({"ok": False, "error": text, "code": code, **extra}, status=status)
    r["Cache-Control"] = "no-store"
    return r


def _ok(**data):
    r = JsonResponse({"ok": True, **data})
    r["Cache-Control"] = "no-store"
    return r


def _body(request):
    if len(request.body) > 20000:
        raise RedeemError("Too much was sent.")
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        raise RedeemError("Not JSON.") from None
    return d if isinstance(d, dict) else {}


def api(fn):
    @csrf_exempt
    def view(request):
        if request.method != "POST":
            return _fail("POST only.", "method", 405)
        auth = request.headers.get("Authorization", "")
        key = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        till = Till.objects.select_related("partner").filter(token=hashlib.sha256(key.encode()).hexdigest()).first() if key.startswith("fvt_") else None
        if till is None or not till.active or not till.partner.active:
            return _fail("This phone is not connected any more. Ask for a new setup code.", "signed_out", 401)
        now = timezone.now()
        if not till.seen or (now - till.seen).total_seconds() > 60 or till.via != _via(request):
            Till.objects.filter(pk=till.pk).update(seen=now, ip=_ip(request)[:45], via=_via(request), app=request.headers.get("X-FV-App", "")[:20])
        try:
            return _ok(**fn(request, till, _body(request)))
        except RedeemError as e:
            v = e.voucher
            return _fail(str(e), e.code, 409 if v else 400, **({"voucher": redeem.describe(v)} if v else {}))
    view.__name__ = fn.__name__
    return view


# ─────────────────────────── a phone joins ───────────────────────────
@csrf_exempt
def pair(request):
    if request.method != "POST":
        return _fail("POST only.", "method", 405)
    full, wrong = _slow("pair:" + _ip(request), 20)
    if full:
        return _fail("Too many tries. Wait ten minutes.", "slow", 429)
    try:
        d = _body(request)
    except RedeemError as e:
        return _fail(str(e))
    from django.db import transaction
    with transaction.atomic():
        c = SetupCode.objects.select_for_update(of=("self",)).select_related("partner").filter(code=str(d.get("setup") or "")[:40]).first()
        if c is None or not c.usable:
            wrong()
            return _fail("This setup code was used or has ended. Ask for a new one.", "setup", 403)
        p = c.partner
        if p.tills.filter(active=True).count() >= p.max_tills:
            return _fail(f"{p.name} already has {p.max_tills} phones connected. Remove one on the box first.", "full", 403)
        key = "fvt_" + secrets.token_urlsafe(32)
        from apps.files.services.devices import describe
        what = " · ".join(x for x in describe(request.headers.get("User-Agent", ""))[:2] if x)
        till = Till.objects.create(partner=p, name=str(d.get("name") or "").strip()[:60] or f"Phone {p.tills.count() + 1}", token=hashlib.sha256(key.encode()).hexdigest(),
                                   device=(str(d.get("device") or "") or what)[:160], ip=_ip(request)[:45], via=_via(request), seen=timezone.now())
        SetupCode.objects.filter(pk=c.pk).update(left=F("left") - 1)
    return _ok(key=key, **_me(request, till))


@csrf_exempt
def ping(request):
    """Is this the box, and does the way here work? Asked by the box's own test and by the app when nothing answers."""
    from .models import FileVoucherSettings
    return _ok(box=str(FileVoucherSettings.get().pk), via=_via(request))


def _me(request, till):
    from apps.core.models import ApplianceSettings
    p, today = till.partner, timezone.localdate()
    mine = Redemption.objects.filter(partner=p, undone_at=None, created__date=today)
    s = mine.aggregate(n=Count("id"), collected=Sum("collected"), off=Sum("off"), bills=Sum("bill"))
    from .models import Campaign
    takes = Campaign.objects.filter(active=True).filter(Q(partners=p) | Q(partners=None)).filter(Q(ends=None) | Q(ends__gt=timezone.now())).distinct()[:30]
    return {"partner": {"name": p.name, "color": p.color, "logo": p.logo, "can_undo": p.can_undo}, "till": till.name, "from": ApplianceSettings.get().business_name,
            "bases": relay.bases(request), "methods": redeem.METHODS, "currency": relay.currency(), "undo_minutes": redeem.UNDO_MINUTES,
            "today": {"scans": s["n"], "collected": str(s["collected"] or 0), "off": str(s["off"] or 0), "bills": str(s["bills"] or 0)},
            "accepts": [{"name": c.name, "gives": c.gives, "icon": c.icon} for c in takes]}


@api
def me(request, till, d):
    return _me(request, till)


@api
def look(request, till, d):
    full, wrong = _slow(f"till:{till.pk}", 40)
    if full:
        raise RedeemError("Too many wrong codes. Wait ten minutes.", "slow")
    try:
        return {"voucher": redeem.look(d.get("code"), till.partner)}
    except RedeemError as e:
        if e.code in ("unknown", "typo"):
            wrong()
        raise


@api
def take(request, till, d):
    full, wrong = _slow(f"till:{till.pk}", 40)
    if full:
        raise RedeemError("Too many wrong codes. Wait ten minutes.", "slow")
    try:
        r, new = redeem.take(d.get("code"), ref=d.get("ref"), partner=till.partner, till=till, by=till.name, amount=d.get("amount"), bill=d.get("bill"),
                             method=str(d.get("method") or ""), via=_via(request), ip=_ip(request))
    except RedeemError as e:
        if e.code == "unknown":
            wrong()
        raise
    return {"receipt": redeem.receipt(r), "again": not new}


def _mine(till, ref):
    r = Redemption.objects.select_related("voucher__campaign", "partner", "till").filter(partner=till.partner, ref=str(ref or "")[:64]).first()
    if r is None:
        raise RedeemError("This scan is not known here.", "unknown")
    return r


@api
def undo(request, till, d):
    return {"receipt": redeem.receipt(redeem.undo(_mine(till, d.get("ref")), till.name, till.partner))}


@api
def history(request, till, d):
    rows = Redemption.objects.filter(partner=till.partner).select_related("voucher__campaign", "till")[:60]
    return {"rows": [redeem.receipt(r) for r in rows]}


@api
def leave(request, till, d):
    Till.objects.filter(pk=till.pk).update(active=False)
    return {}


# ─────────────────────────── the app ───────────────────────────
def web_app(request, name="index.html"):
    if name != "index.html" and name not in APP_FILES:
        raise Http404
    f = finders.find("partner/" + name)
    if not f:
        raise Http404
    with open(f, "rb") as fh:
        r = HttpResponse(fh.read(), content_type={"manifest.webmanifest": "application/manifest+json"}.get(name) or mimetypes.guess_type(name)[0])
    r["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; frame-ancestors 'none'"
    r["Referrer-Policy"] = "no-referrer"                       # the page's address can carry a setup code
    r["Cache-Control"] = "no-cache"
    return r


def _setup(code):
    c = SetupCode.objects.select_related("partner").filter(code=code).first()
    if c is None or not c.usable:
        raise Http404("This setup code was used or has ended.")
    return c


def get_page(request, code):
    c = SetupCode.objects.select_related("partner").filter(code=code).first()
    r = render(request, "fvouchers/get.html", {"c": c if c and c.usable else None, "p": c.partner if c else None, "apk": apk.present(),
                                               "android": "Android" in request.headers.get("User-Agent", "")}, status=200 if c and c.usable else 404)
    r["Referrer-Policy"], r["Cache-Control"] = "no-referrer", "no-store"
    return r


def get_apk(request, code):
    c = _setup(code)
    full, count = _slow("apk:" + _ip(request), 30)
    if full:
        return HttpResponse("Too many downloads. Wait ten minutes.", status=429)
    count()
    try:
        data = apk.build(c.partner, c.code, relay.bases(request))
    except apk.AppError as e:
        return HttpResponse(str(e), status=503, content_type="text/plain")
    r = HttpResponse(data, content_type="application/vnd.android.package-archive")
    r["Content-Disposition"] = 'attachment; filename="voucher-scanner.apk"'
    r["Cache-Control"] = "no-store"
    return r


# ─────────────────────────── a customer looks at their voucher ───────────────────────────
def qr_svg(text):
    import qrcode
    import qrcode.image.svg
    b = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=1, box_size=10).save(b)
    s = b.getvalue().decode()
    return s[s.index("<svg"):]


def customer(request, code):
    full, wrong = _slow("cust:" + _ip(request), 40)
    v = None
    if not full:
        try:
            v = redeem.find(code)
        except RedeemError:
            wrong()
    r = render(request, "fvouchers/voucher.html", {"v": v, "c": v.campaign if v else None, "full": full, "qr": qr_svg("EHSV:" + v.code) if v else "",
                                                   "places": (v.campaign.partners.filter(active=True) if v.campaign.partners.exists() else []) if v else []},
               status=200 if v else 404)
    r["Referrer-Policy"], r["Cache-Control"], r["X-Robots-Tag"] = "no-referrer", "no-store", "noindex"
    return r


urlpatterns = [
    path("app/", web_app), path("app/<str:name>", web_app),
    path("get/<str:code>", get_page), path("get/<str:code>/app.apk", get_apk),
    path("v/<str:code>", customer), path("v/<str:code>/", customer),
    path("api/pair", pair), path("api/ping", ping), path("api/me", me), path("api/look", look), path("api/take", take), path("api/undo", undo),
    path("api/history", history), path("api/leave", leave),
]
