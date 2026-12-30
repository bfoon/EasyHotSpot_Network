"""The front screen's picture for a whole monitor: the status, the lock, the menu and the installer's progress.

Everything is laid out on a 1280-wide sheet and drawn at the size of the monitor by `Pen`, so a 1024 x 768 office
monitor and a big television show the same design, sharp on both. No Django in here (see glass.py).
"""
import functools
import time

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from . import draw as D
from .draw import ART, BG, CARD, FRAMES, INK, LINE, SOFT, STATE, TONE, fit, font

DEEP = (4, 14, 10)
EASY_W, EASY_H = 560, 646                      # one picture of Easy in the big files


@functools.lru_cache(maxsize=256)
def _scaled(path, size):
    return ImageFont.truetype(path, size)


@functools.lru_cache(maxsize=16)
def easy(face, w):
    """Easy's pictures, w points wide."""
    s = Image.open(ART / f"easy-{face}-big.webp").convert("RGBA")
    h = round(EASY_H * w / EASY_W)
    return [s.crop((EASY_W * i, 0, EASY_W * (i + 1), EASY_H)).resize((w, h), Image.LANCZOS) for i in range(FRAMES)]


@functools.lru_cache(maxsize=16)
def eyes(face, w):
    """draw.eyes for Easy w points wide. Cut on whole points of the screen, so nothing shifts when he blinks."""
    shut = D.eyes(face, True)
    if not shut:
        return None
    x, y, *rows = shut
    k, (pw, ph) = EASY_W / w, rows[0][0].size
    x0, y0, x1, y1 = -int(-x // k), -int(-y // k), int((x + pw) // k), int((y + ph) // k)
    part = (x0 * k - x, y0 * k - y, x1 * k - x, y1 * k - y)
    return x0, y0, *([p.resize((x1 - x0, y1 - y0), Image.LANCZOS, box=part) for p in r] for r in rows)


def _easy(face, w, tick, lid):
    k = frame_of(tick)
    e, shut = easy(face, w)[k], eyes(face, w) if lid else None
    if shut:
        e = e.copy()
        e.paste(shut[1 + lid][k], shut[:2])
    return e


class Pen:
    """ImageDraw on the 1280 sheet: takes sheet measures, draws screen points."""

    def __init__(self, im, s, x0, y0):
        self.im, self.d, self.s, self.x0, self.y0 = im, ImageDraw.Draw(im), s, x0, y0

    def _f(self, f):
        return _scaled(f.path, max(8, round(f.size * self.s)))

    def _p(self, p):
        if isinstance(p[0], (tuple, list)):
            return [(self.x0 + x * self.s, self.y0 + y * self.s) for x, y in p]
        return tuple((self.y0 if i % 2 else self.x0) + v * self.s for i, v in enumerate(p))

    def text(self, xy, text, font, fill, anchor=None):
        self.d.text(self._p(xy), text, font=self._f(font), fill=fill, anchor=anchor)

    def textlength(self, text, font):
        return self._f(font).getlength(text) / self.s

    def rounded_rectangle(self, box, r, fill=None, outline=None, width=1):
        x0, y0, x1, y1 = self._p(box)
        r = min(r * self.s, (x1 - x0) / 2, (y1 - y0) / 2)
        self.d.rounded_rectangle((x0, y0, x1, y1), max(0, r), fill=fill, outline=outline,
                                 width=max(1, round(width * self.s)))

    def ellipse(self, box, fill=None):
        self.d.ellipse(self._p(box), fill=fill)

    def polygon(self, p, fill=None):
        self.d.polygon(self._p(p), fill=fill)

    def line(self, p, fill=None, width=1, joint=None):
        self.d.line(self._p(p), fill=fill, width=max(1, round(width * self.s)), joint=joint)


class Sheet:
    """An empty picture for a monitor of w x h points. `top` is the first and `bottom` the last line of the sheet."""

    def __init__(self, size):
        self.size, s = size, min(size[0] / 1280, size[1] / 720)
        self.s = s
        self.im = Image.new("RGB", size, BG)
        # a monitor that is not 16:9 gives the extra room to both sides, or above and below
        self.d = Pen(self.im, s, (size[0] - 1280 * s) / 2, (size[1] - 720 * s) / 2)
        self.left, self.top = -self.d.x0 / s, -self.d.y0 / s
        self.right, self.bottom = 1280 - self.left, 720 - self.top

    def spot(self, x, y, w):
        """Where Easy stands, w wide: (x, y, width) in screen points."""
        return round(self.d.x0 + x * self.s), round(self.d.y0 + y * self.s), round(w * self.s)


def _wrap(d, text, f, w, most=3):
    lines, cur = [], ""
    for word in str(text).split():
        t = f"{cur} {word}".strip()
        if cur and d.textlength(t, font=f) > w:
            lines.append(cur)
            cur = word
        else:
            cur = t
    lines.append(cur)
    if len(lines) > most:
        lines = [*lines[:most - 1], " ".join(lines[most - 1:])]
    return [fit(d, x, f, w) for x in lines]


def _keycap(d, x, y, key, text, tone=INK):
    """A key of the keyboard with what it does. Gives the place after it."""
    f, g = font(20, "SemiBold"), font(20)
    w = max(38, d.textlength(key, font=f) + 24)
    d.rounded_rectangle((x, y, x + w, y + 38), 9, fill=CARD, outline=LINE, width=2)
    d.text((x + w / 2, y + 18), key, font=f, fill=tone, anchor="mm")
    d.text((x + w + 12, y + 18), text, font=g, fill=SOFT, anchor="lm")
    return x + w + 12 + d.textlength(text, font=g) + 34


def _frame(sh, f, keys=()):
    """What every page has: whose box this is, the time, and the keys at the bottom."""
    d, y = sh.d, sh.top + 26
    d.text((40, y), "EasyHotSpot", font=font(30, "Bold"), fill=INK)
    x = 40 + d.textlength("EasyHotSpot", font=font(30, "Bold")) + 18
    d.text((x, y + 6), fit(d, f["name"], font(24), 420), font=font(24), fill=SOFT)
    d.text((1240, y), f["clock"], font=font(30, "Bold"), fill=INK, anchor="ra")
    if f.get("date"):
        d.text((1240 - d.textlength(f["clock"], font=font(30, "Bold")) - 18, y + 6), f["date"], font=font(24),
               fill=SOFT, anchor="ra")
    x, y = 40, sh.bottom - 60
    for key, text in keys:
        x = _keycap(d, x, y, key, text)
    return x


def _bubble(d, box, tail):
    """What Easy says. The tail points at him, at height `tail`."""
    x0, y0 = box[0], box[1]
    d.rounded_rectangle(box, 26, fill=CARD)
    d.polygon([(x0 + 2, tail - 16), (x0 - 24, tail + 12), (x0 + 2, tail + 18)], fill=CARD)
    return y0


@functools.lru_cache(maxsize=4)
def _qr(text):
    """The box's address for a phone's camera, one point a square. None without the qrcode program."""
    try:
        import qrcode
    except ImportError:
        return None
    q = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_L)
    q.add_data(text)
    q.make(fit=True)
    rows = q.get_matrix()
    im = Image.new("L", (len(rows), len(rows)), 255)
    im.putdata([0 if c else 255 for r in rows for c in r])
    return im


