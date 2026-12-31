"""Forms: surveys, registrations, orders, fault reports and quizzes — built here, answered by anyone with the link or the QR.

A form is a list of questions (22 kinds: text, choices, stars, scales, a grid, ranking, files, a signature, the place
where you stand…), pages, and "show this only when…" rules. Answers are checked again here, files go into the file
server, a quiz is marked at once, and the answers can flow live into a spreadsheet in Files.
"""
import csv
import datetime
import hashlib
import io
import json
import re

from django.contrib.auth.views import redirect_to_login
from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import ensure_csrf_cookie

from apps.files import access

from .models import Form, FormResponse

TYPES = {
    "short": "Short answer", "long": "Paragraph", "email": "Email", "phone": "Phone number", "number": "Number",
    "date": "Date", "time": "Time", "choice": "One choice", "checks": "Several choices", "dropdown": "Drop-down",
    "yesno": "Yes or no", "rating": "Stars", "scale": "Scale", "nps": "Would you recommend (0–10)", "slider": "Slider",
    "ranking": "Put in order", "matrix": "Grid", "file": "File upload", "signature": "Signature", "location": "Location",
    "consent": "Agreement", "section": "New page", "text": "Text or picture",
}
NO_ANSWER = ("section", "text")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
PHONE = re.compile(r"^\+?[\d\s\-().]{6,20}$")
MAX_FILE = 25 * 1024 * 1024


def _q(id_, type_, title, **kw):
    return {"id": id_, "type": type_, "title": title, "help": kw.pop("help", ""), "required": kw.pop("required", False), **kw}


TEMPLATES = {
    "blank": {"title": "Untitled form", "description": "", "questions": [_q("q1", "short", "Your name")], "settings": {}},
    "feedback": {"title": "How was your visit?", "icon": "bi-emoji-smile",
                 "description": "Two minutes of your time help us serve you better.",
                 "questions": [_q("q1", "rating", "How happy are you with our service?", required=True, max=5),
                               _q("q2", "choice", "What did you come for?", options=["Wi-Fi", "Food and drinks", "Printing", "Other"],
                                  other=True),
                               _q("q3", "nps", "How likely are you to recommend us to a friend?"),
                               _q("q4", "long", "What should we do better?", logic={"q": "q1", "op": "lt", "v": 4}),
                               _q("q5", "email", "Your email, if you want an answer")],
                 "settings": {"color": "#0b7a4b"}},
    "event": {"title": "Event registration", "icon": "bi-calendar-check",
              "description": "Register for the event. You will get a confirmation on the screen.",
              "questions": [_q("q1", "short", "Full name", required=True), _q("q2", "phone", "Phone number", required=True),
                            _q("q3", "email", "Email"),
                            _q("q4", "choice", "Which day will you come?", options=["Saturday", "Sunday", "Both days"], required=True),
                            _q("q5", "number", "How many people with you?", min=0, max=10),
                            _q("q6", "checks", "Meals", options=["Breakfast", "Lunch", "Dinner"]),
                            _q("q7", "consent", "I agree that my details are kept for this event.", required=True)],
              "settings": {"color": "#db2777", "limit": 200}},
    "survey": {"title": "Wi-Fi survey", "icon": "bi-wifi",
               "description": "Tell us how the internet works for you.",
               "questions": [_q("q1", "scale", "How fast is the Wi-Fi?", min=1, max=5, low="Very slow", high="Very fast"),
                             _q("q2", "matrix", "How is the Wi-Fi at these times?", rows=["Morning", "Afternoon", "Evening"],
                                cols=["Bad", "OK", "Good"]),
                             _q("q3", "ranking", "What matters most to you?", options=["Price", "Speed", "Coverage", "Support"]),
                             _q("q4", "dropdown", "Where do you live?", options=["Banjul", "Serrekunda", "Brikama", "Bakau", "Other"]),
                             _q("q5", "slider", "How much would you pay for a day (GMD)?", min=0, max=100, step=5)],
               "settings": {"color": "#2563eb"}},
    "fault": {"title": "Report a problem", "icon": "bi-exclamation-triangle",
              "description": "Something does not work? Tell us where and send a photo.",
              "questions": [_q("q1", "dropdown", "What is the problem?", options=["No internet", "Slow", "Voucher not working",
                                                                                 "Power", "Other"], required=True),
                            _q("q2", "long", "Tell us more"), _q("q3", "location", "Where are you?"),
                            _q("q4", "file", "A photo or a screenshot", accept="image/*", max=3),
                            _q("q5", "phone", "Phone number to call you back", required=True)],
              "settings": {"color": "#d97706"}},
    "order": {"title": "Order form", "icon": "bi-cart",
              "description": "Order vouchers or equipment. We call you to confirm.",
              "questions": [_q("q1", "short", "Name or shop", required=True), _q("q2", "phone", "Phone", required=True),
                            _q("q3", "checks", "What do you need?", options=["Voucher cards", "Router", "Cable", "Installation"]),
                            _q("q4", "number", "How many voucher cards?", min=0, logic={"q": "q3", "op": "has", "v": "Voucher cards"}),
                            _q("q5", "date", "When do you need it?"), _q("q6", "signature", "Sign here to confirm")],
              "settings": {"color": "#7c3aed"}},
    "job": {"title": "Job application", "icon": "bi-person-badge",
            "description": "Apply to join our team.",
            "questions": [_q("q1", "short", "Full name", required=True), _q("q2", "email", "Email", required=True),
                          _q("q3", "phone", "Phone"), _q("s1", "section", "Your experience"),
                          _q("q4", "choice", "Have you worked with networks before?", options=["Yes", "No"], required=True),
                          _q("q5", "long", "Tell us about it", logic={"q": "q4", "op": "eq", "v": "Yes"}),
                          _q("q6", "file", "Your CV (PDF)", accept=".pdf", max=1, required=True)],
            "settings": {"color": "#0891b2"}},
    "quiz": {"title": "Quick quiz", "icon": "bi-mortarboard",
             "description": "Five questions. Your score shows at the end.",
             "questions": [_q("q1", "choice", "What does Wi-Fi need to reach the internet?", options=["A router", "A printer", "A speaker"],
                              answer="A router", points=1, required=True),
                           _q("q2", "checks", "Which are web browsers?", options=["Chrome", "Firefox", "Excel", "Safari"],
                              answer=["Chrome", "Firefox", "Safari"], points=2),
                           _q("q3", "yesno", "Should you share your password?", answer="No", points=1),
                           _q("q4", "number", "How many bits are in a byte?", answer=8, points=1),
                           _q("q5", "short", "What is the capital of The Gambia?", answer=["Banjul"], points=1)],
             "settings": {"color": "#16a34a", "quiz": True, "show_score": True, "show_answers": True}},
    "checkin": {"title": "Staff check-in", "icon": "bi-geo-alt",
                "description": "Check in when you arrive at work.",
                "questions": [_q("q1", "dropdown", "Your name", options=["Awa", "Lamin", "Fatou", "Musa"], required=True),
                              _q("q2", "location", "Where are you?", required=True), _q("q3", "time", "Time you arrived")],
                "settings": {"color": "#64748b", "login": False}},
}


