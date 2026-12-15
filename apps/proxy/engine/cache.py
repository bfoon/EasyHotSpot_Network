"""The proxy's disk cache.

Two kinds of things are kept:
  * web objects — a whole response (head + body), fresh for as long as the site says (Cache-Control, Expires,
    or a cautious guess from Last-Modified), checked again with the site (If-None-Match) when stale;
  * downloads — big update files cut in 1 MiB slices (like a game LAN's "lancache"): Windows Update and phones ask
    for byte ranges, a slice is fetched once and served to every device after, a download that was stopped
    halfway keeps what it already got.

Everything lives under one folder; the oldest-used things go first when it is over its size."""
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from email.utils import parsedate_to_datetime

SLICE = 1 << 20


def _h(key):
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


def _date(v):
    try:
        return parsedate_to_datetime(v).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def cache_control(headers):
    out = {}
    for v in headers.all("cache-control"):
        for part in v.split(","):
            k, _, val = part.strip().partition("=")
            if k:
                out[k.lower()] = val.strip().strip('"')
    return out


def lifetime(headers, now=None):
    """Seconds a response stays fresh, 0 = keep but check first, None = do not keep."""
    now = now or time.time()
    cc = cache_control(headers)
    if "no-store" in cc or "private" in cc:
        return None
    validators = headers.has("etag") or headers.has("last-modified")
    if "no-cache" in cc:
        return 0 if validators else None
    for k in ("s-maxage", "max-age"):
        if k in cc:
            try:
                return max(0, int(cc[k]))
            except ValueError:
                return 0 if validators else None
    exp = headers.get("expires")
    if exp:
        e, d = _date(exp), _date(headers.get("date")) or now
        return max(0, int(e - d)) if e else 0
    lm = _date(headers.get("last-modified"))
    if lm:
        d = _date(headers.get("date")) or now
        return max(0, min(86400, int((d - lm) / 10)))   # 10% of its age, at most a day
    return 0 if validators else None


def encoding_class(accept_encoding):
    ae = (accept_encoding or "").lower()
    return "br" if "br" in ae else "gzip" if "gzip" in ae else "id"


