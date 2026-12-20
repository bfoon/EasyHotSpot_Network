"""Business on the file server: payroll and payslips, invoices, quotes and receipts, expenses (TapTap K, 20 Dec 2026)."""
import datetime
import io
import json
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail as djmail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from pypdf import PdfReader

from apps.business import docs, rules, services
from apps.business.models import (BusinessSettings, Customer, Expense, Invoice, IssuedDoc, Loan, PayRun, Payslip,
                                  Staff)
from apps.core.models import MailSettings, Module, UserProfile
from apps.core.modules import invalidate
from apps.files import storage
from apps.files.models import Drive, File, FileAccess, Member

U = get_user_model()
D = Decimal
BASE = "http://192.168.88.1"


def text(data, password=None):
    r = PdfReader(io.BytesIO(data))
    if password:
        r.decrypt(password)
    return "\n".join(p.extract_text() or "" for p in r.pages)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.data = tempfile.mkdtemp(prefix="ehs-biz-test-")
        self.addCleanup(shutil.rmtree, self.data, True)
        o = override_settings(DATA_DIR=self.data, EMAIL_HOST="")
        o.enable()
        self.addCleanup(o.disable)
        Module.objects.update_or_create(key="files", defaults={"enabled": True})
        invalidate()
        self.drive = Drive.objects.create(name="Box disk", path=tempfile.mkdtemp(dir=self.data), is_default=True,
                                          encrypted=False, slug="box")
        storage.ensure_drive_dirs(self.drive)
        self.boss = U.objects.create_superuser("boss", "boss@x.gm", "pw", first_name="Bakary", last_name="Foon")
        self.awa_u = self.person("awa")
        st = BusinessSettings.get()
        st.name, st.address, st.tin = "Kerr Wi-Fi", "Kairaba Avenue, Serrekunda", "1000123"
        st.save()
        self.awa = Staff.objects.create(staff_no="S001", name="Awa Jallow", email="awa@x.gm", position="Cashier",
                                        basic=D("10000"), allowances=[{"name": "Transport", "amount": "1500", "taxable": False},
                                                                      {"name": "Housing", "amount": "2000"}],
                                        user=self.awa_u, tin="555", pension_no="NPF-9")
        self.lamin = Staff.objects.create(staff_no="S002", name="Lamin Ceesay", email="lamin@x.gm", basic=D("3000"),
                                          pay_method="mobile", mobile_no="7001234")

    def person(self, name):
        u = U.objects.create_user(name, f"{name}@x.gm", "pw-pw-pw-pw", first_name=name.title())
        UserProfile.objects.update_or_create(user=u, defaults={"role": "files"})
        Member.objects.create(user=u)
        return u

    def read(self, f):
        return storage.read_bytes(File.objects.get(pk=f.pk).blob)


