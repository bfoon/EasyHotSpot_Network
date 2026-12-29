"""More kinds of files the viewer can show (peek.py asks here): emails, contacts, calendars, databases, e-books, routes and
places on a map, fonts, 3D models, notebooks — and for everything else the first bytes, with what the file seems to be.
Like peek.py: nothing in a file is run, sizes are limited, and the browser draws the answer as text."""
import json
import os
import re
import sqlite3
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

from . import storage

EXT = {"eml", "vcf", "ics", "sqlite", "sqlite3", "db", "epub", "gpx", "kml", "kmz", "geojson", "ttf", "otf", "woff", "woff2",
       "stl", "obj", "ipynb", "ehdesign", "tbz2", "txz", "bz2", "xz", "cbz"}
POINTS = 20000
MAGIC = [(b"%PDF", "a PDF document"), (b"PK\x03\x04", "a zip archive or an Office file"), (b"\x89PNG", "a PNG picture"), (b"\xff\xd8\xff", "a JPEG picture"),
         (b"GIF8", "a GIF picture"), (b"Rar!", "a RAR archive"), (b"7z\xbc\xaf\x27\x1c", "a 7-Zip archive"), (b"\x1f\x8b", "gzip-packed data"),
         (b"MZ", "a Windows program"), (b"\x7fELF", "a Linux program"), (b"SQLite format 3", "an SQLite database"), (b"\xd0\xcf\x11\xe0", "an old Office file (97–2003)"),
         (b"ID3", "an MP3 recording"), (b"OggS", "an Ogg recording"), (b"RIFF", "a WAV, AVI or WebP file"), (b"\x00\x00\x01\x00", "a Windows icon"),
         (b"CD001", "a disc image"), (b"8BPS", "a Photoshop picture"), (b"EHSF1", "a sealed EasyHotSpot file")]


def show(blob, name, e):
    """→ the viewer's answer, or None when this module does not know the kind"""
    from .peek import FILE_MAX, Nope
    if e in {"ttf", "otf", "woff", "woff2"}:
        return {"type": "font"}
    if e in {"stl", "obj"}:
        if blob.size > 40 * 1024 * 1024:
            raise Nope("This model is too large to turn around here. Download it to open it.")
        return {"type": "model", "format": e}
    if blob.size > FILE_MAX and e in EXT:
        raise Nope("This file is too large to preview. Download it to open it.")
    if e == "ehdesign":
        return design(blob)
    fn = {"eml": eml, "vcf": vcf, "ics": ics, "epub": epub, "gpx": gpx, "kml": kml, "kmz": kml, "geojson": geojson, "ipynb": notebook}.get(e)
    if fn:
        return fn(storage.open_blob(blob).read() if not hasattr(blob, "raw") else blob.raw)
    if e in {"sqlite", "sqlite3", "db"}:
        return database(blob)
    return None


def hexdump(blob, name):
    raw = _head(blob, 4096)
    what = next((t for m, t in MAGIC if raw.startswith(m)), "")
    return {"type": "hex", "what": what, "size": blob.size, "rows": [[f"{i:08x}", raw[i:i + 16].hex(" "),
            "".join(chr(c) if 32 <= c < 127 else "·" for c in raw[i:i + 16])] for i in range(0, len(raw), 16)]}


def _head(blob, n):
    if hasattr(blob, "raw"):
        return blob.raw[:n]
    with storage.open_blob(blob) as r:
        return r.read(n)


# ------------------------------------------------------------------ mail, contacts, calendar
def eml(raw):
    import email
    import email.policy
    m = email.message_from_bytes(raw, policy=email.policy.default)
    body = m.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        try:
            text = body.get_content()
        except (LookupError, UnicodeError, KeyError):
            text = (body.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if body.get_content_type() == "text/html":
            text = _plain(text)
    files = []
    for a in list(m.iter_attachments())[:100]:
        data = a.get_payload(decode=True) or b""
        files.append([str(a.get_filename() or a.get_content_type())[:200], len(data)])
    return {"type": "email", "head": [[k, str(m.get(k) or "")[:1000]] for k in ("From", "To", "Cc", "Date", "Subject") if m.get(k)],
            "text": text[:500_000], "files": files}


def _plain(html):
    import html as h
    html = re.sub(r"(?is)<(script|style|head)\b.*?</\1\s*>", " ", html[:3_000_000])
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|h[1-6]|li)>", "\n", html)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", h.unescape(re.sub(r"<[^>]*>", "", html))).strip()


def _lines(raw):
    text = raw.decode("utf-8-sig", "replace").replace("\r\n", "\n")
    out = []
    for ln in text.split("\n"):
        if ln[:1] in (" ", "\t") and out:
            out[-1] += ln[1:]
        elif ln:
            out.append(ln)
    for ln in out:
        head, colon, val = ln.partition(":")
        if colon:
            name = head.split(";")[0].rpartition(".")[2].upper()
            if "QUOTED-PRINTABLE" in head.upper():
                import quopri
                val = quopri.decodestring(val.encode()).decode("utf-8", "replace")
            yield name, val.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").strip()