class Web(tuple):
    """The addresses for the screen: (address, for whom), and `far`: the one that opens from anywhere."""

    def __new__(cls, rows=(), far=""):
        me = super().__new__(cls, [r if isinstance(r, tuple) else (r, "") for r in rows])
        me.far = far
        return me


def _code(sh, text, x, y, side=92):
    """A code for the phone; gives the width it used."""
    q = _qr(text)
    if not q:
        return 0
    side = max(1, int(side * sh.s / q.width)) * q.width
    pad = round(8 * sh.s)
    px, py = round(sh.d.x0 + x * sh.s), round(sh.d.y0 + y * sh.s)
    sh.d.d.rounded_rectangle((px, py, px + side + 2 * pad, py + side + 2 * pad), pad, fill=(255, 255, 255))
    sh.im.paste(q.resize((side, side), Image.NEAREST).convert("RGB"), (px + pad, py + pad))
    return (side + 2 * pad) / sh.s + 18


def _whole(d, text, w, size, small=15):
    """The largest letters in which all of it fits: an address with its end cut off is a wrong address."""
    while size > small and d.textlength(text, font=font(size, "Bold")) > w:
        size -= 1
    return font(size, "Bold")


def _address(sh, web, x, y, w):
    """Where the web page opens: a code for the phone and the address in words, and the one from anywhere beside it."""
    d, web = sh.d, web if isinstance(web, Web) else Web(web)
    if web.far:
        half = w * .5
        fx, fw = x + half + 12, half - 12
        w = half - 12
        d.rounded_rectangle((fx - 12, y, fx - 10, y + 104), 1, fill=CARD)
        used = _code(sh, web.far, fx, y)
        fx, fw = fx + used, fw - used
        d.ellipse((fx, y + 13, fx + 12, y + 25), fill=TONE["green"])
        d.text((fx + 20, y + 4), "Open from anywhere", font=font(20), fill=SOFT)
        name, _, rest = web.far.split("://", 1)[-1].strip("/").partition(".")
        d.text((fx, y + 32), name, font=_whole(d, name, fw, 26), fill=INK)
        if rest:
            d.text((fx, y + 62), "." + rest, font=_whole(d, "." + rest, fw, 20, 12), fill=INK)
        d.text((fx, y + 86), "with your key", font=font(17), fill=SOFT)
    if not web:
        d.text((x, y + 34), "No network address yet", font=font(26, "SemiBold"), fill=SOFT)
        return
    url, whom = web[0]
    used = _code(sh, url, x, y)
    x, w = x + used, w - used
    d.text((x, y + 4), "Open the admin page", font=font(20), fill=SOFT)
    plain = url.split("://", 1)[-1].strip("/") if web.far else url
    d.text((x, y + 30), plain, font=_whole(d, plain, w, 28), fill=INK)
    lines = [t for t in (whom, "or  " + "   ".join(u for u, _ in web[1:3]) if len(web) > 1 else "") if t]
    for i, t in enumerate(lines):
        f = font(18 if not web.far else 16)
        d.text((x, y + 64 + i * 21), fit(d, t, f, w), font=f, fill=SOFT)


