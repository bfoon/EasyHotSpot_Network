"""
TapTap Link + TapTap Tunnel, the Linux way.

* Heartbeat: POST {base}/api/agent/v1/poll with the same fields a MikroTik's
  `taptap-link` script sends (identity, version, uptime, CPU, memory, active
  hotspot sessions, bypassed hosts, interface counters).  TapTap marks the
  router Online and ingests live sessions from it.
* Commands in the reply are RouterOS scripts.  EasyHotSpot runs them with its
  own RouterOS script engine (ros/script.py) against its real data: voucher
  batches, extensions, renames, profiles, kicks, IP bindings, table uploads…
  TapTap's own `/tool fetch` acknowledgements go back exactly as from a
  MikroTik (fetch may only reach the TapTap server).  A command whose script
  dies before acknowledging is answered "fail" with the reason.
* Tunnel: POST {base}/api/tunnel/v1/bootstrap returns a RouterOS script whose
  `:local` lines carry the WireGuard peer, the tunnel address and the API
  login.  EasyHotSpot reads those values, brings up `taptap-wg` with its own
  key, creates the API user and registers its public key — then TapTap talks
  to the RouterOS-compatible API on 8728 through the tunnel.
"""
import base64
import logging
import re
import time
from urllib.parse import quote, urlparse

import psutil
import requests
from django.conf import settings
from django.utils import timezone

from apps.hotspot import designs

from .models import RosApiUser, TapTapLink
from .outbox import version
from .ros.values import fmt_duration

log = logging.getLogger("ehs.taptap")
TOKEN_RE = re.compile(r"ttl_[A-Za-z0-9_\-]{10,}")
URL_RE = re.compile(r"https?://[A-Za-z0-9.\-:]+(?=/api/(?:agent|tunnel)/v1)")
ACK_RE = re.compile(r"/api/agent/v1/ack\?c=(\d+)&n=([A-Za-z0-9]+)&s=(ok|fail|part)")
LOCAL_RE = re.compile(r'^:local\s+(\w+)\s+("(?:[^"\\]|\\.)*"|\S+)\s*$', re.M)
WG_IF = "taptap-wg"
SCRIPT_VERSION = 9


class LinkError(Exception):
    pass


def parse_enrollment(text, default_url="https://taptapnetwork.com"):
    """Accepts the whole TapTap Link script, or just the ttl_ token, (or token + URL)."""
    text = text or ""
    m = TOKEN_RE.search(text)
    if not m:
        raise LinkError("No TapTap Link token (it starts with ttl_) was found in what you pasted.")
    u = URL_RE.search(text)
    return m.group(0), (u.group(0) if u else default_url).rstrip("/")


def _session(link):
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {link.token}"
    s.headers["User-Agent"] = f"EasyHotSpot/{settings.VERSION} (TapTap Link compatible)"
    s.verify = link.verify_tls
    return s


def hello(link):
    r = _session(link).get(f"{link.base_url}/api/agent/v1/hello", timeout=15)
    if r.status_code == 401:
        raise LinkError("TapTap is reachable but did not accept this token (revoked or mistyped).")
    r.raise_for_status()
    m = re.search(r"token accepted for (.+)$", r.text.strip())
    return m.group(1).strip() if m else ""


