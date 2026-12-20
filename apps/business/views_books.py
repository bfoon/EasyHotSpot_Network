"""Business › Invoices, quotes, customers and expenses."""
import datetime
import io
import json

from django.contrib import messages
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from apps.core.models import audit

from . import rules, services
from .models import Customer, Expense, Invoice, Payment, Staff


def _views():
    from . import views
    return views


def need(kind):
    return _views().need(kind)


def _ctx(request, tab, **kw):
    return _views()._ctx(request, tab, **kw)


def _get(model, pk):
    return _views()._get(model, pk)


STATES = {"invoice": [("open", "To be paid"), ("overdue", "Overdue"), ("paid", "Paid"), ("draft", "Drafts"),
                      ("void", "Void"), ("all", "All")],
          "quote": [("open", "Sent"), ("accepted", "Accepted"), ("invoiced", "Invoiced"), ("declined", "Declined"),
                    ("draft", "Drafts"), ("all", "All")]}


@need("books")
def invoices(request, kind="invoice"):
    show = request.GET.get("show", "open")
    q = request.GET.get("q", "").strip()
    qs = Invoice.objects.filter(kind=kind).select_related("customer")
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(to_name__icontains=q) | Q(notes__icontains=q))
    today = timezone.localdate()
    if show == "open":
        qs = qs.filter(status="issued")
    elif show == "overdue":
        qs = qs.filter(status="issued", due_date__lt=today)
    elif show in ("paid", "draft", "void", "accepted", "invoiced", "declined"):
        qs = qs.filter(status=show)
    rows = list(qs[:300])
    if show == "overdue":
        rows = [i for i in rows if i.overdue]
    counts = {k: Invoice.objects.filter(kind=kind, status=k).count() for k in ("draft", "issued")}
    return render(request, "business/invoices.html", _ctx(
        request, "quotes" if kind == "quote" else "invoices", kind=kind, rows=rows, show=show, q=q, states=STATES[kind],
        counts=counts, owed=services.outstanding(),
        listed=sum((i.total for i in rows), rules.D0), listed_balance=sum((i.balance for i in rows), rules.D0)))


@need("books")
def invoice_new(request, kind="invoice"):
    st = services.BusinessSettings.get()
    inv = Invoice.objects.create(kind=kind, created_by=request.user, issue_date=timezone.localdate(),
                                 vat_rate=st.vat_rate if st.vat_on else rules.D0, terms=st.terms)
    inv.due_date = inv.issue_date + datetime.timedelta(days=st.quote_days if kind == "quote" else st.due_days)
    c = Customer.objects.filter(pk=request.GET.get("customer")).first() if request.GET.get("customer") else None
    if c:
        inv.customer, inv.to_name, inv.to_email, inv.to_phone, inv.to_address = c, c.name, c.email, c.phone, c.address
    inv.save()
    return redirect(f"/files/business/invoices/{inv.pk}/")


@need("books")
def invoice(request, pk):
    inv = _get(Invoice, pk)
    if request.method == "POST" and inv.status == "draft":             # the editor saves as JSON
        d = json.loads(request.body or b"{}")
        inv = services.save_invoice(inv, d, request.user)
        return JsonResponse({"ok": True, "subtotal": str(inv.subtotal), "vat": str(inv.vat), "total": str(inv.total),
                             "customer": str(inv.customer_id or "")})
    from apps.core.services import mail
    st = services.BusinessSettings.get()
    return render(request, "business/invoice.html", _ctx(
        request, "quotes" if inv.kind == "quote" else "invoices", inv=inv, payments=inv.payments.all(),
        customers=Customer.objects.all()[:500], methods=Payment.METHODS, mail_ready=mail.ready(),
        today=timezone.localdate(), lines_json=inv.lines or [],
        default_vat=str(st.vat_rate), vat_on=st.vat_on, invoices_from=inv.invoices.all() if inv.kind == "quote" else []))


