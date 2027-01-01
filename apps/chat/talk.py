"""What EHS Chat does with conversations. Sending, editing and groups themselves are apps/files/services/chat.py."""
import base64
import datetime
import math
import re
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from apps.files import access, storage
from apps.files.access import display_name
from apps.files.models import ChatMember, Conversation, File, Message
from apps.files.services import chat as base
from apps.files.services import ops
from apps.files.services.ops import OpError

from . import line
from .models import Call, Glance, Later, Mark, Me, Moment, More, Room, Seat, Star, _close
from .signals import members

KINDS = ("voice", "ink", "place", "sticker", "seal", "card", "once")
CARDS = ("poll", "list", "event", "osusu", "split")
STICKERS = ("happy", "sleepy", "think", "worried")
VANISH = (0, 3600, 86400, 604800, 7776000)
ONCE_MOST = 4 << 20


def me(u):
    return Me.objects.get_or_create(user=u)[0]


def room(c):
    return Room.objects.get_or_create(chat=c)[0]


def seat(u, c):
    return Seat.objects.get_or_create(chat=c, user=u)[0]


def when(v, soonest=None, latest=400):
    """A moment in time the phone sent, in ISO."""
    try:
        t = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise OpError("That is not a date.") from None
    t = t if timezone.is_aware(t) else timezone.make_aware(t)
    now = timezone.now()
    if soonest is not None and t < now + datetime.timedelta(seconds=soonest):
        raise OpError("That time has passed.")
    if t > now + datetime.timedelta(days=latest):
        raise OpError("That is too far away.")
    return t


def words(v, n):
    return " ".join(str(v or "").split())[:n]


def num(v, a, b):
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise OpError("That is not a number.") from None
    if not math.isfinite(v) or not a <= v <= b:
        raise OpError("That number does not fit.")
    return v


# ─────────────────────────────── what a message can be ───────────────────────────────
def clean(u, c, d):
    """What the phone sent along, checked → (kind, data, the words other programs show)"""
    k = d.get("k")
    if k not in KINDS:
        raise OpError("This box does not know that kind of message yet.")
    if k == "voice":
        p = [int(num(x, 0, 99)) for x in (d.get("peaks") or [])[:64]]
        return k, {"dur": round(num(d.get("dur"), 0, 7200), 1), "peaks": p}, ""
    if k == "ink":
        s = d.get("lines")
        if not isinstance(s, list) or not 0 < len(s) <= 400 or sum(len(x.get("p", ())) for x in s if isinstance(x, dict)) > 24000:
            raise OpError("That drawing is too large.")
        out = [{"c": x["c"] if re.fullmatch(r"#[0-9a-f]{6}", str(x.get("c"))) else "#000000", "w": num(x.get("w"), .5, 40), "p": [round(num(v, -50, 90000)) for v in x["p"]]} for x in s if isinstance(x, dict) and isinstance(x.get("p"), list)]
        return k, {"lines": out, "w": int(num(d.get("w"), 50, 2000)), "h": int(num(d.get("h"), 50, 3000))}, "✏️ A drawing"
    if k == "place":
        from apps.pocket.looks import place
        la, lo = num(d.get("la"), -90, 90), num(d.get("lo"), -180, 180)
        name = words(d.get("name"), 80) or place(la, lo) or "A place"
        return k, {"la": round(la, 6), "lo": round(lo, 6), "name": name, "near": int(num(d.get("near") or 0, 0, 1e6))}, f"📍 {name}\nhttps://www.openstreetmap.org/?mlat={la:.5f}&mlon={lo:.5f}#map=16/{la:.5f}/{lo:.5f}"
    if k == "sticker":
        if d.get("s") not in STICKERS:
            raise OpError("There is no such sticker.")
        return k, {"s": d["s"], "say": words(d.get("say"), 40)}, words(d.get("say"), 40) or {"happy": "😊", "sleepy": "😴", "think": "🤔", "worried": "😟"}[d["s"]]
    if k == "seal":
        iv, ct = str(d.get("iv") or ""), str(d.get("ct") or "")
        if not re.fullmatch(r"[A-Za-z0-9+/=]{16,24}", iv) or not re.fullmatch(r"[A-Za-z0-9+/=]{8,90000}", ct):
            raise OpError("That was not complete.")
        return k, {"iv": iv, "ct": ct}, "🔒 Sealed. Open it in EHS Chat with the secret word."
    if k == "once":
        return k, {"what": "voice" if d.get("what") == "voice" else "photo", "mime": d["mime"] if d.get("mime") in ("image/jpeg", "image/webp", "audio/webm", "audio/mp4") else "image/jpeg", "dur": round(num(d.get("dur") or 0, 0, 600), 1)}, "① To see once, in EHS Chat"
    return card(u, c, d)


