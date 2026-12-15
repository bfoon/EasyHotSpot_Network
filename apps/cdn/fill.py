"""Filling the box from the sources TapTap ranked (apps/cdn/core.py).

Pieces come from several sources at once — the fastest first, the others in parallel ("they all download") — and
each is checked before it is kept:

* from another box: the encrypted piece as that box keeps it; its sha256 must be TapTap's encrypted fingerprint;
* from an origin (TapTap, a mirror, the vendor, the partner) or this box's own update cache: the plain piece, whose
  sha256 must be TapTap's plain fingerprint — then encrypted here (the same bytes every box makes) and checked again.

A source that sends a wrong piece, or keeps failing, is dropped for this file. At the end the whole file is decrypted
once and its sha256 compared with its name in the CDN: the company's file, byte for byte. The box then signs a
receipt for every box that gave it pieces — that is what those boxes are paid on."""
import hashlib
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request

from django.utils import timezone

from . import core as K
from . import crypto as C
from .models import CdnObject, CdnTransfer

log = logging.getLogger("ehs.cdn")
WORKERS = 4
PIECE_TIMEOUT = 30
MAX_FAILS = 3


class Bucket:
    """At most `mbps` for everything this box fetches (the owner's limit: the customers' line stays theirs)."""

    def __init__(self, mbps):
        self.rate = max(0.1, float(mbps)) * 1e6 / 8
        self.allow, self.at, self.lock = self.rate, time.monotonic(), threading.Lock()

    def take(self, n):
        while True:
            with self.lock:
                now = time.monotonic()
                self.allow = min(self.rate, self.allow + (now - self.at) * self.rate)
                self.at = now
                if self.allow >= n or self.allow >= self.rate:
                    self.allow -= n
                    return
                wait = (n - self.allow) / self.rate
            time.sleep(min(wait, 1.0))


class Source:
    def __init__(self, d):
        self.d, self.kind, self.url = d, d.get("kind", ""), (d.get("url") or "").rstrip("/")
        try:
            self.mbps = float(d.get("mbps") or 0)
        except (TypeError, ValueError):
            self.mbps = 0.0
        self.ticket, self.aid = d.get("ticket", ""), d.get("aid", "")
        self.bytes, self.secs, self.fails, self.bad, self.dead, self.err = 0, 0.0, 0, 0, False, ""
        self.tid = ""                                  # the ticket's id: what this box's receipt names
        if self.ticket:
            try:
                self.tid = json.loads(C.unb64(self.ticket.split(".", 1)[0])).get("i", "")
            except (ValueError, IndexError, AttributeError):
                pass

    @property
    def host(self):
        return self.url.split("//", 1)[-1].split("/", 1)[0][:200] if self.url else "this box"


PEERS = ("box", "local")


def plan(srcs):
    """(main, spare). TapTap lists the sources best first. The workers spread over the top ones of the same class —
    boxes, or origins when no box is near enough — that are at least half as fast as the best; the others only stand in
    when those fail. So TapTap's, a partner's or a vendor's bandwidth is used only when no box nearby can give it."""
    if not srcs:
        return [], []
    top = srcs[0]
    peer = top.kind in PEERS
    main = [x for x in srcs if (x.kind in PEERS) == peer and x.mbps >= top.mbps / 2]
    return main, [x for x in srcs if x not in main]


