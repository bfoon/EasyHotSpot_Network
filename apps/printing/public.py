"""
Print server — public side (/print/): no admin login.

  /print/                my prints (by device), upload from a phone or laptop, pay with a voucher, buy vouchers
  /print/r/<token>/      release station for one printer (QR sticker on the printer / tablet kiosk)
  /print/release/        pick the printer you are standing at
  /print/install/        install the printers on this computer or phone
  /print/api/…           installer API (catalog, register)
"""
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from agent.client import AgentError

from .models import Computer, Department, Office, PrintJob, PrintPack, Printer, PrintSettings, PrintUser, PrintVoucher
from .services import installers, pipeline, vouchers
from .services.pipeline import ReleaseError, agent

UPLOAD_DIR = Path(os.environ.get("EHS_PRINT_UPLOADS") or (Path(settings.DATA_DIR) / "print-uploads"))
ALLOWED_UPLOADS = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                   ".txt": "text/plain", ".gif": "image/gif", ".tif": "image/tiff", ".tiff": "image/tiff"}
MAX_FAILS, FAIL_WINDOW = 8, 600


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR")


def _limited(request, bucket="pin"):
    try:
        return (cache.get(f"ehs:print:{bucket}:{_ip(request)}") or 0) >= MAX_FAILS
    except Exception:
        return False


def _fail(request, bucket="pin"):
    key = f"ehs:print:{bucket}:{_ip(request)}"
    try:
        cache.add(key, 0, FAIL_WINDOW)
        cache.incr(key)
    except Exception:
        pass


def _ctx(request, **kw):
    from apps.core.models import ApplianceSettings
    a = ApplianceSettings.get()
    base = {"biz": a, "currency": settings.CURRENCY, "ps": PrintSettings.get(), "ok": None, "error": None,
            "voucher_code": "", "checked": None, "checked_code": "", "comp": None, "me": None, "waiting": [],
            "jobs": [], "packs": [], "gateways": [], "upload_ok": False, "default_printer": None, "max_mb": 25,
            "printers": [], "who": None, "authed": False, "need_voucher": False, "instructions": ""}
    base.update(kw)
    return base


def _my_jobs(request):
    ip = _ip(request)
    since = timezone.now() - timezone.timedelta(hours=36)
    return PrintJob.objects.filter(Q(client_ip=ip) | Q(host=ip), created__gte=since) \
        .select_related("printer", "printed_on").order_by("-created")[:30]


def _computer(request):
    return Computer.objects.filter(ip=_ip(request)).select_related("owner", "department").order_by("-last_seen").first()


def _public_printers():
    return Printer.objects.filter(enabled=True, shared=True)


# ===================================================================== home
class PublicHome(View):
    def get(self, request):
        ps = PrintSettings.get()
        code = request.GET.get("v", "")
        comp = _computer(request)
        jobs = list(_my_jobs(request))
        return render(request, "printing/public/home.html", _ctx(
            request, jobs=jobs, waiting=[j for j in jobs if j.state == "waiting"], comp=comp,
            me=comp.owner if comp else None, printers=_public_printers(), packs=PrintPack.objects.filter(active=True),
            voucher_code=code, upload_ok=ps.public_upload, default_printer=ps.upload_printer,
            gateways=_gateways(), max_mb=ps.max_upload_mb))

    def post(self, request):
        """Pay for / release my waiting jobs with a voucher (or a PIN)."""
        action = request.POST.get("action")
        if action == "balance":
            v = vouchers.lookup(request.POST.get("code"))
            if v is None:
                _fail(request, "voucher")
            return render(request, "printing/public/home.html", _ctx(
                request, jobs=_my_jobs(request), checked=v, checked_code=request.POST.get("code", ""),
                printers=_public_printers(), packs=PrintPack.objects.filter(active=True), gateways=_gateways(),
                upload_ok=PrintSettings.get().public_upload, max_mb=PrintSettings.get().max_upload_mb))
        if _limited(request, "voucher"):
            return _home_msg(request, error="Too many wrong codes. Wait 10 minutes and try again.")
        ids = request.POST.getlist("job")
        mine = {str(j.pk): j for j in _my_jobs(request) if j.state == "waiting"}
        jobs = [mine[i] for i in ids if i in mine]
        if not jobs:
            return _home_msg(request, error="Choose a job to print.")
        code = (request.POST.get("code") or "").strip()
        v = vouchers.lookup(code) if code else None
        if code and v is None:
            _fail(request, "voucher")
            return _home_msg(request, error="That voucher code is not valid.")
        at = Printer.objects.filter(pk=request.POST.get("at")).first() if request.POST.get("at") else None
        done, errors = [], []
        for j in jobs:
            try:
                pipeline.release(j, by="web", voucher=v, at_printer=at)
                done.append(j)
            except (ReleaseError, AgentError) as exc:
                errors.append(f"{j.title[:40]}: {exc}")
            if v is not None:
                v.refresh_from_db()
        return _home_msg(request, ok=f"{len(done)} job(s) sent to the printer." if done else None,
                         error=" ".join(errors) or None, voucher=v)


