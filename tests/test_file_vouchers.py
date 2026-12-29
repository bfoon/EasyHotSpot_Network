"""File vouchers: what a scan does, who may do what, Excel in and out, the partner app's signature, the relay's door, QR
codes — and the one rule for sales figures (TapTap when connected, else the box)."""
import base64
import datetime
import hashlib
import io
import json
import struct
import threading
import zipfile
from decimal import Decimal
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.fvouchers import apk, redeem, relay
from apps.fvouchers.models import (Campaign, FileVoucher, FileVoucherSettings, Partner, Redemption, Settlement, SetupCode, Till, check_letter,
                                   new_code)
from apps.fvouchers.redeem import RedeemError
from apps.fvouchers.views import balances, make


def xlsx(rows):
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    b.seek(0)
    b.name = "list.xlsx"
    return b


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="files", defaults={"enabled": True})
        invalidate()
        U = get_user_model()
        self.boss = U.objects.create_superuser("boss", password="x")
        self.p = Partner.objects.create(name="Star Fuel")
        self.other = Partner.objects.create(name="Cinema")

    def camp(self, rule="money", amount=500, **kw):
        return Campaign.objects.create(name=kw.pop("name", "Test"), kind=kw.pop("kind", "gift"), rule=rule, amount=amount, **kw)

    def one(self, c, **kw):
        return make(c, [kw], "boss").vouchers.get()

    def take(self, v, n=[0], **kw):
        n[0] += 1
        kw.setdefault("partner", self.p)
        return redeem.take(v.code, ref=kw.pop("ref", f"scan-number-{n[0]}"), **kw)[0]

    def refused(self, code, fn, *a, **kw):
        with self.assertRaises(RedeemError) as e:
            fn(*a, **kw)
        self.assertEqual(e.exception.code, code, str(e.exception))
        return str(e.exception)

    def till(self, p=None):
        c = SetupCode.objects.create(partner=p or self.p, code="setup-code-" + new_code(), left=1, expires=timezone.now() + datetime.timedelta(days=1))
        return self.api("pair", {"setup": c.code, "name": "Pump 1"})["key"]

    def api(self, path, d=None, key="", status=200, **h):
        r = self.client.post("/fv/api/" + path, json.dumps(d or {}), content_type="application/json", **({"HTTP_AUTHORIZATION": "Bearer " + key} if key else {}), **h)
        self.assertEqual(r.status_code, status, r.content[:300])
        return r.json()


