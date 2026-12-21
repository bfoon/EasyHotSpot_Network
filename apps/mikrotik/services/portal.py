"""Where a MikroTik's customer portal comes from — the router itself, or this box.

  router  The router's own page. The box leaves the router's hotspot folder alone (MikroTik's pages, your own, or
          pages TapTap put on the router directly).
  box     The box's portal, live. Customers on the router see the portal the box serves itself — exactly what the
          box shows, always the latest (a page TapTap updates reaches them at once), nothing to re-upload. The router
          only keeps small hand-off pages: they check that the box answers, then send the phone to
          http://<box>/portal/r/<router>/ with the router's own values (login address, MAC, error …). The box fills
          the page in and its login form posts back to the router, which asks the box (RADIUS) as always. If the box
          does not answer within a few seconds, the hand-off page shows a simple login page of its own, so nobody
          is stuck; `…/login?var=stay` shows that page on purpose (the box's page links to it as a safety net).
  copy    A copy of the box's portal in the router's hotspot folder: the router shows it by itself, even while the
          box is away. Uploaded by hand, or automatically whenever it changes on the box (``portal_auto``).

What the router gets is chosen per router (``portal_pick``): whatever customers see on the box, EasyHotSpot's page
in the box's colours, or one design. Pages a design does not have (connected, status, logout) are EasyHotSpot's, so
customers never meet the router's own pages.

Getting files onto the router, in order: the router downloads them from the box (/tool fetch); if fetch is not
available (switched off, or a simulator such as TikLab), the box writes them over the API (/file contents); if the
router keeps only part of a big file that way, over FTP. Every upload is checked afterwards (file sizes on the
router), and the portal guard checks again every few minutes: when something else replaced the pages (TapTap
installing its portal on the router directly, WinBox, a reset), the box puts its portal back and says so.
"""
import base64
import contextlib
import datetime
import hashlib
import hmac
import io
import ipaddress
import logging
import re
from urllib.parse import quote, urlparse

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.utils import timezone

from apps.hotspot import designs
from apps.hotspot.mtpages import safe_url

from .routeros import LOGIN_PAGE_V, RouterError, api, box_address

log = logging.getLogger("ehs.mikrotik")
WG_TAG = "EasyHotSpot portal"
MAX_PULL = 1024 * 1024
RETRY_MINUTES = 10
GUARD_MINUTES = 5
PAGES = ("login.html", "alogin.html", "status.html", "logout.html")
EHS_TEMPLATES = {n: f"mikrotik/{n}" for n in PAGES}
# what each hand-off page passes on to the box (the router fills these in)
HANDOFF = {
    "login.html": ("", ("link-login-only", "link-login", "link-orig", "mac", "ip", "error", "username", "trial")),
    "alogin.html": ("alogin", ("link-login-only", "link-logout", "link-status", "link-redirect", "link-orig", "username",
                               "uptime", "session-time-left", "ip", "mac", "bytes-in-nice", "bytes-out-nice")),
    "status.html": ("status", ("link-login-only", "link-logout", "link-status", "link-redirect", "username", "uptime",
                               "session-time-left", "ip", "mac", "bytes-in-nice", "bytes-out-nice",
                               "remain-bytes-total", "refresh-timeout-secs")),
    "logout.html": ("logout", ("link-login-only", "link-login", "username", "uptime", "ip", "mac", "bytes-in-nice",
                               "bytes-out-nice")),
}
METHODS = ("fetch", "contents", "ftp")
METHOD_LABEL = {"fetch": "the router downloaded it", "contents": "written over the API", "ftp": "sent by FTP"}


def page_token(mt):
    return hmac.new(settings.SECRET_KEY.encode(), f"mt-login:{mt.pk}".encode(), hashlib.sha256).hexdigest()[:20]


# ------------------------------------------------------------------ what the router should show
def wanted(mt):
    """('ehs', None) or ('design', design with files) — the portal this router's customers should see."""
    if mt.portal_pick == "ehs":
        return "ehs", None
    if mt.portal_pick == "design":
        d = designs.load(mt.portal_design_id)
        return ("design", d) if d else ("ehs", None)
    shows, d = designs.what_customers_see()
    return ("design", d) if d else ("ehs", None)


