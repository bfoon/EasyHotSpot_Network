"""What the business pages do: pay runs and payslips, invoices and quotes, payments and receipts, expenses — and who
may do it. A pay run goes draft → approved (payslips issued, sealed, in Files) → paid; reopening revokes them."""
import calendar
import csv
import datetime
import io
import logging

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from . import docs, rules
from .models import (BusinessSettings, Customer, Expense, Invoice, IssuedDoc, Loan, Payment, PayRun, Payslip, Staff,
                     new_code)

log = logging.getLogger("ehs.business")
D0 = rules.D0


class BizError(ValueError):
    pass


# ─────────────────────────── who ───────────────────────────
def _admin(u):
    from apps.files import access
    return bool(u and u.is_authenticated and (u.is_superuser or access.is_admin(u)))


def can_payroll(u):
    return _admin(u) or (u and u.is_authenticated and u.pk in _ids(BusinessSettings.get().payroll_people))


def can_books(u):
    st = BusinessSettings.get()
    return _admin(u) or (u and u.is_authenticated and u.pk in _ids(st.books_people) | _ids(st.payroll_people))


def _ids(xs):
    return {int(x) for x in (xs or []) if str(x).isdigit()}


def mine(u):
    """The payslips of the staff records linked to this account, approved or paid."""
    return (Payslip.objects.filter(staff__user=u, run__status__in=("approved", "paid"))
            .select_related("run", "staff", "file").order_by("-run__year", "-run__month"))


# ─────────────────────────── pay runs ───────────────────────────
def new_run(user, year, month, title=""):
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise BizError("Pick a month.")
    if PayRun.objects.filter(year=year, month=month).exclude(status="draft").exists() and not title:
        raise BizError(f"{docs.period_name(year, month)} is already approved — give this extra run a name "
                       "(for example “December bonus”).")
    st = BusinessSettings.get()
    pay = datetime.date(year, month, min(st.pay_day or 28, calendar.monthrange(year, month)[1]))
    run = PayRun.objects.create(year=year, month=month, title=title[:80], created_by=user,
                                working_days=rules.working_days(year, month), pay_date=pay)
    for s in Staff.objects.filter(active=True):
        if rules.employed_in(s, year, month):
            Payslip.objects.create(run=run, staff=s)
    recalc(run)
    return run


def recalc(run, only=None):
    """Work out every payslip of a draft run again (after a staff member, the rules or an input changed)."""
    if run.status != "draft":
        raise BizError("It is approved: reopen it to change it.")
    st = BusinessSettings.get()
    slips = list(run.slips.select_related("staff"))
    for s in slips:
        if only is not None and s.pk not in only:
            continue
        loans = rules.loan_lines(s.staff, run.year, run.month) if not run.title else []   # extra runs take no loans
        out = rules.payslip(s.staff, s, run, st, loans)
        for k in ("basic", "gross", "taxable", "paye", "pension_employee", "pension_employer", "deductions", "net"):
            setattr(s, k, out[k])
        s.lines, s.problems = out["lines"] | {"loans": out["loans"]}, out["problems"]
        s.attendance = rules.attendance(s.staff, run.year, run.month)
        s.save()
    run.totals = rules.run_totals(run.slips.all())
    run.save(update_fields=["totals", "updated"])
    return run


def set_inputs(run, slip, d):
    """The manager's inputs for one payslip of a draft: unpaid days, overtime hours, bonus, one-off lines, note."""
    if run.status != "draft":
        raise BizError("It is approved: reopen it to change it.")
    slip.unpaid_days = max(rules.dec(0), min(rules.dec(d.get("unpaid_days")), rules.dec(run.working_days)))
    slip.overtime_hours = max(rules.dec(0), min(rules.dec(d.get("overtime_hours")), rules.dec(300)))
    slip.bonus = max(D0, rules.r2(d.get("bonus")))
    extra = []
    for x in (d.get("extra") or [])[:12]:
        amt = rules.r2(x.get("amount"))
        if amt > 0 and str(x.get("name") or "").strip():
            extra.append({"name": str(x["name"]).strip()[:60], "amount": str(amt),
                          "kind": "deduction" if x.get("kind") == "deduction" else "earning",
                          "taxable": x.get("taxable") is not False})
    slip.extra = extra
    slip.note = str(d.get("note") or "")[:200]
    slip.save()
    recalc(run, only={slip.pk})
    slip.refresh_from_db()
    return slip


