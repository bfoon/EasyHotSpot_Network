"""Print server — administrator pages (/printing/)."""
import csv
import datetime
import io
import json

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.text import slugify
from django.views import View

from agent.client import AgentError
from apps.core.crud import Col, Crud, SingletonCrud
from apps.core.models import audit, role_of

from .models import (Computer, Department, Office, PrintJob, PrintPack, Printer, PrintSettings, PrintTransaction,
                     PrintUser, PrintVoucher, Statement, VoucherBatch, month_start)
from .services import analytics, installers, pipeline, printers, statements, vouchers
from .services.pipeline import ReleaseError, agent


def _admin(request):
    return role_of(request.user) in ("admin", "superadmin")


def _num(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# ============================================================== overview
class OverviewView(View):
    def get(self, request):
        qs, a, b = analytics.jobs("month")
        s = analytics.summary(qs)
        try:
            status = agent("print_status", timeout=8)
        except AgentError as exc:
            status = {"running": False, "error": str(exc)}
        today, _, _ = analytics.jobs("today")
        d30, a30, b30 = analytics.jobs("30d")
        return render(request, "printing/overview.html", {
            "s": s, "today": analytics.summary(today), "status": status,
            "printers": Printer.objects.all(), "ps": PrintSettings.get(),
            "waiting": PrintJob.objects.filter(state="waiting").select_related("printer", "user")[:12],
            "recent": PrintJob.objects.select_related("printer", "printed_on", "user", "department")[:12],
            "daily": analytics.daily(d30, a30, b30), "depts": analytics.breakdown(qs, "department", 6),
            "users": analytics.breakdown(qs, "user", 6), "insights": analytics.insights(qs, s)[:4],
            "unapproved": Computer.objects.filter(approved=False).count(),
            "printd": _printd_alive(),
        })


def _printd_alive():
    from django.core.cache import cache
    try:
        return cache.get("ehs:printd:beat")
    except Exception:
        return None


# ============================================================== job queue
class JobsView(View):
    def get(self, request):
        qs = PrintJob.objects.select_related("printer", "printed_on", "user", "computer", "department", "voucher")
        state = request.GET.get("state", "")
        if state == "active":
            qs = qs.filter(state__in=("new", "waiting", "released"))
        elif state:
            qs = qs.filter(state=state)
        q = request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(username__icontains=q) | Q(host__icontains=q) |
                           Q(user__full_name__icontains=q) | Q(pin=q) | Q(cups_id=_num(q, -1)))
        if request.GET.get("format") == "json":
            return JsonResponse({"jobs": [{"id": str(j.pk), "cups": j.cups_id, "state": j.state, "title": j.title,
                                           "user": j.username, "pages": j.impressions} for j in qs[:100]]})
        from django.core.paginator import Paginator
        page = Paginator(qs, 50).get_page(request.GET.get("page"))
        counts = dict(PrintJob.objects.values_list("state").annotate(n=Count("id")))
        return render(request, "printing/jobs.html", {"page": page, "state": state, "q": q, "counts": counts,
                                                      "states": PrintJob.STATES})

    def post(self, request):
        job = get_object_or_404(PrintJob, pk=request.POST.get("job"))
        action = request.POST.get("action")
        who = request.user.username
        try:
            if action == "release":
                at = Printer.objects.filter(pk=request.POST.get("at")).first() if request.POST.get("at") else None
                pipeline.release(job, by=f"admin:{who}", override=True, at_printer=at, actor=request)
                messages.success(request, f"Job #{job.cups_id} released.")
            elif action == "cancel":
                pipeline.cancel(job, by=who)
                audit(request, "print_cancel", job)
                messages.success(request, f"Job #{job.cups_id} cancelled.")
            elif action == "refund":
                pipeline.refund(job, by=who)
                audit(request, "print_refund", job)
                messages.success(request, f"Job #{job.cups_id} refunded.")
            elif action == "reprint":
                agent("print_reprint", job_id=job.cups_id)
                audit(request, "print_reprint", job)
                messages.success(request, f"Job #{job.cups_id} sent to the printer again (not billed again).")
            elif action == "retry":
                pipeline.redecide(job)
                messages.info(request, "Rules applied again.")
        except (ReleaseError, AgentError, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect(request.POST.get("next") or "/printing/jobs/")


# ============================================================== printers
class PrinterCrud(Crud):
    model = Printer
    slug = "printers"
    title = "Printers"
    icon = "bi-printer-fill"
    list_template = "printing/printers.html"
    form_template = "printing/printer_form.html"
    fields = ["name", "display_name", "kind", "device_uri", "driver", "location", "office", "department", "mode",
              "shared", "enabled", "is_colour", "duplex", "price_mono", "price_colour", "duplex_discount", "cost_mono",
              "cost_colour", "force_mono", "force_duplex", "duplex_over", "max_job_pages"]
    sections = [("Printer", ["name", "display_name", "kind", "device_uri", "driver", "location", "office", "department",
                             "is_colour", "duplex", "shared", "enabled"]),
                ("Release, prices & rules", ["mode", "price_mono", "price_colour", "duplex_discount", "cost_mono",
                                             "cost_colour", "force_mono", "force_duplex", "duplex_over", "max_job_pages"])]
    readonly_after_create = ["name"]

    @classmethod
    def before_save(cls, request, obj, created):
        if created:
            obj.name = slugify(obj.name or obj.display_name)[:60] or "printer"
            if not obj.mode:
                obj.mode = PrintSettings.get().default_mode
        if obj.kind == "printer" and not obj.device_uri:
            raise ValidationError({"device_uri": "Pick a discovered printer, probe an IP address or enter a URI"})

    @classmethod
    def after_save(cls, request, obj, created):
        if obj.kind == "pool":
            ids = request.POST.getlist("members")
            obj.members.set(Printer.objects.filter(pk__in=ids, kind="printer").exclude(pk=obj.pk))
        err = printers.provision(obj)
        if err:
            messages.warning(request, f"Saved, but the print server said: {err}")
        else:
            messages.info(request, "Print server updated — computers and phones can see the printer now.")

    @classmethod
    def extra_context(cls, request, obj):
        if obj is None:
            return {}
        return {"all_printers": Printer.objects.filter(kind="printer").exclude(pk=obj.pk)}


class PrinterAction(View):
    def post(self, request, pk):
        p = get_object_or_404(Printer, pk=pk)
        action = request.POST.get("action")
        try:
            if action == "test":
                agent("print_testpage", queue=p.name, timeout=60)
                messages.success(request, f"Test page sent to {p}.")
            elif action in ("pause", "resume"):
                agent("print_modify", name=p.name, enabled=action == "resume", accepting=action == "resume")
                Printer.objects.filter(pk=p.pk).update(enabled=action == "resume")
                messages.success(request, f"{p} {'resumed' if action == 'resume' else 'paused'}.")
            elif action == "provision":
                err = printers.provision(p)
                (messages.error if err else messages.success)(request, err or f"{p} recreated on the print server.")
            elif action == "remove":
                err = printers.remove(p)
                if err:
                    messages.error(request, err)
                else:
                    audit(request, "printer_remove", p)
                    p.delete()
                    messages.success(request, "Printer removed.")
                    return redirect("/printing/printers/")
        except AgentError as exc:
            messages.error(request, str(exc))
        return redirect("/printing/printers/")


class PrinterTools(View):
    """JSON helpers for the printer form: discover, probe an address, search drivers."""

    def get(self, request):
        what = request.GET.get("what")
        try:
            if what == "discover":
                return JsonResponse(agent("print_discover", timeout=60))
            if what == "probe":
                return JsonResponse(agent("print_probe", host=request.GET.get("host", ""), timeout=40))
            if what == "drivers":
                return JsonResponse(agent("print_drivers", search=request.GET.get("q", ""), timeout=120))
            if what == "sync":
                return JsonResponse(printers.sync_state())
        except AgentError as exc:
            return JsonResponse({"error": str(exc)}, status=502)
        return JsonResponse({"error": "unknown"}, status=400)


class PrinterSticker(View):
    """A4 PDF: QR stickers to put on each printer — scan to release, or to install the printer."""

    def get(self, request, pk=None):
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas
        from apps.hotspot.services.printing import _qr
        host = request.get_host()
        items = [get_object_or_404(Printer, pk=pk)] if pk else list(Printer.objects.filter(enabled=True))
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        w, h = A4
        cw, ch = (w - 20 * mm) / 2, (h - 20 * mm) / 3
        for i, p in enumerate(items):
            if i and i % 6 == 0:
                c.showPage()
            k = i % 6
            x, y = 10 * mm + (k % 2) * cw, h - 10 * mm - (k // 2 + 1) * ch
            c.setDash(2, 2)
            c.rect(x + 2, y + 2, cw - 4, ch - 4)
            c.setDash()
            c.setFont("Helvetica-Bold", 15)
            c.drawCentredString(x + cw / 2, y + ch - 14 * mm, str(p)[:34])
            c.setFont("Helvetica", 9)
            c.drawCentredString(x + cw / 2, y + ch - 19 * mm, (p.location or "")[:50])
            url = f"http://{host}/print/r/{p.release_token}/"
            c.drawImage(_qr(url), x + cw / 2 - 25 * mm, y + 22 * mm, 50 * mm, 50 * mm)
            c.setFont("Helvetica-Bold", 11)
            c.drawCentredString(x + cw / 2, y + 16 * mm, {"pin": "Scan & enter your PIN to print",
                                                          "voucher": "Scan & enter your voucher to print"}.get(
                p.mode, "Scan to collect your prints"))
            c.setFont("Helvetica", 8)
            c.drawCentredString(x + cw / 2, y + 10 * mm, url)
        c.save()
        resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
        resp["Content-Disposition"] = 'inline; filename="printer-stickers.pdf"'
        return resp


# ============================================================== people & places
class OfficeCrud(Crud):
    model = Office
    slug = "offices"
    title = "Offices"
    icon = "bi-building"
    fields = ["name", "address", "notes"]
    columns = ["name", "address", Col("n_printers", "Printers")]
    search = ["name", "address"]

    @classmethod
    def queryset(cls, request):
        return Office.objects.annotate(n_printers=Count("printers", distinct=True)).order_by("name")


class DepartmentCrud(Crud):
    model = Department
    slug = "departments"
    title = "Offices, departments & units"
    icon = "bi-diagram-2"
    list_template = "printing/departments.html"
    fields = ["office", "parent", "name", "code", "billing", "monthly_budget", "monthly_pages", "manager_email", "active"]
    columns = [Col("path", "Department / unit"), "code", "billing", Col("monthly_budget", money=True), "monthly_pages",
               "manager_email"]
    search = ["name", "code", "office__name"]
    help = ("Build your tree: Office → Department → Unit. Computers and people belong to a department or unit; "
            "a unit's prints roll up into its department's statement.")

    @classmethod
    def queryset(cls, request):
        return Department.objects.select_related("office", "parent", "parent__parent").order_by("office__name", "name")


class ComputerCrud(Crud):
    model = Computer
    slug = "computers"
    title = "Computers & phones"
    icon = "bi-pc-display"
    list_template = "printing/computers.html"
    live = 20          # new computers wait for approval here
    fields = ["hostname", "ip", "mac", "os", "office", "department", "billing", "owner", "approved", "notes"]
    columns = ["hostname", "ip", "os", Col("department__path", "Department"), "owner", "billing", "approved",
               Col("last_seen", "Last print", fmt=lambda v, o: timezone.localtime(v).strftime("%d %b %H:%M") if v else "—")]
    search = ["hostname", "ip", "mac", "owner__username", "owner__full_name"]
    help = "Registered by the printer installer. Every job is traced to its computer, its department and its office."
    order = ["approved", "hostname"]

    @classmethod
    def after_save(cls, request, obj, created):
        if obj.approved:
            for j in PrintJob.objects.filter(computer=obj, state="waiting"):
                pipeline.redecide(j)


class ComputerApprove(View):
    def post(self, request, pk):
        c = get_object_or_404(Computer, pk=pk)
        c.approved = request.POST.get("approve", "1") == "1"
        c.save(update_fields=["approved", "updated"])
        audit(request, "computer_approve" if c.approved else "computer_block", c)
        if c.approved:
            for j in PrintJob.objects.filter(computer=c, state="waiting"):
                pipeline.redecide(j)
        messages.success(request, f"{c} {'approved' if c.approved else 'blocked'}.")
        return redirect(request.POST.get("next") or "/printing/computers/")


class UserCrud(Crud):
    model = PrintUser
    slug = "users"
    title = "Print users"
    icon = "bi-person-vcard"
    list_template = "printing/users.html"
    live = 30
    fields = ["username", "full_name", "email", "phone", "department", "pin", "card_id", "billing", "monthly_pages",
              "allow_colour", "active"]
    columns = ["username", "full_name", Col("department__path", "Department"), "billing",
               Col("balance", money=True), "monthly_pages", "allow_colour", "active"]
    search = ["username", "full_name", "email", "card_id"]
    help = "Created automatically on a person's first print (or by the installer). Each has a private release PIN."


class UserTopup(View):
    def post(self, request, pk):
        if not _admin(request):
            return HttpResponseForbidden()
        u = get_object_or_404(PrintUser, pk=pk)
        try:
            amount = float(request.POST.get("amount") or 0)
        except ValueError:
            amount = 0
        if amount:
            vouchers.topup_user(u, amount, by=request.user, note=request.POST.get("note", "")[:120])
            audit(request, "print_topup", u, amount=amount)
            messages.success(request, f"{u}: balance changed by {amount:,.2f}.")
            for j in PrintJob.objects.filter(user=u, state="waiting"):
                pipeline.redecide(j)
        if request.POST.get("new_pin"):
            u.pin = ""
            u.save()
            messages.success(request, f"New PIN for {u}: {u.pin}")
        return redirect(request.POST.get("next") or "/printing/users/")


class PackCrud(Crud):
    model = PrintPack
    slug = "packs"
    title = "Print packs (sold online & at the counter)"
    icon = "bi-bag"
    fields = ["name", "kind", "value", "price", "active", "sort"]
    columns = ["name", "kind", "value", Col("price", money=True), "active"]


class SettingsCrud(SingletonCrud):
    model = PrintSettings
    slug = "settings"
    title = "Print settings"
    icon = "bi-sliders"
    fields = ["zones", "allow_from", "default_mode", "hold_hours", "pin_length", "pin_in_job_name", "smart_colour",
              "auto_users", "require_approval", "enroll_key", "paper_cost", "colour_units", "public_upload",
              "upload_printer", "max_upload_mb", "low_toner_pct", "statements_email", "co2_per_sheet_g"]
    sections = [("Who can print", ["zones", "allow_from", "require_approval", "auto_users", "enroll_key"]),
                ("Release & policies", ["default_mode", "hold_hours", "pin_length", "pin_in_job_name", "smart_colour",
                                        "public_upload", "upload_printer", "max_upload_mb"]),
                ("Costing", ["paper_cost", "colour_units", "co2_per_sheet_g", "low_toner_pct", "statements_email"])]
    help = "Changing who can print updates the firewall and the print server at the next Apply."

    @classmethod
    def before_save(cls, request, obj, created):
        bad = [z for z in obj.zone_list() if z not in ("lan", "mgmt", "hotspot")]
        if bad:
            raise ValidationError({"zones": f"Unknown zone(s): {', '.join(bad)} — use lan, mgmt, hotspot"})


# ============================================================== vouchers
class VouchersView(View):
    def get(self, request):
        code = request.GET.get("code", "").strip()
        found = vouchers.lookup(code) if code else None
        batches = VoucherBatch.objects.annotate(
            n=Count("vouchers"), used=Count("vouchers", filter=Q(vouchers__first_used__isnull=False)),
            sold_n=Count("vouchers", filter=Q(vouchers__sold=True)))[:100]
        return render(request, "printing/vouchers.html", {
            "batches": batches, "found": found, "code": code, "packs": PrintPack.objects.all(),
            "found_jobs": found.jobs.select_related("printed_on")[:20] if found else [],
            "online": PrintVoucher.objects.filter(pack__isnull=False).select_related("pack")[:20]})

    def post(self, request):
        action = request.POST.get("action")
        if action == "create":
            try:
                b = vouchers.create_batch(
                    name=request.POST.get("name") or f"Print vouchers {timezone.localdate():%d %b}",
                    kind=request.POST.get("kind", "pages"), value=request.POST.get("value") or 10,
                    price=request.POST.get("price") or 0, quantity=max(1, min(_num(request.POST.get("quantity"), 10), 2000)),
                    valid_days=_num(request.POST.get("valid_days")), user=request.user,
                    sold=request.POST.get("sold") == "on")
            except Exception as exc:
                messages.error(request, f"Could not create vouchers: {exc}")
                return redirect("/printing/vouchers/")
            audit(request, "print_vouchers", b, quantity=b.quantity)
            messages.success(request, f"{b.quantity} vouchers created.")
            return redirect(f"/printing/vouchers/{b.pk}/")
        if action == "block":
            v = get_object_or_404(PrintVoucher, pk=request.POST.get("voucher"))
            v.active = not v.active
            v.save(update_fields=["active", "updated"])
            messages.success(request, f"Voucher {v} {'unblocked' if v.active else 'blocked'}.")
            return redirect(f"/printing/vouchers/?code={v.code}")
        return redirect("/printing/vouchers/")


class BatchView(View):
    def get(self, request, pk):
        b = get_object_or_404(VoucherBatch, pk=pk)
        if request.GET.get("format") == "pdf":
            return _voucher_pdf(request, b)
        if request.GET.get("format") == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="print-vouchers-{slugify(b.name)}.csv"'
            w = csv.writer(resp)
            w.writerow(["code", "kind", "value", "balance", "price", "sold", "first_used"])
            for v in b.vouchers.order_by("code"):
                w.writerow([v.code, v.kind, v.value, v.balance, v.price, v.sold, v.first_used or ""])
            return resp
        return render(request, "printing/batch.html", {"b": b, "vouchers": b.vouchers.order_by("code")})

    def post(self, request, pk):
        b = get_object_or_404(VoucherBatch, pk=pk)
        if request.POST.get("action") == "sold":
            n = vouchers.mark_sold(b, request.user)
            messages.success(request, f"{n} vouchers marked sold and booked in Sales.")
        return redirect(f"/printing/vouchers/{b.pk}/")


def _voucher_pdf(request, b):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from apps.core.models import ApplianceSettings
    from apps.hotspot.services.printing import _qr
    biz = ApplianceSettings.get().business_name
    host = request.get_host()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    pw, ph = A4
    cols, rows, m = 3, 8, 8 * mm
    cw, rh = (pw - 2 * m) / cols, (ph - 2 * m) / rows
    for i, v in enumerate(b.vouchers.order_by("code")):
        if i and i % (cols * rows) == 0:
            c.showPage()
        k = i % (cols * rows)
        x, y = m + (k % cols) * cw, ph - m - (k // cols + 1) * rh
        c.setDash(2, 2)
        c.setStrokeColor(HexColor("#9a9a9a"))
        c.rect(x + 1, y + 1, cw - 2, rh - 2)
        c.setDash()
        c.setFillColor(HexColor("#1f4e79"))
        c.rect(x + 1, y + rh - 7 * mm, cw - 2, 6 * mm - 1, fill=1, stroke=0)
        c.setFillColor(HexColor("#ffffff"))
        c.setFont("Helvetica-Bold", 7.5)
        c.drawString(x + 3 * mm, y + rh - 5 * mm, f"{biz[:22]} · PRINT")
        val = f"{v.value:g} pages" if v.kind == "pages" else f"{v.value:g} {settings.CURRENCY}"
        c.drawRightString(x + cw - 3 * mm, y + rh - 5 * mm, val)
        c.setFillColor(HexColor("#111111"))
        c.setFont("Courier-Bold", 12.5)
        c.drawString(x + 3 * mm, y + rh - 14 * mm, " ".join(v.code[i:i + 5] for i in range(0, len(v.code), 5)))
        c.setFont("Helvetica", 6.5)
        c.drawString(x + 3 * mm, y + 9 * mm, "Print: enter this code at the printer")
        c.drawString(x + 3 * mm, y + 5.5 * mm, f"or at http://{host}/print/")
        if v.price:
            c.drawString(x + 3 * mm, y + 2.5 * mm, f"Price {v.price:g} {settings.CURRENCY}")
        c.drawImage(_qr(f"http://{host}/print/?v={v.code}"), x + cw - 19 * mm, y + 2 * mm, 16 * mm, 16 * mm)
    c.save()
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="print-vouchers-{slugify(b.name)}.pdf"'
    return resp


# ============================================================== analytics
def _filters(request):
    f = {k: request.GET.get(k) for k in ("department", "office", "user", "computer", "printer") if request.GET.get(k)}
    start = end = None
    try:
        if request.GET.get("from") and request.GET.get("to"):
            start = datetime.date.fromisoformat(request.GET["from"])
            end = datetime.date.fromisoformat(request.GET["to"])
    except ValueError:
        pass
    return request.GET.get("period", "30d"), start, end, f


ENTITY = {"department": Department, "office": Office, "user": PrintUser, "computer": Computer, "printer": Printer}


class AnalyticsView(View):
    def get(self, request, kind=None, pk=None):
        period, start, end, f = _filters(request)
        entity = None
        if kind:
            if kind not in ENTITY:
                from django.http import Http404
                raise Http404
            entity = get_object_or_404(ENTITY[kind], pk=pk)
            f[kind] = str(pk)
        qs, a, b = analytics.jobs(period, start, end, **f)
        group = request.GET.get("group") or {"department": "user", "office": "department", "user": "computer",
                                              "computer": "user", "printer": "user"}.get(kind, "department")
        if group not in analytics.DIMS:
            group = "department"
        rows = analytics.breakdown(qs, group, 200, order="-charged" if request.GET.get("sort") == "money" else "-imp")
        if request.GET.get("format") == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="print-{group}-{period}.csv"'
            w = csv.writer(resp)
            w.writerow([analytics.DIMS[group][2], "jobs", "pages", "colour pages", "sheets", "cost", "charged",
                        "colour %", "double-sided %", "share %"])
            for r in rows:
                w.writerow([r["label"], r["jobs"], r["imp"], r["col"], r["sheets"], r["cost"], r["charged"],
                            r["colour_pct"], r["duplex_pct"], r["share"]])
            return resp
        if request.GET.get("format") == "jobs":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="print-jobs-{period}.csv"'
            w = csv.writer(resp)
            w.writerow(["time", "state", "user", "full name", "computer", "department", "office", "printer", "document",
                        "pages", "copies", "colour pages", "double-sided", "sheets", "coverage %", "cost", "price",
                        "charged", "paid by", "voucher", "source"])
            for j in qs.select_related("user", "computer", "department", "office", "printed_on", "printer", "voucher") \
                    .order_by("created")[:100000]:
                w.writerow([timezone.localtime(j.created).isoformat(timespec="seconds"), j.state, j.username,
                            j.user.full_name if j.user else "", j.computer or j.host, j.department.path if j.department else "",
                            j.office or "", j.printed_on or j.printer or j.queue, j.title, j.pages, j.copies,
                            j.colour_impressions, j.duplex, j.sheets, j.coverage or "", j.cost, j.price, j.charged,
                            j.payer, j.voucher or "", j.source])
            return resp
        s = analytics.summary(qs)
        ctx = {"s": s, "rows": rows, "group": group, "groups": [(k, v[2]) for k, v in analytics.DIMS.items()],
               "period": period, "periods": analytics.PERIODS, "a": a, "b": b - datetime.timedelta(seconds=1),
               "daily": analytics.daily(qs, a, b), "heat": analytics.heatmap(qs), "insights": analytics.insights(qs, s),
               "entity": entity, "kind": kind, "filters": f, "qs_base": request.GET.urlencode(),
               "jobs": qs.select_related("printed_on", "printer", "user", "computer")[:30],
               "by_printer": analytics.breakdown(qs, "printer", 10), "by_source": analytics.breakdown(qs, "source", 5),
               "by_payer": analytics.breakdown(qs, "payer", 5)}
        if kind == "user":
            ctx["tx"] = PrintTransaction.objects.filter(user=entity)[:20]
        if kind == "department":
            ctx["units"] = Department.objects.filter(parent=entity)
        return render(request, "printing/analytics.html", ctx)


# ============================================================== statements
class StatementsView(View):
    def get(self, request, pk=None):
        try:
            month = datetime.date.fromisoformat((request.GET.get("month") or "") + "-01")
        except ValueError:
            month = month_start()
        if pk:
            d = get_object_or_404(Department, pk=pk)
            tot, users, prs, units = statements.department_month(d, month)
            return render(request, "printing/statement.html", {"d": d, "month": month, "t": tot, "users": users,
                                                               "printers": prs, "units": units})
        rows = []
        for d in Department.objects.filter(parent__isnull=True).select_related("office"):
            tot, *_ = statements.department_month(d, month)
            rows.append({"d": d, **tot})
        months = [(month_start() - datetime.timedelta(days=31 * i)).replace(day=1) for i in range(12)]
        return render(request, "printing/statements.html", {"rows": rows, "month": month, "months": months,
                                                            "total": {k: sum((r[k] or 0) for r in rows)
                                                                      for k in ("jobs", "imp", "col", "cost", "charged")},
                                                            "saved": Statement.objects.filter(month=month)})

    def post(self, request, pk=None):
        try:
            month = datetime.date.fromisoformat(request.POST.get("month", "") + "-01")
        except ValueError:
            month = month_start()
        res = statements.close_month(month)
        messages.success(request, f"{res['statements']} statements saved, {res['mailed']} e-mailed.")
        return redirect(f"/printing/statements/?month={month:%Y-%m}")


# ============================================================== installers (admin)
class InstallView(View):
    def get(self, request):
        ps = PrintSettings.get()
        if not ps.enroll_key:
            ps.save()
        host = installers.box_host(request)
        return render(request, "printing/install_admin.html", {
            "ps": ps, "host": host, "offices": Office.objects.all(),
            "departments": Department.objects.filter(active=True).select_related("office", "parent"),
            "printers": Printer.objects.filter(enabled=True), "status": _safe_status()})


def _safe_status():
    try:
        return agent("print_status", timeout=8)
    except AgentError as exc:
        return {"running": False, "error": str(exc)}


from .market_views import urlpatterns as market_urls  # noqa: E402

urlpatterns = market_urls + [
    path("", OverviewView.as_view(), name="printing"),
    path("jobs/", JobsView.as_view()),
    path("printers/tools/", PrinterTools.as_view()),
    path("printers/stickers.pdf", PrinterSticker.as_view()),
    path("printers/<uuid:pk>/sticker.pdf", PrinterSticker.as_view()),
    path("printers/<uuid:pk>/action/", PrinterAction.as_view()),
    *PrinterCrud.urls(),
    *OfficeCrud.urls(),
    *DepartmentCrud.urls(),
    path("computers/<uuid:pk>/approve/", ComputerApprove.as_view()),
    *ComputerCrud.urls(),
    path("users/<uuid:pk>/topup/", UserTopup.as_view()),
    *UserCrud.urls(),
    *PackCrud.urls(),
    *SettingsCrud.urls(),
    path("vouchers/", VouchersView.as_view()),
    path("vouchers/<uuid:pk>/", BatchView.as_view()),
    path("analytics/", AnalyticsView.as_view()),
    path("analytics/<str:kind>/<uuid:pk>/", AnalyticsView.as_view()),
    path("statements/", StatementsView.as_view()),
    path("statements/<uuid:pk>/", StatementsView.as_view()),
    path("install/", InstallView.as_view()),
]