def _ehs_ctx():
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
    return {"biz": a, "theme": t, "logo": logo, "currency": a.currency,
            "plans": Plan.objects.filter(active=True).order_by("price")[:8]}


def capitals_only(mt=None):
    """May the phone's keyboard type capitals in the code box? Only while every code in play is in capitals: TapTap
    can make codes with small letters (its code format), and the router checks the names of its own users exactly,
    so a keyboard that types AB12CD for ab12cd makes the router refuse the code."""
    if mt is not None and ((getattr(mt, "setup", None) or {}).get("voucher_guard") or {}).get("small_letters"):
        return False
    from django.core.cache import cache
    hit = cache.get(SMALL_KEY)
    if hit is None:
        from apps.hotspot.models import Voucher
        hit = Voucher.objects.filter(status__in=("unused", "active"), removed_at__isnull=True,
                                     code__regex=r"[a-z]").exists()
        cache.set(SMALL_KEY, hit, 600)
    return not hit


SMALL_KEY = "ehs:codes-small-letters"


def ehs_pages(mt=None):
    """EasyHotSpot's pages in MikroTik format (login, connected, status, logout), in the box's portal colours."""
    ctx = {**_ehs_ctx(), "caps": capitals_only(mt)}
    return {n: render_to_string(t, ctx).encode("utf-8") for n, t in EHS_TEMPLATES.items()}


def ehs_page(mt=None):
    return ehs_pages(mt)["login.html"]


def live_base(mt, box):
    """Where the router's pages send customers: the box's name when the router keeps that name pointed at the box
    (routeros.install_follow — a new address for the box changes nothing on the pages), else its address."""
    follow = (getattr(mt, "setup", None) or {}).get("follow") or {}
    host = follow.get("name") if follow.get("name") and follow.get("mac") else box
    return f"http://{host}/portal/r/{mt.pk}"


def handoff(page, name, base):
    """A page of EasyHotSpot's (``page``, bytes) that first sends the phone to the box's live portal."""
    suffix, fields = HANDOFF[name]
    html = page.decode("utf-8")
    head = ("$(if var == 'stay')$(else)<style>html.ehs-h body>*{display:none!important}"
            "html.ehs-h #ehs-wait{display:block!important}</style>"
            "<script>document.documentElement.className+=' ehs-h';</script>$(endif)")
    wait = ('<div id="ehs-wait" style="display:none;text-align:center;padding:42vh 20px 0;'
            'font:600 1.05rem system-ui,sans-serif;color:#5b6b62">Opening the Wi-Fi page…</div>')
    inputs = "".join(f'<input type="hidden" name="{f}" value="$({f})">' for f in fields)
    action = f"{base}/{suffix}"
    tail = (f'<form id="ehs-hand" method="get" action="{action}" style="display:none">{inputs}</form>'
            "<script>/* EasyHotSpot: this router shows the box's portal, live. If the box does not answer, the page "
            "above is shown instead. */(function(){var H=document.documentElement,f=document.getElementById('ehs-hand');"
            "function own(){H.className=H.className.replace(/(^|\\s)ehs-h(?=\\s|$)/g,' ');}"
            "if(!/(^|\\s)ehs-h(\\s|$)/.test(H.className)||!f)return;"
            "var L=['link-login-only','link-login','link-logout','link-status'];"
            "for(var i=0;i<L.length;i++){var e=f.elements[L[i]];if(e&&e.value){var a=document.createElement('a');"
            "a.href=e.value;e.value=a.href;}}"
            "var done=false,img=new Image(),t=setTimeout(function(){if(!done){done=true;own();}},3500);"
            "img.onload=function(){if(!done){done=true;clearTimeout(t);f.submit();}};"
            "img.onerror=function(){if(!done){done=true;clearTimeout(t);own();}};"
            f"img.src='{base}/ping.gif?t='+new Date().getTime();}})();</script>")
    m = re.search(r"<head[^>]*>", html, re.I)
    html = html[:m.end()] + head + html[m.end():] if m else head + html
    m = re.search(r"<body[^>]*>", html, re.I)
    html = html[:m.end()] + wait + html[m.end():] if m else wait + html
    i = html.lower().rfind("</body>")
    html = html[:i] + tail + html[i:] if i >= 0 else html + tail
    return html.encode("utf-8")


