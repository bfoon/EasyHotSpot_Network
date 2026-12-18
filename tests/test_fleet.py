from django.test import TestCase
"""TapTap fleet: the box checks in (signed) so TapTap's map shows it working and up to date, and help requests travel
to TapTap support and back — against a fake TapTap that checks signatures like the real one (core/ehs_fleet.py)."""
import hashlib
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.social.crypto import verify as ed_verify
from apps.taptap import fleet
from apps.taptap.models import FleetCheckin, SupportMessage, SupportRequest

AID = "EHS-ABCD-EFGH-2345-JKLM"


class FakeResponse:
    def __init__(self, status, data):
        self.status_code, self._data = status, data
        self.content = json.dumps(data).encode()

    def json(self):
        return self._data


class FakeTapTap:
    """Enough of TapTap's /api/fleet/v1/checkin: pins the key, checks the signature, keeps requests, answers."""

    def __init__(self):
        self.pub, self.calls, self.requests, self.answers, self.delivered = None, [], {}, {}, set()
        self.clock_skew = 0
        self.solved = set()

    def post(self, url, data=None, headers=None, timeout=None, verify=None):
        assert url.endswith("/api/fleet/v1/checkin"), url
        body = json.loads(data)
        self.calls.append({"body": body, "headers": headers})
        if self.clock_skew:
            skew, self.clock_skew = self.clock_skew, 0
            return FakeResponse(400, {"error": "clock", "code": "clock", "now": body["ts"] + skew})
        self.pub = self.pub or body["pub"]
        if body["pub"] != self.pub or not ed_verify(body["pub"], hashlib.sha256(data).digest(), headers["X-EHS-Signature"]):
            return FakeResponse(403, {"error": "bad signature", "code": "bad_sig"})
        self.delivered |= set(body.get("got") or [])
        for h in body.get("help") or []:
            self.requests.setdefault(h["id"], {"ref": f"H-{len(self.requests) + 1:04d}", **h})["status"] = h["status"]
        for m in body.get("msgs") or []:
            self.requests[m["req"]].setdefault("replies", []).append(m["body"])
        out = []
        for rid, r in self.requests.items():
            msgs = [m for m in self.answers.get(rid, []) if m["id"] not in self.delivered]
            out.append({"id": rid, "ref": r["ref"], "status": "solved" if rid in self.solved else r["status"],
                        "messages": msgs})
        return FakeResponse(200, {"ok": True, "next": 60 if self.requests else 600,
                                  "box": {"name": "Kunda tower", "place": "Serrekunda, Gambia", "status": "Up to date"},
                                  "acked": {"help": [h["id"] for h in body.get("help") or []],
                                            "msgs": [m["id"] for m in body.get("msgs") or []]},
                                  "help": out, "check_updates": False})


