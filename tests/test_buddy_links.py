"""Every button Easy shows opens a page that exists."""
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import Resolver404, resolve

APP = Path(__file__).resolve().parent.parent / "apps" / "buddy"


class BuddyLinkTests(TestCase):
    def test_every_link_opens(self):
        links = {u for f in APP.glob("*.py") for u in re.findall(r'\["[^"]*", "(/[^"?#]*)', f.read_text(encoding="utf-8"))}
        self.assertGreater(len(links), 10)
        lost = []
        for u in sorted(links):
            try:
                resolve(u)
            except Resolver404:
                lost.append(u)
        self.assertEqual(lost, [])

    def test_the_old_alerts_address_still_works(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "Str0ng-pass!"))
        r = self.client.get("/monitoring/alerts/", follow=True)
        self.assertEqual((r.status_code, r.redirect_chain[-1][0]), (200, "/monitoring/"))
        self.assertContains(r, "Monitoring &")
