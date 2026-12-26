"""Print near you: hosted printers (fixed address, no internet, GPS, prices and discounts), the customer's order
on the portal (the file stays on the phone), Wave held until collection or cash, the provider's desk and code."""
import datetime
import json
import os
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from agent import printing as AP
from agent.client import dry_agent
from apps.billing.models import Payment, PaymentGateway, Sale
from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import MacRule
from apps.network.models import Network, StaticLease
from apps.printing.market_views import host_from
from apps.printing.models import PrintJob, PrintOrder, PrintPayout, PrintShop, Printer
from apps.printing.services import market, pipeline
from engine import nft

HERE = (13.4550, -16.5788)


def pdf(pages=7):
    """A small real PDF with this many pages."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{3 + i} 0 R" for i in range(pages)), pages)]
    objs += ["<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >>" for _ in range(pages)]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def J(client, url, body=None, **h):
    return client.post(url, data=json.dumps(body or {}), content_type="application/json", **h)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("printing", "billing"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.net = Network(name="wifi", iface="eth2", cidr="10.20.0.1/22", zone="hotspot")
        self.net.full_clean()
        self.net.save()
        ms = market.ms()
        ms.enabled, ms.site_lat, ms.site_lng, ms.fee_pct = True, 13.4549, -16.5790, Decimal("10")
        ms.save()
        self.gw = PaymentGateway.objects.create(kind="sandbox", name="Wave (test)", enabled=True)
        self.awa = self.host("Awa's Print Shop", "10.20.0.50", "00:1b:a9:11:22:33", 13.4561, -16.5775,
                             price_bw=5, price_colour=15, colour=True, discount_from=10, discount_pct=20)
        self.lamin = self.host("Lamin Copy Centre", "10.20.0.51", "3c:2a:f4:44:55:66", 13.4532, -16.5812,
                               price_bw=4, colour=False)

    def host(self, name, ip, mac, lat, lng, **kw):
        shop, self.notes = host_from({"provider_name": name, "phone": "7012345", "name": name, "ip": ip, "mac": mac,
                                      "lat": lat, "lng": lng, "landmark": "next to the pharmacy", **kw}, by="boss")
        return shop

    def order(self, shop=None, pay="cash", files=None, **kw):
        body = {"shop": shop if isinstance(shop, str) else str((shop or self.awa).pk), "pay": pay, "lat": HERE[0], "lng": HERE[1],
                "files": [{"name": "report.pdf", "total": 7, "ranges": "1-3,7"}] if files is None else files, **kw}
        r = J(self.client, "/print/find/order", body)
        return r, (r.json() if r.status_code == 200 else None)

    def desk(self, provider):
        url = f"/print/desk/{provider.desk_token}/"
        key = J(self.client, url + "pin", {"pin": provider.desk_pin}).json()["key"]
        return url, {"HTTP_X_DESK_KEY": key}

    def send(self, ref, token, i=0, data=None, name="report.pdf"):
        return self.client.post(f"/print/find/o/{ref}/file/{i}/", {"file": SimpleUploadedFile(name, data or pdf())},
                                HTTP_X_ORDER_TOKEN=token)


class HostingTests(Base):
    def test_hosting_gives_a_fixed_address_no_internet_a_queue_and_a_place(self):
        s = self.awa
        lease = StaticLease.objects.get(mac="00:1b:a9:11:22:33")
        self.assertEqual((lease.ip, lease.network), ("10.20.0.50", self.net))
        self.assertEqual(MacRule.objects.get(mac="00:1b:a9:11:22:33").action, "local")
        self.assertTrue(s.printer.installed)
        self.assertFalse(s.printer.shared)                     # not announced to office computers
        self.assertTrue(s.printer.name.startswith("shop-awas-print-shop"))
        self.assertIn(s.printer.name, dry_agent()._dry_cups.printers)
        self.assertEqual((s.lat, s.lng, s.located_by), (13.4561, -16.5775, "boss"))
        self.assertTrue(s.ready)
        self.assertEqual(len(s.provider.desk_pin), 4)

    def test_the_firewall_keeps_a_hosted_printer_off_the_internet(self):
        from apps.core.services.config_builder import build_cfg
        from apps.network.models import WanLink
        WanLink.objects.create(name="fibre", iface="eth0", proto="dhcp")
        cfg = build_cfg()
        self.assertEqual(sorted(cfg["hotspot"]["local_macs"]), ["00:1b:a9:11:22:33", "3c:2a:f4:44:55:66"])
        self.assertIn("tile.openstreetmap.org", cfg["hotspot"]["walled_domains"])
        rules = nft.render(cfg)
        self.assertIn("set no_inet_mac { type ether_addr; elements = { 00:1b:a9:11:22:33, 3c:2a:f4:44:55:66 }; }", rules)
        self.assertIn('ether saddr @no_inet_mac oifname "eth0" counter drop', rules)
        self.assertIn("ether saddr @no_inet_mac return", rules)                  # no login page for it either
        ms = market.ms()
        ms.street_map = False
        ms.save()
        self.assertNotIn("tile.openstreetmap.org", build_cfg()["hotspot"]["walled_domains"])

    def test_the_same_printer_is_not_hosted_twice_and_a_dead_address_is_refused(self):
        with self.assertRaisesMessage(market.MarketError, "already hosted"):
            self.host("Again", "10.20.0.60", "00:1b:a9:11:22:33", 13.45, -16.57)
        with mock.patch("apps.printing.services.market.agent", return_value={"ok": False, "error": "nothing"}):
            with self.assertRaisesMessage(market.MarketError, "No printer answered at 10.20.0.77"):
                self.host("Ghost", "10.20.0.77", "aa:bb:cc:00:11:22", 13.45, -16.57)
        self.assertFalse(StaticLease.objects.filter(ip="10.20.0.77").exists())

    def test_unhosting_frees_everything_and_cancels_open_orders(self):
        _, o = self.order()
        market.unhost(self.awa)
        self.assertFalse(StaticLease.objects.filter(mac="00:1b:a9:11:22:33").exists())
        self.assertFalse(MacRule.objects.filter(mac="00:1b:a9:11:22:33").exists())
        self.assertFalse(Printer.objects.filter(name__startswith="shop-awas").exists())
        self.assertEqual(PrintOrder.objects.get(ref=o["order"]["ref"]).state, "cancelled")

    def test_devices_that_look_like_printers_come_first(self):
        neigh = [{"ip": "10.20.0.90", "mac": "f4:39:09:aa:bb:cc", "iface": "eth2", "state": "REACHABLE"},
                 {"ip": "10.20.0.91", "mac": "00:1b:a9:99:88:77", "iface": "eth2", "state": "STALE"},
                 {"ip": "10.20.0.50", "mac": "00:1b:a9:11:22:33", "iface": "eth2", "state": "REACHABLE"}]
        with mock.patch("agent.client.call", lambda cmd, **kw: neigh if cmd == "neighbors" else None), \
                mock.patch("apps.devices.services.oui.vendor", lambda m: "Brother Industries" if m.startswith("00:1b:a9") else "Phone Co"):
            got = market.candidates()
        self.assertEqual(got[0]["mac"], "00:1b:a9:99:88:77")
        self.assertTrue(got[0]["likely"])
        self.assertTrue(got[-1]["hosted"])


class PriceAndPlaceTests(Base):
    def test_discount_from_a_number_of_pages_and_the_hosting_fee(self):
        q = market.quote(self.awa, 9, False)
        self.assertEqual((q["total"], q["discount"]), (Decimal("45.00"), Decimal("0")))
        q = market.quote(self.awa, 10, False)
        self.assertEqual((q["subtotal"], q["discount"], q["total"], q["fee"]),
                         (Decimal("50.00"), Decimal("10.00"), Decimal("40.00"), Decimal("4.00")))
        self.assertEqual(market.quote(self.awa, 2, True)["total"], Decimal("30.00"))
        self.awa.provider.fee_pct = Decimal("0")
        self.awa.provider.save()
        self.assertEqual(market.quote(self.awa, 10, False)["fee"], Decimal("0.00"))

    def test_closest_and_cheapest_with_distance_and_colour_only(self):
        got = market.shops(colour=False, pages=4, where=HERE)
        self.assertEqual([s["name"] for s in got], ["Awa's Print Shop", "Lamin Copy Centre"])
        self.assertEqual((got[0]["tags"], got[1]["tags"]), (["closest"], ["cheapest"]))
        self.assertTrue(150 < got[0]["distance"] < 230 and 280 < got[1]["distance"] < 380)
        self.assertEqual((got[0]["total"], got[1]["total"], got[0]["walk_min"]), (20.0, 16.0, 2))
        self.assertEqual([s["name"] for s in market.shops(colour=True, pages=4, where=HERE)], ["Awa's Print Shop"])
        self.awa.open = False
        self.awa.save()
        got = market.shops(colour=False, pages=4, where=HERE)
        self.assertEqual(got[0]["name"], "Lamin Copy Centre")                # a closed shop goes last, untagged
        self.assertEqual(got[1]["tags"], [])

    def test_without_gps_distances_come_from_where_the_hotspot_is(self):
        r = self.client.get("/print/find/shops?pages=4&colour=0", REMOTE_ADDR="10.20.1.7").json()
        self.assertEqual((r["how"], r["where"]), ("site", [13.4549, -16.5790]))
        self.assertIsNotNone(r["shops"][0]["distance"])
        ms = market.ms()
        ms.places = {str(self.net.pk): [13.4610, -16.5730]}                  # this network's own place wins
        ms.save()
        self.assertEqual(self.client.get("/print/find/shops?pages=4", REMOTE_ADDR="10.20.1.7").json()["where"],
                         [13.4610, -16.5730])
        r = self.client.get(f"/print/find/shops?pages=4&lat={HERE[0]}&lng={HERE[1]}").json()
        self.assertEqual(r["how"], "gps")
        self.assertAlmostEqual(market.metres((0, 0), (0, 1)), 111195, delta=30)
        self.assertAlmostEqual(market.bearing(HERE, (HERE[0] + .01, HERE[1])), 0, delta=.1)

    def test_page_and_portal(self):
        r = self.client.get("/print/find/")
        self.assertContains(r, "your file stays on your phone")
        self.assertContains(r, '"wave": true')
        r = self.client.get("/portal/", REMOTE_ADDR="10.20.1.7")
        self.assertContains(r, 'href="/print/find/?back=/portal/"')
        ms = market.ms()
        ms.enabled = False
        ms.save()
        self.assertNotContains(self.client.get("/portal/", REMOTE_ADDR="10.20.1.7"), "/print/find/")
        self.assertEqual(self.client.get("/print/find/").status_code, 404)
        self.assertEqual(self.order()[0].status_code, 400)

    def test_gps_helper_is_taptaps_when_linked(self):
        self.assertEqual(market.gps_helper(), "")
        from apps.taptap.models import TapTapLink
        Module.objects.update_or_create(key="taptap", defaults={"enabled": True})
        invalidate()
        tt = TapTapLink.get()
        tt.enabled, tt.base_url = True, "https://taptapnetwork.com"
        tt.save()
        self.assertEqual(market.gps_helper(), "https://taptapnetwork.com/p/gps/")


class OrderTests(Base):
    def test_cash_order_from_code_to_paper_and_nothing_is_kept(self):
        r, o = self.order()
        self.assertEqual(r.status_code, 200)
        ref, tok, code = o["order"]["ref"], o["token"], o["order"]["code"]
        self.assertEqual((o["order"]["state"], o["order"]["pages"], o["order"]["price"]), ("ready", 4, 20.0))
        self.assertRegex(code, r"^\d{6}$")
        row = PrintOrder.objects.get(ref=ref)
        self.assertEqual(row.files, [{"name": "report.pdf", "kind": "pdf", "total": 7, "ranges": "1-3,7", "pages": 4,
                                      "sent": False}])
        self.assertTrue(150 < row.distance_m < 230)
        # the file can't be pushed before the shop enters the code — and never without the order's secret
        self.assertEqual(self.send(ref, tok).status_code, 400)
        self.assertEqual(self.send(ref, "wrong").status_code, 404)
        self.assertEqual(self.client.get(f"/print/find/o/{ref}/").status_code, 404)
        url, H = self.desk(self.awa.provider)
        self.assertEqual(J(self.client, url + "live").status_code, 401)                     # the desk needs its PIN
        live = J(self.client, url + "live", **H).json()
        self.assertEqual([(x["ref"], x["pay"], x["price"]) for x in live["orders"]], [(ref, "cash", 20.0)])
        self.assertNotIn("code", live["orders"][0])                                         # the desk never sees codes
        self.assertEqual(J(self.client, url + "code", {"code": "000000"}, **H).status_code, 404)
        other, H2 = self.desk(self.lamin.provider)
        self.assertEqual(J(self.client, other + "code", {"code": code}, **H2).status_code, 404)   # another shop's code
        self.assertEqual(J(self.client, url + "code", {"code": code}, **H).json()["order"]["state"], "ready")
        self.assertEqual(J(self.client, url + "go", {"ref": ref}, **H).json()["order"]["state"], "called")
        self.assertEqual(self.client.get(f"/print/find/o/{ref}/", HTTP_X_ORDER_TOKEN=tok).json()["order"]["state"], "called")
        r = self.send(ref, tok)
        self.assertEqual((r.status_code, r.json()["order"]["state"]), (200, "printing"))
        self.assertEqual(list(market.UPLOAD_DIR.glob("m-*")) if market.UPLOAD_DIR.exists() else [], [])
        job = [j for j in dry_agent()._dry_cups.jobs.values() if j["user"] == AP.MARKET_USER][-1]
        self.assertEqual((job["_pages"], job["_ranges"], job["printer"], job["color_mode"]),
                         (4, "1-3,7", self.awa.printer.name, "monochrome"))
        o2 = self.client.get(f"/print/find/o/{ref}/", HTTP_X_ORDER_TOKEN=tok).json()["order"]
        self.assertEqual((o2["state"], o2["code"]), ("done", ""))
        row.refresh_from_db()
        self.assertEqual((row.money, row.fee, row.provider_gets), ("cash", Decimal("2.00"), Decimal("18.00")))
        self.assertNotIn(job["id"], dry_agent()._dry_cups.jobs)                               # purged
        self.assertEqual(Sale.objects.get(channel="print").amount, Decimal("2.00"))          # the owner's fee
        today = J(self.client, url + "live", **H).json()["today"]
        self.assertEqual((today["prints"], today["pages"], today["cash"], today["fees"]), (1, 4, 20.0, 2.0))
        b = [x for x in market.balances() if x["provider"] == self.awa.provider][0]
        self.assertEqual((b["owed"], b["fees"]), (Decimal("0"), Decimal("2.00")))

    def test_a_swapped_or_bigger_file_cannot_print_more_than_was_ordered(self):
        _, o = self.order(files=[{"name": "report.pdf", "total": 2, "ranges": ""}])
        ref, tok = o["order"]["ref"], o["token"]
        market.call(PrintOrder.objects.get(ref=ref))
        r = self.send(ref, tok, data=pdf(30))
        self.assertEqual(r.status_code, 400)
        self.assertIn("would print 30 page(s) but 2 were ordered", r.json()["error"])
        self.assertEqual(list(market.UPLOAD_DIR.glob("m-*")), [])
        self.assertEqual(self.send(ref, tok, data=pdf(2)).json()["order"]["state"], "printing")
        # with a page selection the printer is told the pages, so a longer file still prints only those
        _, o = self.order()
        market.call(PrintOrder.objects.get(ref=o["order"]["ref"]))
        self.assertEqual(self.send(o["order"]["ref"], o["token"], data=pdf(40)).status_code, 200)

    def test_what_can_be_ordered(self):
        bad = [({"files": [{"name": "letter.docx", "total": 3}]}, "save Word"),
               ({"files": []}, "Choose a file"),
               ({"files": [{"name": "a.pdf", "total": 9, "ranges": "1-3;5"}]}, "pages like 1-3,5"),
               ({"files": [{"name": "a.pdf", "total": 400}]}, "more than 300 pages"),
               ({"files": [{"name": "a.pdf", "total": 3}], "colour": True, "shop": str(self.lamin.pk)}, "black & white only"),
               ({"files": [{"name": "a.pdf", "total": 3}], "shop": "nope"}, "Pick a print shop")]
        for extra, words in bad:
            r, _ = self.order(**extra)
            self.assertEqual(r.status_code, 400, extra)
            self.assertIn(words, r.json()["error"])
        _, o = self.order(files=[{"name": "photo.jpg", "total": 5}, {"name": "cv.pdf", "total": 3}], copies=2, colour=True)
        self.assertEqual((o["order"]["pages"], o["order"]["price"]), (8, 120.0))             # a photo is one page
        self.awa.open = False
        self.awa.save()
        self.assertIn("closed right now", self.order()[0].json()["error"])

    def test_wave_is_held_until_collection_then_owed_to_the_provider(self):
        r, o = self.order(pay="wave")
        ref, tok = o["order"]["ref"], o["token"]
        self.assertEqual((o["order"]["state"], o["order"]["money"]), ("unpaid", "pending"))
        row = PrintOrder.objects.get(ref=ref)
        url, H = self.desk(self.awa.provider)
        self.assertIn("has not arrived", J(self.client, url + "go", {"ref": ref}, **H).json()["error"])
        Payment.objects.filter(pk=row.payment_id).update(created=timezone.now() - datetime.timedelta(seconds=9))
        o1 = self.client.get(f"/print/find/o/{ref}/", HTTP_X_ORDER_TOKEN=tok).json()["order"]
        self.assertEqual((o1["state"], o1["money"]), ("ready", "held"))
        self.assertFalse(PrintPayout.objects.exists())                       # nothing for the provider yet
        self.assertEqual([x["held"] for x in market.balances() if x["provider"] == self.awa.provider], [Decimal("20.00")])
        J(self.client, url + "go", {"ref": ref}, **H)
        self.send(ref, tok)
        row = market.refresh(PrintOrder.objects.get(ref=ref))
        self.assertEqual((row.state, row.money), ("done", "owed"))
        p = PrintPayout.objects.get(order=row)
        self.assertEqual((p.amount, p.status, p.mobile), (Decimal("18.00"), "owed", "7012345"))
        boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(boss)
        r = self.client.get("/printing/market/")
        self.assertContains(r, "You owe them")
        self.client.post("/printing/market/", {"action": "paid", "provider": str(self.awa.provider.pk)})
        p.refresh_from_db()
        row.refresh_from_db()
        self.assertEqual((p.status, p.paid_by, row.money), ("paid", "boss", "paid_out"))

    def test_with_a_payout_key_wave_pays_the_provider_at_collection_once(self):
        ms = market.ms()
        ms.payout_key = "wave_sn_prod_payout"
        ms.save()
        calls = []

        class R:
            status_code = 200
            text = ""

            def json(self):
                return {"id": "pt-1", "status": "succeeded"}

        def req(method, url, headers=None, data=None, timeout=0):
            calls.append((method, url, headers.get("idempotency-key"), json.loads(data) if data else None))
            return R()
        _, o = self.order(pay="wave")
        row = PrintOrder.objects.get(ref=o["order"]["ref"])
        market.payment_paid(row.payment)
        market.call(row)
        with mock.patch("requests.request", req):
            self.send(row.ref, o["token"])
            market.refresh(PrintOrder.objects.get(pk=row.pk))
            market.tick()                                        # a later tick does not pay again
        self.assertEqual(len(calls), 1)
        m, url, idem, body = calls[0]
        self.assertEqual((m, url), ("POST", "https://api.wave.com/v1/payout"))
        self.assertEqual((body["receive_amount"], body["mobile"], body["client_reference"]), ("18", "+2207012345", f"PRN-{row.ref}"))
        self.assertTrue(idem.startswith(f"PRN-{row.ref}-1-"))
        p = PrintPayout.objects.get()
        self.assertEqual((p.status, p.paid_by, PrintOrder.objects.get(pk=row.pk).money), ("paid", "wave", "paid_out"))

    def test_cancelled_or_never_collected_gives_the_wave_money_back(self):
        _, o = self.order(pay="wave")
        row = PrintOrder.objects.get(ref=o["order"]["ref"])
        market.payment_paid(row.payment)
        r = self.client.post(f"/print/find/o/{row.ref}/cancel", HTTP_X_ORDER_TOKEN=o["token"])
        self.assertEqual((r.json()["order"]["state"], r.json()["order"]["money"]), ("cancelled", "refunded"))
        _, o = self.order(pay="wave")
        row = PrintOrder.objects.get(ref=o["order"]["ref"])
        market.payment_paid(row.payment)
        PrintOrder.objects.filter(pk=row.pk).update(expires_at=timezone.now() - datetime.timedelta(minutes=1))
        market.tick()
        row.refresh_from_db()
        self.assertEqual((row.state, row.money, row.note), ("expired", "refunded", "Never collected"))
        self.assertFalse(PrintPayout.objects.exists())
        # real Wave: the refund call; when Wave refuses, the owner is told to give it back by hand
        gw = PaymentGateway.objects.create(kind="wave", name="Wave", api_key="k", enabled=True)
        _, o = self.order(pay="cash")
        row = PrintOrder.objects.get(ref=o["order"]["ref"])
        row.payment = Payment.objects.create(gateway=gw, amount=20, reference="EHSX1", provider_ref="cos-123", status="paid",
                                             raw={"print_order": row.ref})
        row.pay, row.money = "wave", "held"
        row.save()
        seen = []

        def req(method, url, **kw):
            seen.append((method, url))
            return mock.Mock(status_code=409, text="already refunded?")
        with mock.patch("requests.request", req):
            market.cancel(row, by="shop")
        self.assertEqual(seen, [("POST", "https://api.wave.com/v1/checkout/sessions/cos-123/refund")])
        row.refresh_from_db()
        self.assertEqual(row.money, "refund_due")
        from apps.monitoring.models import Alert
        self.assertIn("back to a print customer", Alert.objects.latest("created").title)

    def test_a_printer_failure_does_not_cost_the_customer_and_can_be_tried_again(self):
        _, o = self.order()
        row = PrintOrder.objects.get(ref=o["order"]["ref"])
        market.call(row)
        self.send(row.ref, o["token"])
        with mock.patch("apps.printing.services.market.agent",
                        return_value={str(j): {"state": "aborted", "message": "out of paper", "printed": 0}
                                      for j in PrintOrder.objects.get(pk=row.pk).cups_jobs}):
            row = market.refresh(PrintOrder.objects.get(pk=row.pk))
        self.assertEqual((row.state, row.note, row.money), ("failed", "out of paper", "none"))
        url, H = self.desk(self.awa.provider)
        self.assertEqual(J(self.client, url + "retry", {"ref": row.ref}, **H).json()["order"]["state"], "ready")
        row.refresh_from_db()
        self.assertFalse(row.files[0]["sent"])

    def test_a_phone_that_never_sends_puts_the_order_back(self):
        _, o = self.order()
        row = market.call(PrintOrder.objects.get(ref=o["order"]["ref"]))
        self.assertEqual(row.money, "cash")
        PrintOrder.objects.filter(pk=row.pk).update(called_at=timezone.now() - datetime.timedelta(seconds=market.CALL_WAIT + 5))
        row = market.refresh(PrintOrder.objects.get(pk=row.pk))
        self.assertEqual(row.state, "ready")
        self.assertIn("ask them to open their print page", row.note)

    def test_desk_pin_guessing_is_limited_and_prices_are_the_providers(self):
        p = self.awa.provider
        url = f"/print/desk/{p.desk_token}/"
        for _ in range(8):
            self.assertEqual(J(self.client, url + "pin", {"pin": "x"}).status_code, 403)
        self.assertEqual(J(self.client, url + "pin", {"pin": p.desk_pin}).status_code, 429)
        cache.clear()
        url, H = self.desk(p)
        d = J(self.client, url + "shop", {"shop": str(self.awa.pk), "open": False, "price_bw": "6", "discount_pct": 25}, **H).json()
        self.assertEqual((d["shops"][0]["open"], d["shops"][0]["price_bw"], d["shops"][0]["discount_pct"]), (False, 6.0, 25))
        self.assertEqual(J(self.client, url + "shop", {"shop": str(self.lamin.pk), "open": False}, **H).status_code, 404)
        p.desk_pin = ""
        p.save()                                              # a new PIN locks every open desk
        self.assertEqual(J(self.client, url + "live", **H).status_code, 401)
        self.assertEqual(self.client.get("/print/desk/nope/").status_code, 404)

    def test_the_office_print_queue_leaves_these_jobs_alone(self):
        _, o = self.order()
        row = market.call(PrintOrder.objects.get(ref=o["order"]["ref"]))
        with mock.patch.object(AP.DryCups, "release", lambda self, job_id, options=None, move_to=None: {"released": job_id}):
            self.send(row.ref, o["token"])                     # still in the print server's queue
            pipeline.tick()
        self.assertFalse(PrintJob.objects.exists())


class AgentTests(TestCase):
    def test_ranges(self):
        self.assertEqual(AP.ranges_count("1-3,7", 7), 4)
        self.assertEqual(AP.ranges_count("5-9", 7), 3)
        self.assertEqual(AP.ranges_count("9", 7), 0)
        self.assertTrue(AP.RANGES_RE.match("1-3,7,10-12"))
        self.assertFalse(AP.RANGES_RE.match("1-3;rm -rf"))

    def test_the_real_command_deletes_the_upload_whatever_happens(self):
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        ran = []

        def run(argv, timeout=60):
            ran.append(argv)
            return "request id is shop-x-41 (1 file(s))"
        with mock.patch.object(AP, "UPLOAD_DIR", d), mock.patch.object(AP, "_run", run), \
                mock.patch.object(AP, "cmd_print_release", lambda self, jid: {"released": jid}):
            f = d / "m-1.pdf"
            f.write_bytes(pdf(7))
            res = AP.cmd_print_market_send(None, str(f), "shop-x", title="P1 a.pdf", copies=2, color="color", ranges="1-3,7", max_pages=4)
            self.assertEqual(res, {"job_id": 41, "pages": 4, "kind": "pdf"})
            self.assertFalse(f.exists())
            argv = ran[0]
            self.assertEqual(argv[:5], ["lp", "-d", "shop-x", "-U", "ehs-market"])
            for opt in ("page-ranges=1-3,7", "print-color-mode=color", "sides=one-sided"):
                self.assertIn(opt, argv)
            self.assertEqual(argv[argv.index("-n") + 1], "2")
            f.write_bytes(pdf(9))
            with self.assertRaisesMessage(ValueError, "would print 9 page(s) but 4 were ordered"):
                AP.cmd_print_market_send(None, str(f), "shop-x", max_pages=4)
            self.assertFalse(f.exists())
            f.write_bytes(b"PK\x03\x04 not a document" + os.urandom(200))
            with self.assertRaises(ValueError):
                AP.cmd_print_market_send(None, str(f), "shop-x")
            self.assertFalse(f.exists())
            with self.assertRaisesMessage(ValueError, "not in the upload area"):
                other = Path(d).parent / f"not-an-upload-{os.getpid()}.pdf"
                other.write_bytes(pdf(1))
                self.addCleanup(other.unlink, True)
                AP.cmd_print_market_send(None, str(other), "shop-x")
            self.assertTrue(other.exists(), "a refused file is left alone (it was deleted, whatever it was)")
        self.assertEqual(len(ran), 1)


class OwnerAndPhoneTests(Base):
    def setUp(self):
        super().setUp()
        Module.objects.update_or_create(key="link", defaults={"enabled": True})
        invalidate()
        self.boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.boss)

    def test_owner_pages(self):
        r = self.client.get("/printing/market/")
        self.assertContains(r, "Awa&#x27;s Print Shop")
        self.assertContains(r, "data:image/png;base64,")                     # the desk QR
        self.assertContains(r, 'href="/printing/market/"')                   # in the menu
        self.assertContains(self.client.get("/printing/market/host/"), "Connect the printer and pick it")
        self.assertContains(self.client.get(f"/printing/market/shop/{self.awa.pk}/"), "none — your network only")
        self.assertEqual(self.client.get("/printing/market-settings/").status_code, 200)
        r = J(self.client, "/printing/market/host/", {"action": "probe", "ip": "10.20.0.70"})
        self.assertTrue(r.json()["ok"])
        r = J(self.client, "/printing/market/host/", {"provider": str(self.awa.provider.pk), "name": "Awa — colour",
                                                     "ip": "10.20.0.70", "mac": "00:1b:a9:00:00:70", "price_bw": "5"})
        self.assertTrue(r.json()["ok"], r.content)
        self.assertEqual(self.awa.provider.shops.count(), 2)
        self.client.post(f"/printing/market/shop/{self.awa.pk}/", {
            "action": "save", "name": "Awa's", "price_bw": "7", "price_colour": "20", "discount_from": "5",
            "discount_pct": "10", "lat": "13.46", "lng": "-16.58", "open": "on", "active": "on", "colour": "on"})
        self.awa.refresh_from_db()
        self.assertEqual((self.awa.price_bw, self.awa.lat, self.awa.located_by), (Decimal("7.00"), 13.46, "boss"))
        self.client.post("/printing/market/", {"action": "site", "lat": "13.5", "lng": "-16.6"})
        self.assertEqual(market.ms().site_lat, 13.5)
        self.client.post(f"/printing/market/shop/{self.awa.pk}/", {"action": "remove"})
        self.assertFalse(PrintShop.objects.filter(pk=self.awa.pk).exists())

    def test_operators_cannot_host_or_settle(self):
        from apps.core.models import UserProfile
        op = get_user_model().objects.create_user("op", "o@b.c", "pw")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "admin" if False else "operator"})
        self.client.force_login(op)
        self.assertIn(J(self.client, "/printing/market/host/", {"ip": "10.20.0.71"}).status_code, (302, 403))

    def test_the_phone_app_hosts_a_printer_with_its_gps(self):
        from apps.link.models import LinkDevice
        from apps.link.services import tunnel
        self.client.post("/link/", {"action": "pair", "name": "Galaxy", "role": "admin"})
        d = LinkDevice.objects.latest("created")
        h = {"HTTP_AUTHORIZATION": f"Link {tunnel.secret(d)['token']}", "REMOTE_ADDR": d.ip}
        self.client.logout()
        api = "/api/v1/m/print-market"
        got = self.client.get(api, **h).json()
        self.assertEqual((got["on"], len(got["shops"]), got["providers"][0]["pin"]), (True, 2, self.awa.provider.desk_pin))
        self.assertEqual(self.client.get(api + "/scan", **h).status_code, 200)
        r = J(self.client, api + "/host", {"provider_name": "Musa Prints", "phone": "3001122", "ip": "10.20.0.80",
                                           "mac": "00:26:73:aa:bb:cc", "link": "wifi", "lat": 13.4701, "lng": -16.5602,
                                           "accuracy": 6.5, "price_bw": "3", "discount_from": 20, "discount_pct": 10}, **h)
        self.assertEqual(r.status_code, 200, r.content)
        s = PrintShop.objects.get(name="Musa Prints")
        self.assertEqual((s.lat, s.accuracy, s.link, s.located_by, s.price_bw), (13.4701, 6.5, "wifi", "app:boss", Decimal("3.00")))
        self.assertTrue(r.json()["needs_apply"])
        r = J(self.client, f"{api}/shops/{self.lamin.pk}/place", {"lat": 13.44, "lng": -16.59, "accuracy": 9}, **h)
        self.lamin.refresh_from_db()
        self.assertEqual((self.lamin.lat, self.lamin.located_by), (13.44, "app:boss"))
        J(self.client, api + "/place", {"lat": 13.41, "lng": -16.51}, **h)
        self.assertEqual(market.ms().site_lat, 13.41)
        self.assertEqual(J(self.client, api + "/switch", {"on": False}, **h).json()["on"], False)
        self.assertEqual(J(self.client, api + "/host", {"provider_name": "", "ip": "10.20.0.81"}, **h).status_code, 400)