def router_files(mt, box=None):
    """(kind, design, {file name: bytes}) — exactly what goes into the router's hotspot folder."""
    kind, d = wanted(mt)
    ehs = ehs_pages(mt)
    if mt.portal_source == "box":
        base = live_base(mt, box or mt.box_address or "")
        return kind, d, {n: handoff(ehs[n], n, base) for n in PAGES}
    files = {n: designs.file_bytes(d, n) for n in d.files} if d else {}
    for n in PAGES:
        files.setdefault(n, ehs[n])              # a design without a status page still never shows the router's
    box = box or mt.box_address or ""
    if box and sos_reaches(mt):                  # the community emergency, live from the box (not baked in)
        from apps.panic.services.portal import with_remote_sos
        for n in PAGES:
            if files.get(n):
                files[n] = with_remote_sos(files[n].decode("utf-8", "replace"), f"http://{box}").encode("utf-8")
    return kind, d, files


def sos_reaches(mt):
    """Customers of a router that shows a copy of the box's portal get the SOS from the box (live customers get it
    with the box's page itself): the module and its login-page setting are on."""
    if mt.portal_source != "copy":
        return False
    try:
        from apps.panic.services.portal import is_on
        return is_on()
    except Exception:
        return False


def file_for(mt, name):
    """The bytes the router downloads for ``name`` (None: not part of what it gets)."""
    return router_files(mt)[2].get(name)


def _fp(mode, files):
    h = hashlib.sha1(mode.encode())
    for n in sorted(files):
        h.update(n.encode() + b"\0" + hashlib.sha1(files[n]).digest())
    return h.hexdigest()


def fingerprint(mt):
    box = mt.box_address or ""
    return _fp(mt.portal_source + "|" + box, router_files(mt, box)[2])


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


def _clean_error(e):
    """routeros_api: ('Error "failure: fetch is disabled" executing command b'/tool/fetch …') → the message."""
    from .routeros import router_message
    return router_message(e)[:160]


# ------------------------------------------------------------------ on the router
def _profiles(c, mt):
    out = []
    for p in c.get_resource("/ip/hotspot/profile").get():
        if mt.hotspot_profile and p.get("name") != mt.hotspot_profile:
            continue
        # RouterOS 7: html-directory-override wins over html-directory
        d = (p.get("html-directory-override") or p.get("html-directory") or "hotspot").strip().strip("/")
        out.append({"id": p.get("id") or p.get(".id"), "name": p.get("name"), "dir": d, "dns": p.get("dns-name") or "",
                    "address": p.get("hotspot-address") or "", "login_by": p.get("login-by") or ""})
    return out


def _servers(c, profiles):
    names = {p["name"] for p in profiles}
    return [s.get("name") for s in c.get_resource("/ip/hotspot").get() if s.get("profile") in names]


def _dirs_and_servers(c, mt):
    profs = _profiles(c, mt)
    return sorted({p["dir"] for p in profs}), _servers(c, profs)


def _reset(c, servers):
    hs = c.get_resource("/ip/hotspot")
    for name in servers:
        with contextlib.suppress(Exception):
            hs.call("reset-html", {"numbers": name})


def _walled(c, hosts, box=None, why="customers see its portal"):
    """Our walled-garden entries = exactly ``hosts`` (HTTP and HTTPS) and, for the live portal (or the emergency
    on a copy), the box itself; the router's other entries are left alone."""
    for path, extra in (("/ip/hotspot/walled-garden", {}), ("/ip/hotspot/walled-garden/ip", {"action": "accept"})):
        res = c.get_resource(path)
        have = {}
        for w in res.get():
            if (w.get("comment") or "").startswith(WG_TAG):
                key = w.get("dst-host") or ("@" + (w.get("dst-address") or ""))
                have.setdefault(key, []).append(w.get("id") or w.get(".id"))
        want = set(hosts) | ({"@" + box} if box and path.endswith("/ip") else set())
        for key, ids in have.items():
            for i in (ids if key not in want else ids[1:]):
                with contextlib.suppress(Exception):
                    res.remove(id=i)
        for key in sorted(want - set(have)):
            if key.startswith("@"):
                res.add(**{"dst-address": key[1:], "comment": f"{WG_TAG}: the box ({why})", **extra})
            else:
                res.add(**{"dst-host": key, "comment": f"{WG_TAG}: TapTap page needs {key} before login", **extra})