class RulesTests(Base):
    def test_paye_follows_the_2025_bands(self):
        B = BusinessSettings.get().bands()
        self.assertEqual(B[0], [36000, 0])
        for monthly, tax in ((3000, "0.00"), (3500, "25.00"), (5000, "175.00"), (10000, "1333.33")):
            self.assertEqual(rules.month_paye(monthly, B), D(tax), monthly)
        with self.assertRaises(ValueError):
            rules.clean_bands([[1000, 5], [500, 10], [None, 20]])
        self.assertEqual(rules.clean_bands([["40000", "0"], ["", "10"]]), [[40000.0, 0.0], [None, 10.0]])

    def test_a_payslip(self):
        run = PayRun(year=2026, month=12, working_days=22)
        s = Payslip(unpaid_days=D("2"), overtime_hours=D("4"), bonus=D("500"),
                    extra=[{"name": "Phone refund", "amount": "300", "taxable": False},
                           {"name": "Broken screen", "amount": "200", "kind": "deduction"}])
        out = rules.payslip(self.awa, s, run, BusinessSettings.get(), loans=[{"loan": "x", "name": "Salary advance", "amount": "1000"}])
        unpaid = (D("10000") / 22 * 2).quantize(D("0.01"))
        overtime = (D("10000") / 22 / 8 * 4 * D("1.5")).quantize(D("0.01"))
        gross = D("10000") - unpaid + D("1500") + D("2000") + overtime + D("500") + D("300")
        self.assertEqual(out["gross"], gross)
        self.assertEqual(out["taxable"], gross - D("1500") - D("300"))                 # untaxed allowances out
        self.assertEqual(out["pension_employee"], ((D("10000") - unpaid) * D("0.05")).quantize(D("0.01")))
        self.assertEqual(out["pension_employer"], ((D("10000") - unpaid) * D("0.10")).quantize(D("0.01")))
        self.assertEqual(out["paye"], rules.month_paye(out["taxable"], BusinessSettings.get().bands()))
        self.assertEqual(out["net"], gross - out["paye"] - out["pension_employee"] - D("200") - D("1000"))
        names = [n for n, _ in out["lines"]["deductions"]]
        self.assertEqual(names, ["Income tax (PAYE)", "SSHFC (5%)", "Broken screen", "Salary advance"])

    def test_a_loan_never_takes_more_than_the_pay(self):
        run = PayRun(year=2026, month=12, working_days=22)
        out = rules.payslip(self.lamin, Payslip(), run, BusinessSettings.get(),
                            loans=[{"loan": "x", "name": "Loan", "amount": "5000"}])
        self.assertEqual(out["net"], D("0.00"))
        self.assertTrue(out["problems"])

    def test_invoice_totals(self):
        lines = rules.clean_lines([{"desc": "Router", "qty": "2", "price": "2500"}, {"desc": "Install", "qty": 1, "price": "1000", "vat": False},
                                   {"desc": "", "price": ""}])
        self.assertEqual(len(lines), 2)
        self.assertEqual(rules.invoice_totals(lines, "600", 15), (D("6000.00"), D("675.00"), D("6075.00")))
        self.assertEqual(rules.invoice_totals(lines, "0", 15, vat_on=False), (D("6000.00"), D("0.00"), D("6000.00")))
        with self.assertRaises(ValueError):
            rules.clean_lines([{"desc": "x", "qty": "-1", "price": "5"}])


