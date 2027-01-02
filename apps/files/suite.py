"""EHS Business Apps: the office side of the box as a place of its own.

    /files/apps/                    every app this person may open, what they used last, what waits for them
    /files/apps/docs|sheets|slides/ the start page of an editor: new, templates, and all files of that kind
    /files/apps/view/<file>/        one file on a page of its own (a picture, a PDF, a film…)
    /files/apps/data/               the first page as data, for its own refresh and for the desktop app (desktop/ehs-business)

It works in every browser. Inside the desktop app (its browser name says EHS-Business/…) the pages of the file server leave out the
menu of the box: the app has tabs instead. Which apps are there is decided as in the menu: rooms, shop, payslips (apps/core/menu.py).
"""
import logging
import re

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, media
from .models import File, Used

log = logging.getLogger("ehs.suite")
AGENT = "EHS-Business/"
KEEP = 120                                          # things remembered for each person
# key, name, what it is, address, group, room (parts.py; "" = always there)
APPS = [
    ("files", "Files", "Folders, sharing and versions", "/files/", "Office", ""),
    ("docs", "Docs", "Letters, reports, contracts", "/files/apps/docs/", "Office", "office"),
    ("sheets", "Sheets", "Tables, formulas and charts", "/files/apps/sheets/", "Office", "office"),
    ("slides", "Slides", "Presentations to show", "/files/apps/slides/", "Office", "office"),
    ("pdf", "PDF", "Join, split, protect, black out", "/files/pdf/", "Office", "pdf"),
    ("studio", "Studio", "Flyers, posts, cards and films", "/files/office/studio/", "Office", "studio"),
    ("chat", "Chat", "Messages and groups", "/files/chat/", "Together", "chat"),
    ("meetings", "Meeting Notes", "Minutes that write themselves", "/files/meetings/", "Together", "meetings"),
    ("planner", "Planner", "Tasks on boards", "/files/planner/", "Together", "planner"),
    ("forms", "Forms", "Surveys, sign-ups, orders", "/files/forms/", "Together", "forms"),
    ("flows", "Workflows", "Requests and approvals", "/files/flows/", "Together", "flows"),
    ("sign", "EasySign", "Send documents to sign", "/files/sign/", "Together", "sign"),
    ("knock", "Kura and Hanns", "Phones and screens, live", "/files/knock/", "Together", "knock"),
    ("till", "Till", "Sell at the counter", "/files/shop/till/", "Business", "shop"),
    ("shop", "Shop", "Stock, orders, figures", "/files/shop/", "Business", "shop"),
    ("business", "Business", "Payroll, invoices, expenses", "/files/business/", "Business", "business"),
    ("payslips", "My payslips", "What you were paid", "/files/business/me/", "Business", "business"),
    ("vouchers", "Vouchers", "Fuel, meals and discounts", "/files/vouchers/", "Business", "vouchers"),
    ("qr", "QR codes", "One, or a whole list", "/files/qr/", "Tools", "qr"),
    ("tools", "File tools", "Zip, convert and lock", "/files/tools/", "Tools", "tools"),
    ("storage", "Storage", "What takes the space", "/files/insights/", "Tools", "insights"),
]
APP = {a[0]: a for a in APPS}
KINDS = {"docs": ("doc", "Docs", "document", r"\.(ehdoc|docx|odt|rtf|md)$"), "sheets": ("sheet", "Sheets", "spreadsheet", r"\.(ehsheet|xlsx|ods|csv)$"),
         "slides": ("slides", "Slides", "presentation", r"\.(ehslides|pptx|odp)$")}
ICON = {"doc": "docs", "sheet": "sheets", "slides": "slides", "design": "studio", "pdf": "pdf", "image": "image", "video": "video"}


def inside(request):
    """Asked by the desktop app?"""
    return AGENT in request.META.get("HTTP_USER_AGENT", "")


def context(request):
    return {"suite": True} if inside(request) else {}


# ------------------------------------------------------------------ which apps
def apps_for(user):
    from apps.business.services import mine
    from apps.core.menu import _rooms
    shut = _rooms(user)
    from . import parts
    closed = set(parts.closed(user))
    out = []
    for key, name, line, url, group, room in APPS:
        if room in closed or url.startswith(tuple(s for s in shut if not s.startswith("=")) or ("?",)) or "=" + url in shut:
            continue
        if key == "business" and not _books(user) or key == "payslips" and not mine(user).exists():
            continue
        out.append({"key": key, "name": name, "line": line, "url": url, "group": group})
    return out