def _gateways():
    try:
        from apps.billing.models import PaymentGateway
        from apps.core.modules import is_enabled
        return list(PaymentGateway.objects.filter(enabled=True)) if is_enabled("billing") else []
    except Exception:
        return []


def _home_msg(request, ok=None, error=None, voucher=None):
    ps = PrintSettings.get()
    comp = _computer(request)
    jobs = list(_my_jobs(request))
    return render(request, "printing/public/home.html", _ctx(
        request, jobs=jobs, waiting=[j for j in jobs if j.state == "waiting"], ok=ok, error=error, comp=comp,
        me=comp.owner if comp else None, printers=_public_printers(), packs=PrintPack.objects.filter(active=True),
        upload_ok=ps.public_upload, gateways=_gateways(), checked=voucher, max_mb=ps.max_upload_mb,
        default_printer=ps.upload_printer), status=400 if error and not ok else 200)


# ===================================================================== upload (web / phone printing)
class Upload(View):
    def post(self, request):
        ps = PrintSettings.get()
        if not ps.public_upload:
            return _home_msg(request, error="Web printing is switched off.")
        f = request.FILES.get("file")
        if not f:
            return _home_msg(request, error="Choose a file to print.")
        ext = Path(f.name).suffix.lower()
        if ext not in ALLOWED_UPLOADS:
            return _home_msg(request, error="PDF, photos (JPG / PNG) and text files can be printed from the browser.")
        if f.size > ps.max_upload_mb * 1024 * 1024:
            return _home_msg(request, error=f"File too large (max {ps.max_upload_mb} MB).")
        printer = Printer.objects.filter(pk=request.POST.get("printer"), enabled=True).first() or ps.upload_printer \
            or _public_printers().first()
        if printer is None:
            return _home_msg(request, error="No printer is available.")
        user = None
        uname, pin = request.POST.get("username", "").strip(), request.POST.get("pin", "").strip()
        if uname or pin:
            if _limited(request):
                return _home_msg(request, error="Too many wrong PINs. Wait 10 minutes.")
            user = PrintUser.objects.filter(username__iexact=uname, pin=pin, active=True).first()
            if user is None:
                _fail(request)
                return _home_msg(request, error="User name and PIN do not match.")
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        dest = UPLOAD_DIR / f"{int(time.time())}-{secrets.token_hex(6)}{ext}"
        with open(dest, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        os.chmod(dest, 0o640)
        title = re.sub(r"[^\w .,()\-]", "_", Path(f.name).name)[:120]
        try:
            res = agent("print_submit", path=str(dest), queue=printer.name, user=(user.username if user else "web"),
                        title=title, copies=max(1, min(int(request.POST.get("copies") or 1), 50)),
                        sides="two-sided-long-edge" if request.POST.get("duplex") else "one-sided",
                        color="monochrome" if request.POST.get("mono") else "color", timeout=60)
            job = pipeline.ingest_submitted(res["job_id"], source="web", client_ip=_ip(request), user=user)
        except (AgentError, KeyError, ValueError) as exc:
            return _home_msg(request, error=f"Could not queue the file: {exc}")
        if job is None:
            return _home_msg(request, ok="Sent to the printer.")
        if job.state == "waiting":
            how = "Enter a print voucher below to pay" if job.payer == "voucher" else "Enter your PIN at the printer"
            return _home_msg(request, ok=f"“{title}” is ready: {job.impressions} page(s), "
                                         f"{job.price:g} {settings.CURRENCY}. {how}. Job code: {job.pin}")
        return _home_msg(request, ok=f"“{title}” is printing on {job.printed_on or printer}.")


# ===================================================================== release station
class ReleaseChoose(View):
    def get(self, request):
        return render(request, "printing/public/choose.html", _ctx(request, printers=Printer.objects.filter(enabled=True)))


class ReleaseStation(View):
    """PIN pad on a tablet next to the printer, or on the user's phone after scanning the printer's QR sticker."""

    def _printer(self, token):
        return get_object_or_404(Printer, release_token=token, enabled=True)

    def _jobs_for(self, printer, user=None, job_ids=None):
        qs = PrintJob.objects.filter(state="waiting").select_related("printer")
        qs = qs.filter(user=user) if user else qs.filter(pk__in=job_ids or [])
        return [j for j in qs if j.printer is None or printer in j.printer.release_points() or j.printer_id == printer.pk]

    def get(self, request, token):
        p = self._printer(token)
        auth = request.session.get(f"ehs_rel_{p.pk}")
        jobs, who = [], None
        if auth and auth.get("until", 0) > time.time():
            if auth.get("user"):
                who = PrintUser.objects.filter(pk=auth["user"]).first()
                jobs = self._jobs_for(p, user=who)
            else:
                jobs = self._jobs_for(p, job_ids=auth.get("jobs"))
        return render(request, "printing/public/release.html", _ctx(
            request, p=p, jobs=jobs, who=who, authed=bool(auth and auth.get("until", 0) > time.time()),
            need_voucher=any(j.payer == "voucher" for j in jobs)))

    def post(self, request, token):
        p = self._printer(token)
        key = f"ehs_rel_{p.pk}"
        action = request.POST.get("action", "pin")
        if action == "pin":
            if _limited(request):
                return self._msg(request, p, error="Too many wrong PINs — wait 10 minutes.")
            pin = re.sub(r"\D", "", request.POST.get("pin", ""))
            user = PrintUser.objects.filter(pin=pin, active=True).first() if len(pin) >= 4 else None
            if user is None and len(pin) >= 4:
                user = PrintUser.objects.filter(card_id=request.POST.get("pin", "").strip(), active=True).first() \
                    if request.POST.get("pin", "").strip() else None
            if user:
                request.session[key] = {"user": str(user.pk), "until": time.time() + 120}
                return redirect(f"/print/r/{token}/")
            jobs = list(PrintJob.objects.filter(pin=pin, state="waiting")) if len(pin) >= 4 else []
            if jobs:
                request.session[key] = {"jobs": [str(j.pk) for j in jobs], "until": time.time() + 120}
                return redirect(f"/print/r/{token}/")
            code_voucher = vouchers.lookup(request.POST.get("pin"))
            _fail(request)
            if code_voucher:
                return self._msg(request, p, error="That is a voucher — first enter your job code or PIN, "
                                                   "then the voucher.")
            return self._msg(request, p, error="PIN not recognised.")
        if action == "logout":
            request.session.pop(key, None)
            return redirect(f"/print/r/{token}/")
        auth = request.session.get(key)
        if not auth or auth.get("until", 0) < time.time():
            return self._msg(request, p, error="Session timed out — enter your PIN again.")
        user = PrintUser.objects.filter(pk=auth.get("user")).first() if auth.get("user") else None
        allowed = {str(j.pk): j for j in self._jobs_for(p, user=user, job_ids=auth.get("jobs"))}
        picked = [allowed[i] for i in request.POST.getlist("job") if i in allowed] or list(allowed.values())
        if action == "delete":
            for j in picked:
                pipeline.cancel(j, by="owner at printer")
            request.session.pop(key, None)
            return self._msg(request, p, ok=f"{len(picked)} job(s) deleted.")
        v = None
        code = (request.POST.get("voucher") or "").strip()
        if code:
            if _limited(request, "voucher"):
                return self._msg(request, p, error="Too many wrong voucher codes — wait 10 minutes.")
            v = vouchers.lookup(code)
            if v is None:
                _fail(request, "voucher")
                return self._msg(request, p, error="Voucher code not valid.", keep=True)
        done, errors = 0, []
        for j in picked:
            try:
                pipeline.release(j, by=f"station:{p.name}", voucher=v if (v and (j.payer == "voucher" or code)) else None,
                                 at_printer=p)
                done += 1
            except (ReleaseError, AgentError) as exc:
                errors.append(str(exc))
            if v is not None:
                v.refresh_from_db()
        if not errors:
            request.session.pop(key, None)
        left = f" Voucher balance: {v.balance:g} {v.unit}." if v is not None else ""
        return self._msg(request, p, ok=(f"{done} job(s) printing on {p}.{left}" if done else None),
                         error=" ".join(sorted(set(errors))) or None, keep=bool(errors))

    def _msg(self, request, p, ok=None, error=None, keep=False):
        jobs, who, authed = [], None, False
        auth = request.session.get(f"ehs_rel_{p.pk}")
        if keep and auth and auth.get("until", 0) > time.time():
            authed = True
            who = PrintUser.objects.filter(pk=auth["user"]).first() if auth.get("user") else None
            jobs = self._jobs_for(p, user=who, job_ids=auth.get("jobs"))
        return render(request, "printing/public/release.html", _ctx(
            request, p=p, ok=ok, error=error, jobs=jobs, who=who, authed=authed,
            need_voucher=any(j.payer == "voucher" for j in jobs)), status=200 if ok or not error else 400)


# ===================================================================== installers
def _key_ok(key):
    k = PrintSettings.get().enroll_key
    return bool(key and k and hmac.compare_digest(str(key), k))


class InstallPage(View):
    def get(self, request):
        ua = request.META.get("HTTP_USER_AGENT", "").lower()
        guess = "ios" if ("iphone" in ua or "ipad" in ua) else "android" if "android" in ua else \
            "macos" if "mac os" in ua else "linux" if "linux" in ua else "windows"
        return render(request, "printing/public/install.html", _ctx(
            request, guess=guess, offices=Office.objects.all(),
            departments=Department.objects.filter(active=True).select_related("office", "parent"),
            printers=installers.installable(), host=installers.box_host(request)))


class InstallScript(View):
    def get(self, request, kind):
        key = request.GET.get("k", "")
        key = key if _key_ok(key) else ""
        office, dept = request.GET.get("office", "")[:80], request.GET.get("dept", "")[:200]
        billing = request.GET.get("billing") in ("1", "yes", "on", "true")
        if kind == "windows.ps1":
            body, ctype, fname = installers.windows(request, key=key, office=office, dept=dept, billing=billing), \
                "text/plain; charset=utf-8", "ehs-printers.ps1"
        elif kind == "windows.cmd":
            q = request.GET.copy()
            url = request.build_absolute_uri(f"/print/install/windows.ps1?{q.urlencode()}")
            body, ctype, fname = installers.windows_cmd(url), "application/octet-stream", "Install printers.cmd"
        elif kind in ("macos.command", "linux.sh"):
            os_name = "macos" if kind.startswith("macos") else "linux"
            body = installers.unix(request, os_name, key=key, office=office, dept=dept, billing=billing)
            ctype, fname = "text/x-shellscript", "Install printers.command" if os_name == "macos" else "ehs-printers.sh"
        elif kind == "ios.mobileconfig":
            body, ctype, fname = installers.ios_profile(request, installers.installable()), \
                "application/x-apple-aspen-config", "EasyHotSpot-printers.mobileconfig"
        else:
            return HttpResponse(status=404)
        resp = HttpResponse(body, content_type=ctype)
        resp["Content-Disposition"] = f'attachment; filename="{fname}"'
        return resp


class CatalogAPI(View):
    def get(self, request):
        host = installers.box_host(request)
        if request.GET.get("format") == "tsv":
            return HttpResponse(installers.catalog_tsv(host), content_type="text/plain; charset=utf-8")
        return JsonResponse(installers.catalog(host))


def _find_dept(name, office):
    if not name:
        return None
    name = name.strip()
    for d in Department.objects.filter(active=True).select_related("office", "parent"):
        if d.path.lower() == name.lower():
            return d
    qs = Department.objects.filter(name__iexact=name.split("›")[-1].strip(), active=True)
    if office is not None:
        qs = qs.filter(Q(office=office) | Q(parent__office=office) | Q(office__isnull=True))
    return qs.first()


@method_decorator(csrf_exempt, name="dispatch")
class RegisterAPI(View):
    """The installers call this: register (or update) the computer and get the printers to install."""

    def post(self, request):
        if request.content_type == "application/json":
            try:
                data = json.loads(request.body or b"{}")
            except ValueError:
                return JsonResponse({"error": "bad json"}, status=400)
        else:
            data = request.POST
        st = PrintSettings.get()
        trusted = _key_ok(data.get("key"))
        hostname = re.sub(r"[^\w.\-]", "", str(data.get("hostname") or ""))[:120]
        if not hostname:
            return JsonResponse({"error": "hostname missing"}, status=400)
        office = None
        oname = str(data.get("office") or "").strip()[:80]
        if oname:
            office = Office.objects.filter(name__iexact=oname).first()
            if office is None and trusted:
                office = Office.objects.create(name=oname)
        dept = _find_dept(str(data.get("department") or ""), office)
        if dept is not None and office is None:
            office = dept.office or (dept.root().office if dept.parent_id else None)
        username = re.sub(r"[^\w.@\-\\]", "", str(data.get("user") or ""))[:80]
        username = username.split("\\")[-1]
        owner = None
        if username and username.lower() not in ("root", "administrator", "admin"):
            owner, _ = PrintUser.objects.get_or_create(username=username, defaults={"department": dept})
            changed = []
            if data.get("full_name") and not owner.full_name:
                owner.full_name = str(data["full_name"])[:120]
                changed.append("full_name")
            if dept and not owner.department_id:
                owner.department = dept
                changed.append("department")
            if changed:
                owner.save(update_fields=changed + ["updated"])
        mac = re.sub(r"[^0-9A-Fa-f:\-]", "", str(data.get("mac") or ""))[:17].replace("-", ":").lower()
        comp = None
        if mac:
            comp = Computer.objects.filter(mac=mac).first()
        if comp is None:
            comp = Computer.objects.filter(hostname__iexact=hostname).first()
        asked = str(data.get("billing")).lower() in ("1", "true", "yes", "on")
        new = comp is None
        if new:
            comp = Computer(hostname=hostname)
            comp.billing = asked if trusted else (asked or bool(dept and dept.billing))
            comp.approved = trusted or not st.require_approval
        else:
            if trusted:
                comp.billing = asked
                comp.approved = True
            elif asked:
                comp.billing = True              # anyone may ask to be billed; only IT may switch billing off
        comp.hostname, comp.ip, comp.mac = hostname, _ip(request), mac or comp.mac
        osn = str(data.get("os") or "other")
        comp.os = osn if osn in dict(Computer.OS) else "other"
        comp.os_version = str(data.get("os_version") or "")[:120]
        comp.office = office or comp.office
        comp.department = dept or comp.department
        comp.owner = owner or comp.owner
        comp.last_seen = timezone.now()
        host = installers.box_host(request)
        prs = installers.installable(comp, office)
        comp.printers = [p.name for p in prs]
        comp.save()
        msg = "" if comp.approved else "This computer must be approved by IT before its prints come out."
        if not trusted and not asked and comp.billing:
            msg = (msg + " " if msg else "") + "Prints from this department are billed."
        out = {"computer": str(comp.pk), "approved": comp.approved, "billing": comp.billing, "message": msg.strip(),
               "pin": owner.pin if owner else "", "printers": [installers.printer_urls(host, p) for p in prs]}
        if request.GET.get("format") == "tsv":
            return HttpResponse(installers.register_response_tsv(out), content_type="text/plain; charset=utf-8")
        return JsonResponse(out)


# ===================================================================== buy vouchers online
class Buy(View):
    def post(self, request):
        from apps.billing.models import PaymentGateway
        from apps.billing.services.sales import start_print_payment
        pack = get_object_or_404(PrintPack, pk=request.POST.get("pack"), active=True)
        gw = get_object_or_404(PaymentGateway, pk=request.POST.get("gateway"), enabled=True)
        try:
            p, _ = start_print_payment(gw, pack, phone=request.POST.get("phone", "")[:30], ip=_ip(request),
                                       return_url=request.build_absolute_uri("/print/buy/wait/"))
        except Exception as exc:
            return _home_msg(request, error=f"Could not start the payment: {exc}")
        request.session["ehs_print_pay"] = p.reference
        if p.checkout_url:
            return redirect(p.checkout_url)
        return redirect(f"/print/buy/{p.reference}/")


class BuyWait(View):
    def get(self, request, ref=None):
        from apps.billing.models import Payment
        from apps.billing.services.sales import refresh_payment
        ref = ref or request.session.get("ehs_print_pay")
        p = get_object_or_404(Payment, reference=ref, print_pack__isnull=False)
        p = refresh_payment(p)
        if request.GET.get("format") == "json":
            return JsonResponse({"status": p.status, "code": p.print_voucher.code if p.print_voucher else None})
        return render(request, "printing/public/buy_wait.html", _ctx(
            request, p=p, instructions=(p.raw.get("initiate") or {}).get("instructions")))


from .market_public import urlpatterns as market_urls  # noqa: E402

urlpatterns = market_urls + [
    path("", PublicHome.as_view(), name="print-public"),
    path("upload/", Upload.as_view()),
    path("release/", ReleaseChoose.as_view()),
    path("r/<str:token>/", ReleaseStation.as_view()),
    path("install/", InstallPage.as_view()),
    path("install/<str:kind>", InstallScript.as_view()),
    path("api/catalog", CatalogAPI.as_view()),
    path("api/register", RegisterAPI.as_view()),
    path("buy/", Buy.as_view()),
    path("buy/wait/", BuyWait.as_view()),
    path("buy/<str:ref>/", BuyWait.as_view()),
]
