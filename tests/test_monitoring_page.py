"""Monitoring & alerts: the picture of time (apps/monitoring/watch.py) and the list under it."""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import resolve
from django.utils import timezone

from apps.monitoring import watch
from apps.monitoring.models import Alert, MetricHourly, MetricSample, WanEvent
from apps.network.models import WanLink


def ago(**k):
    return timezone.now() - datetime.timedelta(**k)


class WatchTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "Str0ng-pass!"))

    def alert(self, title, level="warning", source="device", back=1, ack=False):
        a = Alert.objects.create(level=level, source=source, title=title, acknowledged=ack)
        Alert.objects.filter(pk=a.pk).update(created=ago(minutes=back))
        return a

    def scene(self, m=1440):
        r = self.client.get(f"/monitoring/scene/?minutes={m}")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_the_same_news_is_one_line_and_the_worst_is_on_top(self):
        for i in range(4):
            self.alert("AP does not answer", back=5 + i)
        self.alert("WAN fibre is DOWN", "critical", "wan", back=300)
        self.alert("Update installed", "info", "updates")
        g = watch.groups()
        self.assertEqual([(x["a"].title, x["n"]) for x in g], [("WAN fibre is DOWN", 1), ("AP does not answer", 4), ("Update installed", 1)])
        r = self.client.get("/monitoring/")
        self.assertContains(r, "1 thing needs you now")
        self.assertContains(r, "4 times")
        self.assertContains(r, 'href="/network/wans/"')

    def test_seen_and_undo(self):
        a, b, c = self.alert("A"), self.alert("A", back=2), self.alert("B")
        ids = f"{a.pk},{b.pk},nonsense"
        fetch = {"HTTP_X_REQUESTED_WITH": "fetch"}
        self.assertEqual(self.client.post("/monitoring/", {"action": "ack", "alert": ids}, **fetch).json(), {"ok": True, "n": 2})
        self.assertEqual(list(Alert.objects.filter(acknowledged=False)), [c])
        self.assertEqual(self.client.post("/monitoring/", {"action": "unack", "alert": ids}, **fetch).json()["n"], 2)
        self.assertRedirects(self.client.post("/monitoring/", {"action": "ack", "alert": str(c.pk)}), "/monitoring/")

    def test_mark_all_leaves_what_came_in_meanwhile(self):
        self.alert("Old", back=10)
        self.alert("New", back=0)
        self.client.post("/monitoring/", {"action": "ack_all", "upto": ago(minutes=5).isoformat()})
        self.assertEqual([a.title for a in Alert.objects.filter(acknowledged=False)], ["New"])
        self.client.post("/monitoring/", {"action": "ack_all"})
        self.assertFalse(Alert.objects.filter(acknowledged=False).exists())

    def test_time_without_a_measurement_stays_empty(self):
        for m in (*range(5, 200, 1), *range(400, 600, 1)):
            MetricSample.objects.create(key="cpu", ts=ago(minutes=m), value=20)
        v = self.scene(1440)["cpu"]
        self.assertEqual(len(v), 240)
        self.assertEqual(v[-20], 20)
        self.assertIsNone(v[-50])                          # five hours ago: the box was off
        self.assertIsNone(v[0])
        MetricHourly.objects.create(key="cpu", hour=ago(days=3), avg=33, max=40)
        self.assertIn(33, self.scene(10080)["cpu"])

    def test_outages_only_as_the_log_says(self):
        def ev(state, h):
            WanEvent.objects.create(wan="fibre", state=state, at=ago(hours=h))
        WanLink.objects.create(name="fibre", iface="eth0", is_up=True)
        ev("down", 30)
        ev("up", 20)
        ev("down", 6)
        ev("up", 5)
        ln = self.scene()["lines"][0]
        self.assertEqual(len(ln["down"]), 2)
        self.assertAlmostEqual(ln["lost"], 5 * 3600, delta=5)          # 24 to 20 hours ago, and one hour
        ev("down", 1)
        self.assertEqual(len(self.scene()["lines"][0]["down"]), 2)     # it works now: when it came back nobody wrote down
        WanLink.objects.update(is_up=False)
        self.assertEqual(len(self.scene()["lines"][0]["down"]), 3)

    def test_alerts_in_the_picture_and_odd_questions(self):
        self.alert("Yesterday's", back=2000)
        a = self.alert("<b>x</b>", back=30)
        s = self.scene()
        self.assertEqual([x["id"] for x in s["alerts"]], [str(a.pk)])
        self.assertEqual(s["alerts"][0]["s"], "Devices & access points")
        self.assertEqual(self.scene("abc")["minutes"], 1440)
        self.assertEqual(self.scene(99999999)["minutes"], 1440)
        self.assertEqual(self.client.get("/monitoring/").status_code, 200)

    def test_the_pages_alerts_point_to_exist(self):
        for url in watch.PLACE.values():
            resolve(url)

    def test_empty(self):
        self.assertContains(self.client.get("/monitoring/"), "All quiet")
        self.assertEqual(self.scene()["lines"], [])