def card(u, c, d):
    t = d.get("t")
    title = words(d.get("title"), 120)
    if t not in CARDS or not title:
        raise OpError("Give it a title.")
    who = members(c.pk)
    out = {"t": t, "title": title}
    if t == "poll":
        o = [words(x, 80) for x in (d.get("opts") or [])[:12]]
        o = [x for i, x in enumerate(o) if x and x not in o[:i]]
        if len(o) < 2:
            raise OpError("A question needs two answers or more.")
        out.update(opts=o, many=bool(d.get("many")))
        said = f"📊 {title}\n" + "\n".join("• " + x for x in o)
    elif t == "list":
        o = [words(x, 120) for x in (d.get("items") or [])[:100]]
        out.update(items=[{"i": secrets.token_hex(3), "t": x} for x in o if x])
        said = f"☑️ {title}\n" + "\n".join("• " + x["t"] for x in out["items"])
    elif t == "event":
        at = when(d.get("at"), 0)
        out.update(at=at.isoformat(), place=words(d.get("place"), 120))
        said = f"📅 {title}, {timezone.localtime(at):%a %d %b, %H:%M}" + (f", {out['place']}" if out["place"] else "")
    elif t == "osusu":
        order = [int(x) for x in (d.get("order") or [])[:60] if str(x).isdigit()]
        if len(order) < 2 or len(set(order)) != len(order) or any(x not in who for x in order):
            raise OpError("Choose at least two people of this chat.")
        every = d.get("every") if d.get("every") in ("day", "week", "two", "month") else "week"
        out.update(order=order, amount=num(d.get("amount"), .01, 1e12), money=words(d.get("money"), 6) or "D", every=every, start=when(d.get("start")).isoformat())
        said = f"🤝 Osusu: {title}, {out['money']}{out['amount']:,.0f} each {dict(day='day', week='week', two='two weeks', month='month')[every]}, {len(order)} people"
    else:
        ids = [int(x) for x in (d.get("who") or [])[:100] if str(x).isdigit()]
        if not ids or any(x not in who for x in ids):
            raise OpError("Choose who shares it.")
        out.update(who=sorted(set(ids)), total=num(d.get("total"), .01, 1e12), money=words(d.get("money"), 6) or "D", paid=u.pk)
        said = f"🧾 {title}: {out['money']}{out['total']:,.2f} for {len(out['who'])}"
    return "card", out, said


def voice(u, c, f):
    """A voice from any phone, in the one form that every phone and browser plays."""
    ff = shutil.which("ffmpeg")
    if not ff or f.size > 60 << 20:
        return f
    with tempfile.TemporaryDirectory() as t:
        a, b = Path(t, "a"), Path(t, "b.m4a")
        a.write_bytes(storage.read_bytes(f.blob))
        try:
            r = subprocess.run([ff, "-v", "error", "-nostdin", "-y", "-i", str(a), "-vn", "-ac", "1", "-ar", "44100", "-c:a", "aac", "-b:a", "40k", "-movflags", "+faststart", str(b)], capture_output=True, timeout=90)
        except subprocess.TimeoutExpired:
            return f
        if r.returncode or not b.exists():
            return f
        from apps.office.store import create
        n = create(u, c.folder, f"Voice {timezone.localtime():%Y-%m-%d %H.%M.%S}.m4a", b.read_bytes(), "audio/mp4", via="chat")
    ops.purge_file(f)
    return n


