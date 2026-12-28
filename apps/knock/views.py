"""/files/knock/ — connect Knock-Knock; open Kura answers and questionnaires as Excel, Hanns presentations as PowerPoint."""
import json
import re

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from apps.core.models import ApplianceSettings, audit
from apps.files import access, storage
from apps.files.api import api
from apps.files.models import File, Folder
from apps.files.services import ops
from apps.files.services.ops import OpError, file_json
from apps.office import store
from apps.office.views import _who

from . import client, sync, tasks
from .client import Knock, KnockError
from .models import KnockAccount, KnockLink, KnockPlayer, KnockSettings


def _body(request):
    try:
        d = json.loads(request.body or b"{}")
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def _account(user):
    a = KnockAccount.objects.filter(user=user).first()
    if a is None:
        raise OpError("Connect your Knock-Knock account first.")
    return a


def _file(user, fid, need="view"):
    try:
        return store.get_file(user, fid, need)[0]
    except store.OfficeError as e:
        raise Http404(str(e)) from None
    except PermissionError as e:
        raise OpError(str(e)) from None


def link_json(x, user=None):
    n = x.news or {}
    return {"id": str(x.pk), "file": str(x.file_id), "name": x.file.name, "kind": x.kind, "kind_label": x.get_kind_display(), "code": x.code, "what": x.what, "title": x.title, "label": x.label, "state": x.state,
            "state_label": x.get_state_display(), "note": x.note, "version": x.version, "draft": x.draft, "auto": x.auto, "locked": x.locked, "rev": x.file.version_no, "size": x.file.size,
            "words": sync.news_words(n) if x.kind == "data" else "", "news": {k: n[k] for k in ("new", "changed", "gone", "cells", "columns", "issues", "warnings", "runs") if n.get(k)}, "synced": x.synced.isoformat() if x.synced else None, "checked": x.checked.isoformat() if x.checked else None,
            "sent": x.locked or x.file.blob.sha256 == x.sha, "can": bool(user and access.can_change_file(user, x.file)), "mine": bool(user and x.account.user_id == user.pk), "by": access.display_name(x.account.user), "there": f"{x.account.url}/{'hanns' if x.kind == 'deck' else 'kura'}/{x.code}/",
            "url": store.editor_url(x.file) or f"/files/f/{x.file.folder_id}/?file={x.file_id}"}


def _links(user):
    return KnockLink.objects.select_related("file__blob", "file__folder", "account__user").filter(account__user=user, file__trashed_at=None).order_by("-updated")


# ------------------------------------------------------------------ the page
@_who
def page(request):
    s, a = KnockSettings.get(), KnockAccount.objects.filter(user=request.user).first()
    return render(request, "knock/home.html", {"title": "Kura and Hanns", "boot": {"on": s.enabled, "url": s.url, "admin": access.is_admin(request.user), "send": request.GET.get("send", "")[:40],
                  "account": {"name": a.name, "email": a.email, "url": a.url, "broken": a.broken} if a else None}})


@api("POST")
def settings_(request):
    if not access.is_admin(request.fuser):
        raise OpError("Only an administrator can change this.")
    d, s = _body(request), KnockSettings.get()
    if "url" in d:
        try:
            s.url = client.clean_url(str(d["url"]))
        except KnockError as e:
            raise OpError(str(e)) from None
    if "enabled" in d:
        s.enabled = bool(d["enabled"])
    s.save()
    audit(request, "knock.settings", s, url=s.url, enabled=s.enabled)
    return {"url": s.url, "on": s.enabled}


@api("POST")
def connect(request):
    """{} → a code to type on Knock-Knock · {"secret"} → is it allowed yet?"""
    s, d = KnockSettings.get(), _body(request)
    if not s.enabled:
        raise OpError("An administrator has switched Knock-Knock off on this box.")
    try:
        if not d.get("secret"):
            r = client.call(s.url, "pair/", body={"name": ApplianceSettings.get().business_name or "EasyHotSpot box", "person": access.display_name(request.fuser)})
            link = str(r.get("url") or "")
            return {"code": r["code"], "secret": r["secret"], "url": link if link.startswith(s.url + "/") else f"{s.url}/box/?code={r['code']}"}
        r = client.call(s.url, "pair/poll/", body={"secret": str(d["secret"])[:100]})
    except KnockError as e:
        raise OpError(str(e)) from None
    if r.get("waiting"):
        return {"waiting": True}
    from apps.devices.models import encrypt
    u = r["user"]
    a, _n = KnockAccount.objects.update_or_create(user=request.fuser, defaults={"url": s.url, "key_enc": encrypt(r["key"]), "name": str(u.get("name") or "")[:150], "email": str(u.get("email") or "")[:254], "error": "", "broken": False})
    audit(request, "knock.connect", a)
    return {"account": {"name": a.name, "email": a.email, "url": a.url, "broken": False}}


