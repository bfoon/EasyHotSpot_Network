"""TapTap and the box, aligned: TapTap's members are the box's members, its plans carry their price, its batches are
the box's batches.

TapTap talks to the box like a MikroTik: every customer is a /ip/hotspot/user. Until now each became a voucher, so a
member (own password, a member plan, renewals) turned into a code on the box. Now:

* **Members.** A user TapTap writes as a member — comment "TapTap member <code> · <name>", a member-plan profile
  (taptap-member-plan-<id>), or ehs-kind=member — is a box Member: the username, their own password (kept as the
  box keeps passwords), the plan, the name and phone, and how long is left (TapTap gives it as the router's
  limit-uptime: counted + left, so it becomes the member's expiry). TapTap still sees a hotspot user with that
  name, so its syncs find it. Members that came in as vouchers before are turned into members once, with what
  they had used.
* **Plans.** A profile TapTap sends to the box can carry ehs-label / ehs-price / ehs-kind (TapTap adds them only for
  EasyHotSpot boxes): the plan keeps TapTap's price, its display name, and whether it is a member plan.
* **Batches.** A voucher TapTap sends with ehs-batch / ehs-batch-name / ehs-batch-size / ehs-price is filed under
  one box batch per TapTap batch (found again by its note), at TapTap's price — the same way the box's own
  batches reach TapTap (core/ehs_sync.py there).
"""
import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone

MEMBER_PROFILE = re.compile(r"^taptap-(?:unlimited-)?member-plan-(\d+)$", re.I)
# "TapTap member njatteh · Name", and TapTap's standby copy of it on a router: "TapTap member njatteh (twin)"
MEMBER_COMMENT = re.compile(r"^TapTap member(?:\s+([^\s·()]+))?(?:\s+·\s+(.+?))?(?:\s*\((?:twin|copy|standby)\))?\s*$", re.I)
BATCH_NOTE = "TapTap batch {}"


def money(v):
    try:
        return Decimal(str(v).strip().replace(",", "")) if str(v or "").strip() else None
    except (InvalidOperation, ValueError):
        return None


def is_member(attrs, current_profile="", current_comment=""):
    """Does TapTap mean a member here (this write, or what it wrote before)?"""
    kind = str(attrs.get("ehs-kind") or "").lower()
    if kind:
        return kind == "member"
    comment = attrs.get("comment", current_comment) or ""
    profile = attrs.get("profile", current_profile) or ""
    return bool(MEMBER_COMMENT.match(comment.strip()) or MEMBER_PROFILE.match(profile.strip()))


def member_name(attrs, comment=""):
    if attrs.get("ehs-customer"):
        return str(attrs["ehs-customer"])[:120]
    m = MEMBER_COMMENT.match((comment or "").strip())
    return (m.group(2) or "").strip()[:120] if m else ""


# ───────────────────────────────────────────── plans
# the price a router profile carries itself (TapTap's core/sync.py reads them the same way)
MIKHMON = re.compile(r'",\s*([a-z]*)\s*,\s*([\d.]+)\s*,\s*([0-9wdhms:]*)\s*,\s*([\d.]*)\s*,', re.I)
PRICE_WORD = re.compile(r"(?:price|prix|amount|cost|tarif)\s*[:=]?\s*(?:[A-Za-z$]{1,4}\s*)?(\d[\d,]*(?:\.\d+)?)", re.I)
AMOUNT_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?(?:gmd|dalasis?)\b", re.I)


def _positive(v):
    m = money(v)
    return m if m is not None and m > 0 else None


def router_price(row):
    """(price, where) from a profile as a router keeps it: Mikhmon's on-login script (selling price, else price),
    then "price 25" / "25 GMD" in its comment. (None, "") when it carries none."""
    m = MIKHMON.search(str(row.get("on-login") or ""))
    if m:
        p = _positive(m.group(4)) or _positive(m.group(2))
        if p:
            return p, "the profile's Mikhmon script"
    text = str(row.get("comment") or "")
    if text.startswith("EasyHotSpot plan"):            # the box's own note (_profile_note): not TapTap's
        return None, ""
    m = PRICE_WORD.search(text) or AMOUNT_UNIT.search(text)
    if m:
        p = _positive(m.group(1))
        if p:
            return p, "the profile's comment"
    return None, ""


