"""Business pages: /files/business/… — the overview, staff, payroll, My payslips and the settings.
Invoices, quotes, customers and expenses are in views_books.py."""
import datetime
import io
import json
import uuid

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import audit
from apps.files import access

from . import docs, rules, services
from .models import BusinessSettings, Loan, PayRun, Payslip, Staff


def need(kind="any"):
    """payroll | books | any (either) | me (anyone with a box account who may use the file server)."""
    def deco(view):
        def wrapped(request, *a, **kw):
            u = request.user
            if not u.is_authenticated:
                return redirect_to_login(request.get_full_path())
            ok = {"payroll": services.can_payroll, "books": services.can_books,
                  "any": lambda x: services.can_payroll(x) or services.can_books(x),
                  "me": lambda x: access.can_use(x) or Staff.objects.filter(user=x).exists()}[kind](u)
            if not ok:
                return render(request, "business/no_access.html", {"kind": kind}, status=403)
            try:
                return view(request, *a, **kw)
            except services.BizError as e:
                if request.headers.get("Accept", "").startswith("application/json") or request.content_type == "application/json":
                    return JsonResponse({"ok": False, "error": str(e)}, status=400)
                messages.error(request, str(e))
                return redirect(request.META.get("HTTP_REFERER") or request.path)
        wrapped.__name__ = view.__name__
        return wrapped
    return deco


def _ctx(request, tab, **kw):
    u = request.user
    return {"tab": tab, "cur": rules.currency(), "st": BusinessSettings.get(), "can_payroll": services.can_payroll(u),
            "can_books": services.can_books(u), "is_admin": services._admin(u), **kw}


def _get(model, pk):
    try:
        uuid.UUID(str(pk))
    except ValueError:
        raise Http404
    obj = model.objects.filter(pk=pk).first()
    if obj is None:
        raise Http404
    return obj


def _base(request):
    from apps.files.api import _public_base
    return _public_base(request)