# ------------------------------------------------------------- heartbeat
def heartbeat_payload():
    from apps.core.models import ApplianceSettings
    from apps.hotspot.models import MacRule, Session
    vm = psutil.virtual_memory()
    act = []
    for s in Session.objects.filter(status="active").select_related("voucher", "member")[:300]:
        user = s.voucher.code if s.voucher else (s.member.username if s.member else f"T-{s.mac}")
        up = int((timezone.now() - s.started_at).total_seconds())
        act.append(f"{user},{(s.mac or '').upper()},{s.ip},{fmt_duration(up)},{s.bytes_up},{s.bytes_down},*{abs(hash(str(s.pk))) % 0xFFFFF:X};")
    bp = []
    for r in MacRule.objects.filter(action="bypass")[:200]:
        bp.append(f"{r.mac.upper()},0.0.0.0,0,0,*{abs(hash(r.mac)) % 0xFFFFF:X};")
    ifc = []
    io = psutil.net_io_counters(pernic=True)
    stats = psutil.net_if_stats()
    for name, c in list(io.items())[:60]:
        if name != "lo" and stats.get(name) and stats[name].isup:
            ifc.append(f"{name},{c.bytes_recv},{c.bytes_sent};")
    return {
        "id": ApplianceSettings.get().hostname, "ver": "7.16 (EasyHotSpot)", "up": fmt_duration(time.time() - psutil.boot_time()),
        "cpu": str(int(psutil.cpu_percent(0.2))), "mf": str(vm.available), "mt": str(vm.total), "board": "EasyHotSpot",
        "n": str(Session.objects.filter(status="active").count()), "sv": str(SCRIPT_VERSION),
        "ifc": "".join(ifc), "act": "".join(act), "bp": "".join(bp), "lf": "0", "lw": "", "lg": "",
        # EasyHotSpot only: time of the box's last voucher change of its own (apps/taptap/outbox.py). TapTap syncs
        # at once when it moves; a TapTap without that update ignores the field.
        "uv": str(version()),
        # EasyHotSpot only: what customers see (pm: taptap / design / ehs), the TapTap page the box holds (pd) and
        # the voucher designs it has (vd) — TapTap shows them and re-sends designs that did not arrive.
        **designs.heartbeat_fields(),
        # EasyHotSpot only: the RADIUS team / partners this box belongs to (tm mode, tr this box's role, tmn the
        # main's name, tp the others "name:role:state;") — TapTap shows how they work together.
        **_team_fields(),
        # EasyHotSpot only: TapTap members whose password this box has only as a hash (saved before it kept them
        # for routers): TapTap sends their passwords again (TapTap core/ehs_members.py). Absent when none wait.
        **_member_fields(),
        # EasyHotSpot only: the ends this box keeps for TapTap's customers online now (and refused for time a
        # moment ago) — TapTap corrects any that differ (apps/taptap/clock.py, TapTap core/ehs_clock.py)
        **_clock_fields(),
        # EasyHotSpot only: the MikroTik that gives the box's customers the internet — its lines, their speeds and
        # who is on which line and port (apps/mikrotik/services/upstream.py, TapTap core/ehs_upstream.py)
        **_upstream_fields(),
    }


def _upstream_fields():
    try:
        from apps.mikrotik.services.upstream import heartbeat_fields
        return heartbeat_fields()
    except Exception:
        return {}


def _clock_fields():
    try:
        from .clock import heartbeat_fields
        return heartbeat_fields()
    except Exception:
        return {}


def _member_fields():
    out = {}
    try:
        from apps.hotspot.services.members import wanted
        names = wanted()
        if names:
            out["mpw"] = ",".join(names)
    except Exception:
        pass
    try:   # members TapTap should send in full: brought in from a router, two passwords, refused a moment ago
        from apps.hotspot.services.member_sync import refresh_wanted
        names = refresh_wanted()
        if names:
            out["mfx"] = ",".join(names)
    except Exception:
        pass
    return out


def _team_fields():
    try:
        from apps.team.engine import heartbeat_fields
        return heartbeat_fields()
    except Exception:
        return {}


def poll(link=None):
    """One check-in. Quick: what TapTap sends back runs in order behind it (run_replies), so a long voucher sync
    never stops the next check-ins — TapTap marks a router offline after about a minute and a half of silence,
    and a big reply used to keep the box quiet for minutes. Never two check-ins at once."""
    from django.core.cache import cache
    if not cache.add("taptap:link:beat", 1, timeout=60):
        return None
    try:
        return _poll(link)
    finally:
        cache.delete("taptap:link:beat")


# a reply this small runs right away (the next check-in is not delayed by it); bigger ones go behind it
INLINE_ACKS = 15
INLINE_BYTES = 20000
PENDING = "taptap:link:pending"
RUNNING = "taptap:link:running"


