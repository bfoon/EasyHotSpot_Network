"""Draws the front screen: 1280 x 400, Easy on the left, the answer in the middle, the machine on the right."""
import functools
import json
import random
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

W, H = 1280, 400
ART = Path(__file__).resolve().parents[3] / "static" / "screen"
BG, CARD, LINE = (6, 20, 14), (13, 34, 25), (30, 62, 47)
INK, SOFT = (240, 250, 244), (150, 184, 168)
TONE = {"green": (56, 224, 142), "amber": (255, 184, 56), "red": (255, 98, 86), "blue": (104, 178, 255)}
STATE = {"up": "green", "ok": "green", "part": "amber", "down": "red", "failed": "amber", "unknown": "amber",
         "behind": "blue", "installing": "blue"}
FRAMES, FW = 14, 280
PAGES = ("home", "power", "network")


@functools.lru_cache(maxsize=None)
def font(size, weight="Medium"):
    return ImageFont.truetype(str(ART / f"Inter-{weight}.otf"), size)


@functools.lru_cache(maxsize=None)
def easy(face):
    s = Image.open(ART / f"easy-{face}.webp").convert("RGBA")
    return [s.crop((FW * i, 0, FW * (i + 1), s.height)) for i in range(FRAMES)]


class Blink:
    """When Easy closes his eyes: every few seconds, never on a beat, now and then twice. `lid` is 0 open, 1 half, 2 shut."""
    STEPS = ((1, .05), (2, .09), (1, .06))

    def __init__(self, clock=time.monotonic, rnd=random.random):
        self.clock, self.rnd = clock, rnd
        self.next = clock() + 1 + 2 * rnd()

    def look(self):
        """(lid, seconds until it moves)"""
        t = self.clock() - self.next
        if t < 0:
            return 0, -t
        for lid, long in self.STEPS:
            if t < long:
                return lid, long - t
            t -= long
        self.next = self.clock() + (.22 if self.rnd() < .16 else 2.2 + 4 * self.rnd())
        return 0, self.next - self.clock()

    @property
    def lid(self):
        return self.look()[0]

    def wait(self, usual):
        """How long until the next picture: the usual time, shorter while the lids move."""
        return max(.02, min(usual, self.look()[1]))


@functools.lru_cache(maxsize=None)
def eyes(face, big=False):
    """(x, y, [half shut…], [shut…]): the piece of each picture with his eyes, to lay over it. None: he has no such
    pictures (asleep, his eyes are shut anyway)."""
    try:
        x, y, w, h = json.loads((ART / "blink.json").read_text())[face]
        s = Image.open(ART / f"easy-{face}-blink{'-big' if big else ''}.webp").convert("RGBA")
    except (OSError, ValueError, KeyError):
        return None
    if not big:
        x, y, w, h = x // 2, y // 2, w // 2, h // 2
    return x, y, *([s.crop((w * i, h * r, w * (i + 1), h * (r + 1))) for i in range(FRAMES)] for r in (0, 1))


def heat(v, warm=70, hot=90):
    return TONE["red" if v >= hot else "amber" if v >= warm else "green"]


def fit(d, text, f, w):
    """The text, cut with … when it is wider than w."""
    if d.textlength(text, font=f) <= w:
        return text
    while text and d.textlength(text + "…", font=f) > w:
        text = text[:-1]
    return text.rstrip() + "…"


def rate(bps):
    return f"{bps / 1e9:.1f} Gbit/s" if bps >= 999.5e6 else f"{bps / 1e6:.0f} Mbit/s" if bps >= 9.95e6 else f"{bps / 1e6:.1f} Mbit/s"


def size(gb):
    return f"{gb / 1000:.1f} TB" if gb >= 995 else f"{gb:.0f} GB" if gb >= 9.95 else f"{gb:.1f} GB"


def _pill(d, x, y, w, tone, text, small):
    c = TONE[tone]
    d.rounded_rectangle((x, y, x + w, y + 74), 16, fill=CARD)
    d.ellipse((x + 20, y + 27, x + 40, y + 47), fill=c)
    f = font(30, "SemiBold")
    d.text((x + 56, y + (8 if small else 19)), fit(d, text, f, w - 72), font=f, fill=INK)
    if small:
        d.text((x + 56, y + 42), fit(d, small, font(22), w - 72), font=font(22), fill=SOFT)