class PayrollTests(Base):
    def test_a_month_from_draft_to_paid(self):
        loan = Loan.objects.create(staff=self.awa, amount=D("2500"), monthly=D("1000"), start=datetime.date(2026, 11, 1))
        Staff.objects.create(name="Gone", basic=D("5000"), end_date=datetime.date(2026, 10, 31))
        run = services.new_run(self.boss, 2026, 12)
        self.assertEqual(run.working_days, 23)
        self.assertEqual(sorted(s.staff.name for s in run.slips.all()), ["Awa Jallow", "Lamin Ceesay"])
        slip = run.slips.get(staff=self.awa)
        services.set_inputs(run, slip, {"overtime_hours": "2", "bonus": "750", "note": "Well done"})
        slip.refresh_from_db()
        self.assertIn(["Bonus", "750.00"], slip.lines["earnings"])
        self.assertEqual(slip.lines["loans"][0]["amount"], "1000.00")
        services.approve(run, self.boss, BASE)
        run.refresh_from_db()
        self.assertEqual(run.status, "approved")
        loan.refresh_from_db()
        self.assertEqual(loan.repaid, D("1000.00"))
        slip.refresh_from_db()
        pdf = self.read(slip.file)
        t = text(pdf)
        for want in ("PAYSLIP", "December 2026", "Awa Jallow", "Kerr Wi-Fi", "TIN 1000123", "NET PAY", "Bonus", "Salary advance",
                     "Year to date", slip.code):
            self.assertIn(want, t)
        self.assertEqual(slip.file.folder.name, "2026-12 December")
        self.assertEqual(slip.file.folder.parent.name, "Payroll")
        self.assertTrue(FileAccess.objects.filter(file=slip.file, user=self.awa_u).exists())   # in her Shared with me
        doc = IssuedDoc.objects.get(code=slip.code)
        self.assertTrue(doc.seq)                                                          # in EasySign's ledger
        from apps.easysign.models import Entry
        e = Entry.objects.get(seq=doc.seq)
        self.assertEqual(e.data, {"kind": "payslip", "sha": doc.sha})                    # no names, no amounts
        with self.assertRaises(services.BizError):
            services.set_inputs(run, slip, {"bonus": "1"})
        # next month: the loan's last 1,500 → only 1,000 then 500
        run2 = services.new_run(self.boss, 2027, 1)
        services.approve(run2, self.boss, BASE)
        run3 = services.new_run(self.boss, 2027, 2)
        s3 = run3.slips.get(staff=self.awa)
        self.assertEqual(s3.lines["loans"][0]["amount"], "500.00")
        services.approve(run3, self.boss, BASE)
        loan.refresh_from_db()
        self.assertFalse(loan.active)
        self.assertEqual(services.new_run(self.boss, 2027, 3).slips.get(staff=self.awa).lines["loans"], [])
        services.mark_paid(run, datetime.date(2026, 12, 27))
        run.refresh_from_db()
        self.assertEqual(run.status, "paid")

    def test_reopen_revokes_the_payslips_and_gives_the_loan_back(self):
        loan = Loan.objects.create(staff=self.awa, amount=D("2500"), monthly=D("1000"), start=datetime.date(2026, 12, 1))
        run = services.new_run(self.boss, 2026, 12)
        services.approve(run, self.boss, BASE)
        code = run.slips.get(staff=self.awa).code
        with self.assertRaises(services.BizError):
            services.reopen(run, self.boss, " ")
        services.reopen(run, self.boss, "Wrong bonus")
        loan.refresh_from_db()
        self.assertEqual(loan.repaid, D("0.00"))
        self.assertTrue(IssuedDoc.objects.get(code=code).revoked)
        r = Client().get(f"/f/check/{code}/")
        self.assertContains(r, "no longer valid")
        self.assertContains(r, "Wrong bonus")
        services.approve(run, self.boss, BASE)
        self.assertNotEqual(run.slips.get(staff=self.awa).code, code)

    def test_payslips_are_emailed_with_the_boxs_email(self):
        run = services.new_run(self.boss, 2026, 12)
        with self.assertRaises(services.BizError):
            services.email_slips(run)                                                    # a draft
        services.approve(run, self.boss, BASE)
        with self.assertRaises(services.BizError):
            services.email_slips(run)                                                    # no email set up
        MailSettings.objects.update_or_create(pk=MailSettings.get().pk, defaults={"enabled": True, "host": "smtp.x.gm"})
        st = BusinessSettings.get()
        st.lock_payslips = True
        st.save()
        sent, failed = services.email_slips(run)
        self.assertEqual((sent, failed), (2, 0))
        m = next(x for x in djmail.outbox if x.to == ["awa@x.gm"])
        self.assertEqual(m.subject, "Your payslip for December 2026")
        self.assertIn("Hello Awa", m.body)
        self.assertIn("staff number", m.body)
        name, data, mime = m.attachments[0]
        self.assertTrue(PdfReader(io.BytesIO(data)).is_encrypted)
        self.assertIn("Awa Jallow", text(data, "S001"))
        self.assertTrue(run.slips.get(staff=self.awa).emailed_at)

    def test_exports_and_register_sheet(self):
        run = services.new_run(self.boss, 2026, 12)
        services.approve(run, self.boss, BASE)
        rows, _ = services.export(run, "paye")
        self.assertEqual(rows[0], ["Name", "TIN", "Staff number", "Gross pay", "Taxable pay", "PAYE"])
        self.assertEqual(rows[-1][0], "Total")
        rows, _ = services.export(run, "bank")
        self.assertEqual(rows[2][2], "Mobile money")
        rows, _ = services.export(run, "pension")
        self.assertEqual(rows[1][1], "NPF-9")
        f = services.register_to_sheet(run, self.boss)
        from apps.office import store
        book = store.load(f)
        self.assertEqual(book["sheets"][0]["cells"]["A1"]["v"], "Name")
        self.assertTrue(book["sheets"][0]["cells"]["F4"]["f"].startswith("=SUM(F2:F3"))

    def test_attendance_from_sense(self):
        from apps.iot.models import Person, Punch
        p = Person.objects.create(name="Awa Jallow", pin="7")
        self.awa.person = p
        self.awa.save()
        tz = datetime.timezone.utc
        for d in (1, 2, 2, 3):
            Punch.objects.create(person=p, at=datetime.datetime(2026, 12, d, 8, 0, tzinfo=tz))
        Punch.objects.create(person=p, at=datetime.datetime(2026, 12, 4, 8, 0, tzinfo=tz), granted=False)
        run = services.new_run(self.boss, 2026, 12)
        self.assertEqual(run.slips.get(staff=self.awa).attendance, {"present": 3, "source": "Sense"})


