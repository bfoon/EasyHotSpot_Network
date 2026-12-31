"""The setup gate of a new box: closed to everyone without the key, and afterwards the right modules are on."""
import json
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, TransactionTestCase

from apps.core import gate
from apps.core.models import ApplianceSettings, Module
from apps.core.modules import enabled_keys, invalidate
from apps.taptap import license as L
from apps.taptap.models import FleetCheckin, ModuleOrder

PW = "tapalapa-senfour-7"


def forget():
    cache.clear()
    invalidate()
    L.invalidate()


class Base:
    def setUp(self):
        forget()
        self.addCleanup(forget)
        p = mock.patch("apps.taptap.license._send_soon")
        self.asked = p.start()
        self.addCleanup(p.stop)
        self.admin = get_user_model().objects.create_superuser("admin", "", "installer-made-1")
        self.key = gate.open_gate()

    def enter(self):
        return self.client.post("/welcome/key/", {"key": self.key.lower().replace("-", " ")})

    def finish(self, **kw):
        d = {"kits": ["developer"], "modules": list(gate.KIT["developer"]["modules"]), "name": "Fatou's Bakery", "phone": "", "currency": "GMD",
             "full": "Fatou Bah", "username": "fatou", "password": PW, **kw}
        return self.client.post("/welcome/", json.dumps(d), content_type="application/json")

    def license(self, **mods):
        fc = FleetCheckin.get()
        fc.license = {"modules": mods}
        fc.save()
        forget()


UNPAID = {"state": "unpaid", "access": "paid", "unpaid": "locked", "kind": "module", "trial": 30}


class GateTests(Base, TestCase):
    def test_nothing_else_opens(self):
        for u in ("/", "/network/", "/login/", "/django-admin/", "/desktop/enter/x/", "/files/", "/system/modules/"):
            self.assertRedirects(self.client.get(u), "/welcome/", fetch_redirect_response=False)
        r = self.client.post("/api/v1/desktop/login", json.dumps({"username": "admin", "password": "installer-made-1"}), content_type="application/json")
        self.assertEqual((r.status_code, r.json()["error"]), (503, "setup"))
        self.client.force_login(self.admin)                      # not even for somebody who is signed in
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertTrue(self.client.get("/api/v1/desktop/hello").json()["new"])
        self.assertEqual(self.client.get("/healthz").status_code, 200)

    def test_never_through_the_door_from_outside(self):
        from apps.outside import door
        r = self.client.get("/welcome/", headers={door.HEADER.removeprefix("HTTP_").replace("_", "-"): door.token() + ":"})
        self.assertEqual(r.status_code, 404)

    def test_the_key_is_not_on_the_page_and_guesses_run_out(self):
        self.assertNotContains(self.client.get("/welcome/"), self.key)
        self.assertEqual(self.finish().status_code, 403)
        for _ in range(gate.TRIES):
            self.assertEqual(self.client.post("/welcome/key/", {"key": "AAAAAA"}).status_code, 403)
        self.assertEqual(self.enter().status_code, 429)          # also the right one waits now
        self.assertEqual(self.client.get("/welcome/shelf/").status_code, 403)

    def test_a_developer_box(self):
        self.assertTrue(self.enter().json()["ok"])
        r = self.finish()
        self.assertEqual(r.json()["next"], "/login/?next=/")
        forget()
        on = enabled_keys()
        self.assertTrue({"forge", "ide", "docker", "network", "firewall", "updates"} <= on)
        self.assertFalse({"hotspot", "billing", "cctv", "lab"} & on)
        s = ApplianceSettings.get()
        self.assertEqual((s.business_name, s.setup_complete, gate.is_open()), ("Fatou's Bakery", True, False))
        self.assertNotIn("code", s.gate)
        # one super user, and what the installer made does not open anything any more
        U = get_user_model()
        self.assertEqual(list(U.objects.filter(is_superuser=True, is_active=True).values_list("username", flat=True)), ["fatou"])
        self.assertFalse(self.client.login(username="admin", password="installer-made-1"))
        self.assertContains(self.client.get("/login/"), 'value="fatou"')
        r = self.client.post("/login/", {"username": "fatou", "password": PW, "next": "/"})
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/welcome/"), "/login/", fetch_redirect_response=False)

    def test_a_shop_opens_only_its_rooms(self):
        from apps.files import parts
        self.enter()
        self.assertTrue(self.finish(kits=["shop"], modules=["files", "insight"]).json()["ok"])
        forget()
        st = parts.states()
        self.assertEqual((st["shop"], st["office"], st["planner"], st["knock"]), ("on", "on", "off", "off"))

    def test_a_hotspot_goes_on_to_its_ports(self):
        self.enter()
        self.assertEqual(self.finish(kits=["hotspot"], modules=["hotspot", "billing"]).json()["next"], "/login/?next=/setup/")
        self.assertFalse(ApplianceSettings.get().setup_complete)

    def test_what_is_wrong_is_said_and_nothing_changes(self):
        self.enter()
        for kw, field in (({"kits": [], "modules": []}, "kits"), ({"name": " "}, "name"), ({"username": "a b"}, "username"), ({"password": "easyhotspot"}, "password"),
                          ({"password": "12345678"}, "password"), ({"password": "fatou"}, "password"), ({"currency": "<b>"}, "currency"), ({"kits": 5}, "")):
            r = self.finish(**kw)
            self.assertEqual((r.status_code, r.json()["field"]), (400, field), kw)
        self.assertTrue(gate.is_open())
        self.assertTrue(self.client.login(username="admin", password="installer-made-1"))

    def test_modules_this_box_cannot_have_stay_off(self):
        self.license(social={"state": "off", "access": "off", "why": "Not here"})
        self.enter()
        with mock.patch("apps.core.gate.cannot", lambda k: "Too little memory" if k == "vm" else ""):
            self.finish(modules=["vm", "social", "forge", "nonsense"])
        self.assertEqual({k: Module.objects.get(key=k).enabled for k in ("vm", "social", "forge")}, {"vm": False, "social": False, "forge": True})

    def test_the_command(self):
        def ehs(*a):
            out = StringIO()
            with mock.patch("sys.stdout", out):
                call_command("ehs", *a)
            return out.getvalue()
        self.assertIn(self.key, ehs("gate"))
        self.assertEqual(gate.open_gate(), self.key)              # twice: the same key
        ehs("gate", "close")
        self.assertIn("closed", ehs("gate"))
        self.client.force_login(self.admin)                       # people work here now
        with self.assertRaises(CommandError):
            ehs("gate", "open")
        ehs("gate", "open", "--yes")
        self.assertTrue(gate.is_open())
        self.assertNotEqual(gate.state()["code"], self.key)

    def test_an_updated_box_never_sees_it(self):
        s = ApplianceSettings.get()
        s.gate = {}
        s.save()
        forget()
        self.assertEqual(self.client.get("/login/").status_code, 200)

    def test_the_kits_name_real_things(self):
        from apps.core.modules import BY_KEY
        from apps.files.parts import BY_KEY as ROOMS
        for k in gate.KITS:
            self.assertFalse(set(k["modules"]) - set(BY_KEY), k["key"])
            self.assertFalse(set(k.get("rooms", ())) - set(ROOMS), k["key"])
        self.assertFalse(set(gate.BASE) - set(BY_KEY))

    def test_the_screen_of_the_box_shows_it(self):
        from apps.core import console_show
        self.assertEqual(console_show.new_key(), self.key)
        gate.close_gate()
        self.assertEqual(console_show.new_key(), "")


