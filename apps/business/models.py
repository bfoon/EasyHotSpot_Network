"""Business on the file server: staff and payroll (payslips), invoices, quotes and receipts, customers, expenses.

Every payslip, invoice, quote and receipt the box issues is a PDF in Files, with a QR code to check it is genuine:
its fingerprint goes into EasySign's ledger (IssuedDoc), witnessed by other boxes like signed documents.
Money is Decimal, two places; amounts are in the box's currency (System › Settings, GMD by default).
"""
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel, SingletonModel

D0 = Decimal("0.00")
MONEY = {"max_digits": 14, "decimal_places": 2, "default": D0}

# The Gambia from 1 January 2025 (GRA): yearly taxable income → rate. None = everything above. Editable in Settings:
# the 2027 budget announced a review of these brackets.
GAMBIA_BANDS = [[36000, 0], [46000, 5], [56000, 10], [66000, 15], [76000, 20], [None, 25]]
EXPENSE_CATEGORIES = ["Internet & data", "Electricity (NAWEC)", "Fuel & generator", "Rent", "Equipment & repairs",
                      "Transport", "Phone & airtime", "Supplies", "Marketing", "Bank & mobile money fees",
                      "Taxes & licences", "Salaries (outside payroll)", "Other"]


def new_code():
    """12 letters and digits a person can read out (no 0/O, 1/I/L) — the key of a check page."""
    abc = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(abc) for _ in range(12))


class BusinessSettings(SingletonModel):
    # on the documents
    name = models.CharField(max_length=120, blank=True, help_text="Blank: the business name of System › Settings")
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=60, blank=True)
    email = models.EmailField(blank=True)
    website = models.CharField(max_length=120, blank=True)
    tin = models.CharField(max_length=40, blank=True, verbose_name="TIN")
    vat_no = models.CharField(max_length=40, blank=True, verbose_name="VAT number")
    color = models.CharField(max_length=7, default="#0f766e", help_text="The colour of the documents")
    # invoices, quotes, receipts
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("15.00"))
    vat_on = models.BooleanField(default=False, help_text="Charge VAT on new invoices (VAT-registered businesses)")
    invoice_prefix = models.CharField(max_length=10, default="INV-")
    quote_prefix = models.CharField(max_length=10, default="QT-")
    receipt_prefix = models.CharField(max_length=10, default="RC-")
    next_invoice = models.PositiveIntegerField(default=1)
    next_quote = models.PositiveIntegerField(default=1)
    next_receipt = models.PositiveIntegerField(default=1)
    due_days = models.PositiveSmallIntegerField(default=14, help_text="Days to pay an invoice")
    quote_days = models.PositiveSmallIntegerField(default=30, help_text="Days a quote is valid")
    payment_details = models.TextField(blank=True, help_text="How customers pay: bank account, Wave/QMoney/Afrimoney number…")
    terms = models.TextField(blank=True)
    footer = models.CharField(max_length=200, blank=True)
    # payroll
    tax_bands = models.JSONField(default=list, blank=True, help_text="[[up to, rate %], …] per year; [None, rate] last")
    pension_employee = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("5.00"))
    pension_employer = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("10.00"))
    pension_base = models.CharField(max_length=6, choices=[("basic", "Basic salary"), ("gross", "Gross pay")],
                                    default="basic")
    pension_name = models.CharField(max_length=40, default="SSHFC")
    pension_before_tax = models.BooleanField(default=False, help_text="The employee's pension is taken off before tax")
    hours_per_day = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal("8.0"))
    overtime_rate = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("1.50"))
    pay_day = models.PositiveSmallIntegerField(default=28)
    payslip_note = models.CharField(max_length=200, blank=True)
    lock_payslips = models.BooleanField(default=False, help_text="Emailed payslips open with the staff number")
    email_subject = models.CharField(max_length=160, default="Your payslip for {period}")
    email_body = models.TextField(default="Hello {first_name},\n\nYour payslip for {period} is attached.\n\n"
                                          "Net pay: {net}\n\nThank you for your work.\n{business}")
    # who may use it (besides the admins): user ids
    payroll_people = models.JSONField(default=list, blank=True)
    books_people = models.JSONField(default=list, blank=True)
    expense_categories = models.JSONField(default=list, blank=True)
    files_owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+", help_text="Whose files keep the business documents")

    def bands(self):
        return self.tax_bands or GAMBIA_BANDS

    def categories(self):
        return self.expense_categories or EXPENSE_CATEGORIES

    def display_name(self):
        if self.name:
            return self.name
        from apps.core.models import ApplianceSettings
        return ApplianceSettings.get().business_name


