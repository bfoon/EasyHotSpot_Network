"""
TapTap CDN on the box — lend disk space, get paid for what the box delivers.

The owner switches it on (System › TapTap CDN) and lends some disk space. From then on TapTap runs it (TapTap's
core/cdn.py), and the box:

* **keeps files encrypted** (``Store``): each file in 1 MiB pieces, each piece AES-256-GCM under the file's own key.
  The keys come from TapTap at each sync and live only in memory (``/dev/shm``, gone at power-off) — whoever takes the
  disk out, or browses it, sees nothing but encrypted pieces;
* **syncs every 5 minutes** (``sync``): says what it lends and holds, whether its internet line is quiet, what it
  delivered; gets back its month so far, the keys, and its plan — what to fetch, from where (the fastest sources
  first, with TapTap's signed tickets), what to drop;
* **fills only when its line is quiet** (apps/cdn/fill.py) — from several sources at once, every piece checked against
  the fingerprint TapTap took at the file's origin (the company's own server) before it is kept;
* **serves** (apps/cdn/server.py): its own customers (TapTap sends them here; ``/cdn/o/…`` through the box's web
  server), and other boxes (encrypted pieces as they are, on its CDN port, with TapTap's tickets);
* **shares its update cache** (apps/cdn/public.py): Windows, Android, Apple and game updates it holds whole are
  checked by TapTap against the vendor and then go to other boxes; the ones it gets this way go into its update cache.
"""
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from . import crypto as C
from .models import CdnObject, CdnReceipt, CdnServed, CdnSettings, CdnTransfer

log = logging.getLogger("ehs.cdn")
GB = 10 ** 9
SYNC_EVERY = 300
PATH_SYNC = "/api/cdn/v1/sync"
PATH_SOURCES = "/api/cdn/v1/sources"
LOW_DISK = 2 * GB                   # never fill a disk below this much free space
FEW = 3                             # customers online: few enough to fill when the line's speed is unknown
RELEASES = "cdn-release"            # the newest release, plain, for the updater (it checks it with TapTap itself)


class CdnError(Exception):
    pass


# ─────────────────────────── where things live ───────────────────────────
def folder(s=None):
    s = s or CdnSettings.get()
    return s.folder or os.environ.get("EHS_CDN_DIR") or str(settings.DATA_DIR / "cdn")


def pool(s=None):
    """Where the CDN's files are: the disks the owner lent (apps/cdn/disks.py) — the first one made from the old
    single folder when there is none yet."""
    from . import disks
    if not disks.CdnDisk.objects.exists():
        disks.first_disk_for(s or CdnSettings.get())
    return disks.pool()


def keys_dir():
    return getattr(settings, "CDN_KEYS_DIR", None) or os.environ.get("EHS_CDN_KEYS") or "/dev/shm/ehs-cdn"


def release_dir():
    return str(settings.DATA_DIR / RELEASES)


class Store:
    """Encrypted pieces on disk: <folder>/<oid[:2]>/<oid>/<n>. Nothing in here can be read without TapTap's key."""

    def __init__(self, root=None):
        self.root = root or folder()

    def dir(self, oid):
        return os.path.join(self.root, oid[:2], oid)

    def path(self, oid, i):
        return os.path.join(self.dir(oid), str(int(i)))

    def has(self, oid, i):
        return os.path.exists(self.path(oid, i))

    def get(self, oid, i):
        try:
            with open(self.path(oid, i), "rb") as f:
                return f.read()
        except OSError:
            return None

    def put(self, oid, i, data):
        d = self.dir(oid)
        os.makedirs(d, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".p")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, self.path(oid, i))

    def count(self, oid):
        try:
            return sum(1 for n in os.listdir(self.dir(oid)) if n.isdigit())
        except OSError:
            return 0

    def drop(self, oid):
        shutil.rmtree(self.dir(oid), ignore_errors=True)

    def used(self):
        total = 0
        for base, _dirs, files in os.walk(self.root):
            for n in files:
                try:
                    total += os.path.getsize(os.path.join(base, n))
                except OSError:
                    pass
        return total

    def free(self):
        try:
            os.makedirs(self.root, mode=0o700, exist_ok=True)
            return shutil.disk_usage(self.root).free
        except OSError:
            return 0


# ─────────────────────────── keys: in memory only ───────────────────────────
_klock = threading.Lock()


