"""Planner: boards of tasks for a team — buckets, cards, people, dates, checklists, files from the file server.

Views of one plan: Board (drag cards between buckets), List, Calendar, Timeline and Charts. "My tasks" gathers what
is assigned to you across plans. A plan can go out as CSV, as a calendar (.ics) or as a spreadsheet in Files.
"""
import csv
import datetime
import io
import json

from django.contrib.auth.views import redirect_to_login
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, F, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone

from apps.files import access

from .models import Bucket, Plan, Task, TaskComment

LABELS = [{"id": "red", "name": "Urgent", "color": "#dc2626"}, {"id": "amber", "name": "Waiting", "color": "#d97706"},
          {"id": "green", "name": "Customer", "color": "#16a34a"}, {"id": "blue", "name": "Network", "color": "#2563eb"},
          {"id": "purple", "name": "Money", "color": "#7c3aed"}, {"id": "gray", "name": "Idea", "color": "#64748b"}]

TEMPLATES = {
    "simple": {"name": "Simple board", "icon": "bi-kanban", "color": "#0b7a4b",
               "buckets": ["To do", "In progress", "Done"], "tasks": []},
    "install": {"name": "Network installation", "icon": "bi-router", "color": "#2563eb",
                "buckets": ["Site survey", "Equipment", "Installation", "Testing", "Done"],
                "tasks": [("Site survey", "Visit the site and measure the distances", ["blue"], 0, ["Take photos of the roof",
                                                                                                    "Check power and earthing",
                                                                                                    "Line of sight to the tower"]),
                          ("Equipment", "Order the radios, cables and mast", ["purple"], 3, ["Quote from the supplier", "Pay"]),
                          ("Installation", "Mount the access points", ["blue"], 7, []),
                          ("Testing", "Speed test and hand over to the customer", ["green"], 9, ["Print the vouchers",
                                                                                                "Train the staff"])]},
    "event": {"name": "Event", "icon": "bi-calendar-event", "color": "#db2777",
              "buckets": ["Ideas", "To do", "Doing", "Done"],
              "tasks": [("To do", "Book the venue", ["purple"], 5, []), ("To do", "Send the invitations", [], 7, []),
                        ("Ideas", "Wi-Fi for the guests (EasyHotSpot vouchers)", ["blue"], None, []),
                        ("To do", "Order food and drinks", ["purple"], 12, [])]},
    "weekly": {"name": "Weekly routine", "icon": "bi-arrow-repeat", "color": "#7c3aed",
               "buckets": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Done"],
               "tasks": [("Monday", "Check the backups and the box health", ["blue"], None, []),
                         ("Wednesday", "Collect reseller payments", ["purple"], None, []),
                         ("Friday", "Weekly sales report", [], None, [])]},
    "sales": {"name": "Sales pipeline", "icon": "bi-funnel", "color": "#d97706",
              "buckets": ["Leads", "Contacted", "Offer sent", "Won", "Lost"],
              "tasks": [("Leads", "Hotel on Kairaba Avenue", ["green"], 2, []),
                        ("Contacted", "School in Serrekunda", ["green"], 4, ["Send the price list"])]},
}


def _who(view):
    def wrapped(request, *a, **kw):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not access.can_use(request.user):
            return render(request, "files/no_access.html", {"title": "Planner"}, status=403)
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


def plans_for(user):
    qs = Plan.objects.filter(archived=False)
    if not access.is_admin(user):
        qs = qs.filter(Q(owner=user) | Q(members=user)).distinct()
    return list(qs.annotate(n_tasks=Count("tasks", distinct=True),
                            n_done=Count("tasks", filter=Q(tasks__done_at__isnull=False), distinct=True)))


def _plan(user, pid, manage=False):
    p = Plan.objects.filter(pk=pid).first() if _uuid(pid) else None
    if p is None:
        raise Http404
    mine = p.owner_id == user.pk or access.is_admin(user)
    if not (mine or p.members.filter(pk=user.pk).exists()):
        raise Http404
    if manage and not mine:
        raise PermissionError("Only the owner of the plan can do that.")
    return p