class Staff(BaseModel):
    PAY = [("bank", "Bank transfer"), ("mobile", "Mobile money"), ("cash", "Cash")]
    staff_no = models.CharField(max_length=20, blank=True, verbose_name="Staff number")
    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    position = models.CharField(max_length=80, blank=True)
    department = models.CharField(max_length=80, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True, help_text="Last day: not paid after this month")
    active = models.BooleanField(default=True)
    basic = models.DecimalField(verbose_name="Basic salary (month)", **MONEY)
    allowances = models.JSONField(default=list, blank=True, help_text='[{"name", "amount", "taxable"}] every month')
    deductions = models.JSONField(default=list, blank=True, help_text='[{"name", "amount"}] every month')
    pay_method = models.CharField(max_length=6, choices=PAY, default="bank")
    bank_name = models.CharField(max_length=80, blank=True)
    account_no = models.CharField(max_length=40, blank=True)
    mobile_no = models.CharField(max_length=40, blank=True, verbose_name="Mobile money number")
    tin = models.CharField(max_length=40, blank=True, verbose_name="TIN")
    pension_no = models.CharField(max_length=40, blank=True, verbose_name="SSHFC number")
    pension = models.BooleanField(default=True, help_text="Pays into the pension fund")
    tax = models.BooleanField(default=True, help_text="PAYE applies")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="staff_records", help_text="Their account on the box: My payslips")
    person = models.ForeignKey("iot.Person", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               help_text="Sense: their attendance")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def first_name(self):
        return (self.name or "").split(" ")[0]


