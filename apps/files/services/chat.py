"""Chat between the people who use the file server.

Better-than-messenger rules: attachments are the original files at full quality and any size (resumable, so a
dropped connection never starts a 2 GB video again); a file already on the server is sent instantly without being
uploaded or stored again; every attachment can be saved into your folders in one tap; messages are encrypted at
rest; replies, reactions, edits, delete-for-everyone, read receipts and "typing…" are all there.
"""
import datetime

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..access import can_chat, display_name
from ..models import ChatMember, Conversation, File, Folder, Message
from .ops import OpError, copy_file

REACTIONS = ["👍", "❤️", "😂", "😮", "😢", "🙏", "✅", "🔥"]
EDIT_MINUTES = 60 * 24


def _pair_key(a, b):
    x, y = sorted([str(a.pk), str(b.pk)])
    return f"{x}:{y}"


def direct(user, other):
    if other.pk == user.pk:
        raise OpError("Pick someone else.")
    if not can_chat(other):
        raise OpError(f"{display_name(other)} cannot use chat.")
    key = _pair_key(user, other)
    c = Conversation.objects.filter(kind="direct", pair_key=key).first()
    if c:
        ChatMember.objects.filter(conversation=c, user=user).update(left_at=None)
        return c
    return _create("direct", "", user, [other], pair_key=key)


def group(user, title, others):
    others = [o for o in others if o.pk != user.pk and can_chat(o)]
    if not others:
        raise OpError("Add at least one person.")
    return _create("group", (title or "").strip()[:80] or ", ".join(display_name(o) for o in others[:3]), user,
                   others)


def _create(kind, title, user, others, pair_key=""):
    with transaction.atomic():
        folder = Folder.objects.create(name=f"Chat · {title or 'direct'}"[:200], space="chat", icon="bi-chat-dots")
        c = Conversation.objects.create(kind=kind, title=title, folder=folder, created_by=user, pair_key=pair_key)
        ChatMember.objects.create(conversation=c, user=user, is_admin=True)
        for o in others:
            ChatMember.objects.get_or_create(conversation=c, user=o)
        if kind == "group":
            system(c, f"{display_name(user)} created the group")
    return c


def system(c, text):
    m = Message(conversation=c, kind="system")
    m.text = text
    m.save()
    Conversation.objects.filter(pk=c.pk).update(last_at=m.created)
    return m


def membership(user, c):
    return ChatMember.objects.filter(conversation=c, user=user, left_at=None).first()


def mine(user):
    return Conversation.objects.filter(members__user=user, members__left_at=None).distinct()


def send(user, c, text="", files=(), reply_to=None, client_id=""):
    """Send a message. `client_id` (made by the sender before sending) makes it safe to send again: a retry after
    a slow or lost answer returns the message already saved instead of making a second one."""
    client_id = "".join(ch for ch in str(client_id or "") if ch.isalnum() or ch in "-_")[:40]
    if client_id:
        same = Message.objects.filter(conversation=c, sender=user, client_id=client_id).first()
        if same:
            return same
    text = (text or "").strip()
    if len(text) > 20000:
        raise OpError("That message is too long.")
    if not text and not files:
        raise OpError("Nothing to send.")
    from apps.chat.models import Room
    if c.kind == "group" and Room.objects.filter(chat=c, quiet=True).exists() and not ChatMember.objects.filter(conversation=c, user=user, is_admin=True).exists():
        raise OpError("Only the admins of this group write here.")
    attach = []
    for f in files:
        if f.folder_id != c.folder_id:          # a file from your folders: shared into the chat, no new bytes
            f = copy_file(f, c.folder, user, owner=user)
        attach.append(f)
    from django.db import IntegrityError, transaction
    m = Message(conversation=c, sender=user, client_id=client_id,
                reply_to=reply_to if (reply_to and reply_to.conversation_id == c.pk) else None)
    m.text = text
    try:
        with transaction.atomic():
            m.save()
    except IntegrityError:                      # the same message arrived twice at the same moment
        return Message.objects.get(conversation=c, sender=user, client_id=client_id)
    if attach:
        m.files.set(attach)
    Conversation.objects.filter(pk=c.pk).update(last_at=m.created)
    ChatMember.objects.filter(conversation=c, user=user).update(last_read=m.created)
    if c.kind == "direct":                      # a direct chat someone "deleted" comes back when you write
        ChatMember.objects.filter(conversation=c).exclude(user=user).update(left_at=None)
    cache.delete(f"ehs:files:typing:{c.pk}:{user.pk}")
    return m


