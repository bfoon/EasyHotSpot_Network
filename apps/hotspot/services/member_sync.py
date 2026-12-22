"""Members the routers have: brought in, kept right, and logged in — whichever copy of them a login meets.

Why members on TapTap K could not get on (22 Dec 2026)
-----------------------------------------------------
A TapTap member reaches the box in more than one way, and the box looked at them one by one:

* **Codes in the way.** "Bring in" took every hotspot user of the router as a voucher — members too, and TapTap's
  standby copies ("TapTap member njatteh (twin)", switched off on the router while the box answers). The RADIUS
  answer looked for a voucher first, so a member met that copy: switched off, or used up by the router's way of
  counting — refused, and the login page came back. A login now goes to the member whenever the name is a
  member's (resolve()), and every code that is really a member becomes the member (adopt()).
* **Members the box never had.** Members TapTap put straight on the router (ida, bfoon1, …) or only as standby
  copies were nowhere on the box. Every ten minutes the box now reads the router's members and brings in the ones it
  lacks, with their password, plan and time (pull()), and TapTap then sends each its exact state.
* **Two passwords.** A member's copy on the router and the box's own can differ when one of them missed TapTap's
  last change. The router's is kept beside the box's for a day (``ros_extra.alt``) and either lets the member in;
  TapTap is asked for the right one at once, and its answer replaces both.
* **TapTap in charge.** Members the box brought in, members with two passwords and members it refused lately are
  listed in the TapTap Link heartbeat (``mfx``): TapTap sends each member's full state — password, plan, time, on
  or off — within a check-in (TapTap core/ehs_members.py).
* **IP bindings.** The router's bypassed, blocked and regular bindings are brought in too (Hotspot › IP bindings):
  the box keeps a record of each, named from its comment and tied to the member it names.
"""
import contextlib
import hashlib
import logging
import re
import time

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from ..models import Member, Voucher

log = logging.getLogger("ehs.hotspot")
TWIN = re.compile(r"\((?:twin|copy|standby)\)\s*$", re.I)
ALT_DAYS = 1
REFRESH = "members:refresh"            # [pk, …] members TapTap is asked to send in full, newest first
REFRESH_ASKED = "members:refresh:asked:{}"
REFRESH_MAX = 30
PULL_EVERY = 600
PULL_KEY = "members:pull:{}"
USER_FIELDS = "name,password,profile,comment,disabled,limit-uptime,uptime,bytes-in,bytes-out,mac-address"
BIND_FIELDS = "mac-address,address,to-address,type,comment,disabled,server"


# ───────────────────────────────────────────── who a login is
def member_like(v):
    """Is this code really a TapTap member (TapTap's comment, a member plan, or the router's copy of one)?"""
    from apps.taptap.align import MEMBER_COMMENT, MEMBER_PROFILE
    if v is None:
        return False
    texts = [v.note or "", (v.ros_extra or {}).get("router_comment") or ""]
    if any(MEMBER_COMMENT.match(t.strip()) for t in texts if t):
        return True
    return bool(v.plan_id and MEMBER_PROFILE.match((v.plan.name or "").strip()))


def is_twin(text):
    return bool(TWIN.search(text or ""))


def resolve(name, v=None):
    """('member', m) | ('voucher', v) | (None, None) — who a login with this name is.

    A member wins whenever the name is a member's and the code of that name is a member's copy or cannot be used; a
    code that is really a member becomes the member right here (the next login finds the member)."""
    name = (name or "").strip()
    m = Member.objects.select_related("plan").filter(username__iexact=name).first() if name else None
    if m is not None and (v is None or member_like(v) or not v.is_usable()):
        if v is not None and member_like(v) and not v.removed_at:
            with contextlib.suppress(Exception):
                adopt_one(v)                          # its copy: kept, ended and hidden — the member's login now
        return "member", m
    if v is not None and m is None and member_like(v):
        with contextlib.suppress(Exception):
            return "member", adopt_one(v)
    if v is not None:
        return "voucher", v
    return None, None