def _poll(link=None):
    link = link or TapTapLink.get()
    if not link.enabled or not link.token:
        return None
    sess = _session(link)
    body = "&".join(f"{k}={quote(v, safe=',;:*/.')}" for k, v in heartbeat_payload().items())
    try:
        r = sess.post(f"{link.base_url}/api/agent/v1/poll", data=body, timeout=25,
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    except requests.RequestException as e:
        TapTapLink.objects.filter(pk=link.pk).update(last_poll_ok=False, last_error=f"Cannot reach TapTap: {e}"[:2000],
                                                      last_poll_at=timezone.now())
        return None
    now = timezone.now()
    if r.status_code in (401, 403):
        msg = "TapTap refused this box's token (revoked, or pinned to another IP). Reconnect with a new script."
        TapTapLink.objects.filter(pk=link.pk).update(last_poll_ok=False, last_error=msg, last_poll_at=now)
        return None
    link.refresh_from_db(fields=["polls"])
    TapTapLink.objects.filter(pk=link.pk).update(last_poll_ok=r.ok, last_poll_at=now, polls=link.polls + 1,
                                                  **({} if r.ok else {"last_error": f"HTTP {r.status_code}"}))
    script = (r.text or "") if r.ok else ""
    if script.strip():
        small = len(ACK_RE.findall(script)) <= INLINE_ACKS and len(script) <= INLINE_BYTES
        _queue_reply(script)
        if small and not _busy():
            run_replies()                                 # the usual case: a few commands, answered at once
        elif not lane_alive():
            run_replies()                                 # no check-in lane (ehs-rosapi stopped): as before
    if RUNNER_HERE and _pending() and not _busy():
        _start_runner()                                   # big replies run here, in the always-on service
    return r.ok


RUNNER_HERE = False                                       # set by the check-in lane (ehs_rosapi)
LANE_KEY = "taptap:link:lane"


def lane_alive():
    from django.core.cache import cache
    return bool(cache.get(LANE_KEY))


def _qlock():
    """A short lock around the list of waiting replies (the check-in and the runner may be in two processes)."""
    import contextlib
    import time as _t

    from django.core.cache import cache

    @contextlib.contextmanager
    def held():
        for _ in range(100):
            if cache.add("taptap:link:qlock", 1, timeout=10):
                break
            _t.sleep(0.05)
        try:
            yield
        finally:
            cache.delete("taptap:link:qlock")
    return held()


def _queue_reply(script):
    from django.core.cache import cache
    with _qlock():
        q = cache.get(PENDING) or []
        q.append(script)
        cache.set(PENDING, q, 6 * 3600)


def _pending():
    from django.core.cache import cache
    return bool(cache.get(PENDING))


def _busy():
    from django.core.cache import cache
    return bool(cache.get(RUNNING))


def _start_runner():
    import threading
    threading.Thread(target=_run_in_thread, name="taptap-replies", daemon=True).start()


def _run_in_thread():
    from django.db import connection
    try:
        run_replies()
    except Exception:                                     # noqa: BLE001
        log.exception("TapTap Link replies")
    finally:
        connection.close()


def run_replies():
    """Run what TapTap sent, oldest first, one reply at a time (a voucher sync before the edits that follow it).
    → commands answered."""
    from django.core.cache import cache
    if not cache.add(RUNNING, 1, timeout=900):
        return 0
    total = 0
    try:
        while True:
            with _qlock():
                q = cache.get(PENDING) or []
                script = q.pop(0) if q else None
                cache.set(PENDING, q, 6 * 3600)
            if script is None:
                break
            cache.touch(RUNNING, 900)
            link = TapTapLink.get()
            if not link.enabled or not link.token:
                break
            handled = handle_commands(_session(link), link, script)
            total += handled
            link.refresh_from_db(fields=["commands_seen"])
            TapTapLink.objects.filter(pk=link.pk).update(commands_seen=link.commands_seen + handled,
                                                          last_error=(getattr(link, "_script_error", "") or ""))
    finally:
        cache.delete(RUNNING)
    return total


def _fetcher(sess, link, acked, trail):
    """`/tool fetch` for Link scripts: only to the TapTap server this box is linked to."""
    allowed = urlparse(link.base_url).netloc.lower()

    def fetch(url, method, data, headers):
        from .ros.script import ScriptError
        host = urlparse(url).netloc.lower()
        if host != allowed:
            raise ScriptError(f"fetch to {host or url} is not allowed (only {allowed})")
        try:
            if method == "post":
                r = sess.post(url, data=(data or "").encode("utf-8"), headers=headers, timeout=30)
            else:
                r = sess.get(url, headers=headers, timeout=15)
        except requests.RequestException as e:
            trail.append(f"fetch failed: {e}")
            return 0, ""
        m = ACK_RE.search(url)
        if m and m.group(3) in ("ok", "fail") and r.status_code < 400:
            acked[m.group(1)] = m.group(3)
        return r.status_code, r.text

    return fetch


def run_link_script(script, fetch, peer="taptap-link"):
    """Run one TapTap Link reply; returns (interpreter, error or "")."""
    from .ros.script import Interp, ScriptError
    from .ros.protocol import Trap
    from apps.hotspot.designs import flash_session

    from .outbox import from_taptap
    user = RosApiUser(name="taptap-link", group="full")
    it = Interp(user, peer=peer, fetch=fetch)
    try:
        # TapTap's own commands: not reported back to TapTap as box changes. Pages a reply downloads into the
        # hotspot folder (Portal Studio) become one new version when the reply has run.
        with from_taptap(), flash_session(origin="TapTap Link"):
            it.run(script)
        return it, ""
    except (ScriptError, Trap) as e:
        return it, getattr(e, "message", None) or str(e)
    except Exception as e:   # a bug here must never stall TapTap's queue
        log.exception("TapTap Link script crashed")
        return it, f"EasyHotSpot error: {type(e).__name__}: {e}"


def handle_commands(sess, link, script):
    """Run the RouterOS script TapTap sent and make sure every command is answered."""
    link._script_error = ""
    if not script.strip():
        return 0
    seen = {}
    for c, n, s in ACK_RE.findall(script):
        seen.setdefault(c, n)
    acked, trail = {}, []
    it, error = run_link_script(script, _fetcher(sess, link, acked, trail))
    for level, msg in it.logs[-20:]:
        if level in ("warning", "error"):
            trail.append(msg)
    for c, n in seen.items():
        if c in acked:
            continue
        reason = (error or "; ".join(trail[-3:]) or "the command did not finish")[:300]
        try:
            sess.get(f"{link.base_url}/api/agent/v1/ack?c={c}&n={n}&s=fail&r={quote('EasyHotSpot: ' + reason)}", timeout=8)
        except requests.RequestException:
            pass
    link._script_error = (error or "; ".join(trail[-3:]))[:2000]
    _remember(seen, acked, link._script_error, it)
    _after(it.after)
    return len(seen)


HISTORY_KEY = "taptap:link:history"


def _remember(seen, acked, error, it):
    """Keeps the last 40 Link replies for the TapTap page (what ran, and how it was answered)."""
    if not seen and not it.after:
        return
    from django.core.cache import cache
    entry = {"at": timezone.now().isoformat(), "commands": len(seen),
             "ok": sum(1 for c in seen if acked.get(c) == "ok"), "failed": sum(1 for c in seen if acked.get(c) != "ok"),
             "error": error[:300], "steps": it.steps, "log": [m for _, m in it.logs[-5:]]}
    hist = cache.get(HISTORY_KEY) or []
    cache.set(HISTORY_KEY, ([entry] + hist)[:40], timeout=7 * 86400)


def history():
    from django.core.cache import cache
    return cache.get(HISTORY_KEY) or []


def run_console(src, user_name="admin"):
    """RouterOS terminal (web page and `ehs ros`): runs commands, returns printable text."""
    from .ros.script import Interp, ScriptError, NOTHING, tostr
    from .ros.protocol import Trap
    it = Interp(RosApiUser(name=user_name, group="full"), peer="console")
    out = []
    it.on_log = lambda level, msg: out.append(msg if level == "info" else f"{level}: {msg}")
    try:
        ret = it.run(src)
        if ret is not NOTHING and ret is not None:
            if isinstance(ret, list) and ret and isinstance(ret[0], dict):
                out.extend(" ".join(f"{k}={tostr(v)}" for k, v in r.items()) for r in ret)
            else:
                out.append(tostr(ret))
    except (ScriptError, Trap) as e:
        out.append(f"failure: {getattr(e, 'message', None) or e}")
    _after([a for a in it.after if a != "poll"])
    return "\n".join(out)


def _after(actions):
    if "reboot" in actions or "shutdown" in actions:
        from agent import client as agent
        agent.call("power", action="reboot" if "reboot" in actions else "poweroff")
    elif "poll" in actions:
        try:
            from .tasks import taptap_heartbeat
            taptap_heartbeat.apply_async(countdown=2)
        except Exception:
            log.debug("could not schedule a quick check-in", exc_info=True)


# ---------------------------------------------------------------- tunnel
def parse_bootstrap(script):
    vals = {}
    for k, raw in LOCAL_RE.findall(script or ""):
        if raw.startswith('"'):
            raw = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\").replace("\\$", "$")
        vals[k] = raw
    need = ("srvKey", "srvHost", "srvPort", "srvIp", "myAddr")
    missing = [k for k in need if not vals.get(k)]
    if missing:
        raise LinkError(_no_tunnel_why(script, missing))
    return vals


# TapTap answers a tunnel it cannot give with one RouterOS log line saying why (core/views_tunnel.py) — say that,
# and what to do about it on the TapTap server, instead of listing the values that are missing.
_TUNNEL_FIX = (
    ("disabled on the server", "TapTap's server runs without its tunnel part. On the TapTap server start it with the "
     "tunnel overlay: docker compose -f docker-compose.yml -f docker-compose.tunnel.yml up -d (it sets "
     "TAPTAP_TUNNEL_ENABLED=1 and runs the WireGuard service), and open UDP 51820 (TAPTAP_WG_PORT) on its firewall."),
    ("not ready yet", "TapTap's tunnel service has not made its key yet. On the TapTap server: docker compose "
     "-f docker-compose.yml -f docker-compose.tunnel.yml run --rm --entrypoint python tunnel manage.py tunnel_key "
     "(makes it), then up -d and check … logs --tail=50 tunnel. Then try the tunnel again."),
    ("TAPTAP_WG_ENDPOINT", "TapTap does not know its public address for the tunnel. Set TAPTAP_WG_ENDPOINT (or "
     "SITE_URL) in TapTap's .env and restart it."),
    ("requires RouterOS 7", "TapTap thinks this box runs RouterOS 6. Run a TapTap check-in again (the box reports "
     "7.16) and retry."),
)


def _no_tunnel_why(script, missing):
    said = re.findall(r':log\s+\w+\s+"((?:[^"\\]|\\.)*)"', script or "")
    reason = said[0].replace('\\"', '"') if said else ""
    fix = next((f for k, f in _TUNNEL_FIX if k in reason), "")
    if reason:
        return (f"TapTap gave no tunnel: “{reason}”. {fix} The Link (heartbeat) keeps working meanwhile.").strip()
    if not (script or "").strip():
        return "TapTap answered the tunnel request with nothing. The Link (heartbeat) keeps working meanwhile."
    return ("TapTap's tunnel reply did not include " + ", ".join(missing) + " — it looks like another TapTap version. "
            "The Link (heartbeat) keeps working meanwhile.")


def wg_keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    k = X25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def wg_conf(link):
    return (f"# Generated by EasyHotSpot — TapTap Tunnel\n[Interface]\nPrivateKey = {link.wg_private}\n"
            f"Address = {link.tunnel_address}\nMTU = {link.mtu}\nTable = auto\n\n"
            f"[Peer]\n# TapTap server\nPublicKey = {link.server_key}\nEndpoint = {link.server_host}:{link.server_port}\n"
            f"AllowedIPs = {link.server_ip}/32\nPersistentKeepalive = 25\n")


def setup_tunnel(link):
    from agent import client as agent
    r = _session(link).post(f"{link.base_url}/api/tunnel/v1/bootstrap", timeout=20)
    if r.status_code == 401:
        raise LinkError("TapTap refused the tunnel request for this token.")
    r.raise_for_status()
    vals = parse_bootstrap(r.text)
    if not link.wg_private:
        link.wg_private, link.wg_public = wg_keypair()
    link.server_key, link.server_host = vals["srvKey"], vals["srvHost"]
    link.server_port, link.server_ip = int(vals["srvPort"]), vals["srvIp"]
    link.tunnel_address = vals["myAddr"]
    link.save()
    # the API login TapTap will use through the tunnel
    if vals.get("apiUser") and vals.get("apiPass"):
        u, _ = RosApiUser.objects.get_or_create(name=vals["apiUser"])
        u.set_password(vals["apiPass"])
        u.group, u.address, u.disabled = "full", f"{link.server_ip}/32", False
        u.comment = "TapTap tunnel API"
        u.save()
    agent.call("write_file", path=f"/etc/wireguard/{WG_IF}.conf", content=wg_conf(link))
    agent.call("service", name=f"wg-quick@{WG_IF}", action="restart")
    # register our public key + API port (exactly what RouterOS sends)
    rr = _session(link).post(f"{link.base_url}/api/tunnel/v1/register?pub={quote(link.wg_public, safe="")}&port=8728", timeout=15)
    if not rr.ok:
        raise LinkError(f"TapTap did not accept the tunnel key (HTTP {rr.status_code}).")
    TapTapLink.objects.filter(pk=link.pk).update(registered_at=timezone.now(), mode="tunnel")
    from apps.core.models import ApplianceSettings
    ApplianceSettings.objects.update(config_dirty=True)   # firewall must now allow 8728 on taptap-wg
    return vals


def connect(text, base_url=None, verify_tls=True, tunnel=True):
    token, url = parse_enrollment(text, base_url or "https://taptapnetwork.com")
    return connect_token(token, (base_url or url), verify_tls=verify_tls, tunnel=tunnel, method="script")


def connect_token(token, base_url, verify_tls=True, tunnel=True, method="script", account=None):
    link = TapTapLink.get()
    link.token, link.base_url, link.verify_tls = token, base_url.rstrip("/"), verify_tls
    link.connected_with, link.connected_at = method, timezone.now()
    if account:
        link.account_email, link.account_business = account.get("email", ""), account.get("business", "")
    link.pending = {}
    host = urlparse(link.base_url).hostname or ""
    if not host:
        raise LinkError("The TapTap address is not valid.")
    link.router_name = hello(link)
    link.enabled, link.mode, link.last_error = True, "link", ""
    link.save()
    poll(link)
    result = {"router": link.router_name, "tunnel": None}
    if tunnel:
        try:
            result["tunnel"] = setup_tunnel(TapTapLink.get())
        except (LinkError, requests.RequestException) as e:
            TapTapLink.objects.filter(pk=link.pk).update(last_error=f"Tunnel: {e}"[:2000])
            result["tunnel_error"] = str(e)
    return result


def disconnect(release=True):
    """Stop the Link here — and (account connections) free the appliance on TapTap so it can be connected again."""
    from agent import client as agent
    link = TapTapLink.get()
    released, release_error = None, ""
    if release and link.token and link.appliance_id and link.connected_with == "account":
        try:
            r = _session(link).post(f"{link.base_url}/api/appliance/v1/disconnect", json={"appliance_id": link.appliance_id},
                                    timeout=15)
            released = r.status_code == 200
            if not released:
                release_error = _api_error(r)
        except requests.RequestException as e:
            released, release_error = False, f"TapTap not reachable: {e}"
    try:
        agent.call("service", name=f"wg-quick@{WG_IF}", action="stop")
    except Exception:
        pass
    RosApiUser.objects.filter(comment="TapTap tunnel API").update(disabled=True)
    link.enabled, link.mode, link.token, link.registered_at = False, "off", "", None
    link.connected_with, link.account_email, link.account_business, link.pending = "", "", "", {}
    link.save()
    return {"released": released, "release_error": release_error}


# ------------------------------------------------- connect with a TapTap account
class AccountError(LinkError):
    def __init__(self, message, code="", data=None):
        super().__init__(message)
        self.code, self.data = code, data or {}


def appliance_id():
    """This box's hardware identity (EHS-XXXX-XXXX-XXXX-XXXX), read once by the root agent."""
    link = TapTapLink.get()
    if link.appliance_id:
        return link.appliance_id
    from agent import client as agent
    aid = agent.call("appliance_identity")["appliance_id"]
    TapTapLink.objects.filter(pk=link.pk).update(appliance_id=aid)
    return aid


def _api_error(r):
    try:
        d = r.json()
        return d.get("error") or f"HTTP {r.status_code}"
    except ValueError:
        return f"HTTP {r.status_code}"


def _account_post(base_url, path, payload, verify_tls=True):
    try:
        r = requests.post(f"{base_url.rstrip('/')}{path}", json=payload, timeout=25, verify=verify_tls,
                          headers={"User-Agent": f"EasyHotSpot/{_version()}"})
    except requests.RequestException as e:
        raise AccountError(f"Cannot reach TapTap at {base_url}: {e}", "unreachable")
    try:
        d = r.json()
    except ValueError:
        if r.status_code == 404:
            raise AccountError("This TapTap server does not support account sign-in from appliances yet "
                               "(update TapTap, or use 'Paste a setup script').", "unsupported")
        raise AccountError(f"TapTap answered HTTP {r.status_code}.", "http")
    if r.status_code >= 400:
        raise AccountError(d.get("error") or f"HTTP {r.status_code}", d.get("code", ""), d)
    return d


def _version():
    return getattr(settings, "VERSION", "1.0.0")


def account_start(email, password, router_name="", base_url=None, verify_tls=True):
    """Step 1: email + password → TapTap emails a 6-digit code (or says who owns the appliance)."""
    import socket
    link = TapTapLink.get()
    base = (base_url or link.base_url or "https://taptapnetwork.com").rstrip("/")
    aid = appliance_id()
    payload = {"email": email.strip().lower(), "password": password, "appliance_id": aid,
               "router_name": router_name.strip()[:120], "hostname": socket.gethostname()[:120], "version": _version()}
    try:
        d = _account_post(base, "/api/appliance/v1/login", payload, verify_tls)
    except AccountError as e:
        if e.code in ("claimed_same_account", "claimed_other_account"):
            TapTapLink.objects.filter(pk=link.pk).update(base_url=base, verify_tls=verify_tls, pending={
                "step": "claimed", "code": e.code, "message": str(e), "owner": e.data.get("owner", ""),
                "router": e.data.get("router", ""), "ticket": e.data.get("release_ticket", ""), "email": payload["email"],
                "at": timezone.now().isoformat()})
        raise
    TapTapLink.objects.filter(pk=link.pk).update(base_url=base, verify_tls=verify_tls, pending={
        "step": "code", "challenge": d["challenge"], "masked": d.get("masked", ""), "business": d.get("business", ""),
        "email": payload["email"], "router_name": payload["router_name"], "message": d.get("message", ""),
        "at": timezone.now().isoformat()})
    return d


def account_resend():
    link = TapTapLink.get()
    p = link.pending or {}
    if p.get("step") != "code":
        raise AccountError("Start again: sign in with your TapTap email and password.", "no_challenge")
    return _account_post(link.base_url, "/api/appliance/v1/resend", {"challenge": p["challenge"]}, link.verify_tls)


def account_verify(code, tunnel=True):
    """Step 2: the emailed code → TapTap creates (or re-attaches) this box's router and returns its Link token."""
    link = TapTapLink.get()
    p = link.pending or {}
    if p.get("step") != "code":
        raise AccountError("Start again: sign in with your TapTap email and password.", "no_challenge")
    try:
        d = _account_post(link.base_url, "/api/appliance/v1/verify",
                          {"challenge": p["challenge"], "code": str(code).strip(), "appliance_id": appliance_id()},
                          link.verify_tls)
    except AccountError as e:
        if e.code == "challenge_gone":
            TapTapLink.objects.filter(pk=link.pk).update(pending={})
        raise
    res = connect_token(d["token"], link.base_url, verify_tls=link.verify_tls, tunnel=tunnel, method="account",
                        account={"email": p.get("email", ""), "business": d.get("business", "")})
    res.update({"business": d.get("business", ""), "reused": d.get("reused", False)})
    try:                                   # a reinstalled box: its new Link token vouches for its new key — tell TapTap now
        from . import fleet
        fleet.checkin(force=True, timeout=10)
    except Exception:                      # noqa: BLE001 — the regular check-in follows within minutes
        log.info("fleet check-in after connecting failed", exc_info=True)
    return res


def account_request_release(note=""):
    """Ask the current owner to let this appliance go (they get an approve / deny link by email)."""
    link = TapTapLink.get()
    p = link.pending or {}
    if not p.get("ticket"):
        raise AccountError("Sign in again first.", "ticket_gone")
    d = _account_post(link.base_url, "/api/appliance/v1/release-request",
                      {"release_ticket": p["ticket"], "note": note[:300]}, link.verify_tls)
    if d.get("status") == "free":
        TapTapLink.objects.filter(pk=link.pk).update(pending={})
        return d
    TapTapLink.objects.filter(pk=link.pk).update(pending={**p, "step": "release", "request_id": d.get("request_id"),
                                                          "owner": d.get("owner", p.get("owner", "")),
                                                          "message": d.get("message", "")})
    return d


def account_release_status():
    link = TapTapLink.get()
    p = link.pending or {}
    if not p.get("request_id"):
        return {}
    try:
        r = requests.get(f"{link.base_url}/api/appliance/v1/status",
                         params={"appliance_id": appliance_id(), "request": p["request_id"]}, timeout=10,
                         verify=link.verify_tls)
        d = r.json() if r.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        return {}
    if d.get("release") in ("approved", "denied", "expired", "cancelled") or d.get("claimed") is False:
        TapTapLink.objects.filter(pk=link.pk).update(pending={**p, "step": "release_" + (d.get("release") or "free")})
    return d


def account_cancel():
    TapTapLink.objects.filter(pk=TapTapLink.get().pk).update(pending={})