class Loan(BaseModel):
    """A salary advance or a loan, paid back from the pay, a set amount a month, until it is paid."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name="loans")
    title = models.CharField(max_length=80, default="Salary advance")
    amount = models.DecimalField(**MONEY)
    monthly = models.DecimalField(verbose_name="Paid back each month", **MONEY)
    repaid = models.DecimalField(**MONEY)
    start = models.DateField(help_text="The first month it is taken from the pay")
    active = models.BooleanField(default=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-start"]

    @property
    def left(self):
        return max(D0, (self.amount or D0) - (self.repaid or D0))


class PayRun(BaseModel):
    STATUS = [("draft", "Draft"), ("approved", "Approved"), ("paid", "Paid")]
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="draft", db_index=True)
    working_days = models.PositiveSmallIntegerField(default=22)
    pay_date = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    totals = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    folder = models.ForeignKey("files.Folder", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-year", "-month", "-created"]

    @property
    def period(self):
        import calendar
        return f"{calendar.month_name[self.month]} {self.year}"

    def __str__(self):
        return self.title or self.period


class Payslip(BaseModel):
    run = models.ForeignKey(PayRun, on_delete=models.CASCADE, related_name="slips")
    staff = models.ForeignKey(Staff, on_delete=models.PROTECT, related_name="slips")
    # what the month adds (the manager types these in a draft)
    unpaid_days = models.DecimalField(max_digits=5, decimal_places=1, default=Decimal("0.0"))
    overtime_hours = models.DecimalField(max_digits=6, decimal_places=1, default=Decimal("0.0"))
    bonus = models.DecimalField(**MONEY)
    extra = models.JSONField(default=list, blank=True, help_text='[{"name", "amount", "kind": earning|deduction, "taxable"}] this month only')
    note = models.CharField(max_length=200, blank=True)
    # worked out (rules.payslip), kept as they were when approved
    lines = models.JSONField(default=dict, blank=True, help_text="earnings, deductions, employer: [[name, amount]]")
    basic = models.DecimalField(**MONEY)
    gross = models.DecimalField(**MONEY)
    taxable = models.DecimalField(**MONEY)
    paye = models.DecimalField(**MONEY)
    pension_employee = models.DecimalField(**MONEY)
    pension_employer = models.DecimalField(**MONEY)
    deductions = models.DecimalField(**MONEY)
    net = models.DecimalField(**MONEY)
    attendance = models.JSONField(default=dict, blank=True, help_text="Sense: days present in the month")
    problems = models.JSONField(default=list, blank=True)
    # issued
    code = models.CharField(max_length=16, blank=True, db_index=True)
    file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    emailed_at = models.DateTimeField(null=True, blank=True)
    emailed_to = models.CharField(max_length=254, blank=True)
    email_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["staff__name"]
        unique_together = [("run", "staff")]


class Customer(BaseModel):
    name = models.CharField(max_length=160)
    contact = models.CharField(max_length=120, blank=True, verbose_name="Contact person")
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    tin = models.CharField(max_length=40, blank=True, verbose_name="TIN")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Invoice(BaseModel):
    """An invoice or a quote. Issued: numbered, a PDF in Files, sealed — it never changes after; payments add receipts."""
    KINDS = [("invoice", "Invoice"), ("quote", "Quote")]
    STATUS = [("draft", "Draft"), ("issued", "Issued"), ("paid", "Paid"), ("void", "Void"),
              ("accepted", "Accepted"), ("declined", "Declined"), ("invoiced", "Invoiced")]
    kind = models.CharField(max_length=8, choices=KINDS, default="invoice", db_index=True)
    number = models.CharField(max_length=24, blank=True, db_index=True)
    status = models.CharField(max_length=9, choices=STATUS, default="draft", db_index=True)
    customer = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.SET_NULL, related_name="invoices")
    to_name = models.CharField(max_length=160, blank=True)
    to_email = models.EmailField(blank=True)
    to_phone = models.CharField(max_length=40, blank=True)
    to_address = models.TextField(blank=True)
    issue_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True, help_text="Invoices: to pay by · quotes: valid until")
    lines = models.JSONField(default=list, blank=True, help_text='[{"desc", "qty", "price", "vat": bool}]')
    discount = models.DecimalField(**MONEY)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=D0)
    subtotal = models.DecimalField(**MONEY)
    vat = models.DecimalField(**MONEY)
    total = models.DecimalField(**MONEY)
    paid = models.DecimalField(**MONEY)
    notes = models.TextField(blank=True)
    terms = models.TextField(blank=True)
    code = models.CharField(max_length=16, blank=True, db_index=True)
    file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    sent_at = models.DateTimeField(null=True, blank=True)
    emailed_to = models.CharField(max_length=254, blank=True)
    from_quote = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="invoices")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    void_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-issue_date", "-created"]

    @property
    def balance(self):
        return max(D0, (self.total or D0) - (self.paid or D0))

    @property
    def overdue(self):
        from django.utils import timezone
        return (self.kind == "invoice" and self.status == "issued" and self.due_date is not None
                and self.due_date < timezone.localdate() and self.balance > 0)

    @property
    def state(self):
        """What to show: draft, issued, part paid, overdue, paid, void; quotes: sent, accepted, declined, invoiced."""
        if self.kind == "quote":
            return {"issued": "sent"}.get(self.status, self.status)
        if self.status == "issued":
            if self.overdue:
                return "overdue"
            if self.paid and self.paid > 0:
                return "part paid"
        return self.status

    def label(self):
        return f"{self.get_kind_display()} {self.number}" if self.number else f"Draft {self.get_kind_display().lower()}"


class Payment(BaseModel):
    METHODS = [("cash", "Cash"), ("wave", "Wave"), ("qmoney", "QMoney"), ("afrimoney", "Afrimoney"),
               ("bank", "Bank transfer"), ("cheque", "Cheque"), ("card", "Card"), ("other", "Other")]
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="payments")
    date = models.DateField()
    amount = models.DecimalField(**MONEY)
    method = models.CharField(max_length=10, choices=METHODS, default="cash")
    reference = models.CharField(max_length=80, blank=True)
    note = models.CharField(max_length=200, blank=True)
    receipt_no = models.CharField(max_length=24, blank=True)
    code = models.CharField(max_length=16, blank=True, db_index=True)
    file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-created"]


class Expense(BaseModel):
    METHODS = Payment.METHODS
    date = models.DateField()
    category = models.CharField(max_length=60)
    payee = models.CharField(max_length=120, blank=True)
    description = models.CharField(max_length=200, blank=True)
    amount = models.DecimalField(**MONEY)
    vat = models.DecimalField(verbose_name="VAT in it", **MONEY)
    method = models.CharField(max_length=10, choices=METHODS, default="cash")
    reference = models.CharField(max_length=80, blank=True)
    receipt = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    staff = models.ForeignKey(Staff, null=True, blank=True, on_delete=models.SET_NULL, related_name="expenses",
                              help_text="Paid by a staff member (to pay back)")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-created"]


class IssuedDoc(BaseModel):
    """Every payslip, invoice, quote and receipt issued: what its check page (/f/check/<code>/) says, and its
    fingerprint in EasySign's ledger. Only what is printed on the document itself is shown there."""
    KINDS = [("payslip", "Payslip"), ("invoice", "Invoice"), ("quote", "Quote"), ("receipt", "Receipt")]
    code = models.CharField(max_length=16, unique=True, default=new_code)
    kind = models.CharField(max_length=8, choices=KINDS)
    number = models.CharField(max_length=40, blank=True)
    holder = models.CharField(max_length=160, blank=True, help_text="Who it is for")
    amount = models.CharField(max_length=60, blank=True, help_text="As printed: GMD 12,450.00")
    period = models.CharField(max_length=60, blank=True)
    issued_at = models.DateTimeField()
    sha = models.CharField(max_length=64, blank=True)
    seq = models.PositiveBigIntegerField(null=True, blank=True, help_text="Its entry in EasySign's ledger")
    obj = models.UUIDField(null=True, blank=True)
    downloadable = models.BooleanField(default=False, help_text="The check page offers the PDF (invoices, quotes)")
    revoked = models.BooleanField(default=False)
    revoked_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-issued_at"]
