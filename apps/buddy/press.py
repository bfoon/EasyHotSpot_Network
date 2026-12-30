"""The newspaper as a PDF file: exactly the pages on the screen.

The browser sets the pages (static/buddy/press.js) and tells where every word, line and picture stands; here they are drawn
at those places with the same fonts, as real text with real links. Only pictures and codes of this very edition can be named."""
import base64
import binascii
import io
import os
import re
from functools import lru_cache

from django.conf import settings

FONTS = {"headline", "text", "text-bold", "text-italic", "sans", "sans-bold", "sans-black", "poster", "display", "typewriter", "typewriter-bold", "blackletter"}
SIZES = {"a4": (210, 297), "a3": (297, 420), "letter": (215.9, 279.4)}
MAX_PAGES, MAX_OPS = 24, 9000


class CannotPrint(Exception):
    pass


def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    have = set(pdfmetrics.getRegisteredFontNames())
    for f in FONTS:
        if f"np-{f}" not in have:
            pdfmetrics.registerFont(TTFont(f"np-{f}", os.path.join(settings.BASE_DIR, "static", "buddy", "fonts", f"{f}.ttf")))
    return {f: pdfmetrics.getFont(f"np-{f}") for f in FONTS}


def _color(s):
    from reportlab.lib.colors import Color
    m = re.fullmatch(r"#([0-9a-f]{6})", str(s))
    if not m:
        raise CannotPrint("colour")
    return Color(*(int(m[1][i:i + 2], 16) / 255 for i in (0, 2, 4)))


@lru_cache(maxsize=400)
def matrix(url):
    """A QR code as rows of 0 and 1, or [] when the address is too long for a code that small."""
    import qrcode
    if len(url) > 150:
        return []
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, border=0)
    try:
        q.add_data(url)
        q.make(fit=True)
    except (ValueError, qrcode.exceptions.DataOverflowError):
        return []
    return ["".join("1" if c else "0" for c in row) for row in q.get_matrix()]


def _num(*v):
    out = [float(x) for x in v]
    if any(x != x or abs(x) > 6000 for x in out):
        raise CannotPrint("place")
    return out


def pdf(p, d, folder):
    """→ the file. d: {"size", "pages": [{"bg", "ops": [...]}], "pics": [PNG as text]}"""
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    size = SIZES.get(d.get("size"))
    pages = d.get("pages")
    if not size or not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES or sum(len(x.get("ops", [])) for x in pages if isinstance(x, dict)) > MAX_OPS:
        raise CannotPrint("size")
    links = {r["link"] for g in p.pages for r in g["stories"]} | {i["link"] for g in p.notices for i in g.get("items", [])}
    k, (w, h), fonts = 72 / 96, (x * 72 / 25.4 for x in size), _fonts()
    cache, buf = {}, io.BytesIO()

    def pic(kind, n, gray):
        key = (kind, n, gray)
        if key not in cache:
            if kind == "i":
                f = os.path.join(folder, f"{int(n)}.jpg")
                if not os.path.isfile(f):
                    raise CannotPrint("picture")
                im = Image.open(f).convert("RGB")
                cache[key] = im.convert("L") if gray else im
            else:
                raw = str((d.get("pics") or [])[int(n)])
                if len(raw) > 900_000 or not raw.startswith("data:image/png;base64,"):
                    raise CannotPrint("picture")
                im = Image.open(io.BytesIO(base64.b64decode(raw.split(",", 1)[1], validate=True)))
                if im.format != "PNG" or im.width * im.height > 4_000_000:
                    raise CannotPrint("picture")
                cache[key] = im.convert("RGBA")
        return cache[key]
    c = canvas.Canvas(buf, pagesize=(w, h), pageCompression=1)
    c.setTitle(p.title)
    c.setAuthor("EasyHotSpot")
    try:
        for page in pages:
            if page.get("bg") and page["bg"] != "#ffffff":
                c.setFillColor(_color(page["bg"]))
                c.rect(0, 0, w, h, stroke=0, fill=1)
            for o in page["ops"]:
                t = o[0]
                if t == "t":                                  # a word: x, baseline, width, size, font, colour, text
                    x, y, wide, fs = _num(*o[1:5])
                    text = str(o[7])[:200]
                    f = fonts.get(o[5])
                    if f is None or not 1 < fs < 600:
                        raise CannotPrint("font")
                    if any(ord(ch) not in f.face.charToGlyph for ch in text if not ch.isspace()):
                        raise CannotPrint("letters")
                    real = f.stringWidth(text.rstrip(), fs) or 1
                    s = c.beginText(x * k, h - y * k)
                    s.setFont(f"np-{o[5]}", fs * k)
                    s.setFillColor(_color(o[6]))
                    s.setHorizScale(max(60, min(170, wide / real * 100)))
                    s.textOut(text)
                    c.drawText(s)
                elif t == "r":                                # an area or a line
                    x, y, a, b, r = _num(*o[1:6])
                    c.setFillColor(_color(o[6]))
                    if r > .5:
                        c.roundRect(x * k, h - (y + b) * k, a * k, b * k, min(r, a / 2, b / 2) * k, stroke=0, fill=1)
                    else:
                        c.rect(x * k, h - (y + b) * k, a * k, b * k, stroke=0, fill=1)
                elif t in ("i", "p"):                         # a picture, cut to its frame
                    x, y, a, b = _num(*o[1:5])
                    im = pic(t, o[5], bool(o[6]) if len(o) > 6 else False)
                    if a < 1 or b < 1:
                        continue
                    if t == "i":
                        z = max(a / im.width, b / im.height)
                        cw, ch = a / z, b / z
                        im = im.crop((int((im.width - cw) / 2), int((im.height - ch) / 2), int((im.width + cw) / 2), int((im.height + ch) / 2)))
                    c.drawImage(ImageReader(im), x * k, h - (y + b) * k, a * k, b * k, mask="auto")
                elif t == "q":                                # a code to scan
                    x, y, a, b = _num(*o[1:5])
                    if o[5] not in links:
                        raise CannotPrint("link")
                    rows = matrix(o[5])
                    if rows:
                        u = a / len(rows)
                        c.setFillColor(_color(o[6]))
                        for i, row in enumerate(rows):
                            for m in re.finditer("1+", row):
                                c.rect((x + m.start() * u) * k, h - (y + (i + 1) * u) * k, (m.end() - m.start()) * u * k + .05, u * k + .05, stroke=0, fill=1)
                elif t == "a":
                    x, y, a, b = _num(*o[1:5])
                    if o[5] in links:
                        c.linkURL(o[5], (x * k, h - (y + b) * k, (x + a) * k, h - y * k), relative=0)
            c.showPage()
        c.save()
    except (IndexError, KeyError, TypeError, ValueError, AttributeError, OSError, binascii.Error) as e:
        raise CannotPrint(type(e).__name__) from None
    return buf.getvalue()