def ytd(slip):
    """Year to date for this staff member: approved runs of the year up to and including this one."""
    qs = Payslip.objects.filter(staff=slip.staff, run__year=slip.run.year, run__status__in=("approved", "paid"),
                                run__month__lte=slip.run.month).exclude(pk=slip.pk)
    agg = qs.aggregate(g=Sum("gross"), p=Sum("paye"), n=Sum("net"))
    return {"gross": (agg["g"] or D0) + slip.gross, "paye": (agg["p"] or D0) + slip.paye, "net": (agg["n"] or D0) + slip.net}


def approve(run, user, base):
    """Approve: payslips issued (PDF in Files, sealed), loans paid back by what the payslips took. Final until reopened."""
    if run.status != "draft":
        raise BizError("It is approved already.")
    slips = list(run.slips.select_related("staff"))
    if not slips:
        raise BizError("Nobody is in this pay run.")
    recalc(run)
    bad = [s for s in run.slips.select_related("staff") if s.net < 0]
    if bad:
        raise BizError(f"{bad[0].staff.name}: the deductions are more than the pay.")
    st = BusinessSettings.get()
    with transaction.atomic():
        run.status, run.approved_by, run.approved_at = "approved", user, timezone.now()
        run.save()
        for s in run.slips.select_related("staff", "run"):
            for ln in (s.lines or {}).get("loans") or []:
                loan = Loan.objects.select_for_update().filter(pk=ln["loan"]).first()
                if loan is not None:
                    loan.repaid = rules.r2(loan.repaid + rules.dec(ln["amount"]))
                    loan.active = loan.left > 0
                    loan.save(update_fields=["repaid", "active", "updated"])
    folder = None
    for s in run.slips.select_related("staff", "run"):
        _issue_slip(s, st, user, base)
        folder = folder or (s.file.folder if s.file_id else None)
    run.folder = folder
    run.totals = rules.run_totals(run.slips.all())
    run.save(update_fields=["folder", "totals", "updated"])
    return run


def _issue_slip(s, st, user, base):
    code = new_code()
    data = docs.payslip_pdf(s, st, code, docs.check_url(base, code), ytd(s))
    run = s.run
    folder_name = f"{run.year}-{run.month:02d} {calendar.month_name[run.month]}" + (f" — {run.title}" if run.title else "")
    f = docs.save(st, user, data, f"Payslip {run.year}-{run.month:02d} {s.staff.name}.pdf", "Payroll", folder_name)
    docs.issue("payslip", data, holder=s.staff.name, number=s.staff.staff_no, amount=f"Net pay {rules.money(s.net, rules.currency())}",
               period=run.period + (f" · {run.title}" if run.title else ""), obj=s.pk, code=code)
    s.code, s.file = code, f
    s.save(update_fields=["code", "file", "updated"])
    if s.staff.user_id and s.staff.user_id != f.owner_id:        # their own payslip in Files › Shared with me
        from apps.files.models import FileAccess
        FileAccess.objects.update_or_create(file=f, user_id=s.staff.user_id, defaults={"level": "view", "by": f.owner})
        try:
            from apps.core import background
            background.notify(s.staff.user_id, f"Your payslip for {run.period}", text=f"Net pay {rules.money(s.net, rules.currency())}.",
                              link="/files/business/me/", link_label="My payslips")
        except Exception:                                   # noqa: BLE001
            pass


