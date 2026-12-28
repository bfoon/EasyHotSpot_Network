"""Background actions: every button on the box that takes a while runs behind the page and tells you when it is done.

Nothing in the views changes. A form sent from the admin pages starts as usual; if it has not answered after a
moment (GRACE seconds) the page comes back at once — "Working on it…" — and the work goes on by itself. When it
ends, a notification says whether it worked, with what the page would have said ("Connected: 2 profiles…") and a
link: the page it would have opened, a file it made (Download), or the page it showed (See the result). Quick
actions are untouched: they answer within the moment, exactly as before.

* Only real form posts are taken over (the browser says so: Sec-Fetch-Mode: navigate) — never the JavaScript
  calls that wait for JSON, never uploads (their files would be gone once the page answered), never sign-in.
  A form can ask to wait (data-ehs-wait, or a field _ehs_wait=1).
* Each job runs on a copy of the request with its own message list, so what the work says reaches the
  notification, not a page that was already shown.
* Work a page hands to the task queue (.delay() / .apply_async()) is followed too: the task carries who asked,
  and when it ends that person is told. A scheduled task that fails tells the administrators (once an hour per
  task and error, not every minute).
* Long router jobs (apps/mikrotik/services/jobs.py) and anything else call notify() the same way.

The browser half: static/js/ehs-bg.js (labels the job with the button you pressed, shows the toasts and the
"working" chip, and polls /bg/feed/).
"""
import copy
import logging
import secrets
import threading
import time
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.messages.storage.base import BaseStorage
from django.core.cache import cache
from django.http import FileResponse, Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils.http import url_has_allowed_host_and_scheme

log = logging.getLogger("ehs.background")
GRACE = 2.5                       # seconds a form may take before it goes behind the page
FEED = 40                         # notifications kept per person
TTL = 7 * 86400
RESULT_MAX = 200 * 1024 * 1024    # a file or page the job made, kept for the link
SKIP = ("/login", "/logout", "/accounts/", "/api/", "/portal/", "/bg/", "/buddy/", "/ide/", "/agents/", "/files/easy/", "/files/knock/", "/setup/", "/m/", "/hello", "/admin/login")

_local = threading.local()        # who is asking, in this thread (for the task queue)


def _enabled():
    return getattr(settings, "BACKGROUND_ACTIONS", True)


# ───────────────────────────────────────────── notifications
def _feed_key(uid):
    return f"bg:feed:{uid}"


def _admins():
    from django.contrib.auth import get_user_model
    return list(get_user_model().objects.filter(is_active=True, is_superuser=True).values_list("pk", flat=True)) or \
        list(get_user_model().objects.filter(is_active=True, is_staff=True).values_list("pk", flat=True))


def notify(uid, label, ok=True, text="", link="", link_label="", job=None, state=None):
    """Put (or update) one notification in a person's feed. job: the id of a running job it ends."""
    if not uid:
        return None
    key = _feed_key(uid)
    feed = cache.get(key) or []
    item = next((x for x in feed if job and x.get("id") == job), None)
    if item is None:
        item = {"id": job or secrets.token_hex(6)}
        feed.insert(0, item)
    item.update(label=str(label)[:120], state=state or ("ok" if ok else "failed"), text=str(text or "")[:600],
                link=link, link_label=link_label, at=time.time(), seen=False)
    cache.set(key, feed[:FEED], TTL)
    return item["id"]


def feed(uid, mark_seen=False):
    key = _feed_key(uid)
    items = cache.get(key) or []
    if mark_seen:
        changed = False
        for x in items:
            if x.get("state") != "running" and not x.get("seen"):
                x["seen"] = changed = True
        if changed:
            cache.set(key, items, TTL)
    return items


# ───────────────────────────────────────────── a request's own message list
class Collector(BaseStorage):
    """The messages a background job's view adds — kept for its notification."""

    def _get(self, *a, **kw):
        return [], True

    def _store(self, messages_, response, *a, **kw):
        return []

    def collected(self):
        return list(self._queued_messages)


def _label(request):
    lab = (request.POST.get("_ehs_label") or "").strip()
    if lab:
        return lab[:80]
    act = (request.POST.get("action") or "").replace("_", " ").replace("-", " ").strip()
    where = " › ".join(p.replace("-", " ") for p in request.path.strip("/").split("/")[:2]
                       if p and not (len(p) >= 32 and "-" in p))
    return (f"{where.title()}: {act}" if act else where.title() or "Your request")[:80]


