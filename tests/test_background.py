"""Background actions (apps/core/background.py): a slow form goes behind the page and notifies when it ends."""
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings

from apps.core import background

NAV = {"HTTP_SEC_FETCH_MODE": "navigate", "HTTP_ACCEPT": "text/html", "HTTP_REFERER": "http://testserver/mikrotik/"}


def wait_done(uid, n=1, secs=5):
    end = time.time() + secs
    while time.time() < end:
        items = [x for x in background.feed(uid) if x["state"] != "running"]
        if len(items) >= n:
            return items
        time.sleep(0.05)
    raise AssertionError(f"not finished: {background.feed(uid)}")


@override_settings(ROOT_URLCONF="tests.bg_urls", BACKGROUND_ACTIONS=True)
class BackgroundTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.u)
        self.grace = mock.patch.object(background, "GRACE", 0.2)
        self.grace.start()
        self.addCleanup(self.grace.stop)

    def test_slow_form_returns_at_once_and_notifies(self):
        t = time.time()
        r = self.client.post("/bgtest/slow/", {"_ehs_label": "TapTap K: Connect"}, **NAV)
        self.assertLess(time.time() - t, 0.5)
        self.assertEqual((r.status_code, r["Location"]), (302, "http://testserver/mikrotik/"))
        running = background.feed(self.u.pk)
        self.assertEqual((running[0]["state"], running[0]["label"]), ("running", "TapTap K: Connect"))
        item = wait_done(self.u.pk)[0]
        self.assertEqual((item["state"], item["text"], item["link"]),
                         ("ok", "Router connected: 2 profiles ask this box.", "/bgtest/done/"))
        d = self.client.get("/bg/feed/").json()
        self.assertEqual((d["unseen"], d["running"]), (1, []))
        self.client.post("/bg/feed/")
        self.assertEqual(self.client.get("/bg/feed/").json()["unseen"], 0)
        self.assertContains(self.client.get("/bg/"), "TapTap K: Connect")

    def test_quick_form_is_untouched(self):
        r = self.client.post("/bgtest/quick/", {}, **NAV)
        self.assertRedirects(r, "/bgtest/done/", fetch_redirect_response=False)
        self.assertEqual(background.feed(self.u.pk), [])

    def test_failures_say_what_went_wrong(self):
        self.client.post("/bgtest/broken/", {"action": "connect"}, **NAV)
        self.client.post("/bgtest/refused/", {"action": "connect"}, **NAV)
        items = {x["text"][:20]: x for x in wait_done(self.u.pk, 2)}
        self.assertTrue(all(x["state"] == "failed" for x in items.values()))
        self.assertIn("No hotspot server profile found on the router.", [x["text"] for x in items.values()])
        self.assertTrue(any("Errors" in x["text"] or "error" in x["text"].lower() for x in items.values()))

    def test_a_file_waits_behind_its_link(self):
        self.client.post("/bgtest/report/", {}, **NAV)
        item = wait_done(self.u.pk)[0]
        self.assertEqual(item["link_label"], "Download")
        r = self.client.get(item["link"])
        self.assertEqual(b"".join(r.streaming_content), b"a,b\n1,2\n")
        self.assertIn("attachment", r["Content-Disposition"])
        other = get_user_model().objects.create_superuser("other", "o@x.gm", "pw")
        self.client.force_login(other)
        self.assertEqual(self.client.get(item["link"]).status_code, 404)      # only the person who asked

    def test_scripts_and_waiting_forms_wait(self):
        t = time.time()
        r = self.client.post("/bgtest/api/", {}, HTTP_SEC_FETCH_MODE="cors", HTTP_ACCEPT="application/json")
        self.assertEqual(r.json(), {"ok": True})
        r = self.client.post("/bgtest/slow/", {"_ehs_wait": "1"}, **NAV)
        self.assertRedirects(r, "/bgtest/done/", fetch_redirect_response=False)
        self.assertGreater(time.time() - t, 1.1)
        self.assertEqual(background.feed(self.u.pk), [])


class TaskQueueTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")

    def test_a_task_started_by_a_page_tells_that_person(self):
        headers = {}
        background._local.uid, background._local.label = self.u.pk, "Vouchers: sync"
        background._on_publish(headers=headers)
        background._local.uid = None
        self.assertEqual(headers["ehs_user"], self.u.pk)
        task = mock.Mock()
        task.name = "apps.mikrotik.tasks.sync_vouchers"
        task.request = mock.Mock(ehs_user=self.u.pk, ehs_label="Vouchers: sync", ehs_t=time.time() - 60)
        background._on_success(sender=task, result="12 codes sent")
        background._on_failure(sender=task, exception=RuntimeError("router gone"))
        a, b = background.feed(self.u.pk)[:2]
        self.assertEqual((a["state"], a["text"]), ("failed", "RuntimeError: router gone"))
        self.assertEqual((b["state"], b["text"]), ("ok", "12 codes sent"))

    def test_scheduled_failures_reach_admins_once_an_hour(self):
        task = mock.Mock()
        task.name = "apps.mikrotik.tasks.poll"
        task.request = mock.Mock(spec=[])
        for _ in range(3):
            background._on_failure(sender=task, exception=RuntimeError("boom"))
        items = background.feed(self.u.pk)
        self.assertEqual(len(items), 1)
        self.assertIn("Mikrotik: poll", items[0]["label"])


class RouterJobTests(TransactionTestCase):
    def test_router_job_tells_the_person_who_started_it(self):
        from apps.mikrotik.models import MikroTik
        from apps.mikrotik.services import jobs, routeros
        cache.clear()
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        mt = MikroTik.objects.create(name="TapTap K", host="10.0.0.9", password="pw")

        def fail(m, step):
            step("Hotspot profiles")
            raise routeros.RouterError("No hotspot server profile found on the router")
        with mock.patch.object(jobs, "INLINE", True):
            jobs.start(mt, "connect", lambda m, step: ("Connected.", {}), uid=u.pk)
            jobs.start(mt, "connect", fail, uid=u.pk)
        bad, good = background.feed(u.pk)[:2]
        self.assertEqual((good["state"], good["text"], good["link"]), ("ok", "Connected.", f"/mikrotik/{mt.pk}/"))
        self.assertEqual(bad["state"], "failed")
        self.assertEqual(bad["text"], "Hotspot profiles: No hotspot server profile found on the router")
