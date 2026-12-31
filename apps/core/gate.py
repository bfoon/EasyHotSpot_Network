"""The setup gate: the first page of a new box. Nothing else opens before it is done.

    the installer, for a new box   `ehs gate open` → a key of six signs, shown on the box's own screen and at the end of the install
    the browser                    every page → /welcome/: the key, what the box is for, its modules, your business, your account
    done                           the login page; the person who set the box up is its super user

Only the installer opens it: a box that is updated never sees it. The key proves that somebody can see the box (or its
terminal), so nobody else on the network can take a new box. What the box is for (KITS) chooses the modules and the rooms of
the file server. A module that TapTap sells starts its free trial by itself; without internet the wish waits for the first
answer from TapTap (license.absorb).
"""
import json
import logging
import re
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth import password_validation as PV
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseNotFound, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from .models import ApplianceSettings, Module, audit
from .modules import BY_KEY, MODULES, cannot, invalidate

log = logging.getLogger("ehs.gate")
SIGNS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"           # none that look alike
CACHE = "ehs:gate"
TRIES, WAIT = 10, 600

# always there, whatever the box is for
BASE = ("network", "firewall", "dnsfilter", "security", "devices", "monitoring", "notices", "updates", "backup", "taptap", "buddy")
OFFICE = ("chat", "flows", "sign", "office", "studio", "business", "planner", "forms", "qr", "tools", "pdf", "insights")
# key, name, what it is, icon, colour, modules, rooms of the file server
KITS = [
    {"key": "hotspot", "name": "Wi-Fi hotspot", "line": "Sell internet with vouchers and mobile money", "icon": "bi-wifi", "color": "#2fd27d",
     "modules": ("hotspot", "billing", "analytics"), "say": "Vouchers, a login page, and I count the money with you."},
    {"key": "mikrotik", "name": "MikroTik network", "line": "Be the brain behind your MikroTik routers", "icon": "bi-router", "color": "#38bdf8",
     "modules": ("mikrotik", "hotspot", "billing", "analytics"), "say": "Your routers keep working. I decide who may log in."},
    {"key": "office", "name": "Office", "line": "Files, documents, chat, printing and backup", "icon": "bi-briefcase", "color": "#7c9cff",
     "modules": ("files", "printing", "vault", "ai", "insight"), "rooms": OFFICE, "say": "Documents, printing, payroll. All in your own house."},
    {"key": "shop", "name": "Shop", "line": "Till, stock, invoices and a morning plan", "icon": "bi-shop", "color": "#ff9f5a",
     "modules": ("files", "insight", "vault", "ai"), "rooms": ("shop", "business", "office", "vouchers", "forms", "qr", "chat", "pdf"),
     "say": "I know what is on your shelf, and tell you before it is empty."},
    {"key": "developer", "name": "Developer", "line": "Git, editor, pipelines, Docker and virtual machines", "icon": "bi-braces-asterisk", "color": "#c084fc",
     "modules": ("forge", "ide", "codeintel", "docker", "vm", "agents", "ai", "vault"), "say": "Say what you want to build. I write it with you."},
    {"key": "school", "name": "School", "line": "Safe internet, files for classes, printing", "icon": "bi-mortarboard", "color": "#facc15",
     "modules": ("hotspot", "files", "printing", "proxy"), "rooms": ("chat", "office", "studio", "forms", "planner", "pdf", "tools", "knock"),
     "say": "Safe pages for the children, and a place for every class."},
    {"key": "hotel", "name": "Hotel", "line": "Guest Wi-Fi, room phones, cameras and doors", "icon": "bi-building", "color": "#f472b6",
     "modules": ("hotspot", "billing", "talk", "cctv", "iot", "printing"), "say": "Your guests get Wi-Fi and a phone. You see every door."},
    {"key": "safety", "name": "Cameras and safety", "line": "Record cameras, alarms, doors, SOS", "icon": "bi-camera-video", "color": "#fb7185",
     "modules": ("cctv", "iot", "panic"), "say": "I keep my eyes open while you sleep."},
    {"key": "farm", "name": "Farm and vehicles", "line": "Field plans, prices, sensors, cars on a map", "icon": "bi-truck", "color": "#a3e635",
     "modules": ("insight", "fleet", "iot", "ai"), "say": "Weather, market prices, and where your truck is."},
    {"key": "home", "name": "Home", "line": "Family files, photo backup, cameras, clean internet", "icon": "bi-house-heart", "color": "#5eead4",
     "modules": ("files", "vault", "cctv", "ai"), "rooms": ("chat", "office", "tools", "pdf", "insights"), "say": "Your photos stay at home, with you."},
]
KIT = {k["key"]: k for k in KITS}


