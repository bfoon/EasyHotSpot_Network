"""The console in pictures: Easy and the state of the box on the monitor, the lock, and the menu.

Only what it looks like and which key does what. Who may unlock stays with console_guard, and what a choice does stays
with console.py: the same functions run behind the text menu. NoGlass (no picture here, or it went away) sends the
caller to the text screens.
"""
import re
import time

from django.db import close_old_connections
from django.utils import timezone

from apps.monitoring.frontscreen import big, facts
from apps.monitoring.frontscreen.glass import Glass, Keys, NoGlass

AWAY = 30                                      # nobody types at the lock for this long: back to the status
SAY_TROUBLE = 45                               # the database is away longer than a normal start

# where each choice stands and its short name; the long one is in console.OPTIONS
GROUPS = [
    ("Look", ["1", "6", "8", "14", "16", "22", "17", "19"]),
    ("Network", ["2", "20", "21", "26", "7", "10", "15", "3", "4"]),
    ("The box", ["18", "9", "24", "23", "25", "5", "P", "11", "12", "13"]),
]
SHORT = {
    "1": "Status", "6": "Who is online", "8": "Network map", "14": "Internet check", "16": "Security",
    "22": "Box health", "17": "Ask Easy", "19": "Help", "2": "Quick setup", "20": "Address of the box",
    "21": "DHCP and DNS", "7": "Network doctor", "10": "Remote admin page", "26": "Open from anywhere", "15": "MikroTik terminal",
    "3": "Apply settings", "4": "Undo last settings", "18": "Update", "9": "Make a backup", "24": "Repair the admin page",
    "23": "Restart the hotspot", "25": "Only this console", "5": "Reset admin password", "P": "Console PIN",
    "11": "Command shell", "12": "Restart the box", "13": "Switch the box off",
}


def groups(options):
    """GROUPS, and any choice a later version adds without a place here joins the last column."""
    known = {k for _, i in GROUPS for k in i}
    keys = [o[0] for o in options]
    out = [(n, [k for k in i if k in keys or k == "P"]) for n, i in GROUPS]
    out[-1] = (out[-1][0], out[-1][1] + [k for k in keys if k not in known])
    return out


def labels(options):
    out = {k: (SHORT.get(k, text), text) for k, text, *_ in options}
    out["P"] = (SHORT["P"], "Set or change the console PIN, and make a recovery key")
    return out


def tty_name():
    import os
    import sys
    try:
        return os.ttyname(sys.stdin.fileno())
    except (OSError, ValueError):
        return ""


def glass():
    """The monitor this console is on. Raises NoGlass over SSH and where there is no framebuffer."""
    return Glass(tty_name())


class Reader:
    """The facts for the picture, read every few seconds."""

    def __init__(self):
        self.machine, self.ports, self.f, self.since = facts.Machine(), (), None, None

    def read(self):
        t = timezone.localtime()
        f = {"machine": self.machine.read(self.ports), "box": None, "name": facts.hostname(),
             "clock": t.strftime("%H:%M"), "date": t.strftime("%a %d %b"), "night": t.hour >= 23 or t.hour < 6,
             "error": None}
        try:
            f["box"] = facts.box()
            self.ports, self.since = tuple(i["port"] for i in f["box"]["internet"]["lines"]), None
        except Exception as e:  # noqa: BLE001 - the database is starting: the picture says so
            f["error"], self.since = e, self.since or time.monotonic()
        self.f = f
        return f

    @property
    def trouble(self):
        return bool(self.since and time.monotonic() - self.since > SAY_TROUBLE)


# The box's own colours for the text pages too: the 16 colours of the Linux console (0 is the background)
PALETTE = {"0": "06140e", "1": "ff6256", "2": "38e08e", "3": "ffb838", "4": "68b2ff", "7": "f0faf4", "8": "96b8a8",
           "9": "ff6256", "A": "38e08e", "B": "ffb838", "C": "68b2ff", "F": "ffffff"}


def _quiet(on):
    """The text cursor under the picture; and back to text, in the box's colours."""
    import sys
    if not on:
        sys.stdout.write("".join(f"\033]P{n}{c}" for n, c in PALETTE.items()))
    sys.stdout.write("\033[?25l\033[2J\033[H" if on else "\033[0m\033[2J\033[H\033[?25h")
    sys.stdout.flush()


def strip(text):
    return re.sub(r"\033\[[0-9;?]*[A-Za-z]", "", text)


class Pictures:
    """The monitor and the keyboard while pictures are on: `with Pictures() as p`."""

    def __enter__(self):
        self.g = glass()
        self.keys = Keys(0)
        self.keys.__enter__()
        _quiet(True)
        self.show = big.Show(self.g)
        return self

    def __exit__(self, *a):
        self.g.wipe()
        self.g.close()
        self.keys.__exit__(None, None, None)
        _quiet(False)

    def page(self, draw, face, dim=1.0):
        """draw(size) gives (picture, Easy's spot). The monitor is looked up again each time (see Glass)."""
        self.g.open()
        im, spot = draw(self.g.size)
        self.show.page(im, spot, face, dim)

    def key(self):
        """The next key, while Easy keeps breathing. None: nothing pressed."""
        k = self.keys.get(self.show.wait())
        if k is None:
            self.show.step()
        return k