# ---------------------------------------------------------------- the pages. Each gives (picture, where Easy stands)
def status(size, f, v, web=(), trouble=""):
    """The box's own face: everything from the front screen at once."""
    sh = Sheet(size)
    d, b, m = sh.d, f.get("box"), f["machine"]
    _frame(sh, f, (("Enter", "Menu"),))
    mid = (sh.top + sh.bottom) / 2 - 360        # a tall monitor: the middle of it
    if b is None:
        d.text((560, mid + 250), v["head"], font=font(84, "Bold"), fill=TONE[v["tone"]])
        for i, t in enumerate(_wrap(d, trouble or v["why"], font(26), 640, 8)):
            d.text((560, mid + 360 + i * 36), t, font=font(26), fill=INK)
        return sh.im, sh.spot(70, mid + 100, 440)
    y = mid + 96
    _bubble(d, (430, y, 846, y + 150), y + 96)
    lines = _wrap(d, v["why"], font(24), 360, 2) if v["why"] else []
    hf = font(48, "Bold")
    while d.textlength(v["head"], font=hf) > 364 and hf.size > 30:
        hf = font(hf.size - 4, "Bold")
    hy = y + (150 - hf.size * 1.2 - 32 * len(lines)) / 2
    d.text((458, hy), v["head"], font=hf, fill=TONE[v["tone"]])
    for i, t in enumerate(lines):
        d.text((458, hy + hf.size * 1.25 + i * 30), t, font=font(24), fill=INK)
    net, up = b["internet"], b["updates"]
    small = ", ".join(f"{i['name']} {i['rtt']:.0f} ms" if i["rtt"] is not None and i["up"] else
                      f"{i['name']} {'down' if i['up'] is False else '?'}" for i in net["lines"][:3])
    D._pill(d, 430, y + 166, 416, STATE[net["state"]], net["text"], small)
    D._pill(d, 430, y + 252, 416, STATE[up["state"]], up["text"], up["small"])
    D._pill(d, 430, y + 338, 416, "green" if b["people"] else "blue",
            f"{b['people']} {'person' if b['people'] == 1 else 'people'} online", "")
    # the machine
    x, w, g = 896, 344, m["gpu"]
    d.text((x, y), f"Processor, {len(m['cores'])} cores", font=font(26, "SemiBold"), fill=INK)
    d.text((x + w, y), f"{m['cpu']:.0f} %", font=font(26), fill=SOFT, anchor="ra")
    D._cores(d, x, y + 42, w, 74, m["cores"])
    rows = [("Memory", m["mem"], f"{m['mem_gb']:.0f} of {m['mem_total']:.0f} GB", 85, 95),
            ("Disk", m["disk"], f"{D.size(m['disk_total'] - m['disk_gb'])} free", 88, 95)]
    if g:
        rows.insert(0, ("Graphics", g["load"], D._join(f"{g['load']:.0f} %" if g["load"] is not None else "",
                                                       D._deg(g["temp"])), 101, 102))
    elif m["cpu_temp"]:
        rows.insert(0, ("Heat", m["cpu_temp"], D._deg(m["cpu_temp"]), 85, 92))
    step = 68 if len(rows) == 3 else 92
    for i, r in enumerate(rows):
        D._meter(d, x, y + 140 + i * step, w, *r)
    # the traffic, with both ways in one picture
    gy = y + 140 + 3 * 68 + 4
    d.rounded_rectangle((x, gy, x + w, gy + 64), 12, fill=CARD)
    top = max([10e6, *m["down"], *m["up"]]) * 1.05
    D._graph(d, x + 4, gy + 6, w - 8, 54, m["down"], top, TONE["green"])
    if len(m["up"]) > 1:
        n = len(m["up"])
        d.line([(x + 4 + (w - 8) * i / (n - 1), gy + 60 - 54 * min(1, u / top)) for i, u in enumerate(m["up"])],
               fill=TONE["blue"], width=2, joint="curve")
    ty = gy + 72
    d.ellipse((x, ty + 8, x + 12, ty + 20), fill=TONE["green"])
    d.text((x + 20, ty), "in " + (D.rate(m["down"][-1]) if m["down"] else "?"), font=font(20), fill=SOFT)
    d.text((x + w, ty), "out " + (D.rate(m["up"][-1]) if m["up"] else "?"), font=font(20), fill=SOFT, anchor="ra")
    tw = d.textlength("out " + (D.rate(m["up"][-1]) if m["up"] else "?"), font=font(20))
    d.ellipse((x + w - tw - 20, ty + 8, x + w - tw - 8, ty + 20), fill=TONE["blue"])
    _address(sh, web, 430, y + 452, 810)
    return sh.im, sh.spot(24, y - 8, 384)


