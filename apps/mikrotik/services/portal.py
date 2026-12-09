"""Where a MikroTik's customer pages come from — the router itself, or this box.

  router   The router's own hotspot folder. The box leaves it alone: MikroTik's pages, your own, or pages TapTap
           put there directly.
  box      The box copies a page into every hotspot folder the router uses and keeps it in step:
             · "whatever customers see on the box" — TapTap's Portal Studio page while the box follows TapTap
               (a page updated in TapTap reaches the router through the box), a design picked on the box, or
               EasyHotSpot's page;
             · or EasyHotSpot's page, or one design from the library, for this router only.
           A MikroTik-format design (TapTap's pages, an upload, another router's pages) is copied file for file:
           the router fills in its own $(…) variables. EasyHotSpot's page is the router version of the box's login
           page (templates/mikrotik/login.html), in the box's portal colours, with the box's prices.

The router downloads every file from the box over the LAN (/tool fetch from /mikrotik/page/<id>/<token>/<file>);
only the commands travel over the API. Sites a TapTap page talks to before login (TapTap's voucher check, device
id, calls) go into the router's walled garden, marked "EasyHotSpot portal". When files the box copied before are
no longer part of the page, the router's own pages are put back first (reset-html), so nothing stale is left.
"""
import base64
import contextlib
import hashlib
import hmac
import logging
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.utils import timezone

from apps.hotspot import designs

from .routeros import LOGIN_PAGE_V, RouterError, api, box_address

log = logging.getLogger("ehs.mikrotik")
WG_TAG = "EasyHotSpot portal"
MAX_PULL = 1024 * 1024
RETRY_MINUTES = 10


def page_token(mt):
    return hmac.new(settings.SECRET_KEY.encode(), f"mt-login:{mt.pk}".encode(), hashlib.sha256).hexdigest()[:20]


# ------------------------------------------------------------------ what the router should show
def wanted(mt):
    """('ehs', None) or ('design', design with files) — what this router's customers should see."""
    if mt.portal_pick == "ehs":
        return "ehs", None
    if mt.portal_pick == "design":
        d = designs.load(mt.portal_design_id)
        return ("design", d) if d else ("ehs", None)
    shows, d = designs.what_customers_see()
    return ("design", d) if d else ("ehs", None)


def ehs_page(mt=None):
    """EasyHotSpot's login page for a router, in the box's portal colours, with the box's prices."""
    from apps.core.models import ApplianceSettings
    from apps.hotspot.models import Plan, PortalTheme
    a = ApplianceSettings.get()
    t = PortalTheme.objects.filter(active=True, network=None).first() or PortalTheme(name="Default")
    logo = ""
    try:
        f = t.logo or a.logo
        if f and f.size <= 200 * 1024:
            with f.open("rb") as fh:
                kind = "svg+xml" if f.name.lower().endswith(".svg") else (f.name.rsplit(".", 1)[-1].lower() or "png")
                logo = f"data:image/{'jpeg' if kind == 'jpg' else kind};base64," + base64.b64encode(fh.read()).decode()
    except Exception:
        logo = ""
    return render_to_string("mikrotik/login.html", {
        "biz": a, "theme": t, "logo": logo, "currency": a.currency,
        "plans": Plan.objects.filter(active=True).order_by("price")[:8]}).encode("utf-8")


def file_for(mt, name):
    """The bytes the router downloads for ``name`` (None: not part of its page)."""
    kind, d = wanted(mt)
    if kind == "ehs":
        return ehs_page(mt) if name == "login.html" else None
    return designs.file_bytes(d, name)


def fingerprint(mt):
    kind, d = wanted(mt)
    if kind == "design":
        return "d:" + d.fingerprint
    return "e:" + hashlib.sha1(ehs_page(mt)).hexdigest()


def label(kind, d):
    if kind == "ehs":
        return "EasyHotSpot's page"
    return f"{d.name} ({d.get_source_display()})"


def needed_hosts(kind, d):
    """Sites the page needs before login: TapTap (voucher check, device id, adverts, calls) for TapTap's pages."""
    if kind != "design" or d.source != "taptap":
        return []
    from apps.hotspot.models import WalledGarden
    from apps.taptap.models import TapTapLink
    hosts = set()
    tt = urlparse(TapTapLink.get().base_url or "").hostname
    if tt:
        hosts.add(tt)
    for e in WalledGarden.objects.filter(enabled=True, comment__startswith="TapTap").values_list("entry", flat=True):
        if e and "/" not in e and " " not in e:
            hosts.add(e.strip().lower())
    return sorted(hosts)[:20]


# ------------------------------------------------------------------ on the router
def _dirs_and_servers(c, mt):
    dirs, profiles = set(), set()
    for p in c.get_resource("/ip/hotspot/profile").get():
        if mt.hotspot_profile and p.get("name") != mt.hotspot_profile:
            continue
        profiles.add(p.get("name"))
        dirs.add((p.get("html-directory") or "hotspot").strip("/"))
    servers = [s.get("name") for s in c.get_resource("/ip/hotspot").get() if s.get("profile") in profiles]
    return sorted(dirs), servers


