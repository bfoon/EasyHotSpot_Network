"""Keeping a file and its other half the same."""
import io
import json
import logging

from django.db import transaction
from django.utils import timezone

from apps.files import storage
from apps.files.models import File, FileVersion
from apps.files.services import ops

from .client import Knock, KnockError
from .models import KnockLink

log = logging.getLogger("ehs.knock")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def ext_of(f):
    return f.name.rsplit(".", 1)[-1].lower()


# ------------------------------------------------------------------ the file here
def write(link, data, note, user):
    """New content from over there. Refreshes within an hour are one step in the history, not one each."""
    with transaction.atomic():
        f = File.objects.select_for_update().select_related("blob", "folder").get(pk=link.file_id)
        drive = storage.pick_drive(f.folder, len(data))
        storage.ensure_drive_dirs(drive)
        blob, _same = storage.store_bytes(drive, data, f.mime)
        last = f.versions.first()
        now = timezone.now()
        if link.kind == "data" and last and last.no == f.version_no and last.note.startswith("Kura:") and (now - last.created).total_seconds() < 3600 and last.no > 1 and last.blob_id != blob.pk:
            old = last.blob
            FileVersion.objects.filter(pk=last.pk).update(blob=blob, size=blob.size, updated=now, note=note[:120])
            f.blob, f.size, f.updated = blob, blob.size, now
            f.save(update_fields=["blob", "size", "updated"])
            storage.drop_ref(old)
        else:
            ops.new_version(f, blob, user, note=note, live=True)
        link.sha = blob.sha256
    link.file = f
    return f


def _rows(data):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True)
    ws = wb["Data"] if "Data" in wb.sheetnames else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [str(h or "") for h in next(it, ())]
    rows = [r for r in it]
    wb.close()
    return head, rows


def whats_new(old, new):
    """→ {"new", "changed", "gone", "cells": [the changed and new cells, to light up]}"""
    from apps.office.xl import col_name
    try:
        (h1, a), (h2, b) = _rows(old), _rows(new)
    except Exception:                                            # noqa: BLE001 - nice to know, never needed
        return {}
    key = next((k for k in ("_submission_id", "_uuid", "_row_number") if k in h1 and k in h2), None)
    if key is None:                                              # a pipeline's result has no numbers: whole rows are compared
        from collections import Counter
        both = [c for c in h2 if c in h1]
        cut = lambda h, rows: [tuple(r[h.index(c)] for c in both) for r in rows]      # noqa: E731
        ra, rb = cut(h1, a), cut(h2, b)
        left, fresh = Counter(map(repr, ra)), []
        for n, r in enumerate(rb):
            if left[repr(r)] > 0:
                left[repr(r)] -= 1
            else:
                fresh.append(n)
        gone = sum(left.values())
        changed = min(gone, len(fresh)) if len(a) == len(b) else 0
        light = lambda n: [f"{col_name(h2.index(c))}{n + 2}" for k, c in enumerate(both) if not changed or n >= len(ra) or ra[n][k] != rb[n][k]]      # noqa: E731
        return {"new": len(fresh) - changed, "changed": changed, "gone": gone - changed, "cells": [x for n in fresh[:60] for x in light(n)][:400],
                "columns": [c for c in h2 if c not in h1][:20], "less": [c for c in h1 if c not in h2][:20]}
    i, j = h1.index(key), h2.index(key)
    was = {r[i]: dict(zip(h1, r)) for r in a}
    out, cells, seen = {"new": 0, "changed": 0, "gone": 0}, [], set()
    for n, r in enumerate(b, 2):
        k = r[j]
        seen.add(k)
        o = was.get(k)
        if o is None:
            out["new"] += 1
            if len(cells) < 400:
                cells += [f"{col_name(c)}{n}" for c, v in enumerate(r) if v is not None][:60]
        else:
            d = [c for c, v in enumerate(r) if o.get(h2[c]) != v and h2[c] != "_row_number"]
            if d:
                out["changed"] += 1
                if len(cells) < 400:
                    cells += [f"{col_name(c)}{n}" for c in d]
    out["gone"] = sum(1 for k in was if k not in seen)
    out["cells"] = cells[:400]
    out["columns"], out["less"] = [c for c in h2 if c not in h1][:20], [c for c in h1 if c not in h2][:20]
    return out


def news_words(n):
    bits = [f"{n[k]:,} {w}" for k, w in (("new", "new"), ("changed", "changed"), ("gone", "gone")) if n.get(k)]
    if n.get("columns"):
        bits.append(f"new columns: {', '.join(n['columns'][:4])}")
    if n.get("less"):
        bits.append(f"columns taken out: {', '.join(n['less'][:4])}")
    return ", ".join(bits)