# ───────────────────────────────────────────── codes that are members
def adopt_one(v, mt=None):
    """A code that is really a member: the member (made from it once; the code is kept, ended and hidden)."""
    from apps.taptap.align import voucher_to_member
    twin = is_twin(v.note) or is_twin((v.ros_extra or {}).get("router_comment"))
    was_new = not Member.objects.filter(username__iexact=v.code).exists()
    m = voucher_to_member(v)
    if was_new or twin:
        changed = []
        if twin and not m.active and (was_new or is_twin(m.note)):   # off on the router only because the box answers
            m.active = True
            changed.append("active")
        if was_new:
            x = dict(m.ros_extra or {})
            x["brought_in"] = {"at": int(time.time()), "from": "code", "router": str(mt.pk) if mt else ""}
            m.ros_extra = x
            changed.append("ros_extra")
        if changed:
            Member.objects.filter(pk=m.pk).update(**{k: getattr(m, k) for k in changed})
        ask_taptap(m)
    return m


def adopt(limit=500):
    """Every live code that is really a member (any source: TapTap, a router's users brought in), and members an
    older version made from a router's switched-off standby copy (switched off here too). → how many."""
    n = 0
    plans = [p.pk for p in _member_plans()]
    qs = (Voucher.objects.filter(removed_at__isnull=True).select_related("plan")
          .filter(Q(note__istartswith="TapTap member") | Q(ros_extra__router_comment__istartswith="TapTap member")
                  | Q(plan_id__in=plans)))
    for v in qs[:limit]:
        if member_like(v):
            with contextlib.suppress(Exception):
                adopt_one(v)
                n += 1
    for m in Member.objects.filter(active=False, note__iregex=r"\((twin|copy|standby)\)\s*$")[:500]:
        Member.objects.filter(pk=m.pk).update(active=True)
        ask_taptap(m)
        n += 1
    return n


def _member_plans():
    from apps.taptap.align import MEMBER_PROFILE

    from ..models import Plan
    return [p for p in Plan.objects.all().only("pk", "name") if MEMBER_PROFILE.match((p.name or "").strip())]


# ───────────────────────────────────────────── a second password, for a day
def alt_password(m, now=None):
    a = (m.ros_extra or {}).get("alt") or {}
    if not a.get("enc") or (now or time.time()) > a.get("until", 0):
        return None
    from apps.devices.models import decrypt
    return decrypt(a["enc"]) or None


def keep_alt(m, pw, where):
    """The router's copy has another password than the box's: either works for a day, and TapTap is asked."""
    from apps.devices.models import decrypt, encrypt
    x = dict(m.ros_extra or {})
    a = x.get("alt") or {}
    if a.get("enc") and decrypt(a["enc"]) == pw:
        return False
    x["alt"] = {"enc": encrypt(pw), "until": int(time.time()) + ALT_DAYS * 86400, "from": where[:60]}
    Member.objects.filter(pk=m.pk).update(ros_extra=x)
    m.ros_extra = x
    ask_taptap(m)
    return True


def drop_alt(m):
    x = dict(m.ros_extra or {})
    if x.pop("alt", None) is not None:
        m.ros_extra = x
        return True
    return False


def passwords(m):
    """Every password that lets this member in now: the box's, and the router copy's for a day."""
    out = [p for p in (m.clear_password(), alt_password(m)) if p]
    return list(dict.fromkeys(out))


# ───────────────────────────────────────────── TapTap is asked
def ask_taptap(m):
    if not m or not m.pk:
        return
    items = [x for x in (cache.get(REFRESH) or []) if x != str(m.pk)]
    cache.set(REFRESH, [str(m.pk)] + items[:REFRESH_MAX * 4], 6 * 3600)
    cache.delete(REFRESH_ASKED.format(m.pk))


def refresh_wanted(limit=REFRESH_MAX):
    """mfx for the heartbeat: members TapTap should send in full. Each listed for ten minutes at most, then left out
    for an hour (a name TapTap does not know never holds the others up)."""
    now = time.time()
    pks = list(cache.get(REFRESH) or [])
    if not pks:
        return []
    names = dict(Member.objects.filter(pk__in=pks).values_list("pk", "username"))
    out, keep = [], []
    for pk in pks:
        name = names.get(_uuid(pk))
        if not name or "," in name:
            continue
        key = REFRESH_ASKED.format(pk)
        first = cache.get(key)
        if first is None:
            cache.set(key, now, 3600)
            first = now
        keep.append(pk)
        if now - float(first) <= 600 and len(out) < limit:
            out.append(name)
    cache.set(REFRESH, keep[:REFRESH_MAX * 4], 6 * 3600)
    return out