def _meter(d, x, y, w, name, v, right, warm=70, hot=90):
    d.text((x, y), name, font=font(26, "SemiBold"), fill=INK)
    d.text((x + w, y), right, font=font(26), fill=SOFT, anchor="ra")
    d.rounded_rectangle((x, y + 38, x + w, y + 50), 6, fill=LINE)
    if v is not None and v > 0:
        d.rounded_rectangle((x, y + 38, x + max(12, w * min(100, v) / 100), y + 50), 6, fill=heat(v, warm, hot))


def _cores(d, x, y, w, h, cores, label=False):
    n = max(1, len(cores))
    gap = 6 if n <= 16 else 3
    bw = (w - gap * (n - 1)) / n
    for i, v in enumerate(cores):
        a, b = x + i * (bw + gap), x + i * (bw + gap) + bw
        r = min(6, bw / 2)
        d.rounded_rectangle((a, y, b, y + h), r, fill=LINE)
        t = max(2 * r + 1, h * min(100, v) / 100)
        d.rounded_rectangle((a, y + h - t, b, y + h), r, fill=heat(v, 80, 97))
        if label and n <= 16:
            d.text(((a + b) / 2, y + h + 8), str(i + 1), font=font(22), fill=SOFT, anchor="ma")


def _deg(t):
    return f"{t:.0f} °C" if t else ""


def _join(*a):
    return "  ".join(x for x in a if x)


def _home(d, f, v):
    b, m, x = f["box"], f["machine"], 300
    y = 50 if v["why"] else 66
    hf = font(60, "Bold")
    d.text((x, y), fit(d, v["head"], hf, 460), font=hf, fill=TONE[v["tone"]])
    if v["why"]:
        d.text((x, y + 72), fit(d, v["why"], font(26), 460), font=font(26), fill=INK)
    net, up = b["internet"], b["updates"]
    lines = ", ".join(f"{i['name']} {i['rtt']:.0f} ms" if i["rtt"] is not None and i["up"] else f"{i['name']} {'down' if i['up'] is False else '?'}"
                      for i in net["lines"][:3])
    _pill(d, x, 172, 460, STATE[net["state"]], net["text"], lines)
    _pill(d, x, 256, 460, STATE[up["state"]], up["text"], up["small"])
    d.text((x, 350), f"{b['people']} {'person' if b['people'] == 1 else 'people'} online", font=font(26), fill=SOFT)
    x, w, g = 816, 420, m["gpu"]
    d.text((x, 44), "Processor", font=font(26, "SemiBold"), fill=INK)
    d.text((x + w, 44), _join(f"{m['cpu']:.0f} %", _deg(m["cpu_temp"])), font=font(26), fill=SOFT, anchor="ra")
    _cores(d, x, 82, w, 60, m["cores"])
    _meter(d, x, 164, w, "Graphics", g and g["load"], _join(f"{g['load']:.0f} %" if g["load"] is not None else "", _deg(g["temp"])) if g else "no card", 101, 102)
    _meter(d, x, 236, w, "Memory", m["mem"], f"{m['mem_gb']:.0f} of {m['mem_total']:.0f} GB", 85, 95)
    _meter(d, x, 308, w, "Disk", m["disk"], f"{size(m['disk_total'] - m['disk_gb'])} free", 88, 95)


def _power(d, f, v):
    m, g, x = f["machine"], f["machine"]["gpu"], 300
    d.text((x, 44), f"{len(m['cores'])} cores", font=font(34, "Bold"), fill=INK)
    d.text((836, 50), _join(f"{m['cpu']:.0f} % busy", _deg(m["cpu_temp"])), font=font(26), fill=SOFT, anchor="ra")
    _cores(d, x, 102, 536, 216, m["cores"], True)
    x, w = 892, 344
    d.text((x, 44), "Graphics card", font=font(34, "Bold"), fill=INK)
    if g:
        d.text((x, 88), fit(d, g["name"], font(22), w), font=font(22), fill=SOFT)
        _meter(d, x, 134, w, "Working", g["load"], f"{g['load']:.0f} %" if g["load"] is not None else "?", 101, 102)
        _meter(d, x, 208, w, "Its memory", g["mem"], f"{g['mem_gb']:.0f} of {g['mem_total']:.0f} GB" if g["mem"] is not None else "?", 92, 98)
        d.text((x, 290), _join(_deg(g["temp"]), f"{g['watt']:.0f} W" if g["watt"] is not None else ""), font=font(34, "SemiBold"), fill=heat(g["temp"] or 0, 80, 90))
    else:
        d.text((x, 92), "No card fitted, or its", font=font(26), fill=SOFT)
        d.text((x, 126), "driver does not answer.", font=font(26), fill=SOFT)