def _ensure_pap(c, mt, profiles, setup):
    """The box's live portal sends the password as typed (like TapTap's hosted pages): the profiles must take it."""
    saved = dict(setup.get("portal_login_by") or {})
    res = c.get_resource("/ip/hotspot/profile")
    for p in profiles:
        parts = [x for x in p["login_by"].split(",") if x]
        if "http-pap" in parts:
            continue
        saved.setdefault(p["name"], p["login_by"])
        res.set(id=p["id"], **{"login-by": ",".join(sorted(set(parts) | {"http-pap"}))})
    return saved


def _restore_pap(c, setup):
    saved = setup.pop("portal_login_by", None) or {}
    if not saved:
        return
    res = c.get_resource("/ip/hotspot/profile")
    for p in res.get():
        if p.get("name") in saved:
            with contextlib.suppress(Exception):
                res.set(id=p.get("id") or p.get(".id"), **{"login-by": saved[p.get("name")]})


def _size(row):
    v = str(row.get("size") or "").strip()
    return int(v) if v.isdigit() else None


def _file_rows(c):
    return {r.get("name"): r for r in c.get_resource("/file").get()}


def _is_text(name, data):
    if b"\0" in data or not name.lower().endswith(designs.TEXT_EXT):
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _by_fetch(c, url, dst):
    c.get_resource("/tool").call("fetch", {"url": url, "dst-path": dst, "mode": "http"})


def _by_contents(c, dst, data):
    res = c.get_resource("/file")
    text = data.decode("utf-8")
    rows = res.get(name=dst)
    if rows:
        res.set(id=rows[0].get("id") or rows[0].get(".id"), contents=text)
    else:
        res.add(name=dst, contents=text)
    got = _size((res.get(name=dst) or [{}])[0])
    if got is not None and got != len(data):
        raise RouterError(f"the router kept {got} of {len(data)} bytes")


def _by_ftp(mt, dst, data):
    import ftplib
    with ftplib.FTP() as f:
        f.connect(mt.host, 21, timeout=15)
        f.login(mt.username, mt.password)
        parts = dst.split("/")
        for i in range(1, len(parts)):
            with contextlib.suppress(ftplib.error_perm):
                f.mkd("/".join(parts[:i]))
        f.storbinary("STOR " + dst, io.BytesIO(data))


def _send(c, mt, dirs, files, base, prefer=""):
    """Every file into every folder, each the first way the router takes. Returns the ways used."""
    order = [m for m in ([prefer] if prefer in METHODS else []) + list(METHODS)]
    order = list(dict.fromkeys(order))
    dead, used = {}, []
    for dr in dirs:
        for n in sorted(files):
            data, dst, errs = files[n], f"{dr}/{n}", []
            for m in order:
                if m in dead or (m == "contents" and not _is_text(n, data)):
                    continue
                try:
                    if m == "fetch":
                        _by_fetch(c, f"{base}/{n}", dst)
                    elif m == "contents":
                        _by_contents(c, dst, data)
                    else:
                        _by_ftp(mt, dst, data)
                    if m not in used:
                        used.append(m)
                    break
                except Exception as e:
                    msg = _clean_error(e)
                    errs.append(f"{m}: {msg}")
                    if m in ("fetch", "ftp"):
                        dead[m] = msg            # a way the router refuses is not tried again for every file
            else:
                tried = errs or [f"{k}: {v}" for k, v in dead.items()]
                raise RouterError(f"The router did not take {n} ({'; '.join(tried)})")
    return used