@api("POST")
def disconnect(request):
    a = _account(request.fuser)
    try:
        Knock(a)("bye/", body={})
    except KnockError:
        pass                                                     # the key goes here in any case
    a.delete()                                                    # the files stay, as ordinary files
    _forget_any()
    audit(request, "knock.disconnect")
    return {"ok": True}


def _forget_any():
    from django.core.cache import cache
    cache.delete("knock:any")


@api("GET")
def things(request):
    a = _account(request.fuser)
    try:
        r = Knock(a)("things/")
    except KnockError as e:
        raise OpError(str(e)) from None
    return {"surveys": r["surveys"], "decks": r["decks"], "links": [link_json(x, request.fuser) for x in _links(request.fuser)]}


# ------------------------------------------------------------------ Hanns' own way of drawing
def player(request, sha):
    """The closed frame in which Hanns' code draws (static/office/slides-native.js). It has an origin of its own: it cannot
    read the box, its cookies or the page around it. Also for the phones that follow a presentation: nothing here is anybody's."""
    p = KnockPlayer.objects.filter(sha=sha).first() or KnockPlayer.objects.order_by("-created").first()
    if p is None:
        r = HttpResponse("<script>parent.postMessage({t:'broken'},'*')</script>")
    else:
        libs = {n: request.build_absolute_uri(f"/files/knock/player/{p.sha}/{n}.js") if n in p.code else u for n, u in p.libs.items()}
        d = p.data
        safe = [j.replace("</script", "<\\/script").replace("<!--", "<\\!--") for j in d["js"]]
        r = render(request, "knock/player.html", {"css": d["css"].replace("</style", ""), "js": safe, "fonts": d["fonts"] if d["fonts"].startswith("https://fonts.googleapis.com/") else "",
                                                  "libs": json.dumps({**libs, "css": d.get("leaflet_css", "")}).replace("<", "\\u003c")})
        r["Cache-Control"] = "public, max-age=604800" if p.sha == sha else "no-store"
    r["Content-Security-Policy"] = "sandbox allow-scripts allow-modals; frame-ancestors 'self'; object-src 'none'; form-action 'none'"
    r["X-Frame-Options"] = "SAMEORIGIN"
    r["Referrer-Policy"] = "no-referrer"
    return r


def library(request, sha, name):
    p = KnockPlayer.objects.filter(sha=sha).first()
    if p is None or name not in p.code:
        raise Http404
    r = HttpResponse(p.code[name], content_type="text/javascript; charset=utf-8")
    r["Cache-Control"] = "public, max-age=604800"
    r["X-Content-Type-Options"] = "nosniff"
    return r


# ------------------------------------------------------------------ making links
def _home(user, name, asked=None):
    """Where new files go: the folder asked for, else “Kura” or “Hanns” in the person's own files."""
    if asked:
        return store.folder_for(user, asked)
    root = access.personal_root(user)
    return Folder.objects.filter(parent=root, name__iexact=name, trashed_at=None).first() or ops.make_folder(root, name, user)


def _name(title, more, ext):
    t = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title or "").strip(" .")[:90] or "Untitled"
    return f"{t}{' – ' + re.sub(r'[^\w \-“”]+', ' ', more).strip()[:60] if more else ''}.{ext}"


