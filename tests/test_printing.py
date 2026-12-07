"""Module switches and the print server: counting, costing, release modes, vouchers, installers, analytics."""
import io
import os
import struct
import tempfile
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from agent import printing as AP
from agent.client import dry_agent
from apps.core.models import Module
from apps.core.modules import enabled_keys, invalidate, module_for_path, module_for_task
from apps.printing.models import (Computer, Department, Office, PrintJob, PrintPack, Printer, PrintSettings,
                                  PrintTransaction, PrintUser, PrintVoucher)
from apps.printing.services import analytics, pipeline, vouchers
from apps.printing.services.printers import provision


def pdf_bytes(pages=3, colour_page=None):
    from reportlab.lib.colors import HexColor
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i in range(pages):
        if colour_page == i:
            c.setFillColor(HexColor("#e01010"))
        else:
            c.setFillColor(HexColor("#000000"))
        c.drawString(72, 700, f"Page {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def admin_client(test):
    User = get_user_model()
    u = User.objects.create_superuser("boss", "b@x.gm", "pw")
    test.client.force_login(u)
    return u


def on(key="printing"):
    Module.objects.update_or_create(key=key, defaults={"enabled": True})
    invalidate()


def off(key):
    Module.objects.update_or_create(key=key, defaults={"enabled": False})
    invalidate()


def dry():
    a = dry_agent()
    if not hasattr(a, "_dry_cups"):
        a.handle({"cmd": "print_status", "args": {}})
    return a._dry_cups


class ModuleSwitchTests(TestCase):
    def setUp(self):
        cache.clear()
        admin_client(self)

    def test_registry_maps_urls_and_tasks(self):
        self.assertEqual(module_for_path("/printing/jobs/"), "printing")
        self.assertEqual(module_for_path("/print/r/abc/"), "printing")
        self.assertEqual(module_for_path("/hotspot/macs/"), "firewall")     # longest prefix wins
        self.assertEqual(module_for_path("/hotspot/plans/"), "hotspot")
        self.assertIsNone(module_for_path("/billing/webhook/x/"))           # payment callbacks stay open
        self.assertIsNone(module_for_path("/system/modules/"))
        self.assertEqual(module_for_task("apps.printing.tasks.housekeeping"), "printing")
        self.assertIsNone(module_for_task("apps.security.tasks.expire_blocks"))   # housekeeping always runs
        self.assertEqual(module_for_task("apps.security.tasks.sentinel"), "security")

    def test_printing_is_off_by_default_and_gated(self):
        self.assertNotIn("printing", enabled_keys(use_cache=False))
        r = self.client.get("/printing/")
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "Print server is turned off", status_code=404)
        self.client.logout()
        r = self.client.get("/print/")
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "not offered", status_code=404)
        r = self.client.get("/print/api/catalog", HTTP_ACCEPT="application/json")
        self.assertEqual(r.json()["error"], "module_off")

    def test_turn_on_from_the_off_page_and_menu(self):
        r = self.client.post("/system/modules/", {"single": "printing", "enabled": "1", "next": "/printing/"})
        self.assertRedirects(r, "/printing/", fetch_redirect_response=False)
        self.assertIn("printing", enabled_keys())
        self.assertEqual(self.client.get("/printing/").status_code, 200)
        self.assertContains(self.client.get("/"), "/printing/jobs/")
        # whole-form save turns everything unchecked off
        self.client.post("/system/modules/", {"hotspot": "on", "printing": "on"})
        keys = enabled_keys()
        self.assertIn("hotspot", keys)
        self.assertNotIn("lab", keys)
        self.assertEqual(self.client.get("/lab/").status_code, 404)
        self.assertNotContains(self.client.get("/"), 'href="/lab/"')

    def test_background_jobs_of_an_off_module_are_skipped(self):
        from apps.lab import tasks as lab_tasks
        off("lab")
        name = next(n for n in dir(lab_tasks) if hasattr(getattr(lab_tasks, n), "delay"))
        res = getattr(lab_tasks, name)()
        self.assertEqual(res, {"skipped": "module lab is off"})

    def test_shield_off_stops_the_ids_engine(self):
        from apps.core.services.config_builder import build_bundle, build_cfg
        from apps.security.models import SecuritySettings
        s = SecuritySettings.get()
        s.mode = "ids"
        s.save()
        self.assertNotEqual(build_cfg()["ids"]["mode"], "off")
        off("security")
        self.assertEqual(build_cfg()["ids"]["mode"], "off")
        self.assertTrue(any("disable --now ehs-suricata" in c for c in build_bundle()["cmds"]))


class PrintConfigTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_cups_and_firewall_follow_the_module(self):
        from apps.core.services.config_builder import build_bundle
        from apps.network.models import Network
        Network.objects.create(name="office", iface="eth1", cidr="10.10.0.1/24", zone="lan", dhcp_enabled=False)
        Network.objects.create(name="wifi", iface="eth2", cidr="10.20.0.1/22", zone="hotspot", dhcp_enabled=False)
        b = build_bundle()
        self.assertNotIn("/etc/cups/cupsd.conf", b["files"])
        self.assertNotIn("dport 631", b["nft"])
        self.assertTrue(any("disable --now ehs-printd" in c for c in b["cmds"]))
        on()
        b = build_bundle()
        conf = b["files"]["/etc/cups/cupsd.conf"]
        self.assertIn("Allow 10.10.0.0/24", conf)
        self.assertNotIn("10.20.0.0", conf)                       # hotspot not allowed by default
        self.assertIn("Release-Job", conf)
        self.assertIn('iifname "eth1" tcp dport 631', b["nft"])
        self.assertNotIn('"eth2" tcp dport 631', b["nft"])
        self.assertEqual(b["restart_if_changed"]["cups"], ["/etc/cups/cupsd.conf"])
        ps = PrintSettings.get()
        ps.zones = "lan,hotspot"
        ps.allow_from = "10.99.0.1-10.99.0.6"
        ps.save()
        b = build_bundle()
        self.assertIn("Allow 10.20.0.0/22", b["files"]["/etc/cups/cupsd.conf"])
        self.assertIn("Allow 10.99.0.4/31", b["files"]["/etc/cups/cupsd.conf"])     # range → networks
        self.assertIn('tcp dport 631', b["nft"])


class PageCountingTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def write(self, name, data):
        p = Path(self.tmp) / name
        p.write_bytes(data)
        return p

    def test_pdf_and_smart_colour(self):
        p = self.write("a.pdf", pdf_bytes(4, colour_page=2))
        r = AP.count_document(p)
        self.assertEqual((r["kind"], r["pages"]), ("pdf", 4))
        if r["coverage"] is not None:                   # Ghostscript present: one real colour page
            self.assertEqual(r["colour_pages"], 1)

    def test_urf_pwg_text(self):
        self.assertEqual(AP.count_document(self.write("a.urf", b"UNIRAST\x00" + struct.pack(">I", 7)))["pages"], 7)
        # two-page 8x2 gray PWG raster: each line = repeat byte 0 + "fill rest white" (128)
        hdr = bytearray(1796)
        struct.pack_into(">II", hdr, 372, 8, 2)
        struct.pack_into(">I", hdr, 388, 8)
        struct.pack_into(">I", hdr, 420, 1)
        page = bytes(hdr) + b"\x00\x80" * 2
        r = AP.count_document(self.write("a.pwg", b"RaS2" + page + page))
        self.assertEqual((r["kind"], r["pages"], r["colour_pages"]), ("pwg", 2, 0))
        r = AP.count_document(self.write("a.txt", b"line\n" * 130))
        self.assertEqual((r["kind"], r["pages"]), ("text", 3))