# ------------------------------------------------------------------ open or done
def state():
    """{"open": …, "code": …} of the box. Kept for a moment: every request asks."""
    hit = cache.get(CACHE)
    if hit is None:
        try:
            hit = ApplianceSettings.get().gate or {}
        except Exception:                                   # noqa: BLE001 — before the table is there
            return {}
        cache.set(CACHE, hit, 20)
    return hit


def is_open():
    return bool(state().get("open"))


def _keep(s, g):
    s.gate = g
    s.save(update_fields=["gate", "updated"])
    cache.set(CACHE, g, 20)


def open_gate():
    """For a new box. → its key; the same one when the gate stands open already."""
    s = ApplianceSettings.get()
    if (s.gate or {}).get("open"):
        return s.gate["code"]
    c = "".join(secrets.choice(SIGNS) for _ in range(6))
    _keep(s, {"open": True, "code": f"{c[:3]}-{c[3:]}"})
    return s.gate["code"]


def close_gate():
    s = ApplianceSettings.get()
    _keep(s, {k: v for k, v in (s.gate or {}).items() if k in ("kits", "trials")})


def _plain(code):
    return re.sub(r"[^A-Z0-9]", "", str(code or "").upper())


# ------------------------------------------------------------------ in front of every page
STAYS = ("/welcome/", "/static/", "/media/", "/healthz", "/portal/", "/api/v1/desktop/hello", "/wpad.dat", "/proxy.pac", "/keep/", "/mikrotik/hello/", "/mikrotik/page/")


class GateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith("/static/") or not is_open():
            return self.get_response(request)
        if getattr(request, "outside", False):              # a new box is set up by somebody who stands beside it
            return HttpResponseNotFound()
        if path.startswith(STAYS) or path == "/login":      # /login: customers of the hotspot
            return self.get_response(request)
        if path.startswith(("/api/", "/git/")) or request.headers.get("accept", "").startswith("application/json"):
            return JsonResponse({"error": "setup", "detail": "This box is new. Open its address in a browser and set it up first."}, status=503)
        return redirect("/welcome/")


# ------------------------------------------------------------------ what TapTap says about each module
def shelf():
    """Every module for the page: may it run, is it free, on trial, or to be paid."""
    from apps.taptap import license as L
    out = []
    for m in MODULES:
        k = m["key"]
        if m.get("core"):
            continue
        e = L.entry(k)
        if e is None or (e["use"] and not e.get("local_only")):
            how = "free"
        elif e.get("access") == "off" or e["state"] == "off":
            how = "off"
        else:
            how = "trial" if e.get("trial") else "local" if e.get("local_only") else "pay"
        try:
            why = cannot(k)
        except Exception:                                   # noqa: BLE001 — a check that fails says nothing about the box
            log.debug("cannot %s", k, exc_info=True)
            why = ""
        out.append({"key": k, "name": m["label"], "icon": m["icon"], "desc": m["desc"], "how": "no" if why else how, "why": why or (e or {}).get("why") or "",
                    "days": int((e or {}).get("trial") or 0), "base": k in BASE})
    return out


