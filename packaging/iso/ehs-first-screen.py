#!/usr/bin/python3
"""The first start of a new box, drawn on its monitor: Easy, what is done, what runs now, what he needs.

Runs with Debian's own python3 and python3-pil from the code the ISO carried, before EasyHotSpot is installed. It only
draws: ehs-iso-firstboot does the work and writes what it is doing into STATE (step, tone, headline, sentence: a line
each). While this program draws, DRAWN exists, and the script keeps its text off the screen."""
import datetime
import os
import re
import signal
import socket
import sys
import time

SRC = sys.argv[1] if len(sys.argv) > 1 else "/opt/easyhotspot-src"
CARD = "--card" in sys.argv
RUN = os.environ.get("EHS_FIRST_RUN", "/run/ehs-first")
STATE, DRAWN = f"{RUN}/state", f"{RUN}/drawn"
LOG = os.environ.get("EHS_FIRST_LOG", "/var/log/easyhotspot-iso-firstboot.log")
STEPS = ["Internet", "Programs for the box", "EasyHotSpot itself", "Database and your account", "Newest update",
         *(["Graphics card"] if CARD else []), "Ready"]
FACE = {"green": "think", "amber": "worried", "red": "worried", "done": "happy"}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[^\x20-\x7eÀ-ɏ–—…·]")


class Log:
    """The last lines of the log, read as it grows."""

    def __init__(self):
        self.at, self.last, self.app = 0, [], False

    def read(self):
        try:
            with open(LOG, "rb") as f:
                f.seek(0, 2)
                if f.tell() - self.at > 200_000:
                    self.at = f.tell() - 200_000
                f.seek(self.at)
                new = f.read()
                self.at = f.tell()
        except OSError:
            return self.last
        lines = [ANSI.sub("", x.split("\r")[-1]).strip() for x in new.decode("utf-8", "ignore").splitlines()]
        self.app = self.app or any("Installing application to" in x for x in lines)
        self.last = [*self.last, *(x for x in lines if x)][-3:]
        return self.last


def state():
    try:
        with open(STATE, encoding="utf-8") as f:
            a = [*f.read().splitlines(), "", "", "", ""]
        return a[0], a[1] or "green", a[2], a[3]
    except OSError:
        return "Internet", "green", "Hello", "I am waking up for the first time."


def say(text):
    try:
        with open("/dev/tty1", "w") as f:
            f.write(text)
    except OSError:
        pass


def main():
    sys.path.insert(0, SRC)
    from apps.monitoring.frontscreen import big
    from apps.monitoring.frontscreen.glass import Glass, NoGlass
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    log, glass, show, was, since = Log(), None, None, None, time.monotonic()
    try:
        while True:
            try:
                if glass is None:
                    glass = Glass("tty1")
                    show = big.Show(glass)
                    say("\033[?25l\033[2J")
                    open(DRAWN, "w").close()
                now = state()
                if now[:1] != (was or now)[:1]:
                    since = time.monotonic()
                if show.due() or now != was:
                    was, last = now, log.read()
                    step = STEPS.index(now[0]) if now[0] in STEPS else 0
                    if step == 1 and log.app:
                        step = 2
                    tone = now[1]
                    t = datetime.datetime.now()
                    f = {"name": socket.gethostname().split(".")[0], "clock": t.strftime("%H:%M"), "date": t.strftime("%a %d %b")}
                    glass.open()
                    im, spot = big.installing(glass.size, f, STEPS, step + (tone == "done"), now[2], now[3],
                                              [] if tone == "done" else last, "green" if tone == "done" else tone,
                                              0 if tone == "done" else time.monotonic() - since)
                    show.page(im, spot, FACE.get(tone, "think"))
                else:
                    show.step()
                time.sleep(show.wait())
            except NoGlass:                    # the graphics driver is not there yet, or there is none: text, and look again
                glass = None
                if os.path.exists(DRAWN):
                    os.remove(DRAWN)
                    say("\033[?25h")
                time.sleep(3)
    finally:
        if os.path.exists(DRAWN):
            os.remove(DRAWN)
        if glass:
            glass.wipe((0, 0, 0))
            say("\033[2J\033[H\033[?25h")


if __name__ == "__main__":
    main()
