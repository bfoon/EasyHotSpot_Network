"""The console in pictures (console_show, big, glass), the first start's picture, and what makes the screens ready."""
import datetime
import importlib.util
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from PIL import Image, ImageChops

from agent import localai, screens
from apps.core import console, console_show
from apps.core.models import ConsoleGuard
from apps.core.services import console_guard as cg
from apps.monitoring.frontscreen import big, draw, facts, glass

ROOT = Path(__file__).resolve().parent.parent
WEB = ("http://192.168.1.10/",)


def demo(kind="well"):
    f = facts.demo(kind)
    f.update(date="Tue 29 Dec", error=None)
    return f


class GlassStub:
    """A monitor of 1280 x 800 in memory."""
    w, h, size, on = 1280, 800, (1280, 800), True

    def __init__(self):
        self.shown = 0

    def open(self):
        pass

    close = wipe = open

    def put(self, im, x=0, y=0):
        self.shown += 1
        return True


class KeysStub:
    def __init__(self, keys):
        self.keys = list(keys)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def get(self, wait):
        if not self.keys:
            raise AssertionError("it waits for more than the test typed")
        return self.keys.pop(0)


def typed(*keys):
    """Pictures go to a monitor in memory, and these keys are pressed."""
    out = []
    for k in keys:
        out += list(k[1:]) if k and k.startswith("=") else [k]
    return mock.patch.multiple(console_show, glass=mock.Mock(side_effect=GlassStub), Keys=mock.Mock(return_value=KeysStub(out)),
                               _quiet=mock.DEFAULT, close_old_connections=mock.DEFAULT)


class PageTests(SimpleTestCase):
    def test_every_page_on_every_monitor(self):
        gr, lb = console_show.groups(console.OPTIONS), console_show.labels(console.OPTIONS)
        for size in ((800, 600), (1024, 768), (1280, 1024), (1366, 768), (1920, 1080), (3440, 1440)):
            f = demo()
            v = facts.verdict(f)
            pages = [big.status(size, f, v, WEB), big.unlock(size, f, "1234"), big.menu(size, f, gr, lb, "18", who="PIN"),
                     big.installing(size, f, ["One", "Two"], 1, "Head", "Why", ["a line"], since=70)]
            for im, spot in pages:
                self.assertEqual(im.size, size)
                x, y, w = spot
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(x + w, size[0])
                self.assertLessEqual(y + round(w * big.EASY_H / big.EASY_W), size[1])

    def test_every_state_can_be_drawn(self):
        for kind in ("well", "down", "updating", "night", "starting", "nogpu", "unknown"):
            f = demo(kind)
            big.status((1280, 720), f, facts.verdict(f), (), "no database " * 60)
        f = demo()
        f["machine"].update(down=[], up=[], cpu_temp=None, gpu=None)
        f["box"]["people"] = 1
        big.status((1280, 720), f, facts.verdict(f), WEB)

    def test_a_password_is_never_on_the_picture(self):
        f, seen = demo(), []
        real = big.Pen.text
        with mock.patch.object(big.Pen, "text", lambda s, xy, text, *a, **k: (seen.append(text), real(s, xy, text, *a, **k))[1]):
            big.unlock((1280, 720), f, "S3cret-word", "boss")
            big.unlock((1280, 720), f, "390471")
        self.assertFalse([t for t in seen if "S3cret" in t or "390471" in t])

    def test_the_preview(self):
        from django.core.management import call_command
        with tempfile.TemporaryDirectory() as d:
            call_command("ehs_screen", preview=d, monitor=True, stdout=mock.Mock())
            self.assertEqual(len(list(Path(d).glob("monitor *.png"))), 7)

    def test_only_easy_moves(self):
        f = demo()
        im, spot = big.status((1280, 720), f, facts.verdict(f), WEB)
        piece, x, y = big.only_easy(im, spot, "happy", 4)
        whole = big.with_easy(im, spot, "happy", 4)
        self.assertEqual(piece.tobytes(), whole.crop((x, y, x + piece.width, y + piece.height)).tobytes())

    def test_he_blinks(self):
        """Every few seconds, for a fifth of a second, and only his eyes change."""
        now = [100.0]
        b = draw.Blink(lambda: now[0], lambda: .5)
        seen, shut = [], 0
        while now[0] < 160:
            wait = b.wait(.2)
            seen.append(b.lid)
            shut += (b.lid > 0) * wait
            now[0] += wait
        times = sum(a == 0 and z > 0 for a, z in zip(seen, seen[1:], strict=False))
        self.assertTrue(10 <= times <= 16, times)
        self.assertAlmostEqual(shut / times, .2, delta=.08)
        self.assertIn(2, seen)
        for w in (236, 384, 430, 655):
            for face in ("happy", "think", "worried"):
                for lid in (1, 2):
                    a, z = big._easy(face, w, 5, 0), big._easy(face, w, 5, lid)
                    x, y, x1, y1 = ImageChops.difference(a.convert("RGB"), z.convert("RGB")).getbbox()
                    self.assertEqual(a.size, z.size)
                    self.assertTrue(w * .25 < x and x1 < w * .75 and a.height * .35 < y and y1 < a.height * .6, (x, y, x1, y1))
        self.assertIsNone(big.eyes("sleepy", 430))         # asleep: nothing to shut
        big._easy("sleepy", 430, 5, 2)
        for face in ("happy", "think", "worried"):
            v = {"tone": "green", "face": face}
            im = Image.new("RGB", (draw.W, draw.H))
            self.assertNotEqual(draw.with_easy(im, v, 3).tobytes(), draw.with_easy(im, v, 3, lid=2).tobytes())

    def test_arrows(self):
        gr = [("A", ["1", "2", "3"]), ("B", ["4"])]
        self.assertEqual([big.move(gr, "3", "down"), big.move(gr, "1", "up"), big.move(gr, "3", "right"),
                          big.move(gr, "4", "right"), big.move(gr, "2", "end")], ["1", "3", "4", "1", "3"])

    def test_no_choice_is_lost(self):
        """Every number of the old menu is on the new one, once, also one a later version adds."""
        shown = [k for _, i in console_show.groups(console.OPTIONS) for k in i]
        self.assertEqual(sorted(shown), sorted([o[0] for o in console.OPTIONS] + ["P"]))
        self.assertIn("99", console_show.groups([*console.OPTIONS, ("99", "New", None)])[-1][1])
        self.assertEqual(console_show.labels([("99", "New", None)])["99"], ("New", "New"))