def _who(view):
    def wrapped(request, *a, **kw):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not access.can_use(request.user):
            return render(request, "files/no_access.html", {"title": "Forms"}, status=403)
        try:
            return view(request, *a, **kw)
        except PermissionError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=403)
        except ValueError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)
    wrapped.__name__ = view.__name__
    return wrapped


def _body(request):
    try:
        d = json.loads(request.body or b"{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def forms_for(user):
    qs = Form.objects.all()
    if not access.is_admin(user):
        qs = qs.filter(Q(owner=user) | Q(editors=user)).distinct()
    return list(qs)


def _form(user, fid):
    import uuid
    try:
        uuid.UUID(str(fid))
    except ValueError:
        raise Http404
    f = Form.objects.filter(pk=fid).first()
    if f is None or not (f.owner_id == user.pk or access.is_admin(user) or f.editors.filter(pk=user.pk).exists()):
        raise Http404
    return f


def form_json(f, request=None):
    out = {"id": str(f.pk), "title": f.title, "description": f.description, "questions": f.questions or [],
           "settings": f.settings or {}, "token": f.token, "accepting": f.accepting, "responses": f.responses_count,
           "link": f"/f/form/{f.token}/", "updated": f.updated.isoformat(),
           "owner": access.display_name(f.owner) if f.owner_id else "",
           "editors": [{"id": u.pk, "name": access.display_name(u)} for u in f.editors.all()]}
    if request is not None:
        from apps.files.api import _public_base
        out["url"] = _public_base(request) + out["link"]
    return out


# ─────────────────────────── cleaning what the builder sends ───────────────────────────
def _s(v, n=300):
    return str(v if v is not None else "")[:n]


def clean_questions(qs):
    out, seen = [], set()
    for q in (qs or [])[:200]:
        if not isinstance(q, dict) or q.get("type") not in TYPES:
            continue
        qid = re.sub(r"[^a-zA-Z0-9_]", "", _s(q.get("id"), 20)) or f"q{len(out) + 1}"
        while qid in seen:
            qid += "x"
        seen.add(qid)
        c = {"id": qid, "type": q["type"], "title": _s(q.get("title"), 500), "help": _s(q.get("help"), 1500),
             "required": bool(q.get("required"))}
        for k in ("options", "rows", "cols"):
            if isinstance(q.get(k), list):
                c[k] = [_s(o, 200) for o in q[k][:60] if _s(o, 200).strip()]
        for k in ("other", "shuffle", "multi_line"):
            if q.get(k):
                c[k] = True
        for k in ("min", "max", "step", "points"):
            if isinstance(q.get(k), (int, float)) and not isinstance(q.get(k), bool):
                c[k] = q[k]
        for k, n in (("low", 60), ("high", 60), ("placeholder", 120), ("accept", 120), ("image", 400), ("pattern", 200),
                     ("pattern_msg", 200), ("feedback", 500)):
            if q.get(k):
                c[k] = _s(q[k], n)
        if "answer" in q and q["answer"] not in (None, "", []):
            a = q["answer"]
            c["answer"] = [_s(x, 200) for x in a[:60]] if isinstance(a, list) else (a if isinstance(a, (int, float)) else _s(a, 200))
        lg = q.get("logic")
        if isinstance(lg, dict) and lg.get("q") and lg.get("op") in ("eq", "neq", "has", "gt", "lt", "answered", "empty"):
            c["logic"] = {"q": _s(lg["q"], 20), "op": lg["op"], "v": lg.get("v") if isinstance(lg.get("v"), (int, float)) else _s(lg.get("v"), 200)}
        if c.get("image"):
            if not re.match(r"^(/api/v1/files/files/[0-9a-f-]{36}/content\?inline=1|data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+)$", c["image"]):
                c.pop("image")
        out.append(c)
    return out


SETTINGS = {"color": str, "bg": str, "cover": str, "thanks": str, "redirect": str, "close_at": str, "font": str,
            "quiz": bool, "show_score": bool, "show_answers": bool, "once": bool, "login": bool, "progress": bool,
            "shuffle": bool, "notify": bool, "live_sheet": bool, "limit": int, "timer": int, "button": str}


def clean_settings(s):
    out = {}
    for k, typ in SETTINGS.items():
        if k not in (s or {}):
            continue
        v = s[k]
        if typ is bool:
            out[k] = bool(v)
        elif typ is int:
            try:
                out[k] = max(0, int(v or 0))
            except (TypeError, ValueError):
                pass
        else:
            out[k] = _s(v, 1500)
    if out.get("color") and not re.fullmatch(r"#[0-9a-fA-F]{6}", out["color"]):
        out.pop("color")
    if out.get("redirect") and not re.match(r"^https?://", out["redirect"]):
        out.pop("redirect")
    if out.get("cover") and not re.match(r"^/api/v1/files/files/[0-9a-f-]{36}/content\?inline=1$", out["cover"]):
        out.pop("cover")
    for k in ("sheet",):
        if (s or {}).get(k):
            out[k] = _s(s[k], 40)
    return out


# ─────────────────────────── staff pages ───────────────────────────
@_who
def index(request):
    forms = forms_for(request.user)
    return render(request, "office/forms_index.html", {
        "title": "Forms", "forms": forms, "templates": [(k, v["title"], v.get("icon", "bi-ui-checks")) for k, v in TEMPLATES.items()
                                                        if k != "blank"],
        "total": sum(f.responses_count for f in forms)})


@_who
def builder(request, fid):
    f = _form(request.user, fid)
    return render(request, "office/form_builder.html", {
        "title": f.title, "form": f, "boot": {"form": form_json(f, request), "types": TYPES, "tab": request.GET.get("tab", "build")}})


# ─────────────────────────── staff API ───────────────────────────
@_who
def api_new(request):
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    d = _body(request) if request.content_type == "application/json" else request.POST
    t = TEMPLATES.get(d.get("template") or "blank", TEMPLATES["blank"])
    f = Form.objects.create(title=_s(d.get("title") or t["title"], 200), description=t["description"], owner=request.user,
                            questions=clean_questions(json.loads(json.dumps(t["questions"]))),
                            settings={"progress": True, **clean_settings(t["settings"])})
    if request.content_type != "application/json":
        return redirect(f"/files/forms/{f.pk}/")
    return JsonResponse({"ok": True, "id": str(f.pk), "url": f"/files/forms/{f.pk}/"})


@_who
def api_form(request, fid):
    f = _form(request.user, fid)
    if request.method == "GET":
        return JsonResponse({"ok": True, "form": form_json(f, request)})
    d = _body(request)
    fields = []
    if "title" in d:
        f.title = _s(d["title"], 200).strip() or "Untitled form"
        fields.append("title")
    if "description" in d:
        f.description = _s(d["description"], 5000)
        fields.append("description")
    if "questions" in d:
        f.questions = clean_questions(d["questions"])
        fields.append("questions")
    if "settings" in d and isinstance(d["settings"], dict):
        keep = {k: v for k, v in (f.settings or {}).items() if k in ("sheet", "sheet_cols")}
        f.settings = {**clean_settings(d["settings"]), **keep}
        fields.append("settings")
    if "accepting" in d:
        f.accepting = bool(d["accepting"])
        fields.append("accepting")
    if "editors" in d and isinstance(d["editors"], list):
        if not (f.owner_id == request.user.pk or access.is_admin(request.user)):
            raise PermissionError("Only the owner chooses who else may edit.")
        allowed = {u.pk: u for u in access.people(request.user)}
        f.editors.set([allowed[int(i)] for i in d["editors"] if str(i).isdigit() and int(i) in allowed])
    if d.get("new_link"):
        from .models import new_token
        f.token = new_token()
        fields.append("token")
    if fields:
        f.save(update_fields=fields + ["updated"])
    return JsonResponse({"ok": True, "form": form_json(f, request)})


@_who
def api_copy(request, fid):
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    f = _form(request.user, fid)
    s = {k: v for k, v in (f.settings or {}).items() if k not in ("sheet", "sheet_cols")}
    n = Form.objects.create(title=f"{f.title} (copy)"[:200], description=f.description, owner=request.user,
                            questions=f.questions, settings=s)
    return JsonResponse({"ok": True, "id": str(n.pk), "url": f"/files/forms/{n.pk}/"})


@_who
def api_delete(request, fid):
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    f = _form(request.user, fid)
    if not (f.owner_id == request.user.pk or access.is_admin(request.user)):
        raise PermissionError("Only the owner can delete the form.")
    f.delete()
    return JsonResponse({"ok": True})


def response_json(r):
    return {"id": str(r.pk), "n": r.number, "at": r.created.isoformat(), "answers": r.answers, "score": r.score,
            "max": r.max_score, "seconds": r.seconds, "user": access.display_name(r.user) if r.user_id else ""}


@_who
def api_responses(request, fid):
    f = _form(request.user, fid)
    if request.method == "POST":
        d = _body(request)
        qs = f.responses.all() if d.get("all") else f.responses.filter(pk__in=[i for i in d.get("ids") or [] if _is_uuid(i)])
        n = qs.count()
        qs.delete()
        Form.objects.filter(pk=f.pk).update(responses_count=f.responses.count())
        return JsonResponse({"ok": True, "deleted": n})
    rs = f.responses.select_related("user")[:5000]
    return JsonResponse({"ok": True, "responses": [response_json(r) for r in rs], "form": form_json(f, request)})


def _is_uuid(v):
    import uuid
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


def answer_text(q, a):
    """One answer as plain text (CSV, Excel, the spreadsheet)."""
    if a is None or a == "" or a == []:
        return ""
    t = q.get("type")
    if t in ("checks", "ranking"):
        return ", ".join(str(x) for x in a) if isinstance(a, list) else str(a)
    if t == "matrix" and isinstance(a, dict):
        return "; ".join(f"{k}: {v}" for k, v in a.items())
    if t == "file" and isinstance(a, list):
        return ", ".join(str(x.get("name", "")) for x in a if isinstance(x, dict))
    if t == "signature":
        return "signed" if a else ""
    if t == "location" and isinstance(a, dict):
        return f"{a.get('lat')},{a.get('lng')}"
    if t == "consent":
        return "yes" if a else ""
    return str(a)


def table(f, responses):
    qs = [q for q in f.questions or [] if q.get("type") not in NO_ANSWER]
    quiz = (f.settings or {}).get("quiz")
    head = ["No.", "Sent"] + (["Score"] if quiz else []) + [q.get("title") or q["id"] for q in qs]
    rows = []
    for r in responses:
        row = [r.number, timezone.localtime(r.created).strftime("%Y-%m-%d %H:%M")]
        if quiz:
            row.append(f"{r.score:g}/{r.max_score:g}" if r.max_score else "")
        row += [answer_text(q, (r.answers or {}).get(q["id"])) for q in qs]
        rows.append(row)
    return head, rows


@_who
def api_export(request, fid, fmt):
    f = _form(request.user, fid)
    head, rows = table(f, f.responses.order_by("number"))
    name = "".join(ch for ch in f.title if ch.isalnum() or ch in " -_")[:60].strip() or "answers"
    if fmt == "csv":
        b = io.StringIO()
        w = csv.writer(b)
        w.writerow(head)
        w.writerows(rows)
        r = HttpResponse("﻿" + b.getvalue(), content_type="text/csv; charset=utf-8")
        r["Content-Disposition"] = f'attachment; filename="{name}.csv"'
        return r
    if fmt == "xlsx":
        from .xl import to_xlsx
        data = to_xlsx(_book(f, head, rows), name)
        r = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
        return r
    if fmt == "sheet":                                    # open the answers in Sheets (a copy, or the live one)
        from . import store
        f2 = _live_sheet(f, request.user, head, rows)
        return JsonResponse({"ok": True, "url": store.editor_url(f2)})
    raise Http404


def _book(f, head, rows):
    from .xl import blank_book, col_name
    book = blank_book()
    sh = book["sheets"][0]
    sh["name"] = "Answers"
    color = (f.settings or {}).get("color") or "#0b7a4b"
    for c, h in enumerate(head):
        sh["cells"][f"{col_name(c)}1"] = {"v": h, "s": {"b": 1, "bg": color, "c": "#ffffff", "wrap": 1}}
    for r, row in enumerate(rows, start=2):
        for c, v in enumerate(row):
            if v != "":
                sh["cells"][f"{col_name(c)}{r}"] = {"v": v}
    sh["colw"] = {"B": 130, **{col_name(c): 180 for c in range(2, len(head))}}
    sh["freeze"] = {"r": 1, "c": 1}
    return book


def _own_columns(old, new, head, was):
    """What people added beside the answers stays when a new answer comes: their columns, notes and totals move with the answer
    they stand beside, and a column of formulas grows with the new rows. ``was``: how many columns the answers had."""
    from apps.beside.hands.formula import col_index, moved
    from .xl import col_name
    cells, put = old.get("cells") or {}, new["cells"]
    spot = {}
    for k in cells:
        m = re.fullmatch(r"([A-Z]{1,3})(\d+)", k)
        if m:
            spot[(col_index(m.group(1)), int(m.group(2)))] = cells[k]
    top = [str((spot.get((c, 1)) or {}).get("v", "")) for c in range(len(head) + 1)]
    if was is None:                                                # a sheet from before this was written down
        same = next((i for i, h in enumerate(head) if top[i] != h), len(head))
        was = same if same and all(top[i] not in head for i in range(same, len(head) + 1) if top[i]) else len(head)
    number = lambda sheet, r: str((sheet.get(f"A{r}") or {}).get("v", ""))  # noqa: E731
    now = {number(put, r): r for r in range(2, len(put) + 2) if number(put, r)}
    end, end_new = max((r for (c, r) in spot if c == 0 and number(cells, r)), default=1), max(now.values(), default=1)
    wide = len(head) - was

    def ofrow(x, r):
        """A formula about its own row, such as =E3-D3 in row 3?"""
        return bool(x.get("f")) and bool(re.search(r"(?<![\w$!:])\$?[A-Z]{1,3}%d(?![\w(:])" % r, x["f"]))

    def place(c, r):
        """The row it stands in now; None: its answer is gone."""
        return r if r == 1 or r > end and ofrow(spot[(c, r)], r) else now.get(number(cells, r)) if 1 < r <= end else r + end_new - end

    def widen(f):
        if wide:                                                   # a new question pushed their columns to the right
            f = re.sub(r"(\"[^\"]*\")|(?<![\w.$!])(\$?)([A-Z]{1,3})(\$?\d+)(?![\w(])", lambda m: m.group(0) if m.group(1) or col_index(m.group(3)) < was else f"{m.group(2)}{col_name(col_index(m.group(3)) + wide)}{m.group(4)}", f)
        return f

    def follow(f, r, to):
        f = widen(f)
        if r <= end or to != r + end_new - end:
            return moved(f, 0, to - r)
        return re.sub(r"(:\$?[A-Z]{1,3}\$?)%d(?!\d)" % end, lambda m: f"{m.group(1)}{end_new}", f) if end_new != end else f      # a total under the answers counts the new ones too
    for (c, r), x in spot.items():
        if c < was and r <= end:
            k = place(c, r)                                           # an answer: only its look is theirs
            y = put.get(f"{col_name(c)}{k}") if k else None
            if y is not None and x.get("s") and r > 1:
                y["s"] = x["s"]
            continue
        to = place(c, r)
        if to:
            n = {k: v for k, v in x.items() if k != "r"}
            if n.get("f"):
                n["f"] = follow(n["f"], r, to)
            put[f"{col_name(c + wide if c >= was else c)}{to}"] = n
    lowest = {}
    for (c, r), x in spot.items():
        if c >= was and r > 1 and ofrow(x, r) and r > lowest.get(c, (0,))[0]:
            lowest[c] = (r, x)
    old_no = {number(cells, r) for r in range(2, end + 1)}
    for no, to in now.items():                                     # a column of formulas goes on beside the new answers
        for c, (r, x) in lowest.items() if no not in old_no else ():
            put.setdefault(f"{col_name(c + wide)}{to}", {**{k: v for k, v in x.items() if k != "r"}, "f": moved(widen(x["f"]), 0, to - r)})


def _live_sheet(f, user, head=None, rows=None):
    """The form's answers spreadsheet in Files: made once, then kept up to date with every answer."""
    from apps.files.models import File
    from . import store
    if head is None:
        head, rows = table(f, f.responses.order_by("number"))
    sid = (f.settings or {}).get("sheet")
    sf = File.objects.filter(pk=sid, trashed_at=None).first() if sid and _is_uuid(sid) else None
    owner = f.owner or user
    if sf is None:
        sf = store.new_office(owner, store.folder_for(owner), "sheet", f"{f.title} (answers)", _book(f, head, rows))
        Form.objects.filter(pk=f.pk).update(settings={**(f.settings or {}), "sheet": str(sf.pk)})
        f.settings = {**(f.settings or {}), "sheet": str(sf.pk)}
    else:
        content = store.load(sf)
        new = _book(f, head, rows)
        sheets = content.get("sheets") or []
        if sheets:
            keep = {k: v for k, v in sheets[0].items() if k in ("charts", "colw", "cf", "pivots", "name")}
            _own_columns(sheets[0], new["sheets"][0], head, (f.settings or {}).get("sheet_cols"))
            sheets[0] = {**new["sheets"][0], **keep}
            content["sheets"] = sheets
        else:
            content = new
        store.save(sf, owner, content)
    if (f.settings or {}).get("sheet_cols") != len(head):
        f.settings = {**(f.settings or {}), "sheet_cols": len(head)}
        Form.objects.filter(pk=f.pk).update(settings=f.settings)
    return sf


@_who
def api_qr(request, fid):
    f = _form(request.user, fid)
    import qrcode
    from apps.files.api import _public_base
    b = io.BytesIO()
    qrcode.make(_public_base(request) + f"/f/form/{f.token}/", border=2, box_size=12).save(b, "PNG")
    r = HttpResponse(b.getvalue(), content_type="image/png")
    r["Content-Disposition"] = 'inline; filename="form-qr.png"'
    return r


@_who
def api_poster(request, fid):
    """A poster to print and stick on the wall: title, a big QR code, the address."""
    f = _form(request.user, fid)
    import qrcode
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from apps.files.api import _public_base
    from .html import _fonts
    url = _public_base(request) + f"/f/form/{f.token}/"
    F = _fonts(bool(re.search(r"[^\x00-\xff]", f.title + f.description)))
    color = colors.HexColor((f.settings or {}).get("color") or "#0b7a4b")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    c.setTitle(f.title)
    c.setFillColor(color)
    c.rect(0, H - 150, W, 150, stroke=0, fill=1)
    c.setFillColor(colors.white)
    size = 34 if len(f.title) < 28 else 24
    c.setFont(F["b"], size)
    words, lines, cur = f.title.split(), [], ""
    for w in words:
        if c.stringWidth(f"{cur} {w}".strip(), F["b"], size) > W - 80:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    for i, ln in enumerate(lines[:2]):
        c.drawCentredString(W / 2, H - 70 - i * (size + 6), ln)
    c.setFillColor(colors.HexColor("#334155"))
    c.setFont(F["n"], 14)
    desc = (f.description or "").split("\n")[0][:110]
    c.drawCentredString(W / 2, H - 185, desc)
    qb = io.BytesIO()
    qrcode.make(url, border=1, box_size=14).save(qb, "PNG")
    q = 330
    c.drawImage(ImageReader(io.BytesIO(qb.getvalue())), (W - q) / 2, H - 230 - q, q, q)
    c.setFillColor(colors.HexColor("#0f172a"))
    c.setFont(F["b"], 20)
    c.drawCentredString(W / 2, H - 270 - q, "Scan with your phone camera")
    c.setFont(F["n"], 12)
    c.setFillColor(colors.HexColor("#475569"))
    c.drawCentredString(W / 2, H - 292 - q, url)
    c.setFont(F["n"], 9)
    c.drawCentredString(W / 2, 30, "Made with EasyOffice Forms")
    c.showPage()
    c.save()
    r = HttpResponse(buf.getvalue(), content_type="application/pdf")
    r["Content-Disposition"] = 'inline; filename="form-poster.pdf"'
    return r


# ─────────────────────────── answering (public) ───────────────────────────
def _closed(f):
    s = f.settings or {}
    if not f.accepting:
        return "This form is not taking answers any more."
    if s.get("close_at"):
        try:
            if timezone.localdate() > datetime.date.fromisoformat(s["close_at"][:10]):
                return "This form closed on " + s["close_at"][:10] + "."
        except ValueError:
            pass
    if s.get("limit") and f.responses_count >= s["limit"]:
        return "This form has all the answers it needs. Thank you!"
    return ""


def _device(request):
    ip = request.META.get("REMOTE_ADDR", "")
    return hashlib.sha256(f"{ip}|{request.META.get('HTTP_USER_AGENT', '')}".encode()).hexdigest()[:40]


@xframe_options_sameorigin                                # the builder shows it in a phone frame
@ensure_csrf_cookie
def public(request, token):
    f = Form.objects.filter(token=token).first()
    if f is None:
        return render(request, "office/form_public.html", {"gone": True, "title": "Form"}, status=404)
    s = f.settings or {}
    if s.get("login") and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if request.method == "POST":
        return _submit(request, f)
    done = ""
    if s.get("once") and (request.COOKIES.get(f"ehf_{f.pk.hex[:12]}") or
                          (request.user.is_authenticated and s.get("login") and f.responses.filter(user=request.user).exists())):
        done = "You have already answered this form. Thank you!"
    public_q = [{k: (_pub_img(f, v) if k == "image" else v) for k, v in q.items() if k not in ("answer", "points", "feedback")}
                for q in f.questions or []]
    return render(request, "office/form_public.html", {
        "title": f.title, "form": f, "closed": _closed(f) or done,
        "boot": {"token": f.token, "title": f.title, "description": f.description, "questions": public_q,
                 "settings": {k: (_pub_img(f, v) if k == "cover" else v) for k, v in s.items()
                              if k not in ("sheet", "sheet_cols", "notify", "live_sheet")},
                 "prefill": {k[2:]: v for k, v in request.GET.items() if k.startswith("q_")},
                 "preview": request.GET.get("preview") == "1"}})


FILE_IMG = re.compile(r"^/api/v1/files/files/([0-9a-f-]{36})/content\?inline=1$")


def _pub_img(f, src):
    """A picture from Files on the public page goes through the form's own link (people answering have no account)."""
    m = FILE_IMG.match(str(src or ""))
    return f"/f/form/{f.token}/img/{m.group(1)}/" if m else src


def public_img(request, token, fid):
    """A picture the form shows (cover, question) — only one the form uses, and only if its owner may see it."""
    from apps.files import media, storage
    from apps.files.models import File
    f = Form.objects.filter(token=token).select_related("owner").first()
    url = f"/api/v1/files/files/{fid}/content?inline=1"
    used = f is not None and ((f.settings or {}).get("cover") == url or any(q.get("image") == url for q in f.questions or []))
    pic = File.objects.filter(pk=fid, trashed_at=None, kind="image").select_related("blob", "folder").first() if used and _is_uuid(fid) else None
    if pic is None or f.owner is None or not access.can(access.file_level(f.owner, pic), "view") or not media.inline_ok(pic.mime):
        raise Http404
    r = HttpResponse(storage.read_bytes(pic.blob), content_type=pic.mime)
    r["Cache-Control"] = "public, max-age=3600"
    r["X-Content-Type-Options"] = "nosniff"
    return r


def visible(q, answers, by_id):
    lg = q.get("logic")
    if not lg:
        return True
    src = by_id.get(lg.get("q"))
    if src is not None and not visible(src, answers, {k: v for k, v in by_id.items() if k != q["id"]}):
        return False
    a, op, v = answers.get(lg.get("q")), lg.get("op"), lg.get("v")
    empty = a in (None, "", [], {})
    if op == "answered":
        return not empty
    if op == "empty":
        return empty
    if op == "has":
        return isinstance(a, list) and str(v) in [str(x) for x in a] or (isinstance(a, str) and str(v).lower() in a.lower())
    if op in ("gt", "lt"):
        try:
            return (float(a) > float(v)) if op == "gt" else (float(a) < float(v))
        except (TypeError, ValueError):
            return False
    same = str(a).strip().lower() == str(v).strip().lower() if not isinstance(a, list) else str(v) in a
    return same if op == "eq" else not same


def check(f, raw, files, owner):
    """What was sent → (answers, errors). Files are only stored when everything else is right."""
    qs = f.questions or []
    by_id = {q["id"]: q for q in qs}
    answers, errors, pending = {}, {}, []
    for q in qs:
        t = q["type"]
        if t in NO_ANSWER:
            continue
        if not visible(q, raw, by_id):
            continue
        a = raw.get(q["id"])
        if t == "file":
            ups = files.getlist(f"file_{q['id']}") if files else []
            if len(ups) > int(q.get("max") or 5):
                errors[q["id"]] = f"Send at most {int(q.get('max') or 5)} files."
                continue
            for up in ups:
                if up.size > MAX_FILE:
                    errors[q["id"]] = f"{up.name} is larger than 25 MB."
                elif not _accepts(q.get("accept"), up.name, up.content_type):
                    errors[q["id"]] = f"{up.name} is not the kind of file this question asks for."
            if ups and q["id"] not in errors:
                pending.append((q, ups))
                answers[q["id"]] = [{"name": u.name[:200], "size": u.size} for u in ups]
            elif q.get("required") and not ups:
                errors[q["id"]] = "Please add a file."
            continue
        empty = a in (None, "", [], {}, False)
        if empty:
            if q.get("required"):
                errors[q["id"]] = "Please answer this question." if t != "consent" else "Please tick this to go on."
            continue
        try:
            answers[q["id"]] = _value(q, a)
        except ValueError as e:
            errors[q["id"]] = str(e)
    return answers, errors, pending


def _accepts(accept, name, ctype):
    """The kinds of file a question takes ("image/*", ".pdf,.docx", "video/*"); nothing said → any file."""
    if not accept:
        return True
    from apps.files import media
    mime = media.mime_of(name or "", ctype or "")
    ext = "." + (name or "").rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    for a in (x.strip().lower() for x in accept.split(",")):
        if a.endswith("/*") and mime.startswith(a[:-1]) or a.startswith(".") and ext == a or a == mime:
            return True
    return False


def _value(q, a):
    t = q["type"]
    opts = q.get("options") or []
    if t in ("short", "long"):
        a = str(a)[: (20000 if t == "long" else 1000)]
        if q.get("pattern"):
            try:
                if not re.fullmatch(q["pattern"], a):
                    raise ValueError(q.get("pattern_msg") or "This answer is not in the right form.")
            except re.error:
                pass
        if q.get("min") and len(a) < q["min"]:
            raise ValueError(f"Write at least {int(q['min'])} characters.")
        return a
    if t == "email":
        a = str(a).strip()[:254]
        if not EMAIL.match(a):
            raise ValueError("That does not look like an email address.")
        return a
    if t == "phone":
        a = str(a).strip()[:30]
        if not PHONE.match(a):
            raise ValueError("That does not look like a phone number.")
        return a
    if t in ("number", "slider", "rating", "scale", "nps"):
        try:
            n = float(a)
        except (TypeError, ValueError):
            raise ValueError("Write a number.")
        lo = {"rating": 1, "nps": 0}.get(t, q.get("min"))
        hi = {"rating": q.get("max") or 5, "nps": 10}.get(t, q.get("max"))
        if t == "scale":
            lo, hi = q.get("min", 1), q.get("max", 5)
        if lo is not None and n < lo or hi is not None and n > hi:
            raise ValueError(f"Choose a number from {lo:g} to {hi:g}.".replace("None", "…"))
        return int(n) if n == int(n) else n
    if t == "date":
        try:
            return datetime.date.fromisoformat(str(a)[:10]).isoformat()
        except ValueError:
            raise ValueError("Choose a date.")
    if t == "time":
        if not re.fullmatch(r"\d{1,2}:\d{2}", str(a)):
            raise ValueError("Choose a time.")
        return str(a)
    if t in ("choice", "dropdown"):
        a = str(a)[:300]
        if a not in opts and not q.get("other"):
            raise ValueError("Choose one of the answers.")
        return a
    if t == "yesno":
        if str(a) not in ("Yes", "No"):
            raise ValueError("Choose yes or no.")
        return str(a)
    if t == "checks":
        if not isinstance(a, list):
            raise ValueError("Choose from the list.")
        a = [str(x)[:300] for x in a][:60]
        if not q.get("other") and any(x not in opts for x in a):
            raise ValueError("Choose from the list.")
        if q.get("max") and len(a) > q["max"]:
            raise ValueError(f"Choose at most {int(q['max'])}.")
        if q.get("min") and len(a) < q["min"]:
            raise ValueError(f"Choose at least {int(q['min'])}.")
        return a
    if t == "ranking":
        if not isinstance(a, list) or sorted(map(str, a)) != sorted(opts):
            raise ValueError("Put all the items in order.")
        return [str(x) for x in a]
    if t == "matrix":
        if not isinstance(a, dict):
            raise ValueError("Answer each line.")
        rows, cols = q.get("rows") or [], q.get("cols") or []
        out = {str(k): str(v) for k, v in a.items() if str(k) in rows and str(v) in cols}
        if q.get("required") and len(out) < len(rows):
            raise ValueError("Answer each line.")
        return out
    if t == "signature":
        if not (isinstance(a, str) and a.startswith("data:image/png;base64,") and len(a) < 600_000):
            raise ValueError("Sign in the box.")
        return a
    if t == "location":
        if not isinstance(a, dict):
            raise ValueError("Share your location.")
        try:
            lat, lng = float(a.get("lat")), float(a.get("lng"))
        except (TypeError, ValueError):
            raise ValueError("Share your location.")
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError("Share your location.")
        return {"lat": round(lat, 6), "lng": round(lng, 6), "acc": round(float(a.get("acc") or 0), 1)}
    if t == "consent":
        return True
    raise ValueError("Unknown question.")


def score(f, answers):
    """A quiz: points for each right answer. → (score, max, per-question results)"""
    total, got, marks = 0.0, 0.0, {}
    for q in f.questions or []:
        if "answer" not in q:
            continue
        pts = float(q.get("points") or 1)
        total += pts
        a, right = answers.get(q["id"]), q["answer"]
        ok = False
        if a is not None:
            if q["type"] == "checks":
                ok = isinstance(a, list) and sorted(map(str, a)) == sorted(map(str, right if isinstance(right, list) else [right]))
            elif q["type"] in ("number", "slider", "scale", "rating", "nps"):
                try:
                    ok = abs(float(a) - float(right if not isinstance(right, list) else right[0])) < 1e-9
                except (TypeError, ValueError):
                    ok = False
            else:
                options = right if isinstance(right, list) else [right]
                ok = str(a).strip().lower() in [str(x).strip().lower() for x in options]
        if ok:
            got += pts
        marks[q["id"]] = {"ok": ok, "answer": right, "feedback": q.get("feedback", "")}
    return got, total, marks


def _uploads_folder(f, owner):
    from apps.files.models import Folder
    from apps.files.services import ops
    if f.folder_id and f.folder.trashed_at is None:
        return f.folder
    root = access.personal_root(owner)
    top = Folder.objects.filter(parent=root, name="Form uploads", trashed_at=None).first() or \
        ops.make_folder(root, "Form uploads", owner, color="#7c3aed", unique=False)
    name = ops.clean_name(f.title)[:80] or "Form"
    d = Folder.objects.filter(parent=top, name=name, trashed_at=None).first() or ops.make_folder(top, name, owner, unique=False)
    Form.objects.filter(pk=f.pk).update(folder=d)
    return d


def _submit(request, f):
    msg = _closed(f)
    if msg:
        return JsonResponse({"ok": False, "error": msg}, status=410)
    s = f.settings or {}
    if request.POST.get("website"):                       # the hidden field only robots fill in
        return JsonResponse({"ok": True, "thanks": s.get("thanks") or "Thank you!"})
    key = f"office-form:{f.pk}:{_device(request)}"
    n = cache.get(key, 0)
    if n >= 30:
        return JsonResponse({"ok": False, "error": "Too many answers from this device. Try again later."}, status=429)
    cookie = f"ehf_{f.pk.hex[:12]}"
    if s.get("once") and (request.COOKIES.get(cookie) or f.responses.filter(device=_device(request)).exists() or
                          (request.user.is_authenticated and s.get("login") and f.responses.filter(user=request.user).exists())):
        return JsonResponse({"ok": False, "error": "You have already answered this form."}, status=409)
    try:
        raw = json.loads(request.POST.get("answers") or "{}")
        assert isinstance(raw, dict)
    except (ValueError, AssertionError):
        return JsonResponse({"ok": False, "error": "The answers did not arrive. Try again."}, status=400)
    owner = f.owner
    answers, errors, pending = check(f, raw, request.FILES, owner)
    if pending and owner is None:
        errors.update({q["id"]: "This form cannot take files now." for q, _u in pending})
    if errors:
        return JsonResponse({"ok": False, "errors": errors, "error": "Some answers need another look."}, status=400)
    from . import store
    if pending or any(q["type"] == "signature" and q["id"] in answers for q in f.questions or []):
        folder = _uploads_folder(f, owner)
        stamp = timezone.localtime().strftime("%Y-%m-%d %H%M")
        for q, ups in pending:
            out = []
            for up in ups:
                from apps.files import media
                data = up.read()
                nf = store.create(owner, folder, f"{stamp} {up.name}", data, media.mime_of(up.name), via="form")
                out.append({"id": str(nf.pk), "name": up.name[:200], "size": up.size})
            answers[q["id"]] = out
        for q in f.questions or []:
            if q["type"] == "signature" and isinstance(answers.get(q["id"]), str):
                import base64
                png = base64.b64decode(answers[q["id"]].split(",", 1)[1])
                nf = store.create(owner, folder, f"{stamp} signature.png", png, "image/png", via="form")
                answers[q["id"]] = {"id": str(nf.pk), "name": "signature.png"}
    got = total = None
    marks = {}
    if s.get("quiz"):
        got, total, marks = score(f, answers)
    try:
        seconds = max(0, min(86400, int(float(request.POST.get("seconds") or 0))))
    except ValueError:
        seconds = 0
    with transaction.atomic():
        Form.objects.filter(pk=f.pk).update(responses_count=F("responses_count") + 1)
        num = Form.objects.values_list("responses_count", flat=True).get(pk=f.pk)
        r = FormResponse.objects.create(form=f, answers=answers, score=got, max_score=total, seconds=seconds,
                                        device=_device(request), number=num,
                                        user=request.user if request.user.is_authenticated else None)
    cache.set(key, n + 1, 600)
    if s.get("live_sheet") or s.get("sheet"):
        try:
            f.refresh_from_db()
            _live_sheet(f, owner)
        except Exception:                                 # noqa: BLE001 — the answer is safe; the sheet catches up next time
            pass
    if s.get("notify") and owner is not None:
        try:
            from apps.monitoring.services import notify
            notify("info", "forms", f"New answer: {f.title}", f"Answer number {num}. Open /files/forms/{f.pk}/?tab=results",
                   dedupe_minutes=0)
        except Exception:                                 # noqa: BLE001
            pass
    follow = ""
    try:                                                  # a workflow begins with this form
        from apps.files.api import _public_base
        from apps.flows import engine as flows
        cases = flows.from_response(r, _public_base(request))
        if cases:
            follow = flows.url(cases[0]) if r.user_id and access.can_use(request.user) else f"/f/flow/{cases[0].token}/"
    except Exception:                                     # noqa: BLE001 — the answer is safe; whoever runs the workflow sees it in the log
        import logging
        logging.getLogger("ehs.flows").exception("a workflow could not begin for answer %s", r.pk)
    out = {"ok": True, "number": r.number, "follow": follow, "thanks": s.get("thanks") or "Thank you! Your answers were sent.",
           "redirect": s.get("redirect") or ""}
    if s.get("quiz") and s.get("show_score", True):
        out.update({"score": got, "max": total})
        if s.get("show_answers"):
            out["marks"] = marks
    resp = JsonResponse(out)
    if s.get("once"):
        resp.set_cookie(cookie, "1", max_age=365 * 86400, samesite="Lax")
    return resp


urlpatterns = [
    path("", index),
    path("api/new/", api_new),
    path("api/<str:fid>/", api_form),
    path("api/<str:fid>/copy/", api_copy),
    path("api/<str:fid>/delete/", api_delete),
    path("api/<str:fid>/responses/", api_responses),
    path("api/<str:fid>/export/<str:fmt>/", api_export),
    path("api/<str:fid>/qr.png", api_qr),
    path("api/<str:fid>/poster.pdf", api_poster),
    path("<str:fid>/", builder),
]

public_urlpatterns = [path("<str:token>/", public), path("<str:token>/img/<str:fid>/", public_img)]