def _uuid(v):
    import uuid
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


def _day(v):
    if not v:
        return None
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        raise ValueError("Use a date like 2027-01-31.")


def _person(u):
    name = access.display_name(u)
    initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"
    return {"id": u.pk, "name": name, "initials": initials, "username": u.username}


def task_json(t, files=None):
    return {"id": str(t.pk), "title": t.title, "notes": t.notes, "bucket": str(t.bucket_id) if t.bucket_id else "",
            "position": t.position, "priority": t.priority, "labels": t.labels or [],
            "assignees": [u.pk for u in t.assignees.all()], "start": t.start.isoformat() if t.start else "",
            "due": t.due.isoformat() if t.due else "", "checklist": t.checklist or [],
            "files": files if files is not None else _files(t.files), "done": t.done_at is not None,
            "done_at": t.done_at.isoformat() if t.done_at else "", "created": t.created.isoformat(),
            "repeat": t.repeat, "comments": getattr(t, "n_comments", None),
            "by": access.display_name(t.created_by) if t.created_by_id else ""}


def _files(ids):
    from apps.files.models import File
    ids = [i for i in (ids or []) if _uuid(i)]
    if not ids:
        return []
    found = {str(f.pk): f for f in File.objects.filter(pk__in=ids, trashed_at=None)}
    from .store import editor_url
    return [{"id": i, "name": found[i].name, "kind": found[i].kind, "url": editor_url(found[i]) or f"/files/office/open/{i}/"}
            for i in ids if i in found]


def plan_json(p, user):
    tasks = list(p.tasks.prefetch_related("assignees").annotate(n_comments=Count("comments")))
    all_files = {i for t in tasks for i in (t.files or [])}
    fmap = {f["id"]: f for f in _files(list(all_files))}
    people = {u.pk: u for u in p.members.all()}
    if p.owner_id:
        people[p.owner_id] = p.owner
    for t in tasks:
        for u in t.assignees.all():
            people[u.pk] = u
    return {"id": str(p.pk), "name": p.name, "description": p.description, "color": p.color, "icon": p.icon,
            "labels": p.labels or LABELS, "owner": p.owner_id, "archived": p.archived,
            "can_manage": p.owner_id == user.pk or access.is_admin(user),
            "members": [_person(u) for u in people.values()],
            "buckets": [{"id": str(b.pk), "name": b.name, "position": b.position, "done": b.done} for b in p.buckets.all()],
            "tasks": [task_json(t, [fmap[i] for i in (t.files or []) if i in fmap]) for t in tasks]}


# ─────────────────────────── pages ───────────────────────────
@_who
def index(request):
    u = request.user
    plans = plans_for(u)
    today = timezone.localdate()
    mine = (Task.objects.filter(assignees=u, done_at=None, plan__archived=False).select_related("plan", "bucket")
            .order_by(F("due").asc(nulls_last=True), "-priority")[:60])
    return render(request, "office/planner_index.html", {
        "title": "Planner", "plans": plans, "mine": mine, "today": today, "templates": TEMPLATES,
        "overdue": sum(1 for t in mine if t.due and t.due < today)})


@_who
def board(request, pid):
    p = _plan(request.user, pid)
    return render(request, "office/planner.html", {
        "title": p.name, "plan": p, "boot": {"plan": plan_json(p, request.user), "me": _person(request.user),
                                             "view": request.GET.get("view", ""), "task": request.GET.get("task", "")}})