def send(u, c, text="", files=(), reply=None, cid="", more=None, silent=False, forwarded=False, at=()):
    """→ the message. Everything about it is there before anybody's phone hears of it."""
    same = Message.objects.filter(conversation=c, sender=u, client_id=cid).first() if cid else None
    if same:
        return same
    k, data, said = clean(u, c, more) if more else ("", {}, "")
    text = str(text or "").strip()
    once = ""
    if k == "voice":
        if len(files) != 1:
            raise OpError("The voice did not arrive.")
        files = [voice(u, c, files[0])]
        said = "" if text else "🎤 Voice message"
    elif k == "once":
        raw = str(more.get("raw") or "")
        try:
            n = len(base64.b64decode(raw, validate=True))
        except ValueError:
            n = 0
        if not 100 < n <= ONCE_MOST:
            raise OpError("That is too large to send for one look." if n else "The picture did not arrive.")
        once = _close(raw)
    at = [int(x) for x in list(at or ())[:50] if str(x).isdigit()]
    if at:
        data = {**data, "at": [x for x in at if x in members(c.pk)]}
    with transaction.atomic():
        m = base.send(u, c, text or said, files, reply, client_id=cid)
        if k or silent or forwarded or at:
            x = More.objects.get_or_create(message=m)[0]
            x.kind, x.silent, x.forwarded, x.once_enc, x.data = k, bool(silent), bool(forwarded), once, {**data, **({"own": 1} if text and k else {})}
            x.save()
    return m


def forward(u, m, chats):
    x = getattr(m, "more", None)
    if m.deleted or (x and x.kind in ("once", "seal", "card")):
        raise OpError("This one stays in its chat.")
    out = []
    for c in chats:
        with transaction.atomic():
            n = base.send(u, c, m.text, list(m.files.all()))
            y = More.objects.get_or_create(message=n)[0]
            y.forwarded = True
            if x and x.kind:
                y.kind, y.data = x.kind, {a: b for a, b in x.data.items() if a != "at"}
            y.save()
        out.append(n)
    return out


# ─────────────────────────────── for the phone ───────────────────────────────
def _file(f):
    b = f.blob
    return {"id": str(f.pk), "n": f.name, "s": f.size, "k": f.kind, "m": f.mime, "w": f.width or 0, "h": f.height or 0, "d": round(f.duration or 0, 1), "t": bool(b and b.preview == "yes"), "held": bool(b and (b.meta or {}).get("malware"))}


def _about(m):
    """One line about a message, for the list and for an answer to it."""
    if m.deleted:
        return "Message deleted"
    x = getattr(m, "more", None)
    k = x.kind if x else ""
    if k == "voice":
        return f"🎤 {int(x.data.get('dur', 0)) // 60}:{int(x.data.get('dur', 0)) % 60:02d}"
    if k == "seal":
        return "🔒 Sealed"
    if k == "sticker":
        return f"Easy {m.text}"
    t = m.text.split("\n")[0][:160]
    if t:
        return t
    f = m.files.first()
    n = m.files.count()
    return "" if not f else f"{dict(image='📷 Photo', video='🎬 Video', audio='🎵 Sound').get(f.kind, '📄 ' + f.name)}" + (f" and {n - 1} more" if n > 1 else "")


SELECT = ("sender", "more", "reply_to", "reply_to__sender", "reply_to__more")


def say(u, ms):
    ids = [m.pk for m in ms]
    stars = set(Star.objects.filter(user=u, message__in=ids).values_list("message_id", flat=True))
    marks = {}
    for k in Mark.objects.filter(message__in=ids).order_by("at"):
        marks.setdefault(k.message_id, []).append([k.user_id, k.key, k.val])
    out = []
    for m in ms:
        x = getattr(m, "more", None)
        d = {"id": str(m.pk), "cid": m.client_id, "at": m.created.isoformat(), "up": m.updated.isoformat(), "by": m.sender_id or 0, "k": m.kind, "text": "" if m.deleted else m.text}
        if m.deleted:
            d["del"] = 1
        if m.edited_at:
            d["ed"] = 1
        if m.pinned:
            d["pin"] = 1
        if m.pk in stars:
            d["star"] = 1
        if m.reactions:
            d["re"] = m.reactions
        if m.reply_to_id and m.reply_to:
            r = m.reply_to
            d["rp"] = {"id": str(r.pk), "by": r.sender_id or 0, "text": _about(r)}
        if not m.deleted:
            f = [_file(f) for f in m.files.all()]
            if f:
                d["fl"] = f
            if x:
                d["mo"] = {"k": x.kind, **x.data}
                if x.kind in ("voice", "once"):
                    d["mo"]["seen"] = x.opened
                if x.kind == "once":
                    d["mo"]["gone"] = not x.once_enc
                if x.silent:
                    d["hush"] = 1
                if x.forwarded:
                    d["fw"] = 1
        if x and x.ends:
            d["ends"] = x.ends.isoformat()
        if m.pk in marks:
            d["marks"] = marks[m.pk]
        out.append(d)
    return out