class InvoiceTests(Base):
    def draft(self, kind="invoice", **over):
        inv = Invoice.objects.create(kind=kind)
        d = {"to_name": "Banjul Hotel", "to_email": "acc@hotel.gm", "save_customer": True, "vat": True, "vat_rate": "15",
             "lines": [{"desc": "Hotspot setup", "qty": "1", "price": "15000"}, {"desc": "Monthly service", "qty": "3", "price": "2500"}],
             "discount": "500", **over}
        return services.save_invoice(inv, d, self.boss)

    def test_issue_pay_in_parts_and_receipts(self):
        inv = self.draft()
        self.assertEqual((inv.subtotal, inv.vat, inv.total), (D("22500.00"), D("3300.00"), D("25300.00")))
        self.assertTrue(Customer.objects.filter(name="Banjul Hotel").exists())
        services.issue_invoice(inv, self.boss, BASE)
        self.assertEqual(inv.number, "INV-0001")
        t = text(self.read(inv.file))
        for want in ("INVOICE", "INV-0001", "Banjul Hotel", "Hotspot setup", "VAT 15%", "25,300.00", inv.code):
            self.assertIn(want, t)
        with self.assertRaises(services.BizError):
            services.save_invoice(inv, {"lines": []}, self.boss)                          # issued: never changes
        p = services.pay(inv, {"amount": "10000", "method": "wave", "reference": "TX1"}, self.boss, BASE)
        inv.refresh_from_db()
        self.assertEqual((inv.state, inv.balance, p.receipt_no), ("part paid", D("15300.00"), "RC-0001"))
        self.assertIn("15,300.00", text(self.read(p.file)))
        with self.assertRaises(services.BizError):
            services.pay(inv, {"amount": "20000"}, self.boss, BASE)
        services.pay(inv, {"amount": "15300"}, self.boss, BASE)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        self.assertEqual(self.draft().number, "")                                         # drafts have no number yet
        nxt = self.draft()
        services.issue_invoice(nxt, self.boss, BASE)
        self.assertEqual(nxt.number, "INV-0002")
        r = Client().get(f"/f/check/{inv.code}/")
        self.assertContains(r, "INV-0001")
        self.assertContains(r, "Paid in full")
        self.assertEqual(Client().get(f"/f/check/{inv.code}/pdf/").status_code, 200)       # the customer downloads it

    def test_a_quote_becomes_an_invoice(self):
        q = self.draft("quote")
        services.issue_invoice(q, self.boss, BASE)
        self.assertEqual(q.number, "QT-0001")
        self.assertIn("QUOTATION", text(self.read(q.file)))
        inv = services.copy(q, self.boss, "invoice")
        q.refresh_from_db()
        self.assertEqual((q.status, inv.kind, inv.status, inv.from_quote_id), ("invoiced", "invoice", "draft", q.pk))
        self.assertEqual(inv.total, q.total)

    def test_void_and_email(self):
        inv = self.draft()
        services.issue_invoice(inv, self.boss, BASE)
        with self.assertRaises(services.BizError):
            services.email_invoice(inv)
        MailSettings.objects.update_or_create(pk=MailSettings.get().pk, defaults={"enabled": True, "host": "smtp.x.gm"})
        st = BusinessSettings.get()
        st.payment_details = "Wave 3001234"
        st.save()
        services.email_invoice(inv, message="Thank you for your business")
        m = djmail.outbox[-1]
        self.assertEqual(m.to, ["acc@hotel.gm"])
        self.assertIn("Wave 3001234", m.body)
        services.void(inv, "Typed the wrong amount")
        self.assertContains(Client().get(f"/f/check/{inv.code}/"), "no longer valid")