def unlock(size, f, typed="", who=None, message="", wait=0, has_pin=True, busy=False):
    """The lock. `who`: the admin name when somebody signs in that way ('' while it is typed, None for the PIN)."""
    sh = Sheet(size)
    d = sh.d
    mid = (sh.top + sh.bottom) / 2 - 360
    keys = [("Enter", "OK"), ("Esc", "Back")]
    if has_pin:
        keys.append(("Tab", "Use the PIN" if who is not None else "Sign in as an admin"))
    _frame(sh, f, keys)
    x, y, w = 560, mid + 190, 620
    head = "Is that you?" if who is None else "Who is there?" if who == "" else f"Hello {who}"
    d.text((x, y), fit(d, head, font(64, "Bold"), w), font=font(64, "Bold"), fill=INK)
    hint = ("Type your console PIN. I am not looking." if who is None else
            "Type your admin username." if who == "" else "Now your password. I am not looking.")
    if wait:
        hint = "Too many wrong tries. I open again in " + (f"{wait} seconds." if wait < 100 else f"{round(wait / 60)} minutes.")
    d.text((x, y + 88), hint, font=font(26), fill=TONE["amber"] if wait else SOFT)
    d.rounded_rectangle((x, y + 142, x + w, y + 226), 20, fill=DEEP, outline=TONE["amber"] if wait or message else TONE["green"], width=3)
    if busy:
        d.text((x + 28, y + 184), "One moment", font=font(28), fill=SOFT, anchor="lm")
    elif wait:
        pass
    elif who == "":
        d.text((x + 28, y + 184), fit(d, typed + "|", font(32, "SemiBold"), w - 56), font=font(32, "SemiBold"), fill=INK, anchor="lm")
    else:
        step = min(38, (w - 70) / max(1, len(typed) + 1))
        for i in range(len(typed)):
            cx = x + 42 + i * step
            r = min(10, step * .32)
            d.ellipse((cx - r, y + 184 - r, cx + r, y + 184 + r), fill=INK)
        cx = x + 42 + len(typed) * step
        d.rounded_rectangle((cx - 1.5, y + 164, cx + 1.5, y + 204), 1, fill=TONE["green"])
    if message:
        d.text((x, y + 244), fit(d, message, font(26, "SemiBold"), w), font=font(26, "SemiBold"), fill=TONE["amber"])
    elif who is None and not wait:
        d.text((x, y + 244), "The recovery key works here too.", font=font(22), fill=SOFT)
    return sh.im, sh.spot(70, mid + 110, 430)


