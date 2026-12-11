"""
The analyser: what moves, where, what it is and what colour it wears.  Pure numpy on small frames (480 × 270, a
few per second) — a box without a graphics card runs a dozen cameras.

Per frame:
  1. grey, half size, slightly blurred; compared with a slowly learnt background
  2. changed pixels outside "ignore" and "privacy" areas (and inside "watch" areas when there are any) → blocks of
     8 × 8 → connected groups = moving things (blobs)
  3. blobs are followed from frame to frame (tracks): a track crossing a line, staying in a no-loitering area or
     entering a watched area makes an event
  4. tracks are named (person, vehicle, animal) by the AI model or the built-in people finder when the box has
     them, else by their shape; people get the colour of their top and bottom, vehicles their body colour
  5. the whole picture changing at once is light (a lamp, the infrared switching) — learnt at once, not motion;
     a picture that stays dark, flat or different for 10 s is a camera covered, sprayed or turned (tamper)
"""
import math
import time

import numpy as np

COLOR_NAMES = ["black", "white", "gray", "red", "orange", "yellow", "green", "blue", "purple", "pink", "brown"]
COLOR_RGB = {"black": "#1b1b1b", "white": "#f4f4f4", "gray": "#8c8c8c", "red": "#d01f2a", "orange": "#ef7d1a",
             "yellow": "#f2cf1d", "green": "#2f9a3a", "blue": "#1f5fd0", "purple": "#7b3fb5", "pink": "#ec6fae",
             "brown": "#7a4b23"}
BLOCK = 8


def poly_mask(points, w, h):
    """Boolean mask (h × w) of the polygon given in 0…1 coordinates."""
    if not points or len(points) < 3:
        return np.zeros((h, w), dtype=bool)
    ys, xs = np.mgrid[0:h, 0:w]
    px, py = (xs + 0.5) / w, (ys + 0.5) / h
    inside = np.zeros((h, w), dtype=bool)
    n = len(points)
    j = n - 1
    for i in range(n):
        xi, yi = points[i]
        xj, yj = points[j]
        cond = ((yi > py) != (yj > py)) & (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-9) + xi)
        inside ^= cond
        j = i
    return inside


def point_in_poly(x, y, points):
    inside, j = False, len(points) - 1
    for i in range(len(points)):
        xi, yi = points[i]
        xj, yj = points[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi:
            inside = not inside
        j = i
    return inside


def _side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def crosses(a, b, p, q):
    """Does the step p → q cross the segment a–b?  Returns +1 (left → right of a→b), -1 (the other way) or 0."""
    d1, d2 = _side(a, b, p), _side(a, b, q)
    d3, d4 = _side(p, q, a), _side(p, q, b)
    if (d1 >= 0) != (d2 >= 0) and (d3 >= 0) != (d4 >= 0):
        return 1 if d1 < 0 else -1
    return 0


# ------------------------------------------------------------------ colours
def rgb_to_hsv(px):
    px = px.astype(np.float32) / 255.0
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    mx, mn = px.max(-1), px.min(-1)
    d = mx - mn
    h = np.zeros_like(mx)
    m = d > 1e-6
    rm, gm, bm = m & (mx == r), m & (mx == g) & (mx != r), m & (mx == b) & (mx != r) & (mx != g)
    h[rm] = ((g[rm] - b[rm]) / d[rm]) % 6
    h[gm] = (b[gm] - r[gm]) / d[gm] + 2
    h[bm] = (r[bm] - g[bm]) / d[bm] + 4
    h = h * 60
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0)
    return h, s, mx