def _json(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        return {}


# ─────────────────────────── overview ───────────────────────────
def overview(request):
    u = request.user
    if u.is_authenticated and not (services.can_payroll(u) or services.can_books(u)):
        return redirect("/files/business/me/")              # everyone else: their own payslips
    return _overview(request)


@need("any")
def _overview(request):
    today = timezone.localdate()
    y, m = today.year, today.month
    months = [services.month_figures(a, b) for a, b in services.months_back(y, m, 12)]
    this, last = months[-1], months[-2]
    peak = max([1] + [float(x["in"]) for x in months] + [float(x["out"]) for x in months])
    for x in months:
        x["h_in"], x["h_out"] = round(float(x["in"]) / peak * 100, 1), round(float(x["out"]) / peak * 100, 1)
    from .models import Expense, Invoice
    nxt = PayRun.objects.filter(status="draft").order_by("year", "month").first()
    return render(request, "business/overview.html", _ctx(
        request, "overview", months=months, this=this, last=last, owed=services.outstanding(), next_run=nxt,
        staff_n=Staff.objects.filter(active=True).count(),
        recent_invoices=Invoice.objects.exclude(status="draft").order_by("-updated")[:6],
        recent_expenses=Expense.objects.order_by("-date", "-created")[:6],
        last_run=PayRun.objects.exclude(status="draft").first(),
        cats=_cats(y, m)))


def _cats(y, m):
    from django.db.models import Sum
    from .models import Expense
    first, last = rules.month_range(y, m)
    rows = (Expense.objects.filter(date__gte=first, date__lte=last).values("category").annotate(s=Sum("amount"))
            .order_by("-s"))[:6]
    total = sum((r["s"] for r in rows), rules.D0) or 1
    return [{"name": r["category"], "amount": r["s"], "pct": round(float(r["s"]) / float(total) * 100)} for r in rows]


# ─────────────────────────── staff ───────────────────────────
@need("payroll")
def staff_list(request):
    show = request.GET.get("show", "active")
    qs = Staff.objects.all() if show == "all" else Staff.objects.filter(active=True)
    return render(request, "business/staff_list.html", _ctx(request, "staff", staff=qs, show=show,
                                                               total=sum((s.basic for s in qs), rules.D0)))


@need("payroll")
def staff_edit(request, pk=None):
    s = _get(Staff, pk) if pk else Staff(staff_no=services.staff_no_next(), start_date=timezone.localdate())
    if request.method == "POST":
        d = request.POST
        if d.get("action") == "loan" and s.pk:
            amount, monthly = rules.r2(d.get("amount")), rules.r2(d.get("monthly"))
            if amount <= 0 or monthly <= 0:
                raise services.BizError("Give the amount and what is paid back each month.")
            start = services._date(d.get("start")) or timezone.localdate().replace(day=1)
            Loan.objects.create(staff=s, title=(d.get("title") or "Salary advance")[:80], amount=amount,
                                monthly=min(monthly, amount), start=start, note=d.get("note", "")[:200])
            audit(request, "business.loan", s, amount=str(amount))
            messages.success(request, f"{s.name}: {rules.money(amount, rules.currency())} — "
                                      f"{rules.money(min(monthly, amount), rules.currency())} a month from {start:%B %Y}.")
            return redirect(f"/files/business/staff/{s.pk}/")
        if d.get("action") == "loan_stop" and s.pk:
            Loan.objects.filter(staff=s, pk=d.get("loan")).update(active=False)
            return redirect(f"/files/business/staff/{s.pk}/")
        for f in ("staff_no", "name", "email", "phone", "position", "department", "bank_name", "account_no", "mobile_no",
                  "tin", "pension_no", "notes"):
            setattr(s, f, d.get(f, "").strip()[:Staff._meta.get_field(f).max_length or 2000])
        if not s.name:
            raise services.BizError("Their name, please.")
        if s.email and ("@" not in s.email or " " in s.email):
            raise services.BizError("That email address does not look right.")
        s.basic = max(rules.D0, rules.r2(d.get("basic")))
        s.pay_method = d.get("pay_method") if d.get("pay_method") in dict(Staff.PAY) else "bank"
        s.start_date, s.end_date = services._date(d.get("start_date")), services._date(d.get("end_date"))
        s.active, s.pension, s.tax = bool(d.get("active")), bool(d.get("pension")), bool(d.get("tax"))
        s.allowances = _rows(d, "al", taxable=True)
        s.deductions = _rows(d, "de")
        s.user = _user(d.get("user"))
        s.person_id = _person(d.get("person"))
        s.save()
        audit(request, "business.staff", s, name=s.name)
        _recalc_drafts()
        messages.success(request, f"{s.name} saved.")
        return redirect("/files/business/staff/" + ("" if not pk else f"{s.pk}/"))
    from django.contrib.auth import get_user_model
    accounts = (get_user_model().objects.filter(is_active=True).order_by("first_name", "username")[:300])
    people = []
    try:
        from apps.iot.models import Person
        people = list(Person.objects.filter(active=True).order_by("name")[:300])
    except Exception:                                       # noqa: BLE001
        pass
    slips = (Payslip.objects.filter(staff=s, run__status__in=("approved", "paid")).select_related("run")[:24]
             if s.pk else [])
    return render(request, "business/staff_edit.html", _ctx(request, "staff", s=s, accounts=accounts, people=people,
                                                              slips=slips, loans=s.loans.all() if s.pk else [],
                                                              today=timezone.localdate()))


def _rows(d, prefix, taxable=False):
    names, amounts = d.getlist(f"{prefix}_name"), d.getlist(f"{prefix}_amount")
    taxed = d.getlist(f"{prefix}_untaxed")
    out = []
    for i, (n, a) in enumerate(zip(names, amounts)):
        a = rules.r2(a)
        if n.strip() and a > 0:
            row = {"name": n.strip()[:60], "amount": str(a)}
            if taxable:
                row["taxable"] = str(i) not in taxed
            out.append(row)
    return out[:12]


def _user(v):
    from django.contrib.auth import get_user_model
    try:
        return get_user_model().objects.filter(pk=int(v), is_active=True).first() if v else None
    except (TypeError, ValueError):
        return None


def _person(v):
    try:
        from apps.iot.models import Person
        return Person.objects.filter(pk=v).values_list("pk", flat=True).first() if v else None
    except Exception:                                       # noqa: BLE001
        return None


def _recalc_drafts():
    for run in PayRun.objects.filter(status="draft"):
        services.recalc(run)


# ─────────────────────────── payroll ───────────────────────────
@need("payroll")
def runs(request):
    if request.method == "POST":
        try:
            y, m = (int(x) for x in request.POST.get("month", "").split("-"))
        except ValueError:
            raise services.BizError("Pick a month.")
        run = services.new_run(request.user, y, m, request.POST.get("title", "").strip())
        audit(request, "business.payrun", run, period=run.period)
        return redirect(f"/files/business/payroll/{run.pk}/")
    today = timezone.localdate()
    return render(request, "business/runs.html", _ctx(request, "payroll", runs=PayRun.objects.all()[:60],
                                                        default=f"{today:%Y-%m}", staff_n=Staff.objects.filter(active=True).count()))


@need("payroll")
def run_page(request, pk):
    run = _get(PayRun, pk)
    slips = list(run.slips.select_related("staff", "file"))
    for x in slips:
        x.other = x.deductions - x.paye - x.pension_employee         # loans, recurring and one-off deductions
    from apps.core.services import mail
    return render(request, "business/run.html", _ctx(request, "payroll", run=run, slips=slips, t=run.totals,
                                                       mail_ready=mail.ready(),
                                                       missing=[s for s in Staff.objects.filter(active=True)
                                                                if rules.employed_in(s, run.year, run.month)
                                                                and not any(x.staff_id == s.pk for x in slips)],
                                                       emailable=sum(1 for s in slips if s.staff.email),
                                                       emailed=any(s.emailed_at for s in slips)))


@require_POST
@need("payroll")
def run_act(request, pk):
    run = _get(PayRun, pk)
    d = request.POST
    act = d.get("action")
    if act == "slip":                                       # one payslip's inputs (the page saves as you type)
        slip = run.slips.select_related("staff").filter(pk=d.get("slip")).first()
        if slip is None:
            raise Http404
        body = _json(request) if request.content_type == "application/json" else {
            "unpaid_days": d.get("unpaid_days"), "overtime_hours": d.get("overtime_hours"), "bonus": d.get("bonus"),
            "note": d.get("note"), "extra": json.loads(d.get("extra") or "[]")}
        slip = services.set_inputs(run, slip, body)
        run.refresh_from_db()
        return JsonResponse({"ok": True, "slip": _slip_json(slip), "totals": run.totals})
    if act == "days":
        run.working_days = max(1, min(31, int(rules.dec(d.get("working_days"), rules.dec(run.working_days)))))
        run.pay_date = services._date(d.get("pay_date")) or run.pay_date
        run.save(update_fields=["working_days", "pay_date", "updated"])
        services.recalc(run)
        messages.success(request, "Working days and pay date saved.")
    elif act == "add":
        s = Staff.objects.filter(pk=d.get("staff")).first()
        if s is not None and run.status == "draft":
            Payslip.objects.get_or_create(run=run, staff=s)
            services.recalc(run)
    elif act == "remove":
        if run.status == "draft":
            run.slips.filter(pk=d.get("slip")).delete()
            services.recalc(run)
    elif act == "recalc":
        services.recalc(run)
        messages.success(request, "Worked out again with the staff records and the rules as they are now.")
    elif act == "approve":
        services.approve(run, request.user, _base(request))
        audit(request, "business.payrun.approve", run, period=run.period, net=run.totals.get("net"))
        messages.success(request, f"{run.period} approved: {run.totals.get('people')} payslips issued and kept in Files.")
    elif act == "reopen":
        services.reopen(run, request.user, d.get("reason", ""))
        audit(request, "business.payrun.reopen", run, reason=d.get("reason", ""))
        messages.success(request, "Back to a draft. The payslips issued before are marked as withdrawn.")
    elif act == "paid":
        services.mark_paid(run, services._date(d.get("pay_date")))
        audit(request, "business.payrun.paid", run)
        messages.success(request, f"{run.period} marked as paid.")
    elif act == "email":
        only = set(d.getlist("slip")) or None
        sent, failed = services.email_slips(run, only)
        audit(request, "business.payslips.email", run, sent=sent, failed=failed)
        if failed:
            messages.warning(request, f"{sent} payslip(s) emailed, {failed} failed — the reason is next to each name.")
        else:
            messages.success(request, f"{sent} payslip(s) emailed.")
    elif act == "sheet":
        f = services.register_to_sheet(run, request.user)
        return redirect(f"/files/office/sheet/{f.pk}/")
    elif act == "delete" and run.status == "draft":
        run.delete()
        messages.success(request, "Draft deleted.")
        return redirect("/files/business/payroll/")
    return redirect(f"/files/business/payroll/{run.pk}/")


def _slip_json(s):
    return {"id": str(s.pk), "gross": str(s.gross), "paye": str(s.paye), "pension": str(s.pension_employee),
            "deductions": str(s.deductions), "other": str(s.deductions - s.paye - s.pension_employee), "net": str(s.net),
            "problems": s.problems}


@need("payroll")
def run_export(request, pk, what, fmt):
    run = _get(PayRun, pk)
    if what not in ("bank", "paye", "pension", "register") or fmt not in ("csv", "xlsx"):
        raise Http404
    rows, money_cols = services.export(run, what)
    name = {"bank": "Bank and mobile money list", "paye": "PAYE schedule", "pension": "Pension schedule",
            "register": "Payroll register"}[what] + f" {run.year}-{run.month:02d}"
    if fmt == "csv":
        r = HttpResponse(services._csv(rows), content_type="text/csv; charset=utf-8")
    else:
        r = HttpResponse(services._xlsx(name[:31], rows, money_cols),
                         content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{name}.{fmt}"'
    return r


@need("me")
def slip_pdf(request, pk):
    """A payslip's PDF: for the payroll people, and for the staff member it belongs to."""
    s = _get(Payslip, pk)
    if not (services.can_payroll(request.user) or (s.staff.user_id == request.user.pk and s.run.status != "draft")):
        raise Http404
    if not s.file_id:
        raise Http404
    from apps.files import storage
    return FileResponse(io.BytesIO(storage.read_bytes(s.file.blob)), content_type="application/pdf",
                        filename=s.file.name, as_attachment=request.GET.get("dl") == "1")


@need("me")
def me(request):
    slips = list(services.mine(request.user))
    return render(request, "business/me.html", _ctx(request, "me", slips=slips,
                                                      year=sum((s.net for s in slips if s.run.year == timezone.localdate().year), rules.D0)))


# ─────────────────────────── settings ───────────────────────────
@need("any")
def settings_page(request):
    st = BusinessSettings.get()
    admin = services._admin(request.user)
    if request.method == "POST":
        if not admin and not services.can_payroll(request.user):
            raise services.BizError("Only an admin or a payroll manager changes the settings.")
        d = request.POST
        part = d.get("part")
        if part == "business":
            for f in ("name", "address", "phone", "email", "website", "tin", "vat_no", "payment_details", "terms", "footer",
                      "invoice_prefix", "quote_prefix", "receipt_prefix"):
                setattr(st, f, d.get(f, "").strip()[:st._meta.get_field(f).max_length or 4000])
            c = d.get("color", "")
            if len(c) == 7 and c.startswith("#"):
                st.color = c
            st.vat_on = bool(d.get("vat_on"))
            st.vat_rate = max(rules.D0, min(rules.dec(d.get("vat_rate"), st.vat_rate), rules.dec(100)))
            st.due_days = max(0, min(int(rules.dec(d.get("due_days"), 14)), 365))
            st.quote_days = max(0, min(int(rules.dec(d.get("quote_days"), 30)), 365))
            for f in ("next_invoice", "next_quote", "next_receipt"):
                v = int(rules.dec(d.get(f), getattr(st, f)))
                if v >= 1:
                    setattr(st, f, v)
            cats = [c.strip()[:60] for c in d.get("categories", "").splitlines() if c.strip()]
            st.expense_categories = cats[:40]
        elif part == "payroll":
            if d.get("preset") == "gambia":
                from .models import GAMBIA_BANDS
                st.tax_bands = [list(b) for b in GAMBIA_BANDS]
            else:
                try:
                    st.tax_bands = rules.clean_bands(list(zip(d.getlist("band_upto"), d.getlist("band_rate"))))
                except ValueError as e:
                    raise services.BizError(f"Tax bands: {e}")
            for f, lo, hi in (("pension_employee", 0, 50), ("pension_employer", 0, 50), ("overtime_rate", 1, 5),
                              ("hours_per_day", 1, 24)):
                setattr(st, f, max(rules.dec(lo), min(rules.dec(d.get(f), getattr(st, f)), rules.dec(hi))))
            st.pension_base = "gross" if d.get("pension_base") == "gross" else "basic"
            st.pension_name = d.get("pension_name", "").strip()[:40] or "Pension"
            st.pension_before_tax = bool(d.get("pension_before_tax"))
            st.pay_day = max(1, min(int(rules.dec(d.get("pay_day"), 28)), 31))
            st.payslip_note = d.get("payslip_note", "").strip()[:200]
            st.lock_payslips = bool(d.get("lock_payslips"))
            st.email_subject = d.get("email_subject", "").strip()[:160] or st.email_subject
            st.email_body = d.get("email_body", "").strip()[:4000] or st.email_body
        elif part == "people" and admin:
            st.payroll_people = [int(x) for x in d.getlist("payroll") if x.isdigit()][:50]
            st.books_people = [int(x) for x in d.getlist("books") if x.isdigit()][:50]
        else:
            raise services.BizError("Only an admin changes who may use Business.")
        st.save()
        docs.share_folders(st)
        if part == "payroll":
            _recalc_drafts()
        audit(request, "business.settings", what=part)
        messages.success(request, "Saved." + (" Draft pay runs were worked out again." if part == "payroll" else ""))
        return redirect(f"/files/business/settings/#{part}")
    from apps.core.services import mail
    from apps.files.access import people as file_people
    return render(request, "business/settings.html", _ctx(
        request, "settings", bands=[(b[0], b[1]) for b in st.bands()], admin=admin,
        people=[u for u in file_people(request.user) if not services._admin(u)],
        payroll_ids=set(services._ids(st.payroll_people)), books_ids=set(services._ids(st.books_people)),
        mail_ready=mail.ready(), example=rules.month_paye(10000, st.bands()), cats="\n".join(st.categories())))


from . import views_books  # noqa: E402

urlpatterns = [
    path("", overview),
    path("staff/", staff_list),
    path("staff/new/", staff_edit),
    path("staff/<str:pk>/", staff_edit),
    path("payroll/", runs),
    path("payroll/slip/<str:pk>/pdf/", slip_pdf),
    path("payroll/<str:pk>/", run_page),
    path("payroll/<str:pk>/do/", run_act),
    path("payroll/<str:pk>/export/<str:what>.<str:fmt>", run_export),
    path("me/", me),
    path("settings/", settings_page),
] + views_books.urlpatterns

_ = datetime
