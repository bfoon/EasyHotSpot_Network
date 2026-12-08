"""Live pages: the middleware that answers background refreshes with only the regions asked for."""
import re

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from apps.core.live import LiveMiddleware, extract_regions
from apps.hotspot.models import Plan
from apps.hotspot.services.vouchers import create_batch

LIVE = {"HTTP_X_EHS_LIVE": "counts,vouchers,pages"}


class ExtractTests(TestCase):
    def test_nested_tags_scripts_and_quotes(self):
        html = """<html><body><div data-live="a" class="x"><div>one<div>two</div></div>
          <script>if (a < b) document.write("</div><div>")</script><span title="a > b">ok</span></div>
          <p>unclosed paragraph<li>stray item<br><input value="x">
          <table><tbody data-live="b"><tr><td>1</td></tr><tr><td>2</td></tr></tbody></table>
          <div data-live="c">not asked for</div></body></html>"""
        parts = extract_regions(html, ["b", "a", "missing"])
        self.assertEqual(list(parts), ["a", "b"])                     # page order, missing keys left out
        self.assertTrue(parts["a"].startswith('<div data-live="a"') and parts["a"].endswith("</span></div>"))
        self.assertIn('document.write("</div><div>")', parts["a"])     # script bodies do not close the region
        self.assertEqual(parts["b"], '<tbody data-live="b"><tr><td>1</td></tr><tr><td>2</td></tr></tbody>')

    def test_crlf_and_json_script_region(self):
        html = '<div>\r\n<script type="application/json" data-live="j">[[1, 2]]</script>\r\n</div>'
        self.assertEqual(extract_regions(html, ["j"])["j"], '<script type="application/json" data-live="j">[[1, 2]]</script>')

    def test_table_parts_are_sent_inside_a_table(self):
        from apps.core.live import region_document
        doc, found = region_document('<table><tbody data-live="t"><tr><td>1</td></tr></tbody></table><div data-live="d">x</div>',
                                     ["t", "d"])
        self.assertEqual(found, ["t", "d"])
        self.assertIn('<table><tbody data-live="t"><tr><td>1</td></tr></tbody></table>', doc)
        self.assertIn('\n<div data-live="d">x</div>', doc)

    def test_nothing_to_do(self):
        self.assertEqual(extract_regions("<p>no regions</p>", ["a"]), {})
        self.assertEqual(extract_regions('<div data-live="a">x</div>', []), {})

    def test_middleware_leaves_other_responses_alone(self):
        rf = RequestFactory()
        mw = LiveMiddleware(lambda r: HttpResponse('{"a": 1}', content_type="application/json"))
        r = mw(rf.get("/x/", HTTP_X_EHS_LIVE="a"))
        self.assertEqual(r.content, b'{"a": 1}')
        self.assertEqual(r["Cache-Control"], "no-store")
        mw = LiveMiddleware(lambda r: HttpResponse('<div data-live="a">x</div><p>rest</p>'))
        self.assertIn(b"rest", mw(rf.get("/x/")).content)                       # no header: untouched
        self.assertIn(b"rest", mw(rf.post("/x/", HTTP_X_EHS_LIVE="a")).content)  # only GETs are trimmed


class PageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)
        self.plan = Plan.objects.create(name="1 Hour", price=10, plan_type="uptime", minutes=60, validity_days=7)
        create_batch(plan=self.plan, quantity=5)

    def test_refresh_returns_only_the_regions(self):
        full = self.client.get("/hotspot/vouchers/")
        live = self.client.get("/hotspot/vouchers/", **LIVE)
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live["Cache-Control"], "no-store")
        self.assertEqual(live["X-EHS-Live-Regions"], "counts,vouchers,pages")
        body = live.content.decode()
        self.assertNotIn("ehs-side", body)                                       # no menu, no shell
        self.assertEqual(body.count('data-key="'), 5 + 5)                        # 5 rows + 5 status pills
        self.assertLess(len(live.content), len(full.content) / 2)

    def test_refresh_does_not_swallow_a_flash_message(self):
        self.client.post("/hotspot/vouchers/", {"plan": self.plan.pk, "quantity": 2})   # message for the next page
        self.assertNotContains(self.client.get("/hotspot/vouchers/", **LIVE), "vouchers created")
        self.assertContains(self.client.get("/hotspot/vouchers/"), "2 vouchers created.")

    def test_refreshes_do_not_pile_up_messages(self):
        for _ in range(3):                       # the dashboard says "Welcome! Run the setup wizard" on every visit
            self.client.get("/", HTTP_X_EHS_LIVE="stats")
        self.assertEqual(self.client.get("/hotspot/vouchers/").content.decode().count("Run the setup wizard"), 0)

    def test_shell_status_for_every_role(self):
        from apps.core.models import UserProfile
        r = self.client.get("/account/live/", HTTP_X_EHS_LIVE="shell")
        self.assertContains(r, 'data-live="shell"')
        for role in ("operator", "reseller", "viewer"):
            u = get_user_model().objects.create_user(role, password="pass12345")
            UserProfile.objects.filter(user=u).update(role=role)
            self.client.force_login(u)
            self.assertEqual(self.client.get("/account/live/", HTTP_X_EHS_LIVE="shell").status_code, 200, role)

    def test_live_keys_are_unique_on_each_page(self):
        b = create_batch(plan=self.plan, quantity=3)
        pages = ["/", "/hotspot/vouchers/", "/hotspot/sessions/", f"/hotspot/batches/{b.pk}/",
                 f"/hotspot/vouchers/{b.vouchers.first().pk}/", "/hotspot/members/", "/billing/sales/",
                 "/billing/payments/", "/billing/resellers/", "/network/leases/", "/network/wans/",
                 "/network/interfaces/", "/monitoring/", "/system/applies/", "/system/audit/", "/system/errors/",
                 "/system/console/"]
        for url in pages:
            html = self.client.get(url).content.decode()
            keys = re.findall(r'data-live="([^"]+)"', html)
            self.assertTrue(keys, url)
            self.assertEqual(len(keys), len(set(keys)), f"{url}: {keys}")
            live = self.client.get(url, HTTP_X_EHS_LIVE=",".join(keys))
            self.assertEqual(sorted(re.findall(r'data-live="([^"]+)"', live.content.decode())), sorted(keys), url)