# ─────────────────────────── API ───────────────────────────
@_who
def api_plans(request):
    u = request.user
    if request.method == "GET":
        return JsonResponse({"plans": [{"id": str(p.pk), "name": p.name, "color": p.color, "icon": p.icon,
                                        "tasks": p.n_tasks, "done": p.n_done} for p in plans_for(u)]})
    d = _body(request) if request.content_type == "application/json" else request.POST
    tpl = TEMPLATES.get(d.get("template") or "simple", TEMPLATES["simple"])
    name = (d.get("name") or tpl["name"]).strip()[:120] or "Plan"
    today = timezone.localdate()
    with transaction.atomic():
        p = Plan.objects.create(name=name, owner=u, color=d.get("color") or tpl["color"], icon=tpl["icon"],
                                description=str(d.get("description") or "")[:2000], labels=LABELS)
        buckets = {}
        for i, b in enumerate(tpl["buckets"]):
            buckets[b] = Bucket.objects.create(plan=p, name=b, position=i, done=b in ("Done", "Won"))
        for i, (b, title, labels, days, checklist) in enumerate(tpl["tasks"]):
            Task.objects.create(plan=p, bucket=buckets[b], title=title, labels=labels, position=i, created_by=u,
                                due=today + datetime.timedelta(days=days) if days is not None else None,
                                checklist=[{"t": c, "done": False} for c in checklist])
    if request.content_type != "application/json":
        return redirect(f"/files/planner/{p.pk}/")
    return JsonResponse({"ok": True, "id": str(p.pk), "url": f"/files/planner/{p.pk}/"})


@_who
def api_plan(request, pid):
    u = request.user
    p = _plan(u, pid)
    if request.method == "GET":
        return JsonResponse({"ok": True, "plan": plan_json(p, u)})
    d = _body(request)
    fields = []
    for k, n in (("name", 120), ("description", 2000), ("color", 9), ("icon", 40)):
        if k in d:
            setattr(p, k, str(d[k] or "")[:n] or getattr(p, k))
            fields.append(k)
    if isinstance(d.get("labels"), list):
        p.labels = [{"id": str(x.get("id"))[:12], "name": str(x.get("name") or "")[:30], "color": str(x.get("color") or "#64748b")[:9]}
                    for x in d["labels"][:20] if isinstance(x, dict) and x.get("id")]
        fields.append("labels")
    if "archived" in d or "members" in d:
        _plan(u, pid, manage=True)
        if "archived" in d:
            p.archived = bool(d["archived"])
            fields.append("archived")
        if isinstance(d.get("members"), list):
            U = get_user_model()
            allowed = {x.pk for x in access.people(u)} | {u.pk}
            p.members.set(U.objects.filter(pk__in=[int(i) for i in d["members"] if str(i).isdigit() and int(i) in allowed]))
    if fields:
        p.save(update_fields=fields + ["updated"])
    return JsonResponse({"ok": True, "plan": plan_json(p, u)})


@_who
def api_plan_delete(request, pid):
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    p = _plan(request.user, pid, manage=True)
    p.delete()
    return JsonResponse({"ok": True})


@_who
def api_buckets(request, pid):
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    p = _plan(request.user, pid)
    d = _body(request)
    op = d.get("op")
    b = p.buckets.filter(pk=d.get("id")).first() if _uuid(d.get("id")) else None
    if op == "add":
        last = p.buckets.order_by("-position").first()
        b = Bucket.objects.create(plan=p, name=str(d.get("name") or "New bucket")[:80],
                                  position=(last.position + 1) if last else 0)
    elif b is None:
        raise ValueError("That bucket is gone.")
    elif op == "rename":
        b.name = str(d.get("name") or b.name)[:80]
        b.save(update_fields=["name", "updated"])
    elif op == "done":
        b.done = bool(d.get("done"))
        b.save(update_fields=["done", "updated"])
        now = timezone.now()
        if b.done:
            b.tasks.filter(done_at=None).update(done_at=now)
    elif op == "move":
        b.position = float(d.get("position") or 0)
        b.save(update_fields=["position", "updated"])
    elif op == "delete":
        into = p.buckets.filter(pk=d.get("into")).exclude(pk=b.pk).first() if _uuid(d.get("into")) else None
        if into is None:
            into = p.buckets.exclude(pk=b.pk).first()
        if into is None and b.tasks.exists():
            raise ValueError("Keep at least one bucket for the tasks.")
        b.tasks.update(bucket=into)
        b.delete()
    else:
        raise ValueError("Unknown change.")
    return JsonResponse({"ok": True, "plan": plan_json(p, request.user)})