@require_POST
@need("books")
def invoice_act(request, pk):
    inv = _get(Invoice, pk)
    d = request.POST
    act = d.get("action")
    base = _views()._base(request)
    back = f"/files/business/invoices/{inv.pk}/"
    if act == "issue":
        services.issue_invoice(inv, request.user, base)
        audit(request, f"business.{inv.kind}.issue", inv, number=inv.number, total=str(inv.total))
        messages.success(request, f"{inv.label()} issued — the PDF is in Files › Business › "
                                  f"{'Quotes' if inv.kind == 'quote' else 'Invoices'}.")
        if d.get("then") == "email":
            try:
                to = services.email_invoice(inv, d.get("to"), d.get("message", ""))
                messages.success(request, f"Emailed to {to}.")
            except services.BizError as e:
                messages.warning(request, f"Issued, but not emailed: {e}")
    elif act == "pay":
        p = services.pay(inv, d, request.user, base)
        audit(request, "business.payment", inv, amount=str(p.amount), receipt=p.receipt_no)
        messages.success(request, f"{rules.money(p.amount, rules.currency())} recorded — receipt {p.receipt_no}."
                                  + (" Paid in full." if inv.status == "paid" else
                                     f" {rules.money(inv.balance, rules.currency())} still to pay."))
    elif act == "void":
        services.void(inv, d.get("reason", ""))
        audit(request, f"business.{inv.kind}.void", inv, reason=d.get("reason", ""))
        messages.success(request, f"{inv.label()} is void. Its check page says so.")
    elif act in ("copy", "convert"):
        new = services.copy(inv, request.user, "invoice" if act == "convert" else None)
        messages.success(request, "A new draft from it." if act == "copy" else
                         f"An invoice from {inv.label()}: check it and issue it.")
        return redirect(f"/files/business/invoices/{new.pk}/")
    elif act == "email":
        to = services.email_invoice(inv, d.get("to"), d.get("message", ""))
        audit(request, f"business.{inv.kind}.email", inv, to=to)
        messages.success(request, f"{inv.label()} emailed to {to}.")
    elif act in ("accepted", "declined") and inv.kind == "quote" and inv.status in ("issued", "accepted", "declined"):
        inv.status = act
        inv.save(update_fields=["status", "updated"])
        messages.success(request, f"{inv.label()} marked as {act}.")
    elif act == "delete" and inv.status == "draft":
        kind = inv.kind
        inv.delete()
        messages.success(request, "Draft deleted.")
        return redirect("/files/business/quotes/" if kind == "quote" else "/files/business/invoices/")
    return redirect(back)


@xframe_options_sameorigin                                  # shown in the invoice page
@need("books")
def invoice_pdf(request, pk):
    inv = _get(Invoice, pk)
    return _file(request, inv.file)


@need("books")
def receipt_pdf(request, pk):
    p = _get(Payment, pk)
    return _file(request, p.file)


@need("books")
def expense_receipt(request, pk):
    e = _get(Expense, pk)
    return _file(request, e.receipt)


def _file(request, f):
    if f is None:
        raise Http404
    from apps.files import storage
    return FileResponse(io.BytesIO(storage.read_bytes(f.blob)), content_type=f.mime or "application/pdf",
                        filename=f.name, as_attachment=request.GET.get("dl") == "1")


# ─────────────────────────── customers ───────────────────────────
@need("books")
def customers(request):
    q = request.GET.get("q", "").strip()
    qs = Customer.objects.all()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) | Q(contact__icontains=q))
    rows = []
    for c in qs[:500]:
        mine = c.invoices.filter(kind="invoice").exclude(status__in=("draft", "void"))
        billed = mine.aggregate(s=Sum("total"))["s"] or rules.D0
        paid = mine.aggregate(s=Sum("paid"))["s"] or rules.D0
        rows.append({"c": c, "billed": billed, "owed": max(rules.D0, billed - paid), "n": mine.count()})
    if request.headers.get("Accept", "").startswith("application/json"):
        return JsonResponse({"customers": [{"id": str(r["c"].pk), "name": r["c"].name, "email": r["c"].email,
                                            "phone": r["c"].phone, "address": r["c"].address} for r in rows]})
    return render(request, "business/customers.html", _ctx(request, "customers", rows=rows, q=q))


@need("books")
def customer(request, pk=None):
    c = _get(Customer, pk) if pk else Customer()
    if request.method == "POST":
        d = request.POST
        if d.get("action") == "delete" and c.pk:
            if c.invoices.exclude(status="draft").exists():
                raise services.BizError("They have issued invoices or quotes: those keep their name. Nothing deleted.")
            c.delete()
            messages.success(request, "Customer deleted.")
            return redirect("/files/business/customers/")
        for f in ("name", "contact", "email", "phone", "address", "tin", "notes"):
            setattr(c, f, d.get(f, "").strip()[:Customer._meta.get_field(f).max_length or 4000])
        if not c.name:
            raise services.BizError("Their name, please.")
        if c.email and ("@" not in c.email or " " in c.email):
            raise services.BizError("That email address does not look right.")
        c.save()
        messages.success(request, f"{c.name} saved.")
        return redirect(f"/files/business/customers/{c.pk}/")
    docs_ = c.invoices.all()[:100] if c.pk else []
    mine = [i for i in docs_ if i.kind == "invoice" and i.status not in ("draft", "void")]
    return render(request, "business/customer.html", _ctx(
        request, "customers", c=c, docs=docs_, billed=sum((i.total for i in mine), rules.D0),
        owed=sum((i.balance for i in mine), rules.D0)))


