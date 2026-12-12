"""Live everywhere: the change pulse, and every page that shows data keeps itself current.

* The pulse (apps/core/pulse.py): every save, delete, queryset.update() and bulk_create() marks its app and model
  as changed once the transaction commits, and /account/live/pulse/ tells open pages which of their topics moved.
* Pages: each live region on every page of the menu comes back from a background refresh (balanced markup,
  unique keys), and the pages that show data have at least one region.
* Background refreshes never repeat work that only a click should start (a router check, an address scan)."""
import re

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase

from apps.core import pulse
from apps.core.menu import MENU
from apps.core.models import Module
from apps.core.modules import MODULES, invalidate
from apps.hotspot.models import Plan
from apps.hotspot.services.vouchers import create_batch

LIVE_KEY = re.compile(r'data-live="([^"]+)"')


def v(*topics):
    return pulse.versions(topics)


class PulseTests(TransactionTestCase):
    """TransactionTestCase: the marks are written when a transaction commits, as on the box."""

    def setUp(self):
        cache.clear()

    def test_save_update_bulk_and_delete_mark_their_topics(self):
        self.assertEqual(v("hotspot", "hotspot.plan"), {"hotspot": 0, "hotspot.plan": 0})
        p = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7)
        a = v("hotspot", "hotspot.plan")
        self.assertTrue(a["hotspot"] and a["hotspot.plan"])
        Plan.objects.filter(pk=p.pk).update(price=12)                     # no signal: the wrapper marks it
        b = v("hotspot.plan")
        self.assertGreater(b["hotspot.plan"], a["hotspot.plan"])
        Plan.objects.bulk_create([Plan(name="Day", price=20, plan_type="uptime", minutes=1440, validity_days=7)])
        c = v("hotspot.plan")
        self.assertGreater(c["hotspot.plan"], b["hotspot.plan"])
        p.delete()
        self.assertGreater(v("hotspot.plan")["hotspot.plan"], c["hotspot.plan"])
        self.assertEqual(v("billing")["billing"], 0)                       # other apps are not touched

    def test_an_update_that_changes_nothing_marks_nothing(self):
        Plan.objects.filter(name="nobody").update(price=1)
        self.assertEqual(v("hotspot.plan")["hotspot.plan"], 0)

    def test_one_mark_per_transaction_and_none_after_a_rollback(self):
        from django.db import transaction
        calls = []
        orig = pulse._write
        pulse._write = lambda topics: (calls.append(set(topics)), orig(topics))
        try:
            with transaction.atomic():
                for i in range(5):
                    Plan.objects.create(name=f"P{i}", price=i, plan_type="uptime", minutes=60, validity_days=7)
            self.assertEqual(calls, [{"hotspot", "hotspot.plan"}])
            calls.clear()
            try:
                with transaction.atomic():
                    Plan.objects.create(name="X", price=1, plan_type="uptime", minutes=60, validity_days=7)
                    raise RuntimeError("roll back")
            except RuntimeError:
                pass
            self.assertEqual(calls, [])                                      # nothing changed: nothing to tell
            with transaction.atomic():                                       # and the next transaction still marks
                Plan.objects.create(name="Y", price=1, plan_type="uptime", minutes=60, validity_days=7)
            self.assertEqual(len(calls), 1)
        finally:
            pulse._write = orig

    def test_a_cache_that_is_down_never_breaks_a_save(self):
        from unittest import mock
        with mock.patch.object(cache, "set_many", side_effect=ConnectionError("redis is away")):
            Plan.objects.create(name="Still saved", price=1, plan_type="uptime", minutes=60, validity_days=7)
        self.assertTrue(Plan.objects.filter(name="Still saved").exists())

    def test_endpoint(self):
        u = get_user_model().objects.create_user("op", password="pass12345")
        self.assertEqual(self.client.get("/account/live/pulse/?t=hotspot").status_code, 302)   # signed out: login
        self.client.force_login(u)                                                             # every role may ask
        r = self.client.get("/account/live/pulse/?t=hotspot,iot")
        self.assertEqual(r["Cache-Control"], "no-store")
        self.assertEqual(r.json(), {"v": {"hotspot": 0, "iot": 0}})
        Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7)
        self.assertGreater(self.client.get("/account/live/pulse/?t=hotspot").json()["v"]["hotspot"], 0)
        many = ",".join(f"t{i}" for i in range(100))
        self.assertEqual(len(self.client.get(f"/account/live/pulse/?t={many}").json()["v"]), pulse.MAX_TOPICS)


def menu_urls():
    out = []
    for _, _, items in MENU:
        for item in items:
            if item[2] not in out:
                out.append(item[2])
    return out