def _rows(groups):
    return [(g, i, k) for g, (_, items) in enumerate(groups) for i, k in enumerate(items)]


def menu(size, f, groups, labels, at, typed="", says="", who="", idle=3):
    """Every choice at once. groups: [(name, [key…])], labels: {key: (short, long)}, at: the key that is lit."""
    sh = Sheet(size)
    d = sh.d
    mid = (sh.top + sh.bottom) / 2 - 360
    x = _frame(sh, f, (("Arrows", "Choose"), ("Enter", "Open"), ("L", "Lock")))
    d.text((1240, sh.bottom - 42), fit(d, f"Unlocked with {who}. Locks after {idle} quiet minutes." if who else "", font(18), 1230 - x),
           font=font(18), fill=SOFT, anchor="rm")
    # Easy says what the lit choice does
    _easy_y = mid + 336
    d.rounded_rectangle((40, mid + 100, 300, _easy_y - 10), 24, fill=CARD)
    d.polygon([(150, _easy_y - 12), (176, _easy_y + 14), (190, _easy_y - 12)], fill=CARD)
    if typed:
        d.text((60, mid + 118), "Number " + typed, font=font(30, "Bold"), fill=TONE["green"])
    else:
        d.text((60, mid + 118), fit(d, says or "What shall we do?", font(24, "Bold"), 224), font=font(24, "Bold"), fill=TONE["green"])
    for i, t in enumerate(_wrap(d, labels[at][1], font(21), 222, 5)):
        d.text((60, mid + 160 + i * 28), t, font=font(21), fill=INK)
    cw, gap, most = 292, 16, max(len(i) for _, i in groups)
    rh = min(52, 480 / most)
    for c, (name, items) in enumerate(groups):
        x = 332 + c * (cw + gap)
        d.text((x + 12, mid + 92), name, font=font(24, "Bold"), fill=SOFT)
        for i, k in enumerate(items):
            y, lit = mid + 132 + i * rh, k == at
            if lit:
                d.rounded_rectangle((x, y, x + cw, y + rh - 5), 12, fill=TONE["green"])
            num = font(20, "SemiBold")
            d.text((x + 38, y + rh / 2 - 3), k, font=num, fill=BG if lit else TONE["green"], anchor="rm")
            tf = font(22, "SemiBold" if lit else "Medium")
            d.text((x + 52, y + rh / 2 - 3), fit(d, labels[k][0], tf, cw - 56), font=tf, fill=BG if lit else INK, anchor="lm")
    return sh.im, sh.spot(52, _easy_y, 236)


def move(groups, at, key):
    """The choice an arrow key goes to from `at`."""
    where = next(((g, i) for g, i, k in _rows(groups) if k == at), (0, 0))
    g, i = where
    col = groups[g][1]
    if key in ("up", "down"):
        return col[(i + (1 if key == "down" else -1)) % len(col)]
    if key == "home":
        return col[0]
    if key == "end":
        return col[-1]
    g = (g + (1 if key == "right" else -1)) % len(groups)
    return groups[g][1][min(i, len(groups[g][1]) - 1)]


