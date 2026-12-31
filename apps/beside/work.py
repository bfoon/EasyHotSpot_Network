"""What the person said yes to: a new version of the file (the old one stays in its history), or a new file beside it."""
from django.db import transaction
from django.utils import timezone

from apps.files import access, media, storage
from apps.files.models import File
from apps.files.services import ops

from . import make, mind
from .hands import Cant


def _folder(user, f):
    """New files go beside the old one; to the person's own files when they may not add there."""
    if f.kind != "plan" and f.folder_id and f.folder.space != "chat" and access.can(access.folder_level(user, f.folder), "edit"):
        return f.folder
    return access.personal_root(user)


def _look_new(f):
    if f.kind in ("image", "video", "pdf"):
        from apps.files.tasks import make_previews
        make_previews.delay(str(f.blob_id))


def apply(t, only, how):
    """how: "file" → a new version; "copy" → a new file. → {"file", "copy", "said"}"""
    f, user, b = t.talk.thing, t.talk.user, t.body
    todo = b.get("ops") or []
    good = [i for i, r in enumerate(b.get("res") or []) if r["ok"]]
    only = [i for i in good if only is None or i in only]
    if not only:
        raise Cant("Nothing is ticked.")
    ops.guard(user)
    if t.talk.plan_id:
        return _apply_plan(t, todo, set(only), only)
    f = File.objects.select_related("blob__drive", "folder").get(pk=f.pk)
    res, h = mind.trial(f, todo, b.get("track"), set(only))
    bad = [r for r in res if not r["ok"]]
    if f.blob.sha256 != t.sha:                                     # somebody worked on it meanwhile: only when the places are the same
        was = [(r["at"], r["before"]) for i in only for r in b["res"][i]["rows"]]
        if bad or was != [(r["at"], r["before"]) for r in res for r in r["rows"]]:
            raise Cant("The file has changed since I read it, and these places are not the same any more. Ask me again.")
    if len(bad) == len(res):
        raise Cant(bad[0]["why"])
    data = h.save()
    new_ext = getattr(h, "new_ext", None)
    if getattr(h, "makes_new", False):
        how = "copy"
    if how != "copy" and not access.can_write_file(user, f):
        raise Cant("You may only look at this file. Save the changes in a copy.")
    skipped = [{"say": r["say"], "why": r["why"]} for r in bad]
    if how == "copy":
        from apps.office.store import create
        base, _, ext = f.name.rpartition(".")
        base, ext = (base, new_ext or ext) if base else (f.name, new_ext or "")
        name = f"{base}{'' if new_ext else ' (Easy)'}" + (f".{ext}" if ext else "")
        nf = create(user, _folder(user, f), name, data, media.mime_of(name, "" if new_ext else f.mime), via="easy")
        _look_new(nf)
        t.keep(applied="copy", made=(b.get("made") or []) + [{"id": str(nf.pk), "name": nf.name}], picked=only)
        return {"file": nf, "copy": True, "skipped": skipped}
    with transaction.atomic():
        g = File.objects.select_for_update(of=("self",)).select_related("blob").get(pk=f.pk)
        if g.blob_id != f.blob_id:
            raise Cant("Somebody saved this file at the same moment. Try once more.")
        drive = storage.pick_drive(g.folder, len(data))
        storage.ensure_drive_dirs(drive)
        blob, _same = storage.store_bytes(drive, data, g.mime)
        before = g.version_no
        ops.new_version(g, blob, user, note="Easy: " + "; ".join(r["say"] for r in res if r["ok"])[:100])
        if g.version_no == before:
            raise Cant("The file is already like that.")
        t.before_no, t.after_no = before, g.version_no
        t.keep(applied="file", undone=False, picked=only)
    ops.event(user, "upload", g, bytes_=blob.size, via="easy")
    _look_new(g)
    return {"file": g, "copy": False, "skipped": skipped}


def _apply_plan(t, todo, some, only):
    """The same for a plan of the Planner: its tasks change in one go, and what was before is kept for “take it back”."""
    from apps.office.models import Plan

    from .hands.plan import PlanFile
    with transaction.atomic():
        plan = Plan.objects.select_for_update(of=("self",)).get(pk=t.talk.plan_id)
        f = PlanFile(plan, t.talk.user)
        same = f.blob.sha256 == t.sha
        res, h = mind.trial(f, todo, False, some)
        bad = [r for r in res if not r["ok"]]
        if not same:
            was = [(r["at"], r["before"]) for i in only for r in t.body["res"][i]["rows"]]
            if bad or was != [(r["at"], r["before"]) for r in res for r in r["rows"]]:
                raise Cant("The plan has changed since I read it. Ask me again.")
        if len(bad) == len(res):
            raise Cant(bad[0]["why"])
        back = h.write()
        t.keep(applied="file", undone=False, picked=only, back=back, after=PlanFile(plan, t.talk.user).blob.sha256)
    return {"file": f, "copy": False, "skipped": [{"say": r["say"], "why": r["why"]} for r in bad]}


def _undo_plan(t):
    from apps.office.models import Plan

    from .hands.plan import PlanFile
    with transaction.atomic():
        plan = Plan.objects.select_for_update(of=("self",)).get(pk=t.talk.plan_id)
        f = PlanFile(plan, t.talk.user)
        if f.blob.sha256 != t.body.get("after"):
            raise Cant("The plan was changed again after that. Change it back by hand.")
        f.hand().back(t.body["back"])
        t.keep(undone=True)
        t.sha = PlanFile(plan, t.talk.user).blob.sha256
        t.save(update_fields=["sha"])
    return f


def undo(t):
    """The version from before the change comes back (as a new version: nothing is lost)."""
    user = t.talk.user
    if t.body.get("applied") != "file" or t.body.get("undone"):
        raise Cant("There is nothing to take back.")
    ops.guard(user)
    if t.talk.plan_id:
        return _undo_plan(t)
    with transaction.atomic():
        f = File.objects.select_for_update().get(pk=t.talk.file_id)
        if not access.can_write_file(user, f):
            raise Cant("You may only look at this file.")
        if f.version_no != t.after_no:
            raise Cant("The file was changed again after that. Look into its details › Versions to go back.")
        v = f.versions.filter(no=t.before_no).first()
        if v is None:
            raise Cant("That version is not kept any more.")
        ops.restore_version(f, v, user)
        t.keep(undone=True)
    _look_new(f)
    return f


def save_new(t, i):
    """A new file Easy wrote, saved beside the one it is about."""
    b, user = t.body, t.talk.user
    try:
        n = (b.get("new") or [])[int(i)]
    except (IndexError, TypeError, ValueError):
        raise Cant("That file is gone.") from None
    from apps.office.store import create
    ops.guard(user)
    name, data, mime = make.build(n["kind"], n["name"], n["text"], user)
    f = create(user, _folder(user, t.talk.thing), name, data, mime, via="easy")
    _look_new(f)
    n["saved"] = str(f.pk)
    t.keep(made=(b.get("made") or []) + [{"id": str(f.pk), "name": f.name}])
    return f


def answer_as_file(t, kind):
    from apps.office.store import create
    if not t.body.get("answer"):
        raise Cant("There is no answer to save yet.")
    import re
    text = re.sub(r"\[\[([^\]]+)\]\]", r"(\1)", t.body["answer"])
    base = t.talk.thing.name.rsplit(".", 1)[0]
    name, data, mime = make.build(kind, f"{base} – {timezone.localdate():%d %b}", text, t.talk.user)
    return create(t.talk.user, _folder(t.talk.user, t.talk.thing), name, data, mime, via="easy")