def color_names(px):
    """Names of the colours in an N × 3 array of RGB pixels: [(name, share), …], biggest first."""
    if px is None or len(px) < 12:
        return []
    h, s, v = rgb_to_hsv(px.reshape(-1, 3))
    names = np.full(h.shape, 2, dtype=np.int8)                 # gray
    names[(s < 0.20) & (v >= 0.78)] = 1                       # white
    names[v < 0.20] = 0                                       # black
    chroma = (s >= 0.20) & (v >= 0.20)
    hue = h
    names[chroma & ((hue < 14) | (hue >= 340))] = 3            # red
    names[chroma & (hue >= 14) & (hue < 40)] = 4               # orange
    names[chroma & (hue >= 40) & (hue < 70)] = 5               # yellow
    names[chroma & (hue >= 70) & (hue < 165)] = 6              # green
    names[chroma & (hue >= 165) & (hue < 255)] = 7             # blue
    names[chroma & (hue >= 255) & (hue < 290)] = 8             # purple
    names[chroma & (hue >= 290) & (hue < 340)] = 9             # pink
    names[chroma & ((hue < 40) | (hue >= 340)) & (v < 0.5) & (s > 0.35)] = 10   # dark red / orange = brown
    counts = np.bincount(names, minlength=11).astype(float)
    # grey and black are everywhere in shadows: a real colour that covers a fair part wins over them
    total = counts.sum()
    out = sorted(((COLOR_NAMES[i], c / total) for i, c in enumerate(counts) if c / total >= 0.12),
                 key=lambda x: -x[1])
    vivid = [c for c in out if c[0] not in ("gray", "black", "white")]
    if vivid and vivid[0][1] >= 0.22 and out[0][0] in ("gray", "black"):
        out.remove(vivid[0])
        out.insert(0, vivid[0])
    return [(n, round(sh, 2)) for n, sh in out[:3]]


