"""The built-in manual: every chapter parses, every sidebar page has help, search answers real questions, the
pages, the Help panel, the PDF, ehs help, the AI tool, what an update changed — and the sign-in page."""
import contextlib
import io
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from apps.core.menu import MENU
from apps.help import changes, search
from apps.help import manual as man
from apps.help.models import ManualChange, ManualState


class ManualContentTests(TestCase):
    def setUp(self):
        self.m = man.get(force=True)

    def test_every_chapter_parses_and_every_link_resolves(self):
        self.assertEqual(self.m.problems, [], "menu paths, help: links and tip ids must all resolve")
        self.assertGreaterEqual(len(self.m.chapters), 17)
        self.assertGreater(len(self.m.sections), 100)
        self.assertEqual(self.m.chapters[0].slug, man.CHANGES_SLUG, "What's new comes first")
        for s in self.m.sections:
            self.assertTrue(s.text.strip(), f"{s.id} has no text")

    def test_every_sidebar_page_has_help(self):
        missing = [url for _title, _mod, items in MENU for _l, _i, url, _m in items if not search.for_page(url)]
        self.assertEqual(missing, [], "write a tip (or add the page to a chapter's pages:) for these")

    def test_page_help_is_specific(self):
        ids = [s.id for s in search.for_page("/hotspot/vouchers/")]
        self.assertEqual(ids[0], "generate-vouchers")
        self.assertIn("print-vouchers", ids)
        self.assertIn("mikrotik-portal", [s.id for s in search.for_page("/mikrotik/6f1c0d3e-0000-4000-8000-000000000001/")])
        self.assertIn("ways", [s.id for s in search.for_page("/")])

    def test_search_answers_questions(self):
        cases = {"how do I change the price of a plan": "plans", "print vouchers": "print-vouchers",
                 "forgot pasword": "trouble-login", "add a second internet link": "wans", "wifi slow": ("trouble-slow", "speed-phones", "network-doctor"),
                 "sell a voucher at the shop": "sell-one", "telegram alerts": "alerts", "reseller wallet": "resellers",
                 "mikrotik router shows its own page": ("mikrotik-portal", "trouble-mikrotik"),
                 "customers dont see login page": "trouble-no-portal", "backup": "backups"}
        for q, want in cases.items():
            got = [r.section.id for r in search.search(q, 3)]
            want = want if isinstance(want, tuple) else (want,)
            self.assertTrue(set(want) & set(got), f"{q!r} → {got}")
        self.assertEqual(search.search("the of and", 3), [])
        self.assertTrue(search.search("vouchr", 3), "one typo is forgiven")

    def test_html_rendering(self):
        html = man.blocks_html(self.m.section("generate-vouchers").blocks, self.m)
        self.assertIn('<a class="ehs-crumb" href="/hotspot/vouchers/"', html)
        self.assertIn('<ol class="ehs-steps">', html)
        html = man.inline_html("**`ehs help`** and [the tip](help:wans) and [x](javascript:alert(1)) <b>", self.m)
        self.assertIn("<b><code>ehs help</code></b>", html)
        self.assertIn('href="/help/network/#wans"', html)
        self.assertNotIn("javascript:", html)
        self.assertIn("&lt;b&gt;", html)

    def test_problems_are_reported(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "01-x.md"
            p.write_text("---\ntitle: X\n---\n## One {#dup}\nSee [[No › Such page]] and [y](help:nope).\n## Two {#dup}\nText\n")
            m = man.Manual([man.parse_file(p)])
        self.assertEqual(len(m.problems), 3)


class HelpPagesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        from apps.help import pdf
        p = mock.patch.object(pdf, "CACHE_DIR", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_home_chapter_search_panel(self):
        r = self.client.get("/help/")
        self.assertContains(r, "What do you want to do?")
        self.assertContains(r, "data-ways")
        self.assertContains(r, 'href="/help/hotspot/"')
        r = self.client.get("/help/?q=print+vouchers")
        self.assertContains(r, "/help/hotspot/#print-vouchers")
        r = self.client.get("/help/hotspot/")
        self.assertContains(r, 'id="print-vouchers"')
        self.assertContains(r, 'class="ehs-crumb" href="/hotspot/vouchers/"')
        self.assertEqual(self.client.get("/help/no-such-chapter/").status_code, 404)
        d = self.client.get("/help/search/?q=forgot+password").json()
        self.assertEqual(d["results"][0]["id"], "trouble-login")
        r = self.client.get("/help/panel/?path=/hotspot/vouchers/")
        self.assertContains(r, "Make a batch of vouchers")
        self.assertContains(r, "Help for this page")
        r = self.client.get("/help/panel/?path=/&q=add+internet+link")
        self.assertContains(r, "Add an internet link (WAN)")

    def test_every_page_has_the_help_button(self):
        r = self.client.get("/")
        self.assertContains(r, 'id="helpBtn"')
        self.assertContains(r, 'id="helpPanel"')
        self.assertContains(r, "js/ehs-help.js")
        self.assertContains(r, 'href="/help/"')        # sidebar: System › Help & manual

    def test_pdf(self):
        from apps.help import pdf
        r = self.client.get("/help/manual.pdf")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertIn("attachment", r["Content-Disposition"])
        data = b"".join(r.streaming_content)
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertGreater(len(data), 50_000)
        files = list(Path(self.tmp.name).glob("manual-*.pdf"))
        self.assertEqual(len(files), 1)
        with mock.patch.object(pdf, "build", side_effect=AssertionError("served from the cache")):
            self.assertEqual(self.client.get("/help/manual.pdf").status_code, 200)

    def test_pdf_without_unicode_fonts(self):
        from apps.help import pdf
        with mock.patch.object(pdf, "UNICODE", False):
            self.assertEqual(pdf.T("A → B ≤ C › D"), "A -> B <= C › D")

    def test_roles(self):
        from apps.core.models import UserProfile
        for role in ("operator", "reseller", "viewer"):
            u = get_user_model().objects.create_user(role, password="pass12345")
            UserProfile.objects.filter(user=u).update(role=role)
            self.client.force_login(u)
            self.assertEqual(self.client.get("/help/").status_code, 200, role)
            self.assertEqual(self.client.get("/help/panel/?path=/").status_code, 200, role)
        self.client.logout()
        self.assertEqual(self.client.get("/help/").status_code, 302)

    def test_sign_in_page_shows_the_ways(self):
        self.client.logout()
        r = self.client.get("/login/")
        self.assertContains(r, "data-ways")
        self.assertContains(r, 'role="tab"', count=4)
        self.assertContains(r, "js/ehs-ways.js")
        self.assertContains(r, 'name="username"')
        r = self.client.post("/login/", {"username": "boss", "password": "pw"})
        self.assertEqual(r.status_code, 302)


class ManualChangesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.m = man.get(force=True)

    def test_first_look_is_only_a_baseline(self):
        self.assertIsNone(changes.check(self.m))
        self.assertEqual(ManualChange.objects.count(), 0)
        self.assertEqual(ManualState.get().fingerprint, self.m.fingerprint)
        self.assertEqual(changes.badges(), {})

    def test_an_update_marks_new_and_changed_tips(self):
        changes.check(self.m)
        st = ManualState.get()
        old = dict(st.sections)
        old["wans"] = dict(old["wans"], h="0000")          # the tip read differently before the update
        old.pop("help")                                    # …and this one did not exist yet
        old["gone-tip"] = {"h": "1", "t": "A tip that was removed", "c": "x"}
        st.sections, st.fingerprint = old, "older"
        st.save()
        cache.clear()
        ch = changes.check(self.m)
        self.assertEqual((ch.changed, ch.added, ch.removed), (["wans"], ["help"], ["A tip that was removed"]))
        self.assertEqual(changes.badges(), {"wans": "updated", "help": "new"})
        self.assertGreater(changes.latest_stamp(), 0)
        self.assertIsNone(changes.check(self.m), "nothing new the second time")
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        r = self.client.get("/help/whats-new/")
        self.assertContains(r, "On this box")
        self.assertContains(r, "A tip that was removed")
        self.assertContains(r, '<span class="ehs-badge updated">updated</span>', html=False)
        r = self.client.get("/help/network/")
        self.assertContains(r, 'ehs-badge updated')
        r = self.client.get("/")
        self.assertRegex(r.content.decode(), r'data-help-stamp="[1-9]\d+"')

    def test_task(self):
        from apps.help import pdf, tasks
        with tempfile.TemporaryDirectory() as d, mock.patch.object(pdf, "CACHE_DIR", Path(d)):
            out = tasks.check_manual()
            self.assertEqual(out["tips"], len(self.m.sections))
            self.assertTrue(list(Path(d).glob("manual-*.pdf")))


class TerminalAndAiTests(TestCase):
    def test_ehs_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            call_command("ehs", "help", "print", "vouchers")
        self.assertIn("Print vouchers", out.getvalue())
        self.assertIn("/help/hotspot/#print-vouchers", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            call_command("ehs", "help")
        self.assertIn("MikroTik controller", out.getvalue())
        with tempfile.TemporaryDirectory() as d:
            from apps.help import pdf
            with mock.patch.object(pdf, "CACHE_DIR", Path(d) / "cache"), contextlib.redirect_stdout(io.StringIO()):
                call_command("ehs", "help", "--pdf", f"{d}/m.pdf")
            self.assertTrue(Path(f"{d}/m.pdf").read_bytes().startswith(b"%PDF"))

    def test_console_menu_has_help(self):
        from apps.core import console
        self.assertIn(("19", "Help: search the manual"), [(k, label) for k, label, _ in console.OPTIONS])

    def test_ai_can_read_the_manual(self):
        from apps.ai import tools
        t = tools.REGISTRY["search_manual"]
        self.assertEqual(t.kind, tools.READ)
        res = t.fn(None, query="how do I back up the box")
        self.assertEqual(res[0]["url"], "/help/system/#backups")
        self.assertIn("passphrase", res[0]["text"])