def edit(user, m, text):
    if m.sender_id != user.pk or m.deleted or m.kind != "text":
        raise OpError("You can only edit your own messages.")
    if timezone.now() - m.created > datetime.timedelta(minutes=EDIT_MINUTES):
        raise OpError("Messages can be edited for 24 hours.")
    text = (text or "").strip()
    if not text and not m.files.exists():
        raise OpError("A message cannot be empty.")
    m.text, m.edited_at = text, timezone.now()
    m.save(update_fields=["text_enc", "edited_at", "updated"])
    return m


def delete(user, m):
    c = m.conversation
    me = membership(user, c)
    if m.sender_id != user.pk and not (me and me.is_admin and c.kind == "group"):
        raise OpError("You can only delete your own messages.")
    from .ops import trash_file
    for f in m.files.all():
        if f.folder_id == c.folder_id:
            trash_file(f, user)
    m.text, m.deleted, m.reactions = "", True, {}
    m.save(update_fields=["text_enc", "deleted", "reactions", "updated"])
    return m


def react(user, m, emoji, free=False):
    """free: any emoji, from the phone app"""
    emoji = str(emoji or "")
    if emoji not in REACTIONS and not (free and 0 < len(emoji) <= 8 and not any(ch.isalnum() or ch.isspace() or ch in "<>&\"'" for ch in emoji)):
        raise OpError("Unknown reaction.")
    r = dict(m.reactions or {})
    uid = str(user.pk)
    who = set(r.get(emoji, []))
    who.symmetric_difference_update({uid})
    for e in list(r):                           # one reaction per person, like everyone expects
        if e != emoji and uid in r[e]:
            r[e] = [x for x in r[e] if x != uid]
    r[emoji] = sorted(who)
    m.reactions = {k: v for k, v in r.items() if v}
    m.save(update_fields=["reactions", "updated"])
    return m


def read(user, c, at=None):
    at = at or timezone.now()
    ChatMember.objects.filter(conversation=c, user=user).update(last_read=at)
    from apps.chat.signals import told_read
    told_read(user, c, at)


def typing(user, c):
    cache.set(f"ehs:files:typing:{c.pk}:{user.pk}", display_name(user), 7)
    from apps.chat import line
    from apps.chat.signals import members
    line.ring([x for x in members(c.pk) if x != user.pk], k="t", c=str(c.pk), u=user.pk)


def typing_now(user, c):
    out = []
    for mem in c.members.filter(left_at=None).exclude(user=user).select_related("user"):
        n = cache.get(f"ehs:files:typing:{c.pk}:{mem.user_id}")
        if n:
            out.append(n)
    return out


def unread(user, c, me=None):
    me = me or membership(user, c)
    if not me:
        return 0
    return c.messages.filter(created__gt=me.last_read, deleted=False).exclude(sender=user).count()


def add_members(user, c, users):
    me = membership(user, c)
    if c.kind != "group" or not (me and me.is_admin):
        raise OpError("Only a group's admins can add people.")
    for u in users:
        if not can_chat(u):
            continue
        cm, made = ChatMember.objects.get_or_create(conversation=c, user=u)
        if not made and cm.left_at:
            cm.left_at = None
            cm.save(update_fields=["left_at"])
        system(c, f"{display_name(user)} added {display_name(u)}")


def remove_member(user, c, u):
    me = membership(user, c)
    if c.kind != "group" or not (u.pk == user.pk or (me and me.is_admin)):
        raise OpError("Only a group's admins can remove people.")
    ChatMember.objects.filter(conversation=c, user=u).update(left_at=timezone.now(), is_admin=False)
    system(c, f"{display_name(u)} left" if u.pk == user.pk else f"{display_name(user)} removed {display_name(u)}")
    if not c.members.filter(left_at=None, is_admin=True).exists():
        nxt = c.members.filter(left_at=None).order_by("created").first()
        if nxt:
            ChatMember.objects.filter(pk=nxt.pk).update(is_admin=True)


def title_for(user, c):
    if c.kind == "group":
        return c.title or "Group"
    other = c.members.exclude(user=user).select_related("user").first()
    return display_name(other.user) if other else "Just you"