@api("POST")
def bring(request):
    """{"kind": "data"|"form"|"deck", "code", "what", "as": "slides", "folder"} → a live file"""
    u, d = request.fuser, _body(request)
    a, kind, code = _account(u), d.get("kind"), re.sub(r"[^A-Za-z0-9]", "", str(d.get("code") or ""))[:20].upper()
    what = str(d.get("what") or "raw")
    if kind not in ("data", "form", "deck") or not code or kind == "data" and not re.fullmatch(r"raw|clean|pipeline:\d{1,12}", what):
        raise OpError("What should come over is not clear.")
    what = what if kind == "data" else ""
    have = next((x for x in _links(u).filter(kind=kind, code=code) if kind != "deck" and x.what == what or kind == "deck" and (sync.ext_of(x.file) == "ehslides") == (d.get("as") == "slides")), None)
    if have is not None:
        return {"link": link_json(have, u), "had": True}
    ops.guard(u)
    ext = "ehslides" if kind == "deck" and d.get("as") == "slides" else "pptx" if kind == "deck" else "xlsx"
    link = KnockLink(account=a, kind=kind, code=code, what=what, file=File(name=f"x.{ext}"))
    try:
        data, info = sync.fetch(Knock(a), link)
    except KnockError as e:
        raise OpError(str(e)) from None
    title = str(info.get("title") or code)
    link.label = {"raw": "All answers", "clean": "Clean answers"}.get(what, f"Cleaned by “{info.get('pipeline', '')}”") if kind == "data" else ""
    more = {"form": "questionnaire", "deck": ""}.get(kind, {"raw": "answers", "clean": "clean answers"}.get(what, info.get("pipeline") or "cleaned"))
    f = store.create(u, _home(u, "Hanns" if kind == "deck" else "Kura", d.get("folder")), _name(title, more, ext), data, sync.PPTX if ext == "pptx" else store.MIME if ext == "ehslides" else sync.XLSX, via="knock")
    link.file, link.sha, link.title = f, f.blob.sha256, title[:200]
    link.stamp = link.seen = str(info.get("stamp") or "")
    link.version, link.synced, link.checked, link.opened = int(info.get("version") or 0), timezone.now(), timezone.now(), timezone.now()
    link.save(force_insert=True)
    _forget_any()
    audit(request, "knock.link", f, kind=kind, code=code)
    return {"link": link_json(link, u)}


@api("POST")
def send(request):
    """A file of the box over there: {"file", "to": "survey"|"dataset"|"deck", "code"}"""
    u, d = request.fuser, _body(request)
    a, f, to = _account(u), _file(u, d.get("file"), "edit"), d.get("to")
    if KnockLink.objects.filter(file=f).exists():
        raise OpError("This file is linked already.")
    ext, k = sync.ext_of(f), Knock(a)
    need = {"survey": ("xlsx",), "dataset": ("xlsx", "csv"), "deck": ("pptx", "ehslides")}.get(to)
    if need is None or ext not in need:
        raise OpError("That does not fit: a questionnaire and a table are Excel files, a presentation is a PowerPoint file.")
    if f.size > 50 * 1024 * 1024:
        raise OpError("This file is larger than 50 MB.")
    link = KnockLink(account=a, file=f, kind={"survey": "form", "dataset": "source", "deck": "deck"}[to], title=f.name.rsplit(".", 1)[0][:200], sha=f.blob.sha256, synced=timezone.now(), checked=timezone.now())
    try:
        data = sync.body_of(link)
        if to == "survey":
            r = k.send("kura/new/", f.name, data, sync.XLSX)
            # The questionnaire comes back in Kura's own form, beside the file it was made from.
            return bring_after(request, r, u, a, f)
        if to == "deck":
            r = k.send("hanns/new/", "deck.pptx", data, sync.PPTX, title=link.title)
            link.code, link.stamp, link.seen, link.title = r["code"], r["stamp"], r["stamp"], r["title"]
        else:
            link.code = re.sub(r"[^A-Za-z0-9]", "", str(d.get("code") or ""))[:20].upper()
            r = k.send(f"kura/{link.code}/dataset/", f.name, data, sync.XLSX)
            link.what, link.note = str(r["dataset"]), f"{r['rows']:,} rows sent to Kura. Choose it as the source of a pipeline in Data Studio."
    except KnockError as e:
        if e.data.get("issues"):
            return {"refused": str(e), "issues": e.data["issues"]}
        raise OpError(str(e)) from None
    except storage.StorageError as e:
        raise OpError(str(e)) from None
    link.save(force_insert=True)
    _forget_any()
    audit(request, "knock.link", f, kind=link.kind, code=link.code)
    return {"link": link_json(link, u)}


def bring_after(request, r, u, a, f):
    link = KnockLink(account=a, kind="form", code=r["code"], file=File(name="x.xlsx"))
    data, info = sync.fetch(Knock(a), link)
    folder = f.folder if f.folder.space != "chat" and access.can(access.folder_level(u, f.folder), "edit") else access.personal_root(u)
    link.file = store.create(u, folder, _name(r["title"], "questionnaire", "xlsx"), data, sync.XLSX, via="knock")
    link.sha, link.title, link.stamp, link.seen = link.file.blob.sha256, r["title"][:200], info["stamp"], info["stamp"]
    link.synced = link.checked = link.opened = timezone.now()
    link.note = f"A new survey with {r['questions']} questions was made in Kura."
    link.news = {"issues": r.get("issues") or []}
    link.save(force_insert=True)
    _forget_any()
    audit(request, "knock.link", link.file, kind="form", code=link.code)
    return {"link": link_json(link, u)}


