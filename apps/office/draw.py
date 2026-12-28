"""Outlines and gradients of slides, for the PDF and the PowerPoint file."""
import math
import re

from .native import colour, layers, num


def outline(d):
    """An SVG path → [("M", x, y), ("L", x, y), ("C", x1, y1, x2, y2, x, y), ("Z",)] with absolute numbers."""
    t = re.findall(r"[MLHVCQAZmlhvcqaz]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?", str(d or "")[:200000])
    out, i, x, y, sx, sy, cmd = [], 0, 0.0, 0.0, 0.0, 0.0, ""

    def take(n):
        nonlocal i
        v = [float(a) for a in t[i:i + n]]
        i += n
        if len(v) < n:
            raise ValueError
        return v
    try:
        while i < len(t):
            if t[i].isalpha():
                cmd = t[i]
                i += 1
            rel, c = cmd.islower(), cmd.upper()
            ox, oy = (x, y) if rel else (0, 0)
            if c == "Z":
                out.append(("Z",))
                x, y, cmd = sx, sy, "" if i < len(t) and not t[i].isalpha() else cmd
                if not cmd:
                    break
            elif c in "ML":
                a, b = take(2)
                x, y = ox + a, oy + b
                out.append((c, x, y))
                if c == "M":
                    sx, sy, cmd = x, y, "l" if rel else "L"
            elif c in "HV":
                a, = take(1)
                x, y = (ox + a, y) if c == "H" else (x, oy + a)
                out.append(("L", x, y))
            elif c == "C":
                v = take(6)
                v = [v[k] + (ox if k % 2 == 0 else oy) for k in range(6)]
                out.append(("C", *v))
                x, y = v[4], v[5]
            elif c == "Q":
                a, b, e, f = take(4)
                a, b, e, f = a + ox, b + oy, e + ox, f + oy
                out.append(("C", x + 2 / 3 * (a - x), y + 2 / 3 * (b - y), e + 2 / 3 * (a - e), f + 2 / 3 * (b - f), e, f))
                x, y = e, f
            elif c == "A":
                rx, ry, _rot, big, sweep, e, f = take(7)
                e, f = e + ox, f + oy
                out += [("L", *p) for p in _arc(x, y, rx, ry, big, sweep, e, f)]
                x, y = e, f
            else:
                break
    except (ValueError, IndexError):
        pass
    return out


def _arc(x1, y1, rx, ry, big, sweep, x2, y2):
    rx, ry = abs(rx) or 1e-6, abs(ry) or 1e-6
    dx, dy = (x1 - x2) / 2 / rx, (y1 - y2) / 2 / ry
    q = dx * dx + dy * dy
    if q < 1e-12:
        return [(x2, y2)]
    if q > 1:
        rx, ry = rx * math.sqrt(q), ry * math.sqrt(q)
        dx, dy, q = dx / math.sqrt(q), dy / math.sqrt(q), 1
    k = math.sqrt(max(0, 1 / q - 1)) * (-1 if bool(big) == bool(sweep) else 1)
    cx, cy = k * dy, -k * dx
    a, b = math.atan2(dy - cy, dx - cx), math.atan2(-dy - cy, -dx - cx)
    if sweep and b < a:
        b += 2 * math.pi
    if not sweep and b > a:
        b -= 2 * math.pi
    mx, my = (x1 + x2) / 2 + cx * rx, (y1 + y2) / 2 + cy * ry
    n = max(4, int(abs(b - a) / 0.15))
    return [(mx + rx * math.cos(a + (b - a) * i / n), my + ry * math.sin(a + (b - a) * i / n)) for i in range(1, n)] + [(x2, y2)]


def gradient(css):
    """→ ("linear", angle in CSS degrees, [(0…1, "#rrggbb[aa]")]) or ("radial", 0, stops), of the lowest layer; None: no gradient"""
    parts = [p for p in layers(str(css or "")) if "gradient" in p]
    if not parts:
        return None
    g = parts[-1]
    inner = layers(g[g.find("(") + 1:g.rfind(")")])
    ang = 180.0
    if inner and re.match(r"-?[\d.]+deg", inner[0]):
        ang = float(re.match(r"-?[\d.]+", inner[0]).group(0))
    elif inner and inner[0].startswith("to "):
        ang = {"to top": 0, "to right": 90, "to bottom": 180, "to left": 270, "to top right": 45, "to bottom right": 135, "to bottom left": 225, "to top left": 315}.get(inner[0], 180)
    stops = []
    for p in inner:
        m = re.match(r"(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)|transparent|white|black)\s*([\d.]+%)?", p.strip())
        if m:
            c = colour(m.group(1))
            stops.append([num(m.group(2)[:-1]) / 100 if m.group(2) else None, "#ffffff00" if c == "none" else c or "#000000"])
    if len(stops) < 2:
        return None
    stops[0][0] = stops[0][0] or 0.0
    stops[-1][0] = 1.0 if stops[-1][0] is None else stops[-1][0]
    known = [i for i, s in enumerate(stops) if s[0] is not None]
    for a, b in zip(known, known[1:]):
        for k in range(a + 1, b):
            stops[k][0] = stops[a][0] + (stops[b][0] - stops[a][0]) * (k - a) / (b - a)
    return "radial" if "radial" in g[:20] else "linear", ang, [(max(0.0, min(1.0, p)), c) for p, c in stops]


def ends(ang, x, y, w, h):
    """Where a CSS gradient of that angle begins and ends in a box (y grows downwards)."""
    a = math.radians(ang)
    dx, dy = math.sin(a), -math.cos(a)
    ln = (abs(w * dx) + abs(h * dy)) / 2
    cx, cy = x + w / 2, y + h / 2
    return cx - dx * ln, cy - dy * ln, cx + dx * ln, cy + dy * ln
