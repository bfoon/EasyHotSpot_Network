"""Easy's hands: for each kind of file one that can read it in numbered pieces and change it — piece by piece, so that
everything nobody asked to change stays exactly as it was.

``open_file(name, kind, data)`` → a Hand (or None when the file can only be looked at):
  hand.parts()   → [(ref, text)]: what the model reads, and what it points at (Sales!B2, P12, S3.2, L40, page 4)
  hand.outline() → the file in a few lines
  hand.HOW       → what can be done with it, for the model
  hand.run(op)   → {"say", "rows": [{"at", "before", "after"}]}, or Cant with the reason in plain words
  hand.save()    → the bytes of the changed file
"""
import datetime
import re


class Cant(ValueError):
    """This change cannot be made; the text says why, for people."""


def clip(v, n=400):
    s = "" if v is None else str(v)
    return s if len(s) <= n else s[:n - 1] + "…"


def row(at, before, after, how=False):
    """how: ``after`` does not replace the words, it says what happens to them (bold, marked, turned …)"""
    return {"at": at, "before": clip(before), "after": clip(after), **({"how": 1} if how else {})}


def words(v, limit=20000):
    """Text from the model: no control signs, not endless."""
    if isinstance(v, (list, tuple)):
        v = "\n".join(str(x) for x in v)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", "" if v is None else str(v)).replace("\r\n", "\n").replace("\r", "\n")[:limit]


def colour(v):
    """#rgb, #rrggbb or a plain word → RRGGBB"""
    names = {"red": "DC2626", "green": "16A34A", "blue": "2563EB", "yellow": "FDE047", "orange": "F97316", "purple": "7C3AED", "grey": "9CA3AF", "gray": "9CA3AF", "black": "000000", "white": "FFFFFF",
             "pink": "EC4899", "light green": "DCFCE7", "light red": "FEE2E2", "light yellow": "FEF9C3", "light blue": "DBEAFE", "light grey": "F3F4F6", "light gray": "F3F4F6"}
    s = str(v or "").strip().lower()
    if s in names:
        return names[s]
    m = re.fullmatch(r"#?([0-9a-f]{3}|[0-9a-f]{6})", s)
    if not m:
        raise Cant(f"“{clip(v, 30)}” is not a colour I know.")
    x = m.group(1)
    return ("".join(c * 2 for c in x) if len(x) == 3 else x).upper()


def iso_day(s):
    """'2026-12-28' (with or without a time) → the number Excel keeps for it"""
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d)(?::(\d\d))?)?", s.strip()) if isinstance(s, str) else None
    if not m:
        return None
    try:
        d = datetime.datetime(*(int(x or 0) for x in m.groups())) - datetime.datetime(1899, 12, 30)
    except ValueError:
        return None
    x = d.days + d.seconds / 86400
    return int(x) if x == int(x) else x


def open_file(name, kind, data, seen=None):
    """seen(): what the preview finds inside, for files that can only be read"""
    from apps.files.media import ext_of
    e = ext_of(name)
    if e in ("xlsx", "xlsm"):
        from .xlsx import Xlsx
        return Xlsx(data)
    if e in ("ehsheet", "csv", "tsv"):
        from .sheets import Csv, EhSheet
        return EhSheet(data) if e == "ehsheet" else Csv(data, e)
    if e in ("docx", "docm"):
        from .docx import Docx
        return Docx(data)
    if e in ("pptx", "pptm"):
        from .pptx import Pptx
        return Pptx(data)
    if e == "ehdoc":
        from .eh import EhDoc
        return EhDoc(data)
    if e == "ehslides":
        from .eh import EhSlides
        return EhSlides(data)
    if e == "pdf":
        from .pdf import Pdf
        return Pdf(data)
    if kind == "image":
        from .image import Picture
        return Picture(data, name)
    from apps.files.peek import can_peek
    if kind == "code" or e in ("txt", "md", "log", "json", "xml", "html", "htm", "yml", "yaml", "ini", "conf", "py", "js", "css", "sh", "sql", "srt", "vtt", "tex", "env", "toml", "rst"):
        from .text import Text
        return Text(data, e)
    if can_peek(name, kind) and seen:
        from .look import Looker
        return Looker(seen())
    return None