def vcf(raw):
    rows, cur = [], None
    for k, v in _lines(raw):
        if k == "BEGIN" and v.upper() == "VCARD":
            cur = {"FN": "", "TEL": [], "EMAIL": [], "ORG": "", "ADR": ""}
        elif k == "END" and cur is not None:
            rows.append([cur["FN"], ", ".join(cur["TEL"]), ", ".join(cur["EMAIL"]), cur["ORG"], cur["ADR"]])
            cur = None
        elif cur is not None and k in ("TEL", "EMAIL"):
            cur[k].append(v)
        elif cur is not None and k in cur:
            cur[k] = " ".join(p for p in v.replace("\n", " ").split(";") if p)
        elif cur is not None and k == "N" and not cur["FN"]:
            cur["FN"] = " ".join(p for p in reversed(v.split(";")[:2]) if p)
        if len(rows) >= 2000:
            break
    return {"type": "table", "sheets": [{"name": f"{len(rows)} contacts", "rows": [["Name", "Phone", "Email", "Organisation", "Address"], *rows], "cut": False}]}


def ics(raw):
    rows, cur = [], None
    for k, v in _lines(raw):
        if k == "BEGIN" and v.upper() == "VEVENT":
            cur = {}
        elif k == "END" and v.upper() == "VEVENT" and cur is not None:
            rows.append([cur.get("DTSTART", ""), cur.get("DTEND", ""), cur.get("SUMMARY", ""), cur.get("LOCATION", ""), cur.get("DESCRIPTION", "")[:500]])
            cur = None
        elif cur is not None:
            if k in ("DTSTART", "DTEND"):
                m = re.match(r"(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d))?", v)
                v = f"{m[1]}-{m[2]}-{m[3]}" + (f" {m[4]}:{m[5]}" if m[4] else "") + (" UTC" if v.endswith("Z") else "") if m else v
            cur.setdefault(k, v)
        if len(rows) >= 2000:
            break
    rows.sort(key=lambda r: r[0])
    return {"type": "table", "sheets": [{"name": "Events", "rows": [["Starts", "Ends", "What", "Where", "Notes"], *rows], "cut": False}]}


# ------------------------------------------------------------------ databases, books, notebooks
def database(blob):
    from .peek import Nope
    if not _head(blob, 16).startswith(b"SQLite format 3"):
        return None
    fd, path = tempfile.mkstemp(suffix=".sqlite")
    try:
        with os.fdopen(fd, "wb") as w:
            if hasattr(blob, "raw"):
                w.write(blob.raw)
            else:
                with storage.open_blob(blob) as r:
                    while b := r.read(1024 * 1024):
                        w.write(b)
        con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        end = time.monotonic() + 5
        con.set_progress_handler(lambda: time.monotonic() > end, 10000)          # a query that never ends is stopped
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        try:
            con.execute("PRAGMA trusted_schema=OFF")
            sheets = []
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%' ORDER BY name LIMIT 60").fetchall():
                cur = con.execute('SELECT * FROM "%s" LIMIT 201' % t.replace('"', '""'))
                rows = [["" if v is None else f"({len(v)} bytes)" if isinstance(v, bytes) else str(v)[:300] for v in r[:40]] for r in cur.fetchall()]
                sheets.append({"name": t, "rows": [[c[0] for c in cur.description[:40]], *rows[:200]], "cut": len(rows) > 200})
            return {"type": "table", "sheets": sheets}
        except sqlite3.Error as e:
            raise Nope("This database could not be read.") from e
        finally:
            con.close()
    finally:
        os.unlink(path)


def epub(raw):
    import io
    import posixpath
    from .peek import MEMBER_MAX
    blocks = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        def read(n):
            if z.getinfo(n).file_size > MEMBER_MAX:
                raise ValueError("too large")
            return z.read(n)
        opf = next(x.get("full-path") for x in ET.fromstring(read("META-INF/container.xml")).iter() if x.tag.endswith("rootfile"))
        root = ET.fromstring(read(opf))
        items = {x.get("id"): x.get("href") for x in root.iter() if x.tag.endswith("}item")}
        title = next((x.text for x in root.iter() if x.tag.endswith("}title")), None)
        if title:
            blocks.append({"t": "h1", "text": title})
        for ref in [x.get("idref") for x in root.iter() if x.tag.endswith("}itemref")]:
            n = posixpath.normpath(posixpath.join(posixpath.dirname(opf), items.get(ref) or ""))
            if n not in z.namelist():
                continue
            h = read(n).decode("utf-8", "replace")
            for m in re.finditer(r"(?is)<(h[1-6]|p|li|blockquote)\b[^>]*>(.*?)</\1\s*>", h):
                t = " ".join(_plain(m[2]).split())
                if t:
                    tag = m[1].lower()
                    blocks.append({"t": {"h1": "h2", "h2": "h2", "li": "li"}.get(tag, "h3" if tag[0] == "h" else "p"), "text": t})
            if len(blocks) > 6000:
                return {"type": "doc", "blocks": blocks[:6000], "cut": True}
    return {"type": "doc", "blocks": blocks, "cut": False}