def fill_missing_prices():
    """Plans TapTap made without a price get the one their profile carries. → [(plan name, price, where)]"""
    from apps.hotspot.models import Plan
    done = []
    for p in Plan.all_objects.filter(source="taptap", price=0):
        price, where = router_price(p.ros_extra or {})
        if price:
            p.price = price
            p.ros_extra = {**(p.ros_extra or {}), "price_from": where}
            p.save(update_fields=["price", "ros_extra", "updated"])
            done.append((p.name, price, where))
    return done


def apply_profile(plan, attrs):
    """ehs-* on a profile: TapTap's price, name and kind for the plan. Without ehs-price, a plan with no price yet
    takes the one the profile itself carries (Mikhmon script, comment)."""
    extra = dict(plan.ros_extra or {})
    price = money(attrs.get("ehs-price"))
    if price is not None:
        plan.price = price
        extra["price_from"] = "TapTap"
    elif not plan.price:
        found, where = router_price({**extra, **attrs})
        if found:
            plan.price = found
            extra["price_from"] = where
    if attrs.get("ehs-label"):
        extra["label"] = str(attrs["ehs-label"])[:80]
    kind = str(attrs.get("ehs-kind") or "").lower()
    if kind == "member" or MEMBER_PROFILE.match(plan.name or ""):
        extra["member_plan"] = True
        plan.sell_online = False
    if attrs.get("ehs-minutes"):
        extra["taptap_minutes"] = str(attrs["ehs-minutes"])[:12]
    for k in ("ehs-price", "ehs-label", "ehs-kind", "ehs-minutes"):
        extra.pop(k, None)
    plan.ros_extra = extra


# ───────────────────────────────────────────── batches
def apply_batch(v, attrs):
    """ehs-batch on a voucher TapTap made: its box batch (made once), its price."""
    from apps.hotspot.models import VoucherBatch
    price = money(attrs.get("ehs-price"))
    if price is not None:
        v.price = price
    if attrs.get("ehs-customer") and not v.customer_phone and attrs.get("ehs-phone"):
        v.customer_phone = str(attrs["ehs-phone"])[:30]
    bid = str(attrs.get("ehs-batch") or "").strip()[:60]
    if not bid:
        return
    note = BATCH_NOTE.format(bid)
    b = VoucherBatch.objects.filter(note=note).first()
    if b is None:
        try:
            size = max(1, int(str(attrs.get("ehs-batch-size") or 1)))
        except ValueError:
            size = 1
        b = VoucherBatch.objects.create(name=(str(attrs.get("ehs-batch-name") or "") or f"TapTap batch {bid}")[:80],
                                        plan=v.plan, quantity=size, price_each=price if price is not None else v.plan.price,
                                        note=note)
    v.batch = b


# ───────────────────────────────────────────── members
def _left_from_limit(limit_s, used_s):
    """TapTap writes a member's time as the router would count it: what it used + what is left."""
    if not limit_s:
        return None
    return max(0, int(limit_s) - int(used_s or 0))


def member_row_limit(m, now=None):
    """The limit-uptime a router would show for this member. With TapTap's clock (apps/taptap/clock.py) the end is
    exact, so the row reads like TapTap's write: used + time left × the plan's device slots."""
    from .clock import member_slots, owns_member
    if not m.expires_at:
        t = (m.ros_extra or {}).get("tt_time")      # TapTap's time, not started yet: the whole of it
        if t and "tt_ends" not in (m.ros_extra or {}):
            return (m.used_seconds or 0) + int(t) * member_slots(m)
        return None
    now = now or timezone.now()
    left = max(0, int((m.expires_at - now).total_seconds()))
    return (m.used_seconds or 0) + left * (member_slots(m) if owns_member(m) else 1)