def _get(url, headers, timeout=PIECE_TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": "EasyHotSpot-CDN/1", "Accept-Encoding": "identity",
                                               **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def piece_from(src, o, i, key, salt):
    """Encrypted piece i of `o` from `src`, checked — or raises ValueError (wrong) / OSError (failed)."""
    m = o.manifest
    plain_fp, cipher_fp = C.split(m["plain"])[i], C.split(m["cipher"])[i]
    n = C.piece_len(o.size, i, o.chunk)
    if src.kind == "box":
        _st, data = _get(f"{src.url}/cdn/p/{o.oid}/{i}", {"X-CDN-Ticket": src.ticket})
        if C.sha(data) != cipher_fp:
            raise ValueError("a wrong piece")
        return data
    if src.kind == "local":
        from . import public
        plain = public.local_piece(o, i)
        if plain is None:
            raise OSError("not in this box's update cache any more")
    else:
        url = src.url + ((("&" if "?" in src.url else "?") + "t=" + src.ticket) if src.ticket else "")
        a = i * o.chunk
        st, plain = _get(url, {"Range": f"bytes={a}-{a + n - 1}"})
        if st == 200 and len(plain) == o.size:                       # an origin without ranges: the whole file
            plain = plain[a:a + n]
    if len(plain) != n or C.sha(plain) != plain_fp:
        raise ValueError("not the company's piece")
    sealed = C.seal(key, salt, i, plain)
    if C.sha(sealed) != cipher_fp:
        raise ValueError("encrypted differently")
    return sealed


def fill(o, s=None, store=None, still=None, bucket=None, workers=WORKERS):
    """Fill `o` from its sources. `still()` → False to stop (the line got busy): what arrived stays for next time.
    → the object, ready / filling / bad."""
    s = s or K.CdnSettings.get()
    store = store or K.pool(s)
    key = K.key(o.oid)
    if key is None:
        o.error = "Waiting for its key from TapTap (next sync)."
        o.save(update_fields=["error", "updated"])
        return o
    salt = o.manifest.get("salt")
    srcs = [Source(d) for d in (o.sources or [])]
    if not srcs:
        o.error = "No source yet — TapTap gives them at the next sync."
        o.save(update_fields=["error", "updated"])
        return o
    if hasattr(store, "place") and store.place(o) is None:
        o.error = "No room on the CDN's disks (or its disk is not there) — waiting."
        o.save(update_fields=["error", "updated"])
        return o
    todo = queue.Queue()
    for i in range(o.pieces):
        if not store.has(o.oid, i):
            todo.put(i)
    if todo.empty():
        return finish(o, store, srcs)
    o.state, o.error = "filling", ""
    o.save(update_fields=["state", "error", "updated"])
    bucket = bucket or Bucket(K.fill_limit_mbps(s))
    lock = threading.Lock()
    stop = threading.Event()

    main, spare = plan(srcs)

    def pick(w, tried):
        """Worker `w`'s source for its `tried`-th attempt at a piece: its own of the main sources first (the workers
        spread over them), then the other main ones, then the spares."""
        m = [x for x in main if not x.dead]
        if m:
            m = m[w % len(m):] + m[:w % len(m)]
        order = m + [x for x in spare if not x.dead]
        return order[tried % len(order)] if order else None

    def work(w):
        done = 0
        while not stop.is_set():
            try:
                i = todo.get_nowait()
            except queue.Empty:
                return
            tried = 0
            while not stop.is_set():
                src = pick(w, tried)
                if src is None:
                    stop.set()
                    break
                bucket.take(o.chunk)
                t0 = time.monotonic()
                try:
                    data = piece_from(src, o, i, key, salt)
                except ValueError as e:
                    with lock:
                        src.bad += 1
                        src.dead, src.err = True, str(e)        # one wrong piece: never again for this file
                    log.warning("cdn: %s sent %s of %s — dropped", src.host, e, o.name)
                    tried += 1
                    continue
                except (OSError, urllib.error.URLError) as e:
                    with lock:
                        src.fails += 1
                        src.err = str(getattr(e, "reason", e))[:200]
                        src.dead = src.dead or src.fails >= MAX_FAILS
                    tried += 1
                    continue
                store.put(o.oid, i, data)
                with lock:
                    src.bytes += C.piece_len(o.size, i, o.chunk)
                    src.secs += time.monotonic() - t0
                done += 1
                break
            if still is not None and done % 8 == 0 and not still():
                stop.set()
    threads = [threading.Thread(target=work, args=(w,), daemon=True) for w in range(max(1, min(workers, o.pieces)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for src in srcs:                               # what TapTap learns the speeds from
        if src.bytes or src.fails or src.bad:
            CdnTransfer.objects.create(oid=o.oid, name=o.name[:200], kind=src.kind[:8], aid=src.aid[:32],
                                       host=src.host, bytes=src.bytes, secs=round(src.secs, 3),
                                       ok=not src.bad and src.fails < MAX_FAILS, error=src.err[:200])
    o.have = store.count(o.oid)
    if o.have < o.pieces:
        o.state = "filling"
        o.error = "" if stop.is_set() and any(not x.dead for x in srcs) else \
            "Every source failed — TapTap gives new ones at the next sync."
        o.save(update_fields=["have", "state", "error", "updated"])
        _receipts(o, srcs)
        return o
    return finish(o, store, srcs)


def finish(o, store, srcs=()):
    """Every piece is here: the whole file, decrypted once, must be the company's (its sha256 is its name)."""
    key = K.key(o.oid)
    salt = o.manifest.get("salt")
    whole = hashlib.sha256()
    for i in range(o.pieces):
        plain = C.unseal(key, salt, i, store.get(o.oid, i) or b"") if key else None
        if plain is None:
            store.drop(o.oid)
            o.state, o.have, o.error = "bad", 0, f"Piece {i} did not open with TapTap's key — fetched again."
            o.save(update_fields=["state", "have", "error", "updated"])
            return o
        whole.update(plain)
    if whole.hexdigest() != o.oid:
        store.drop(o.oid)
        o.state, o.have, o.error = "bad", 0, "Not the company's file as a whole — fetched again."
        o.save(update_fields=["state", "have", "error", "updated"])
        return o
    o.state, o.have, o.error, o.ready_at = "ready", o.pieces, "", timezone.now()
    o.save(update_fields=["state", "have", "error", "ready_at", "updated"])
    _receipts(o, srcs)
    try:
        if o.kind == "public":
            from . import public
            public.seed(o, store)
        elif o.kind == "release":
            K.write_release(o, store)
    except Exception:                              # noqa: BLE001 — the file is ready either way
        log.exception("cdn: after %s", o.name)
    return o


def _receipts(o, srcs):
    """A signed receipt for every box that gave pieces — kept for TapTap, and handed to the giving box."""
    for src in srcs:
        if src.kind != "box" or not src.bytes or not src.tid:
            continue
        tok = K.receipt(o, src.aid, src.tid, src.bytes)
        try:
            req = urllib.request.Request(f"{src.url}/cdn/r", data=tok.encode(), method="POST",
                                         headers={"Content-Type": "text/plain"})
            urllib.request.urlopen(req, timeout=5).close()
        except (OSError, urllib.error.URLError):
            pass                                   # TapTap gets it from this box anyway


def fill_some(s=None, store=None, budget_s=600, still=None):
    """Fill what is waiting, the most important first, while the line stays quiet and for at most `budget_s`."""
    s = s or K.CdnSettings.get()
    if not s.enabled:
        return []
    store = store or K.pool(s)
    if not hasattr(store, "place") and store.free() < K.LOW_DISK:
        log.warning("cdn: the disk is nearly full — no filling")
        return []
    end = time.monotonic() + budget_s

    def go_on():
        return time.monotonic() < end and (still() if still else K.quiet(s))
    done = []
    for o in CdnObject.objects.filter(state__in=("queued", "filling")).order_by("-priority", "size"):
        if not go_on():
            break
        if not hasattr(store, "place") and store.used() + (o.size - store.count(o.oid) * o.chunk) > s.space_gb * K.GB:
            continue                                   # one folder: its own limit (the pool chooses a disk with room)
        done.append(fill(o, s, store, still=go_on))
    return done