# ------------------------------------------------------------------ from over there
def fetch(k, link):
    """→ (the bytes for the file here, info)"""
    if link.kind == "data":
        return k(f"kura/{link.code}/data/?what={link.what}", timeout=(8, 240))
    if link.kind == "form":
        return k(f"kura/{link.code}/form/", timeout=(8, 90))
    data, info = k(f"hanns/{link.code}/", timeout=(8, 240))
    if ext_of(link.file) == "ehslides":
        from apps.office.deck import import_deck
        from apps.office.store import dump
        from apps.office.views import clean
        data = dump(clean("slides", import_deck(data, "pptx")))
    return data, info


def pull(link):
    k, user = Knock(link.account), link.account.user
    data, info = fetch(k, link)
    news = {}
    if link.kind == "data":
        try:
            news = whats_new(storage.read_bytes(link.file.blob), data) if link.file.size < 6_000_000 else {}
        except storage.StorageError:
            pass
        note = "Kura: " + (news_words(news) or f"{info.get('rows', 0):,} rows")
    elif link.kind == "form":
        note = f"Kura: version {info.get('version') or 'draft'}"
    else:
        note = "Hanns: changed there"
    write(link, data, note, user)
    link.stamp = link.seen = str(info.get("stamp") or "")
    link.version = int(info.get("version") or 0)
    link.title = str(info.get("title") or link.title)[:200]
    if info.get("pipeline"):
        link.label = f"Cleaned by “{info['pipeline']}”"[:200]
    link.state, link.note, link.news, link.synced = "ok", "", news, timezone.now()
    link.save()
    return link


def check(account, links):
    """One question for all links of an account; what moved is fetched."""
    k, now = Knock(account), timezone.now()
    ask = [x for x in links if x.kind != "source"]
    if not ask:
        return
    ids = [x.pk for x in ask]
    try:
        st = k("stamps/", body={"links": [{"id": str(x.pk), "kind": x.kind, "code": x.code, "what": x.what} for x in ask]})["stamps"]
    except KnockError as e:
        KnockLink.objects.filter(pk__in=ids).update(checked=now)
        KnockLink.objects.filter(pk__in=ids, state="ok").update(state="error", note=str(e)[:400])
        return
    for x in ask:
        x.refresh_from_db()
        s = st.get(str(x.pk)) or {}
        x.checked = now
        if s.get("missing"):
            x.state, x.note = "gone", (s.get("error") or "It is no longer there.")[:400]
            x.save()
            continue
        x.seen = str(s.get("stamp") or "")
        if x.state in ("error", "gone"):
            x.state, x.note = ("ok" if x.kind == "data" or x.file.blob.sha256 == x.sha else "changed"), ""
        x.save()
        if not x.seen or x.seen == x.stamp:
            continue
        mine = x.kind != "data" and x.file.blob.sha256 != x.sha
        if mine:
            x.state, x.note = "conflict", f"It was changed here and in {'Hanns' if x.kind == 'deck' else 'Kura'}."
            x.save()
            continue
        try:
            pull(x)
        except (KnockError, storage.StorageError, ops.OpError) as e:
            KnockLink.objects.filter(pk=x.pk).update(state="error", note=str(e)[:400])


# ------------------------------------------------------------------ to over there
def body_of(link):
    """The bytes to send."""
    data = storage.read_bytes(link.file.blob)
    if link.kind == "deck" and ext_of(link.file) == "ehslides":
        from apps.office.deck import to_pptx
        return to_pptx(json.loads(data or b"{}"), link.title)
    return data


def slide_prints(data):
    """One fingerprint for each slide of a .pptx: what is in it, its pictures, its notes."""
    import hashlib
    import posixpath
    import re
    import zipfile
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())

        def rels(part):
            p = f"{posixpath.dirname(part)}/_rels/{posixpath.basename(part)}.rels"
            return re.findall(rb"<Relationship\b[^>]*>", z.read(p)) if p in names else []

        def of(tag, name):
            m = re.search(name + rb'="([^"]*)"', tag)
            return m.group(1).decode() if m else ""
        ids = {of(t, rb"Id"): of(t, rb"Target") for t in rels("ppt/presentation.xml")}
        for rid in re.findall(rb'<p:sldId\b[^>]*r:id="([^"]+)"', z.read("ppt/presentation.xml")):
            part = posixpath.normpath("ppt/" + ids[rid.decode()].removeprefix("/ppt/"))
            h = hashlib.sha256(z.read(part))
            for t in sorted(rels(part), key=lambda t: of(t, rb"Id")):
                to = posixpath.normpath(posixpath.join("ppt/slides", of(t, rb"Target")))
                h.update(of(t, rb"Id").encode())
                if to in names and ("/media/" in to or "/notesSlides/" in to or "/charts/" in to):
                    h.update(hashlib.sha256(z.read(to)).digest())
            out.append(h.hexdigest())
    return out