def apply_member(m, attrs, plan_for_profile):
    """A hotspot-user write onto a box Member."""
    from apps.taptap.ros.values import parse_duration, ros_bool
    if attrs.get("name"):
        m.username = str(attrs["name"])[:60]
    if attrs.get("password"):
        m.set_password(attrs["password"])
    elif not m.password:
        m.set_password(m.username)
    from apps.hotspot.services.member_sync import taptap_wrote
    taptap_wrote(m, attrs)                          # TapTap's word: the router copy's other password goes
    if attrs.get("profile"):
        m.plan = plan_for_profile(attrs["profile"])
    from .clock import take_member
    limit_end = False                                   # no limit-uptime in this write
    if "limit-uptime" in attrs:
        left = _left_from_limit(parse_duration(attrs["limit-uptime"]) or 0, m.used_seconds)
        limit_end = None if left is None else timezone.now() + timezone.timedelta(seconds=left)
    take_member(m, attrs, limit_end)                    # TapTap's exact end (ehs-ends) first, then the limit
    if "disabled" in attrs:
        m.active = not ros_bool(attrs["disabled"])
    if "comment" in attrs:
        m.note = str(attrs["comment"])[:200]
    name = member_name(attrs, m.note)
    if name:
        m.full_name = name
    if attrs.get("ehs-phone"):
        m.phone = str(attrs["ehs-phone"])[:30]
    if attrs.get("email") or attrs.get("ehs-email"):
        m.email = str(attrs.get("ehs-email") or attrs.get("email"))[:254]
    if "mac-address" in attrs:
        mac = (attrs["mac-address"] or "").lower()
        if mac and mac != "00:00:00:00:00:00":
            m.lock_mode = m.lock_mode or ""
    return m


def voucher_to_member(v, attrs=None, plan_for_profile=None):
    """A code TapTap meant as a member (it came in as a voucher before): the same login, now a Member, with what it
    used. The voucher is kept, ended and hidden, so the code can never start again as new."""
    from apps.hotspot.models import Member
    from apps.hotspot.services import guard
    m = Member.objects.filter(username__iexact=v.code).first()
    if m is None:
        m = Member(username=v.code, plan=v.plan, used_seconds=v.used_seconds or 0, used_bytes=v.used_bytes or 0,
                   note=v.note or "")
        m.set_password(v.password or v.code)
        left = v.seconds_left() if hasattr(v, "seconds_left") else None
        if v.expires_at:
            m.expires_at = v.expires_at
        elif left is not None:
            m.expires_at = timezone.now() + timezone.timedelta(seconds=max(0, int(left)))
        m.active = v.status != "disabled"
        x = v.ros_extra or {}
        if "tt_ends" in x:                              # TapTap's clock came with the code
            from .clock import when
            m.ros_extra = {"tt_ends": x["tt_ends"], "tt_at": x.get("tt_at")}
            m.expires_at = when(x["tt_ends"])
        nm = member_name({}, v.note)
        if nm:
            m.full_name = nm
        if v.customer_phone:
            m.phone = v.customer_phone
    if attrs and plan_for_profile:
        apply_member(m, attrs, plan_for_profile)
    m.save()
    with guard.acting("TapTap"):
        v.removed_at = timezone.now()
        v.ros_extra = {**(v.ros_extra or {}), "became_member": str(m.pk)}
        v.save()
    return m


def adopt_member_vouchers():
    """Members that came in as vouchers before this version: members now (once each)."""
    from apps.hotspot.models import Voucher
    qs = Voucher.objects.filter(source="taptap", removed_at__isnull=True).filter(note__istartswith="TapTap member")
    n = 0
    for v in qs.select_related("plan")[:500]:
        if not MEMBER_COMMENT.match((v.note or "").strip()):
            continue
        voucher_to_member(v)
        n += 1
    return n