class GlassTests(SimpleTestCase):
    def test_keys(self):
        self.assertEqual(glass.split("1\x1b[Aa\r\x7f\x1b\t\x1b[15~\x1b[[A"), ["1", "up", "a", "enter", "back", "esc", "tab"])

    def test_not_over_ssh(self):
        for name in ("", "/dev/pts/3", "/dev/ttyS0"):
            with self.assertRaises(glass.NoGlass):
                glass.Glass(name)

    def monitor(self, w, h, bits, stride, yo=0):
        import struct
        f = tempfile.NamedTemporaryFile()
        self.addCleanup(f.close)
        f.write(bytes(stride * (h + yo)))
        f.flush()

        def ask(fd, what, arg):
            if what == glass.VAR:
                return struct.pack("7I", w, h, w, h + yo, 0, yo, bits) + bytes(132)
            return bytes(24) + struct.pack("I", stride * (h + yo)) + bytes(20) + struct.pack("I", stride) + bytes(28)
        with mock.patch.object(glass, "fb_of", return_value=f.name), mock.patch.object(glass.fcntl, "ioctl", ask):
            g = glass.Glass("/dev/tty1")
        self.addCleanup(g.close)
        return g, f

    def test_points_land_where_they_should(self):
        from PIL import Image
        g, f = self.monitor(800, 600, 32, 3328, yo=10)
        with mock.patch.object(glass, "shown_tty", return_value="tty1"):
            self.assertTrue(g.put(Image.new("RGB", (4, 2), (1, 2, 3)), 5, 7))
            g.put(Image.new("RGB", (50, 50), (9, 9, 9)), 790, 590)          # over the edge: cut, not wrapped
        g.map.flush()
        raw = Path(f.name).read_bytes()
        at = (10 + 7) * 3328 + 5 * 4
        self.assertEqual(raw[at:at + 3], bytes((3, 2, 1)))
        self.assertEqual(raw[at + 16:at + 20], bytes(4))
        self.assertEqual(raw[(10 + 591) * 3328:(10 + 591) * 3328 + 8], bytes(8))

    def test_silent_while_another_console_is_shown(self):
        from PIL import Image
        g, _ = self.monitor(800, 600, 16, 1600)
        with mock.patch.object(glass, "shown_tty", return_value="tty2"):
            self.assertFalse(g.put(Image.new("RGB", (4, 4), (255, 255, 255))))
        self.assertEqual(g.map[:8], bytes(8))

    def test_never_on_the_front_screen(self):
        for size in ((400, 1280), (640, 480)):
            with self.assertRaises(glass.NoGlass):
                self.monitor(*size, 32, size[0] * 4)