def _uuid(pk):
    import uuid
    try:
        return uuid.UUID(str(pk))
    except ValueError:
        return pk


def taptap_wrote(m, attrs):
    """TapTap sent this member (apps/taptap/align.apply_member): its word replaces the router copy's password."""
    if attrs.get("password"):
        drop_alt(m)
    with contextlib.suppress(Exception):
        items = [x for x in (cache.get(REFRESH) or []) if x != str(m.pk)]
        cache.set(REFRESH, items, 6 * 3600)


# ───────────────────────────────────────────── the router's members and bindings
def _row_member(row):
    from apps.taptap.align import MEMBER_COMMENT, MEMBER_PROFILE
    return bool(MEMBER_COMMENT.match((row.get("comment") or "").strip())
                or MEMBER_PROFILE.match((row.get("profile") or "").strip()))


def _left(row):
    """Seconds left the router's way (limit − used), None for no limit."""
    from apps.taptap.ros.values import parse_duration
    lim = parse_duration(row.get("limit-uptime") or "") or 0
    if not lim:
        return None
    return max(0, lim - (parse_duration(row.get("uptime") or "") or 0))


def _plan_for(mt, profile, profiles):
    from apps.mikrotik.services.takeover import _plan_for as take_plan
    row = next((p for p in profiles if p.get("name") == profile), {"name": profile})
    plan, _made = take_plan(row, [], mt)
    return plan


def from_router_row(mt, row, profiles, report):
    """One member on the router → the box's member (new, or kept right). Never changes what TapTap sent: only fills
    in a member the box lacks, learns a password, and asks TapTap for the truth."""
    from apps.taptap.align import member_name
    name = (row.get("name") or "").strip()
    if not name or len(name) > 60:
        return None
    comment = row.get("comment") or ""
    twin = is_twin(comment)
    pw = row.get("password") or ""
    m = Member.objects.select_related("plan").filter(username__iexact=name).first()
    if m is None:
        v = Voucher.objects.select_related("plan").filter(code__iexact=name, removed_at__isnull=True).first()
        if v is not None and member_like(v):
            m = adopt_one(v, mt)
            report["converted"] += 1
    if m is None:
        left = _left(row)
        m = Member(username=name, plan=_plan_for(mt, row.get("profile") or "default", profiles), note=comment[:200],
                   active=twin or str(row.get("disabled", "false")).lower() not in ("true", "yes"),
                   expires_at=None if left is None else timezone.now() + timezone.timedelta(seconds=left),
                   full_name=member_name({}, TWIN.sub("", comment).strip())[:120],
                   ros_extra={"brought_in": {"at": int(time.time()), "from": "router", "router": str(mt.pk),
                                             "copy": "standby" if twin else "own"}})
        m.set_password(pw or name)
        m.save()
        report["members_new"] += 1
        ask_taptap(m)
        return m
    if not pw:
        return m
    clear = m.clear_password()
    if clear is None:                                 # an older member: the router's copy may be its password
        key = f"members:pull:tried:{m.pk}:{hashlib.sha1(pw.encode()).hexdigest()[:10]}"
        if cache.add(key, 1, 30 * 86400):
            if m.check_password(pw):
                m.learn_password(pw)
                report["learnt"] += 1
            elif keep_alt(m, pw, f"router {mt.name}"):
                report["two_passwords"] += 1
    elif clear != pw and keep_alt(m, pw, f"router {mt.name}"):
        report["two_passwords"] += 1
    if twin and not m.active and is_twin(m.note):
        Member.objects.filter(pk=m.pk).update(active=True)
        report["switched_on"] += 1
    return m