def reopen(run, user, reason):
    """Back to a draft: its payslips are revoked (their check pages say so), the loans get back what they took."""
    if run.status == "draft":
        raise BizError("It is a draft already.")
    if not reason.strip():
        raise BizError("Say why it is reopened (it shows on the old payslips' check pages).")
    with transaction.atomic():
        for s in run.slips.all():
            for ln in (s.lines or {}).get("loans") or []:
                loan = Loan.objects.select_for_update().filter(pk=ln["loan"]).first()
                if loan is not None:
                    loan.repaid = max(D0, rules.r2(loan.repaid - rules.dec(ln["amount"])))
                    loan.active = loan.left > 0
                    loan.save(update_fields=["repaid", "active", "updated"])
            docs.revoke(s.code, f"Reopened: {reason}")
            s.code, s.emailed_at, s.email_error = "", None, ""
            s.save(update_fields=["code", "emailed_at", "email_error", "updated"])
        run.status, run.approved_at, run.paid_at = "draft", None, None
        run.note = f"Reopened by {user.get_username()}: {reason}"[:200]
        run.save()
    return run


def mark_paid(run, when=None):
    if run.status != "approved":
        raise BizError("Approve it first.")
    run.status, run.paid_at = "paid", timezone.now()
    if when:
        run.pay_date = when
    run.save()
    return run


def email_slips(run, only=None):
    """Email each payslip (its PDF) to the staff member, with the box's email (System › Email). → (sent, failed)."""
    from apps.core.services import mail
    if run.status == "draft":
        raise BizError("Approve it first: only issued payslips are emailed.")
    if not mail.ready():
        raise BizError("Email is not set up on this box: System › Email.")
    st = BusinessSettings.get()
    from apps.files import storage
    sent = failed = 0
    for s in run.slips.select_related("staff", "file__blob"):
        if only is not None and str(s.pk) not in only:
            continue
        to = s.staff.email
        if not to or not s.file_id:
            continue
        data = storage.read_bytes(s.file.blob)
        if st.lock_payslips and s.staff.staff_no:
            data = docs.lock(data, s.staff.staff_no)
        fill = {"period": run.period, "first_name": s.staff.first_name, "name": s.staff.name,
                "net": rules.money(s.net, rules.currency()), "business": st.display_name()}
        subject = _fill(st.email_subject, fill)
        body = _fill(st.email_body, fill) + ("\n\n(The PDF opens with your staff number.)" if st.lock_payslips and s.staff.staff_no else "")
        ok, err = mail.send(to, subject, body, attachments=[(s.file.name, data, "application/pdf")],
                            reply_to=st.email or None)
        s.emailed_to = to
        if ok:
            s.emailed_at, s.email_error = timezone.now(), ""
            sent += 1
        else:
            s.email_error = err[:300]
            failed += 1
        s.save(update_fields=["emailed_to", "emailed_at", "email_error", "updated"])
    return sent, failed


def _fill(text, values):
    out = text or ""
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    return out