def installing(size, f, steps, now, head, why, last=(), tone="green", since=0):
    """The first start. steps: names; now: the number of the running one; last: the last lines of the log."""
    sh = Sheet(size)
    d = sh.d
    mid = (sh.top + sh.bottom) / 2 - 360
    _frame(sh, f)
    x, w = 520, 720
    hf = font(56, "Bold")
    d.text((x, mid + 100), fit(d, head, hf, w), font=hf, fill=TONE[tone])
    for i, t in enumerate(_wrap(d, why, font(26), w, 3)):
        d.text((x, mid + 176 + i * 34), t, font=font(26), fill=INK)
    y0 = mid + 296
    for i, name in enumerate(steps):
        y = y0 + i * 46
        done, run = i < now, i == now
        c = TONE["green"] if done else TONE[tone] if run else LINE
        d.ellipse((x, y, x + 28, y + 28), fill=c)
        if done:
            d.line([(x + 7, y + 14), (x + 12, y + 20), (x + 21, y + 8)], fill=BG, width=3, joint="curve")
        elif run:
            d.ellipse((x + 8, y + 8, x + 20, y + 20), fill=BG)
        d.text((x + 46, y + 14), name, font=font(26, "SemiBold" if run else "Medium"),
               fill=INK if run else SOFT if done else tuple((a + b) // 2 for a, b in zip(SOFT, LINE, strict=True)), anchor="lm")
        if run and since:
            t = int(since)
            d.text((x + w, y + 14), f"{t // 60} min" if t >= 60 else f"{t} s", font=font(24), fill=SOFT, anchor="rm")
    ly = sh.bottom - 84
    for i, t in enumerate(list(last)[-3:]):
        d.text((40, ly + i * 24), fit(d, t, font(17), 1200), font=font(17), fill=SOFT)
    return sh.im, sh.spot(50, mid + 110, 420)


# ---------------------------------------------------------------- Easy
def face(v, night=False):
    return "sleepy" if night and v["tone"] in ("green", "blue") and v["face"] == "happy" else v["face"]


def frame_of(tick):
    n = 2 * FRAMES - 2
    k = tick % n
    return k if k < FRAMES else n - k


def with_easy(im, spot, face, tick=0, dim=1.0, lid=0):
    """The whole picture with Easy in his place."""
    out = im.copy()
    e = _easy(face, spot[2], tick, lid)
    out.paste(e, spot[:2], e)
    return ImageEnhance.Brightness(out).enhance(dim) if dim < 1 else out


def only_easy(im, spot, face, tick=0, dim=1.0, lid=0):
    """Only the piece where Easy stands, for the moments between two whole pictures: (piece, x, y)."""
    x, y, w = spot
    e = _easy(face, w, tick, lid)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(im.width, x + e.width), min(im.height, y + e.height)
    out = im.crop((x0, y0, x1, y1))
    out.paste(e, (x - x0, y - y0), e)
    return (ImageEnhance.Brightness(out).enhance(dim) if dim < 1 else out), x0, y0


class Show:
    """Puts pages on a Glass: a whole picture when something changed, only Easy in between."""

    FPS = 5                                    # he breathes slowly; only a blink needs more

    def __init__(self, glass, every=None):
        self.blink = D.Blink()
        self.g, self.tick, self.at = glass, 0, 0
        self.every = every or (2 if glass.w * glass.h < 2.6e6 else 5)      # a 4K picture costs a small box time
        self.now = None

    def due(self):
        return self.now is None or time.monotonic() - self.at >= self.every

    def page(self, im, spot, face, dim=1.0):
        self.now, self.at = (im, spot, face, dim), time.monotonic()
        if D.eyes(face, True):
            eyes(face, spot[2])                # ready before the first blink, or it would be a slow one
        self.g.put(with_easy(im, spot, face, self.tick, dim, self.blink.lid))

    def step(self):
        """Easy breathes, and blinks. Call it again after wait()."""
        lid = self.blink.lid
        self.tick += not lid
        if self.now:
            piece, x, y = only_easy(*self.now[:3], self.tick, self.now[3], lid)
            self.g.put(piece, x, y)

    def wait(self):
        return self.blink.wait(1 / self.FPS)


# ---------------------------------------------------------------- Easy in letters, for SSH and text-only screens
def in_letters(face="happy", cols=20):
    """Easy as lines of coloured half blocks."""
    e = easy(face, 280)[0]
    e = e.crop(e.getbbox()).resize((cols, round(cols * e.height / e.width / 2) * 2), Image.BOX)
    p, out = e.load(), []
    for y in range(0, e.height, 2):
        s = ""
        for x in range(cols):
            a, b = p[x, y], p[x, y + 1]
            if a[3] < 110 and b[3] < 110:
                s += "\033[0m "
            elif b[3] < 110:
                s += "\033[0;38;2;%d;%d;%dm▀" % a[:3]
            elif a[3] < 110:
                s += "\033[0;38;2;%d;%d;%dm▄" % b[:3]
            else:
                s += "\033[38;2;%d;%d;%d;48;2;%d;%d;%dm▀" % (*a[:3], *b[:3])
        out.append(s + "\033[0m")
    return out