def _books(user):
    from apps.business.services import can_books, can_payroll
    return can_books(user) or can_payroll(user)


# ------------------------------------------------------------------ what somebody used
PLACES = [(re.compile(p), k) for p, k in (
    (r"^/files/office/(?:doc|sheet|slides|design)/([0-9a-f-]{36})/$", "file"), (r"^/files/apps/view/([0-9a-f-]{36})/$", "file"),
    (r"^/files/planner/([0-9a-f-]{36})/$", "plan"), (r"^/files/forms/([0-9a-f-]{36})/$", "form"))]


def used(user, kind, ref):
    """This person has opened it, now."""
    n = Used.objects.filter(user=user, kind=kind, ref=ref).update(at=timezone.now())
    if not n:
        Used.objects.create(user=user, kind=kind, ref=ref, at=timezone.now())
        for old in Used.objects.filter(user=user).order_by("-at").values_list("pk", flat=True)[KEEP:KEEP + 20]:
            Used.objects.filter(pk=old).delete()


class UsedMiddleware:
    """Remembers which files, plans and forms somebody opened (meetings say it themselves, apps/meetings/api.py). Only the page itself counts, not what it loads."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        r = self.get_response(request)
        if request.method == "GET" and request.path.startswith("/files/") and r.status_code == 200 and getattr(request, "user", None) and request.user.is_authenticated:
            for rx, kind in PLACES:
                m = rx.match(request.path)
                if m:
                    try:
                        used(request.user, kind, m.group(1))
                    except Exception:               # noqa: BLE001 — two tabs at once, or a database that only reads: the page counts
                        log.debug("used", exc_info=True)
                    break
        return r


def _file(f, at=None):
    from apps.office import store
    k = store.kind_of(f)
    return {"type": "file", "id": str(f.pk), "name": f.name.rsplit(".", 1)[0] if k and f.name.lower().endswith((".ehdoc", ".ehsheet", ".ehslides", ".ehdesign")) else f.name,
            "icon": ICON.get(k or f.kind, "file"), "url": store.editor_url(f) or f"/files/apps/view/{f.pk}/", "where": f.folder.name, "folder": f"/files/f/{f.folder_id}/", "at": (at or f.updated).isoformat(),
            "thumb": f"/api/v1/files/files/{f.pk}/thumb?size=s&v={f.version_no}" if f.blob and f.blob.preview == "yes" else "", "size": f.size}


def recent(user, n=24):
    """What this person opened last; when that is little, what changed last in their folders."""
    from apps.office.models import Form, Plan
    rows = list(Used.objects.filter(user=user).order_by("-at")[:n * 2])
    vis = access.visible_files(user).select_related("blob", "folder")
    files = {str(f.pk): f for f in vis.filter(pk__in=[r.ref for r in rows if r.kind == "file"])}
    plans = {str(p.pk): p for p in Plan.objects.filter(pk__in=[r.ref for r in rows if r.kind == "plan"], archived=False)}
    forms = {str(x.pk): x for x in Form.objects.filter(pk__in=[r.ref for r in rows if r.kind == "form"])}
    if plans:
        from apps.office.planner import plans_for
        mine = {str(p.pk) for p in plans_for(user)}
        plans = {k: p for k, p in plans.items() if k in mine}
    if forms:
        from apps.office.forms import forms_for
        mine = {str(x.pk) for x in forms_for(user)}
        forms = {k: x for k, x in forms.items() if k in mine}
    met = {}
    if any(r.kind == "meeting" for r in rows):
        from . import parts
        if parts.open_to("meetings", user):
            from apps.meetings import room
            met = {str(m.pk): m for m in room.mine(user).filter(pk__in=[r.ref for r in rows if r.kind == "meeting"])}
    out = []
    for r in rows:
        at = r.at.isoformat()
        if r.kind == "file" and r.ref in files:
            out.append(_file(files[r.ref], r.at))
        elif r.kind == "plan" and r.ref in plans:
            out.append({"type": "plan", "id": r.ref, "name": plans[r.ref].name, "icon": "planner", "url": f"/files/planner/{r.ref}/", "where": "Planner", "at": at, "thumb": ""})
        elif r.kind == "form" and r.ref in forms:
            out.append({"type": "form", "id": r.ref, "name": forms[r.ref].title, "icon": "forms", "url": f"/files/forms/{r.ref}/", "where": "Forms", "at": at, "thumb": ""})
        elif r.kind == "meeting" and r.ref in met:
            out.append({"type": "meeting", "id": r.ref, "name": met[r.ref].title, "icon": "meetings", "url": f"/files/meetings/{r.ref}/", "where": "Meeting Notes", "at": at, "thumb": ""})
    if len(out) < 8:
        have = {x["id"] for x in out}
        out += [{**_file(f), "changed": True} for f in vis.exclude(pk__in=[h for h in have]).order_by("-updated")[:12 - len(out)]]
    return out[:n]


# ------------------------------------------------------------------ what waits for this person
def waiting(user, open_apps):
    """[{icon, title, line, url, late}], the most urgent first. A part that fails is left out."""
    out, badge = [], {}

    def part(key, fn):
        if key in open_apps:
            try:
                fn()
            except Exception:                       # noqa: BLE001 — one room never takes the page away
                log.warning("waiting: %s", key, exc_info=True)

    def chat():
        from .services import chat as C
        if not access.can_chat(user):
            return
        p = C.peek(user)
        badge["chat"] = p["unread"]
        if p["unread"]:
            out.append({"icon": "chat", "title": f"{p['unread']} new message{'s' if p['unread'] != 1 else ''}", "line": f"{p['sender']}: {p['text']}"[:120] if p.get("text") else p.get("title", ""), "url": "/files/chat/", "rank": 1})

    def sign():
        from apps.easysign.service import for_me
        rows = list(for_me(user)[1][:20])
        badge["sign"] = len(rows)
        for s in rows[:4]:
            out.append({"icon": "sign", "title": s.envelope.title, "line": "Waits for your signature", "url": f"/files/sign/{s.envelope_id}/", "rank": 0})

    def flows():
        from apps.flows.views import my_steps
        rows = my_steps(user)
        badge["flows"] = len(rows)
        for s in rows[:4]:
            late = bool(s.get("late"))
            out.append({"icon": "flows", "title": s["row"]["title"], "line": f"{s.get('title') or 'Your step'} · {s['row']['who'] or s['row']['flow']}", "url": f"/files/flows/case/{s['row']['id']}/", "late": late, "rank": 0})

    def tasks():
        from apps.office.models import Task
        today = timezone.localdate()
        qs = Task.objects.filter(assignees=user, plan__archived=False, done_at=None, due__isnull=False, due__lte=today).select_related("plan").order_by("due")
        badge["planner"] = qs.count()
        for t in qs[:4]:
            late = t.due < today
            out.append({"icon": "planner", "title": t.title, "line": f"{t.plan.name} · {'since ' + format(t.due, '%d %b') if late else 'today'}", "url": f"/files/planner/{t.plan_id}/", "late": late, "rank": 0 if late else 2})
    def meetings():
        from datetime import timedelta

        from apps.meetings import room
        from apps.meetings.models import Person
        now = timezone.now()
        rows = list(room.mine(user).filter(state="live"))
        badge["meetings"] = len(rows)
        for m in rows[:2]:
            out.append({"icon": "meetings", "title": m.title, "line": "Going on now", "url": f"/files/meetings/{m.pk}/", "rank": 0})
        for m in room.mine(user).filter(state="plan", starts__gt=now - timedelta(minutes=30), starts__lt=now + timedelta(hours=18)).order_by("starts")[:3]:
            out.append({"icon": "meetings", "title": m.title, "line": format(timezone.localtime(m.starts), "%a %H:%M"), "url": f"/files/meetings/{m.pk}/", "rank": 1})
        for p in Person.objects.filter(user=user, confirmed=None, text_enc="", meeting__state="done", meeting__ended__gt=now - timedelta(days=14)).exclude(role="guest").exclude(meeting__owner=user).select_related("meeting").order_by("-meeting__ended")[:3]:
            out.append({"icon": "meetings", "title": p.meeting.title, "line": "Read the minutes and confirm them", "url": f"/files/meetings/{p.meeting_id}/", "rank": 2})
        today = timezone.localdate()
        for x in room.promised(user)[:20]:
            if x["due"] and x["due"] <= str(today) and not x["task"]:            # a task in Planner says it already
                out.append({"icon": "meetings", "title": x["text"][:120], "line": f"You promised it in {x['title']}"[:120], "url": f"/files/meetings/{x['m']}/", "late": x["due"] < str(today), "rank": 0})
    for k, f in (("sign", sign), ("flows", flows), ("planner", tasks), ("meetings", meetings), ("chat", chat)):
        part(k, f)
    out.sort(key=lambda x: (not x.get("late"), x["rank"]))
    return out[:9], badge


# ------------------------------------------------------------------ the pages
def _in(view):
    def go(request, *a, **kw):
        if not access.can_use(request.user):
            return render(request, "files/no_access.html", {"title": "Apps"}, status=403)
        return view(request, *a, **kw)
    return go


def data(user):
    apps = apps_for(user)
    todo, badge = waiting(user, {a["key"] for a in apps})
    for a in apps:
        a["n"] = badge.get(a["key"], 0)
    q = access.quota_bytes(user)
    from apps.core.models import ApplianceSettings
    return {"me": {"name": access.display_name(user), "user": user.get_username()}, "box": ApplianceSettings.get().business_name, "apps": apps, "recent": recent(user), "todo": todo,
            "space": {"used": access.used_bytes(user), "of": q or 0}}


@_in
def home(request):
    return render(request, "suite/home.html", {"title": "Apps", "boot": data(request.user)})


@_in
def data_view(request):
    r = JsonResponse(data(request.user))
    r["Cache-Control"] = "no-store"
    return r


@_in
def starred(request):
    qs = request.user.files_starred.filter(trashed_at=None, pk__in=access.visible_files(request.user, include_chat=True)).select_related("blob", "folder").order_by("name")
    return JsonResponse({"files": [_file(f) for f in qs[:48]]})


@_in
def shared(request):
    folders, files = access.shared_with(request.user)
    return JsonResponse({"files": [{"type": "folder", "id": str(d.pk), "name": d.name, "icon": "files", "url": f"/files/f/{d.pk}/", "where": access.display_name(d.owner) if d.owner_id else "", "at": d.updated.isoformat(), "thumb": ""} for d in folders[:24]]
                         + [_file(f) for f in files.select_related("blob", "folder").order_by("-updated")[:48]]})


@_in
def kind(request, app):
    if app not in {a["key"] for a in apps_for(request.user)}:
        raise Http404()
    from apps.office import templates_lib
    from apps.office.views import _starts
    k, name, word, rx = KINDS[app]
    qs = access.visible_files(request.user).filter(name__iregex=rx).select_related("blob", "folder").order_by("-updated")
    seen = dict(Used.objects.filter(user=request.user, kind="file").order_by("-at").values_list("ref", "at")[:KEEP])
    rows = [{**_file(f, seen.get(str(f.pk))), "native": media.ext_of(f.name).startswith("eh"), "ext": media.ext_of(f.name)} for f in qs[:300]]
    rows.sort(key=lambda r: r["at"], reverse=True)
    return render(request, "suite/kind.html", {"title": name, "app": app, "kind": k, "word": word, "templates": templates_lib.gallery()[k], "starts": _starts(request.user) if k in ("doc", "slides") else None, "boot": {"app": app, "kind": k, "files": rows}})


@_in
def view(request, fid):
    """One file, on a page of its own. An office file goes to its editor."""
    from apps.office import store
    try:
        f, _lv = store.get_file(request.user, fid)
    except (store.OfficeError, PermissionError):
        raise Http404() from None
    if store.editor_url(f):
        return redirect(store.editor_url(f))
    File.objects.filter(pk=f.pk).update(opened_at=timezone.now())
    return render(request, "suite/view.html", {"title": f.name, "f": f, "easy_open": request.GET.get("easy") == "1"})


# ------------------------------------------------------------------ without the box: what the desktop app keeps
@_in
def tree(request):
    """Every folder and file the app may keep on the computer: this person's own, and the team folders. A few bytes for each; the
    app compares it with what it has. Changes come back through the usual API (uploads, actions, the editors' save)."""
    from .models import Folder
    u = request.user
    roots = [(access.personal_root(u), "manage")] + [(t, access.folder_level(u, t)) for t in access.team_roots(u)]
    spaces, folders, files, level = [], [], [], {}
    for r, lv in roots:
        spaces.append({"id": str(r.pk), "name": r.name if r.space == "team" else "My files", "team": r.space == "team", "edit": access.can(lv, "edit")})
        level[r.pk] = lv
    ring = [r.pk for r, _lv in roots]
    while ring:
        kids = list(Folder.objects.filter(parent_id__in=ring, trashed_at=None).values_list("pk", "parent_id", "name"))
        folders += [[str(a), str(b), n] for a, b, n in kids]
        ring = [a for a, _b, _n in kids]
    ids = [r.pk for r, _lv in roots] + [f[0] for f in folders]
    for i in range(0, len(ids), 500):
        files += [[str(a), str(b), n, v, size, sha or "", at.isoformat()] for a, b, n, v, size, sha, at in
                  File.objects.filter(folder_id__in=ids[i:i + 500], trashed_at=None).values_list("pk", "folder_id", "name", "version_no", "size", "blob__sha256", "updated")]
    r = JsonResponse({"user": u.get_username(), "spaces": spaces, "folders": folders, "files": files})
    r["Cache-Control"] = "no-store"
    return r


@require_POST
@_in
def away(request):
    """The app asks at the box how it comes in from far away: the TapTap address and its own key. Only somebody who is signed in gets
    one, and only while an admin keeps the door open (System, Open from anywhere)."""
    from apps.core.desktop import away as ask
    return ask(request)


KEPT = ("css", "js", "suite", "office", "studio", "beside", "buddy", "knock", "img", "vendor/bootstrap", "vendor/bootstrap-icons", "vendor/pdfjs")


@_in
def kit(request):
    """What the app needs to open an office file while the box is away: the pages, their scripts, and what a new file starts with."""
    from apps.core.desktop import kept
    from apps.office import templates_lib
    from apps.office.design import blank
    static = kept("suite", KEPT)
    new = {k: {t["key"]: dict(zip(("content", "name"), templates_lib.make(k, t["key"], request.user), strict=True)) for t in v} for k, v in templates_lib.gallery().items()}
    new["design"] = {"blank": {"content": blank({}), "name": "Untitled design"}}
    return JsonResponse({"pages": ["/files/apps/"] + [f"/files/apps/{a}/" for a in KINDS] + [f"/files/apps/shell/{k}/" for k in ("doc", "sheet", "slides", "design")], "static": static, "new": new})


@_in
def shell(request, kind):
    """An editor without a file in it. The app puts the file from the computer into it (oxBoot)."""
    import shutil

    from apps.office import store
    from apps.office.views import _brand, _me
    if kind not in store.KINDS:
        raise Http404()
    root = access.personal_root(request.user)
    f = File(folder=root, name="Untitled" + store.KINDS[kind], owner=request.user)
    boot = {"file": {"id": str(f.pk), "name": f.name, "rev": 1, "folder": str(root.pk), "can_edit": True}, "content": {}, "me": _me(request.user), "can_edit": True, "knock": None}
    if kind in ("doc", "slides"):
        from apps.office.views import _helpers
        boot.update(_helpers(request.user, kind), pen={"on": False, "away": True, "why": "The AI team lives in the box, and the box is away. Looks, pieces and ideas for slides work without it."})
    if kind == "design":
        boot.update(brand=_brand(request.user), portal="", film=bool(shutil.which("ffmpeg")), ai=False)
    return render(request, f"office/{kind}.html", {"title": "Untitled", "f": f, "crumbs": [], "kind": kind, "ai_on": False, "boot": boot})


urlpatterns = [path("tree/", tree), path("kit/", kit), path("away/", away), path("shell/<str:kind>/", shell), path("", home), path("data/", data_view), path("starred/", starred), path("shared/", shared), path("view/<str:fid>/", view)] + [path(f"{a}/", kind, {"app": a}) for a in KINDS]