@override_settings(CURRENCY="GMD")
class PipelineTests(TestCase):
    def setUp(self):
        cache.clear()
        on()
        self.cups = dry()
        self.cups.printers.clear()
        self.cups.jobs.clear()
        self.office = Office.objects.create(name="Head office")
        self.fin = Department.objects.create(office=self.office, name="Finance", code="CC-100")
        self.pay = Department.objects.create(parent=self.fin, name="Payroll")
        self.pc = Computer.objects.create(hostname="FIN-PC1", ip="10.10.0.51", office=self.office, department=self.pay,
                                          billing=True)
        self.p = Printer.objects.create(name="finance-colour", device_uri="ipp://10.10.0.9/ipp/print", office=self.office,
                                        price_mono=Decimal("2"), price_colour=Decimal("10"), duplex_discount=0)
        provision(self.p)
        self.p.refresh_from_db()

    def job(self, user="awa", host="10.10.0.51", pages=4, colour=False, printer=None, copies=1):
        return self.cups.add_job(printer or self.p.name, user, host, "Budget.pdf", pages=pages, colour=colour,
                                 copies=copies)

    def test_provision_puts_the_queue_on_the_print_server(self):
        self.assertTrue(self.p.installed)
        self.assertEqual(self.cups.printers["finance-colour"]["device_uri"], "ehs:ipp://10.10.0.9/ipp/print")

    def test_direct_job_is_counted_costed_released_and_charged_to_the_department(self):
        self.job(pages=4)
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual(j.state, "released")
        self.assertEqual((j.computer, j.department, j.office), (self.pc, self.pay, self.office))
        self.assertEqual(j.user.username, "awa")
        self.assertEqual(j.user.department, self.pay)                    # auto-created user joins the PC's unit
        self.assertEqual((j.payer, j.charged), ("department", Decimal("8.00")))
        self.assertGreater(j.cost, 0)
        self.assertEqual(PrintTransaction.objects.get(job=j).amount, Decimal("-8.00"))
        pipeline.tick()
        j.refresh_from_db()
        self.assertEqual(j.state, "printed")
        # unit rolls up into its department
        qs, _, _ = analytics.jobs("today", department=str(self.fin.pk))
        self.assertEqual(analytics.summary(qs)["imp"], 4)

    def test_smart_colour_bills_only_coloured_pages(self):
        self.job(pages=4, colour=True)          # dry CUPS: all 4 marked colour
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual(j.colour_impressions, 4)
        self.assertEqual(j.price, Decimal("40.00"))
        PrintJob.objects.all().delete()
        self.cups.jobs.clear()
        jid = self.job(pages=4, colour=True)
        self.cups.jobs[jid]["_colour"] = 1      # inspection found one colour page
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual((j.colour_impressions, j.price), (1, Decimal("16.00")))

    def test_policies_force_duplex_and_grayscale(self):
        self.p.force_mono, self.p.duplex_over, self.p.duplex_discount = True, 3, 50
        self.p.save()
        self.job(pages=6, colour=True)
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual(j.forced, {"print-color-mode": "monochrome", "sides": "two-sided-long-edge"})
        self.assertEqual((j.colour_impressions, j.sheets, j.price), (0, 3, Decimal("6.00")))
        self.assertEqual(self.cups.jobs[j.cups_id]["sides"], "two-sided-long-edge")

    def test_pin_release_at_the_printer_station(self):
        self.p.mode = "pin"
        self.p.save()
        self.job()
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual(j.state, "waiting")
        self.assertTrue(j.pin)
        self.assertIn(f"PIN {j.pin}", self.cups.jobs[j.cups_id]["name"])        # visible in the OS print queue
        url = f"/print/r/{self.p.release_token}/"
        self.assertEqual(self.client.post(url, {"action": "pin", "pin": "000000"}).status_code, 400)
        self.client.post(url, {"action": "pin", "pin": j.user.pin})               # personal PIN
        r = self.client.get(url)
        self.assertContains(r, "Budget.pdf")
        r = self.client.post(url, {"action": "release", "job": [str(j.pk)]})
        self.assertContains(r, "printing on")
        j.refresh_from_db()
        self.assertEqual((j.state, j.released_by), ("released", f"station:{self.p.name}"))

    def test_pin_bruteforce_is_throttled(self):
        url = f"/print/r/{self.p.release_token}/"
        for _ in range(8):
            self.client.post(url, {"action": "pin", "pin": "11111"})
        self.assertContains(self.client.post(url, {"action": "pin", "pin": "22222"}), "Too many", status_code=400)

    def test_public_voucher_printing(self):
        self.p.mode = "voucher"
        self.p.save()
        b = vouchers.create_batch(name="Lib", kind="pages", value=10, price=50, quantity=2)
        v = b.vouchers.first()
        self.job(pages=4, colour=True, host="10.20.0.77", user="guest")
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual((j.state, j.payer), ("waiting", "voucher"))
        self.assertEqual(j.voucher_units, Decimal(4 * 3))           # colour page = 3 units
        with self.assertRaises(pipeline.ReleaseError):
            pipeline.release(j)                                    # no voucher
        with self.assertRaises(pipeline.ReleaseError):
            pipeline.release(j, voucher=v)                         # 10 units < 12
        big = vouchers.create_batch(name="Big", kind="credit", value=100, price=100, quantity=1).vouchers.get()
        url = f"/print/r/{self.p.release_token}/"
        self.client.post(url, {"action": "pin", "pin": j.pin})
        r = self.client.post(url, {"action": "release", "voucher": big.code.lower()})
        self.assertContains(r, "Voucher balance: 60")
        big.refresh_from_db()
        self.assertEqual(big.balance, Decimal("60.00"))
        self.assertIsNotNone(big.first_used)

    def test_cancel_after_release_refunds(self):
        u = PrintUser.objects.create(username="musa", billing="prepaid", balance=Decimal("20"))
        self.job(user="musa", pages=3)
        pipeline.tick()
        j = PrintJob.objects.get()
        u.refresh_from_db()
        self.assertEqual((j.payer, u.balance), ("user", Decimal("14.00")))
        self.cups.jobs[j.cups_id]["state"] = "aborted"          # printer failed
        pipeline.tick()
        j.refresh_from_db()
        u.refresh_from_db()
        self.assertEqual((j.state, u.balance), ("error", Decimal("20.00")))

    def test_low_balance_waits_and_top_up_releases(self):
        u = PrintUser.objects.create(username="musa", billing="prepaid", balance=Decimal("1"))
        self.job(user="musa", pages=3)
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual(j.state, "waiting")
        self.assertIn("Balance too low", j.reason)
        vouchers.topup_user(u, 50)
        pipeline.redecide(j)
        j.refresh_from_db()
        self.assertEqual(j.state, "released")

    def test_quota_and_unapproved_computer_wait(self):
        self.pay.monthly_pages = 5
        self.pay.save()
        self.job(pages=4)
        self.job(pages=4)
        pipeline.tick()
        a, b = PrintJob.objects.order_by("cups_id")
        self.assertEqual((a.state, b.state), ("released", "waiting"))
        self.assertIn("quota", b.reason)
        other = Computer.objects.create(hostname="NEW", ip="10.10.0.99", approved=False)
        self.job(host="10.10.0.99", pages=1)
        pipeline.tick()
        c = PrintJob.objects.get(computer=other)
        self.assertEqual(c.state, "waiting")
        admin_client(self)
        self.client.post(f"/printing/computers/{other.pk}/approve/", {"approve": "1"})
        c.refresh_from_db()
        self.assertEqual(c.state, "released")

    def test_follow_me_pool(self):
        mono = Printer.objects.create(name="hall-mono", device_uri="ipp://10.10.0.8/ipp/print")
        pool = Printer.objects.create(name="followme", kind="pool", mode="pin")
        pool.members.set([self.p, mono])
        provision(mono)
        provision(pool)
        self.job(printer="followme")
        pipeline.tick()
        j = PrintJob.objects.get()
        self.assertEqual(j.state, "waiting")
        url = f"/print/r/{mono.release_token}/"
        self.client.post(url, {"action": "pin", "pin": j.pin})
        self.client.post(url, {"action": "release"})
        j.refresh_from_db()
        self.assertEqual((j.state, j.printed_on), ("released", mono))
        self.assertEqual(self.cups.jobs[j.cups_id]["printer"], "hall-mono")

    def test_unreleased_jobs_expire_and_count_as_saved(self):
        self.p.mode = "pin"
        self.p.save()
        self.job(pages=10)
        pipeline.tick()
        PrintJob.objects.update(created=PrintJob.objects.get().created - __import__("datetime").timedelta(days=2))
        self.assertEqual(pipeline.expire_unreleased(), 1)
        qs, _, _ = analytics.jobs("30d")
        self.assertEqual(analytics.summary(qs)["saved_pages"], 10)

    def test_too_large_is_denied(self):
        self.p.max_job_pages = 50
        self.p.save()
        self.job(pages=60)
        pipeline.tick()
        self.assertEqual(PrintJob.objects.get().state, "denied")

    def test_web_upload_from_a_phone_pays_with_voucher(self):
        ps = PrintSettings.get()
        ps.upload_printer = self.p
        ps.save()
        from django.core.files.uploadedfile import SimpleUploadedFile
        with tempfile.TemporaryDirectory() as d, override_settings():
            from apps.printing import public
            public.UPLOAD_DIR = Path(d)
            os.environ["EHS_PRINT_UPLOADS"] = d
            AP.UPLOAD_DIR = Path(d)
            r = self.client.post("/print/upload/", {"file": SimpleUploadedFile("cv.pdf", pdf_bytes(2)),
                                                    "printer": str(self.p.pk), "copies": "1", "mono": "on"},
                                 REMOTE_ADDR="10.20.0.33")
        self.assertContains(r, "is ready")
        j = PrintJob.objects.get()
        self.assertEqual((j.source, j.payer, j.client_ip, j.pages), ("web", "voucher", "10.20.0.33", 2))
        v = vouchers.create_batch(name="x", kind="credit", value=20, price=20, quantity=1).vouchers.get()
        r = self.client.post("/print/", {"action": "pay", "job": [str(j.pk)], "code": v.code},
                             REMOTE_ADDR="10.20.0.33")
        self.assertContains(r, "sent to the printer")
        r = self.client.post("/print/", {"action": "pay", "job": [str(j.pk)], "code": v.code},
                             REMOTE_ADDR="10.20.0.34")          # someone else's device: not their job
        self.assertEqual(r.status_code, 400)

    def test_admin_pages_render(self):
        admin_client(self)
        self.job(pages=2)
        pipeline.tick()
        for url in ("/printing/", "/printing/jobs/", "/printing/printers/", "/printing/printers/add/",
                    f"/printing/printers/{self.p.pk}/", "/printing/departments/", "/printing/computers/",
                    "/printing/users/", "/printing/vouchers/", "/printing/analytics/", "/printing/analytics/?period=year",
                    f"/printing/analytics/department/{self.fin.pk}/", f"/printing/analytics/computer/{self.pc.pk}/",
                    f"/printing/analytics/user/{PrintUser.objects.first().pk}/", "/printing/statements/",
                    f"/printing/statements/{self.fin.pk}/", "/printing/install/", "/printing/settings/",
                    "/printing/packs/", "/print/", "/print/install/", "/print/release/", "/printing/offices/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get("/printing/analytics/?format=jobs")["Content-Type"], "text/csv")
        self.assertEqual(self.client.get("/printing/printers/stickers.pdf")["Content-Type"], "application/pdf")
        b = vouchers.create_batch(name="Cards", kind="pages", value=20, price=50, quantity=30)
        self.assertTrue(self.client.get(f"/printing/vouchers/{b.pk}/?format=pdf").content.startswith(b"%PDF"))

    def test_statement_snapshot(self):
        from apps.printing.services.statements import build
        from apps.printing.models import month_start
        self.job(pages=5)
        pipeline.tick()
        st = build(self.fin, month_start())
        self.assertEqual((st.impressions, st.charged), (5, Decimal("10.00")))
        self.assertEqual(st.detail["units"][0]["department__name"], "Payroll")


class InstallerTests(TestCase):
    def setUp(self):
        cache.clear()
        on()
        self.office = Office.objects.create(name="Head office")
        self.fin = Department.objects.create(office=self.office, name="Finance", billing=False)
        Printer.objects.create(name="finance", device_uri="ipp://x/ipp/print", office=self.office)
        self.ps = PrintSettings.get()

    def test_scripts_carry_the_key_only_when_valid(self):
        s = self.client.get(f"/print/install/windows.ps1?k={self.ps.enroll_key}&office=Head+office&billing=1",
                            HTTP_HOST="10.10.0.1").content.decode()
        self.assertIn("$Box = '10.10.0.1'", s)
        self.assertIn(self.ps.enroll_key, s)
        self.assertIn("$DefaultBilling = $true", s)
        self.assertIn("Microsoft IPP Class Driver", s)
        s = self.client.get("/print/install/windows.ps1?k=wrong", HTTP_HOST="10.10.0.1").content.decode()
        self.assertIn("$Key = ''", s)
        sh = self.client.get("/print/install/linux.sh?dept=Finance", HTTP_HOST="10.10.0.1").content.decode()
        self.assertIn("lpadmin -p", sh)
        self.assertIn('DEPARTMENT="${DEPARTMENT:-Finance}"', sh)
        cmd = self.client.get("/print/install/windows.cmd", HTTP_HOST="10.10.0.1")
        self.assertIn(b"windows.ps1", cmd.content)
        prof = self.client.get("/print/install/ios.mobileconfig", HTTP_HOST="10.10.0.1").content
        self.assertIn(b"com.apple.airprint", prof)
        self.assertIn(b"printers/finance", prof)

    def test_register_with_and_without_key(self):
        body = {"hostname": "FIN-PC7", "os": "windows", "user": "CORP\\awa", "full_name": "Awa Jallow",
                "office": "Head office", "department": "Head office › Finance", "billing": False, "mac": "AA-BB-CC-00-11-22"}
        r = self.client.post("/print/api/register", data=__import__("json").dumps(body), content_type="application/json",
                             REMOTE_ADDR="10.10.0.70", HTTP_HOST="10.10.0.1").json()
        c = Computer.objects.get()
        self.assertEqual((c.department, c.billing, c.ip, c.mac, c.owner.username), (self.fin, False, "10.10.0.70",
                                                                                     "aa:bb:cc:00:11:22", "awa"))
        self.assertEqual(r["printers"][0]["ipp_url"], "ipp://10.10.0.1:631/printers/finance")
        self.assertEqual(r["pin"], c.owner.pin)
        # the department is billed: a user without the key cannot switch billing off
        self.fin.billing = True
        self.fin.save()
        Computer.objects.all().delete()
        self.client.post("/print/api/register", data=__import__("json").dumps(body), content_type="application/json")
        self.assertTrue(Computer.objects.get().billing)
        body["key"] = self.ps.enroll_key                        # IT installer decides
        self.client.post("/print/api/register", data=__import__("json").dumps(body), content_type="application/json")
        self.assertFalse(Computer.objects.get().billing)
        # approval required for self-service installs
        self.ps.require_approval = True
        self.ps.save()
        r = self.client.post("/print/api/register?format=tsv", {"hostname": "LAPTOP9", "os": "linux", "user": "bob"})
        self.assertIn(b"approved by IT", r.content)
        self.assertIn(b"P\tfinance\t", r.content)
        self.assertFalse(Computer.objects.get(hostname="LAPTOP9").approved)

    def test_catalog_tsv(self):
        t = self.client.get("/print/api/catalog?format=tsv").content.decode()
        self.assertIn("O\t", t)
        self.assertIn("Head office › Finance", t)


class PrintPaymentTests(TestCase):
    def test_online_pack_purchase_issues_a_voucher_and_books_a_sale(self):
        cache.clear()
        on()
        on("billing")
        from apps.billing.models import PaymentGateway, Sale
        gw = PaymentGateway.objects.create(kind="sandbox", name="Sandbox")
        pack = PrintPack.objects.create(name="20 pages", kind="pages", value=20, price=50)
        r = self.client.post("/print/buy/", {"pack": str(pack.pk), "gateway": str(gw.pk), "phone": "7000000"})
        self.assertEqual(r.status_code, 302)
        from apps.billing.models import Payment
        p = Payment.objects.get()
        Payment.objects.filter(pk=p.pk).update(created=p.created - __import__("datetime").timedelta(seconds=10))
        r = self.client.get(f"/print/buy/{p.reference}/?format=json").json()
        self.assertEqual(r["status"], "paid")
        v = PrintVoucher.objects.get(code=r["code"])
        self.assertEqual((v.kind, v.balance), ("pages", Decimal("20")))
        self.assertEqual(Sale.objects.get(payment=p).channel, "print")