def _eligible(request):
    if not _enabled() or request.method != "POST":
        return False
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return False
    if request.path.startswith(SKIP):
        return False
    if "multipart" in (request.content_type or "") and request.FILES:
        return False                                     # uploads: their files are closed once the page answers
    mode = request.META.get("HTTP_SEC_FETCH_MODE")
    if mode is not None:
        if mode != "navigate":
            return False
    elif "text/html" not in request.META.get("HTTP_ACCEPT", ""):
        return False
    if request.headers.get("X-Requested-With") or request.headers.get("X-EHS-Live"):
        return False
    return not request.POST.get("_ehs_wait")


def _results_dir():
    d = Path(settings.DATA_DIR) / "bg-results"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _keep_result(job, response):
    """A page or a file the job answered with, kept so the notification can open it. → (link, label) or ('', '')."""
    ctype = response.get("Content-Type", "text/html")
    disp = response.get("Content-Disposition", "")
    path = _results_dir() / job
    size = 0
    with open(path, "wb") as f:
        chunks = response.streaming_content if getattr(response, "streaming", False) else [response.content]
        for chunk in chunks:
            size += len(chunk)
            if size > RESULT_MAX:
                break
            f.write(chunk)
    cache.set(f"bg:result:{job}", {"ctype": ctype, "disp": disp}, TTL)
    return f"/bg/{job}/result/", "Download" if "attachment" in disp else "See the result"