def new_key():
    """The key of a new box (gate.py), "" when it is set up."""
    try:
        from apps.core import gate
        return gate.state().get("code", "") if gate.is_open() else ""
    except Exception:                                           # noqa: BLE001 — the screen never goes dark for this
        return ""


# ------------------------------------------------------------------ locked: the status, and the way in
def lock_screen(web, trouble_text, missing_table, reason=""):
    """Shows the box's state until somebody unlocks. Gives how ("PIN", "admin login boss")."""
    from apps.core.services import console_guard as cg
    r, said = Reader(), f"Locked: {reason}." if reason else ""
    with Pictures() as p:
        while True:
            f = r.f
            if f is None or p.show.due():
                close_old_connections()
                f = r.read()
                v = facts.verdict(f)
                why = " ".join(strip(trouble_text(f["error"])).split()) if r.trouble else ""
                key = new_key() if f["box"] is not None else ""
                if key:
                    v = {**v, "head": key, "tone": "green", "why": "I am new here. Open my address and type this key."}
                p.page(lambda s, f=f, v=v, why=why: big.status(s, f, v, web(), why), big.face(v, f["night"]),
                       .45 if f["night"] and v["tone"] != "red" else 1.0)
            k = p.key()
            if k in (None, "", "esc"):
                continue
            if f["error"] is not None and missing_table(f["error"]):
                raise NoGlass("an update waits for its database step")          # the text screen knows what to do
            if f["box"] is None:
                continue                       # no database, nobody can be checked
            how = _unlock(p, r, cg, said, k if len(k) == 1 and k.isdigit() else "")
            said = ""
            if how:
                return how
            r.f = None


def _unlock(p, r, cg, message="", typed=""):
    g = cg.guard()
    has_pin = bool(g.pin_hash or g.recovery_hash)
    who, asked, last, dirty = (None if has_pin else ""), not has_pin, time.monotonic(), True
    if asked:
        typed = ""
    while True:
        wait = cg.wait_seconds()
        if dirty or p.show.due():
            f = dict(r.f, clock=timezone.localtime().strftime("%H:%M"))
            face = "worried" if message or wait else "think" if who == "" else "sleepy"
            name = None if not asked else (who or "")
            p.page(lambda s, f=f, n=name, t=typed, w=wait: big.unlock(s, f, t, n, message, w, has_pin), face)
            dirty = False
        k = p.key()
        if k is None:
            if time.monotonic() - last > (AWAY if not wait else max(AWAY, min(wait, 120))):
                return ""
            continue
        last, dirty = time.monotonic(), True
        if k == "esc":
            return ""
        if wait:
            continue
        if k == "tab" and has_pin:
            asked, who, typed, message = not asked, None if asked else "", "", ""
        elif k == "back":
            typed = typed[:-1]
        elif k == "wipe":
            typed = ""
        elif k == "enter":
            word, typed, message = typed, "", ""
            if not word.strip():
                continue
            if not asked and word.strip().lower() == "admin":
                asked, who = True, ""
                continue
            if asked and not who:
                who = word.strip()
                continue
            p.page(lambda s: big.unlock(s, r.f, "", who if asked else None, busy=True, has_pin=has_pin), "sleepy")
            ok, how, message = cg.try_unlock(**({"username": who, "password": word} if asked else {"secret": word.strip()}))
            if ok:
                return how
            if asked:
                who = ""
        elif len(k) == 1 and len(typed) < 128:
            typed, message = typed + k, ""


# ------------------------------------------------------------------ the menu
def choose(options, at="1", who="", idle=3):
    """Shows the menu until something is chosen: a key of OPTIONS, "P" or "L"."""
    gr, lb = groups(options), labels(options)
    if at not in lb:
        at = gr[0][1][0]
    typed, typed_at, dirty = "", 0, True
    with Pictures() as p:
        while True:
            now = time.monotonic()
            if typed and now - typed_at > 4:   # half a number, then nothing
                typed, dirty = "", True
            if dirty or now - p.show.at > 20:
                t = timezone.localtime()
                f = {"name": facts.hostname(), "clock": t.strftime("%H:%M"), "date": t.strftime("%a %d %b")}
                p.page(lambda s, f=f, a=at, n=typed: big.menu(s, f, gr, lb, a, n, "", who, idle), "happy")
                dirty = False
            k = p.key()
            if not k:
                continue
            dirty = True
            if k in ("up", "down", "left", "right", "home", "end"):
                at, typed = big.move(gr, at, k), ""
            elif k == "tab":
                at, typed = big.move(gr, at, "right"), ""
            elif k == "enter":
                return at
            elif k in ("esc", "back", "wipe"):
                typed = typed[:-1] if k == "back" else ""
            elif k.lower() == "l":
                return "L"
            elif k.lower() == "p":
                at, typed = "P", ""
            elif k.isdigit():
                # a number lights its choice at once; Enter opens it, so a slip never restarts a box
                typed, typed_at = (typed + k if typed + k in lb or any(x.startswith(typed + k) for x in lb) else k), now
                if typed in lb:
                    at = typed