def _reset(c, servers):
    hs = c.get_resource("/ip/hotspot")
    for name in servers:
        with contextlib.suppress(Exception):
            hs.call("reset-html", {"numbers": name})


def _walled(c, hosts):
    """Our walled-garden entries = exactly ``hosts`` (HTTP and HTTPS); the router's other entries untouched."""
    for path, extra in (("/ip/hotspot/walled-garden", {}), ("/ip/hotspot/walled-garden/ip", {"action": "accept"})):
        res = c.get_resource(path)
        have = {}
        for w in res.get():
            if (w.get("comment") or "").startswith(WG_TAG):
                have.setdefault(w.get("dst-host", ""), []).append(w.get("id") or w.get(".id"))
        for host, ids in have.items():
            for i in (ids if host not in hosts else ids[1:]):
                with contextlib.suppress(Exception):
                    res.remove(id=i)
        for host in hosts:
            if host not in have:
                res.add(**{"dst-host": host, "comment": f"{WG_TAG}: TapTap page needs {host} before login", **extra})


def push(mt, reason="", box=None):
    """Copy the page to the router now. Returns the new state; raises RouterError."""
    kind, d = wanted(mt)
    names = sorted(d.files) if d else ["login.html"]
    fp = ("d:" + d.fingerprint) if d else "e:" + hashlib.sha1(ehs_page(mt)).hexdigest()
    hosts = needed_hosts(kind, d)
    before = set((mt.portal_state or {}).get("files") or [])
    if mt.login_page and not before:
        before = {"login.html"}
    box = box or mt.box_address or box_address(mt)
    base = f"http://{box}/mikrotik/page/{mt.pk}/{page_token(mt)}"
    with api(mt, timeout=60) as c:
        dirs, servers = _dirs_and_servers(c, mt)
        if not dirs:
            raise RouterError("No hotspot server profile on the router" + (f" named {mt.hotspot_profile}" if mt.hotspot_profile
                              else "") + " — set up the hotspot on the MikroTik first (IP → Hotspot → Hotspot Setup).")
        if before - set(names):
            _reset(c, servers)                 # files the old page had and this one has not: MikroTik's own again
        tool = c.get_resource("/tool")
        for dr in dirs:
            for n in names:
                try:
                    tool.call("fetch", {"url": f"{base}/{n}", "dst-path": f"{dr}/{n}", "mode": "http"})
                except Exception as e:
                    raise RouterError(f"The router could not download {n} from the box ({box}): {str(e)[:120]}")
        _walled(c, hosts)
    state = {"fingerprint": fp, "files": names, "dirs": dirs, "at": timezone.now().isoformat(), "error": "",
             "label": label(kind, d), "kind": kind, "hosts": hosts, "reason": reason[:80],
             "design": str(d.pk) if d else ""}
    mt.portal_state = state
    mt.login_page = True
    mt.box_address = box if not mt.box_address else mt.box_address
    mt.setup = {**(mt.setup or {}), "login_page": dirs, "login_page_url": f"{base}/login.html", "login_page_v": LOGIN_PAGE_V}
    mt.save(update_fields=["portal_state", "login_page", "box_address", "setup", "updated"])
    _after_password_change(mt)
    return state


def restore(mt):
    """The router's own pages again: MikroTik's defaults back in its hotspot folders, our walled garden gone."""
    with api(mt, timeout=30) as c:
        _, servers = _dirs_and_servers(c, mt)
        _reset(c, servers)
        _walled(c, [])
    setup = dict(mt.setup or {})
    for k in ("login_page", "login_page_url", "login_page_v"):
        setup.pop(k, None)
    mt.portal_source, mt.portal_state, mt.login_page, mt.setup = "router", {}, False, setup
    mt.save(update_fields=["portal_source", "portal_state", "login_page", "setup", "updated"])
    _after_password_change(mt)


def _after_password_change(mt):
    """Routers that keep their own copies of the codes: the page decides which password a code is sent with."""
    try:
        from . import vouchers
        if vouchers.copies_wanted(mt) or vouchers.backup_wanted(mt):
            from ..tasks import sync_vouchers
            sync_vouchers.delay(str(mt.pk))
    except Exception:
        log.debug("voucher copy sync not scheduled", exc_info=True)


def password_style(mt):
    """'same' (the code is also the password) or 'blank' — what the page on this router sends with a code."""
    if mt.portal_source != "box":
        return None
    kind = (mt.portal_state or {}).get("kind")
    if kind == "design":
        from apps.hotspot.models import PortalDesign
        d = PortalDesign.objects.filter(pk=(mt.portal_state or {}).get("design") or None).only("info").first()
        return ((d.info or {}).get("password") if d else None) or "same"
    return "blank" if kind == "ehs" else None


# ------------------------------------------------------------------ keeping routers in step
def schedule(reason=""):
    """The box's page changed: copy it to routers that follow it, a little later (several changes → one copy)."""
    from django.db import transaction

    def go():
        if not cache.add("mikrotik:portal:push", 1, 15):
            return
        try:
            from ..tasks import push_portals
            push_portals.apply_async(kwargs={"reason": reason[:80]}, countdown=15)
        except Exception:
            log.info("page copy to MikroTiks not queued", exc_info=True)
    transaction.on_commit(go)