class Store:
    def __init__(self, root, max_bytes):
        self.root = root
        self.max_bytes = max_bytes
        self.lock = threading.Lock()
        self.units = {}            # unit id → [size, last used, kind]
        self.total = 0
        os.makedirs(os.path.join(root, "web"), exist_ok=True)
        os.makedirs(os.path.join(root, "dl"), exist_ok=True)
        self._scan()

    # ---------------------------------------------------------------- index
    def _scan(self):
        for kind in ("web", "dl"):
            base = os.path.join(self.root, kind)
            for sub in os.listdir(base):
                d = os.path.join(base, sub)
                if not os.path.isdir(d):
                    continue
                for name in os.listdir(d):
                    p = os.path.join(d, name)
                    if kind == "web" and name.endswith(".meta"):
                        h = name[:-5]
                        body = os.path.join(d, h + ".body")
                        if os.path.exists(body):
                            self._add(f"web/{h}", os.path.getsize(body) + os.path.getsize(p), os.path.getmtime(p),
                                      "web")
                        else:
                            _rm(p)
                    elif kind == "web" and name.endswith(".tmp"):
                        _rm(p)
                    elif kind == "dl" and os.path.isdir(p):
                        size = sum(os.path.getsize(os.path.join(p, f)) for f in os.listdir(p))
                        self._add(f"dl/{name}", size, os.path.getmtime(p), "dl")

    def _add(self, unit, size, used, kind):
        old = self.units.get(unit)
        if old:
            self.total -= old[0]
        self.units[unit] = [size, used, kind]
        self.total += size

    def _drop(self, unit):
        u = self.units.pop(unit, None)
        if u:
            self.total -= u[0]
        kind, h = unit.split("/", 1)
        if kind == "web":
            d = os.path.join(self.root, "web", h[:2])
            _rm(os.path.join(d, h + ".meta"))
            _rm(os.path.join(d, h + ".body"))
        else:
            shutil.rmtree(os.path.join(self.root, "dl", h[:2], h), ignore_errors=True)

    def touch(self, unit):
        u = self.units.get(unit)
        if u:
            u[1] = time.time()

    def trim(self):
        """Oldest-used first until there is 10% room."""
        with self.lock:
            if self.total <= self.max_bytes:
                return 0
            goal, gone = int(self.max_bytes * 0.9), 0
            for unit, _ in sorted(self.units.items(), key=lambda kv: kv[1][1]):
                if self.total <= goal:
                    break
                self._drop(unit)
                gone += 1
            return gone

    def clear(self, kind=None):
        with self.lock:
            for unit in [u for u, v in self.units.items() if kind is None or v[2] == kind]:
                self._drop(unit)

    def summary(self):
        with self.lock:
            web = [v for v in self.units.values() if v[2] == "web"]
            dl = [v for v in self.units.values() if v[2] == "dl"]
        return {"bytes": self.total, "max": self.max_bytes, "web_items": len(web),
                "web_bytes": sum(v[0] for v in web), "dl_items": len(dl), "dl_bytes": sum(v[0] for v in dl)}

    # ---------------------------------------------------------------- web objects
    def web_key(self, host, port, target, accept_encoding):
        return f"http://{host.lower()}:{port}{target}#{encoding_class(accept_encoding)}"

    def _web_paths(self, key):
        h = _h(key)
        d = os.path.join(self.root, "web", h[:2])
        return h, d, os.path.join(d, h + ".meta"), os.path.join(d, h + ".body")

    def get_web(self, key):
        h, _d, meta, body = self._web_paths(key)
        try:
            with open(meta) as f:
                m = json.load(f)
        except (OSError, ValueError):
            return None
        if not os.path.exists(body):
            return None
        m["body"] = body
        m["unit"] = f"web/{h}"
        self.touch(m["unit"])
        return m

    def refresh_web(self, key, headers, life):
        """A 304 from the site: the copy is good again for `life` seconds (and takes the new validators)."""
        _h_, _d, meta, _b = self._web_paths(key)
        try:
            with open(meta) as f:
                m = json.load(f)
        except (OSError, ValueError):
            return None
        stored = dict((k.lower(), [k, v]) for k, v in m["headers"])
        for k in ("etag", "last-modified", "expires", "cache-control", "date"):
            v = headers.get(k)
            if v:
                stored[k] = [k.title() if k != "etag" else "ETag", v]
        m["headers"] = list(stored.values())
        m["stored"], m["life"] = time.time(), life
        _write_json(meta, m)
        return m

    def writer(self, key, status, reason, headers, life):
        h, d, meta, body = self._web_paths(key)
        return WebWriter(self, h, d, meta, body, {"status": status, "reason": reason, "headers": headers,
                                                   "stored": time.time(), "life": life, "key": key})

    def drop_web(self, key):
        h = _h(key)
        with self.lock:
            self._drop(f"web/{h}")

    # ---------------------------------------------------------------- download slices
    def _dl_dir(self, key):
        h = _h(key)
        return h, os.path.join(self.root, "dl", h[:2], h)

    def dl_meta(self, key, max_age=None):
        h, d = self._dl_dir(key)
        try:
            with open(os.path.join(d, "meta.json")) as f:
                m = json.load(f)
        except (OSError, ValueError):
            return None
        if max_age and time.time() - m.get("stored", 0) > max_age:
            with self.lock:
                self._drop(f"dl/{h}")
            return None
        m["unit"] = f"dl/{h}"
        self.touch(m["unit"])
        return m

    def dl_start(self, key, total, headers, etag, last_modified, host=None):
        h, d = self._dl_dir(key)
        os.makedirs(d, exist_ok=True)
        m = {"key": key, "total": total, "headers": headers, "etag": etag, "lm": last_modified,
             "stored": time.time()}
        if host:                        # where it came from: the TapTap CDN checks it there (apps/cdn/public.py)
            m["host"] = host
        _write_json(os.path.join(d, "meta.json"), m)
        with self.lock:
            self._add(f"dl/{h}", self.units.get(f"dl/{h}", [0])[0], time.time(), "dl")
        m["unit"] = f"dl/{h}"
        return m

    def slice_path(self, key, n):
        _h_, d = self._dl_dir(key)
        p = os.path.join(d, f"s{n}")
        return p if os.path.exists(p) else None

    def put_slice(self, key, n, data):
        h, d = self._dl_dir(key)
        if not os.path.isdir(d):
            return
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".s")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(d, f"s{n}"))
        with self.lock:
            u = self.units.get(f"dl/{h}")
            if u:
                u[0] += len(data)
                u[1] = time.time()
                self.total += len(data)

    def drop_dl(self, key):
        h, _d = self._dl_dir(key)
        with self.lock:
            self._drop(f"dl/{h}")


class WebWriter:
    """Writes a response body to a temporary file; it becomes a cache entry only if the whole body arrived."""

    def __init__(self, store, h, d, meta, body, m, limit=None):
        self.store, self.h, self.d, self.meta, self.body, self.m = store, h, d, meta, body, m
        os.makedirs(d, exist_ok=True)
        fd, self.tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
        self.f = os.fdopen(fd, "wb")
        self.size = 0
        self.ok = True

    def write(self, b, limit):
        if not self.ok:
            return
        self.size += len(b)
        if self.size > limit:
            self.abort()
            return
        self.f.write(b)

    def commit(self):
        if not self.ok:
            return False
        self.f.close()
        self.m["size"] = self.size
        os.replace(self.tmp, self.body)
        _write_json(self.meta, self.m)
        with self.store.lock:
            self.store._add(f"web/{self.h}", self.size, time.time(), "web")
        self.ok = False
        return True

    def abort(self):
        if self.ok:
            self.ok = False
            try:
                self.f.close()
            except OSError:
                pass
            _rm(self.tmp)


def _write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".m")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