@need("books")
def statement(request, pk):
    """A customer statement (CSV): every issued invoice and payment, with the running balance."""
    c = _get(Customer, pk)
    rows = [["Date", "Document", "Charged", "Paid", "Balance"]]
    events = []
    for i in c.invoices.filter(kind="invoice").exclude(status__in=("draft", "void")):
        events.append((i.issue_date, 0, f"Invoice {i.number}", i.total, rules.D0))
        for p in i.payments.all():
            events.append((p.date, 1, f"Receipt {p.receipt_no} for {i.number} ({p.get_method_display()})", rules.D0, p.amount))
    bal = rules.D0
    for day, _, what, charged, paid in sorted(events, key=lambda e: (e[0] or datetime.date.min, e[1])):
        bal += charged - paid
        rows.append([f"{day:%Y-%m-%d}" if day else "", what, str(charged) if charged else "", str(paid) if paid else "", str(bal)])
    r = HttpResponse(services._csv(rows), content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = f'attachment; filename="Statement {c.name[:60]}.csv"'
    return r


# ─────────────────────────── expenses ───────────────────────────
@need("books")
def expenses(request):
    if request.method == "POST":
        d = request.POST
        if d.get("action") == "delete":
            e = Expense.objects.filter(pk=d.get("expense")).first()
            if e is not None:
                audit(request, "business.expense.delete", e, amount=str(e.amount))
                e.delete()
                messages.success(request, "Expense deleted (its receipt stays in Files).")
            return redirect(request.META.get("HTTP_REFERER") or "/files/business/expenses/")
        staff = Staff.objects.filter(pk=d.get("staff")).first() if d.get("staff") else None
        e = services.add_expense(d, request.FILES.get("receipt"), request.user, staff)
        audit(request, "business.expense", e, amount=str(e.amount), category=e.category)
        messages.success(request, f"{rules.money(e.amount, rules.currency())} for {e.category} recorded"
                                  + (" with its receipt in Files." if e.receipt_id else "."))
        return redirect(f"/files/business/expenses/?month={e.date:%Y-%m}")
    today = timezone.localdate()
    try:
        y, m = (int(x) for x in request.GET.get("month", f"{today:%Y-%m}").split("-"))
        first, last = rules.month_range(y, m)
    except (ValueError, TypeError):
        y, m = today.year, today.month
        first, last = rules.month_range(y, m)
    qs = Expense.objects.filter(date__gte=first, date__lte=last).select_related("receipt", "staff")
    cat = request.GET.get("category", "")
    if cat:
        qs = qs.filter(category=cat)
    rows = list(qs)
    by = {}
    for e in Expense.objects.filter(date__gte=first, date__lte=last):
        by[e.category] = by.get(e.category, rules.D0) + e.amount
    total = sum(by.values(), rules.D0)
    cats = [{"name": k, "amount": v, "pct": round(float(v) / float(total) * 100) if total else 0}
            for k, v in sorted(by.items(), key=lambda x: -x[1])]
    if request.GET.get("export") in ("csv", "xlsx"):
        out = [["Date", "Category", "Paid to", "What for", "Amount", "VAT in it", "Paid by", "Reference", "Staff", "Receipt"]]
        for e in rows:
            out.append([f"{e.date:%Y-%m-%d}", e.category, e.payee, e.description, e.amount, e.vat, e.get_method_display(),
                        e.reference, e.staff.name if e.staff else "", "yes" if e.receipt_id else ""])
        name = f"Expenses {y}-{m:02d}"
        if request.GET["export"] == "csv":
            r = HttpResponse(services._csv(out), content_type="text/csv; charset=utf-8")
        else:
            r = HttpResponse(services._xlsx(name, out, (4, 5)),
                             content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r["Content-Disposition"] = f'attachment; filename="{name}.{request.GET["export"]}"'
        return r
    prev = (first - datetime.timedelta(days=1))
    nxt = (last + datetime.timedelta(days=1))
    st = services.BusinessSettings.get()
    return render(request, "business/expenses.html", _ctx(
        request, "expenses", rows=rows, cats=cats, total=total, cat=cat, month=f"{y}-{m:02d}", first=first,
        prev=f"{prev:%Y-%m}", next=f"{nxt:%Y-%m}" if nxt <= today else "", categories=st.categories(),
        methods=Expense.METHODS, staff=Staff.objects.filter(active=True), today=today,
        vat_in=sum((e.vat for e in rows), rules.D0)))


urlpatterns = [
    path("invoices/", invoices),
    path("invoices/new/", invoice_new),
    path("quotes/", invoices, {"kind": "quote"}),
    path("quotes/new/", invoice_new, {"kind": "quote"}),
    path("invoices/receipt/<str:pk>/pdf/", receipt_pdf),
    path("invoices/<str:pk>/", invoice),
    path("invoices/<str:pk>/do/", invoice_act),
    path("invoices/<str:pk>/pdf/", invoice_pdf),
    path("customers/", customers),
    path("customers/new/", customer),
    path("customers/<str:pk>/", customer),
    path("customers/<str:pk>/statement.csv", statement),
    path("expenses/", expenses),
    path("expenses/<str:pk>/receipt/", expense_receipt),
]
