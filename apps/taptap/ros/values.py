"""RouterOS value formats: durations ("1w2d3h4m5s", "01:30:00"), rates ("2M/4M"), booleans."""
import re

_UNIT = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
_PART = re.compile(r"(\d+(?:\.\d+)?)(w|d|h|m|s|ms)")


def parse_duration(value):
    """Seconds (int) or None. Accepts 1w2d, 1h30m, 01:30:00, 1d02:00:00, 3600, 0s, 'none'."""
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in ("", "none", "never", "0", "0s", "00:00:00"):
        return None if v in ("", "none", "never") else 0
    total = 0.0
    m = re.match(r"^(?:(\d+)w)?(?:(\d+)d)?(\d+):(\d{1,2}):(\d{1,2})$", v)
    if m:
        w, d, h, mi, s = (int(x or 0) for x in m.groups())
        return w * 604800 + d * 86400 + h * 3600 + mi * 60 + s
    if re.fullmatch(r"\d+", v):
        return int(v)
    pos = 0
    for mm in _PART.finditer(v):
        if mm.start() != pos:
            raise ValueError(f"invalid time value: {value}")
        num, unit = float(mm.group(1)), mm.group(2)
        total += num / 1000 if unit == "ms" else num * _UNIT[unit]
        pos = mm.end()
    if pos != len(v):
        raise ValueError(f"invalid time value: {value}")
    return int(total)


def fmt_duration(seconds):
    s = int(seconds or 0)
    if s <= 0:
        return "0s"
    out = ""
    for unit in ("w", "d", "h", "m", "s"):
        n, s = divmod(s, _UNIT[unit])
        if n:
            out += f"{n}{unit}"
    return out


def parse_rate(value):
    """'512k/2M' -> (upload_kbps, download_kbps). RouterOS: rx (from client) / tx (to client)."""
    if not value:
        return 0, 0
    first = str(value).strip().split()[0]
    parts = first.split("/")
    rx = _bits(parts[0])
    tx = _bits(parts[1]) if len(parts) > 1 else rx
    return rx // 1000, tx // 1000


def _bits(token):
    t = token.strip().lower()
    if not t:
        return 0
    mult = 1
    if t[-1] in "kmg":
        mult = {"k": 1000, "m": 1000_000, "g": 1000_000_000}[t[-1]]
        t = t[:-1]
    return int(float(t) * mult)


def fmt_rate(up_kbps, down_kbps):
    def one(k):
        k = int(k or 0)
        if k and k % 1000 == 0:
            return f"{k // 1000}M"
        return f"{k}k"
    if not up_kbps and not down_kbps:
        return ""
    return f"{one(up_kbps)}/{one(down_kbps)}"


def ros_bool(v):
    return str(v).strip().lower() in ("yes", "true", "1", "on")


def yesno(b):
    return "true" if b else "false"
