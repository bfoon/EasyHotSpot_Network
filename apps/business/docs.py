"""The documents: payslips, invoices, quotes and receipts as PDFs — in Files, sealed in EasySign's ledger, with a QR
code to their check page (/f/check/<code>/) where anyone holding one can see it is genuine and unchanged."""
import calendar
import hashlib
import io
import logging

from django.utils import timezone

from . import rules
from .models import BusinessSettings, IssuedDoc, new_code

log = logging.getLogger("ehs.business")


# ─────────────────────────── where they go ───────────────────────────
def owner(st, user):
    """Whose files keep the business documents: set once (the first person who issues one)."""
    if st.files_owner_id is None and user is not None:
        BusinessSettings.objects.filter(pk=st.pk, files_owner__isnull=True).update(files_owner=user)
        st.refresh_from_db(fields=["files_owner"])
    return st.files_owner or user


def folder(st, user, *path):
    """Business / Payroll / 2026-12 December … in the documents' owner's files (made when missing)."""
    from apps.files import access
    from apps.files.models import Folder
    from apps.files.services import ops
    who = owner(st, user)
    d = access.personal_root(who)
    for name in ("Business",) + tuple(p for p in path if p):
        nxt = Folder.objects.filter(parent=d, name=name, trashed_at=None).first()
        d = nxt or ops.make_folder(d, name, who, unique=False)
    share_folders(st)
    return d


AREAS = {"payroll": ("Payroll",), "books": ("Invoices", "Quotes", "Receipts", "Expenses")}


def share_folders(st):
    """The business managers see the documents in Files (Shared with me): payroll people the payslips, books people
    the invoices, quotes, receipts and expense receipts. Only what is shared this way is changed."""
    from apps.files import access
    from apps.files.models import Folder, FolderAccess
    who = st.files_owner
    if who is None:
        return
    top = Folder.objects.filter(parent=access.personal_root(who), name="Business", trashed_at=None).first()
    if top is None:
        return
    for area, names in AREAS.items():
        ids = {int(x) for x in (st.payroll_people if area == "payroll" else st.books_people) or [] if str(x).isdigit()}
        ids.discard(who.pk)
        for name in names:
            d = Folder.objects.filter(parent=top, name=name, trashed_at=None).first()
            if d is None:
                continue
            had = set(FolderAccess.objects.filter(folder=d, by=who, level="view").values_list("user_id", flat=True))
            for uid in ids - had:
                FolderAccess.objects.update_or_create(folder=d, user_id=uid, defaults={"level": "view", "by": who})
            FolderAccess.objects.filter(folder=d, by=who, level="view", user_id__in=had - ids).delete()


def save(st, user, data, name, *path):
    """A PDF into Files → File."""
    from apps.office import store
    return store.create(owner(st, user), folder(st, user, *path), name, data, mime="application/pdf", via="business")


# ─────────────────────────── sealing ───────────────────────────
def issue(kind, data, *, holder="", number="", amount="", period="", obj=None, downloadable=False, code=None):
    """Record an issued PDF: its check page and its fingerprint in EasySign's ledger (no names or amounts there)."""
    sha = hashlib.sha256(data).hexdigest()
    doc = IssuedDoc.objects.create(code=code or new_code(), kind=kind, number=number[:40], holder=holder[:160],
                                   amount=amount[:60], period=period[:60], issued_at=timezone.now(), sha=sha, obj=obj,
                                   downloadable=downloadable)
    try:
        from apps.easysign import ledger
        e = ledger.append("issued", doc.code, {"kind": kind, "sha": sha})
        IssuedDoc.objects.filter(pk=doc.pk).update(seq=e.seq)
        doc.seq = e.seq
    except Exception as e:                                  # noqa: BLE001 — the check page still knows it
        log.warning("business: could not seal %s in the ledger: %s", doc.code, e)
    return doc


def revoke(code, reason):
    if code:
        IssuedDoc.objects.filter(code=code).update(revoked=True, revoked_reason=reason[:200])
        try:
            from apps.easysign import ledger
            ledger.append("revoked", code, {"reason": reason[:120]})
        except Exception:                                   # noqa: BLE001
            pass


def check_url(base, code):
    return f"{(base or '').rstrip('/')}/f/check/{code}/"


def proof(doc):
    """What EasySign's ledger says about it: its block, and how many other servers witnessed that block."""
    if not doc.seq:
        return None
    try:
        from apps.easysign import ledger
        from apps.easysign.models import Entry
        e = Entry.objects.filter(seq=doc.seq, ref=doc.code).first()
        if e is None:
            return {"ok": False}
        b = ledger.block_of(e)
        if b is None:
            return {"ok": True, "pending": True, "hash": e.hash}
        return {"ok": True, "height": b.height, "block": b.hash, "witnesses": len(ledger.witnesses_from(b.height)),
                "hash": e.hash}
    except Exception:                                       # noqa: BLE001
        return None