def region_colors(frame, fg, box, y0, y1, x_margin=0.2):
    """Colours of a horizontal band of a box (fractions of its height), foreground pixels first."""
    H, W = frame.shape[:2]
    bx0, by0, bx1, by1 = box
    x0 = int((bx0 + (bx1 - bx0) * x_margin) * W)
    x1 = int((bx1 - (bx1 - bx0) * x_margin) * W)
    ya = int((by0 + (by1 - by0) * y0) * H)
    yb = int((by0 + (by1 - by0) * y1) * H)
    if x1 - x0 < 2 or yb - ya < 2:
        return []
    crop = frame[ya:yb, x0:x1]
    if fg is not None:
        fh, fw = fg.shape
        m = fg[int(ya * fh / H):max(int(ya * fh / H) + 1, int(yb * fh / H)),
               int(x0 * fw / W):max(int(x0 * fw / W) + 1, int(x1 * fw / W))]
        if m.size and m.mean() > 0.25:
            mm = np.repeat(np.repeat(m, max(1, crop.shape[0] // m.shape[0] + 1), 0),
                           max(1, crop.shape[1] // m.shape[1] + 1), 1)[:crop.shape[0], :crop.shape[1]]
            sel = crop[mm]
            if len(sel) > 30:
                return color_names(sel)
    return color_names(crop.reshape(-1, 3))


def attributes(frame, fg, box, cls):
    if cls == "person":
        up, low = region_colors(frame, fg, box, 0.18, 0.50), region_colors(frame, fg, box, 0.55, 0.92)
        return {"upper": up[0][0] if up else "", "lower": low[0][0] if low else "",
                "upper_all": up, "lower_all": low}
    col = region_colors(frame, fg, box, 0.15, 0.85, x_margin=0.1)
    return {"color": col[0][0] if col else "", "color_all": col}


# ------------------------------------------------------------------ tracks
class Track:
    _next = 1

    def __init__(self, blob, t):
        self.id = Track._next
        Track._next += 1
        self.box, self.area = blob["box"], blob["area"]
        self.first, self.last = t, t
        self.cls, self.conf, self.guess = "", 0.0, True
        self.path = [(t, *self.feet())]
        self.attrs, self.best_area, self.best_box = {}, 0.0, self.box
        self.inside = {}            # zone id → time entered
        self.fired = set()          # (kind, zone) already reported
        self.classified_at = 0.0
        self.event_open = False

    def feet(self):
        x0, y0, x1, y1 = self.box
        return ((x0 + x1) / 2, y1 if self.cls in ("person", "") else (y0 + y1) / 2)

    def centre(self):
        x0, y0, x1, y1 = self.box
        return (x0 + x1) / 2, (y0 + y1) / 2

    def update(self, blob, t):
        self.box, self.area, self.last = blob["box"], blob["area"], t
        self.path.append((t, *self.feet()))
        del self.path[:-40]

    def direction(self):
        if len(self.path) < 3:
            return ""
        (_, x0, y0), (_, x1, y1) = self.path[0], self.path[-1]
        dx, dy = x1 - x0, y1 - y0
        if math.hypot(dx, dy) < 0.05:
            return "standing"
        ang = math.degrees(math.atan2(dy, dx)) % 360
        return ["right", "down-right", "down", "down-left", "left", "up-left", "up", "up-right"][int((ang + 22.5) // 45) % 8]


class Analyzer:
    def __init__(self, width, height, zones=(), sensitivity=6, min_area=0.004, objects=(), classifier=None,
                 min_conf=0.45, fps=4):
        self.W, self.H = width, height
        self.sens, self.min_area, self.fps = sensitivity, max(0.0005, min_area), max(1, fps)
        self.want = set(objects or [])
        self.classifier, self.min_conf = classifier, min_conf
        self.bg = None
        self.tracks, self.ended = {}, []
        self.global_since, self.dark_since, self.tamper_open = None, None, False
        self.motion = 0.0
        self.set_zones(zones)

    # ------------------------------------------------------------ zones
    def set_zones(self, zones):
        gw, gh = (self.W // 2) - 1, (self.H // 2) - 1
        self.gw, self.gh = gw, gh
        self.zones = [z for z in zones if z.get("enabled", True)]
        watch = [z for z in self.zones if z["kind"] == "motion"]
        allowed = np.ones((gh, gw), dtype=bool)
        if watch:
            allowed[:] = False
            for z in watch:
                allowed |= poly_mask(z["points"], gw, gh)
        for z in self.zones:
            if z["kind"] in ("ignore", "privacy"):
                allowed &= ~poly_mask(z["points"], gw, gh)
        self.allowed = allowed
        self.allowed_frac = max(allowed.mean(), 1e-3)
        bw, bh = gw // BLOCK, gh // BLOCK
        self.bw, self.bh = bw, bh
        a = allowed[:bh * BLOCK, :bw * BLOCK].reshape(bh, BLOCK, bw, BLOCK).mean(axis=(1, 3))
        self.block_allowed = a > 0.3
        self.privacy = [z for z in self.zones if z["kind"] == "privacy"]

    # ------------------------------------------------------------ one frame
    def feed(self, frame, t=None):
        t = time.monotonic() if t is None else t
        out = {"t": t, "motion": 0.0, "blobs": [], "events": [], "tracks": [], "ended": [], "global": False}
        small = frame[::2, ::2].astype(np.float32)
        c = (small[:-1, :-1] + small[1:, :-1] + small[:-1, 1:] + small[1:, 1:]) * 0.25
        c = c[:self.gh, :self.gw]
        g = c[..., 0] * 0.299 + c[..., 1] * 0.587 + c[..., 2] * 0.114
        if self.bg is None or self.bg.shape != c.shape:
            self.bg = c.copy()
            return out
        thr = max(8.0, 50.0 - 4.2 * self.sens)
        # colour-aware: a red shirt in front of a green hedge has the same brightness but is plainly different
        diff = np.abs(c - self.bg).max(axis=2)
        changed = (diff > thr) & self.allowed
        frac = changed.sum() / (self.allowed.sum() or 1)
        mean, std = float(g.mean()), float(g.std())
        # ---- tamper: dark, flat, or the whole picture different for a long time
        if mean < 12 or std < 6:
            self.dark_since = self.dark_since or t
        else:
            self.dark_since = None
        if frac > 0.55:
            self.global_since = self.global_since or t
            out["global"] = True
            self.bg = c * 0.5 + self.bg * 0.5                   # light change: learn it fast
            self._age_tracks(t, out, force=True)
        else:
            self.global_since = None
        tampered = (self.dark_since and t - self.dark_since > 10) or (self.global_since and t - self.global_since > 10)
        if tampered and not self.tamper_open:
            self.tamper_open = True
            why = "covered or blinded" if self.dark_since else "moved or its view changed"
            out["events"].append({"kind": "tamper", "score": 1.0, "label": f"Camera {why}"})
        elif not tampered and self.tamper_open and not self.dark_since and not self.global_since:
            self.tamper_open = False
        if out["global"]:
            return out
        # ---- background: learn fast where nothing moves, slowly where something does
        a = np.where(changed, 0.01, 0.05).astype(np.float32)[..., None]
        self.bg += (c - self.bg) * a
        # ---- blocks → blobs
        bh, bw = self.bh, self.bw
        blocks = changed[:bh * BLOCK, :bw * BLOCK].reshape(bh, BLOCK, bw, BLOCK).mean(axis=(1, 3))
        active = (blocks > (0.30 - 0.018 * self.sens)) & self.block_allowed
        blobs = self._blobs(active)
        blobs = [b for b in blobs if b["area"] >= self.min_area]
        self.motion = min(1.0, sum(b["area"] for b in blobs) / self.allowed_frac)
        out["motion"], out["blobs"] = round(self.motion, 4), blobs
        self._track(blobs, t, frame, changed, out)
        self._absorb_still(c, t)
        return out

    def _absorb_still(self, g, t):
        """Something that has not moved for a long time (a parked car, the place a car left) becomes background —
        after the longest no-loitering time, so loitering is still seen."""
        hold = max([30] + [z.get("loiter_seconds", 20) + 10 for z in self.zones if z["kind"] == "loiter"])
        for tr in self.tracks.values():
            if t - tr.first < hold or len(tr.path) < 2:
                continue
            xs = [p[1] for p in tr.path[-12:]]
            ys = [p[2] for p in tr.path[-12:]]
            if max(xs) - min(xs) < 0.03 and max(ys) - min(ys) < 0.03:
                x0, y0, x1, y1 = tr.box
                ya, yb, xa, xb = int(y0 * self.gh), int(y1 * self.gh) + 1, int(x0 * self.gw), int(x1 * self.gw) + 1
                self.bg[ya:yb, xa:xb] = g[ya:yb, xa:xb]

    def _blobs(self, active):
        bh, bw = active.shape
        seen = np.zeros_like(active)
        blobs = []
        cells = np.argwhere(active)
        for y, x in cells:
            if seen[y, x]:
                continue
            stack, pts = [(y, x)], []
            seen[y, x] = True
            while stack:
                cy, cx = stack.pop()
                pts.append((cy, cx))
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1), (cy + 1, cx + 1),
                               (cy - 1, cx - 1), (cy + 1, cx - 1), (cy - 1, cx + 1)):
                    if 0 <= ny < bh and 0 <= nx < bw and active[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            ys = [p[0] for p in pts]
            xs = [p[1] for p in pts]
            box = (min(xs) / bw, min(ys) / bh, (max(xs) + 1) / bw, (max(ys) + 1) / bh)
            blobs.append({"box": box, "area": len(pts) / (bw * bh), "cells": len(pts)})
        # parts of one body often come apart: join blobs whose boxes touch
        merged = True
        while merged and len(blobs) > 1:
            merged = False
            for i in range(len(blobs)):
                for j in range(i + 1, len(blobs)):
                    a, b = blobs[i]["box"], blobs[j]["box"]
                    gap = 1.5 / bw
                    if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap * 1.8 <= b[3] and b[1] - gap * 1.8 <= a[3]:
                        blobs[i] = {"box": (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])),
                                    "area": blobs[i]["area"] + blobs[j]["area"], "cells": blobs[i]["cells"] + blobs[j]["cells"]}
                        del blobs[j]
                        merged = True
                        break
                if merged:
                    break
        return blobs

    # ------------------------------------------------------------ tracking and rules
    def _track(self, blobs, t, frame, changed, out):
        free = list(range(len(blobs)))
        for tr in sorted(self.tracks.values(), key=lambda x: -x.area):
            best, bd = None, 0.18
            cx, cy = tr.centre()
            for i in free:
                b = blobs[i]["box"]
                d = math.hypot((b[0] + b[2]) / 2 - cx, (b[1] + b[3]) / 2 - cy)
                if d < bd:
                    best, bd = i, d
            if best is not None:
                prev = tr.feet()
                tr.update(blobs[best], t)
                free.remove(best)
                self._rules(tr, prev, t, frame, changed, out)
        for i in free:
            tr = Track(blobs[i], t)
            self.tracks[tr.id] = tr
            self._rules(tr, None, t, frame, changed, out)
        self._age_tracks(t, out)
        out["tracks"] = [{"id": tr.id, "box": [round(v, 4) for v in tr.box], "cls": tr.cls, "conf": round(tr.conf, 2)}
                         for tr in self.tracks.values()]

    def _age_tracks(self, t, out, force=False):
        for tid in [k for k, tr in self.tracks.items() if force or t - tr.last > 1.6]:
            tr = self.tracks.pop(tid)
            out["ended"].append(tr)

    def _classify(self, tr, t, frame, changed):
        if t - tr.classified_at < (0.6 if tr.guess else 3.0) or t - tr.first < 0.4:
            return
        tr.classified_at = t
        cls, conf, guess, box = "", 0.0, True, tr.box
        if self.classifier is not None:
            try:
                res = self.classifier(frame, tr.box)
            except Exception:
                res = None
            if res:
                cls, conf, box = res[0], res[1], res[2] or tr.box
                guess = False
        if not cls:
            x0, y0, x1, y1 = tr.box
            wpx, hpx = (x1 - x0) * self.W, (y1 - y0) * self.H
            ratio = hpx / max(wpx, 1)
            if ratio >= 1.35 and tr.area < 0.35:
                cls, conf = "person", 0.40
            elif ratio <= 0.85 and tr.area >= 0.02:
                cls, conf = "vehicle", 0.35
        if cls and (conf >= tr.conf or tr.guess):
            tr.cls, tr.conf, tr.guess = cls, conf, guess
            if tr.area >= tr.best_area * 0.9:
                tr.best_area, tr.best_box = tr.area, box
                tr.attrs = attributes(frame, changed, box, cls)

    def _rules(self, tr, prev, t, frame, changed, out):
        self._classify(tr, t, frame, changed)
        want_ok = (not self.want) or tr.cls in self.want
        if tr.cls and tr.conf >= min(self.min_conf, 0.4 if tr.guess else 1) and want_ok and not tr.event_open \
                and t - tr.first >= 0.5:
            tr.event_open = True
            out["events"].append({"kind": tr.cls if tr.cls in ("person", "vehicle", "animal") else "motion",
                                  "track": tr.id, "box": tr.box, "score": tr.conf, "guess": tr.guess,
                                  "attrs": dict(tr.attrs, direction=tr.direction())})
        fx, fy = tr.feet()
        for z in self.zones:
            if z["kind"] == "line" and prev is not None and len(z["points"]) >= 2:
                if z.get("objects") and tr.cls not in z["objects"]:
                    continue
                way = crosses(z["points"][0], z["points"][1], prev, (fx, fy))
                if way:
                    d = "ab" if way > 0 else "ba"
                    if z.get("direction", "any") in ("any", d) and ("line", z["id"], d) not in tr.fired:
                        tr.fired.add(("line", z["id"], d))
                        out["events"].append({"kind": "line", "zone": z["id"], "track": tr.id, "box": tr.box,
                                              "score": max(tr.conf, 0.5), "attrs": dict(tr.attrs, cls=tr.cls, way=d)})
            elif z["kind"] in ("loiter", "motion") and len(z["points"]) >= 3:
                inside = point_in_poly(fx, fy, z["points"])
                if inside:
                    tr.inside.setdefault(z["id"], t)
                else:
                    tr.inside.pop(z["id"], None)
                    continue
                if z.get("objects") and tr.cls not in z["objects"]:
                    continue
                if z["kind"] == "loiter" and t - tr.inside[z["id"]] >= z.get("loiter_seconds", 20) \
                        and ("loiter", z["id"]) not in tr.fired:
                    tr.fired.add(("loiter", z["id"]))
                    out["events"].append({"kind": "loiter", "zone": z["id"], "track": tr.id, "box": tr.box,
                                          "score": max(tr.conf, 0.5),
                                          "attrs": dict(tr.attrs, cls=tr.cls, seconds=int(t - tr.inside[z["id"]]))})
                elif z["kind"] == "motion" and z.get("objects") and tr.cls and ("zone", z["id"]) not in tr.fired:
                    tr.fired.add(("zone", z["id"]))
                    out["events"].append({"kind": "zone", "zone": z["id"], "track": tr.id, "box": tr.box,
                                          "score": tr.conf, "attrs": dict(tr.attrs, cls=tr.cls)})


class SoundMeter:
    """Loudness of 8 kHz mono PCM in quarter seconds; a loud moment above the threshold is an event."""

    def __init__(self, threshold_db=-20.0, rate=8000):
        self.thr, self.n = threshold_db, rate // 4
        self.buf, self.loud, self.quiet_until, self.level = b"", 0, 0.0, -90.0

    def feed(self, data, t=None):
        t = time.monotonic() if t is None else t
        self.buf += data
        fired = None
        while len(self.buf) >= self.n * 2:
            chunk, self.buf = self.buf[:self.n * 2], self.buf[self.n * 2:]
            a = np.frombuffer(chunk, dtype="<i2").astype(np.float32)
            rms = float(np.sqrt(np.mean(a * a))) if a.size else 0
            self.level = 20 * math.log10(max(rms, 1) / 32768)
            self.loud = self.loud + 1 if self.level > self.thr else 0
            if self.loud >= 2 and t >= self.quiet_until:
                self.quiet_until = t + 10
                fired = {"kind": "sound", "score": min(1.0, (self.level - self.thr) / 20 + 0.5),
                         "label": f"Loud sound ({self.level:.0f} dBFS)", "attrs": {"db": round(self.level, 1)}}
        return fired