def _apply(t, d, user):
    """Apply the fields of `d` to task t (not saved). → list of changed m2m (assignees) to set after saving."""
    p = t.plan
    if "title" in d:
        t.title = str(d["title"] or "").strip()[:200] or t.title or "Task"
    if "notes" in d:
        t.notes = str(d["notes"] or "")[:20000]
    if "priority" in d:
        t.priority = max(0, min(3, int(d["priority"] or 0)))
    if "labels" in d and isinstance(d["labels"], list):
        ids = {x["id"] for x in (p.labels or LABELS)}
        t.labels = [x for x in d["labels"] if x in ids][:8]
    if "start" in d:
        t.start = _day(d["start"])
    if "due" in d:
        t.due = _day(d["due"])
    if t.start and t.due and t.start > t.due:
        t.start, t.due = t.due, t.start
    if "checklist" in d and isinstance(d["checklist"], list):
        t.checklist = [{"t": str(x.get("t") or "")[:300], "done": bool(x.get("done"))} for x in d["checklist"][:60]
                       if isinstance(x, dict)]
    if "files" in d and isinstance(d["files"], list):
        from apps.files.models import File
        ids = [str(i) for i in d["files"][:30] if _uuid(i)]
        ok = []
        for f in File.objects.filter(pk__in=ids, trashed_at=None).select_related("folder"):
            if access.can(access.file_level(user, f), "view"):
                ok.append(str(f.pk))
        t.files = [i for i in ids if i in ok]
    if "repeat" in d:
        t.repeat = d["repeat"] if d["repeat"] in ("daily", "weekly", "monthly") else ""
    if "position" in d:
        t.position = float(d["position"] or 0)
    moved_to_done = None
    if "bucket" in d:
        b = p.buckets.filter(pk=d["bucket"]).first() if _uuid(d["bucket"]) else None
        if b is not None and b.pk != t.bucket_id:
            t.bucket = b
            moved_to_done = b.done
    if "done" in d:
        want = bool(d["done"])
        if want and t.done_at is None:
            t.done_at = timezone.now()
            done_b = p.buckets.filter(done=True).first()
            if done_b and "bucket" not in d:
                t.bucket = done_b
        elif not want and t.done_at is not None:
            t.done_at = None
            if t.bucket and t.bucket.done:
                t.bucket = p.buckets.filter(done=False).first() or t.bucket
    elif moved_to_done is True and t.done_at is None:
        t.done_at = timezone.now()
    elif moved_to_done is False and t.done_at is not None:
        t.done_at = None
    people = None
    if "assignees" in d and isinstance(d["assignees"], list):
        allowed = {x.pk for x in p.members.all()} | ({p.owner_id} if p.owner_id else set()) | \
                  {x.pk for x in access.people(user)} | {user.pk}
        people = [int(i) for i in d["assignees"] if str(i).isdigit() and int(i) in allowed][:12]
    return people


def _next_repeat(t, user):
    """A finished repeating task comes back, on its next date."""
    if not t.repeat:
        return None
    step = {"daily": datetime.timedelta(days=1), "weekly": datetime.timedelta(days=7)}.get(t.repeat)

    def nxt(d):
        if d is None:
            return None
        if step:
            return d + step
        m = d.month % 12 + 1
        y = d.year + (1 if m == 1 else 0)
        import calendar
        return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))
    base = t.due or timezone.localdate()
    first = t.plan.buckets.filter(done=False).first()
    new = Task.objects.create(plan=t.plan, bucket=first or t.bucket, title=t.title, notes=t.notes, priority=t.priority,
                              labels=t.labels, start=nxt(t.start), due=nxt(base), repeat=t.repeat, files=t.files,
                              checklist=[{"t": c.get("t", ""), "done": False} for c in (t.checklist or [])],
                              position=t.position, created_by=user)
    new.assignees.set(t.assignees.all())
    return new