def notebook(raw):
    out = []
    for c in (json.loads(raw).get("cells") or [])[:500]:
        src = "".join(c.get("source") or [])
        out.append(src if c.get("cell_type") == "markdown" else "```\n" + src + "\n```")
        for o in c.get("outputs") or []:
            t = "".join(o.get("text") or (o.get("data") or {}).get("text/plain") or [])
            if t:
                out.append("```\n" + t[:5000] + "\n```")
    return {"type": "markdown", "text": "\n\n".join(out)[:512_000], "cut": False}


# ------------------------------------------------------------------ maps
def _num(v):
    return round(float(v), 6)


def _map(lines, places):
    from .peek import Nope
    ok = lambda p: -90 <= p[0] <= 90 and -180 <= p[1] <= 180      # noqa: E731
    lines = [[p for p in ln if ok(p)] for ln in lines]
    lines = [ln[::max(1, len(ln) // POINTS + 1)] if len(ln) > POINTS else ln for ln in lines if len(ln) > 1][:500]
    places = [p for p in places if ok(p)][:5000]
    if not lines and not places:
        raise Nope("There are no places in this file.")
    return {"type": "map", "lines": lines, "places": places}


def _tag(x):
    return x.tag.rpartition("}")[2]


def gpx(raw):
    root = ET.fromstring(raw)
    lines, places = [], []
    for x in root.iter():
        t = _tag(x)
        if t in ("trkseg", "rte"):
            lines.append([[_num(p.get("lat")), _num(p.get("lon"))] for p in x if _tag(p) in ("trkpt", "rtept")])
        elif t == "wpt":
            places.append([_num(x.get("lat")), _num(x.get("lon")), next((c.text or "" for c in x if _tag(c) == "name"), "")[:200]])
    return _map(lines, places)


def kml(raw):
    if raw[:2] == b"PK":
        import io
        from .peek import MEMBER_MAX
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            i = next((i for i in z.infolist() if i.filename.lower().endswith(".kml") and i.file_size <= MEMBER_MAX), None)
            if i is None:
                raise ValueError("no map inside")
            raw = z.read(i)
    lines, places = [], []
    for pm in ET.fromstring(raw).iter():
        if _tag(pm) != "Placemark":
            continue
        name = next((c.text or "" for c in pm if _tag(c) == "name"), "")[:200]
        for g in pm.iter():
            c = next((c.text or "" for c in g.iter() if _tag(c) == "coordinates"), "") if _tag(g) in ("Point", "LineString", "Polygon") else ""
            pts = [[_num(p.split(",")[1]), _num(p.split(",")[0])] for p in c.split() if p.count(",")]
            if _tag(g) == "Point" and pts:
                places.append([*pts[0], name])
            elif pts:
                lines.append(pts)
    return _map(lines, places)


def geojson(raw):
    lines, places = [], []

    def geo(g, name, depth=0):
        t, c = (g or {}).get("type"), (g or {}).get("coordinates")
        flip = lambda p: [_num(p[1]), _num(p[0])]                 # noqa: E731
        if t == "Point":
            places.append([*flip(c), name])
        elif t == "MultiPoint":
            places.extend([*flip(p), name] for p in c)
        elif t == "LineString":
            lines.append([flip(p) for p in c])
        elif t in ("MultiLineString", "Polygon"):
            lines.extend([flip(p) for p in ln] for ln in c)
        elif t == "MultiPolygon":
            lines.extend([flip(p) for p in ln] for poly in c for ln in poly)
        elif t == "GeometryCollection" and depth < 5:
            for x in g.get("geometries") or []:
                geo(x, name, depth + 1)
    d = json.loads(raw)
    for f in d.get("features") or [d]:
        props = f.get("properties") or {}
        name = str(props.get("name") or props.get("title") or "")[:200]
        geo(f.get("geometry") if f.get("type") == "Feature" else f, name)
    return _map(lines, places)


# ------------------------------------------------------------------ designs
def design(blob):
    from apps.office.design import clean_design
    from .peek import Nope
    try:
        d = clean_design(json.loads(blob.raw if hasattr(blob, "raw") else storage.read_bytes(blob)))
    except ValueError as e:
        raise Nope("This design is damaged.") from e
    return {"type": "design", "design": d}