def chat_json(u, c, mem=None, other=None):
    mem = mem or base.membership(u, c)
    r, s = Room.objects.filter(chat=c).first(), Seat.objects.filter(chat=c, user=u).first()
    q = c.messages.select_related("more", "sender")
    if s and s.cleared:
        q = q.filter(created__gt=s.cleared)
    last = q.order_by("-created").first()
    un = q.filter(created__gt=mem.last_read, deleted=False).exclude(sender=u).exclude(kind="system").count() if mem else 0
    everyone = list(c.members.filter(left_at=None).select_related("user"))
    call = Call.objects.filter(chat=c, ended=None, kind__in=("voice", "video"), created__gt=timezone.now() - datetime.timedelta(hours=6)).first()
    still = bool(mem and mem.muted) or bool(s and s.still and s.still > timezone.now())
    return {"id": str(c.pk), "kind": c.kind, "title": base.title_for(u, c), "at": (last.created if last else c.last_at).isoformat(), "last": _about(last) if last else "", "lastby": (last.sender_id or 0) if last else 0, "lastid": str(last.pk) if last else "", "lastsys": bool(last and last.kind == "system"), "un": un,
            "muted": still, "pinned": bool(mem and mem.pinned), "aside": bool(s and s.aside), "wall": s.wall if s else "", "admin": bool(mem and mem.is_admin), "read": mem.last_read.isoformat() if mem else "", "people": [[x.user_id, x.is_admin] for x in everyone], "folder": str(c.folder_id or ""),
            "about": r.about if r else "", "sign": r.sign if r else "", "vanish": r.vanish if r else 0, "quiet": bool(r and r.quiet), "seal": r.seal if r else "", "call": call_json(call) if call else None}


def reads(u, c):
    """{person: until where they read}, of those who let others see it; only for who lets others see it too."""
    if not me(u).receipts:
        return {}
    no = set(Me.objects.filter(receipts=False).values_list("user_id", flat=True))
    return {x.user_id: x.last_read.isoformat() for x in c.members.filter(left_at=None).exclude(user=u) if x.user_id not in no}


def person(w, m=None, u=None):
    now = timezone.now()
    on = m and m.doing and (not m.until or m.until > now)
    from apps.files.api import _person
    p = _person(w)
    return {"id": w.pk, "name": display_name(w), "user": w.username, "title": p.get("title") or "", "about": m.about if m else "", "doing": m.doing if on else "", "sign": m.sign if on else "", "until": m.until.isoformat() if on and m.until else "",
            "photo": str(m.photo_id) if m and m.photo_id else "", "seen": m.seen.isoformat() if m and m.shown and m.seen else "", "got": m.got.isoformat() if m and m.got else ""}


def everybody(u):
    mes = {m.user_id: m for m in Me.objects.all()}
    known = {p.pk: p for p in base.people_q(u, "")}
    # somebody who left the box still has a name in the old chats
    from django.contrib.auth import get_user_model
    old = ChatMember.objects.filter(conversation__in=base.mine(u)).exclude(user__in=[*known, u.pk]).values_list("user_id", flat=True).distinct()
    out = [person(p, mes.get(p.pk)) for p in known.values()]
    return out + [{**person(p, mes.get(p.pk)), "off": True} for p in get_user_model().objects.filter(pk__in=list(old))]


