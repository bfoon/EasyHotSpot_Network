"""Small geometry, in metres."""
import math


def dist(a, b, c, d):
    k = math.pi / 180
    h = math.sin((c - a) * k / 2) ** 2 + math.cos(a * k) * math.cos(c * k) * math.sin((d - b) * k / 2) ** 2
    return 12_742_000 * math.asin(min(1, math.sqrt(h)))


def inside(z, lat, lon):
    s = z.shape
    if len(s) < 3:
        return dist(z.lat, z.lon, lat, lon) <= z.r
    yes, j = False, len(s) - 1
    for i in range(len(s)):
        (y1, x1), (y2, x2) = s[i], s[j]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            yes = not yes
        j = i
    return yes


def thin(p, most=220):
    """A line with as few points as it needs (Douglas-Peucker, without recursion). p: [[lat, lon, …], …]"""
    if len(p) <= 2:
        return p
    k = math.cos(math.radians(p[0][0]))

    def far(q, a, b):
        x1, y1, x2, y2, x, y = a[1] * k, a[0], b[1] * k, b[0], q[1] * k, q[0]
        d = (x2 - x1) ** 2 + (y2 - y1) ** 2
        t = max(0, min(1, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / d)) if d else 0
        return math.hypot(x - x1 - t * (x2 - x1), y - y1 - t * (y2 - y1)) * 111_320
    tol = 6
    while True:
        keep, todo = {0, len(p) - 1}, [(0, len(p) - 1)]
        while todo:
            a, b = todo.pop()
            if b - a < 2:
                continue
            i = max(range(a + 1, b), key=lambda i: far(p[i], p[a], p[b]))
            if far(p[i], p[a], p[b]) > tol:
                keep.add(i)
                todo += [(a, i), (i, b)]
        if len(keep) <= most:
            return [p[i] for i in sorted(keep)]
        tol *= 1.8
