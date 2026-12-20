"""The arithmetic: a payslip from a staff member and a month, an invoice's totals, money as people read it.

PAYE: the month's taxable pay × 12 through the yearly bands, ÷ 12 (how a monthly tax table is built).
Pension (SSHFC by default): the employee's and the employer's rate of the basic salary (or of gross pay).
Everything is Decimal and rounded to the butut (2 places), half up, as a person would on paper.
"""
import calendar
import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

D0 = Decimal("0.00")
CENT = Decimal("0.01")


def dec(v, default=D0):
    if isinstance(v, Decimal):
        return v
    try:
        s = str(v if v is not None else "").replace(",", "").replace(" ", "").strip()
        return Decimal(s) if s else default
    except (InvalidOperation, ValueError):
        return default


def r2(v):
    return dec(v).quantize(CENT, rounding=ROUND_HALF_UP)


def money(v, currency="GMD"):
    v = r2(v)
    sign = "-" if v < 0 else ""
    return f"{sign}{currency} {abs(v):,.2f}".strip()


def currency():
    try:
        from apps.core.models import ApplianceSettings
        return ApplianceSettings.get().currency or "GMD"
    except Exception:                                       # noqa: BLE001
        return "GMD"


# ─────────────────────────── tax ───────────────────────────
def clean_bands(rows):
    """[[up to, rate], …] in order, the last with None; rates 0–100. Raises ValueError with a plain reason."""
    out, last = [], Decimal("-1")
    for i, row in enumerate(rows or []):
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError(f"Band {i + 1} needs an amount and a rate.")
        upto, rate = row
        rate = dec(rate, None)
        if rate is None or rate < 0 or rate > 100:
            raise ValueError(f"Band {i + 1}: the rate must be between 0 and 100.")
        if upto in (None, "", "None"):
            out.append([None, float(rate)])
            break
        upto = dec(upto, None)
        if upto is None or upto <= last:
            raise ValueError(f"Band {i + 1}: each band must go higher than the one before.")
        out.append([float(upto), float(rate)])
        last = upto
    if not out or out[-1][0] is not None:
        raise ValueError("The last band is “everything above” (leave its amount empty).")
    return out


def year_tax(annual, bands):
    """Tax on a year's taxable income through the bands."""
    annual = dec(annual)
    tax, lower = D0, D0
    for upto, rate in bands:
        rate = dec(rate) / 100
        if upto is None or annual <= dec(upto):
            tax += max(D0, annual - lower) * rate
            return tax
        tax += (dec(upto) - lower) * rate
        lower = dec(upto)
    return tax


def month_paye(taxable, bands):
    return r2(year_tax(dec(taxable) * 12, bands) / 12)


# ─────────────────────────── the month ───────────────────────────
def month_range(year, month):
    first = datetime.date(year, month, 1)
    return first, datetime.date(year, month, calendar.monthrange(year, month)[1])


def working_days(year, month):
    """Monday to Friday in the month (public holidays are the manager's to take off)."""
    first, last = month_range(year, month)
    return sum(1 for i in range((last - first).days + 1) if (first + datetime.timedelta(i)).weekday() < 5)


def employed_in(staff, year, month):
    first, last = month_range(year, month)
    return staff.active and (staff.start_date is None or staff.start_date <= last) and (
        staff.end_date is None or staff.end_date >= first)


def attendance(staff, year, month):
    """Days present in the month, from Sense (a person linked to the staff member) — {} when not known."""
    if not staff.person_id:
        return {}
    try:
        from apps.iot.models import Punch
        first, last = month_range(year, month)
        days = (Punch.objects.filter(person_id=staff.person_id, granted=True, at__date__gte=first, at__date__lte=last)
                .dates("at", "day"))
        return {"present": len(days), "source": "Sense"}
    except Exception:                                       # noqa: BLE001 — Sense off or older: no hint
        return {}


def loan_lines(staff, year, month, net_room=None):
    """What each active loan takes this month: its monthly amount, never more than what is left."""
    first, _last = month_range(year, month)
    out = []
    for ln in staff.loans.filter(active=True, start__lte=_last_of(first)).order_by("start"):
        take = min(dec(ln.monthly), ln.left)
        if take > 0:
            out.append({"loan": str(ln.pk), "name": ln.title, "amount": str(r2(take))})
    return out


def _last_of(first):
    return month_range(first.year, first.month)[1]


