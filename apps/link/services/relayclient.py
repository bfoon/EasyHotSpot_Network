"""Ask a relay for a port pair: your own ehs-relay (signed request) or TapTap (appliance token).

Used by the phone app (its settings: LinkSettings) and by RADIUS team & partners (its own relay settings, passed as
`s`: anything with relay_mode, relay_url, relay_secret and relay_tenant)."""
import hashlib
import hmac
import json
import socket
import time
import urllib.error
import urllib.request

from ..models import LinkSettings


class RelayError(RuntimeError):
    def __init__(self, msg, code=0):
        super().__init__(msg)
        self.code = code


def _post(url, body, headers=None, timeout=10):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("error") or f"HTTP {e.code}"
        except ValueError:
            msg = f"HTTP {e.code}"
        raise RelayError(f"relay refused: {msg}", code=e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RelayError(f"relay unreachable: {getattr(e, 'reason', e)}")


def box_id():
    try:
        from apps.taptap.models import TapTapLink
        aid = TapTapLink.get().appliance_id
        if aid:
            return aid
    except Exception:
        pass
    from apps.core.models import ApplianceSettings
    return "box-" + hashlib.sha256(ApplianceSettings.get().hostname.encode()).hexdigest()[:12]


def _signed(s, path, device):
    if not s.relay_url or not s.relay_secret:
        raise RelayError("relay address and secret are not set")
    ts = str(int(time.time()))
    tenant = s.relay_tenant or "default"
    bid = box_id()
    sig = hmac.new(s.relay_secret.encode(), "|".join([tenant, bid, device, ts]).encode(), hashlib.sha256).hexdigest()
    return _post(s.relay_url.rstrip("/") + path, {"tenant": tenant, "box": bid, "device": device, "ts": ts, "sig": sig})


def _taptap(path, device, root="link-relay", extra=None):
    """TapTap's relay. With the box's Link token when it has a working one; otherwise — no Link, or the token refused
    because the MikroTik's own TapTap script claimed that TapTap router (TapTap K, 18 Dec 2026) — with the box's
    fleet identity: the Ed25519 key its check-in is signed with. The box must be claimed by a TapTap business."""
    from apps.taptap import fleet
    from apps.taptap.models import TapTapLink
    t = TapTapLink.get()
    if t.enabled and t.token:
        try:
            return _post(t.base_url.rstrip("/") + f"/api/appliance/v1/{root}" + path,
                         {**(extra or {}), "device": device, "appliance_id": t.appliance_id},
                         headers={"Authorization": f"Bearer {t.token}"})
        except RelayError as e:
            if e.code != 401:
                raise
    return _fleet_signed(fleet, path, device, *([root, extra] if root != "link-relay" else []))


def _fleet_signed(fleet, path, device, root="link-relay", extra=None):
    fc = fleet.state()
    _, pub = fleet.keys(fc)
    body = {**(extra or {}), "device": device, "aid": fleet.appliance_id(), "pub": pub, "ts": int(time.time()) + (fc.clock_offset or 0)}
    raw = json.dumps(body, separators=(",", ":")).encode()
    url = fleet.base_url() + f"/api/appliance/v1/{root}" + path
    req = urllib.request.Request(url, data=raw, headers={"Content-Type": "application/json",
                                                         "X-EHS-Signature": fleet.sign(raw, fc)})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("error") or f"HTTP {e.code}"
        except ValueError:
            msg = f"HTTP {e.code}"
        raise RelayError(f"relay refused: {msg}", code=e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RelayError(f"relay unreachable: {getattr(e, 'reason', e)}")


def allocate(device_key, s=None):
    s = s or LinkSettings.get()
    if s.relay_mode == "own":
        r = _signed(s, "/v1/alloc", device_key)
    elif s.relay_mode == "taptap":
        from apps.taptap.license import relay_allowed
        ok, why = relay_allowed("team" if str(device_key).startswith("team") else "link")
        if not ok:                               # a paid module's TapTap relay waits for its subscription
            raise RelayError(why)
        r = _taptap("/alloc", device_key)
    else:
        raise RelayError("no relay configured")
    if not r.get("host") or not r.get("phone_port"):
        raise RelayError("relay gave no ports")
    try:
        ip = socket.gethostbyname(r["host"])
    except OSError:
        ip = ""
    return {"host": r["host"], "ip": ip, "phone_port": int(r["phone_port"]), "box_port": int(r["box_port"]),
            "mode": s.relay_mode}


def release(device_key, s=None):
    s = s or LinkSettings.get()
    try:
        if s.relay_mode == "own":
            _signed(s, "/v1/release", device_key)
        elif s.relay_mode == "taptap":
            _taptap("/release", device_key)
    except RelayError:
        pass


def health(s=None):
    s = s or LinkSettings.get()
    try:
        if s.relay_mode == "own":
            url = s.relay_url.rstrip("/") + "/v1/health"
            with urllib.request.urlopen(url, timeout=6) as r:
                return {"ok": True, **json.loads(r.read() or b"{}")}
        if s.relay_mode == "taptap":
            r = _taptap("/health", "health")
            return {"ok": True, **r}
    except (RelayError, urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": str(getattr(e, "reason", e))}
    return {"ok": False, "error": "no relay"}
