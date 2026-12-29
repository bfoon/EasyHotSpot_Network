"""The monitor on the box: pictures on the Linux console, and the keys of its keyboard. No Django in here, because the
installer's first start uses it too, before EasyHotSpot is there.

The console stays an ordinary text console underneath (no graphics mode is switched on): Alt+F2 keeps working, a
program that ends badly never leaves a dead screen, and text simply appears again when the picture goes.
"""
import fcntl
import mmap
import os
import re
import select
import struct
import termios
import tty

VAR, FIX, CON2FB = 0x4600, 0x4602, 0x460F      # FBIOGET_VSCREENINFO, FBIOGET_FSCREENINFO, FBIOGET_CON2FBMAP
BAR = {400, 1280}                              # the front screen of the Box Pro: never drawn on from here
SMALLEST = (800, 600)


class NoGlass(Exception):
    """There is no picture to be had here (SSH, a text-only card, no permission): use text."""


def shown_tty():
    """The console that is on the monitor now, 'tty1'. Empty when Linux does not say."""
    try:
        with open("/sys/class/tty/tty0/active") as f:
            return f.read().strip()
    except OSError:
        return ""


def fb_of(number):
    """/dev/fbN that shows console `number` (a box with two graphics cards has two)."""
    path = os.environ.get("EHS_CONSOLE_FB")
    if path:
        return path
    n = 0
    for p in ("/dev/fb0", "/dev/fb1", "/dev/fb2"):
        try:
            with open(p, "rb", buffering=0) as f:
                n = struct.unpack("II", fcntl.ioctl(f, CON2FB, struct.pack("II", number, 0)))[1]
            break
        except OSError:
            continue
    else:
        raise NoGlass("no framebuffer")
    if n > 31:
        raise NoGlass("this console has no framebuffer")
    return f"/dev/fb{n}"


class Glass:
    """One console's picture. Opened again for every full picture: graphics drivers replace each other while the box
    starts, and a monitor can be plugged in later."""

    def __init__(self, tty_name="tty1"):
        m = re.fullmatch(r"(?:/dev/)?(tty(\d+))", tty_name or "")
        if not m:
            raise NoGlass("not the box's own screen")
        self.name, self.number = m[1], int(m[2])
        self.map = self.f = None
        self.open()

    def open(self):
        self.close()
        path = fb_of(self.number)
        try:
            self.f = open(path, "r+b", buffering=0)
            v, x = fcntl.ioctl(self.f, VAR, bytes(160)), fcntl.ioctl(self.f, FIX, bytes(80))
        except OSError as e:
            self.close()
            raise NoGlass(f"{path}: {e}") from None
        self.w, self.h, _, _, xo, yo, self.bits = struct.unpack_from("7I", v)
        self.stride, size = struct.unpack_from("I", x, 48)[0], struct.unpack_from("I", x, 24)[0]
        if {self.w, self.h} == BAR:
            self.close()
            raise NoGlass("only the front screen is here")
        if self.w < SMALLEST[0] or self.h < SMALLEST[1] or self.bits not in (16, 32):
            self.close()
            raise NoGlass(f"{self.w} x {self.h}, {self.bits} bits")
        self.start = yo * self.stride + xo * self.bits // 8
        need = self.start + self.h * self.stride
        try:
            self.map = mmap.mmap(self.f.fileno(), max(size, need) if size else need)
        except (OSError, ValueError) as e:
            self.close()
            raise NoGlass(f"{path}: {e}") from None

    @property
    def size(self):
        return self.w, self.h

    def on_show(self):
        """False while another console (Alt+F2) is on the monitor: then nothing may be drawn."""
        return shown_tty() in ("", self.name)

    def put(self, im, x=0, y=0):
        """A picture, or a part of one, at x, y."""
        if self.map is None or not self.on_show():
            return False
        w, h = min(im.width, self.w - x), min(im.height, self.h - y)
        if (w, h) != im.size:
            im = im.crop((0, 0, w, h))
        b = self.bits // 8
        raw, line = im.tobytes("raw", "BGRX" if b == 4 else "BGR;16"), w * b
        at = self.start + y * self.stride + x * b
        if line == self.stride:
            self.map[at:at + len(raw)] = raw
        else:
            for r in range(h):
                self.map[at + r * self.stride:at + r * self.stride + line] = raw[r * line:(r + 1) * line]
        return True

    def wipe(self, colour=(6, 20, 14)):
        """Text comes next: also the margins the text console itself never cleans."""
        if self.map is not None:
            from PIL import Image
            self.put(Image.new("RGB", (self.w, self.h), colour))

    def close(self):
        for a in ("map", "f"):
            o = getattr(self, a, None)
            setattr(self, a, None)
            if o is not None:
                o.close()


# ------------------------------------------------------------------ the keyboard
NAMED = {"\r": "enter", "\n": "enter", "\t": "tab", "\x7f": "back", "\x08": "back", "\x1b": "esc", "\x15": "wipe",
         "\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left", "\x1bOA": "up", "\x1bOB": "down",
         "\x1bOC": "right", "\x1bOD": "left", "\x1b[H": "home", "\x1b[1~": "home", "\x1b[F": "end", "\x1b[4~": "end",
         "\x1b[Z": "tab"}
SEQ = re.compile(r"\x1b(?:\[\[?[0-9;]*[A-Za-z~]|O[A-Za-z])|[^\x1b]|\x1b", re.S)


def split(text):
    """What was typed, as a list of names ('enter', 'up') and letters. Keys nobody knows here are left out."""
    out = []
    for s in SEQ.findall(text):
        if s in NAMED:
            out.append(NAMED[s])
        elif len(s) == 1 and s.isprintable():
            out.append(s)
    return out


class Keys:
    """The keyboard, key by key: no echo, and no Ctrl+C, Ctrl+Z or Ctrl+\\ way out."""

    def __init__(self, fd=0):
        self.fd, self.old, self.left = fd, None, []

    def __enter__(self):
        self.old = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd, termios.TCSAFLUSH)
        t = termios.tcgetattr(self.fd)
        t[0] &= ~(termios.IXON | termios.ICRNL)
        t[3] &= ~termios.ISIG
        termios.tcsetattr(self.fd, termios.TCSANOW, t)
        return self

    def __exit__(self, *a):
        termios.tcsetattr(self.fd, termios.TCSAFLUSH, self.old)

    def get(self, wait=0.2):
        """The next key, or None when nobody pressed one within `wait` seconds."""
        if self.left:
            return self.left.pop(0)
        if not select.select([self.fd], [], [], wait)[0]:
            return None
        data = os.read(self.fd, 256)
        if not data:
            raise EOFError
        if data.endswith(b"\x1b") and select.select([self.fd], [], [], 0.05)[0]:
            data += os.read(self.fd, 64)       # an arrow key that came in two parts
        self.left = split(data.decode("utf-8", "ignore"))
        return self.left.pop(0) if self.left else ""
