"""No page links to an address that answers "Not Found".

Every href / form action / live-region URL written in a template (with its {{ … }} values filled in) must match
a route. Links built in JavaScript from pieces (`/ai/c/${id}/`) are not checked here."""
import os
import re
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import Resolver404, resolve

from apps.hotspot.models import Member, Plan

ID = str(uuid.uuid4())
TAG = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
LINK = re.compile(r"""\b(?:href|action|data-live-src|data-url)=["'](/[^"'#?\s]*)""")
SKIP = ("/static/", "/media/")


def template_links():
    root = os.path.join(settings.BASE_DIR, "templates")
    for dp, _dirs, files in os.walk(root):
        for f in files:
            if not f.endswith(".html"):
                continue
            path = os.path.join(dp, f)
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for n, line in enumerate(fh, 1):
                    for url in LINK.findall(TAG.sub(ID, line)):
                        if url.startswith(SKIP) or "${" in url or "{" in url:
                            continue
                        yield os.path.relpath(path, root), n, url


def routed(url):
    for u in (url, url if url.endswith("/") else url + "/"):
        try:
            resolve(u)
            return True
        except Resolver404:
            pass
    return False


class TemplateLinkTests(TestCase):
    def test_every_link_written_in_a_template_has_a_route(self):
        dead = [f"{f}:{n} → {u}" for f, n, u in template_links() if not routed(u)]
        self.assertEqual(dead, [], "links that answer Not Found:\n" + "\n".join(dead))


class EditAliasTests(TestCase):
    def test_edit_suffix_goes_to_the_editor(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        plan = Plan.objects.create(name="Family 5", price=100)
        r = self.client.get(f"/hotspot/plans/{plan.pk}/edit/?next=/hotspot/family/")
        self.assertRedirects(r, f"/hotspot/plans/{plan.pk}/?next=/hotspot/family/", fetch_redirect_response=False)
        self.assertEqual(self.client.get(r["Location"]).status_code, 200)
        m = Member.objects.create(username="awa", plan=plan)
        r = self.client.get(f"/hotspot/members/{m.pk}/edit/", follow=True)
        self.assertEqual(r.status_code, 200)