# ------------------------------------------------------------------ one linked file
@api("GET", "POST")
def one(request, fid):
    """GET: how it stands (asked every few seconds by the page that has the file open).
    POST {"a": "push" | "pull" | "force" | "theirs" | "run" | "copy" | "versions" | "version" | "set" | "unlink"}"""
    u = request.fuser
    f = _file(u, fid)
    x = KnockLink.objects.select_related("file__blob__drive", "file__folder", "account__user").filter(file=f).first()
    if x is None:
        return {"link": None}
    now = timezone.now()
    if request.method == "GET":
        KnockLink.objects.filter(pk=x.pk).update(opened=now)
        if x.kind != "source" and not x.account.broken and (x.checked is None or (now - x.checked).total_seconds() > 10):
            _later(tasks.look, str(x.pk))
        return {"link": link_json(x, u)}
    d, a = _body(request), ""
    a = d.get("a")
    if a == "copy":                                              # anybody who can see it may work on a copy
        return _copy(u, x)
    if not access.can_change_file(u, f):
        raise OpError("You can only look at this file.")
    ops.guard(u)
    k = Knock(x.account)
    try:
        if a in ("push", "force"):
            if not sync.lock(x.pk):
                raise OpError("It is on its way already.")
            try:
                sync.push(x, force=a == "force")
            finally:
                sync.unlock(x.pk)
            audit(request, "knock.push", f, state=x.state)
        elif a in ("pull", "theirs"):
            if a == "pull" and not x.locked and x.file.blob.sha256 != x.sha:
                raise OpError("You have changes here that were not sent. Send them, or take the other side's.")
            sync.pull(x)
        elif a == "run":
            m = re.fullmatch(r"pipeline:(\d+)", x.what)
            if not m:
                raise OpError("This file does not come from a cleaning pipeline.")
            k(f"kura/{x.code}/run/", body={"pipeline": int(m.group(1))}, timeout=(8, 200))
            sync.pull(x)
        elif a == "versions":
            return {"versions": k(f"{'hanns' if x.kind == 'deck' else 'kura'}/{x.code}/versions/")["versions"]}
        elif a == "version":
            if x.kind == "deck":
                k(f"hanns/{x.code}/versions/", body={"id": int(d.get("id") or 0)})
                sync.pull(x)
            elif x.kind == "form":
                data, _i = k(f"kura/{x.code}/form/?version={int(d.get('id') or 0)}")
                sha = x.sha
                sync.write(x, data, f"Kura: version {int(d['id'])} brought back", u)
                x.sha, x.state, x.note = sha, "changed", f"This is version {int(d['id'])} again. Save it to Kura to use it."
                x.save()
        elif a == "set":
            for key in ("auto", "draft"):
                if key in d:
                    setattr(x, key, bool(d[key]))
            x.save(update_fields=["auto", "draft", "updated"])
        elif a == "unlink":
            x.delete()
            _forget_any()
            audit(request, "knock.unlink", f)
            return {"link": None}
        else:
            raise OpError("I do not know that.")
    except KnockError as e:
        raise OpError(str(e)) from None
    except storage.StorageError as e:
        raise OpError(str(e)) from None
    x = KnockLink.objects.select_related("file__blob", "file__folder", "account__user").get(pk=x.pk)
    return {"link": link_json(x, u)}


def _copy(u, x):
    """The live data as a spreadsheet of one's own."""
    from . import book
    f = x.file
    folder = f.folder if f.folder.space != "chat" and access.can(access.folder_level(u, f.folder), "edit") else access.personal_root(u)
    try:
        content = book.load(storage.read_bytes(f.blob))
        nf = store.new_office(u, folder, "sheet", f"{f.name.rsplit('.', 1)[0]} – copy {timezone.localdate():%d %b}", content)
    except (store.OfficeError, storage.StorageError) as e:
        raise OpError(str(e)) from None
    return {"file": file_json(nf, u), "url": store.editor_url(nf)}


def _later(task, *a):
    try:
        task.delay(*a)
    except Exception:                                            # noqa: BLE001 - no queue: the next minute's round does it
        pass


urlpatterns = [path("", page, name="knock"), path("api/settings/", settings_), path("api/connect/", connect), path("api/disconnect/", disconnect), path("api/things/", things),
               path("api/bring/", bring), path("api/send/", send), path("api/file/<str:fid>/", one),
               path("player/<str:sha>/", player), path("player/<str:sha>/<str:name>.js", library)]
