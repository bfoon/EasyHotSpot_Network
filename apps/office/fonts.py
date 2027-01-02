"""The box's fonts inside a PDF: plain TrueType copies (apps/office/ttf/) of what the browser shows, registered when they are asked for.
A letter a font does not have is taken from DejaVu, so no name is ever full of squares."""
import functools
import html as H
import re
from pathlib import Path

from . import looks

DIR = Path(__file__).parent / "ttf"
SAME = {"serif": "Times New Roman", "sans-serif": "Arial", "monospace": "Courier New"}


@functools.lru_cache(maxsize=None)
def family(name):
    """→ {"n", "b", "i", "bi"}: names reportlab knows; None when the box has no such font"""
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFError, TTFont
    name = SAME.get(str(name or "").split(",")[0].strip(" \"'").lower(), name)
    real = looks.font(name)
    if not real:
        return None
    slug, got = re.sub(r"\W+", "-", real.lower()), {}
    try:
        for k in ("n", "b", "i"):
            p = DIR / f"{slug}-{k}.ttf"
            if p.exists():
                pdfmetrics.registerFont(TTFont(f"EF-{slug}-{k}", str(p)))
                got[k] = f"EF-{slug}-{k}"
    except (TTFError, OSError):
        return None
    if "n" not in got:
        return None
    got.setdefault("b", got["n"])
    got.setdefault("i", got["n"])
    got["bi"] = got["b"]
    fam = got["n"]
    for b, i, k in ((1, 1, "bi"), (0, 1, "i"), (1, 0, "b"), (0, 0, "n")):                  # the plain one last: it names the family
        addMapping(fam, b, i, got[k])
    return got


@functools.lru_cache(maxsize=None)
def _has(ps):
    from reportlab.pdfbase import pdfmetrics
    f = pdfmetrics.getFont(ps)
    g = getattr(getattr(f, "face", None), "charToGlyph", None)
    return frozenset(g) if g else None


def spell(text, ps):
    """Text for a paragraph in this font, with letters it lacks in another font"""
    have = _has(ps)
    if have is None or all(ord(c) in have or c in "\n\t\r" for c in text):
        return H.escape(text, quote=False)
    from .html import _fonts
    other, out, run, odd = _fonts(True)["n"], [], "", False

    def close():
        if run:
            t = H.escape(run, quote=False)
            out.append(f'<font face="{other}">{t}</font>' if odd else t)
    for c in text:
        o = ord(c) not in have and c not in "\n\t\r"
        if o != odd:
            close()
            run, odd = "", o
        run += c
    close()
    return "".join(out)


def faces(name, fallback):
    """The four faces of a font for a style, or those of the fallback"""
    return family(name) or fallback