def payslip(staff, s, run, st, loans=None):
    """Work out a payslip. staff: Staff; s: the Payslip (its month inputs); run: PayRun; st: BusinessSettings.
    → dict of the figures, and `lines` for the PDF. Nothing is saved."""
    wd = max(1, int(run.working_days or working_days(run.year, run.month)))
    basic = r2(staff.basic)
    day = basic / wd
    unpaid = r2(day * min(dec(s.unpaid_days), Decimal(wd)))
    hourly = day / max(dec(st.hours_per_day), Decimal("1"))
    overtime = r2(hourly * dec(s.overtime_hours) * dec(st.overtime_rate))
    earnings = [["Basic salary", basic]]
    if unpaid:
        earnings.append([f"Unpaid days ({_n(s.unpaid_days)})", -unpaid])
    untaxed = D0
    for a in (staff.allowances or []):
        amt = r2(a.get("amount"))
        if amt:
            earnings.append([str(a.get("name") or "Allowance")[:60], amt])
            if a.get("taxable") is False:
                untaxed += amt
    if overtime:
        earnings.append([f"Overtime ({_n(s.overtime_hours)} h)", overtime])
    if dec(s.bonus):
        earnings.append(["Bonus", r2(s.bonus)])
    one_off_ded = []
    for x in (s.extra or []):
        amt = r2(x.get("amount"))
        if not amt:
            continue
        if x.get("kind") == "deduction":
            one_off_ded.append([str(x.get("name") or "Deduction")[:60], amt])
        else:
            earnings.append([str(x.get("name") or "Extra")[:60], amt])
            if x.get("taxable") is False:
                untaxed += amt
    gross = r2(sum((a for _, a in earnings), D0))
    base = (basic - unpaid) if st.pension_base == "basic" else gross
    pen_e = r2(base * dec(st.pension_employee) / 100) if staff.pension else D0
    pen_r = r2(base * dec(st.pension_employer) / 100) if staff.pension else D0
    taxable = max(D0, gross - untaxed - (pen_e if st.pension_before_tax else D0))
    paye = month_paye(taxable, st.bands()) if staff.tax else D0
    deductions = []
    if paye:
        deductions.append(["Income tax (PAYE)", paye])
    if pen_e:
        deductions.append([f"{st.pension_name or 'Pension'} ({_n(st.pension_employee)}%)", pen_e])
    for x in (staff.deductions or []):
        amt = r2(x.get("amount"))
        if amt:
            deductions.append([str(x.get("name") or "Deduction")[:60], amt])
    deductions += one_off_ded
    problems = []
    loan_rows = []
    room = gross - sum((a for _, a in deductions), D0)
    for ln in (loans if loans is not None else loan_lines(staff, run.year, run.month)):
        take = min(dec(ln["amount"]), max(D0, room))
        if take < dec(ln["amount"]):
            problems.append(f"{ln['name']}: only {r2(take)} of {ln['amount']} fits in the pay this month.")
        if take > 0:
            loan_rows.append({**ln, "amount": str(r2(take))})
            deductions.append([ln["name"], r2(take)])
            room -= take
    total_ded = r2(sum((a for _, a in deductions), D0))
    net = r2(gross - total_ded)
    if net < 0:
        problems.append("The deductions are more than the pay.")
    if basic <= 0:
        problems.append("No basic salary.")
    employer = [[f"{st.pension_name or 'Pension'} ({_n(st.pension_employer)}%)", pen_r]] if pen_r else []
    return {"basic": basic, "gross": gross, "taxable": r2(taxable), "paye": paye, "pension_employee": pen_e,
            "pension_employer": pen_r, "deductions": total_ded, "net": net, "problems": problems, "loans": loan_rows,
            "lines": {"earnings": _json(earnings), "deductions": _json(deductions), "employer": _json(employer)}}


def _n(v):
    v = dec(v)
    return f"{v:f}".rstrip("0").rstrip(".") if "." in f"{v:f}" else f"{v:f}"


def _json(rows):
    return [[n, str(r2(a))] for n, a in rows]


def run_totals(slips):
    keys = ("gross", "paye", "pension_employee", "pension_employer", "deductions", "net")
    t = {k: D0 for k in keys}
    for s in slips:
        for k in keys:
            t[k] += dec(getattr(s, k))
    t["cost"] = t["gross"] + t["pension_employer"]
    return {k: str(r2(v)) for k, v in t.items()} | {"people": len(slips)}


# ─────────────────────────── invoices ───────────────────────────
def clean_lines(rows):
    out = []
    for r in rows or []:
        desc = str(r.get("desc") or "").strip()[:300]
        qty, price = dec(r.get("qty"), Decimal("1")), dec(r.get("price"))
        if not desc and not price:
            continue
        if qty < 0 or price < 0:
            raise ValueError("Quantities and prices cannot be below zero (use the discount).")
        out.append({"desc": desc or "Item", "qty": str(int(qty)) if qty == qty.to_integral() else format(qty.normalize(), "f"),
                    "price": str(r2(price)), "vat": bool(r.get("vat", True))})
    if len(out) > 200:
        raise ValueError("That is too many lines.")
    return out


def invoice_totals(lines, discount, vat_rate, vat_on=True):
    """→ (subtotal, vat, total). The discount comes off before VAT, spread over the lines that carry VAT."""
    sub = r2(sum((dec(x["qty"]) * dec(x["price"]) for x in lines), D0))
    disc = min(r2(discount), sub)
    vatable = sum((dec(x["qty"]) * dec(x["price"]) for x in lines if x.get("vat")), D0)
    share = (vatable / sub) if sub else D0
    vat = r2((vatable - disc * share) * dec(vat_rate) / 100) if vat_on and dec(vat_rate) else D0
    return sub, max(D0, vat), r2(sub - disc + max(D0, vat))