@override_settings(DRY_RUN=True)
class FleetTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tt = FakeTapTap()
        self.p = [mock.patch.object(fleet, "appliance_id", return_value=AID),
                  mock.patch.object(fleet.requests, "post", side_effect=self.tt.post),
                  mock.patch("apps.updates.services.installed", return_value={"sha": "a" * 40})]
        for p in self.p:
            p.start()
        self.notify = mock.patch("apps.monitoring.services.notify").start()

    def tearDown(self):
        mock.patch.stopall()

    def test_signed_checkin_says_the_box_works_and_nothing_about_customers(self):
        from apps.hotspot.models import Plan, Voucher
        plan = Plan.objects.create(name="Day", price=10)
        Voucher.objects.create(code="SECRET42", plan=plan)
        ans = fleet.checkin(force=True)
        self.assertEqual(ans["box"]["place"], "Serrekunda, Gambia")
        body = self.tt.calls[-1]["body"]
        self.assertEqual((body["aid"], body["v"]), (AID, 1))
        self.assertIn("sessions", body["box"])
        self.assertEqual(body["upd"]["commit"], "a" * 40)
        self.assertNotIn("SECRET42", json.dumps(body))                 # never a voucher code, name or device
        fc = FleetCheckin.get()
        self.assertTrue(fc.last_ok)
        self.assertEqual(fc.seen_as["status"], "Up to date")
        self.assertGreater(fc.next_at, timezone.now())
        self.assertIsNone(fleet.checkin())                             # not due again yet
        # the same key every time (TapTap pins it)
        fleet.checkin(force=True)
        self.assertEqual(self.tt.calls[0]["body"]["pub"], self.tt.calls[-1]["body"]["pub"])
        self.assertTrue(FleetCheckin.get().key)                       # kept, encrypted
        self.assertNotIn(FleetCheckin.get().key, FleetCheckin.get().key_enc)

    def test_switched_off_still_says_alive_without_details(self):
        """The owner switched the details off: TapTap still lists the box as working (private), never its details."""
        fc = FleetCheckin.get()
        fc.enabled = False
        fc.save()
        self.assertTrue(fleet.due())                                   # alive, every 10 minutes
        fleet.checkin()
        body = self.tt.calls[-1]["body"]
        self.assertTrue(body["private"])
        self.assertNotIn("box", body)
        self.assertNotIn("upd", body)

    def test_switched_off_sends_nothing_but_help(self):
        fc = FleetCheckin.get()
        fc.enabled = False
        fc.save()
        fleet.ask("The login page does not open", category="internet")
        self.assertTrue(fleet.due())
        fleet.checkin()
        body = self.tt.calls[-1]["body"]
        self.assertTrue(body["private"])
        self.assertNotIn("box", body)
        self.assertNotIn("upd", body)
        self.assertEqual(len(body["help"]), 1)

    def test_help_request_goes_to_support_and_the_answer_comes_back(self):
        user = get_user_model().objects.create_user("awa", "awa@example.com", "Str0ng-pass!", first_name="Awa")
        req = fleet.ask("Customers can't log in since 9", user=user, category="internet", urgent=True, phone="+220 7000000")
        self.assertEqual((req.status, req.contact_name, req.contact_email), ("queued", "Awa", "awa@example.com"))
        self.assertIn("box", req.health)
        fleet.checkin()
        req.refresh_from_db()
        self.assertEqual((req.status, req.ref, req.synced), ("sent", "H-0001", True))
        self.assertTrue(req.messages.get().sent)                       # its text travelled with the request
        sent = self.tt.requests[str(req.pk)]
        self.assertTrue(sent["urgent"])
        self.assertEqual(sent["contact"]["phone"], "+220 7000000")
        # support answers; the box gets it at the next check-in, once
        self.tt.answers[str(req.pk)] = [{"id": 7, "body": "Restart the LTE router please", "by": "Fatou · TapTap"}]
        fleet.checkin(force=True)
        req.refresh_from_db()
        self.assertEqual((req.status, req.unread), ("answered", True))
        self.assertEqual(req.messages.filter(from_support=True).get().author, "Fatou · TapTap")
        self.assertIn("TapTap support answered H-0001", self.notify.call_args.args[2])
        fleet.checkin(force=True)
        self.assertEqual(self.tt.calls[-1]["body"]["got"], [7])          # acknowledged, so TapTap stops sending it
        self.assertEqual(SupportMessage.objects.filter(from_support=True).count(), 1)
        # the box answers back, then marks it solved
        fleet.reply(req, "Done, it works now", user=user)
        self.assertIsNone(fleet.checkin())                             # not twice within 30 s by itself…
        fleet.checkin(force=True)                                      # …the page sends at once
        self.assertEqual(self.tt.requests[str(req.pk)]["replies"], ["Done, it works now"])
        fleet.solve(SupportRequest.objects.get(pk=req.pk))
        fleet.checkin(force=True)
        self.assertEqual(self.tt.requests[str(req.pk)]["status"], "solved")
        self.assertEqual(SupportRequest.objects.get(pk=req.pk).status, "solved")

    def test_support_closes_it(self):
        req = fleet.ask("Vouchers print blank")
        fleet.checkin()
        self.tt.solved.add(str(req.pk))
        fleet.checkin(force=True)
        self.assertEqual(SupportRequest.objects.get(pk=req.pk).status, "solved")

    def test_nothing_is_lost_when_taptap_cannot_be_reached(self):
        import requests
        req = fleet.ask("WAN 2 keeps dropping")
        with mock.patch.object(fleet.requests, "post", side_effect=requests.ConnectionError("down")):
            self.assertIsNone(fleet.checkin())
        fc = FleetCheckin.get()
        self.assertFalse(fc.last_ok)
        self.assertIn("Cannot reach TapTap", fc.last_error)
        self.assertEqual(SupportRequest.objects.get(pk=req.pk).status, "queued")
        fleet.checkin(force=True)
        self.assertEqual(SupportRequest.objects.get(pk=req.pk).status, "sent")

    def test_a_reinstalled_box_is_told_what_to_do_and_asks_again_soon(self):
        class R:
            status_code, content = 409, b"x"

            @staticmethod
            def json():
                return {"error": "TapTap knows this box with another key.", "code": "key_mismatch"}
        with mock.patch.object(fleet.requests, "post", return_value=R()):
            fleet.checkin(force=True)
        fc = FleetCheckin.get()
        self.assertIn("ehs taptap login", fc.last_error)
        self.assertLess((fc.next_at - fc.last_at).total_seconds(), 1200)

    def test_wrong_clock_is_corrected_once(self):
        self.tt.clock_skew = 3600
        self.assertIsNotNone(fleet.checkin(force=True))
        self.assertAlmostEqual(FleetCheckin.get().clock_offset, 3600, delta=2)        # a second may tick by
        self.assertAlmostEqual(self.tt.calls[-1]["body"]["ts"] - self.tt.calls[0]["body"]["ts"], 3600, delta=2)

    def test_update_report(self):
        from apps.updates.models import Release, UpdateSettings
        s = UpdateSettings.get()
        self.assertEqual(fleet.update_report()["state"], "unknown")
        s.last_check = timezone.now()
        s.save()
        self.assertEqual(fleet.update_report()["state"], "current")
        rel = Release.objects.create(sha="b" * 40, repo="x/y", title="Faster portal", status="staged")
        rep = fleet.update_report()
        self.assertEqual((rep["state"], rep["newest"], rep["newest_title"]), ("ready", "b" * 40, "Faster portal"))
        rel.status, rel.error = "rolled_back", "portal does not answer"
        rel.save()
        self.assertEqual(fleet.update_report()["state"], "failed")
        s.mode = "off"
        s.save()
        Release.objects.all().delete()
        self.assertEqual(fleet.update_report()["state"], "off")