class BackgroundActionMiddleware:
    """Sits right after MessageMiddleware: every middleware and view below it runs in the job's thread."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            if not _eligible(request):
                return self.get_response(request)
        except Exception:                                # noqa: BLE001 — never stop a request over this
            return self.get_response(request)
        if "multipart" not in (request.content_type or ""):
            request.body                                 # read now: the job's copy parses from memory  # noqa: B018
        request.POST                                     # noqa: B018
        job_req = copy.copy(request)
        real = request._messages
        job_req._messages = Collector(job_req)
        job = secrets.token_hex(6)
        label = _label(request)
        uid = request.user.pk
        box = {"done": threading.Event()}

        def run():
            from django.db import connection
            _local.uid, _local.label = uid, label
            try:
                box["response"] = self.get_response(job_req)
            except Exception as e:                       # noqa: BLE001
                log.exception("background job %s failed", label)
                box["error"] = e
            finally:
                _local.uid = _local.label = None
                box["done"].set()
                if box.get("late"):
                    try:
                        _finish_late(uid, job, label, job_req, box)
                    except Exception:                    # noqa: BLE001
                        log.exception("background job %s: notification", label)
                connection.close()

        t = threading.Thread(target=run, name=f"bg-{job}", daemon=True)
        t.start()
        if box["done"].wait(GRACE):                      # quick: exactly as before
            if "error" in box:
                raise box["error"]
            response = box["response"]
            if 300 <= response.status_code < 400:        # the next page shows what it said
                for m in job_req._messages.collected():
                    real.add(m.level, m.message, m.extra_tags)
            return response
        notify(uid, label, text="Working on it…", job=job, state="running")
        box["late"] = True
        if box["done"].is_set():                         # it ended between the wait and here: tell now
            _finish_late(uid, job, label, job_req, box)
        messages.info(request, f"“{label}” is running in the background — you will get a notification when it is "
                               "done. You can keep working.")
        back = request.META.get("HTTP_REFERER") or request.path
        if not url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
            back = request.path
        return HttpResponseRedirect(back)


_finished = set()
_finished_lock = threading.Lock()


def _finish_late(uid, job, label, job_req, box):
    with _finished_lock:                                  # the thread and the page may both get here: once
        if job in _finished:
            return
        if len(_finished) > 5000:
            _finished.clear()
        _finished.add(job)
    msgs = job_req._messages.collected() if isinstance(job_req._messages, Collector) else []
    errors = [m for m in msgs if m.level >= messages.ERROR]
    warns = [m for m in msgs if m.level == messages.WARNING]
    text = " ".join(str(m.message) for m in (errors or warns or msgs))
    link = link_label = ""
    ok = True
    if "error" in box:
        ok, text = False, f"{type(box['error']).__name__}: {box['error']}"
    else:
        r = box["response"]
        if r.status_code >= 500:
            ok = False
            ref = getattr(job_req, "ehs_error_ref", "")
            text = text or f"It failed with an error{f' ({ref})' if ref else ''} — Tools › Errors has the details."
            link, link_label = "/system/errors/", "Errors"
        elif r.status_code >= 400:
            ok, text = False, text or f"Refused ({r.status_code})."
        elif 300 <= r.status_code < 400:
            link, link_label = r.get("Location", ""), "Open"
        else:
            link, link_label = _keep_result(job, r)
        if errors:
            ok = False
    notify(uid, label, ok=ok, text=text or ("Done." if ok else "It did not work."), link=link,
           link_label=link_label, job=job)


# ───────────────────────────────────────────── the task queue
def _task_label(name):
    parts = str(name).split(".")
    app = parts[1] if len(parts) > 2 and parts[0] == "apps" else parts[0]
    return f"{app.title()}: {parts[-1].replace('_', ' ')}"


def _on_publish(sender=None, headers=None, **kw):
    uid = getattr(_local, "uid", None)
    if uid and headers is not None:
        headers["ehs_user"] = uid
        headers["ehs_label"] = getattr(_local, "label", "") or ""
        headers["ehs_t"] = time.time()


def _asker(task):
    req = getattr(task, "request", None)
    uid = getattr(req, "ehs_user", None)
    if uid is None:
        uid = ((getattr(req, "headers", None) or {}) or {}).get("ehs_user")
    lab = getattr(req, "ehs_label", None) or ((getattr(req, "headers", None) or {}) or {}).get("ehs_label") or ""
    return uid, lab


def _on_success(sender=None, result=None, **kw):
    uid, lab = _asker(sender)
    req = getattr(sender, "request", None)
    t0 = getattr(req, "ehs_t", None) or ((getattr(req, "headers", None) or {}) or {}).get("ehs_t")
    if uid and t0 and time.time() - float(t0) < GRACE * 2:
        return                                           # done before anyone was waiting: no toast for it
    if uid:
        text = result if isinstance(result, str) else ""
        notify(uid, lab or _task_label(sender.name), ok=True, text=text or "Done.")


def _on_failure(sender=None, exception=None, **kw):
    uid, lab = _asker(sender)
    text = f"{type(exception).__name__}: {exception}"
    if uid:
        notify(uid, lab or _task_label(sender.name), ok=False, text=text)
        return
    # a scheduled task: the administrators hear once an hour per task and error
    if not cache.add(f"bg:taskfail:{sender.name}:{hash(text) & 0xffffff}", 1, 3600):
        return
    for a in _admins():
        notify(a, f"Background task failed — {_task_label(sender.name)}", ok=False, text=text,
               link="/system/errors/", link_label="Errors")


def connect_signals():
    try:
        from celery.signals import before_task_publish, task_failure, task_success
    except ImportError:
        return
    before_task_publish.connect(_on_publish, weak=False, dispatch_uid="ehs-bg-publish")
    task_success.connect(_on_success, weak=False, dispatch_uid="ehs-bg-success")
    task_failure.connect(_on_failure, weak=False, dispatch_uid="ehs-bg-failure")


# ───────────────────────────────────────────── pages
def feed_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"items": []}, status=401)
    items = feed(request.user.pk)
    new = [x for x in items if not x.get("seen") and x.get("state") != "running"]
    if request.method == "POST":
        feed(request.user.pk, mark_seen=True)
    return JsonResponse({"running": [x for x in items if x.get("state") == "running"], "new": new,
                         "unseen": len(new), "chat": _chat_peek(request.user)})


def _chat_peek(user):
    """The file server chat's newest message for this person (every page chimes and shows a toast), or None."""
    try:
        from .modules import enabled_keys
        if "files" not in enabled_keys():
            return None
        from apps.files import access
        from apps.files.services import chat
        if not access.can_chat(user):
            return None
        return cache.get_or_set(f"chat:peek:{user.pk}", lambda: chat.peek(user), 4)
    except Exception:                                    # noqa: BLE001 — the feed never fails over the chat
        log.debug("chat peek failed", exc_info=True)
        return None


def history_view(request):
    if not request.user.is_authenticated:
        raise Http404
    import datetime

    from django.utils import timezone
    items = [dict(x, when=datetime.datetime.fromtimestamp(x.get("at", 0), tz=datetime.timezone.utc))
             for x in feed(request.user.pk, mark_seen=True)]
    return render(request, "core/background.html", {"items": items, "now": timezone.now()})


def result_view(request, job):
    if not request.user.is_authenticated or not all(c in "0123456789abcdef" for c in job):
        raise Http404
    meta = cache.get(f"bg:result:{job}")
    path = _results_dir() / job
    if not meta or not path.exists() or not any(x.get("id") == job for x in feed(request.user.pk)):
        raise Http404
    r = FileResponse(open(path, "rb"), content_type=meta["ctype"])
    if meta.get("disp"):
        r["Content-Disposition"] = meta["disp"]
    return r