class ExpenseAndOverviewTests(Base):
    def test_expenses_with_a_receipt_and_the_month(self):
        e = services.add_expense({"date": "2026-12-03", "category": "Fuel & generator", "payee": "Elton", "amount": "2400",
                                  "vat": "300"}, SimpleUploadedFile("fuel.jpg", b"\xff\xd8jpeg", "image/jpeg"), self.boss)
        self.assertEqual(e.receipt.folder.name, "2026-12")
        self.assertEqual(e.receipt.folder.parent.name, "Expenses")
        from apps.billing.models import Sale
        Sale.objects.create(amount=D("5000"), plan_name="Day")
        Sale.objects.filter().update(created=datetime.datetime(2026, 12, 5, 12, tzinfo=datetime.timezone.utc))
        run = services.new_run(self.boss, 2026, 12)
        services.approve(run, self.boss, BASE)
        f = services.month_figures(2026, 12)
        self.assertEqual(f["wifi"], D("5000.00"))
        self.assertEqual(f["expenses"], D("2400.00"))
        self.assertEqual(f["payroll"], D(run.totals["cost"]))
        self.assertEqual(f["profit"], f["in"] - f["out"])

    def test_managers_get_the_folders_in_files(self):
        lamin_u = self.person("lamin")
        st = BusinessSettings.get()
        st.payroll_people = [lamin_u.pk]
        st.save()
        run = services.new_run(self.boss, 2026, 12)
        services.approve(run, self.boss, BASE)
        from apps.files.models import FolderAccess
        payroll = run.folder.parent
        self.assertTrue(FolderAccess.objects.filter(folder=payroll, user=lamin_u).exists())
        st = BusinessSettings.get()
        self.assertEqual(st.files_owner, self.boss)                   # the documents live in the boss's files
        st.payroll_people = []
        st.save()
        docs.share_folders(st)
        self.assertFalse(FolderAccess.objects.filter(folder=payroll, user=lamin_u).exists())
        self.assertTrue(services.can_payroll(self.boss))
        self.assertFalse(services.can_payroll(lamin_u))