class RuleTests(Base):
    def test_money_in_parts(self):
        v = self.one(self.camp())
        r = self.take(v, amount="200")
        v.refresh_from_db()
        self.assertEqual((v.left, v.status, r.owed), (300, "part", 200))
        self.assertIn("300", self.refused("too_much", self.take, v, amount=301))
        self.refused("amount", self.take, v, amount=0)
        self.refused("number", self.take, v, amount="-5")
        self.refused("number", self.take, v, amount="nan")
        self.take(v, amount=300)
        v.refresh_from_db()
        self.assertEqual((v.left, v.status), (0, "used"))
        self.assertIn("Star Fuel", self.refused("used", self.take, v, amount=1))
        self.assertNotIn("Star Fuel", self.refused("used", self.take, v, amount=1, partner=self.other), "another partner is not told where")

    def test_units_are_paid_per_piece(self):
        v = self.one(self.camp("units", 20, unit="litre", unit_price=85))
        self.assertEqual(self.take(v, amount="12.5").owed, Decimal("1062.50"))
        self.assertEqual(redeem.look(v.code)["left_text"], "7.5 litres")

    def test_discount(self):
        v = self.one(self.camp("discount", 15, percent=True, cap=300, min_bill=100, kind="discount"))
        self.refused("bill", self.take, v)
        self.refused("min_bill", self.take, v, bill=99)
        r = self.take(v, bill=5000)
        self.assertEqual((r.off, r.owed), (300, 300), "never more than the cap")
        fixed = self.one(self.camp("discount", 50, uses=2))
        self.assertEqual(self.take(fixed, bill=30).off, 30, "never more than the bill")
        fixed.refresh_from_db()
        self.assertEqual(fixed.status, "part")
        v = self.one(self.camp("discount", 10, we_pay=False))
        self.assertEqual(self.take(v, bill=100).owed, 0)

    def test_ticket_paid_at_the_door(self):
        v = self.one(self.camp("entry", 1, kind="show", price=250), paid=False)
        self.assertEqual(redeem.look(v.code)["due"], "250.00")
        self.refused("pay", self.take, v)
        r = self.take(v, method="wave")
        v.refresh_from_db()
        self.assertEqual((r.collected, r.owed, v.paid, v.status), (250, -250, True, "used"))
        b = next(x for x in balances() if x["p"] == self.p)
        self.assertEqual(b["open"], -250, "they hold our money")
        Settlement.objects.create(partner=self.p, amount=-250)
        self.assertEqual(next(x for x in balances() if x["p"] == self.p)["open"], 0)

    def test_stamps(self):
        v = self.one(self.camp("stamps", 3, reward="Coffee"))
        self.assertEqual([self.take(v).reward for _ in range(2)], [False, False])
        self.assertEqual(redeem.look(v.code)["next"], "reward")
        self.assertTrue(self.take(v).reward)
        self.refused("used", self.take, v)

    def test_when_and_where(self):
        now, day = timezone.now(), datetime.timedelta(days=1)
        self.refused("early", self.take, self.one(self.camp(starts=now + day)), amount=1)
        self.refused("expired", self.take, self.one(self.camp(ends=now - day)), amount=1)
        c = self.camp()
        c.partners.add(self.other)
        self.refused("elsewhere", self.take, self.one(c), amount=1)
        c = self.camp(active=False)
        self.refused("stopped", self.take, self.one(c), amount=1)
        v = self.one(self.camp(days=7))
        self.take(v, amount=1)
        FileVoucher.objects.filter(pk=v.pk).update(first_at=now - 8 * day)
        self.refused("expired", self.take, v, amount=1)

    def test_the_same_scan_counts_once(self):
        v = self.one(self.camp())
        a, new = redeem.take(v.code, ref="the-same-scan", partner=self.p, amount=100)
        b, again = redeem.take(v.code, ref="the-same-scan", partner=self.p, amount=100)
        self.assertEqual((a.pk, new, again), (b.pk, True, False))
        v.refresh_from_db()
        self.assertEqual(v.left, 400)
        self.refused("ref", redeem.take, v.code, ref="the-same-scan", partner=self.other, amount=100)

    def test_taking_back(self):
        v = self.one(self.camp("entry", 1, price=50), paid=False)
        r = self.take(v, method="cash")
        redeem.undo(r, "till", self.p)
        v.refresh_from_db()
        self.assertEqual((v.left, v.status, v.paid, v.first_at), (1, "ready", False, None))
        r = self.take(v, method="cash")
        Redemption.objects.filter(pk=r.pk).update(created=timezone.now() - datetime.timedelta(minutes=11))
        r.refresh_from_db()
        self.refused("late", redeem.undo, r, "till", self.p)
        self.refused("undo", redeem.undo, r, "till", self.other)
        self.assertTrue(redeem.undo(r, "boss").undone_at, "the box may")
        v = self.one(self.camp())
        first = self.take(v, amount=1)
        self.take(v, amount=1)
        self.refused("newer", redeem.undo, first, "boss")

    def test_codes(self):
        c = new_code()
        self.assertEqual(check_letter(c[:11]), c[11])
        for t in (c, c.lower(), f"{c[:4]}-{c[4:8]}-{c[8:]}", f" {c[:4]} {c[4:8]} {c[8:]}", "EHSV:" + c, f"https://x.gm/gw/file-vouchers-ab12cd/v/{c}", f"http://10.0.0.1/fv/v/{c}/"):
            self.assertEqual(redeem.code_of(t), c, t)
        for t in ("", "x", "javascript:alert(1)", "a" * 600, "EHSV:../../x", None):
            self.assertEqual(redeem.code_of(t), "", t)
        wrong = c[:3] + ("2" if c[3] != "2" else "3") + c[4:]
        self.refused("typo", redeem.find, wrong)
        self.refused("unknown", redeem.find, new_code())


