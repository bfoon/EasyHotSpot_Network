"""Connect to TapTap with an account (email + password + emailed code), one account per appliance,
and the firewall rule packs.  The TapTap side is mocked at HTTP level (the real TapTap code was
exercised end-to-end against a local TapTap server during development)."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase

from apps.firewall import presets
from apps.firewall.models import AddressList, FirewallRule
from apps.taptap import link as tt
from apps.taptap.models import TapTapLink


class R:
    def __init__(self, status, data=None, text=""):
        self.status_code, self._d, self.text, self.ok = status, data, text, status < 400

    def json(self):
        if self._d is None:
            raise ValueError
        return self._d


class AccountConnectTests(TransactionTestCase):
    def test_id_format(self):
        aid = tt.appliance_id()
        self.assertRegex(aid, r"^EHS(-[A-Z2-7]{4}){4}$")
        self.assertEqual(TapTapLink.get().appliance_id, aid)
        from agent.core import appliance_id_from
        self.assertEqual(appliance_id_from("03000200-0400-0500-0006-000700080009", "Default string", "aa:bb:cc:00:11:22"),
                         appliance_id_from("", "", "AA:BB:CC:00:11:22"))      # placeholder DMI ignored

    def test_login_code_connect_and_disconnect_releases(self):
        posts = []

        def post(url, json=None, **kw):
            posts.append((url, json))
            if url.endswith("/login"):
                return R(200, {"challenge": "ch1", "masked": "a••@example.com", "business": "Kunda Net",
                               "message": "We sent a 6-digit code to a••@example.com."})
            if url.endswith("/verify"):
                return R(200, {"token": "ttl_" + "x" * 30, "router_id": 7, "router_name": "Tower", "business": "Kunda Net",
                               "reused": False})
            return R(404)

        with mock.patch("apps.taptap.link.requests.post", side_effect=post), \
                mock.patch("apps.taptap.link.hello", return_value="Tower"), mock.patch("apps.taptap.link.poll"):
            tt.account_start("Awa@Example.com", "pw", router_name="Tower", base_url="https://tt.example")
            self.assertEqual(TapTapLink.get().pending["step"], "code")
            res = tt.account_verify("123 456", tunnel=False)
        self.assertEqual(posts[0][1]["email"], "awa@example.com")
        self.assertEqual(posts[0][1]["appliance_id"], tt.appliance_id())
        self.assertEqual(posts[1][1]["challenge"], "ch1")
        lk = TapTapLink.get()
        self.assertEqual((lk.enabled, lk.connected_with, lk.account_business, lk.pending), (True, "account", "Kunda Net", {}))
        self.assertEqual(res["business"], "Kunda Net")
        with mock.patch("requests.Session.post", return_value=R(200, {"released": True})) as sp:
            r = tt.disconnect()
        self.assertTrue(r["released"])
        self.assertIn("/api/appliance/v1/disconnect", sp.call_args.args[0])
        self.assertFalse(TapTapLink.get().enabled)

    def test_claimed_then_release_request(self):
        def post(url, json=None, **kw):
            if url.endswith("/login"):
                return R(409, {"error": "connected to another TapTap account", "code": "claimed_other_account",
                               "release_ticket": "TICKET", "owner": "a••@example.com"})
            if url.endswith("/release-request"):
                self.assertEqual(json["release_ticket"], "TICKET")
                return R(200, {"request_id": 5, "status": "pending", "owner": "a••@example.com",
                               "message": "We emailed the owner"})
            return R(404)

        with mock.patch("apps.taptap.link.requests.post", side_effect=post):
            with self.assertRaises(tt.AccountError) as e:
                tt.account_start("lamin@example.com", "pw", base_url="https://tt.example")
            self.assertEqual(e.exception.code, "claimed_other_account")
            self.assertEqual(TapTapLink.get().pending["step"], "claimed")
            tt.account_request_release("bought it")
        self.assertEqual(TapTapLink.get().pending["step"], "release")
        with mock.patch("apps.taptap.link.requests.get", return_value=R(200, {"claimed": False, "release": "approved"})):
            tt.account_release_status()
        self.assertEqual(TapTapLink.get().pending["step"], "release_approved")

    def test_old_taptap_without_api(self):
        with mock.patch("apps.taptap.link.requests.post", return_value=R(404, None, "<html>")):
            with self.assertRaisesRegex(tt.AccountError, "does not support account sign-in"):
                tt.account_start("a@b.c", "pw", base_url="https://old.example")

    def test_page_steps(self):
        u = get_user_model().objects.create_superuser("adm", "", "Str0ng-pass!")
        self.client.force_login(u)
        self.assertContains(self.client.get("/taptap/"), "Connect to TapTap")
        TapTapLink.objects.update(pending={"step": "code", "challenge": "c", "masked": "a••@x.com"})
        self.assertContains(self.client.get("/taptap/"), "enter the code")
        TapTapLink.objects.update(pending={"step": "claimed", "code": "claimed_other_account", "owner": "a••@x.com",
                                           "message": "owned", "ticket": "T"})
        self.assertContains(self.client.get("/taptap/"), "Ask a••@x.com to release it")
        TapTapLink.objects.update(pending={"step": "release", "owner": "a••@x.com", "request_id": 1})
        self.assertContains(self.client.get("/taptap/"), "Waiting for a••@x.com")


class RulePackTests(TransactionTestCase):
    def test_defaults_installed_and_toggle(self):
        presets.install_defaults()
        have = presets.installed()
        self.assertEqual(have, {p["key"] for p in presets.PACKS if p["default"]})
        self.assertTrue(AddressList.objects.filter(name="ehs_bogons").exists())
        n = FirewallRule.objects.count()
        self.assertEqual(presets.install("antispoof"), 0)                  # idempotent
        presets.remove("antispoof")
        self.assertFalse(AddressList.objects.filter(name="ehs_bogons").exists())
        presets.remove("modem_guard")
        self.assertFalse(AddressList.objects.filter(name="ehs_private").exists())
        self.assertLess(FirewallRule.objects.count(), n)
        for p in presets.PACKS:                                              # every pack's rules are valid
            presets.install(p["key"])
        for r in FirewallRule.objects.all():
            r.full_clean()

    def test_page_and_apply_banner(self):
        from apps.core.models import ApplianceSettings
        u = get_user_model().objects.create_superuser("adm", "", "Str0ng-pass!")
        self.client.force_login(u)
        FirewallRule.objects.all().delete()
        self.assertContains(self.client.get("/firewall/packs/"), "Switch on recommended")
        self.client.post("/firewall/packs/", {"action": "save", "packs": ["no_torrent", "worm_block"]})
        self.assertEqual(presets.installed(), {"no_torrent", "worm_block"})
        self.assertTrue(ApplianceSettings.get().config_dirty)
        self.assertContains(self.client.get("/firewall/rules/"), "Shield pack: BitTorrent")