def _kpath():
    return os.path.join(keys_dir(), "keys.json")


def _kread():
    try:
        with open(_kpath()) as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _kwrite(data):
    d = keys_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".k")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _kpath())


def key(oid):
    v = _kread().get(oid)
    try:
        return C.unb64(v) if v else None
    except ValueError:
        return None


def keep_keys(new, only=None):
    """Remember these keys (b64). `only`: forget every key not in it (files dropped, the box left)."""
    with _klock:
        data = _kread()
        data.update({k: v for k, v in (new or {}).items() if C.is_hex64(k) and isinstance(v, str)})
        if only is not None:
            data = {k: v for k, v in data.items() if k in only}
        _kwrite(data)


def forget_keys():
    with _klock:
        try:
            os.remove(_kpath())
        except OSError:
            pass


# ─────────────────────────── is the line quiet? ───────────────────────────
def line_kbps():
    from apps.network.models import WanLink
    return sum(w.down_kbps for w in WanLink.objects.filter(enabled=True, is_up=True)) or 0


def busy_percent():
    """How much of the internet line the customers use right now (0-100)."""
    from django.db.models import Sum

    from apps.hotspot.models import Session
    cap = line_kbps() * 1000
    if not cap:
        return 0
    used = Session.objects.filter(status="active").aggregate(s=Sum("rate_down_bps"))["s"] or 0
    return max(0, min(100, round(100 * used / cap)))


def quiet(s=None, now=None):
    s = s or CdnSettings.get()
    if s.quiet_mode == "always":
        return True
    h = timezone.localtime(now or timezone.now()).hour
    if s.quiet_mode == "hours":
        a, b = s.quiet_from % 24, s.quiet_to % 24
        return (a <= h < b) if a < b else (h >= a or h < b) if a != b else True
    if not line_kbps():                 # the line's speed was never set: judge by the customers and the night
        from apps.hotspot.models import Session
        return Session.objects.filter(status="active").count() <= FEW or h < 6
    return busy_percent() < s.busy_percent


