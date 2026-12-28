"""A linked Excel file, open in Sheets: read into the editor's form, and written back cell by cell — so the drop-down
lists, comments and everything else in the workbook stay (see apps/beside/hands/xlsx.py)."""
from apps.office.store import OfficeError

LOOKS = {"b": "bold", "i": "italic", "wrap": "wrap"}


def load(data):
    from apps.office.xl import import_sheet
    try:
        return import_sheet(data, "xlsx")
    except ValueError as e:
        raise OfficeError(str(e) or "This file could not be read.") from None


def _said(x):
    """What is in a cell, in a comparable form."""
    if not x:
        return None
    if x.get("f"):
        return x["f"] if str(x["f"]).startswith("=") else "=" + str(x["f"])
    v = x.get("v")
    return None if v in (None, "") else int(v) if isinstance(v, float) and v == int(v) else v


def patch(data, content):
    """The workbook with what the editor changed. → bytes"""
    from apps.beside.hands import Cant
    from apps.beside.hands.xlsx import Xlsx
    from apps.office.xl import split_ref, to_xlsx
    old, new = load(data)["sheets"], [s for s in content.get("sheets") or [] if isinstance(s, dict)]
    try:
        h = Xlsx(data)
        if len(new) < len(old) or len(old) != len(h.names):       # a sheet went away: written as a whole
            return to_xlsx(content)
        for i, s in enumerate(new):
            name = str(s.get("name") or f"Sheet{i + 1}")
            if i >= len(old):
                h.new_sheet(h._name(name))
            elif name != old[i]["name"]:
                h.rename(i, h._name(name))
            was, now = (old[i]["cells"] if i < len(old) else {}), s.get("cells") or {}
            for ref in {*was, *now}:
                a, b = was.get(ref) or {}, now.get(ref) or {}
                c, r = split_ref(ref)
                if c is None or not isinstance(b, dict) or c > 16383 or r > 1048575:
                    continue
                x = _said(b)
                if x != _said(a):
                    h.put(i, c, r, x)
                    h.touched.setdefault(i, {}).setdefault(c, set()).add(r)
                sa, sb = a.get("s") or {}, b.get("s") or {}
                look = {LOOKS[k]: bool(sb.get(k)) for k in LOOKS if bool(sa.get(k)) != bool(sb.get(k))}
                for k, to in (("bg", "fill"), ("c", "color")):
                    if sb.get(k) and sb.get(k) != sa.get(k):
                        look[to] = str(sb[k]).lstrip("#").upper()
                if look:
                    h.look(i, c, r, look)
        return h.save()
    except Cant as e:
        raise OfficeError(str(e)) from None
