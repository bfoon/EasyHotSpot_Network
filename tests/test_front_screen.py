"""The front screen of the Box Pro: the truth in the right words, and a pretend panel that gets the right points."""
import datetime
import os
import re
import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.monitoring.frontscreen import draw, facts, panel
from apps.monitoring.management.commands import ehs_screen
from apps.monitoring.models import Alert
from apps.network.models import WanLink
from apps.updates.models import Release, UpdateSettings


def machine(**k):
    return {**facts.demo()["machine"], **k}


class Facts(TestCase):
    def setUp(self):
        p = mock.patch("apps.updates.services.updater_status", return_value={})
        self.status = p.start()
        self.addCleanup(p.stop)
        p = mock.patch("apps.updates.services.recalled", return_value=None)
        self.recalled = p.start()
        self.addCleanup(p.stop)
        self.w = WanLink.objects.create(name="fibre", iface="eth0", is_up=True, last_rtt=18)
        s = UpdateSettings.get()
        s.last_check = timezone.now()
        s.save()

    def verdict(self, **k):
        return facts.verdict({"box": facts.box(), "machine": machine(**k)})

    def test_all_is_well(self):
        b = facts.box()
        self.assertEqual((b["internet"]["text"], b["updates"]["text"]), ("Online", "Up to date"))
        self.assertEqual((self.verdict()["head"], self.verdict()["tone"]), ("All is well", "green"))

    def test_an_old_measurement_is_not_online(self):
        WanLink.objects.filter(pk=self.w.pk).update(updated=timezone.now() - datetime.timedelta(minutes=20))
        n = facts.internet()
        self.assertEqual((n["state"], n["lines"][0]["rtt"]), ("unknown", None))
        self.assertNotEqual(self.verdict()["tone"], "green")

    def test_lines_down(self):
        two = WanLink.objects.create(name="lte", iface="wwan0", is_up=False)
        self.assertEqual(facts.internet()["text"], "Online, 1 of 2 lines")
        self.assertEqual(self.verdict()["head"], "One line is down")
        two.delete()
        WanLink.objects.update(is_up=False)
        self.assertEqual(self.verdict()["head"], "No internet")

    def test_no_line_set_up(self):
        WanLink.objects.all().delete()
        self.assertEqual(facts.internet()["state"], "unknown")

    def test_up_to_date_needs_a_fresh_check(self):
        s = UpdateSettings.get()
        for when, err in ((None, ""), (timezone.now() - datetime.timedelta(days=5), ""), (timezone.now(), "no answer")):
            s.last_check, s.last_error = when, err
            s.save()
            self.assertEqual(facts.updates()["state"], "unknown", (when, err))

    def test_updates_waiting_running_failed(self):
        r = Release.objects.create(sha="a" * 40, repo="x/y", title="t", status="staged")
        self.assertEqual(facts.updates()["state"], "behind")
        self.assertEqual(self.verdict()["tone"], "blue")
        r.urgency = "security"
        r.save()
        self.assertEqual(facts.updates()["text"], "Security update waiting")
        r.status = "failed"
        r.save()
        self.assertEqual(self.verdict()["head"], "Look at Updates")
        self.status.return_value = {"state": "running", "action": "install", "phases": [{"label": "Checking"}]}
        self.assertEqual((self.verdict()["head"], self.verdict()["why"]), ("Updating", "Checking"))
        r.status = "installed"
        r.save()
        self.status.return_value = {"state": "done", "action": "install"}
        self.assertEqual(facts.updates()["state"], "ok")
        self.recalled.return_value = {"sha": "a"}
        self.assertEqual(facts.updates()["text"], "Update needed")

    def test_an_alert_shows_no_text_of_it(self):
        Alert.objects.create(level="critical", source="security", title="Mariama's phone 220 123 4567")
        v = self.verdict()
        self.assertEqual(v["tone"], "red")
        self.assertNotIn("Mariama", str(facts.box()) + str(v))

    def test_hot_and_full(self):
        self.assertEqual(self.verdict(cpu_temp=95)["head"], "Too hot")
        self.assertEqual(self.verdict(gpu={"temp": 87})["tone"], "amber")
        self.assertEqual(self.verdict(disk=96)["head"], "Disk is full")

    def test_one_real_picture_on_a_pretend_panel(self):
        with tempfile.NamedTemporaryFile() as fb, mock.patch.dict(os.environ, {"EHS_SCREEN_FB": fb.name}), \
                mock.patch.object(panel.Panel, "_ask", return_value=(400, 1280, 32, 1600)):
            out = StringIO()
            call_command("ehs_screen", "--once", stdout=out)
            self.assertIn("shown: All is well", out.getvalue())
            self.assertEqual(os.path.getsize(fb.name), 1600 * 1280)

    def test_a_database_that_is_away(self):
        with mock.patch.object(facts, "box", side_effect=RuntimeError("restarting")):
            f = ehs_screen.Command().read(facts.Machine(), ())
        self.assertEqual(facts.verdict(f)["head"], "Starting")