@override_settings(DRY_RUN=True)
class SupportPageTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_superuser("owner", "owner@example.com", "Str0ng-pass!")
        self.client.force_login(self.admin)
        mock.patch.object(fleet, "appliance_id", return_value=AID).start()
        self.tt = FakeTapTap()
        mock.patch.object(fleet.requests, "post", side_effect=self.tt.post).start()

    def tearDown(self):
        mock.patch.stopall()

    def test_ask_from_the_page_and_read_the_answer(self):
        r = self.client.get("/help/support/")
        self.assertContains(r, "Ask TapTap support")
        self.assertContains(r, "No customer data")
        r = self.client.post("/help/support/", {"action": "ask", "message": "Portal shows an error 500", "category": "vouchers",
                                                "phone": "7000000", "health": "on", "page": "/hotspot/"}, follow=True)
        self.assertContains(r, "Sent to TapTap support — reference H-0001")
        req = SupportRequest.objects.get()
        self.assertEqual((req.page, req.category, req.by), ("/hotspot/", "vouchers", self.admin))
        self.tt.answers[str(req.pk)] = [{"id": 3, "body": "Fixed on our side", "by": "TapTap support"}]
        fleet.checkin(force=True)
        page = self.client.get("/system/updates/")                        # any page: the Help button shows the answer
        self.assertContains(page, "ehs-sup-count")
        r = self.client.get(f"/help/support/?r={req.pk}")
        self.assertContains(r, "Fixed on our side")
        self.assertFalse(SupportRequest.objects.get(pk=req.pk).unread)
        self.client.post("/help/support/", {"action": "solve", "request": str(req.pk)})
        self.assertEqual(SupportRequest.objects.get(pk=req.pk).status, "solved")

    def test_signed_in_only(self):
        self.client.logout()
        self.assertEqual(self.client.get("/help/support/").status_code, 302)
        self.client.post("/help/support/", {"action": "ask", "message": "Anonymous spam here"})
        self.assertFalse(SupportRequest.objects.exists())

    def test_others_see_only_their_own(self):
        other = get_user_model().objects.create_user("op", "", "Str0ng-pass!")
        fleet.ask("Mine, from the owner", user=self.admin)
        self.client.force_login(other)
        self.assertNotContains(self.client.get("/help/support/"), "Mine, from the owner")

    def test_taptap_page_card_and_switch(self):
        r = self.client.get("/taptap/")
        self.assertContains(r, "What exactly is sent")
        self.client.post("/taptap/", {"action": "fleet_toggle"})
        self.assertFalse(FleetCheckin.get().enabled)
        self.assertTrue(self.tt.calls[-1]["body"]["private"])            # TapTap is told at once
        self.client.post("/taptap/", {"action": "fleet_toggle"})
        self.assertTrue(FleetCheckin.get().enabled)
        self.assertIn("box", self.tt.calls[-1]["body"])


class FleetReachTests(TestCase):
    """An online box reaches TapTap whatever its own DNS does, and a refused check-in is tried again within 10 min."""

    def test_refused_is_tried_again_within_ten_minutes(self):
        from django.utils import timezone as tz
        fc = FleetCheckin.get()
        fleet._failed(fc, tz.now(), "TapTap knows this box with another key", wait=3600)
        fc.refresh_from_db()
        self.assertLessEqual((fc.next_at - fc.last_at).total_seconds(), 600)

    def test_dns_down_asks_over_https(self):
        import requests
        from unittest import mock

        class R:
            def json(self):
                return {"Answer": [{"type": 5, "data": "x."}, {"type": 1, "data": "203.0.113.7"}]}
        with mock.patch.object(requests, "get", return_value=R()) as g:
            self.assertEqual(fleet.resolve_without_dns("taptapnetwork.com"), "203.0.113.7")
            g.assert_called_once()
        self.assertEqual(fleet.resolve_without_dns("taptapnetwork.com"), "203.0.113.7")     # kept an hour
        self.assertTrue(fleet._name_failed(requests.ConnectionError("NameResolutionError: Failed to resolve")))
        import socket
        with fleet.pinned("taptapnetwork.com", "127.0.0.1"):
            self.assertEqual(socket.getaddrinfo("taptapnetwork.com", 80)[0][4][0], "127.0.0.1")
        self.assertIsNot(socket.getaddrinfo, None)