@skipUnless(connection.vendor == "postgresql", "SQLite has one writer at a time")
class RaceTests(TransactionTestCase):
    def test_two_phones_at_once(self):
        c = Campaign.objects.create(name="Show", kind="show", rule="entry", amount=1)
        v = make(c, [{}], "x").vouchers.get()
        ok, no, gate = [], [], threading.Barrier(6)

        def go(i):
            try:
                gate.wait()
                redeem.take(v.code, ref=f"phone-number-{i}")
                ok.append(i)
            except RedeemError as e:
                no.append(e.code)
            finally:
                connection.close()
        ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((len(ok), no), (1, ["used"] * 5))


class PhoneTests(Base):
    def test_a_phone_joins_scans_and_leaves(self):
        c = SetupCode.objects.create(partner=self.p, code="setup-code-for-one", left=1, expires=timezone.now() + datetime.timedelta(days=1))
        d = self.api("pair", {"setup": c.code, "name": "Pump 1"})
        self.assertEqual(self.api("pair", {"setup": c.code, "name": "again"}, status=403)["code"], "setup")
        k = d["key"]
        self.assertEqual(Till.objects.get().token, hashlib.sha256(k.encode()).hexdigest(), "the key itself is not kept")
        v = self.one(self.camp())
        self.assertEqual(self.api("look", {"code": v.code}, k)["voucher"]["ask"], "money")
        r = self.api("take", {"code": v.code, "ref": "first-scan-1", "amount": "50"}, k, HTTP_X_EHS_PUBLIC="door")
        self.assertEqual(r["receipt"]["left_text"], "GMD 450")
        self.assertEqual(Redemption.objects.get().via, "relay")
        self.assertEqual(self.api("me", {}, k)["today"]["scans"], 1)
        self.assertEqual(len(self.api("history", {}, k)["rows"]), 1)
        self.assertEqual(self.api("history", {}, self.till(self.other))["rows"], [], "a partner sees only its own scans")
        self.api("undo", {"ref": "first-scan-1"}, self.till(self.other), status=400)
        self.api("undo", {"ref": "first-scan-1"}, k)
        self.api("leave", {}, k)
        self.api("me", {}, k, status=401)

    def test_no_key_no_answer(self):
        v = self.one(self.camp())
        for p in ("me", "look", "take", "undo", "history", "leave"):
            self.api(p, {"code": v.code}, status=401)
            self.api(p, {"code": v.code}, "fvt_nonsense", status=401)
        k = self.till()
        Partner.objects.update(active=False)
        self.api("me", {}, k, status=401)

    def test_guessing_is_slowed(self):
        k = self.till()
        for _ in range(40):
            self.api("look", {"code": new_code()}, k, status=400)
        self.assertEqual(self.api("look", {"code": new_code()}, k, status=400)["code"], "slow")

    def test_phones_at_most(self):
        Partner.objects.filter(pk=self.p.pk).update(max_tills=1)
        self.till()
        c = SetupCode.objects.create(partner=self.p, code="one-too-many-code", left=1, expires=timezone.now() + datetime.timedelta(days=1))
        self.assertEqual(self.api("pair", {"setup": c.code}, status=403)["code"], "full")

    def test_a_customer_sees_the_voucher(self):
        v = self.one(self.camp(), holder="Awa Jallow", phone="7001122")
        r = self.client.get(f"/fv/v/{v.code}")
        self.assertContains(r, "GMD 500")
        self.assertNotContains(r, "Awa Jallow")
        self.assertNotContains(r, "/static/", msg_prefix="through the relay only this path is there")
        self.assertEqual(self.client.get("/fv/v/" + new_code()).status_code, 404)
        self.assertEqual(self.client.get("/fv/app/").status_code, 200)
        self.assertEqual(self.client.get("/fv/app/../../settings.py").status_code, 404)
        self.assertEqual(self.client.get("/fv/app/LICENSE").status_code, 404)