def push(mt, reason="", box=None):
    """Put the portal on the router now (live hand-off pages, or the copy). Returns the new state; raises RouterError."""
    box = box or mt.box_address or box_address(mt)
    kind, d, files = router_files(mt, box)
    names = sorted(files)
    fp = _fp(mt.portal_source + "|" + box, files)
    hosts = needed_hosts(kind, d)
    st = mt.portal_state or {}
    before = set(st.get("files") or [])
    if mt.login_page and not before:
        before = {"login.html"}
    base = f"http://{box}/mikrotik/page/{mt.pk}/{page_token(mt)}"
    setup = dict(mt.setup or {})
    with api(mt, timeout=60) as c:
        profs = _profiles(c, mt)
        dirs, servers = sorted({p["dir"] for p in profs}), _servers(c, profs)
        if not dirs:
            raise RouterError("No hotspot server profile on the router" + (f" named {mt.hotspot_profile}" if mt.hotspot_profile
                              else "") + " — set up the hotspot on the MikroTik first (IP → Hotspot → Hotspot Setup).")
        if before - set(names):
            _reset(c, servers)                 # files the old page had and this one has not: MikroTik's own again
        used = _send(c, mt, dirs, files, base, prefer=st.get("method", ""))
        if mt.portal_source == "box":
            _walled(c, hosts, box)
        elif sos_reaches(mt):                  # phones must reach the box's emergency app before they log in
            _walled(c, hosts, box, why="community emergency")
        else:
            _walled(c, hosts)
        if mt.portal_source == "box":
            setup["portal_login_by"] = _ensure_pap(c, mt, profs, setup)
        rows = _file_rows(c)
    sizes = {f"{dr}/{n}": len(files[n]) for dr in dirs for n in names}
    bad = [p for p, s in sizes.items() if p not in rows or (_size(rows[p]) is not None and _size(rows[p]) != s)]
    if bad:
        raise RouterError("Checked on the router afterwards: " + ", ".join(bad[:4]) + " did not arrive whole.")
    hosts_ok = sorted({h for p in profs for h in (p["dns"], p["address"]) if h} | set(setup.get("addresses") or [])
                      | {mt.host})
    now = timezone.now().isoformat()
    state = {"fingerprint": fp, "files": names, "dirs": dirs, "at": now, "error": "", "label": label(kind, d),
             "kind": kind, "hosts": hosts, "reason": reason[:80], "design": str(d.pk) if d else "",
             "mode": mt.portal_source, "box": box, "method": used[0] if used else "", "methods": used,
             "sizes": sizes, "verified": now, "hosts_ok": hosts_ok, "dns": [p["dns"] for p in profs if p["dns"]],
             "guard": st.get("guard") or {}}
    mt.portal_state = state
    mt.login_page = True
    mt.box_address = mt.box_address or box
    setup.update({"login_page": dirs, "login_page_url": f"{base}/login.html", "login_page_v": LOGIN_PAGE_V})
    mt.setup = setup
    mt.save(update_fields=["portal_state", "login_page", "box_address", "setup", "updated"])
    _after_password_change(mt)
    return state


def restore(mt):
    """The router's own pages again: MikroTik's defaults back in its hotspot folders, our walled garden gone."""
    setup = dict(mt.setup or {})
    with api(mt, timeout=30) as c:
        _, servers = _dirs_and_servers(c, mt)
        _reset(c, servers)
        _walled(c, [])
        _restore_pap(c, setup)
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
    if mt.portal_source not in ("box", "copy"):
        return None
    kind = (mt.portal_state or {}).get("kind")
    if kind == "design":
        from apps.hotspot.models import PortalDesign
        d = PortalDesign.objects.filter(pk=(mt.portal_state or {}).get("design") or None).only("info").first()
        return ((d.info or {}).get("password") if d else None) or "same"
    if kind == "ehs":         # page 2 sent codes with an empty password; 1 and 3 send the code (3 then tries empty)
        return "blank" if (mt.setup or {}).get("login_page_v", 1) == 2 else "same"
    return None