def conversation_json(user, c):
    me = membership(user, c)
    last = c.messages.order_by("-created").select_related("sender").first()
    others = [m.user for m in c.members.filter(left_at=None).exclude(user=user).select_related("user")]
    preview = ""
    if last:
        if last.deleted:
            preview = "Message deleted"
        else:
            t = last.text
            n = last.files.count()
            preview = t[:120] if t else (f"📎 {n} file{'s' if n != 1 else ''}" if n else "")
            if c.kind == "group" and last.sender_id and last.kind == "text":
                preview = f"{'You' if last.sender_id == user.pk else display_name(last.sender)}: {preview}"
    return {"id": str(c.pk), "kind": c.kind, "title": title_for(user, c), "last_at": c.last_at.isoformat(),
            "preview": preview, "unread": unread(user, c, me), "muted": bool(me and me.muted),
            "pinned": bool(me and me.pinned), "admin": bool(me and me.is_admin),
            "people": [{"id": u.pk, "name": display_name(u)} for u in others],
            "folder": str(c.folder_id) if c.folder_id else None}


def message_json(user, m, files_cache=None):
    from .ops import file_json
    reply = None
    if m.reply_to_id and m.reply_to:
        r = m.reply_to
        reply = {"id": str(r.pk), "sender": display_name(r.sender) if r.sender_id else "",
                 "text": "Message deleted" if r.deleted else (r.text[:140] or (f"📎 {r.files.count()} file(s)"))}
    return {"id": str(m.pk), "client_id": m.client_id, "kind": m.kind, "at": m.created.isoformat(), "sender_id": m.sender_id,
            "sender": display_name(m.sender) if m.sender_id else "", "mine": m.sender_id == user.pk,
            "text": "" if m.deleted else m.text, "deleted": m.deleted,
            "edited": m.edited_at.isoformat() if m.edited_at else None, "reply": reply,
            "reactions": {k: len(v) for k, v in (m.reactions or {}).items()},
            "my_reaction": next((k for k, v in (m.reactions or {}).items() if str(user.pk) in v), None),
            "files": [] if m.deleted else [file_json(f, None, "view") for f in m.files.select_related("blob", "owner")]}


def seen_by(user, c, m):
    """Who has read up to this message (for ✓✓)."""
    return [display_name(cm.user) for cm in c.members.filter(left_at=None, last_read__gte=m.created)
            .exclude(user=m.sender).select_related("user")]


def media_of(c, kind=""):
    qs = File.objects.filter(messages__conversation=c, trashed_at=None).distinct().order_by("-created")
    if kind == "media":
        qs = qs.filter(kind__in=("image", "video"))
    elif kind == "docs":
        qs = qs.exclude(kind__in=("image", "video"))
    return qs


def search(user, c, q, limit=50):
    q = (q or "").lower().strip()
    if not q:
        return []
    out = []
    for m in c.messages.filter(deleted=False, kind="text").order_by("-created")[:3000]:
        if q in m.text.lower() or m.files.filter(name__icontains=q).exists():
            out.append(m)
            if len(out) >= limit:
                break
    return out


def people_q(user, q):
    from ..access import people
    return [u for u in people(user, q) if can_chat(u)]


def peek(user):
    """For every page of the box (the chime, the badge on Chat): the newest message someone else sent this person in a
    chat they did not mute, and how many are unread."""
    m = (Message.objects.filter(conversation__members__user=user, conversation__members__left_at=None,
                                conversation__members__muted=False, deleted=False)
         .exclude(sender=user).select_related("sender", "conversation").order_by("-created").first())
    out = {"unread": unread_total(user), "last": "", "chat": "", "title": "", "sender": "", "text": ""}
    if m is not None:
        out.update(last=m.created.isoformat(), chat=str(m.conversation_id), title=title_for(user, m.conversation),
                   sender=display_name(m.sender), text=(m.text[:120] or "📎 file"))
    return out


def unread_total(user):
    total = 0
    for cm in ChatMember.objects.filter(user=user, left_at=None, muted=False).select_related("conversation"):
        total += Message.objects.filter(Q(conversation=cm.conversation_id) & Q(created__gt=cm.last_read) &
                                        Q(deleted=False)).exclude(sender=user).count()
    return total
