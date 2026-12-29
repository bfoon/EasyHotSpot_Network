"""ehs-screen: the status screen on the front of the EasyHotSpot Box Pro.

    python manage.py ehs_screen                      run (the service does this)
    python manage.py ehs_screen --preview pictures --monitor        the same for the monitor: status, lock, menu, installer
    python manage.py ehs_screen --preview pictures   save every page as a picture with made-up numbers: works on any PC
"""
import logging
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.monitoring.frontscreen import draw, facts, panel

log = logging.getLogger("ehs.screen")
READ, PAGE, AFTER_TAP, FPS = 2, 12, 40, 8       # seconds, seconds, seconds, pictures a second


def pages(verdict, box):
    """Which pages take turns. When something is wrong, only the page that says so."""
    return draw.PAGES if box and verdict["tone"] in ("green", "blue") and box["updates"]["state"] != "installing" else ("home",)


class Command(BaseCommand):
    help = "Shows how the box is doing on its front screen (400 x 1280 bar panel)."

    def add_arguments(self, p):
        p.add_argument("--preview", metavar="FOLDER", help="Save the pages as pictures with made-up numbers, and stop")
        p.add_argument("--monitor", action="store_true", help="With --preview: the pictures of the box's monitor")
        p.add_argument("--turn", type=int, default=90, choices=(90, 270), help="270 when the picture is upside down")
        p.add_argument("--once", action="store_true", help="Draw one real picture and stop")

    def handle(self, *a, **o):
        if o["preview"]:
            return (self.monitor if o["monitor"] else self.preview)(Path(o["preview"]))
        machine, ports, at, tick, no, since = facts.Machine(), (), 0, 0, 0, time.monotonic()
        glass, touch, hold, said, im, v, f, blink = None, panel.Touch(), 0, None, None, None, None, draw.Blink()
        while True:
            now = time.monotonic()
            if im is None or now - at >= READ:
                if not o["once"]:
                    close_old_connections()    # a restarted database gets a new line
                at, f = now, self.read(machine, ports)
                ports = tuple(i["port"] for i in f["box"]["internet"]["lines"]) if f["box"] else ports
                v = facts.verdict(f)
                turns = pages(v, f["box"])
                if now - since > (AFTER_TAP if now < hold else PAGE):
                    no, since = no + 1, now
                im = draw.still(f, v, turns[no % len(turns)], len(turns) > 1)
            if glass is None:
                glass = self.open(o["turn"], said)
                said = bool(glass)
            lid = blink.lid
            if glass:
                try:
                    glass.show(draw.with_easy(im, v, tick, f["night"], lid))
                except (OSError, ValueError) as e:
                    log.warning("the front screen went away: %s", e)
                    glass.close()
                    glass = None
            if o["once"]:
                self.stdout.write(f"{'shown' if glass else 'no front screen found'}: {v['head']}")
                return
            if touch.tapped(blink.wait(1 / FPS) if glass else 5):
                no, since, hold, im = no + 1, now, now + AFTER_TAP, None
            tick += not lid                    # he holds his breath for a blink

    def read(self, machine, ports):
        t = timezone.localtime()
        f = {"machine": machine.read(ports), "box": None, "name": facts.hostname(), "clock": t.strftime("%H:%M"),
             "night": t.hour >= 23 or t.hour < 6}
        try:
            f["box"] = facts.box()
        except Exception as e:  # noqa: BLE001 - the database is starting or restarting: say "starting", try again
            log.warning("cannot read the state of the box: %s", e)
        return f

    def open(self, turn, said):
        path = panel.find()
        try:
            g = panel.Panel(path, turn) if path else None
        except OSError as e:
            g, path = None, f"{path}: {e}"
        if bool(g) != said:
            log.info("front screen %s", f"on {path}" if g else f"not found ({path or 'no 400 x 1280 panel'})")
        return g

    def preview(self, out):
        out.mkdir(parents=True, exist_ok=True)
        for name, kind, page in (("1 home", "well", "home"), ("2 power", "well", "power"), ("3 network", "well", "network"),
                                 ("4 no internet", "down", "home"), ("5 updating", "updating", "home"),
                                 ("6 not sure", "unknown", "home"), ("7 night", "night", "home"),
                                 ("8 no graphics card", "nogpu", "power"), ("9 starting", "starting", "home")):
            f = facts.demo(kind)
            v = facts.verdict(f)
            draw.picture(f, v, page, 3, len(pages(v, f["box"])) > 1).save(out / f"{name}.png")
        self.stdout.write(f"9 pictures in {out}")

    def monitor(self, out, size=(1920, 1080)):
        from apps.core import console, console_show
        from apps.monitoring.frontscreen import big
        out.mkdir(parents=True, exist_ok=True)
        f = {**facts.demo(), "date": "Tue 29 Dec"}
        gr, lb = console_show.groups(console.OPTIONS), console_show.labels(console.OPTIONS)
        shots = {}
        for name, kind in (("1 all is well", "well"), ("2 no internet", "down"), ("3 updating", "updating"), ("4 starting", "starting")):
            g = {**facts.demo(kind), "date": f["date"]}
            v = facts.verdict(g)
            shots[name] = (big.status(size, g, v, ("http://192.168.1.10/", "http://10.20.0.1/")), v["face"])
        shots["5 PIN"] = big.unlock(size, f, "12345"), "sleepy"
        shots["6 menu"] = big.menu(size, f, gr, lb, "18", who="PIN"), "happy"
        shots["7 installer"] = (big.installing(size, f, ["Internet", "Programs for the box", "EasyHotSpot itself",
                                "Database and your account", "Newest update", "Ready"], 1, "Making myself at home",
                                "I am fetching the programs I need. You can leave me alone.", since=380), "think")
        for name, ((im, spot), face) in shots.items():
            big.with_easy(im, spot, face, 3).save(out / f"monitor {name}.png")
        self.stdout.write(f"{len(shots)} pictures in {out}")