def due(mt):
    if not (mt.enabled and mt.mode == "hotspot" and mt.portal_source == "box" and mt.portal_auto):
        return False
    st = mt.portal_state or {}
    try:
        if st.get("fingerprint") == fingerprint(mt):
            return False
    except Exception:
        return False
    if st.get("error") and st.get("tried"):
        try:
            import datetime
            tried = datetime.datetime.fromisoformat(st["tried"])
            if (timezone.now() - tried).total_seconds() < RETRY_MINUTES * 60:
                return False                        # it failed a moment ago: wait, do not hammer the router
        except ValueError:
            pass
    return True


def push_due(reason="", force=False):
    """Every router that takes its page from the box and has an older one gets the new page."""
    from ..models import MikroTik
    out = {}
    for mt in MikroTik.objects.filter(enabled=True, mode="hotspot", portal_source="box", portal_auto=True):
        if not force and not due(mt):
            continue
        try:
            st = push(mt, reason=reason)
            out[mt.name] = st["label"]
        except Exception as e:
            msg = str(e)[:300]
            mt.portal_state = {**(mt.portal_state or {}), "error": msg, "tried": timezone.now().isoformat()}
            mt.save(update_fields=["portal_state", "updated"])
            out[mt.name] = f"failed: {msg}"
            try:
                from apps.monitoring.services import notify
                notify("warning", "mikrotik", f"{mt.name}: the customer page could not be updated", msg, dedupe_minutes=60)
            except Exception:
                pass
    return out


def status(mt):
    """For the router page: what is on the router, what should be, and whether they match."""
    kind, d = wanted(mt)
    st = mt.portal_state or {}
    try:
        fp = fingerprint(mt)
    except Exception:
        fp = ""
    at = None
    try:
        import datetime
        at = datetime.datetime.fromisoformat(st["at"]) if st.get("at") else None
    except ValueError:
        at = None
    return {"kind": kind, "design": d, "label": label(kind, d), "state": st, "at": at,
            "in_step": bool(st.get("fingerprint")) and st.get("fingerprint") == fp,
            "hosts": needed_hosts(kind, d)}


# ------------------------------------------------------------------ the router's pages onto the box
def pull(mt, name=""):
    """Copy the router's own hotspot folder to the box's library (the box can then show the same page, or hand it
    to other routers). Text and pictures up to 1 MB each; reads with /file/read (RouterOS 7.13+), and small files
    with their 'contents' on older RouterOS."""
    from apps.hotspot.models import PortalDesign
    files = {}
    with api(mt, timeout=60) as c:
        dirs, _ = _dirs_and_servers(c, mt)
        if not dirs:
            raise RouterError("No hotspot server profile on the router — nothing to copy.")
        d0 = dirs[0]
        rows = [f for f in c.get_resource("/file").get()
                if (f.get("name") or "").startswith(d0 + "/") and (f.get("type") or "") != "directory"]
        try:
            binary = c.get_binary_resource("/file")
        except Exception:
            binary = None
        for f in rows[:designs.MAX_FILES]:
            rel = designs.clean_name(f["name"][len(d0) + 1:])
            size = int(f.get("size") or 0)
            if not rel or size > MAX_PULL:
                continue
            raw = _read(binary, f["name"], size)
            if raw is None and f.get("contents") is not None and len(f.get("contents") or "") >= size:
                raw = (f.get("contents") or "").encode("latin-1", "replace")
            if raw is None:
                continue
            if rel.lower().endswith(designs.TEXT_EXT):
                files[rel] = raw.decode("utf-8", "replace")
            else:
                files[rel] = "b64:" + base64.b64encode(raw).decode()
    if "login.html" not in files:
        raise RouterError("The router did not hand over its login.html (reading files needs RouterOS 7.13 or newer "
                          "for anything larger than 4 KB). Copy the hotspot folder with WinBox and upload it as a .zip.")
    return PortalDesign.objects.create(name=(name or f"{mt.name} — its own pages")[:120], source="router", files=files,
                                       fingerprint=designs.fingerprint(files),
                                       info={"router": mt.name, "dir": d0, "password": "same"})


def _read(binary, path, size):
    """/file/read in pieces (RouterOS 7.13+); a refused piece is asked again smaller. None when not possible."""
    if binary is None:
        return None
    out, offset, chunk = b"", 0, 32768
    while offset < size:
        n = min(chunk, size - offset)
        try:
            rows = binary.call("read", {"file": path.encode(), "offset": str(offset).encode(),
                                        "chunk-size": str(n).encode()})
        except Exception:
            if chunk > 2048:
                chunk //= 2
                continue
            return None
        data = b""
        for r in rows or []:
            v = r.get("data") if isinstance(r, dict) else None
            if v is None and isinstance(r, dict):
                v = r.get(b"data")
            if v:
                data = v if isinstance(v, bytes) else str(v).encode("latin-1", "replace")
                break
        if not data:
            return out if out else None
        out += data
        offset += len(data)
    return out