class PageTests(Base):
    """The pages: who may open what, the invoice editor, the pay run inputs, My payslips."""

    def setUp(self):
        super().setUp()
        self.c = Client()

    def test_every_page_opens_for_an_admin(self):
        self.c.force_login(self.boss)
        run = services.new_run(self.boss, 2026, 12)
        inv = Invoice.objects.create(kind="invoice", to_name="Kotu Hotel", lines=[{"desc": "AP", "qty": "1", "price": "100", "vat": True}])
        cust = Customer.objects.create(name="Kotu Hotel")
        for url in ("", "staff/", "staff/new/", f"staff/{self.awa.pk}/", "payroll/", f"payroll/{run.pk}/", "me/",
                    "invoices/", "invoices/?show=all", "quotes/", "customers/", f"customers/{cust.pk}/", "expenses/",
                    "expenses/?month=2026-11", "settings/", f"invoices/{inv.pk}/"):
            r = self.c.get("/files/business/" + url)
            self.assertEqual(r.status_code, 200, url)
        self.assertEqual(self.c.get("/files/business/payroll/not-a-run/").status_code, 404)
        r = self.c.get(f"/files/business/payroll/{run.pk}/export/bank.xlsx")
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        self.assertEqual(self.c.get(f"/files/business/payroll/{run.pk}/export/secret.csv").status_code, 404)

    def test_staff_see_only_their_own_payslips(self):
        run = services.new_run(self.boss, 2026, 12)
        services.approve(run, self.boss, BASE)
        awa_slip, lamin_slip = run.slips.get(staff=self.awa), run.slips.get(staff=self.lamin)
        self.c.force_login(self.awa_u)
        self.assertRedirects(self.c.get("/files/business/"), "/files/business/me/")      # Business: their payslips
        r = self.c.get("/files/business/me/")
        self.assertContains(r, "December 2026")
        self.assertContains(r, f"/files/business/payroll/slip/{awa_slip.pk}/pdf/")
        self.assertNotContains(r, str(lamin_slip.pk))
        pdf = self.c.get(f"/files/business/payroll/slip/{awa_slip.pk}/pdf/")
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertIn("Awa Jallow", text(b"".join(pdf.streaming_content)))
        self.assertEqual(self.c.get(f"/files/business/payroll/slip/{lamin_slip.pk}/pdf/").status_code, 404)
        for url in ("staff/", "payroll/", f"payroll/{run.pk}/", "invoices/", "expenses/", "customers/"):
            self.assertEqual(self.c.get("/files/business/" + url).status_code, 403, url)
        r = self.c.post(f"/files/business/payroll/{run.pk}/do/", {"action": "reopen", "reason": "x"})
        self.assertEqual(r.status_code, 403)
        run.refresh_from_db()
        self.assertEqual(run.status, "approved")
        self.assertEqual(self.c.post("/files/business/settings/", {"part": "people", "payroll": [self.awa_u.pk]}).status_code, 403)

    def test_a_payroll_manager_chosen_by_the_admin(self):
        fatou = self.person("fatou")
        self.c.force_login(self.boss)
        r = self.c.post("/files/business/settings/", {"part": "people", "payroll": [str(fatou.pk)], "_ehs_wait": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(services.can_payroll(fatou) and services.can_books(fatou))
        self.c.force_login(fatou)
        self.assertEqual(self.c.get("/files/business/payroll/").status_code, 200)
        r = self.c.post("/files/business/payroll/", {"month": "2027-01", "_ehs_wait": "1"})
        run = PayRun.objects.get(year=2027, month=1)
        self.assertRedirects(r, f"/files/business/payroll/{run.pk}/")
        r = self.c.post("/files/business/settings/", {"part": "people", "payroll": [str(fatou.pk)], "books": [str(fatou.pk)]})
        self.assertEqual(r.status_code, 302)                       # refused, said in a message
        self.assertEqual(BusinessSettings.get().books_people, [])  # only an admin chooses who uses Business

    def test_the_inputs_add_up_as_you_type(self):
        self.c.force_login(self.boss)
        run = services.new_run(self.boss, 2026, 12)
        slip = run.slips.get(staff=self.lamin)
        r = self.c.post(f"/files/business/payroll/{run.pk}/do/",
                        {"action": "slip", "slip": str(slip.pk), "unpaid_days": "0", "overtime_hours": "4", "bonus": "250",
                         "note": "Night shifts", "extra": json.dumps([{"kind": "deduction", "name": "Broken phone", "amount": "100"}])},
                        HTTP_ACCEPT="application/json", HTTP_X_REQUESTED_WITH="fetch")
        d = r.json()
        self.assertTrue(d["ok"])
        ot = (D("3000") / run.working_days / 8 * 4 * D("1.5")).quantize(D("0.01"))
        self.assertEqual(D(d["slip"]["gross"]), D("3000") + ot + D("250"))
        self.assertEqual(D(d["slip"]["other"]), D("100.00"))
        self.assertEqual(D(d["totals"]["net"]), sum((s.net for s in run.slips.all()), D("0")))
        slip.refresh_from_db()
        self.assertEqual(slip.note, "Night shifts")
        services.approve(run, self.boss, BASE)
        r = self.c.post(f"/files/business/payroll/{run.pk}/do/", {"action": "slip", "slip": str(slip.pk), "bonus": "9"},
                        HTTP_ACCEPT="application/json", HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 400)
        self.assertIn("reopen", r.json()["error"])

    def test_the_invoice_editor_saves_and_issues(self):
        self.c.force_login(self.boss)
        r = self.c.get("/files/business/invoices/new/")
        inv = Invoice.objects.get()
        self.assertRedirects(r, f"/files/business/invoices/{inv.pk}/")
        body = {"to_name": "Banjul Beach Hotel", "to_email": "acc@bbh.gm", "save_customer": True, "vat": True, "vat_rate": "15",
                "discount": "100", "lines": [{"desc": "Access point", "qty": "10", "price": "650", "vat": True},
                                             {"desc": "", "qty": "1", "price": ""}]}
        r = self.c.post(f"/files/business/invoices/{inv.pk}/", json.dumps(body), content_type="application/json")
        d = r.json()
        self.assertEqual((d["subtotal"], d["vat"], d["total"]), ("6500.00", "960.00", "7360.00"))
        inv.refresh_from_db()
        self.assertEqual(inv.lines, [{"desc": "Access point", "qty": "10", "price": "650.00", "vat": True}])   # 10, not 1E+1
        self.assertEqual(Customer.objects.get().name, "Banjul Beach Hotel")
        body["customer"] = d["customer"]
        self.c.post(f"/files/business/invoices/{inv.pk}/", json.dumps(body), content_type="application/json")
        self.assertEqual(Customer.objects.count(), 1)                    # picked, not made twice
        bad = self.c.post(f"/files/business/invoices/{inv.pk}/", json.dumps({**body, "to_email": "not an email"}),
                          content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(bad.json()["ok"])
        r = self.c.post(f"/files/business/invoices/{inv.pk}/do/", {"action": "issue", "_ehs_wait": "1"})
        inv.refresh_from_db()
        self.assertEqual((inv.status, inv.number), ("issued", "INV-0001"))
        pdf = self.c.get(f"/files/business/invoices/{inv.pk}/pdf/")
        self.assertEqual(pdf["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("10", text(b"".join(pdf.streaming_content)))
        page = self.c.get(f"/files/business/invoices/{inv.pk}/")
        self.assertContains(page, "Record a payment")
        self.assertContains(page, f"/f/check/{inv.code}/")
        self.c.post(f"/files/business/invoices/{inv.pk}/do/", {"action": "pay", "amount": "7360", "method": "wave", "_ehs_wait": "1"})
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        p = inv.payments.get()
        self.assertEqual(self.c.get(f"/files/business/invoices/receipt/{p.pk}/pdf/").status_code, 200)
        st = self.c.get(f"/files/business/customers/{inv.customer_id}/statement.csv").content.decode("utf-8-sig")
        self.assertIn("Invoice INV-0001", st)
        self.assertTrue(st.strip().endswith(",0.00"))

    def test_expenses_page_records_with_the_receipt(self):
        self.c.force_login(self.boss)
        up = SimpleUploadedFile("nawec.jpg", b"\xff\xd8\xff photo", content_type="image/jpeg")
        r = self.c.post("/files/business/expenses/", {"amount": "1250", "date": "2026-12-05", "category": "Electricity (NAWEC)",
                                                      "payee": "NAWEC", "method": "wave", "receipt": up})
        self.assertRedirects(r, "/files/business/expenses/?month=2026-12")
        e = Expense.objects.get()
        self.assertEqual(self.c.get(f"/files/business/expenses/{e.pk}/receipt/").status_code, 200)
        page = self.c.get("/files/business/expenses/?month=2026-12")
        self.assertContains(page, "NAWEC")
        x = self.c.get("/files/business/expenses/?month=2026-12&export=csv").content.decode("utf-8-sig")
        self.assertIn("1250.00", x)
        self.c.force_login(self.awa_u)
        self.assertEqual(self.c.get(f"/files/business/expenses/{e.pk}/receipt/").status_code, 403)

    def test_settings_bands_and_the_gambia_preset(self):
        self.c.force_login(self.boss)
        run = services.new_run(self.boss, 2026, 12)
        before = run.slips.get(staff=self.awa).paye
        r = self.c.post("/files/business/settings/", {"part": "payroll", "band_upto": ["50000", ""], "band_rate": ["0", "10"],
                                                      "pension_employee": "5", "pension_employer": "10", "pension_name": "SSHFC",
                                                      "overtime_rate": "1.5", "hours_per_day": "8", "pay_day": "25", "_ehs_wait": "1"})
        self.assertEqual(r.status_code, 302)
        st = BusinessSettings.get()
        self.assertEqual(st.tax_bands, [[50000.0, 0.0], [None, 10.0]])
        self.assertNotEqual(run.slips.get(staff=self.awa).paye, before)          # drafts follow the new rules
        self.c.post("/files/business/settings/", {"part": "payroll", "band_upto": ["9", "5"], "band_rate": ["0", "10"],
                                                  "preset": "gambia", "_ehs_wait": "1"})
        self.assertEqual(BusinessSettings.get().tax_bands[0], [36000, 0])
        self.assertEqual(run.slips.get(staff=self.awa).paye, before)
        r = self.c.post("/files/business/settings/", {"part": "payroll", "band_upto": ["9", "5"], "band_rate": ["0", "10"]},
                        follow=True)
        self.assertContains(r, "Tax bands")
        self.assertEqual(BusinessSettings.get().tax_bands[0], [36000, 0])        # a bad table changes nothing

    def test_the_menu_shows_business_to_file_users(self):
        from apps.core.menu import build_menu
        items = [i["url"] for g in build_menu({"files"}, "files") for i in g["items"]]
        self.assertIn("/files/business/", items)
        self.assertIn("/files/business/me/", items)