# ─────────────────────────── exports ───────────────────────────
def _csv(rows):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _xlsx(title, rows, money_cols=()):
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title[:31]
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0F766E")
    for col in money_cols:
        for cell in ws.iter_cols(min_col=col, max_col=col, min_row=2):
            for x in cell:
                x.number_format = "#,##0.00"
    for i, col in enumerate(ws.columns, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(10, min(36, max(len(str(c.value or "")) for c in col) + 2))
    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def export(run, what):
    """bank (who to pay and where), paye (GRA schedule), pension (SSHFC schedule), register (everything)."""
    slips = list(run.slips.select_related("staff"))
    f = lambda v: float(rules.r2(v))                                      # noqa: E731
    st = BusinessSettings.get()
    if what == "bank":
        rows = [["Name", "Staff number", "Paid by", "Bank", "Account", "Mobile money", "Net pay"]]
        rows += [[s.staff.name, s.staff.staff_no, s.staff.get_pay_method_display(), s.staff.bank_name, s.staff.account_no,
                  s.staff.mobile_no, f(s.net)] for s in slips]
        rows.append(["Total", "", "", "", "", "", f(sum((s.net for s in slips), D0))])
        return rows, (7,)
    if what == "paye":
        rows = [["Name", "TIN", "Staff number", "Gross pay", "Taxable pay", "PAYE"]]
        rows += [[s.staff.name, s.staff.tin, s.staff.staff_no, f(s.gross), f(s.taxable), f(s.paye)] for s in slips]
        rows.append(["Total", "", "", f(sum((s.gross for s in slips), D0)), f(sum((s.taxable for s in slips), D0)),
                     f(sum((s.paye for s in slips), D0))])
        return rows, (4, 5, 6)
    if what == "pension":
        rows = [["Name", f"{st.pension_name} number", "Base pay", f"Employee {rules._n(st.pension_employee)}%",
                 f"Employer {rules._n(st.pension_employer)}%", "Total"]]
        for s in slips:
            if s.pension_employee or s.pension_employer:
                base = s.basic if st.pension_base == "basic" else s.gross
                rows.append([s.staff.name, s.staff.pension_no, f(base), f(s.pension_employee), f(s.pension_employer),
                             f(s.pension_employee + s.pension_employer)])
        return rows, (3, 4, 5, 6)
    rows = [["Name", "Staff number", "Position", "Department", "Basic", "Gross", "Taxable", "PAYE", "Pension (employee)",
             "Pension (employer)", "Total deductions", "Net pay", "Unpaid days", "Overtime hours", "Bonus"]]
    rows += [[s.staff.name, s.staff.staff_no, s.staff.position, s.staff.department, f(s.basic), f(s.gross), f(s.taxable),
              f(s.paye), f(s.pension_employee), f(s.pension_employer), f(s.deductions), f(s.net), float(s.unpaid_days),
              float(s.overtime_hours), f(s.bonus)] for s in slips]
    return rows, tuple(range(5, 13)) + (15,)


def register_to_sheet(run, user):
    """The payroll register as an EasyOffice spreadsheet next to the payslips → File."""
    from apps.office import store, xl
    rows, _ = export(run, "register")
    sh = xl.blank_sheet(run.period[:30])
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            cell = xl.typed(val) if not isinstance(val, float) else {"v": val}
            if cell:
                if r == 0:
                    cell["s"] = {"b": True}
                sh["cells"][f"{xl.col_name(c)}{r + 1}"] = cell
    n = len(rows)
    for c in range(4, 12):
        col = xl.col_name(c)
        total = round(sum(r[c] for r in rows[1:] if isinstance(r[c], (int, float))), 2)
        sh["cells"][f"{col}{n + 1}"] = {"f": f"=SUM({col}2:{col}{n})", "r": total, "s": {"b": True, "fmt": "#,##0.00"}}
        for r in range(2, n + 1):
            sh["cells"].get(f"{col}{r}", {}).setdefault("s", {})["fmt"] = "#,##0.00"
    sh["cells"][f"A{n + 1}"] = {"v": "Total", "s": {"b": True}}
    st = BusinessSettings.get()
    folder = run.folder or docs.folder(st, user, "Payroll")
    return store.new_office(docs.owner(st, user), folder, "sheet", f"Payroll register {run.year}-{run.month:02d}",
                            {"v": 1, "sheets": [sh], "active": 0})


# ─────────────────────────── invoices and quotes ───────────────────────────
def save_invoice(inv, d, user):
    """A draft from the editor: customer, dates, lines, discount, VAT, notes."""
    if inv.status != "draft":
        raise BizError("It was issued: it never changes. Void it, or make a copy.")
    st = BusinessSettings.get()
    try:
        inv.lines = rules.clean_lines(d.get("lines") or [])
    except ValueError as e:
        raise BizError(str(e))
    cust = Customer.objects.filter(pk=d.get("customer")).first() if d.get("customer") else None
    name = str(d.get("to_name") or "").strip()
    if cust is None and name and d.get("save_customer"):
        cust = Customer.objects.create(name=name[:160], email=str(d.get("to_email") or "")[:254],
                                       phone=str(d.get("to_phone") or "")[:40], address=str(d.get("to_address") or ""))
    inv.customer = cust
    inv.to_name = (name or (cust.name if cust else ""))[:160]
    inv.to_email = str(d.get("to_email") or (cust.email if cust else "") or "")[:254]
    inv.to_phone = str(d.get("to_phone") or (cust.phone if cust else "") or "")[:40]
    inv.to_address = str(d.get("to_address") or (cust.address if cust else "") or "")
    inv.issue_date = _date(d.get("issue_date")) or timezone.localdate()
    days = st.quote_days if inv.kind == "quote" else st.due_days
    inv.due_date = _date(d.get("due_date")) or (inv.issue_date + datetime.timedelta(days=days))
    inv.discount = max(D0, rules.r2(d.get("discount")))
    inv.vat_rate = rules.r2(d.get("vat_rate")) if d.get("vat") else D0
    inv.subtotal, inv.vat, inv.total = rules.invoice_totals(inv.lines, inv.discount, inv.vat_rate, bool(d.get("vat")))
    inv.notes, inv.terms = str(d.get("notes") or "")[:2000], str(d.get("terms") or "")[:2000]
    inv.created_by = inv.created_by or user
    if inv.to_email and ("@" not in inv.to_email or " " in inv.to_email):
        raise BizError("That email address does not look right.")
    inv.save()
    return inv


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _next(field, prefix):
    """The next number (INV-0001…): counted on the settings row, locked, so two people never get the same one."""
    with transaction.atomic():
        st = BusinessSettings.objects.select_for_update().get(pk=BusinessSettings.get().pk)
        n = getattr(st, field)
        setattr(st, field, n + 1)
        st.save(update_fields=[field, "updated"])
    return f"{prefix}{n:04d}"


def issue_invoice(inv, user, base):
    if inv.status != "draft":
        raise BizError("It was issued already.")
    if not inv.lines:
        raise BizError("Add at least one line.")
    if not inv.to_name:
        raise BizError("Who is it for? Add the customer's name.")
    st = BusinessSettings.get()
    inv.number = _next("next_quote" if inv.kind == "quote" else "next_invoice",
                       st.quote_prefix if inv.kind == "quote" else st.invoice_prefix)
    inv.status = "issued"
    inv.code = new_code()
    data = docs.invoice_pdf(inv, st, inv.code, docs.check_url(base, inv.code))
    year = (inv.issue_date or timezone.localdate()).year
    f = docs.save(st, user, data, f"{inv.number} {inv.to_name}.pdf", "Quotes" if inv.kind == "quote" else "Invoices", str(year))
    docs.issue(inv.kind, data, holder=inv.to_name, number=inv.number, amount=rules.money(inv.total, rules.currency()),
               period=f"{inv.issue_date:%d %b %Y}", obj=inv.pk, downloadable=True, code=inv.code)
    inv.file = f
    inv.save()
    return inv


def pay(inv, d, user, base):
    """Record a payment on an issued invoice → (Payment, receipt File)."""
    if inv.kind != "invoice" or inv.status not in ("issued",):
        raise BizError("Only an issued invoice that is not paid takes payments.")
    amount = rules.r2(d.get("amount"))
    if amount <= 0:
        raise BizError("How much was paid?")
    if amount > inv.balance:
        raise BizError(f"That is more than what is left to pay ({rules.money(inv.balance, rules.currency())}).")
    method = d.get("method") if d.get("method") in dict(Payment.METHODS) else "cash"
    st = BusinessSettings.get()
    with transaction.atomic():
        p = Payment.objects.create(invoice=inv, date=_date(d.get("date")) or timezone.localdate(), amount=amount,
                                   method=method, reference=str(d.get("reference") or "")[:80],
                                   note=str(d.get("note") or "")[:200], created_by=user)
        inv.paid = rules.r2((inv.payments.aggregate(s=Sum("amount"))["s"]) or D0)
        if inv.balance <= 0:
            inv.status = "paid"
        inv.save(update_fields=["paid", "status", "updated"])
    p.receipt_no = _next("next_receipt", st.receipt_prefix)
    p.code = new_code()
    data = docs.receipt_pdf(p, inv, st, p.code, docs.check_url(base, p.code))
    p.file = docs.save(st, user, data, f"{p.receipt_no} {inv.to_name}.pdf", "Receipts", str(p.date.year))
    docs.issue("receipt", data, holder=inv.to_name, number=p.receipt_no, amount=rules.money(amount, rules.currency()),
               period=f"{p.date:%d %b %Y}", obj=p.pk, downloadable=True, code=p.code)
    p.save()
    return p


def void(inv, reason):
    if inv.status in ("draft", "void"):
        raise BizError("Only an issued one can be voided (delete a draft).")
    if inv.payments.exists():
        raise BizError("It has payments: they stay recorded — record a refund as an expense instead.")
    if not reason.strip():
        raise BizError("Say why it is void (it shows on its check page).")
    inv.status, inv.void_reason = "void", reason[:200]
    inv.save(update_fields=["status", "void_reason", "updated"])
    docs.revoke(inv.code, f"Void: {reason}")
    return inv


def copy(inv, user, kind=None):
    """A new draft from this one (a quote becomes an invoice: the quote is marked invoiced)."""
    new = Invoice.objects.create(kind=kind or inv.kind, customer=inv.customer, to_name=inv.to_name, to_email=inv.to_email,
                                 to_phone=inv.to_phone, to_address=inv.to_address, lines=inv.lines, discount=inv.discount,
                                 vat_rate=inv.vat_rate, subtotal=inv.subtotal, vat=inv.vat, total=inv.total,
                                 notes=inv.notes, terms=inv.terms, created_by=user,
                                 from_quote=inv if inv.kind == "quote" and kind == "invoice" else None)
    st = BusinessSettings.get()
    new.issue_date = timezone.localdate()
    new.due_date = new.issue_date + datetime.timedelta(days=st.quote_days if new.kind == "quote" else st.due_days)
    new.save()
    if inv.kind == "quote" and kind == "invoice" and inv.status in ("issued", "accepted"):
        inv.status = "invoiced"
        inv.save(update_fields=["status", "updated"])
    return new


def email_invoice(inv, to=None, message=""):
    from apps.core.services import mail
    from apps.files import storage
    if inv.status == "draft" or not inv.file_id:
        raise BizError("Issue it first.")
    to = (to or inv.to_email or "").strip()
    if not to:
        raise BizError("Add the customer's email address.")
    st, cur = BusinessSettings.get(), rules.currency()
    what = inv.get_kind_display().lower()
    body = (f"Hello {inv.to_name},\n\n" + (message.strip() + "\n\n" if message.strip() else "")
            + f"Please find our {what} {inv.number} attached: {rules.money(inv.total, cur)}"
            + (f", due {inv.due_date:%d %b %Y}" if inv.kind == "invoice" and inv.due_date else "")
            + ".\n\n" + (f"How to pay:\n{st.payment_details}\n\n" if inv.kind == "invoice" and st.payment_details else "")
            + f"Thank you,\n{st.display_name()}")
    ok, err = mail.send(to, f"{inv.get_kind_display()} {inv.number} from {st.display_name()}", body,
                        attachments=[(inv.file.name, storage.read_bytes(inv.file.blob), "application/pdf")],
                        reply_to=st.email or None)
    if not ok:
        raise BizError(err)
    inv.sent_at, inv.emailed_to = timezone.now(), to
    inv.save(update_fields=["sent_at", "emailed_to", "updated"])
    return to


# ─────────────────────────── expenses ───────────────────────────
def add_expense(d, upload, user, staff=None):
    st = BusinessSettings.get()
    amount = rules.r2(d.get("amount"))
    if amount <= 0:
        raise BizError("How much was it?")
    day = _date(d.get("date")) or timezone.localdate()
    cat = str(d.get("category") or "").strip()[:60] or "Other"
    e = Expense(date=day, category=cat, payee=str(d.get("payee") or "")[:120], description=str(d.get("description") or "")[:200],
                amount=amount, vat=min(amount, max(D0, rules.r2(d.get("vat")))),
                method=d.get("method") if d.get("method") in dict(Expense.METHODS) else "cash",
                reference=str(d.get("reference") or "")[:80], staff=staff, recorded_by=user)
    if upload is not None:
        if upload.size > 25 * 1024 * 1024:
            raise BizError("That receipt is too large (25 MB at most).")
        from apps.office import store
        name = f"{day:%Y-%m-%d} {e.payee or cat} {upload.name}"[:180]
        e.receipt = store.create(docs.owner(st, user), docs.folder(st, user, "Expenses", f"{day:%Y-%m}"), name,
                                 upload.read(), mime=upload.content_type or "application/octet-stream", via="business")
    e.save()
    return e


# ─────────────────────────── the overview ───────────────────────────
def month_figures(year, month):
    first, last = rules.month_range(year, month)
    from apps.billing.models import Sale
    wifi = Sale.objects.filter(created__date__gte=first, created__date__lte=last).aggregate(s=Sum("amount"))["s"] or D0
    paid = Payment.objects.filter(date__gte=first, date__lte=last).aggregate(s=Sum("amount"))["s"] or D0
    spent = Expense.objects.filter(date__gte=first, date__lte=last).aggregate(s=Sum("amount"))["s"] or D0
    runs = PayRun.objects.filter(year=year, month=month, status__in=("approved", "paid"))
    pay = D0
    for r in runs:
        pay += rules.dec((r.totals or {}).get("cost"))
    from apps.shop import figures
    shop = figures.money_in(first, last)                     # its Wi-Fi vouchers are in "wifi" already
    money_in, money_out = rules.r2(wifi + paid + shop), rules.r2(spent + pay)
    return {"year": year, "month": month, "label": f"{calendar.month_abbr[month]} {year}", "wifi": rules.r2(wifi),
            "invoices": rules.r2(paid), "shop": rules.r2(shop), "expenses": rules.r2(spent), "payroll": rules.r2(pay), "in": money_in,
            "out": money_out, "profit": rules.r2(money_in - money_out)}


def months_back(year, month, n=12):
    out = []
    for _ in range(n):
        out.append((year, month))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(out))


def outstanding():
    qs = Invoice.objects.filter(kind="invoice", status="issued")
    today = timezone.localdate()
    owed = sum((i.balance for i in qs), D0)
    late = [i for i in qs if i.due_date and i.due_date < today and i.balance > 0]
    return {"count": qs.count(), "owed": rules.r2(owed), "late": len(late), "late_owed": rules.r2(sum((i.balance for i in late), D0))}


def staff_no_next():
    nums = [int(s[1:]) for s in Staff.objects.filter(staff_no__regex=r"^S[0-9]+$").values_list("staff_no", flat=True)]
    return f"S{(max(nums) + 1) if nums else 1:03d}"


def find_doc(code):
    return IssuedDoc.objects.filter(code=(code or "").strip().upper()).first()


def search(q):
    q = (q or "").strip()
    if not q:
        return []
    return list(Invoice.objects.filter(Q(number__icontains=q) | Q(to_name__icontains=q))[:20])