# ─────────────────────────── drawing ───────────────────────────
def _styles(color):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    ss = getSampleStyleSheet()
    c = colors.HexColor(color or "#0f766e")
    return {
        "c": c, "ink": colors.HexColor("#0f172a"), "muted": colors.HexColor("#64748b"), "line": colors.HexColor("#e2e8f0"),
        "soft": colors.HexColor("#f1f5f9"),
        "h": ParagraphStyle("h", parent=ss["Normal"], fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=c),
        "b": ParagraphStyle("b", parent=ss["Normal"], fontName="Helvetica-Bold", fontSize=9.5, leading=12),
        "n": ParagraphStyle("n", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=12),
        "s": ParagraphStyle("s", parent=ss["Normal"], fontName="Helvetica", fontSize=7.8, leading=10,
                            textColor=colors.HexColor("#64748b")),
        "r": ParagraphStyle("r", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=12, alignment=2),
        "rb": ParagraphStyle("rb", parent=ss["Normal"], fontName="Helvetica-Bold", fontSize=9.5, leading=12, alignment=2),
        "big": ParagraphStyle("big", parent=ss["Normal"], fontName="Helvetica-Bold", fontSize=20, leading=24,
                              textColor=c, alignment=2),
    }


def _esc(t):
    from xml.sax.saxutils import escape
    return escape(str(t or "")).replace("\n", "<br/>")


def _logo():
    try:
        from apps.core.models import ApplianceSettings
        a = ApplianceSettings.get()
        if a.logo and a.logo.path:
            from reportlab.platypus import Image
            img = Image(a.logo.path)
            ratio = img.imageWidth / float(img.imageHeight or 1)
            img.drawHeight, img.drawWidth = 42, 42 * ratio
            if img.drawWidth > 150:
                img.drawWidth, img.drawHeight = 150, 150 / ratio
            return img
    except Exception:                                       # noqa: BLE001
        pass
    return None


def _qr(url):
    import qrcode
    from reportlab.platypus import Image
    buf = io.BytesIO()
    qrcode.make(url, box_size=4, border=1).save(buf, format="PNG")
    buf.seek(0)
    return Image(buf, width=62, height=62)


def _head(st, S, title, number, extra_right=()):
    """The business on the left (logo, name, address, TIN), the document on the right."""
    from reportlab.platypus import Paragraph, Table, TableStyle
    left = []
    logo = _logo()
    if logo:
        left.append(logo)
    left.append(Paragraph(_esc(st.display_name()), S["b"]))
    bits = [st.address, " · ".join(x for x in (st.phone, st.email, st.website) if x),
            " · ".join(x for x in (f"TIN {st.tin}" if st.tin else "", f"VAT {st.vat_no}" if st.vat_no else "") if x)]
    for b in bits:
        if b:
            left.append(Paragraph(_esc(b), S["s"]))
    right = [Paragraph(_esc(title), S["big"])]
    if number:
        right.append(Paragraph(_esc(number), S["rb"]))
    for t in extra_right:
        right.append(Paragraph(t, S["r"]))
    t = Table([[left, right]], colWidths=[300, 215])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _rule(S):
    from reportlab.platypus import HRFlowable
    return HRFlowable(width="100%", thickness=2, color=S["c"], spaceBefore=8, spaceAfter=10)


def _foot(S, url, code, words):
    from reportlab.platypus import Paragraph, Table, TableStyle
    t = Table([[_qr(url), [Paragraph(words, S["s"]), Paragraph(f"<b>Check it:</b> {_esc(url)}", S["s"]),
                           Paragraph(f"Code <b>{code}</b> · sealed in EasySign's ledger", S["s"])]]], colWidths=[72, 443])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _amounts(rows, S, cur, head, total_label=None, total=None):
    """A two-column table: name, amount (negative amounts in brackets)."""
    from reportlab.platypus import Paragraph, Table, TableStyle
    data = [[Paragraph(f"<b>{head}</b>", S["n"]), Paragraph("<b>Amount</b>", S["r"])]]
    for name, amt in rows:
        a = rules.dec(amt)
        data.append([Paragraph(_esc(name), S["n"]),
                     Paragraph(f"({rules.money(-a, cur)})" if a < 0 else rules.money(a, cur), S["r"])])
    if total_label:
        data.append([Paragraph(f"<b>{total_label}</b>", S["n"]), Paragraph(f"<b>{rules.money(total, cur)}</b>", S["r"])])
    t = Table(data, colWidths=[160, 92])
    style = [("LINEBELOW", (0, 0), (-1, 0), 0.8, S["c"]), ("TOPPADDING", (0, 0), (-1, -1), 3),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 2),
             ("RIGHTPADDING", (0, 0), (-1, -1), 2)]
    if total_label:
        style += [("LINEABOVE", (0, -1), (-1, -1), 0.8, S["line"]), ("BACKGROUND", (0, -1), (-1, -1), S["soft"])]
    t.setStyle(TableStyle(style))
    return t


