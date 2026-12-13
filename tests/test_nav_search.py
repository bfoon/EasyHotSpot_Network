"""The menu search: "Find a page…" in the sidebar and Ctrl K (static/js/ehs-nav.js).

The words it understands come from the manual (/help/nav/): every tip says which pages it is about and the words
people use, so "port forward" finds Firewall › Port forwards without a list of synonyms kept by hand."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.menu import MENU
from apps.help import manual as man


class NavIndexTests(TestCase):
    def test_every_menu_page_has_an_entry_and_words_come_from_tips(self):
        ix = man.nav_index()
        urls = [i[2] for _g, _m, items in MENU for i in items]
        self.assertEqual(set(ix), set(urls))
        self.assertIn("forward", ix["/firewall/forwards/"]["w"].split())
        self.assertIn("print", ix["/hotspot/vouchers/"]["w"].split())
        self.assertTrue(ix["/hotspot/vouchers/"]["t"])                         # its best tips, with links
        title, url = ix["/hotspot/vouchers/"]["t"][0]
        self.assertTrue(url.startswith("/help/"))

    def test_release_notes_and_numbers_stay_out(self):
        for v in man.nav_index().values():
            self.assertFalse([w for w in v["w"].split() if w.isdigit()], v["w"])
            self.assertLessEqual(len(v["w"].split()), 60)

    def test_cached_until_the_manual_changes(self):
        self.assertIs(man.nav_index(), man.nav_index())


class NavSearchPageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)

    def test_endpoint(self):
        r = self.client.get("/help/nav/")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn("/firewall/forwards/", d["pages"])
        self.assertTrue(d["v"])
        self.assertIn("private", r["Cache-Control"])

    def test_sidebar_has_the_search_and_grouped_items(self):
        html = self.client.get("/").content.decode()
        self.assertIn('id="navQ"', html)
        self.assertIn('class="ehs-nav-group"', html)
        self.assertIn('<span class="lbl">Vouchers</span>', html)
        self.assertIn("js/ehs-nav.js", html)
        self.assertLess(html.index("js/ehs-scroll.js"), html.index("js/ehs-nav.js"))

    def test_signed_out_pages_have_no_search(self):
        self.client.logout()
        html = self.client.get("/login/").content.decode()
        self.assertNotIn('id="navQ"', html)