# ─────────────────────────────── cards ───────────────────────────────
def turn(d, now=None):
    """Osusu: which round it is now (0 …), and the day each round is paid out."""
    start = timezone.localtime(datetime.datetime.fromisoformat(d["start"])).date()
    days = []
    for i in range(len(d["order"])):
        if d["every"] == "month":
            y, m = divmod(start.month - 1 + i, 12)
            for day in (start.day, 30, 29, 28):
                try:
                    days.append(datetime.date(start.year + y, m + 1, day))
                    break
                except ValueError:
                    continue
        else:
            days.append(start + datetime.timedelta(days=i * {"day": 1, "week": 7, "two": 14}[d["every"]]))
    today = timezone.localdate(now)
    return next((i for i, x in enumerate(days) if x >= today), len(days)), days


def mark(u, m, p):
    x = getattr(m, "more", None)
    if not x or x.kind != "card" or m.deleted:
        raise OpError("That is not a card.")
    with transaction.atomic():
        x = More.objects.select_for_update().get(pk=x.pk)
        d, key = x.data, str(p.get("key") or "")[:40]
        off = bool(p.get("off"))

        def put(who, k, val="1"):
            if off:
                Mark.objects.filter(message=m, user_id=who, key=k).delete()
            else:
                Mark.objects.update_or_create(message=m, user_id=who, key=k, defaults={"val": val, "by": u})
        if d["t"] == "poll":
            if not key.isdigit() or int(key) >= len(d["opts"]):
                raise OpError("There is no such answer.")
            if not d["many"] and not off:
                Mark.objects.filter(message=m, user=u).exclude(key=key).delete()
            put(u.pk, key)
        elif d["t"] == "event":
            if key not in ("yes", "maybe", "no"):
                raise OpError("Say yes, maybe or no.")
            put(u.pk, "come", key)
        elif d["t"] == "list":
            if p.get("add"):
                t = words(p["add"], 120)
                if t and len(d["items"]) < 200:
                    d["items"].append({"i": secrets.token_hex(3), "t": t})
                    x.data = d
                    x.save(update_fields=["data_enc"])
            elif p.get("drop"):
                d["items"] = [i for i in d["items"] if i["i"] != key]
                x.data = d
                x.save(update_fields=["data_enc"])
                Mark.objects.filter(message=m, key=key).delete()
            else:
                if not any(i["i"] == key for i in d["items"]):
                    raise OpError("That line is gone.")
                Mark.objects.filter(message=m, key=key).delete()
                put(u.pk, key)
        elif d["t"] == "osusu":                            # who gets the pot this round, or who made the card, says that the money came
            r, _, who = key.partition(":")
            if not r.isdigit() or int(r) >= len(d["order"]) or not who.isdigit() or int(who) not in d["order"]:
                raise OpError("That was not complete.")
            if u.pk not in (d["order"][int(r)], m.sender_id):
                raise OpError("Who gets the money this time says that it came.")
            put(int(who), r)
        else:
            if u.pk != d["paid"]:
                raise OpError("Who paid says that the money came back.")
            if not key.isdigit() or int(key) not in d["who"]:
                raise OpError("That was not complete.")
            put(int(key), "paid")
        m.save(update_fields=["updated"])
    return m


# ─────────────────────────────── calls ───────────────────────────────
def call_json(k):
    return {"id": str(k.pk), "c": str(k.chat_id), "by": k.by_id or 0, "kind": k.kind, "here": k.here, "joined": k.joined, "declined": k.declined, "at": k.created.isoformat(), "began": k.began.isoformat() if k.began else "", "ended": k.ended.isoformat() if k.ended else ""}


def call(u, c, kind):
    who = members(c.pk)
    if kind != "air" and len(who) > 12:
        raise OpError("A call has room for twelve people.")
    with transaction.atomic():
        Conversation.objects.select_for_update().get(pk=c.pk)
        k = Call.objects.filter(chat=c, ended=None, kind="air" if kind == "air" else kind, created__gt=timezone.now() - datetime.timedelta(hours=6)).first()
        if k:
            return join(u, k)
        k = Call.objects.create(chat=c, by=u, kind=kind, here=[u.pk], joined=[u.pk])
    line.room(k.pk, who)
    line.ring([x for x in who if x != u.pk], k="c", call=call_json(k), title=base.title_for(u, c) if c.kind == "group" else display_name(u))
    return k