class TrialTests(Base, TransactionTestCase):
    def test_the_trial_starts_by_itself(self):
        self.license(vault=UNPAID, cctv={**UNPAID, "trial": 0}, forge={**UNPAID, "state": "on"})
        rows = {r["key"]: r for r in self.enter().json()["shelf"]}
        self.assertEqual([rows[k]["how"] for k in ("vault", "cctv", "forge", "ide")], ["trial", "pay", "free", "free"])
        r = self.finish(modules=["vault", "cctv", "forge"])
        self.assertEqual(len(r.json()["trials"]), 1)
        self.assertEqual(list(ModuleOrder.objects.values_list("module", "period")), [("vault", "trial")])
        # TapTap says yes: it is on, without another click
        o = ModuleOrder.objects.get()
        L.absorb({"license": {"modules": {"vault": {**UNPAID, "state": "trial", "until": "2099-01-01T00:00:00Z"}}}, "orders": [{"id": str(o.pk), "status": "paid"}]})
        forget()
        self.assertIn("vault", enabled_keys())
        self.assertEqual(ModuleOrder.objects.count(), 1)

    def test_without_internet_it_starts_later(self):
        self.assertFalse(self.enter().json()["taptap"])
        self.finish(modules=["vault", "forge"])
        self.assertEqual(ModuleOrder.objects.count(), 0)
        FleetCheckin.get()
        L.absorb({"license": {"modules": {"vault": UNPAID, "cctv": UNPAID}}})
        self.assertEqual(list(ModuleOrder.objects.values_list("module", "period")), [("vault", "trial")])      # what was chosen, not cctv
        L.absorb({"license": {"modules": {"vault": UNPAID, "forge": UNPAID}}})
        self.assertEqual(ModuleOrder.objects.count(), 1)          # the wish is done: nothing is ordered behind his back later


class StayTests(TestCase):
    def test_in_the_app_the_sign_in_stays(self):
        cache.clear()
        get_user_model().objects.create_superuser("fatou", "", PW)
        d = {"username": "fatou", "password": PW}
        self.client.post("/login/", d)
        self.assertLess(self.client.session.get_expiry_age(), 15 * 86400)
        r = self.client.post("/login/", d, headers={"user-agent": "Mozilla/5.0 EHS-Connect/2.0"})
        self.assertGreater(r.cookies["ehs_session"]["max-age"], 390 * 86400)
        self.client.post("/logout/")
        self.assertEqual(self.client.get("/").status_code, 302)
