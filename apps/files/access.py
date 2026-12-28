"""Who may do what. Every API call goes through here; nothing else decides.

Levels: view < edit < manage.
  * your own "My files" (and everything in it): manage
  * a team folder or any folder shared with you: the level you were given, inherited by everything inside
  * a single file shared with you: view or edit on that file only
  * a chat's attachment folder: members may view and add; only the sender may remove a file
  * administrators manage team folders and drives; they open other people's private files only when the
    "Administrators may open everyone's files" setting is on.
"""
from django.contrib.auth import get_user_model
from django.db.models import Q

from apps.core.models import role_of

from .models import RANK, File, FileAccess, FilesSettings, Folder, FolderAccess, Member


def is_admin(user):
    return bool(user and user.is_authenticated and role_of(user) in ("admin", "superadmin"))


def member(user):
    return Member.objects.filter(user=user).first() if user and user.is_authenticated else None


def can_use(user):
    """May this person use the file server at all?"""
    if not (user and user.is_authenticated and user.is_active):
        return False
    if is_admin(user):
        return True
    m = member(user)
    return bool(m and m.enabled)


def can_chat(user):
    if not FilesSettings.get().chat_enabled or not can_use(user):
        return False
    m = member(user)
    return is_admin(user) if m is None else m.can_chat


def chain(folder):
    """The folder and every folder above it, nearest first."""
    out, f, seen = [], folder, set()
    while f is not None and f.pk not in seen:
        seen.add(f.pk)
        out.append(f)
        f = f.parent
    return out


def top(folder):
    return chain(folder)[-1]


def folder_level(user, folder, _cache=None):
    if not can_use(user):
        return None
    c = chain(folder)
    root = c[-1]
    best = 0
    if root.space == "personal":
        if root.owner_id == user.id:
            return "manage"
        if is_admin(user) and FilesSettings.get().admins_see_all:
            best = RANK["manage"]
    elif root.space == "team":
        if is_admin(user):
            return "manage"
    elif root.space == "chat":
        conv = getattr(root, "conversation", None)
        if conv and conv.members.filter(user=user, left_at__isnull=True).exists():
            best = RANK["edit"]
    ids = [f.pk for f in c]
    for lv in FolderAccess.objects.filter(folder_id__in=ids, user=user).values_list("level", flat=True):
        best = max(best, RANK[lv])
    return {0: None, 1: "view", 2: "edit", 3: "manage"}[best]


def file_level(user, f):
    lv = folder_level(user, f.folder)
    fa = FileAccess.objects.filter(file=f, user=user).values_list("level", flat=True).first()
    return lv if RANK[lv] >= RANK[fa] else fa


def can(level, need):
    return RANK[level] >= RANK[need]


def can_change_file(user, f, level=None):
    """Rename, move, delete: edit on the file — and in a chat, only the person who sent it."""
    level = level if level is not None else file_level(user, f)
    if not can(level, "edit"):
        return False
    root = top(f.folder)
    return root.space != "chat" or f.owner_id == user.id


def can_write_file(user, f, level=None):
    """Change what is in it: as above, but a file that is live from Kura is read-only for everybody."""
    from apps.knock.hooks import locked
    return can_change_file(user, f, level) and not locked(f)


def personal_root(user):
    root = Folder.objects.filter(parent=None, space="personal", owner=user).order_by("created").first()
    if root is None:
        root = Folder.objects.create(name="My files", space="personal", owner=user, icon="bi-person")
    return root


def team_roots(user):
    qs = Folder.objects.filter(parent=None, space="team", trashed_at=None)
    if is_admin(user):
        return qs
    return qs.filter(access__user=user).distinct()


def shared_with(user):
    """Folders and files other people shared with this person (not their own, not team tops)."""
    folders = Folder.objects.filter(access__user=user, trashed_at=None).exclude(parent=None, space="team") \
        .exclude(owner=user).distinct()
    files = File.objects.filter(access__user=user, trashed_at=None).select_related("folder").distinct()
    return folders, files


def visible_folder_ids(user):
    """Every folder this person can open (for search, recent, photos). Walks the trees once."""
    roots = [personal_root(user)] + list(team_roots(user))
    sf, _ = shared_with(user)
    roots += list(sf)
    roots += list(Folder.objects.filter(parent=None, space="chat", conversation__members__user=user,
                                        conversation__members__left_at=None))
    if is_admin(user) and FilesSettings.get().admins_see_all:
        roots += list(Folder.objects.filter(parent=None, space="personal"))
    ids, todo = set(), [r.pk for r in roots]
    while todo:
        new = [i for i in todo if i not in ids]
        ids.update(new)
        todo = list(Folder.objects.filter(parent_id__in=new, trashed_at=None).values_list("pk", flat=True))
    return ids


def visible_files(user, include_chat=False):
    ids = visible_folder_ids(user)
    q = Q(folder_id__in=ids) | Q(access__user=user)
    qs = File.objects.filter(q, trashed_at=None).distinct()
    if not include_chat:
        qs = qs.exclude(folder__space="chat")      # sub-folders carry their top folder's space
    return qs


def people(user, q=""):
    """Who this person can share with or chat to: everyone who may use the file server."""
    U = get_user_model()
    qs = U.objects.filter(is_active=True).filter(
        Q(files_member__enabled=True) | Q(is_superuser=True) | Q(profile__role__in=("admin", "superadmin"))
    ).exclude(pk=user.pk).distinct()
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    return qs.order_by("first_name", "username")


def display_name(u):
    if u is None:
        return "Someone"
    full = f"{u.first_name} {u.last_name}".strip()
    return full or u.username


def quota_bytes(user):
    if is_admin(user):
        m = member(user)
        if not m or m.quota_gb is None:
            return 0
    m = member(user)
    gb = m.quota_gb if (m and m.quota_gb is not None) else FilesSettings.get().default_quota_gb
    return gb * 1024 ** 3


def used_bytes(user):
    from django.db.models import Sum
    return File.objects.filter(owner=user, trashed_at=None).aggregate(s=Sum("size"))["s"] or 0   # chat files count too