def _put(u, pk, f):
    with transaction.atomic():
        k = Call.objects.select_for_update().get(pk=pk)
        f(k)
        k.save()
    who = members(k.chat_id)
    line.ring(who, k="cu", call=call_json(k))
    if k.ended:
        line.room(k.pk)
    return k


def join(u, k):
    def f(k):
        if k.ended:
            raise OpError("That call is over.")
        k.here = [*[x for x in k.here if x != u.pk], u.pk]
        k.joined = [*[x for x in k.joined if x != u.pk], u.pk]
        k.began = k.began or (timezone.now() if len(k.here) > 1 else None)
    line.room(k.pk, members(k.chat_id))
    return _put(u, k.pk, f)


def leave(u, k, no=False):
    done = []

    def f(k):
        if k.ended:
            return
        k.here = [x for x in k.here if x != u.pk]
        if no and u.pk not in k.declined:
            k.declined = [*k.declined, u.pk]
        others = [x for x in members(k.chat_id) if x != k.by_id]
        if (not k.here if k.kind == "air" else len(k.here) < 2 and (k.began or not k.here)) or (no and all(x in k.declined for x in others)):
            k.ended = timezone.now()
            done.append(1)
    k = _put(u, k.pk, f)
    if done:
        over(k)
    return k


def over(k):
    """The call's line in the chat."""
    if k.kind == "air" or not k.by:
        return
    what = "Video call" if k.kind == "video" else "Voice call"
    s = int((k.ended - k.began).total_seconds()) if k.began else 0
    with transaction.atomic():
        m = Message(conversation=k.chat, sender=k.by, kind="call")
        m.text = f"📞 {what}, {s // 60}:{s % 60:02d}" if k.began else f"📞 {what}, nobody answered"
        m.save()
        x = More.objects.get_or_create(message=m)[0]
        x.kind, x.data = "call", {"kind": k.kind, "s": s, "who": k.joined}
        x.save()
        Conversation.objects.filter(pk=k.chat_id).update(last_at=m.created)
        ChatMember.objects.filter(conversation=k.chat_id, user__in=k.joined).update(last_read=m.created)


# ─────────────────────────────── moments ───────────────────────────────
def may_see(m, uid):
    return m.user_id == uid or (uid not in m.never and (not m.only or uid in m.only))


def moments(u):
    got = {}
    seen = {g.moment_id: g.sign for g in Glance.objects.filter(user=u, moment__ends__gt=timezone.now())}
    for m in Moment.objects.filter(ends__gt=timezone.now()).select_related("user", "file", "file__blob").prefetch_related("glances"):
        if not may_see(m, u.pk) or (m.kind != "text" and (m.file_id is None or m.file.trashed_at)):
            continue
        d = {"id": str(m.pk), "kind": m.kind, "at": m.created.isoformat(), "ends": m.ends.isoformat(), "seen": m.pk in seen or m.user_id == u.pk, "sign": seen.get(m.pk, ""), **m.data}
        if m.file_id:
            d["f"] = _file(m.file)
        if m.user_id == u.pk:
            d["who"] = [[g.user_id, g.sign, g.at.isoformat()] for g in m.glances.all()]
        got.setdefault(m.user_id, []).append(d)
    return [{"u": k, "rows": v} for k, v in got.items()]


def around(u):
    """Everybody whose phones hear about a moment of this person."""
    return [p.pk for p in base.people_q(u, "")]


