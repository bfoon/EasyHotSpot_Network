"""The rooms of the file server: what an administrator can switch on, off, or open to administrators only.

Files, drives and people always stay. A room that is off keeps all its data; its pages, its public addresses and its links
are gone until it is on again. The state is on FilesSettings.parts; a room that is not in there is on."""
from django.core.cache import cache

STATES = {"on": "On", "admins": "Admins only", "off": "Off"}
KEY = "files:parts"
# key, label, icon, colour, what it is, addresses (the longest that fits wins), what stops for other people when it is off, needs
PARTS = [
    {"key": "chat", "label": "Chat", "icon": "bi-chat-dots", "color": "#2f80ed", "desc": "Messages, groups and files between people",
     "urls": ("/files/chat/", "/api/v1/files/chats", "/api/v1/pocket/chat/", "/pocket/chat/"), "stops": "The chat in the phone app stops too."},
    {"key": "flows", "label": "Workflows", "icon": "bi-signpost-split", "color": "#0d9488", "desc": "Requests that travel by themselves: rules, approvals and signatures", "needs": "forms",
     "urls": ("/files/flows/", "/f/flow/"), "stops": "New requests are not taken, and those on their way wait."},
    {"key": "sign", "label": "EasySign", "icon": "bi-pen", "color": "#b7472a", "desc": "Send documents to sign, with a sealed ledger",
     "urls": ("/files/sign/", "/f/sign/"), "stops": "Links to sign wait. Signed documents can still be checked."},
    {"key": "office", "label": "Office", "icon": "bi-file-earmark-richtext", "color": "#1d6fd8", "desc": "Documents, spreadsheets and presentations in the browser",
     "urls": ("/files/office/", "/f/live/"), "stops": "Documents stay in Files and can be downloaded."},
    {"key": "studio", "label": "Studio", "icon": "bi-palette2", "color": "#c026d3", "desc": "Designs, posters and films", "needs": "office",
     "urls": ("/files/office/studio/", "/files/office/design/"), "stops": ""},
    {"key": "shop", "label": "Shop: till and stock", "icon": "bi-shop", "color": "#e8590c", "desc": "Sell at the till, know what is on the shelf, order in time",
     "urls": ("/files/shop/", "/f/shop/"), "stops": "Nobody can sell at the till. Links to receipts stop."},
    {"key": "business", "label": "Business", "icon": "bi-briefcase", "color": "#0f766e", "desc": "Payroll, invoices, quotes and expenses",
     "urls": ("/files/business/",), "stops": "Staff cannot open their payslips. Papers already given out can still be checked."},
    {"key": "planner", "label": "Planner", "icon": "bi-kanban", "color": "#7c3aed", "desc": "Tasks on boards, for a team", "urls": ("/files/planner/",), "stops": ""},
    {"key": "meetings", "label": "Meeting Notes", "icon": "bi-journal-text", "color": "#5f7d0c", "desc": "Meetings that write their own minutes while people talk",
     "urls": ("/files/meetings/", "/api/v1/pocket/meet/", "/pocket/meet/"), "stops": "Meetings going on now stop writing. The app on the phones stops too."},
    {"key": "forms", "label": "Forms", "icon": "bi-ui-checks", "color": "#0891b2", "desc": "Surveys, sign-ups, quizzes and orders",
     "urls": ("/files/forms/", "/f/form/"), "stops": "Nobody can answer a form you shared."},
    {"key": "vouchers", "label": "File vouchers", "icon": "bi-ticket-detailed", "color": "#ca8a04", "desc": "Vouchers for fuel, meals and discounts, with partners",
     "urls": ("/files/vouchers/", "/fv/"), "stops": "Partners cannot scan vouchers."},
    {"key": "qr", "label": "QR codes", "icon": "bi-qr-code", "color": "#334155", "desc": "One code, or a whole Excel list", "urls": ("/files/qr/",), "stops": ""},
    {"key": "tools", "label": "File tools", "icon": "bi-tools", "color": "#64748b", "desc": "Zip, convert and lock files", "urls": ("/files/tools/",), "stops": ""},
    {"key": "pdf", "label": "PDF tools", "icon": "bi-file-earmark-pdf", "color": "#dc2626", "desc": "Join, split, turn and compress PDFs", "urls": ("/files/pdf/",), "stops": ""},
    {"key": "knock", "label": "Kura and Hanns", "icon": "bi-broadcast-pin", "color": "#059669", "desc": "Excel and PowerPoint linked with your phones and screens",
     "urls": ("/files/knock/",), "stops": "Live links to phones and screens stop."},
    {"key": "insights", "label": "Storage insights", "icon": "bi-pie-chart", "color": "#4f46e5", "desc": "What takes the space", "urls": ("/files/insights/",), "stops": ""},
]
BY_KEY = {p["key"]: p for p in PARTS}


def states():
    """{key: on | admins | off}. A room is never more open than the one it needs."""
    out = cache.get(KEY)
    if out is None:
        from .models import FilesSettings
        s = FilesSettings.get()
        out = {p["key"]: s.parts.get(p["key"], "on") if s.parts.get(p["key"], "on") in STATES else "on" for p in PARTS}
        if not s.chat_enabled:
            out["chat"] = "off"
        cache.set(KEY, out, 20)
    rank = list(STATES)
    return {k: max(v, out[BY_KEY[k]["needs"]], key=rank.index) if BY_KEY[k].get("needs") else v for k, v in out.items()}


def forget():
    cache.delete(KEY)


def switch(key, state):
    from django.db import transaction

    from .models import FilesSettings
    if key not in BY_KEY or state not in STATES:
        raise ValueError("What?")
    with transaction.atomic():
        s = FilesSettings.objects.select_for_update().get(pk=FilesSettings.get().pk)
        s.parts = {**s.parts, key: state}
        if key == "chat":
            s.chat_enabled = state != "off"
        s.save(update_fields=["parts", "chat_enabled", "updated"])
    forget()


def open_to(key, user):
    from .access import is_admin
    st = states().get(key, "on")
    return st == "on" or (st == "admins" and is_admin(user))


def on(key):
    """For work without a person: a room that is not off."""
    return states().get(key, "on") != "off"


def part_for(path):
    best, n = None, 0
    for p in PARTS:
        for u in p["urls"]:
            if path.startswith(u) and len(u) > n:
                best, n = p["key"], len(u)
    return best


def closed(user):
    """The keys of the rooms this person cannot enter."""
    return [p["key"] for p in PARTS if not open_to(p["key"], user)]


def closed_urls(user):
    return tuple(u for k in closed(user) for u in BY_KEY[k]["urls"])


def gate(request):
    """None, or the answer for a room that is closed."""
    key = part_for(request.path)
    user = getattr(request, "user", None)
    if key is None or open_to(key, user):
        return None
    from django.http import JsonResponse
    from django.shortcuts import render

    from .access import is_admin
    p, known = BY_KEY[key], bool(user and user.is_authenticated)
    if request.path.startswith("/api/") or "/api/" in request.path or "application/json" in request.headers.get("accept", "") or request.path.startswith("/fv/_"):
        return JsonResponse({"error": f"{p['label']} is switched off on this box.", "part": key}, status=404)
    if not known:
        return render(request, "core/module_off_public.html", {"m": p}, status=404)
    can = is_admin(user)
    return render(request, "files/part_off.html", {"p": p, "can": can, "needs": BY_KEY.get(p.get("needs") or "")
                                                   if p.get("needs") and states()[p["needs"]] == "off" else None}, status=404)