# ------------------------------------------------------------------ the portal guard
def guard(mt):
    """Is the box's portal still what the router has? 'ok', 'restored', 'replaced' (not put back), or None."""
    st = mt.portal_state or {}
    if mt.portal_source not in ("box", "copy") or not mt.portal_guard or not st.get("sizes") or st.get("error"):
        return None
    with api(mt, timeout=15) as c:
        rows = _file_rows(c)
    bad = [p for p, s in st["sizes"].items()
           if p not in rows or (_size(rows[p]) is not None and _size(rows[p]) != s)]
    now = timezone.now()
    if not bad:
        mt.portal_state = {**st, "verified": now.isoformat(), "replaced": []}
        mt.save(update_fields=["portal_state", "updated"])
        return "ok"
    g = dict(st.get("guard") or {})
    if mt.portal_source == "copy" and not mt.portal_auto:
        mt.portal_state = {**st, "replaced": bad[:8]}
        mt.save(update_fields=["portal_state", "updated"])
        return "replaced"
    recent = [t for t in g.get("times", []) if (now - datetime.datetime.fromisoformat(t)).total_seconds() < 3600]
    push(mt, reason="its page had been replaced — put back")
    recent.append(now.isoformat())
    mt.refresh_from_db(fields=["portal_state"])
    mt.portal_state = {**mt.portal_state, "guard": {"times": recent[-10:], "last": now.isoformat(),
                                                     "count": int(g.get("count", 0)) + 1, "files": bad[:8]}}
    mt.save(update_fields=["portal_state", "updated"])
    try:
        from apps.monitoring.services import notify
        if len(recent) >= 3:
            notify("warning", "mikrotik", f"{mt.name}: something keeps replacing the customer portal",
                   f"Put back {len(recent)} times in the last hour ({', '.join(bad[:3])}). Is TapTap installing its "
                   "portal on this router directly? Let the router take the page from the box only.", dedupe_minutes=60)
        else:
            notify("info", "mikrotik", f"{mt.name}: the box's portal was put back on the router",
                   f"{', '.join(bad[:3])} had been replaced.", dedupe_minutes=30)
    except Exception:
        pass
    return "restored"


def guard_due(mt, now=None):
    st = mt.portal_state or {}
    if mt.portal_source not in ("box", "copy") or not mt.portal_guard or not st.get("verified"):
        return False
    try:
        last = datetime.datetime.fromisoformat(st["verified"])
    except ValueError:
        return True
    return ((now or timezone.now()) - last).total_seconds() >= GUARD_MINUTES * 60 - 5


# ------------------------------------------------------------------ keeping routers in step
def schedule(reason=""):
    """The box's page changed: update routers that follow it, a little later (several changes → one upload)."""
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


def _follows(mt):
    """Live hand-off pages are always kept current; a copy only with "upload the latest automatically"."""
    return mt.portal_source == "box" or (mt.portal_source == "copy" and mt.portal_auto)


def due(mt):
    if not (mt.enabled and mt.mode == "hotspot" and _follows(mt)):
        return False
    st = mt.portal_state or {}
    try:
        if st.get("fingerprint") == fingerprint(mt):
            return False
    except Exception:
        return False
    if st.get("error") and st.get("tried"):
        try:
            tried = datetime.datetime.fromisoformat(st["tried"])
            if (timezone.now() - tried).total_seconds() < RETRY_MINUTES * 60:
                return False                        # it failed a moment ago: wait, do not hammer the router
        except ValueError:
            pass
    return True