# ─────────────────────────────── what a phone shows while the app is closed ───────────────────────────────
def news(u, since):
    now, out = timezone.now(), []
    Me.objects.filter(pk=me(u).pk).update(got=now)
    still = set(Seat.objects.filter(user=u, still__gt=now).values_list("chat_id", flat=True))
    q = Message.objects.filter(conversation__members__user=u, conversation__members__left_at=None, created__gt=since, deleted=False).exclude(sender=u).exclude(kind="system")
    mems = {x.conversation_id: x for x in ChatMember.objects.filter(user=u, left_at=None)}
    for m in q.select_related("more", "sender", "conversation").order_by("created")[:60]:
        mem, x = mems.get(m.conversation_id), getattr(m, "more", None)
        if mem is None or m.created <= mem.last_read:
            continue
        named = bool(x and u.pk in (x.data.get("at") or ()))
        if (mem.muted or m.conversation_id in still) and not named:
            continue
        group = m.conversation.kind == "group"
        out.append({"id": str(m.pk), "c": str(m.conversation_id), "title": base.title_for(u, m.conversation), "who": display_name(m.sender), "text": (f"{display_name(m.sender)}: " if group else "") + _about(m), "at": m.created.isoformat(), "hush": bool(x and x.silent), "by": m.sender_id or 0})
    for r in Later.objects.filter(user=u, done__gt=since).exclude(message=None).select_related("message__more", "message__sender"):
        out.append({"id": "r" + str(r.pk), "c": str(r.chat_id), "title": "You wanted to be reminded", "who": "", "text": r.note or _about(r.message), "at": r.done.isoformat(), "hush": False, "by": 0})
    return {"now": now.isoformat(), "rows": out, "un": base.unread_total(u)}


# ─────────────────────────────── every minute ───────────────────────────────
def minute():
    now = timezone.now()
    for x in Later.objects.filter(done=None, at__lte=now).select_related("user", "chat", "message")[:200]:
        if not Later.objects.filter(pk=x.pk, done=None).update(done=now):
            continue
        if x.message_id:
            line.ring([x.user_id], k="news")
            continue
        try:
            if not access.can_chat(x.user) or not base.membership(x.user, x.chat):
                raise OpError("You are not in that chat any more.")
            d = x.data
            reply = Message.objects.filter(pk=d["reply"]).first() if d.get("reply") else None
            files = [f for f in File.objects.filter(pk__in=d.get("files") or [], trashed_at=None) if access.file_level(x.user, f)]
            send(x.user, x.chat, d.get("text"), files, reply, cid=f"later-{x.pk.hex[:24]}", more=d.get("more"), silent=d.get("silent"))
            x.delete()
        except Exception as e:                             # noqa: BLE001 — said to its writer, the others go on
            Later.objects.filter(pk=x.pk).update(note=f"Not sent: {e}"[:200])
            line.ring([x.user_id], k="later")
    for x in More.objects.filter(ends__lte=now).select_related("message", "message__sender", "message__conversation")[:500]:
        m = x.message
        for f in m.files.all():
            if f.folder_id == m.conversation.folder_id:
                ops.trash_file(f, m.sender)
        c = m.conversation_id
        m.delete()
        line.ring(members(c), k="m", c=str(c), m=str(x.message_id), new=False, by=0)
    for m in Moment.objects.filter(ends__lte=now):         # the words go; a picture stays in its owner's own folder
        m.delete()
    for x in More.objects.filter(kind="card", told=False, message__created__gt=now - datetime.timedelta(days=400)).select_related("message", "message__conversation"):
        d = x.data
        if d.get("t") != "event":
            More.objects.filter(pk=x.pk).update(told=True)
            continue
        at = datetime.datetime.fromisoformat(d["at"])
        if at - datetime.timedelta(hours=1) > now or x.message.deleted:
            continue
        More.objects.filter(pk=x.pk).update(told=True)
        if at > now:
            for k in Mark.objects.filter(message=x.message, key="come", val__in=("yes", "maybe")):
                Later.objects.create(user_id=k.user_id, chat=x.message.conversation, message=x.message, at=now, done=timezone.now(), note=f"{d['title']} at {timezone.localtime(at):%H:%M}"[:200])
                line.ring([k.user_id], k="news")
    for k in Call.objects.filter(ended=None):              # nobody took it, or a phone lost its way
        age = (now - k.created).total_seconds()
        if (not k.began and age > 75) or age > 6 * 3600 or (k.kind == "air" and age > 3600):
            k = _put(None, k.pk, lambda k: setattr(k, "ended", k.ended or timezone.now()))
            over(k)
    Later.objects.filter(done__lt=now - datetime.timedelta(days=7)).delete()