class UnlockTests(TestCase):
    def setUp(self):
        get_user_model().objects.create_superuser("boss", "b@x.gm", "Str0ng-pass!")
        p = mock.patch.object(console_show.Reader, "read", lambda s: setattr(s, "f", demo()) or s.f)
        p.start()
        self.addCleanup(p.stop)

    def lock(self, *keys):
        with typed(*keys):
            return console_show.lock_screen(lambda: WEB, str, lambda e: False)

    def test_wrong_then_right_pin(self):
        cg.set_pin("390471")
        self.assertEqual(self.lock(None, "enter", "=111222", "enter", "=390471", "enter"), "PIN")

    def test_the_first_digit_may_open_it(self):
        cg.set_pin("390471")
        self.assertEqual(self.lock("=390471", "enter"), "PIN")

    def test_esc_goes_back_to_the_status_and_stays_locked(self):
        cg.set_pin("390471")
        self.assertEqual(self.lock("enter", "=390471", "esc", None, "enter", "=390471", "enter"), "PIN")

    def test_admin_with_tab_and_by_name(self):
        cg.set_pin("390471")
        login = ("=boss", "enter", "=Str0ng-pass!", "enter")
        self.assertEqual(self.lock("enter", "tab", *login), "admin login boss")
        self.assertEqual(self.lock("enter", "=admin", "enter", *login), "admin login boss")

    def test_without_a_pin(self):
        self.assertEqual(self.lock("enter", "=boss", "enter", "=wrong", "enter", "=boss", "enter", "=Str0ng-pass!", "enter"),
                         "admin login boss")

    def test_nothing_can_be_typed_while_it_waits(self):
        cg.set_pin("390471")
        ConsoleGuard.objects.update(failures=5, locked_until=timezone.now() + datetime.timedelta(seconds=60))
        with self.assertRaisesMessage(AssertionError, "waits for more"):
            self.lock("enter", "=390471", "enter", None)

    def test_the_recovery_key_fits(self):
        cg.set_pin("390471")
        self.assertEqual(self.lock("enter", "=" + cg.new_recovery_key(), "enter"), "recovery key")

    def test_a_fault_in_the_drawing_gives_the_text_lock(self):
        with mock.patch.object(console_show, "lock_screen", side_effect=RuntimeError("x")), \
                mock.patch.object(console, "lock_screen", return_value="PIN") as text, self.assertLogs("ehs.console", "ERROR"), \
                mock.patch.object(console.signal, "signal"):
            self.assertEqual(console.unlock_screen(), "PIN")
        self.assertIsNone(text.call_args.kwargs["better"])

    def test_text_until_the_monitor_can_draw(self):
        """The graphics driver came later: the lock in letters ends without unlocking, and the drawn one starts."""
        with mock.patch.object(console_show, "lock_screen", side_effect=[glass.NoGlass(), "PIN"]), \
                mock.patch.object(console, "lock_screen", return_value="") as text, mock.patch.object(console.signal, "signal"):
            self.assertEqual(console.unlock_screen(), "PIN")
        self.assertIsNotNone(text.call_args.kwargs["better"])


class MenuTests(SimpleTestCase):
    def pick(self, *keys, at="1"):
        with typed(*keys):
            return console_show.choose(console.OPTIONS, at)

    def test_ways_to_choose(self):
        self.assertEqual(self.pick("enter", at="9"), "9")
        self.assertEqual(self.pick("1", "8", "enter"), "18")
        self.assertEqual(self.pick("2", "9", "enter"), "9")            # there is no 29: the 9 counts
        self.assertEqual(self.pick("down", "enter"), "6")
        self.assertEqual(self.pick("p", "enter"), "P")
        self.assertEqual(self.pick("1", "l"), "L")
        self.assertEqual(self.pick("1", "3", "esc", None, "tab", "enter"), "19")

    def test_the_menu_runs_the_choice_and_comes_back_to_it(self):
        ran, at = [], []
        opts = [("1", "One", lambda c: ran.append(c)), ("2", "Two", lambda c: 1 / 0)]
        picks = iter(["1", "2", "77", "L"])
        with mock.patch.object(console, "OPTIONS", opts), mock.patch.object(console, "input", create=True, return_value=""), \
                mock.patch.object(console_show, "choose", lambda o, a, *k: (at.append(a), next(picks))[1]), \
                mock.patch("os.system"), mock.patch("builtins.print"), mock.patch.object(console.signal, "signal"):
            console.run_menu("cmd")
        self.assertEqual((ran, at), (["cmd"], ["1", "1", "2", "2"]))

    def test_in_letters(self):
        for width in (60, 80, 120):
            with mock.patch("builtins.print") as p, mock.patch.object(console, "_status_line", return_value="now"):
                console.text_menu("PIN", 3, width)
            out = console_show.strip("\n".join(str(c.args[0]) if c.args else "" for c in p.call_args_list))
            for k, (short, _) in console_show.labels(console.OPTIONS).items():
                self.assertRegex(out, rf"(?m)(^|\s){k}  {short}")