def push_due(reason="", force=False):
    """Every router that takes its portal from the box and has an older version gets the new one."""
    from ..models import MikroTik
    out = {}
    for mt in MikroTik.objects.filter(enabled=True, mode="hotspot", portal_source__in=("box", "copy")):
        if not force and not due(mt):
            continue
        try:
            st = push(mt, reason=reason)
            out[mt.name] = st["label"]
        except Exception as e:
            msg = _clean_error(e)
            mt.portal_state = {**(mt.portal_state or {}), "error": msg, "tried": timezone.now().isoformat()}
            mt.save(update_fields=["portal_state", "updated"])
            out[mt.name] = f"failed: {msg}"
            try:
                from apps.monitoring.services import notify
                notify("warning", "mikrotik", f"{mt.name}: the customer portal could not be updated", msg, dedupe_minutes=60)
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

    def when(k):
        try:
            return datetime.datetime.fromisoformat(st[k]) if st.get(k) else None
        except ValueError:
            return None
    try_url = ""
    if st.get("dns"):
        try_url = f"http://{st['dns'][0]}/login"
    return {"kind": kind, "design": d, "label": label(kind, d), "state": st, "at": when("at"),
            "verified": when("verified"), "tried": when("tried"),
            "in_step": bool(st.get("fingerprint")) and st.get("fingerprint") == fp and st.get("mode") == mt.portal_source,
            "hosts": needed_hosts(kind, d), "methods": [METHOD_LABEL.get(m, m) for m in st.get("methods") or []],
            "guard_last": (datetime.datetime.fromisoformat(st["guard"]["last"])
                           if (st.get("guard") or {}).get("last") else None),
            "try_url": try_url}


# ------------------------------------------------------------------ the box's live portal, for one router
_MAC = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_IP = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_DUR = re.compile(r"^[0-9wdhms:]{0,24}$")
_NICE = re.compile(r"^[0-9.]{1,12} ?[KMGTP]?i?B$")


def _host_ok(mt, url):
    u = urlparse(url or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    h = u.hostname.lower()
    st = mt.portal_state or {}
    known = {x.lower() for x in (st.get("hosts_ok") or []) + list((mt.setup or {}).get("addresses") or []) + [mt.host]}
    if h in known:
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def router_vars(mt, params, name):
    """The router's own values, sent by its hand-off page — checked, so the page can only ever post to the router."""
    g = params
    lo = g.get("link-login-only", "")
    if not _host_ok(mt, lo):
        return None
    u = urlparse(lo)
    root = f"{u.scheme}://{u.netloc}"
    orig = safe_url(g.get("link-orig", ""))

    def link(key, default):
        v = g.get(key, "")
        return v if _host_ok(mt, v) else default

    text = lambda k, n: re.sub(r"[\x00-\x1f]", " ", g.get(k, ""))[:n]  # noqa: E731
    dur = lambda k: g.get(k, "") if _DUR.match(g.get(k, "")) else ""  # noqa: E731
    nice = lambda k: g.get(k, "") if _NICE.match(g.get(k, "")) else ""  # noqa: E731
    v = {
        "hostname": u.hostname or "", "identity": mt.identity or mt.name, "server-name": "hotspot",
        "server-address": u.netloc, "link-login-only": lo,
        "link-login": link("link-login", f"{lo}?dst={quote(orig, safe='')}" if orig else lo),
        "link-logout": link("link-logout", f"{root}/logout"), "link-status": link("link-status", f"{root}/status"),
        "link-orig": orig, "link-redirect": safe_url(g.get("link-redirect", "")) or orig or f"{root}/status",
        "link-advert": "", "mac": g.get("mac", "").upper() if _MAC.match(g.get("mac", "")) else "",
        "ip": g.get("ip", "") if _IP.match(g.get("ip", "")) else "", "username": text("username", 64),
        "error": text("error", 200), "error-orig": text("error", 200),
        "trial": "yes" if g.get("trial") == "yes" else "no", "popup": "true", "login-by": "http-pap",
        # the box's page sends the password as typed: the router accepts it (http-pap, set when the portal went live)
        "chap-id": "", "chap-challenge": "", "http-status": "200",
        "logged-in": "no" if name == "login.html" else "yes", "uptime": dur("uptime"),
        "session-time-left": dur("session-time-left"), "bytes-in-nice": nice("bytes-in-nice"),
        "bytes-out-nice": nice("bytes-out-nice"),
        "remain-bytes-total": g.get("remain-bytes-total", "") if re.match(r"^[0-9.]{1,15} ?[KMGTiB]*$",
                                                                          g.get("remain-bytes-total", "")) else "",
        "refresh-timeout": "1m", "refresh-timeout-secs": "60",
    }
    return v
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