@_who
def api_tasks(request, pid):
    """New task: POST {title, bucket, due, …}"""
    if request.method != "POST":
        return JsonResponse({"ok": False}, status=405)
    p = _plan(request.user, pid)
    d = _body(request)
    b = p.buckets.filter(pk=d.get("bucket")).first() if _uuid(d.get("bucket")) else p.buckets.filter(done=False).first()
    first = b.tasks.order_by("position").first() if b else None
    t = Task(plan=p, bucket=b, title="Task", created_by=request.user,
             position=(first.position - 1) if first and not d.get("bottom") else (b.tasks.count() if b else 0))
    people = _apply(t, {k: v for k, v in d.items() if k != "bucket"}, request.user)
    if b and b.done:
        t.done_at = timezone.now()
    t.save()
    if people is not None:
        t.assignees.set(people)
    return JsonResponse({"ok": True, "task": task_json(Task.objects.annotate(n_comments=Count("comments")).get(pk=t.pk))})


@_who
def api_task(request, tid):
    if request.method not in ("GET", "POST") or not _uuid(tid):
        raise Http404
    t = Task.objects.select_related("plan", "bucket").filter(pk=tid).first()
    if t is None:
        raise Http404
    _plan(request.user, t.plan_id)
    if request.method == "GET":
        return JsonResponse({"ok": True, "task": task_json(t), "comments": _comments(t)})
    d = _body(request)
    if d.get("delete"):
        t.delete()
        return JsonResponse({"ok": True, "deleted": True})
    was_done = t.done_at is not None
    with transaction.atomic():
        people = _apply(t, d, request.user)
        t.save()
        if people is not None:
            t.assignees.set(people)
        again = _next_repeat(t, request.user) if (t.done_at and not was_done) else None
    out = {"ok": True, "task": task_json(Task.objects.annotate(n_comments=Count("comments")).get(pk=t.pk))}
    if again:
        out["repeat"] = task_json(again)
    return JsonResponse(out)


def _comments(t):
    return [{"id": str(c.pk), "user": access.display_name(c.user), "me": False, "text": c.text, "at": c.created.isoformat()}
            for c in t.comments.select_related("user")]


@_who
def api_comment(request, tid):
    if request.method != "POST" or not _uuid(tid):
        raise Http404
    t = Task.objects.select_related("plan").filter(pk=tid).first()
    if t is None:
        raise Http404
    _plan(request.user, t.plan_id)
    text = str(_body(request).get("text") or "").strip()[:4000]
    if not text:
        raise ValueError("Write something first.")
    TaskComment.objects.create(task=t, user=request.user, text=text)
    return JsonResponse({"ok": True, "comments": _comments(t)})


@_who
def api_mine(request):
    u = request.user
    qs = (Task.objects.filter(assignees=u, plan__archived=False).filter(Q(done_at=None) | Q(done_at__gte=timezone.now() - datetime.timedelta(days=7)))
          .select_related("plan", "bucket").order_by("due", "-priority")[:200])
    return JsonResponse({"tasks": [{**task_json(t, []), "plan": str(t.plan_id), "plan_name": t.plan.name,
                                    "plan_color": t.plan.color, "bucket_name": t.bucket.name if t.bucket else ""} for t in qs]})


@_who
def api_people(request):
    q = (request.GET.get("q") or "").strip()
    return JsonResponse({"people": [_person(request.user)] + [_person(x) for x in access.people(request.user, q)[:50]]})