def _taptap():
    """Has TapTap spoken? If not, ask it now, at most every half minute."""
    from apps.taptap import license as L
    if L.raw():
        return True
    if cache.add("ehs:gate:ask", 1, 30):
        L._send_soon()
    return False


def start_trials(keys):
    """Free trials for these modules. → the ones that must wait until TapTap has answered."""
    from apps.taptap import license as L
    from apps.taptap.models import ModuleOrder
    if not L.raw():
        return list(keys)
    for k in keys:
        e = L.entry(k)
        if e is None or not e.get("trial") or (e["use"] and not e.get("local_only")):
            continue
        if ModuleOrder.objects.filter(module=k, period="trial").exists():
            continue                                        # once for each box
        try:
            L.order(k, "trial")
        except ValueError as x:
            log.info("no trial for %s: %s", k, x)
    return []


def license_came():
    """TapTap answered (license.absorb): the trials that were wished for without internet start now."""
    s = ApplianceSettings.objects.first()
    want = (s.gate or {}).get("trials") if s else None
    if want and not s.gate.get("open"):
        left = start_trials(want)
        if left != want:
            _keep(s, {**s.gate, "trials": left})


# ------------------------------------------------------------------ the pages
def _who(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _bad(text, field="", status=400):
    return JsonResponse({"ok": False, "error": text, "field": field}, status=status)


@never_cache
def page(request):
    if not is_open():
        return redirect("/login/")
    if request.method == "POST":
        return _finish(request)
    s = ApplianceSettings.get()
    return render(request, "core/gate.html", {"boot": {
        "inside": bool(request.session.get("gate")), "kits": [{**k, "rooms": None} for k in KITS], "currency": s.currency,
        "name": "" if s.business_name == "My Hotspot" else s.business_name,
        **({"shelf": shelf(), "taptap": _taptap()} if request.session.get("gate") else {})}})


@never_cache
def key(request):
    """The six signs from the box's screen."""
    if request.method != "POST" or not is_open():
        return redirect("/welcome/")
    k = f"gate:fail:{_who(request)}"
    if (cache.get(k) or 0) >= TRIES or (cache.get("gate:fail:all") or 0) >= TRIES * 10:
        return _bad("Too many wrong keys. Wait 10 minutes.", "key", 429)
    if not secrets.compare_digest(_plain(request.POST.get("key")), _plain(state().get("code"))):
        for x in (k, "gate:fail:all"):
            cache.add(x, 0, WAIT)
            cache.incr(x)
        return _bad("That is not the key. Look at the box's screen again.", "key", 403)
    cache.delete(k)
    request.session["gate"] = state()["code"]
    return JsonResponse({"ok": True, "shelf": shelf(), "taptap": _taptap()})


@never_cache
def shelf_now(request):
    """TapTap may answer while the person still chooses."""
    if not is_open() or not request.session.get("gate"):
        return _bad("The gate is closed.", status=403)
    return JsonResponse({"ok": True, "shelf": shelf(), "taptap": _taptap()})


def _finish(request):
    if request.session.get("gate") != state().get("code"):
        return _bad("Type the key of the box first.", "key", 403)
    try:
        d = json.loads(request.body or b"{}")
        kits = [k for k in KITS if k["key"] in d.get("kits", ())]
        want = {k for k in d.get("modules", ()) if k in BY_KEY}
    except (ValueError, TypeError, AttributeError):
        return _bad("I did not understand that. Load the page again.")

    def text(k, n):
        return re.sub(r"\s+", " ", str(d.get(k) or "")).strip()[:n]
    name, phone, currency = text("name", 120), text("phone", 40), text("currency", 8).upper()
    user, full, pw = text("username", 60), text("full", 120), str(d.get("password") or "")
    if not kits and not want:
        return _bad("Choose what this box is for.", "kits")
    if not name:
        return _bad("Give the box a name. Your customers see it.", "name")
    if not re.fullmatch(r"[A-Z]{3,5}", currency):
        return _bad("Choose your money.", "currency")
    if not re.fullmatch(r"[A-Za-z0-9_.@+-]{3,60}", user):
        return _bad("At least 3 letters or numbers, without spaces.", "username")
    if pw.lower() in ("easyhotspot", "password", user.lower()):
        return _bad("Everybody would guess that one. Choose another.", "password")
    User = get_user_model()
    try:
        PV.validate_password(pw, User(username=user, first_name=full), [PV.MinimumLengthValidator(8), PV.CommonPasswordValidator(), PV.NumericPasswordValidator(), PV.UserAttributeSimilarityValidator()])
    except ValidationError:
        return _bad("At least 8 signs." if len(pw) < 8 else "Too easy to guess. Put three words together that only you would think of.", "password")
    with transaction.atomic():
        s = ApplianceSettings.objects.select_for_update().get(pk=ApplianceSettings.get().pk)
        if not (s.gate or {}).get("open"):
            return _bad("Somebody else has just set this box up. Sign in with their name.", status=409)
        me = _super_user(User, user, full, pw)
        rows = {r["key"]: r for r in shelf()}
        on = {k for k in want | set(BASE) if k in rows and rows[k]["how"] not in ("no", "off")}
        for m in MODULES:
            Module.objects.update_or_create(key=m["key"], defaults={"enabled": bool(m.get("core")) or m["key"] in on})
        invalidate()
        if "files" in on:
            _rooms(kits)
        s.business_name, s.business_phone, s.currency = name, phone, currency
        if not on & {"hotspot"}:
            s.setup_complete = True                         # nothing left to do before it works
        s.gate = {"kits": [k["key"] for k in kits], "trials": sorted(on)}
        s.save()
        audit(request, "setup-gate", s, by=me.get_username(), kits=s.gate["kits"], modules=sorted(on))
        transaction.on_commit(_after)
    ports = "hotspot" in on and not s.setup_complete
    request.session.flush()
    request.session["gate_user"] = me.get_username()
    request.session["gate_name"] = name
    return JsonResponse({"ok": True, "next": "/login/?next=" + ("/setup/" if ports else "/"), "trials": [rows[k]["name"] for k in sorted(on) if rows[k]["how"] == "trial"]})


def _super_user(User, name, full, pw):
    """The account the installer made becomes this person's: there is one super user, and his old password is gone."""
    me = User.objects.filter(username__iexact=name).first() or User.objects.filter(is_superuser=True).order_by("pk").first() or User()
    for x in User.objects.filter(is_superuser=True).exclude(pk=me.pk):
        x.set_unusable_password()
        x.is_active = False
        x.save()
    me.username, me.first_name, me.last_name = name, full.split(" ")[0][:150] if full else "", " ".join(full.split(" ")[1:])[:150]
    me.is_superuser = me.is_staff = me.is_active = True
    me.set_password(pw)
    me.save()
    p = me.profile
    p.role = "superadmin"
    p.save()
    return me


def _rooms(kits):
    """The file server shows the rooms this work needs. The others wait in Files › Settings."""
    from apps.files import parts
    from apps.files.models import FilesSettings
    want = {r for k in kits for r in k.get("rooms", ())}
    if not want:
        return                                              # chosen by hand: everything stays open
    fs = FilesSettings.get()
    fs.parts = {p["key"]: "on" if p["key"] in want else "off" for p in parts.PARTS}
    fs.chat_enabled = "chat" in want
    fs.save()
    parts.forget()


def _after():
    """After the database has it: the trials, and does the box have something to apply?"""
    cache.delete(CACHE)
    try:
        license_came()
    except Exception:                                       # noqa: BLE001 — the box is set up; the wish stays written down
        log.exception("trials")
    try:
        from .services.apply import recheck_dirty
        recheck_dirty()
    except Exception:                                       # noqa: BLE001
        log.debug("recheck", exc_info=True)