def _build(story, title):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=36, bottomMargin=36,
                            title=title, author="EasyHotSpot")
    doc.build(story)
    return buf.getvalue()


def payslip_pdf(slip, st, code, url, ytd=None):
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    S, cur = _styles(st.color), rules.currency()
    run, staff = slip.run, slip.staff
    story = [_head(st, S, "PAYSLIP", run.period, [f"Pay date {run.pay_date:%d %b %Y}" if run.pay_date else ""]), _rule(S)]
    who = [["Name", staff.name, "Staff number", staff.staff_no or "—"],
           ["Position", staff.position or "—", "Department", staff.department or "—"],
           ["TIN", staff.tin or "—", f"{st.pension_name} number", staff.pension_no or "—"],
           ["Paid by", staff.get_pay_method_display() + (f" · {staff.bank_name} {staff.account_no}".rstrip()
                                                       if staff.pay_method == "bank" and staff.account_no else
                                                       f" · {staff.mobile_no}" if staff.pay_method == "mobile" and staff.mobile_no else ""),
            "Working days", str(run.working_days)]]
    t = Table([[Paragraph(f"<font color='#64748b'>{a}</font>", S["s"]), Paragraph(_esc(b), S["n"]),
                Paragraph(f"<font color='#64748b'>{c}</font>", S["s"]), Paragraph(_esc(d), S["n"])] for a, b, c, d in who],
              colWidths=[70, 190, 85, 170])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), S["soft"]), ("TOPPADDING", (0, 0), (-1, -1), 3),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story += [t, Spacer(1, 12)]
    L = slip.lines or {}
    earn = _amounts(L.get("earnings") or [], S, cur, "Earnings", "Gross pay", slip.gross)
    ded = _amounts(L.get("deductions") or [], S, cur, "Deductions", "Total deductions", slip.deductions)
    pair = Table([[earn, ded]], colWidths=[260, 255])
    pair.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [pair, Spacer(1, 12)]
    net = Table([[Paragraph("<b>NET PAY</b>", S["b"]), Paragraph(f"<b>{rules.money(slip.net, cur)}</b>", S["big"])]],
                colWidths=[260, 255])
    net.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), S["soft"]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                             ("LINEABOVE", (0, 0), (-1, 0), 2, S["c"]), ("TOPPADDING", (0, 0), (-1, -1), 8),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [net, Spacer(1, 10)]
    small = []
    for name, amt in (L.get("employer") or []):
        small.append(f"The employer also pays {_esc(name)}: {rules.money(amt, cur)}.")
    if ytd:
        small.append(f"Year to date ({run.year}): gross {rules.money(ytd['gross'], cur)} · PAYE "
                     f"{rules.money(ytd['paye'], cur)} · net {rules.money(ytd['net'], cur)}.")
    if slip.attendance.get("present") is not None:
        small.append(f"Days present ({slip.attendance.get('source', 'attendance')}): {slip.attendance['present']}.")
    if slip.note:
        small.append(_esc(slip.note))
    if st.payslip_note:
        small.append(_esc(st.payslip_note))
    for x in small:
        story.append(Paragraph(x, S["s"]))
    story += [Spacer(1, 18), _foot(S, url, code, "This payslip is issued by the box of the business. Anyone you show it to "
                                                 "(a bank, a landlord) can check it is genuine and unchanged.")]
    return _build(story, f"Payslip {run.period} — {staff.name}")