# pages that show data: each must keep at least one part of itself current (pages drawn by JS are in JS_LIVE)
DATA_PAGES = [
    "/", "/hotspot/sessions/", "/hotspot/vouchers/", "/hotspot/guard/", "/hotspot/plans/", "/hotspot/members/",
    "/hotspot/themes/", "/hotspot/designs/", "/billing/sales/", "/billing/resellers/", "/billing/payments/",
    "/network/interfaces/", "/network/wans/", "/network/address/", "/network/bridges/", "/network/leases/",
    "/network/routes/", "/firewall/rules/", "/firewall/ruleset/", "/devices/", "/devices/map/", "/devices/backups/",
    "/backup/", "/monitoring/", "/security/", "/security/incidents/", "/security/events/", "/security/blocked/",
    "/security/advisor/", "/security/ids/", "/security/posture/", "/security/reports/", "/security/honeypot/",
    "/system/applies/", "/system/audit/", "/system/errors/", "/system/users/", "/system/updates/",
    "/printing/", "/printing/jobs/", "/printing/printers/", "/printing/analytics/", "/printing/statements/",
    "/printing/vouchers/", "/printing/departments/", "/printing/users/", "/printing/computers/", "/ai/dashboards/",
]
# pages drawn by JS: their scripts subscribe with EHS.live.watch / EHS.paintable (checked in the static files below)
JS_LIVE = {
    "static/iot/iot.js": ["I.live(", "I.paintable("],
    "static/cctv/cctv.js": ["EHS.paintable(", "EHS.live.watch("],
    "static/cctv/cctv-admin.js": ["C.live(root, draw"],
    "static/cctv/cctv-events.js": ["C.live(root"],
    "static/files/files.js": ["EHS.paintable(", "EHS.live.watch("],
    "static/files/files-admin.js": ["EHF.live(root"],
    "static/files/files-explorer.js": ["EHF.live(root"],
    "static/vault/kit.js": ["EHS.paintable(", "EHS.live.watch("],
    "static/vault/vault.js": ["K.live(root()"],
    "static/forge/forge.js": ["K.live(root()"],
    "static/social/network.js": ["EHS.live.watch("],
    "static/js/ehs-analytics.js": ["EHS.live.watch("],
}


class EveryPageTests(TestCase):
    def setUp(self):
        for m in MODULES:
            Module.objects.update_or_create(key=m["key"], defaults={"enabled": True})
        invalidate()
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)
        plan = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7)
        create_batch(plan=plan, quantity=3)

    def regions(self, url):
        r = self.client.get(url)
        if r.status_code != 200 or not r.get("Content-Type", "").startswith("text/html"):
            return None, r.status_code
        return LIVE_KEY.findall(r.content.decode()), 200

    def test_every_region_comes_back_from_a_refresh(self):
        checked = 0
        for url in dict.fromkeys(menu_urls() + DATA_PAGES):
            keys, status = self.regions(url)
            if keys is None:
                continue
            self.assertEqual(len(keys), len(set(keys)), f"{url}: the same key twice: {keys}")
            if not keys:
                continue
            live = self.client.get(url, HTTP_X_EHS_LIVE=",".join(keys))
            self.assertEqual(live.status_code, 200, url)
            got = LIVE_KEY.findall(live.content.decode())
            self.assertEqual(sorted(set(got)), sorted(keys), f"{url}: regions lost in a refresh")
            self.assertEqual(live["X-EHS-Live-Regions"].split(","), [k for k in keys if k in live["X-EHS-Live-Regions"].split(",")], url)
            checked += 1
        self.assertGreater(checked, 40)

    def test_pages_that_show_data_are_live(self):
        missing = []
        for url in DATA_PAGES:
            keys, status = self.regions(url)
            self.assertEqual(status, 200, url)
            content = [k for k in keys if k != "shell"]
            if not content:
                missing.append(url)
        self.assertEqual(missing, [], "pages that show data but never update")

    def test_pages_drawn_by_js_subscribe(self):
        from django.conf import settings
        for path, needles in JS_LIVE.items():
            src = (settings.BASE_DIR / path).read_text()
            for n in needles:
                self.assertIn(n, src, f"{path}: {n}")

    def test_crud_lists_are_live_by_default_with_their_app_as_topic(self):
        html = self.client.get("/billing/resellers/").content.decode()
        self.assertRegex(html, r'data-live="rows" data-live-every="30" data-live-topic="billing"')

    def test_the_public_print_page_keeps_its_jobs_current(self):
        from django.template.loader import get_template
        src = get_template("printing/public/home.html").template.source
        self.assertIn('data-live="waiting"', src)
        self.assertIn("ehs-live.js", get_template("printing/public/base.html").template.source)


class BackgroundRefreshDoesNoWorkTests(TestCase):
    """A live refresh repeats the page's URL: work that only a click should start is not repeated."""

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))

    def test_advisor_refresh(self):
        from unittest import mock
        from apps.security.models import Advice
        Advice.objects.create(title="x", kind="note", severity=4)
        with mock.patch("apps.security.services.advisor.scan") as scan:
            self.client.get("/security/advisor/?refresh=1", HTTP_X_EHS_LIVE="advice")
            scan.assert_not_called()
            self.client.get("/security/advisor/?refresh=1")
            scan.assert_called_once()

    def test_address_page_refresh_skips_the_address_search(self):
        from unittest import mock
        from apps.network.models import WanLink
        WanLink.objects.create(name="WAN1", iface="eth0")
        with mock.patch("apps.network.views_address.A.suggestions", return_value=[]) as sug, \
                mock.patch("apps.network.views_address.A.status", return_value={
                    "address": "192.168.1.132/24", "recommend": True, "fixed": False, "private": True, "can_serve": False,
                    "ip": "192.168.1.132", "gateway": "192.168.1.1", "dns": []}):
            self.client.get("/network/address/", HTTP_X_EHS_LIVE="addr-x")
            sug.assert_not_called()
            self.client.get("/network/address/")
            sug.assert_called()
