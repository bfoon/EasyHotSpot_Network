"""Family plans (apps/hotspot/services/family.py): registered devices, home and away data, the family half that
keeps working at home, on the box's own portal and through MikroTik RADIUS — and the sharing watch."""
import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Member, Plan, Session
from apps.hotspot.services import accounting, family
from apps.hotspot.services.auth import LoginError, login_member
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import radius
from apps.mikrotik.services import radius_codec as rc
from apps.network.models import Network
from tests.test_mikrotik import SECRET, access_request, acct

MB = family.MB
PHONES = ["aa:00:00:00:00:01", "aa:00:00:00:00:02", "aa:00:00:00:00:03", "aa:00:00:00:00:04"]
STRANGER = "bb:00:00:00:00:99"


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.net = Network.objects.create(name="Box Wi-Fi", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                          dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        self.plan = Plan.objects.create(name="Family", price=500, plan_type="validity", minutes=43200, validity_days=30,
                                        max_devices=4, family=True, away_mb=100, home_share=50, seat_swap_days=7)
        self.m = Member(username="awa", plan=self.plan)
        self.m.set_password("pass1234")
        self.m.save()
        self.home = MikroTik.objects.create(name="Kololi", host="127.0.0.1", radius_secret=SECRET, password="pw")
        self.away = MikroTik.objects.create(name="Serrekunda market", host="127.0.0.2", radius_secret=SECRET, password="pw")
        ag = mock.patch("apps.hotspot.services.auth.agent.call", return_value={})
        ag.start()
        self.addCleanup(ag.stop)

    def radius_login(self, mac, router="home", ip="10.5.50.20"):
        src = "127.0.0.1" if router == "home" else "127.0.0.2"
        out = rc.decode(radius.handle(access_request("awa", password="pass1234", mac=mac.upper(), ip=ip)[0], src))
        return out.code == rc.ACCESS_ACCEPT, out.str(rc.REPLY_MESSAGE) or ""

    def usage(self, sid, mac, down, router="home", status=rc.INTERIM):
        src = "127.0.0.1" if router == "home" else "127.0.0.2"
        def cut(sess, reason):                                  # what the router does when the box says so
            Session.objects.filter(pk=sess.pk).update(status="ended", end_reason=reason)
        with mock.patch.object(radius, "disconnect", side_effect=cut) as dc, mock.patch("threading.Thread") as th:
            th.side_effect = lambda target, args, daemon: mock.Mock(start=lambda: target(*args))
            radius.handle(acct(status, sid, "awa", down=down, mac=mac.upper()), src)
        return dc

    def fresh(self):
        self.m.refresh_from_db()
        return self.m


class Seats(Base):
    def test_devices_take_seats_and_a_stranger_is_refused(self):
        for mac in PHONES:
            self.assertTrue(self.radius_login(mac)[0])
        self.assertEqual([s["mac"] for s in self.fresh().seats], [p.upper() for p in PHONES])
        Member.objects.filter(pk=self.m.pk).update(seat_changed_at=timezone.now())        # changed one this week
        ok, msg = self.radius_login(STRANGER)
        self.assertFalse(ok)
        self.assertIn("All 4 devices of this family membership are registered", msg)
        self.assertIn("Buy a voucher", msg)
        self.assertEqual(self.fresh().family_log[0]["kind"], "refused")

    def test_a_new_device_replaces_the_least_used_once_a_week(self):
        for mac in PHONES:
            self.radius_login(mac)
        ok, _ = self.radius_login(STRANGER)                 # a new phone: allowed once, replaces the oldest unused seat
        self.assertTrue(ok)
        m = self.fresh()
        self.assertIn(STRANGER.upper(), [s["mac"] for s in m.seats])
        self.assertEqual(len(m.seats), 4)
        self.assertEqual(m.family_log[0]["kind"], "swap")
        self.assertFalse(self.radius_login("bb:00:00:00:00:98")[0])           # a second one the same week: no
        Member.objects.filter(pk=self.m.pk).update(seat_changed_at=timezone.now() - datetime.timedelta(days=8))
        self.assertTrue(self.radius_login("bb:00:00:00:00:98")[0])

    def test_a_seat_not_seen_for_three_weeks_frees_itself_and_pinned_ones_never(self):
        for mac in PHONES:
            self.radius_login(mac)
        m = self.fresh()
        old = (timezone.now() - datetime.timedelta(days=30)).isoformat()
        for s in m.seats:
            s["last"] = old
        m.seats[0]["pin"] = True
        Member.objects.filter(pk=m.pk).update(seats=m.seats, seat_changed_at=timezone.now())
        self.assertTrue(self.radius_login(STRANGER)[0])
        macs = [s["mac"] for s in self.fresh().seats]
        self.assertIn(PHONES[0].upper(), macs)                               # pinned: kept
        self.assertNotIn(PHONES[1].upper(), macs)                            # stale: replaced


class HomeAndAway(Base):
    def test_away_data_then_home_only_for_the_family_half(self):
        for i, mac in enumerate(PHONES):                     # everyone logs in at home first: home is learned
            self.assertTrue(self.radius_login(mac)[0])
            self.usage(f"h{i}", mac, (40 - i * 10) * MB, status=rc.START)
        self.assertEqual(self.fresh().home, f"mt:{self.home.pk}")
        self.assertTrue(self.radius_login(PHONES[3], "away")[0])             # away: allowed while there is away data
        dc = self.usage("a1", PHONES[3], 60 * MB, "away", status=rc.START)
        dc.assert_not_called()
        self.assertEqual(self.fresh().away_bytes, 60 * MB)
        dc = self.usage("a1", PHONES[3], 101 * MB, "away")                  # crosses the 100 MB away data
        self.assertEqual(dc.call_args[0][1], "away data finished")
        ok, msg = self.radius_login(PHONES[0], "away")
        self.assertFalse(ok)
        self.assertIn("away data (100 MB) is used up", msg)
        self.assertIn("Kololi", msg)
        # at home: the two devices that used the most data at home keep going; the others buy vouchers
        self.assertEqual(family.kept(self.fresh()), [PHONES[0].upper(), PHONES[1].upper()])
        self.assertEqual(self.radius_login(PHONES[0]), (True, ""))
        self.assertTrue(self.radius_login(PHONES[1])[0])
        ok, msg = self.radius_login(PHONES[2])
        self.assertFalse(ok)
        self.assertIn("2 of the family's 4 devices keep going, at home", msg)
        dc = self.usage("h2", PHONES[2], 21 * MB)                            # its open session at home is cut
        self.assertEqual(dc.call_args[0][1], "family: home devices only")
        self.assertFalse(self.usage("h0", PHONES[0], 41 * MB).called)        # a kept one is not

    def test_a_pinned_device_is_kept_even_with_little_home_use(self):
        for mac in PHONES:
            self.radius_login(mac)
        m = self.fresh()
        for s in m.seats:
            s["home"] = 0 if s["mac"] == PHONES[3].upper() else 50 * MB
        m.seats[-1]["pin"] = True
        self.assertEqual(family.kept(m)[0], PHONES[3].upper())

    def test_away_data_refills(self):
        self.radius_login(PHONES[0])
        Member.objects.filter(pk=self.m.pk).update(away_bytes=100 * MB, away_since=timezone.now() - datetime.timedelta(days=31))
        self.assertTrue(self.radius_login(PHONES[0], "away")[0])
        m = self.fresh()
        self.assertEqual(m.away_bytes, 0)
        self.assertEqual(m.family_log[1]["kind"] if m.family_log[0]["kind"] != "refill" else "refill", "refill")

    def test_no_family_plan_no_change(self):
        Plan.objects.filter(pk=self.plan.pk).update(family=False)
        for mac in PHONES + [STRANGER]:
            self.assertTrue(self.radius_login(mac, "away")[0])  # anywhere, any device: as before (only open sessions count)
        self.assertEqual(self.fresh().seats, [])


class BoxPortal(Base):
    def test_box_portal_and_box_accounting(self):
        Plan.objects.filter(pk=self.plan.pk).update(max_devices=2)
        Member.objects.filter(pk=self.m.pk).update(home=f"mt:{self.home.pk}")     # registered at a MikroTik: the box is away
        s = login_member("awa", "pass1234", "10.20.0.50", PHONES[0])
        with mock.patch("apps.hotspot.services.accounting.agent.call",
                        return_value={"10.20.0.50": {"up": 0, "down": 150 * MB}}), \
                mock.patch("apps.hotspot.services.accounting.close_session") as close:
            accounting.tick()
        close.assert_called_once()
        self.assertEqual(close.call_args[0][1], "away data finished")
        self.assertEqual(self.fresh().away_bytes, 150 * MB)
        with self.assertRaises(LoginError) as e:
            login_member("awa", "pass1234", "10.20.0.51", PHONES[1])
        self.assertIn("used up", str(e.exception))
        self.assertTrue(s.pk)


class Watch(Base):
    def test_sharing_score_and_pages(self):
        for mac in PHONES:
            self.radius_login(mac)
        Member.objects.filter(pk=self.m.pk).update(seat_changed_at=timezone.now())
        for i in range(3):
            self.radius_login(f"bb:00:00:00:00:9{i}", "away")
        score, reasons = family.sharing(self.fresh())
        self.assertGreaterEqual(score, 36)
        self.assertIn("3 unregistered devices tried to use it this week", reasons)
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        html = self.client.get("/hotspot/family/").content.decode()
        self.assertIn("awa", html)
        self.assertIn("look shared beyond the family", html)
        html = self.client.get(f"/hotspot/family/{self.m.pk}/").content.decode()
        self.assertIn("Registered devices", html)
        self.client.post(f"/hotspot/family/{self.m.pk}/", {"action": "rename", "mac": PHONES[0], "name": "Awa's phone"})
        self.assertEqual(family.seat(self.fresh(), PHONES[0].upper())["name"], "Awa's phone")
        self.client.post(f"/hotspot/family/{self.m.pk}/", {"action": "free", "mac": PHONES[1]})
        self.assertEqual(len(self.fresh().seats), 3)
        Member.objects.filter(pk=self.m.pk).update(away_bytes=100 * MB)
        self.client.post(f"/hotspot/family/{self.m.pk}/", {"action": "topup", "mb": "50"})
        self.assertEqual(self.fresh().away_bytes, 50 * MB)
        self.assertEqual(Session.objects.filter(member=self.m, status="active").count(), 0)
        # every link on both family pages opens something (the plan and member editors were "…/edit/" → Not Found)
        import re
        for page in ("/hotspot/family/", f"/hotspot/family/{self.m.pk}/"):
            for href in set(re.findall(r'href="(/[^"#?]*)', self.client.get(page).content.decode())):
                if href.startswith("/static/"):
                    continue
                r = self.client.get(href, follow=True)
                self.assertNotEqual(r.status_code, 404, f"{page} links to {href}, which is Not Found")