class AppTests(Base):
    def test_the_app_is_signed_for_this_partner(self):
        """APK Signature Scheme v2, checked here from the outside in, as a phone does."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        self.p.logo = "data:image/png;base64," + base64.b64encode(apk.icon(Partner(name="Logo"), 64)).decode()
        data = apk.build(self.p, "the-setup-code", [{"via": "network", "url": "http://10.0.0.1/fv"}])
        z = zipfile.ZipFile(io.BytesIO(data))
        self.assertIsNone(z.testzip())
        self.assertEqual(json.loads(z.read("assets/partner.json"))["setup"], "the-setup-code")
        arsc = z.getinfo("resources.arsc")
        self.assertEqual((arsc.compress_type, (arsc.header_offset + 30 + len(arsc.filename) + len(arsc.extra)) % 4), (0, 0))
        end = data.rfind(b"PK\x05\x06")
        table = struct.unpack("<I", data[end + 16:end + 20])[0]
        self.assertEqual(data[table - 16:table], apk.MAGIC)
        size = struct.unpack("<Q", data[table - 24:table - 16])[0]
        start = table - size - 8
        block = data[start + 8:table - 24]
        n, tag = struct.unpack("<QI", block[:12])
        self.assertEqual((tag, n + 8), (apk.V2, len(block)))

        def parts(b):
            out = []
            while b:
                k = struct.unpack("<I", b[:4])[0]
                out.append(b[4:4 + k])
                b = b[4 + k:]
            return out
        signed, sigs, pub = parts(parts(parts(block[12:])[0])[0])
        digests, certs, _extra = parts(signed)
        cert = x509.load_der_x509_certificate(parts(certs)[0])
        cert.public_key().verify(parts(parts(sigs)[0][4:])[0], signed, padding.PKCS1v15(), hashes.SHA256())
        plain_end = data[end:end + 16] + struct.pack("<I", start) + data[end + 20:]
        self.assertEqual(parts(parts(digests)[0][4:])[0], apk._digest(data[:start], data[table:end], plain_end))
        self.assertEqual(apk.signer()[1], cert, "the same key every time, or no phone could update")
        self.assertNotIn("PRIVATE", FileVoucherSettings.get().signer)

    def test_the_app_carries_what_the_web_version_is(self):
        """Forgetting mobile_partner/build.sh after a change here would send out an old app."""
        z = zipfile.ZipFile(apk.BASE)
        for n in ("index.html", "app.js", "app.css", "jsQR.js"):
            with open("static/partner/" + n, "rb") as f:
                self.assertEqual(z.read("assets/www/" + n), f.read(), f"{n}: run mobile_partner/build.sh")

    def test_downloads_need_a_living_code(self):
        self.client.force_login(self.boss)
        r = self.client.post(f"/files/vouchers/partners/{self.p.pk}/", {"do": "setup", "phones": 2, "days": 7}, HTTP_HOST="192.168.5.1", follow=True)
        self.assertEqual(FileVoucherSettings.get().home_url, "http://192.168.5.1")
        code = SetupCode.objects.get()
        self.assertContains(r, code.code)
        self.client.logout()
        self.assertEqual(self.client.get(f"/fv/get/{code.code}/app.apk")["Content-Type"], "application/vnd.android.package-archive")
        SetupCode.objects.update(expires=timezone.now())
        self.assertEqual(self.client.get(f"/fv/get/{code.code}/app.apk").status_code, 404)
        self.assertEqual(self.client.get(f"/fv/get/{code.code}").status_code, 404)


class PagesTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.boss)

    def test_every_page_opens(self):
        c = self.camp(price=50)
        v = self.one(c, holder="=cmd()")
        self.take(v, amount=5)
        for u in ("", "campaigns/", "new/", f"c/{c.pk}/", f"c/{c.pk}/edit/", f"c/{c.pk}/cards/", "scan/", "partners/", f"partners/{self.p.pk}/", "example.xlsx"):
            self.assertEqual(self.client.get("/files/vouchers/" + u).status_code, 200, u)
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(self.client.get(f"/files/vouchers/c/{c.pk}/export.xlsx").content)).active
        self.assertEqual(ws["C2"].value, "'=cmd()", "a name never becomes a formula")

    def test_who_may(self):
        U, c = get_user_model(), self.camp()
        for role, home, partners in (("operator", 200, 403), ("files", 403, 403), ("viewer", 200, 403), ("reseller", 403, 403)):
            u = U.objects.create_user(role, password="x")
            UserProfile.objects.update_or_create(user=u, defaults={"role": role})
            self.client.force_login(u)
            self.assertEqual(self.client.get("/files/vouchers/").status_code, home, role)
            self.assertEqual(self.client.get("/files/vouchers/partners/").status_code, partners, role)
            self.assertEqual(self.client.post(f"/files/vouchers/c/{c.pk}/add/", {"quantity": 1}).status_code, 200 if role == "operator" else 403, role)
        self.assertEqual(FileVoucher.objects.count(), 1)

    def test_from_excel(self):
        c = self.camp(price=100)
        url = f"/files/vouchers/c/{c.pk}/add/"
        post = lambda rows, **kw: self.client.post(url, {"file": xlsx(rows), **kw}, HTTP_X_REQUESTED_WITH="fetch")      # noqa: E731
        r = post([["Name", "Phone", "Value", "Paid", "Code"], ["Awa", "7001122", 250, "yes", ""], ["Lamin", "300", "", "no", "LAMIN-1"]], check=1)
        self.assertEqual((r.json()["count"], r.json()["bad"], FileVoucher.objects.count()), (2, [], 0), "looking makes nothing")
        self.assertEqual(post([["Name", "Phone", "Value", "Paid", "Code"], ["Awa", "7001122", 250, "yes", ""], ["Lamin", "300", "", "no", "LAMIN-1"]]).json()["count"], 2)
        a, b = FileVoucher.objects.order_by("number")
        self.assertEqual((a.holder, a.left, a.paid, b.code, b.left, b.paid), ("Awa", 250, True, "LAMIN-1", 500, False))
        r = post([["Name", "Value", "Code"], ["X", 10, "NEW-ONE"], ["Y", "abc", ""], ["Z", 1, "LAMIN-1"]])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(FileVoucher.objects.count(), 2, "one wrong row: nothing is made")
        self.assertEqual(post([["A", "B"], ["x", "y"]]).status_code, 400)
        bad = io.BytesIO(b"not a table")
        bad.name = "x.xlsx"
        self.assertEqual(self.client.post(url, {"file": bad}, HTTP_X_REQUESTED_WITH="fetch").status_code, 400)

    def test_one_code_for_everyone(self):
        c = self.camp("discount", 10, percent=True)
        self.assertEqual(self.client.post(f"/files/vouchers/c/{c.pk}/add/", {"code": "eid2027", "times": 3}).status_code, 200)
        for i in range(3):
            redeem.take("Eid2027", ref=f"shared-code-{i}", bill=100)
        self.refused("used", redeem.take, "EID2027", ref="shared-code-4", bill=100)
        self.assertEqual(self.client.post(f"/files/vouchers/c/{c.pk}/add/", {"code": "EID2027"}, HTTP_X_REQUESTED_WITH="fetch").status_code, 400)

    def test_scanned_campaigns_are_kept(self):
        c = self.camp()
        self.take(self.one(c), amount=1)
        self.client.post(f"/files/vouchers/c/{c.pk}/act/", {"do": "delete"})
        self.assertTrue(Campaign.objects.filter(pk=c.pk).exists())
        d = {"name": "New", "kind": "gift", "rule": "entry", "amount": "1"}
        r = self.client.post(f"/files/vouchers/c/{c.pk}/edit/", json.dumps(d), content_type="application/json", HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 400, "what printed vouchers do cannot change")

    def test_qr_codes(self):
        self.assertEqual(self.client.get("/files/qr/").status_code, 200)
        t = [["Name", "Link"], ["Awa", "https://a.gm"], ["Lamin", "https://b.gm"]]
        self.assertEqual(self.client.post("/files/qr/rows/", {"file": xlsx(t)}).json()["rows"], t)
        r = self.client.post("/files/qr/excel/", {"file": xlsx(t), "head": 1, "texts": json.dumps(["https://a.gm", "https://b.gm"])})
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual((ws["C1"].value, len(ws._images)), ("QR code", 2))


class RelayTests(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch("django.db.close_old_connections")      # the line's own process does this; here it is the test's database
        p.start()
        self.addCleanup(p.stop)

    def test_the_line_carries_file_vouchers_only_while_on(self):
        from apps.docker.services import share
        from apps.docker.share.client import public_now
        self.assertNotIn(relay.NAME, public_now())
        answer = {"sites": [{"app": relay.NAME, "url": "http://t:42000", "api": "https://t/gw/file-vouchers-abc123", "note": ""}]}
        with mock.patch.object(share, "_ask", return_value=answer) as ask, mock.patch.object(share, "call") as call:
            self.assertEqual(relay.switch(True), "")
            self.assertEqual([s["app"] for s in ask.call_args.kwargs["sites"]], [relay.NAME])
            call.assert_called_with("share_service", on=True, timeout=60)
            self.assertEqual(public_now()[relay.NAME]["box"], "/fv")
            self.assertEqual(relay.customer_base(), "https://t/gw/file-vouchers-abc123", "an http address never carries a customer's link")
            relay.switch(False)
            self.assertEqual(ask.call_args.kwargs["sites"], [])
            call.assert_called_with("share_service", on=False, timeout=60)
        self.assertNotIn(relay.NAME, public_now())
        self.assertEqual(relay.bases(), [])

    def test_when_taptap_says_no_it_stays_off(self):
        from apps.docker.services import share
        from apps.docker.services.engine import DockerError
        with mock.patch.object(share, "_ask", side_effect=DockerError("needs a subscription")):
            self.assertIn("subscription", relay.switch(True))
        self.assertFalse(FileVoucherSettings.get().public)

    def test_addresses_android_accepts(self):
        for a, b in (("https://192.168.5.1", "http://192.168.5.1"), ("https://10.0.0.1:443", "http://10.0.0.1"), ("http://10.0.0.1:8001", "http://10.0.0.1:8001"),
                     ("https://box.example.com", "https://box.example.com"), ("https://8.8.8.8", "https://8.8.8.8"), ("https://10.0.0.1:9443", "https://10.0.0.1:9443"), ("", "")):
            self.assertEqual(relay.plain(a), b)
        FileVoucherSettings.objects.update_or_create(pk=FileVoucherSettings.get().pk, defaults={"home_url": "https://192.168.5.1"})
        self.assertEqual(relay.bases(), [{"via": "network", "url": "http://192.168.5.1/fv"}], "also one that was saved before")
        FileVoucherSettings.objects.update(public=True)
        relay.got({"api": "http://taptapnetwork.com/gw/file-vouchers-abc123"})
        self.assertEqual(relay.bases()[1]["url"], "https://taptapnetwork.com/gw/file-vouchers-abc123")

    def test_the_box_tests_its_own_address(self):
        import urllib.error
        s = FileVoucherSettings.get()
        self.assertFalse(relay.check()[0])
        FileVoucherSettings.objects.update(public=True, public_api="https://t/gw/x")
        ping = self.client.post("/fv/api/ping").content
        from apps.docker.services import share
        with mock.patch("urllib.request.urlopen") as u, mock.patch.object(share, "changed"):
            u.return_value.__enter__.return_value.read.return_value = ping
            self.assertTrue(relay.check()[0])
            u.return_value.__enter__.return_value.read.return_value = b'{"ok": true, "box": "other"}'
            self.assertFalse(relay.check()[0])
            for code, word in ((502, "must say Running"), (404, "off and on again"), (503, "line to this box is down"), (500, "500")):
                u.side_effect = urllib.error.HTTPError("u", code, "", {}, io.BytesIO(b'{"error": "x"}'))
                self.assertIn(word, relay.check()[1])
            u.side_effect = OSError("down")
            self.assertIn("cannot reach TapTap", relay.check()[1])
        self.assertTrue(s.pk)

    def test_nothing_but_the_one_path(self):
        import asyncio

        from apps.docker.share.client import Client
        said = []

        class S:
            info = {"app": relay.NAME, "ip": "1.2.3.4"}

            def __init__(self, target):
                self.b = f"GET {target} HTTP/1.1\r\nHost: x\r\nX-Real-IP: 9.9.9.9\r\n\r\n".encode()

            async def read(self, n=65536):
                b, self.b = self.b, b""
                return b

            async def write(self, b):
                said.append(b)

            async def end(self):
                pass

            async def close(self):
                pass

        async def web(r, w):
            got.append((await r.readuntil(b"\r\n\r\n")).decode())
            w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await w.drain()
            w.close()
        got = []

        async def run():
            srv = await asyncio.start_server(web, "127.0.0.1", 0)
            c = Client(web=("127.0.0.1", srv.sockets[0].getsockname()[1]))
            c.public = {relay.NAME: {"mode": "site", "port": 0, "status": "box", "box": "/fv"}}
            for t in ("/_ehs/api/me", "/v/ABC", "/_ehs/../files/", "/%2e%2e/files/", "//files/", "/..\\files"):
                try:
                    await asyncio.wait_for(c.serve(S(t)), 3)
                except asyncio.TimeoutError:
                    pass
            srv.close()
        asyncio.run(run())
        self.assertEqual([g.split(" ")[1] for g in got], ["/fv/api/me", "/fv/v/ABC"])
        self.assertIn("X-Real-IP: 1.2.3.4", got[0])
        self.assertNotIn("9.9.9.9", got[0])


class SalesSourceTests(Base):
    def setUp(self):
        super().setUp()
        from apps.billing.models import Sale
        Sale.objects.create(channel="cash", amount=111)
        self.today = timezone.localdate()

    def connect(self):
        from apps.taptap.models import TapTapLink
        t = TapTapLink.get()
        t.enabled, t.token = True, "ttl_x"
        t.save()

    def answer(self, *a, extra=None, **kw):
        return {"router": "Westfield", "currency": "D", "total": "70.00", "count": 2, "daily": [[extra["to"], "70.00", 2]],
                "plans": [{"name": "1 day", "n": 2, "amount": "70.00"}], "methods": [{"name": "Wave", "n": 2, "amount": "70.00"}], "sellers": [],
                "recent": [{"id": 1, "at": timezone.now().isoformat(), "plan": "1 day", "amount": "35.00", "method": "Wave", "seller": "Lamin", "code": "…1234"}]}

    def test_the_box_when_not_connected(self):
        from apps.billing.services import source
        r = source.report(self.today)
        self.assertEqual((r["source"], r["total"], r["count"]), ("box", 111, 1))

    def test_taptap_only_when_connected(self):
        from apps.billing.services import source
        from apps.billing.tasks import day_summary
        from apps.link.services import relayclient
        self.connect()
        self.client.force_login(self.boss)
        with mock.patch.object(relayclient, "_taptap", side_effect=self.answer) as ask:
            r = source.report(self.today, wait=True)
            self.assertEqual((r["source"], r["total"], r["where"], r["currency"]), ("taptap", 70, "Westfield", "GMD"))
            source.report(self.today, wait=True)
            self.assertEqual(ask.call_count, 1, "kept for a minute")
            for u in ("/", "/billing/sales/"):
                p = self.client.get(u)
                self.assertContains(p, "From TapTap")
                self.assertNotContains(p, "111")
            self.assertContains(self.client.get("/billing/sales/?format=csv"), "Lamin")
            self.assertEqual(day_summary()["total"], 70)

    def test_no_answer_never_shows_the_boxs_numbers(self):
        from apps.billing.services import source
        from apps.link.services import relayclient
        self.connect()
        self.client.force_login(self.boss)
        with mock.patch.object(relayclient, "_taptap", side_effect=relayclient.RelayError("HTTP 404", 404)):
            r = source.report(self.today, wait=True)
            self.assertEqual((r["state"], r["total"]), ("error", None))
            self.assertIn("Update TapTap", r["why"])
            p = self.client.get("/")
            self.assertNotContains(p, "111")
            self.assertContains(p, "No figures from TapTap yet")
        cache.clear()
        with mock.patch.object(relayclient, "_taptap", side_effect=self.answer):
            source.report(self.today, wait=True)
        with mock.patch.object(relayclient, "_taptap", side_effect=relayclient.RelayError("relay unreachable: x")), mock.patch.object(source, "FRESH", -1):
            r = source.report(self.today, wait=True)
            self.assertEqual((r["state"], r["total"]), ("ok", 70), "the last figures stay, with the reason")
            self.assertTrue(r["why"])
