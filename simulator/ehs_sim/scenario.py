"""Scenario files (TOML): who shows up, how fast, and for how long."""
import os
import re

try:
    import tomllib
except ImportError:          # Python < 3.11
    tomllib = None

HERE = os.path.join(os.path.dirname(__file__), "scenarios")


def seconds(v, default=0):
    if v in (None, ""):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    total, found = 0.0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([smhd]?)", str(v).lower()):
        found = True
        total += float(num) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return total if found else default


def span(v, default=(120, 600)):
    if not v:
        return default
    if isinstance(v, (list, tuple)):
        return seconds(v[0]), seconds(v[1])
    parts = re.split(r"\s*(?:-|to|\.\.)\s*", str(v))
    if len(parts) == 2:
        return seconds(parts[0]), seconds(parts[1])
    s = seconds(v)
    return s, s


DEFAULTS = {"name": "Custom", "icon": "🧪", "description": "", "devices": 20, "arrival": "ramp", "ramp": "60s",
            "duration": "5m", "session": "2m-4m", "plan": "", "mix": {"browser": 100}, "options": {}}


def normalise(d):
    sc = dict(DEFAULTS)
    sc.update({k: v for k, v in d.items() if v is not None})
    sc["devices"] = max(1, min(int(sc["devices"]), 20000))
    sc["ramp_s"] = seconds(sc["ramp"], 60)
    sc["duration_s"] = max(30, seconds(sc["duration"], 300))
    sc["session_s"] = span(sc["session"])
    mix = {k: float(v) for k, v in (sc.get("mix") or {}).items() if float(v) > 0}
    sc["mix"] = mix or {"browser": 100.0}
    return sc


def load(path_or_name):
    if tomllib is None:
        raise RuntimeError("Python 3.11+ is needed to read scenario files")
    path = path_or_name
    if not os.path.exists(path):
        path = os.path.join(HERE, f"{path_or_name}.toml")
    with open(path, "rb") as f:
        d = tomllib.load(f)
    d["key"] = os.path.splitext(os.path.basename(path))[0]
    return normalise(d)


def catalogue():
    out = []
    for fn in sorted(os.listdir(HERE)):
        if fn.endswith(".toml"):
            try:
                sc = load(os.path.join(HERE, fn))
            except Exception as e:      # a broken file must not hide the others
                sc = {"key": fn[:-5], "name": fn, "description": f"cannot read: {e}", "devices": 0, "mix": {}}
            out.append({k: sc.get(k) for k in ("key", "name", "icon", "description", "devices", "arrival", "ramp",
                                               "duration", "session", "mix", "options")})
    order = ["smoke-test", "cafe", "market-day", "payday", "evening-streaming", "stadium-rush", "red-team",
             "outbreak", "city-scale"]
    return sorted(out, key=lambda s: order.index(s["key"]) if s["key"] in order else 99)


def allocate(mix, total):
    """Percentages -> whole device counts that add up to `total` (largest remainder)."""
    s = sum(mix.values()) or 1
    raw = {k: v * total / s for k, v in mix.items()}
    counts = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - counts[k], reverse=True)[:total - sum(counts.values())]:
        counts[k] += 1
    for k, v in mix.items():           # anything asked for at all gets at least one device
        if v > 0 and counts[k] == 0 and total >= len(mix):
            big = max(counts, key=counts.get)
            counts[big] -= 1
            counts[k] = 1
    return {k: v for k, v in counts.items() if v}