def invoice_pdf(inv, st, code, url):
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    S, cur = _styles(st.color), rules.currency()
    quote = inv.kind == "quote"
    right = [f"Date {inv.issue_date:%d %b %Y}" if inv.issue_date else ""]
    if inv.due_date:
        right.append(("Valid until " if quote else "Due ") + f"{inv.due_date:%d %b %Y}")
    story = [_head(st, S, "QUOTATION" if quote else "INVOICE", inv.number, right), _rule(S)]
    to = [Paragraph("<font color='#64748b'>" + ("QUOTE FOR" if quote else "BILL TO") + "</font>", S["s"]),
          Paragraph(_esc(inv.to_name or "—"), S["b"])]
    for x in (inv.to_address, " · ".join(y for y in (inv.to_phone, inv.to_email) if y),
              f"TIN {inv.customer.tin}" if inv.customer_id and inv.customer.tin else ""):
        if x:
            to.append(Paragraph(_esc(x), S["n"]))
    story += [Table([[to]], colWidths=[515]), Spacer(1, 12)]
    rows = [[Paragraph("<b>Description</b>", S["n"]), Paragraph("<b>Qty</b>", S["r"]), Paragraph("<b>Price</b>", S["r"]),
             Paragraph("<b>Amount</b>", S["r"])]]
    for ln in inv.lines:
        amount = rules.dec(ln["qty"]) * rules.dec(ln["price"])
        rows.append([Paragraph(_esc(ln["desc"]) + ("" if ln.get("vat") or not inv.vat_rate else " <font color='#64748b'>(no VAT)</font>"), S["n"]),
                     Paragraph(_esc(ln["qty"]), S["r"]), Paragraph(rules.money(ln["price"], cur), S["r"]),
                     Paragraph(rules.money(amount, cur), S["r"])])
    t = Table(rows, colWidths=[285, 50, 90, 90], repeatRows=1)
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 1, S["c"]), ("LINEBELOW", (0, 1), (-1, -1), 0.4, S["line"]),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [t, Spacer(1, 8)]
    sums = [["Subtotal", inv.subtotal]]
    if inv.discount:
        sums.append(["Discount", -inv.discount])
    if inv.vat:
        sums.append([f"VAT {rules._n(inv.vat_rate)}%", inv.vat])
    tot = [[Paragraph(n, S["r"]), Paragraph(f"({rules.money(-a, cur)})" if a < 0 else rules.money(a, cur), S["r"])]
           for n, a in sums]
    tot.append([Paragraph("<b>TOTAL</b>", S["rb"]), Paragraph(f"<b>{rules.money(inv.total, cur)}</b>", S["rb"])])
    tt = Table(tot, colWidths=[425, 90])
    tt.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), 1.5, S["c"]), ("BACKGROUND", (0, -1), (-1, -1), S["soft"])]))
    story += [tt, Spacer(1, 14)]
    if not quote and st.payment_details:
        story += [Paragraph("<b>How to pay</b>", S["b"]), Paragraph(_esc(st.payment_details), S["n"]), Spacer(1, 6)]
    for head, text in (("Notes", inv.notes), ("Terms", inv.terms)):
        if text:
            story += [Paragraph(f"<b>{head}</b>", S["b"]), Paragraph(_esc(text), S["n"]), Spacer(1, 6)]
    if st.footer:
        story.append(Paragraph(_esc(st.footer), S["s"]))
    story += [Spacer(1, 16), _foot(S, url, code, ("Open this quote" if quote else "Open this invoice")
                                   + " online, see what is still to pay, and check it is genuine.")]
    return _build(story, f"{inv.get_kind_display()} {inv.number}")


def receipt_pdf(pay, inv, st, code, url):
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
    S, cur = _styles(st.color), rules.currency()
    story = [_head(st, S, "RECEIPT", pay.receipt_no, [f"Date {pay.date:%d %b %Y}"]), _rule(S)]
    rows = [["Received from", inv.to_name or "—"], ["The sum of", rules.money(pay.amount, cur)],
            ["Paid by", pay.get_method_display() + (f" · {pay.reference}" if pay.reference else "")],
            ["For", f"{inv.get_kind_display()} {inv.number}" + (f" ({inv.issue_date:%d %b %Y})" if inv.issue_date else "")],
            ["Still to pay", rules.money(inv.balance, cur) if inv.balance else "Nothing — paid in full"]]
    t = Table([[Paragraph(f"<font color='#64748b'>{a}</font>", S["n"]), Paragraph(f"<b>{_esc(b)}</b>", S["n"])]
               for a, b in rows], colWidths=[130, 385])
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, S["line"]), ("TOPPADDING", (0, 0), (-1, -1), 6),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story += [t, Spacer(1, 10)]
    if pay.note:
        story.append(Paragraph(_esc(pay.note), S["n"]))
    story += [Spacer(1, 22), Paragraph("Thank you.", S["b"]), Spacer(1, 18),
              _foot(S, url, code, "This receipt is issued by the box of the business; check it is genuine.")]
    return _build(story, f"Receipt {pay.receipt_no}")


def lock(data, password):
    """The PDF opens only with the password (emailed payslips, when Settings asks for it)."""
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    w.encrypt(user_password=password, owner_password=None, algorithm="AES-256")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def period_name(year, month):
    return f"{calendar.month_name[month]} {year}"