def fill_limit_mbps(s=None):
    """What filling may take: the owner's limit, else half the line (20 Mbit/s when its speed was never set)."""
    s = s or CdnSettings.get()
    line = line_kbps()
    return s.fill_mbps or (max(2, line // 2000) if line else 20)


def serve_limit_mbps(s=None):
    s = s or CdnSettings.get()
    line = line_kbps()
    return s.serve_mbps or (max(1, line // 4000) if line else 10)


# ─────────────────────────── can other boxes reach this one? ───────────────────────────
def check_reach(s=None):
    """A public address on a WAN port, or the port opened on the internet router (UPnP / NAT-PMP). TapTap tries it
    itself too before it sends any box here."""
    s = s or CdnSettings.get()
    out = {"reachable": False, "how": "none", "public_ip": "", "at": int(time.time())}
    try:
        from apps.link.services import reach as R
        wans = R.wan_ifaces()
        for _name, iface in wans:
            ip = R.iface_ipv4(iface)
            if ip and R.classify(ip) == "public":
                return {**out, "reachable": True, "how": "public", "public_ip": ip}
        if s.open_router and wans:
            first = R.iface_ipv4(wans[0][1])
            gw = R.default_gateway(wans[0][1])
            m = (R.natpmp_map(gw, s.port, proto="TCP") if gw else None) or (
                R.upnp_map(first, s.port, proto="TCP", what="EasyHotSpot TapTap CDN") if first else None)
            if m:
                return {**out, "reachable": True, "how": m.get("method", "upnp").lower(),
                        "public_ip": m.get("public_ip") or ""}
    except Exception as e:                      # noqa: BLE001 — never stops the sync
        out["error"] = str(e)[:120]
    return out


# ─────────────────────────── TapTap ───────────────────────────
def _post(path, body, timeout=30):
    from apps.taptap import fleet
    raw = json.dumps(body, separators=(",", ":")).encode()
    req = urllib.request.Request(fleet.base_url() + path, data=raw, method="POST",
                                 headers={"Content-Type": "application/json", "X-EHS-Signature": fleet.sign(raw),
                                          "User-Agent": "EasyHotSpot-CDN/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("error")
        except ValueError:
            msg = None
        raise CdnError(msg or f"TapTap answered {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CdnError(f"TapTap can't be reached: {getattr(e, 'reason', e)}")


def _ident():
    from apps.taptap import fleet
    _priv, pub = fleet.keys()
    return {"v": 1, "aid": fleet.appliance_id(), "pub": pub, "ts": int(time.time())}


def my_aid():
    from apps.taptap import fleet
    return fleet.appliance_id()


def signer():
    """The box's own Ed25519 key (the fleet check-in key) — it signs the receipts of what other boxes gave it."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from apps.taptap import fleet
    priv, _pub = fleet.keys()
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(priv))


def serve_url():
    from apps.hotspot.models import HotspotSettings
    host = HotspotSettings.get().portal_host or "login.hotspot"
    return f"http://{host}"


def version():
    try:
        from apps.updates.services import installed
        return str((installed() or {}).get("commit") or "")[:40]
    except Exception:                           # noqa: BLE001
        return ""


SERVING = {"n": 0}                              # box-to-box fills being served now (apps/cdn/server.py)


def payload(s, store, now=None):
    from . import public
    from . import disks
    # a disk that is not there: its files are not offered (TapTap is told they are gone if it stays away)
    have = list(CdnObject.objects.filter(state="ready").exclude(disk__status="missing").values_list("oid", flat=True))
    filling = {o.oid: store.count(o.oid) for o in CdnObject.objects.filter(state__in=("queued", "filling"))}
    dropped = list(CdnObject.objects.filter(state="dropped", dropped_reported=False).values_list("oid", flat=True))
    reach = s.reach or {}
    q = quiet(s, now)
    node = {"on": s.enabled, "space_gb": disks.total_gb() if hasattr(store, "place") else s.space_gb,
            "used": store.used(), "free": store.free(), "port": s.port,
            "disks": [{k: d[k] for k in ("gb", "ssd", "mbps", "status", "role")} for d in disks.summary()]
            if hasattr(store, "place") else [],
            "reachable": bool(reach.get("reachable")) and s.serve_peers, "reach": reach.get("how", ""),
            "public_ip": reach.get("public_ip", ""), "serve_url": serve_url(), "peers": s.serve_peers,
            "quiet": q, "busy": busy_percent(), "fill_mbps": fill_limit_mbps(s), "serve_mbps": serve_limit_mbps(s),
            "serving": SERVING["n"], "payout": s.payout, "wave_number": s.wave_number, "wave_name": s.wave_name,
            "version": version()}
    served = {r.tid: r.bytes for r in CdnServed.objects.exclude(bytes=F("reported_bytes"))[:2000]}
    receipts = list(CdnReceipt.objects.filter(reported=False).values_list("token", flat=True)[:500])
    transfers = [{"kind": t.kind, "aid": t.aid, "oid": t.oid, "bytes": t.bytes, "secs": t.secs, "ok": t.ok}
                 for t in CdnTransfer.objects.filter(reported=False)[:200]]
    cands = public.candidates(s, limit=5) if (s.enabled and q) else []
    return {**_ident(), "node": node, "have": have, "filling": filling, "dropped": dropped, "served": served,
            "receipts": receipts, "transfers": transfers, "candidates": cands}


def take_manifest(s, m, key_b64=None, sources=None):
    """A file TapTap planned for this box: its signed manifest (checked here), key, sources."""
    if not C.manifest_ok(s.taptap_key, m):
        log.warning("cdn: a manifest not signed by TapTap was refused (%s)", (m or {}).get("name"))
        return None
    o, made = CdnObject.objects.get_or_create(oid=m["oid"], defaults={"name": m["name"][:200]})
    o.name, o.kind, o.family, o.version = m["name"][:200], m.get("kind", "")[:8], m.get("family", "")[:200], \
        m.get("version", "")[:80]
    o.size, o.chunk, o.manifest, o.priority = int(m["size"]), int(m["chunk"]), m, int(m.get("priority") or 50)
    if sources is not None:
        o.sources = sources
    if o.state in ("dropped", "bad"):
        o.state, o.error = "queued", ""
    o.save()
    if key_b64:
        keep_keys({o.oid: key_b64})
    return o


def drop(o, store=None):
    (store or pool()).drop(o.oid)
    CdnObject.objects.filter(pk=o.pk).update(state="dropped", have=0, dropped_reported=False)


def sync(s=None, store=None, now=None):
    """One sync with TapTap. → TapTap's answer (also kept in the settings' status)."""
    s = s or CdnSettings.get()
    store = store or pool(s)
    sent = payload(s, store, now)
    try:
        r = _post(PATH_SYNC, sent)
    except CdnError as e:
        st = dict(s.status or {})
        st.update(error=str(e), error_at=int(time.time()))
        CdnSettings.objects.filter(pk=s.pk).update(status=st)
        raise
    if r.get("key") and C.is_hex64(r["key"]) and r["key"] != s.taptap_key:
        if s.taptap_key:
            log.warning("cdn: TapTap's CDN key changed")
        s.taptap_key = r["key"]
    node = r.get("node") or {}
    s.status = {**node, "last_sync": int(time.time()), "error": "", "plan": len((r.get("plan") or {}).get("fetch") or [])}
    CdnSettings.objects.filter(pk=s.pk).update(taptap_key=s.taptap_key, status=s.status)
    # what TapTap has now: reported
    for tid, b in sent["served"].items():
        CdnServed.objects.filter(tid=tid).update(reported_bytes=b)
    CdnReceipt.objects.filter(token__in=sent["receipts"]).update(reported=True)
    CdnTransfer.objects.filter(reported=False).update(reported=True)
    CdnObject.objects.filter(oid__in=sent["dropped"]).update(dropped_reported=True)
    if sent["candidates"]:
        from . import public
        public.reported(s, sent["candidates"])
    plan = r.get("plan") or {}
    for oid in plan.get("drop") or []:
        o = CdnObject.objects.filter(oid=oid).first()
        if o is not None and o.state != "dropped":
            drop(o, store)
    for f in plan.get("fetch") or []:
        take_manifest(s, f.get("manifest") or {}, f.get("key"), f.get("sources") or [])
    keep = set(CdnObject.objects.exclude(state="dropped").values_list("oid", flat=True))
    keep_keys(r.get("keys") or {}, only=keep if s.enabled else set())
    if not s.enabled:
        for o in CdnObject.objects.exclude(state="dropped"):
            drop(o, store)
    return r


def sources_now(s, oid):
    """For a customer waiting now (pull-through): the file's manifest, key and sources."""
    r = _post(PATH_SOURCES, {**_ident(), "oid": oid}, timeout=15)
    o = take_manifest(s, r.get("manifest") or {}, r.get("key"), r.get("sources") or [])
    if o is None:
        raise CdnError("TapTap's answer was not signed by TapTap.")
    return o


def receipt(o, src_aid, tid, nbytes):
    """Sign what another box gave this one (TapTap pays it on this signature)."""
    tok = C.sign(signer(), {"k": "rcpt", "i": tid, "f": src_aid, "t": my_aid(), "o": o.oid, "b": int(nbytes)})
    CdnReceipt.objects.create(token=tok, tid=tid)
    return tok


def month(s=None):
    """The month so far, as TapTap said at the last sync (for the page)."""
    s = s or CdnSettings.get()
    return (s.status or {}).get("month") or {}


def write_release(o, store=None):
    """The newest EasyHotSpot release, decrypted next to the data folder: the updater uses it instead of GitHub
    once it has checked it against TapTap's fingerprint itself (packaging/ehs-updater.py)."""
    if o.kind != "release" or o.state != "ready":
        return None
    k = key(o.oid)
    if k is None:
        return None
    store = store or pool()
    d = release_dir()
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o755)
    sha = (o.version or "")[:40]
    dest = os.path.join(d, f"{sha}.tar.gz")
    if os.path.exists(dest):
        return dest
    salt = o.manifest.get("salt")
    whole = hashlib.sha256()
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".r")
    with os.fdopen(fd, "wb") as f:
        for i in range(o.pieces):
            plain = C.unseal(k, salt, i, store.get(o.oid, i) or b"")
            if plain is None:
                os.remove(tmp)
                return None
            whole.update(plain)
            f.write(plain)
    if whole.hexdigest() != o.oid:
        os.remove(tmp)
        return None
    os.chmod(tmp, 0o644)
    for old in os.listdir(d):
        if old.endswith(".tar.gz") and old != f"{sha}.tar.gz":
            try:
                os.remove(os.path.join(d, old))
            except OSError:
                pass
    os.replace(tmp, dest)
    return dest