@_who
def api_export(request, pid, fmt):
    p = _plan(request.user, pid)
    tasks = list(p.tasks.select_related("bucket").prefetch_related("assignees"))
    labels = {x["id"]: x["name"] for x in (p.labels or LABELS)}
    head = ["Task", "Bucket", "Priority", "Labels", "Assigned to", "Start", "Due", "Done", "Checklist", "Notes"]
    rows = []
    for t in tasks:
        cl = t.checklist or []
        rows.append([t.title, t.bucket.name if t.bucket else "", dict(Task.PRIORITY).get(t.priority, ""),
                     ", ".join(labels.get(x, x) for x in t.labels or []),
                     ", ".join(access.display_name(u) for u in t.assignees.all()),
                     t.start.isoformat() if t.start else "", t.due.isoformat() if t.due else "",
                     t.done_at.date().isoformat() if t.done_at else "",
                     f"{sum(1 for c in cl if c.get('done'))}/{len(cl)}" if cl else "", t.notes[:500]])
    if fmt == "csv":
        b = io.StringIO()
        w = csv.writer(b)
        w.writerow(head)
        w.writerows(rows)
        r = HttpResponse("\ufeff" + b.getvalue(), content_type="text/csv; charset=utf-8")
        r["Content-Disposition"] = f'attachment; filename="{_safe(p.name)}.csv"'
        return r
    if fmt == "ics":
        now = timezone.now().strftime("%Y%m%dT%H%M%SZ")
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//EasyHotSpot//Planner//EN", f"X-WR-CALNAME:{_ics(p.name)}"]
        for t in tasks:
            if not t.due:
                continue
            start = t.start or t.due
            lines += ["BEGIN:VEVENT", f"UID:{t.pk}@easyhotspot", f"DTSTAMP:{now}",
                      f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
                      f"DTEND;VALUE=DATE:{(t.due + datetime.timedelta(days=1)).strftime('%Y%m%d')}",
                      f"SUMMARY:{_ics(('✓ ' if t.done_at else '') + t.title)}", f"DESCRIPTION:{_ics(t.notes[:900])}",
                      "END:VEVENT"]
        lines.append("END:VCALENDAR")
        r = HttpResponse("\r\n".join(lines) + "\r\n", content_type="text/calendar; charset=utf-8")
        r["Content-Disposition"] = f'attachment; filename="{_safe(p.name)}.ics"'
        return r
    if fmt == "sheet":
        from . import store
        from .xl import blank_book, col_name
        book = blank_book()
        sh = book["sheets"][0]
        sh["name"] = "Tasks"
        for c, h in enumerate(head):
            sh["cells"][f"{col_name(c)}1"] = {"v": h, "s": {"b": 1, "bg": p.color if len(p.color) == 7 else "#0b7a4b", "c": "#ffffff"}}
        for r_, row in enumerate(rows, start=2):
            for c, v in enumerate(row):
                if v != "":
                    sh["cells"][f"{col_name(c)}{r_}"] = {"v": v}
        sh["colw"] = {"A": 220, "E": 160, "J": 260}
        sh["freeze"] = {"r": 1, "c": 1}
        sh["filter"] = {"range": f"A1:J{max(2, len(rows) + 1)}"}
        f = store.new_office(request.user, store.folder_for(request.user), "sheet", f"{p.name} tasks", book)
        return JsonResponse({"ok": True, "url": store.editor_url(f), "name": f.name})
    raise Http404


def _safe(n):
    return "".join(ch for ch in n if ch.isalnum() or ch in " -_")[:60].strip() or "plan"


def _ics(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


urlpatterns = [
    path("", index),
    path("api/", api_plans),
    path("api/mine/", api_mine),
    path("api/people/", api_people),
    path("api/task/<str:tid>/", api_task),
    path("api/task/<str:tid>/comment/", api_comment),
    path("api/<str:pid>/", api_plan),
    path("api/<str:pid>/delete/", api_plan_delete),
    path("api/<str:pid>/buckets/", api_buckets),
    path("api/<str:pid>/tasks/", api_tasks),
    path("api/<str:pid>/export/<str:fmt>/", api_export),
    path("<str:pid>/", board),
]
