"""An Office file (docx, xlsx, pptx) opened as what it is: a zip of XML parts. Only the parts that were changed are written
again; every other byte — macros, pictures, charts, things only Office knows — goes back as it came."""
import io
import posixpath
import re
import zipfile

from . import Cant

CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
OD = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MAX_UNPACKED = 600 * 1024 * 1024
MAX_PART = 200 * 1024 * 1024


def xml(data):
    from lxml import etree
    p = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=len(data) > 9_000_000, remove_blank_text=False)
    try:
        return etree.fromstring(data, p)
    except etree.XMLSyntaxError:
        raise Cant("This file is damaged inside; I cannot read it.") from None


def raw(el):
    from lxml import etree
    return etree.tostring(el.getroottree(), xml_declaration=True, encoding="UTF-8", standalone=True)


def el(tag, attrs=None, *kids, text=None, nsmap=None):
    from lxml import etree
    e = etree.Element(tag, nsmap=nsmap)
    for k, v in (attrs or {}).items():
        e.set(k, str(v))
    if text is not None:
        e.text = text
    for k in kids:
        e.append(k)
    return e


class Package:
    def __init__(self, data):
        if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise Cant("This file has a password (or it is from before Office 2007). Open it in Office, take the password away or save it in the new format; then I can work on it.")
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zip.infolist()
        except (zipfile.BadZipFile, ValueError, OSError):
            raise Cant("This file is damaged: it cannot be opened.") from None
        if len(infos) > 20000 or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise Cant("This file is too large to work on here.")
        self.names = {i.filename: i for i in infos}
        self.trees, self.dirty, self.new, self.gone = {}, set(), {}, set()
        self.signed = any(n.startswith("_xmlsignatures/") for n in self.names)

    def has(self, name):
        return name in self.new or name in self.names and name not in self.gone

    def read(self, name):
        if name in self.new:
            return self.new[name]
        if not self.has(name):
            raise Cant("A part of this file is missing; it is damaged.")
        if self.names[name].file_size > MAX_PART:
            raise Cant("This file is too large to work on here.")
        try:
            return self.zip.read(name)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, ValueError):
            raise Cant("This file is damaged or locked with a password.") from None

    def tree(self, name):
        if name not in self.trees:
            self.trees[name] = xml(self.read(name))
        return self.trees[name]

    def touch(self, name):
        self.dirty.add(name)
        return self.tree(name)

    # -- relations between parts
    @staticmethod
    def rels_name(part):
        d, b = posixpath.split(part)
        return posixpath.join(d, "_rels", b + ".rels")

    def rels(self, part):
        """{id: (kind, target part or address, external)}"""
        n = self.rels_name(part)
        if not self.has(n):
            return {}
        out = {}
        for r in self.tree(n).findall(f"{{{RELS}}}Relationship"):
            ext = r.get("TargetMode") == "External"
            t = r.get("Target") or ""
            out[r.get("Id")] = (r.get("Type", "").rsplit("/", 1)[-1], t if ext else posixpath.normpath(posixpath.join("/" if t.startswith("/") else posixpath.dirname(part), t)).lstrip("/"), ext)
        return out

    def relate(self, part, kind, target, base=OD):
        n = self.rels_name(part)
        if not self.has(n):
            self.add(n, f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{RELS}"/>'.encode())
        t = self.touch(n)
        have = {r.get("Id") for r in t}
        i = 1
        while f"rId{i}" in have:
            i += 1
        t.append(el(f"{{{RELS}}}Relationship", {"Id": f"rId{i}", "Type": f"{base}/{kind}", "Target": posixpath.relpath(target, posixpath.dirname(part) or ".")}))
        return f"rId{i}"

    def unrelate(self, part, rid):
        t = self.touch(self.rels_name(part))
        for r in list(t):
            if r.get("Id") == rid:
                t.remove(r)

    # -- parts that come and go
    def add(self, name, data, kind=None):
        self.gone.discard(name)
        self.new[name] = data
        self.trees.pop(name, None)
        if kind:
            t = self.touch("[Content_Types].xml")
            for o in list(t):
                if o.get("PartName") == "/" + name:
                    t.remove(o)
            t.append(el(f"{{{CT}}}Override", {"PartName": "/" + name, "ContentType": kind}))

    def drop(self, name):
        self.gone.add(name)
        for x in (self.new, self.trees):
            x.pop(name, None)
        self.dirty.discard(name)
        t = self.touch("[Content_Types].xml")
        for o in list(t):
            if o.get("PartName") == "/" + name:
                t.remove(o)
        if not name.endswith(".rels") and self.has(self.rels_name(name)):
            self.drop(self.rels_name(name))

    def free(self, pattern):
        i = 1
        while self.has(pattern.format(i)):
            i += 1
        return pattern.format(i)

    def save(self):
        if self.signed:
            raise Cant("This file is signed. Any change would break the signature, so I leave it alone. Make a copy without the signature first.")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for i in self.zip.infolist():
                n = i.filename
                if n in self.gone or n in self.new:
                    continue
                if n in self.dirty:
                    z.writestr(zipfile.ZipInfo(n, i.date_time), raw(self.trees[n]), zipfile.ZIP_DEFLATED)
                else:
                    z.writestr(zipfile.ZipInfo(n, i.date_time), self.read(n), zipfile.ZIP_STORED if i.compress_type == zipfile.ZIP_STORED else zipfile.ZIP_DEFLATED)
            for n, data in self.new.items():
                z.writestr(n, raw(self.trees[n]) if n in self.dirty else data)
        return out.getvalue()


# ------------------------------------------------------------------ text inside a paragraph, with its look
WORD = re.compile(r"\d[\d.,]*\d|\w+|\s+|[^\w\s]")              # 12,000 is one word


def word_edits(old, new):
    """What changed between two texts, word by word: [(from, to, new words)], last one first."""
    import difflib
    a, b = WORD.findall(old), WORD.findall(new)
    pos = [0]
    for w in a:
        pos.append(pos[-1] + len(w))
    ops = [(i1, i2, j1, j2) for k, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if k != "equal"]
    joined = []
    for i1, i2, j1, j2 in ops:                               # changes with only a space between them belong together
        if joined and not "".join(a[joined[-1][1]:i1]).strip():
            joined[-1][1], joined[-1][3] = i2, j2
        else:
            joined.append([i1, i2, j1, j2])
    return [(pos[i1], pos[i2], "".join(b[j1:j2])) for i1, i2, j1, j2 in reversed(joined)]


def weave(pieces, edits):
    """``pieces``: the texts of a paragraph in order; the same edits, each in the piece it belongs to. → new texts"""
    texts = list(pieces)
    starts, n = [], 0
    for t in texts:
        starts.append(n)
        n += len(t)
    for a, b, new in edits:                                  # from the end, so that the places before stay right
        first = next((i for i in range(len(texts)) if starts[i] <= a < starts[i] + len(pieces[i])), None)
        if a == b and a > 0:                                 # pure insertion: it takes the look of what stands before it
            first = next((i for i in range(len(texts) - 1, -1, -1) if starts[i] < a <= starts[i] + len(pieces[i])), first)
        if first is None:
            first = len(texts) - 1
        for i in range(len(texts) - 1, first - 1, -1):
            lo, hi = max(a, starts[i]) - starts[i], min(b, starts[i] + len(pieces[i])) - starts[i]
            if hi > lo or i == first:
                hi = max(hi, lo)
                texts[i] = texts[i][:lo] + (new if i == first else "") + texts[i][hi:]
    return texts