def untouched(link, data):
    """For each slide that goes over: which slide it was when both sides were the same, or None if somebody changed it.
    A .pptx cannot hold everything a Hanns slide can, so slides nobody touched are left alone there."""
    v = FileVersion.objects.select_related("blob__drive").filter(file=link.file, blob__sha256=link.sha).first()
    if v is None:
        return None
    try:
        old = storage.read_bytes(v.blob)
        if ext_of(link.file) == "ehslides":
            from apps.office.deck import to_pptx
            old = to_pptx(json.loads(old or b"{}"), link.title)
        was, left = slide_prints(old), {}
        for i, p in enumerate(was):
            left.setdefault(p, []).append(i)
        return [left[p].pop(0) if left.get(p) else None for p in slide_prints(data)]
    except Exception:                                            # noqa: BLE001 - then Hanns compares by itself
        log.info("slides could not be compared", exc_info=True)
        return None


def diff_words(d):
    bits = [f"{len(d[k])} question{'s' * (len(d[k]) != 1)} {w}" for k, w in (("added", "added"), ("changed", "changed"), ("removed", "taken out")) if d.get(k)]
    return ", ".join(bits) or ("new order" if d.get("moved") else "")


def push(link, force=False):
    """Send the file. → the link; its state says how it went (never raises for a refusal)."""
    if link.locked:
        raise KnockError("Answers go only from Kura to the box.")
    k, sha, f = Knock(link.account), link.file.blob.sha256, link.file
    KnockLink.objects.filter(pk=link.pk).update(state="busy", note="")
    try:
        data = body_of(link)
        if link.kind == "form":
            r = k.send(f"kura/{link.code}/form/", "form.xlsx", data, XLSX, base=link.stamp, force="1" if force else "", mode="draft" if link.draft else "")
            link.version = r["version"]
            words = diff_words(r["diff"])
            link.note = (f"Saved in Kura as version {r['version']}" if r["made"] else "Saved in Kura as a draft" if link.draft else f"Kura has this already (version {r['version']})") + (f": {words}." if words else ".")
            if r["made"] and r.get("state") == "draft":
                link.note += " The survey is not open for answers yet; open it in Kura when you are ready."
            link.news = {"issues": r.get("issues") or [], "diff": r["diff"]}
        elif link.kind == "deck":
            r = k.send(f"hanns/{link.code}/", "deck.pptx", data, PPTX, base=link.stamp, force="1" if force else "", keep="" if (keep := untouched(link, data)) is None else json.dumps(keep))
            link.note = f"Sent to Hanns: {r['imported']} slide{'s' * (r['imported'] != 1)} changed, {r['kept']} kept as they were."
            link.news = {"warnings": r.get("warnings") or []}
        else:
            r = k.send(f"kura/{link.code}/dataset/", f.name, data, XLSX, dataset=link.what)
            link.what = str(r["dataset"])
            runs = r.get("runs") or []
            link.note = f"{r['rows']:,} rows sent to Kura" + (": " + "; ".join(f"“{x['pipeline']}” ran again" if "rows" in x else f"“{x['pipeline']}” stopped: {x['error']}" for x in runs) if runs else "") + "."
            link.news = {"runs": runs}
        link.stamp = link.seen = str(r.get("stamp") or "")
        link.sha, link.state, link.synced = sha, "ok", timezone.now()
        link.note = link.note[:400]
    except KnockError as e:
        link.state = "conflict" if e.data.get("conflict") else "problem" if e.status == 422 else "gone" if e.data.get("missing") else "changed" if e.data.get("live") else "error"
        link.note, link.news = str(e)[:400], {"issues": e.data.get("issues") or []}
    except storage.StorageError as e:
        link.state, link.note = "error", str(e)[:400]
    now = File.objects.select_related("blob").get(pk=f.pk)
    if link.state == "ok" and now.blob.sha256 != sha:             # typed on while it was on its way
        link.state = "changed"
    link.save(update_fields=["version", "note", "news", "what", "stamp", "seen", "sha", "state", "synced", "updated"])
    if link.state == "ok" and link.kind in ("form", "deck"):
        FileVersion.objects.filter(file=f, no=now.version_no, blob__sha256=sha).update(note=(f"Kura: version {link.version}" if link.kind == "form" and not link.draft else "Kura: draft" if link.kind == "form" else "Hanns: sent"))
    return link


def lock(link_id, seconds=300):
    from django.core.cache import cache
    return cache.add(f"knock:lock:{link_id}", 1, seconds)


def unlock(link_id):
    from django.core.cache import cache
    cache.delete(f"knock:lock:{link_id}")