def bindings_from(mt, rows, report):
    """The router's IP bindings: a record on the box for each (no end: as on the router), named from its comment and
    tied to the member it names."""
    from ..models import IpBinding
    from .bindings import new_code, norm_mac, origin
    have = set(IpBinding.objects.filter(router=mt).values_list("ros_id", flat=True))
    macs = {b.mac.upper(): b for b in IpBinding.objects.filter(router=mt).exclude(mac="")}
    names = {m.username.lower(): m.username for m in Member.objects.only("username")}
    full = {(m.full_name or "").strip().lower(): m.username for m in Member.objects.exclude(full_name="").only("username", "full_name")}
    for r in rows:
        kind = r.get("type") or "regular"
        rid = str(r.get("id") or r.get(".id") or "")
        try:
            mac = norm_mac(r.get("mac-address") or "") if r.get("mac-address") else ""
        except Exception:
            mac = ""
        if kind not in ("bypassed", "blocked", "regular") or (rid and rid in have) or (mac and mac in macs):
            continue
        comment = (r.get("comment") or "").strip()
        bare = TWIN.sub("", comment).strip().lower()
        member = names.get(bare) or full.get(bare) or ""
        IpBinding.objects.create(
            router=mt, code=new_code(), name=(comment or mac or r.get("address") or "")[:80], mac=mac,
            address=r.get("address") or "", to_address=r.get("to-address") or "", server=r.get("server") or "all",
            kind=kind, source="taptap" if origin(comment) == "taptap" else "router", ros_id=rid,
            state="paused" if str(r.get("disabled", "false")).lower() in ("true", "yes") else "on",
            applied_at=timezone.now(), note=(f"member:{member}" if member else "brought in from the router")[:200])
        report["bindings_new"] += 1
        if member:
            report["bindings_members"] += 1


def pull(mt, conn=None, force=False):
    """Read the router's members and IP bindings and bring them in (every ten minutes from the poll). → report."""
    from apps.mikrotik.services import routeros
    if force:
        cache.set(PULL_KEY.format(mt.pk), 1, PULL_EVERY)
    elif not cache.add(PULL_KEY.format(mt.pk), 1, PULL_EVERY):
        return None
    report = {"at": timezone.now().isoformat(), "members": 0, "members_new": 0, "converted": 0, "learnt": 0,
              "two_passwords": 0, "switched_on": 0, "bindings": 0, "bindings_new": 0, "bindings_members": 0}
    with (contextlib.nullcontext(conn) if conn is not None else routeros.api(mt, timeout=60)) as c:
        got = routeros.read_menus(c, ["/ip/hotspot/user", "/ip/hotspot/user/profile", "/ip/hotspot/ip-binding"],
                                  fields={"/ip/hotspot/user": USER_FIELDS,
                                          "/ip/hotspot/user/profile": "name,rate-limit,shared-users",
                                          "/ip/hotspot/ip-binding": ".id," + BIND_FIELDS})
    profiles = got.get("/ip/hotspot/user/profile") or []
    for row in got.get("/ip/hotspot/user") or []:
        if not _row_member(row):
            continue
        report["members"] += 1
        try:
            from_router_row(mt, {k: ("" if v is None else str(v) if not isinstance(v, bool) else
                                     ("true" if v else "false")) for k, v in row.items()}, profiles, report)
        except Exception as e:                       # noqa: BLE001 — the others still come in
            log.info("member %s from %s: %s", row.get("name"), mt.name, e)
    binds = got.get("/ip/hotspot/ip-binding") or []
    report["bindings"] = len(binds)
    try:
        bindings_from(mt, binds, report)
    except Exception as e:                           # noqa: BLE001
        log.info("bindings from %s: %s", mt.name, e)
    report["adopted"] = adopt()
    setup = dict(mt.setup or {})
    setup["members_pull"] = report
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    mt.setup = setup
    return report


def poll_part(mt):
    """From the minute's poll, on its login: every ten minutes, on a router that sends its logins to the box."""
    if mt.mode != "hotspot":
        return None
    try:
        return pull(mt)
    except Exception as e:                           # noqa: BLE001
        log.info("members pull from %s: %s", mt.name, e)
        return None