class ScreenSetupTests(SimpleTestCase):
    def test_the_front_screen_is_started_only_when_it_is_there(self):
        with tempfile.TemporaryDirectory() as d:
            for n, size in enumerate(("1920,1080", "400,1280")):
                p = Path(d, f"fb{n}")
                p.mkdir()
                (p / "virtual_size").write_text(size + "\n")
                run = mock.Mock(return_value=True)
                with mock.patch.object(screens, "allow", return_value=False), mock.patch.object(screens, "rules"):
                    screens.install(run, d)
                self.assertEqual(run.called, n == 1)

    def test_the_console_begins_again_once(self):
        run = mock.Mock(return_value=True)
        with mock.patch.object(screens.pwd, "getpwnam"), mock.patch.object(screens.grp, "getgrnam") as g, \
                mock.patch.object(screens, "rules"), tempfile.TemporaryDirectory() as d:
            g.return_value.gr_mem = []
            screens.install(run, d)
            self.assertIn("getty@tty1.service", run.call_args.args)
            run.reset_mock()
            g.return_value.gr_mem = ["ehsconsole"]
            screens.install(run, d)
            run.assert_not_called()

    def test_rules_are_written_once(self):
        with tempfile.TemporaryDirectory() as d:
            run = mock.Mock(return_value=True)
            self.assertTrue(screens.rules(to=f"{d}/x.rules", run=run))
            self.assertFalse(screens.rules(to=f"{d}/x.rules", run=run))

    def test_the_text_console_goes_to_the_other_screen(self):
        spec = importlib.util.spec_from_file_location("sc", ROOT / "packaging" / "ehs-screen-console.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        bar, wide = {"400", "1280"}, {"1920", "1080"}
        self.assertEqual([m.target({0: bar, 1: wide}), m.target({0: wide, 1: bar}), m.target({0: bar}), m.target({0: wide})],
                         [1, 0, None, None])

    def test_the_local_ai_sees_the_card_and_only_that(self):
        with_card, without = localai.unit_text(card=True), localai.unit_text(card=False)
        self.assertIn("PrivateDevices=yes", without)
        self.assertNotIn("PrivateDevices=yes", with_card)
        self.assertIn("DevicePolicy=closed", with_card)
        self.assertIn("DeviceAllow=/dev/nvidia0 rw", with_card)
        for u in (with_card, without):
            self.assertIn("IPAddressDeny=any", u)
            self.assertIn("\nProtectKernelTunables=yes", u)


class FirstStartTests(SimpleTestCase):
    def gpu(self, *cards):
        with tempfile.TemporaryDirectory() as d:
            for i, (vendor, kind, number) in enumerate(cards):
                p = Path(d, "bus/pci/devices", f"0000:0{i}:00.0")
                p.mkdir(parents=True)
                for name, v in (("vendor", vendor), ("class", kind), ("device", number)):
                    (p / name).write_text(v + "\n")
            return subprocess.run(["bash", str(ROOT / "packaging/ehs-gpu.sh"), "check"], env={**os.environ, "EHS_SYS": d},
                                  capture_output=True, text=True, timeout=20)

    def test_which_card(self):
        self.assertEqual(self.gpu(("0x8086", "0x030000", "0x1234")).returncode, 3)
        self.assertEqual(self.gpu(("0x10de", "0x040300", "0x10f0")).returncode, 3)     # only its sound part
        r = self.gpu(("0x8086", "0x030000", "0x1234"), ("0x10de", "0x030200", "0x2d04"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("2d04", r.stdout)

    def test_the_steps_are_the_same_in_script_and_picture(self):
        import re
        sh = (ROOT / "packaging/iso/ehs-iso-firstboot.sh").read_text()
        painter = (ROOT / "packaging/iso/ehs-first-screen.py").read_text()
        shown = re.findall(r'^\s*(?:if .*then |else )?show "([^"]+)" (\w+) ', sh, re.M)
        self.assertGreater(len(shown), 8)
        for step, tone in shown:
            self.assertIn(f'"{step}"', painter)
            self.assertIn(tone, ("green", "amber", "red", "done"))

    def test_the_painter_needs_no_django(self):
        r = subprocess.run(["python3", "-c", "import sys; sys.path.insert(0, sys.argv[1]);"
                            "sys.modules['django'] = None; from apps.monitoring.frontscreen import big, glass", str(ROOT)],
                           capture_output=True, text=True, timeout=30)
        if "No module named 'PIL'" in r.stderr:
            self.skipTest("this python3 has no Pillow")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_iso_brings_what_the_picture_needs(self):
        self.assertIn("python3-pil", (ROOT / "packaging/iso/preseed.cfg").read_text())
        from PIL import Image
        with Image.open(ROOT / "packaging/iso/splash.png") as im:
            self.assertEqual(im.size, (640, 480))