class Machine(SimpleTestCase):
    def ask(self, text, code=0):
        return facts.gpu(lambda *a, **k: SimpleNamespace(returncode=code, stdout=text))

    def test_the_graphics_card(self):
        g = self.ask("NVIDIA RTX PRO 2000 Blackwell, 41, 8192, 16384, 61, 45.6\n")
        self.assertEqual((g["name"], g["load"], g["mem"], g["mem_total"], g["watt"]), ("RTX PRO 2000 Blackwell", 41, 50, 16, 45.6))
        self.assertIsNone(self.ask("NVIDIA X, [N/A], [N/A], [N/A], 50, [N/A]")["mem"])
        self.assertIsNone(self.ask("No devices were found", 6))
        self.assertIsNone(facts.gpu(mock.Mock(side_effect=FileNotFoundError)))

    def test_sixteen_cores_not_thirty_two(self):
        t = [10] * 16 + [90] * 16
        self.assertEqual(facts.by_core(t, 16), [90] * 16)
        self.assertEqual(len(facts.by_core(t, None)), 32)

    def test_traffic(self):
        m = facts.Machine()
        io = lambda n: {"eth0": SimpleNamespace(bytes_recv=n, bytes_sent=n // 2)}  # noqa: E731
        with mock.patch("psutil.net_io_counters", side_effect=[io(0), io(1_000_000), io(500)]), \
                mock.patch.object(facts, "gpu", return_value=None), \
                mock.patch.object(facts.time, "monotonic", side_effect=[100, 101, 102]):
            m.read(("eth0",))
            m.read(("eth0",))
            f = m.read(("eth0",))                  # the counter started again: 0, never a negative speed
        self.assertEqual(f["down"], [8e6, 0])


class Glass(SimpleTestCase):
    def test_every_page_draws(self):
        for kind in ("well", "down", "updating", "night", "starting", "nogpu", "unknown"):
            f = facts.demo(kind)
            for p in draw.PAGES:
                self.assertEqual(draw.picture(f, facts.verdict(f), p, 20).size, (1280, 400))

    def test_odd_numbers_draw(self):
        f = facts.demo()
        f["name"], f["box"]["people"] = "a-very-long-name-for-a-box", 1
        f["machine"].update(cores=[100] * 64, cpu_temp=None, down=[], up=[0, 0], mem=100, disk=100)
        f["machine"]["gpu"] = dict.fromkeys(f["machine"]["gpu"], None) | {"name": "Card"}
        f["box"]["internet"]["lines"] = [{"name": "x" * 20, "port": "a", "up": u, "rtt": None} for u in (None, False, True, True, True)]
        for p in draw.PAGES:
            draw.picture(f, facts.verdict(f), p)

    def test_trouble_keeps_the_first_page(self):
        f = facts.demo("down")
        self.assertEqual(ehs_screen.pages(facts.verdict(f), f["box"]), ("home",))
        f = facts.demo()
        self.assertEqual(len(ehs_screen.pages(facts.verdict(f), f["box"])), 3)

    def test_finds_only_the_bar_screen(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ):
            os.environ.pop("EHS_SCREEN_FB", None)
            for n, s in (("fb0", "1024,768"), ("fb1", "400,1280")):
                Path(t, n).mkdir()
                Path(t, n, "virtual_size").write_text(s + "\n")
            self.assertEqual(panel.find(t), "/dev/fb1")
            Path(t, "fb1", "virtual_size").write_text("1920,1080")
            self.assertIsNone(panel.find(t))

    def test_the_points_land_turned_and_padded(self):
        im = draw.Image.new("RGB", (1280, 400))
        im.putpixel((0, 0), (255, 0, 0))
        for turn, at in ((90, 1279 * 1664), (270, 399 * 4)):
            with tempfile.NamedTemporaryFile() as fb:
                p = panel.Panel(fb.name, turn, (400, 1280, 32, 1664))
                p.show(im)
                p.close()
                raw = Path(fb.name).read_bytes()
            self.assertEqual((len(raw), raw.index(255)), (1664 * 1280, at + 2))     # blue, green, red

    def test_a_tap(self):
        r, w = os.pipe()
        os.set_blocking(r, False)
        t = panel.Touch("/nowhere")
        self.assertFalse(t.tapped())
        t.fd = r
        os.write(w, panel.Touch.EVENT.pack(0, 0, 3, 0x35, 7) + panel.Touch.EVENT.pack(0, 0, 1, 0x14A, 1))
        self.assertTrue(t.tapped())
        os.write(w, panel.Touch.EVENT.pack(0, 0, 1, 0x14A, 0))
        self.assertFalse(t.tapped())
        os.close(r)
        os.close(w)

    def test_the_text_is_big_enough_to_read(self):
        """The glass has 6.7 points a millimetre: under 22 points nobody reads it."""
        used = {int(n) for n in re.findall(r"font\((\d+)", Path(draw.__file__).read_text())}
        self.assertGreaterEqual(min(used), 22)