def _graph(d, x, y, w, h, vals, top, colour):
    if len(vals) < 2:
        return
    p = [(x + w * i / (len(vals) - 1), y + h - h * min(1, v / top)) for i, v in enumerate(vals)]
    d.polygon([(x, y + h), *p, (x + w, y + h)], fill=tuple(int(a * .28 + b * .72) for a, b in zip(colour, CARD, strict=True)))
    d.line(p, fill=colour, width=3, joint="curve")


def _network(d, f, v):
    b, m, x = f["box"], f["machine"], 300
    d.text((x, 44), b["internet"]["text"], font=font(34, "Bold"), fill=TONE[STATE[b["internet"]["state"]]])
    for i, (key, name, col) in enumerate((("down", "Coming in", TONE["green"]), ("up", "Going out", TONE["blue"]))):
        y, vals = 102 + i * 136, m[key]
        d.rounded_rectangle((x, y, x + 560, y + 120), 14, fill=CARD)
        _graph(d, x + 6, y + 50, 548, 62, vals, max([10e6, *vals]) * 1.05, col)
        d.text((x + 18, y + 10), name, font=font(24, "SemiBold"), fill=INK)
        d.text((x + 542, y + 10), rate(vals[-1]) if vals else "measuring", font=font(24, "SemiBold"), fill=col, anchor="ra")
    x, w = 900, 336
    d.text((x, 44), "Lines", font=font(34, "Bold"), fill=INK)
    for i, ln in enumerate(b["internet"]["lines"][:4]):
        y = 102 + i * 48
        c = TONE["amber" if ln["up"] is None else "green" if ln["up"] else "red"]
        d.ellipse((x, y + 7, x + 18, y + 25), fill=c)
        d.text((x + 32, y), fit(d, ln["name"], font(26), 170), font=font(26), fill=INK)
        d.text((x + w, y), "not measured" if ln["up"] is None else "down" if not ln["up"] else f"{ln['rtt']:.0f} ms" if ln["rtt"] is not None else "up",
               font=font(26), fill=SOFT, anchor="ra")
    d.text((x, 302), str(b["people"]), font=font(46, "Bold"), fill=INK)
    d.text((x + d.textlength(str(b["people"]), font=font(46, "Bold")) + 14, 322), "online now", font=font(26), fill=SOFT)


def _message(d, f, v):
    hf = font(76, "Bold")
    d.text((320, 116), fit(d, v["head"], hf, 900), font=hf, fill=TONE[v["tone"]])
    d.text((320, 214), fit(d, v["why"], font(34), 900), font=font(34), fill=INK)


def still(f, v, page="home", dots=True):
    """The picture without Easy. dots: the little marks that say which page this is."""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    if f.get("box") is None:
        _message(d, f, v)
        return im
    {"home": _home, "power": _power, "network": _network}[page](d, f, v)
    d.text((W - 44, 12), f["clock"], font=font(22, "SemiBold"), fill=SOFT, anchor="ra")
    d.text((300, 12), fit(d, f["name"], font(22, "SemiBold"), 420), font=font(22, "SemiBold"), fill=SOFT)
    for i, p in enumerate(PAGES if dots else ()):
        d.rounded_rectangle((590 + i * 34, 386, 616 + i * 34, 390), 2, fill=INK if p == page else LINE)
    return im


def with_easy(im, v, tick, night=False, lid=0):
    """Easy breathes: his pictures run forward and back, so the end meets the start."""
    n = 2 * FRAMES - 2
    k = tick % n
    k, face = k if k < FRAMES else n - k, "sleepy" if night and v["tone"] in ("green", "blue") and v["face"] == "happy" else v["face"]
    e, shut = easy(face)[k], eyes(face) if lid else None
    if shut:
        e = e.copy()
        e.paste(shut[1 + lid][k], shut[:2])
    out = im.copy()
    out.paste(e, (6, (H - e.height) // 2 + 4), e)
    if night and v["tone"] != "red":           # nobody wants a lamp in a hotel lobby at two in the morning
        out = ImageEnhance.Brightness(out).enhance(.38)
    return out


def picture(f, v, page="home", tick=0, dots=True):
    return with_easy(still(f, v, page, dots), v, tick, f.get("night"))
