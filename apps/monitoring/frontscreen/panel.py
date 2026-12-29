"""The glass: finds the bar screen among the box's screens (Linux framebuffer) and puts pictures on it.

The panel is 400 x 1280, standing. It is the only one of that shape in the box, so it is found by its size: a monitor
on another plug, or the server's remote screen, is never drawn on.
"""
import fcntl
import glob
import os
import select
import struct
from pathlib import Path

VAR, FIX = 0x4600, 0x4602                      # FBIOGET_VSCREENINFO, FBIOGET_FSCREENINFO
SIDES = {400, 1280}


def find(root="/sys/class/graphics"):
    """/dev/fbN of the bar screen, or None."""
    if os.environ.get("EHS_SCREEN_FB"):
        return os.environ["EHS_SCREEN_FB"]
    for p in sorted(glob.glob(f"{root}/fb[0-9]*")):
        try:
            w, h = map(int, Path(p, "virtual_size").read_text().split(","))
        except (OSError, ValueError):
            continue
        if {w, h} == SIDES:
            return f"/dev/{Path(p).name}"
    return None


class Panel:
    def __init__(self, path, turn=90, shape=None):
        self.f = open(path, "r+b", buffering=0)
        self.turn = turn
        self.w, self.h, self.bits, self.stride = shape or self._ask()
        if self.bits not in (16, 32):
            raise OSError(f"a screen with {self.bits} bits a point is not known here")

    def _ask(self):
        v = fcntl.ioctl(self.f, VAR, bytes(160))
        x = fcntl.ioctl(self.f, FIX, bytes(80))
        w, h = struct.unpack_from("II", v, 0)
        return w, h, struct.unpack_from("I", v, 24)[0], struct.unpack_from("I", x, 48)[0]

    def show(self, im):
        if self.h > self.w:
            im = im.rotate(self.turn, expand=True)
        if im.size != (self.w, self.h):
            im = im.resize((self.w, self.h))
        if self.bits == 32:
            raw, line = im.tobytes("raw", "BGRX"), self.w * 4
        else:
            raw, line = im.tobytes("raw", "BGR;16"), self.w * 2
        if self.stride != line:                # some cards want every row padded
            pad = bytes(self.stride - line)
            raw = b"".join(raw[i:i + line] + pad for i in range(0, len(raw), line))
        self.f.seek(0)
        view = memoryview(raw)
        while view:                            # a raw write may take only a part
            view = view[self.f.write(view):]

    def close(self):
        self.f.close()


class Touch:
    """A tap on the glass turns the page. Nothing on the box can be changed from the front."""
    EVENT = struct.Struct("llHHi")

    def __init__(self, path=None):
        self.fd = None
        path = path or os.environ.get("EHS_SCREEN_TOUCH", "/dev/input/ehs-screen")
        try:
            self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            pass                               # the kind without touch: the pages turn by themselves

    def tapped(self, wait=0.0):
        """Waits up to `wait` seconds; True when a finger came down."""
        if self.fd is None:
            select.select([], [], [], wait)
            return False
        if not select.select([self.fd], [], [], wait)[0]:
            return False
        try:
            data = os.read(self.fd, self.EVENT.size * 64)
        except BlockingIOError:
            return False
        except OSError:                        # unplugged
            os.close(self.fd)
            self.fd = None
            return False
        whole = len(data) - len(data) % self.EVENT.size
        return any(t == 1 and c == 0x14A and v == 1 for _, _, t, c, v in self.EVENT.iter_unpack(data[:whole]))
