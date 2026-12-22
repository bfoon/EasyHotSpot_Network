"""Copies that agree: what each kind of record is, who may have it, and how two copies of one record become one.

Every record has the same id on every box (they are UUIDs), so a copy is always matched to its original.

    last change wins       plans, batches, members' details, MAC rules, routers, the TapTap link: the newest
                           version (by its own change time, kept as it travels) replaces the older one
    usage adds up          what each box counted for a code or a member is kept apart (Counter): merging takes
                           the larger of each box's own count, and the total is their sum. A code used at two
                           sites at once, or by two team members that could not see each other, is never
                           counted twice and never loses minutes
    ended stays ended      a code that ended anywhere is ended everywhere (the voucher guard's own rule); "given
                           again as new" starts a new count everywhere (its counted_from is newer)
    sessions               one router session is one record, wherever its usage reports went
    sales                  added, never changed
    deletions              travel as Gone records

A partner gets only plans and vouchers, and only those it may have: the ones of this site when it keeps a copy
of ours, and its own ones (with the usage they had here). What comes from a partner is marked with its site
(ros_extra.home), is not sold here, and is kept apart from this site's own."""
import datetime
import decimal
import logging
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import Counter, Gone, Peer, TeamEvent, TeamSettings

log = logging.getLogger("ehs.team")
PAGE = 300
EPOCH0 = ["", ""]


def _models():
    from apps.billing.models import Sale
    from apps.hotspot.models import MacRule, Member, Plan, Session, Voucher, VoucherBatch
    from apps.mikrotik.models import MikroTik
    from apps.taptap.models import RosApiUser, TapTapLink
    return dict(plans=Plan, batches=VoucherBatch, vouchers=Voucher, members=Member, macs=MacRule, routers=MikroTik,
                sessions=Session, sales=Sale, taptap=TapTapLink, apiusers=RosApiUser, gone=Gone)


TEAM_KINDS = ["plans", "batches", "vouchers", "members", "macs", "routers", "sessions", "sales", "gone"]
TAPTAP_KINDS = ["taptap", "apiusers"]
PARTNER_KINDS = ["plans", "vouchers", "gone"]
USAGE = {"used_seconds", "used_bytes", "first_used_at", "expires_at", "bound_macs", "status", "ended_at",
         "ended_reason", "counted_from"}
SKIP = {
    "plans": set(), "batches": {"reseller", "created_by", "router"}, "macs": set(),
    "vouchers": {"code", "plan", "batch", "reseller"} | USAGE,
    "members": {"plan", "used_seconds", "used_bytes", "period_start", "password_enc"},
    "routers": {"portal_design"},
    "sales": {"reseller", "payment", "network", "created_by"},
    "sessions": {"network"},
    "taptap": {"token_enc", "wg_private_enc", "last_poll_at", "last_poll_ok", "last_error", "polls", "commands_seen",
               "last_api_login_at", "last_api_peer", "pending"},
    "apiusers": {"password_enc", "last_login_at", "last_login_from"},
}
KIND_LABEL = {"plans": "plans", "batches": "batches", "vouchers": "vouchers", "members": "members", "macs": "MAC rules",
              "routers": "routers", "sessions": "sessions", "sales": "sales", "gone": "deletions",
              "taptap": "TapTap link", "apiusers": "API logins"}


def settings():
    return TeamSettings.get()


# ------------------------------------------------------------------ values in and out
def _out(v):
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, uuid.UUID):
        return v.hex
    return v


def _when(s):
    if not s:
        return None
    if isinstance(s, datetime.datetime):
        return s
    d = parse_datetime(s)
    if d and timezone.is_naive(d):
        d = timezone.make_aware(d, datetime.timezone.utc)
    return d


def _fields(model, kind):
    return [f for f in model._meta.concrete_fields
            if f.name not in ("id", "created", "updated") and f.name not in SKIP.get(kind, ())]


def _row(obj, kind):
    d = {"id": obj.pk.hex if isinstance(obj.pk, uuid.UUID) else obj.pk, "u": obj.updated.isoformat(),
         "c": obj.created.isoformat()}
    for f in _fields(type(obj), kind):
        v = getattr(obj, f.attname)
        d[f.attname if f.is_relation else f.name] = _out(v)
    return d


def _vals(model, kind, row):
    """{attname: value} from a row; a link to something this box doesn't have becomes None (or None for all
    when the link is required: the row waits for its parent)."""
    out = {}
    for f in _fields(model, kind):
        key = f.attname if f.is_relation else f.name
        if key not in row:
            continue
        v = row[key]
        if f.is_relation:
            if v and not f.related_model.objects.filter(pk=v).exists():
                if not f.null:
                    return None
                v = None
            out[f.attname] = v
        else:
            try:
                out[f.name] = f.to_python(v) if v is not None else None
            except Exception:
                continue
            if out[f.name] is None and not f.null:
                out.pop(f.name)
    return out


# ------------------------------------------------------------------ who may have what
def home_of(obj):
    return ((getattr(obj, "ros_extra", None) or {}).get("home")) or ""


def _scope(qs, kind, peer, ts, only_mine_for=None):
    """The rows a peer may have. A team member: everything. A partner: plans and vouchers of this site (if it
    keeps them) and its own ones; never a third site's."""
    if peer.kind == "member" and not only_mine_for:
        if kind == "sessions":
            qs = qs.filter(nas__isnull=False)           # the box's own gateway sessions stay its own
        return qs
    site = only_mine_for or peer.site_id
    if kind == "gone":
        q = Q(home=site)
        if peer.share_mine and not only_mine_for:
            q |= Q(home="")
        return qs.filter(kind__in=("plans", "vouchers")).filter(q)
    q = Q(ros_extra__home=site)
    if peer.share_mine and not only_mine_for:
        q |= ~Q(ros_extra__has_key="home") | Q(ros_extra__home="")
    return qs.filter(q)


def kinds_for(peer, ts=None):
    ts = ts or settings()
    if peer.kind == "partner":
        return PARTNER_KINDS
    kinds = list(TEAM_KINDS)
    if ts.taptap_face == "main":
        kinds += TAPTAP_KINDS
    return kinds


def export(kind, cursor, peer, only_mine_for=None, page=PAGE):
    """(rows, cursor, more) — the rows changed after the cursor, oldest first."""
    ts = settings()
    M = _models()[kind]
    t, last = (list(cursor or EPOCH0) + ["", ""])[:2]
    stamp = "at" if kind == "gone" else "updated"
    qs = _scope(M.objects.all(), kind, peer, ts, only_mine_for)
    if t:
        tt = _when(t)
        qs = qs.filter(Q(**{f"{stamp}__gt": tt}) | Q(**{stamp: tt, "id__gt": last}))
    rows, cur = [], list(cursor or EPOCH0)
    objs = list(qs.order_by(stamp, "id")[:page + 1])
    more = len(objs) > page
    for obj in objs[:page]:
        rows.append(_export_one(kind, obj, ts))
        cur = [getattr(obj, stamp).isoformat(), str(obj.pk)]
    return rows, cur, more


def _export_one(kind, obj, ts):
    if kind == "gone":
        return {"id": obj.pk, "kind": obj.kind, "obj": obj.obj.hex, "key": obj.key, "at": obj.at.isoformat(),
                "home": obj.home or ts.site_id}
    r = _row(obj, kind)
    if kind in ("plans", "vouchers"):
        r["home"] = home_of(obj) or ts.site_id
    if kind == "vouchers":
        r.update(code=obj.code, plan=obj.plan_id.hex, batch=obj.batch_id.hex if obj.batch_id else None,
                 reseller=obj.reseller_id.hex if obj.reseller_id else None)
        for f in USAGE:
            r[f] = _out(getattr(obj, f))
        r["slots"], r["epoch"] = slots_of("voucher", obj, ts)
    elif kind == "members":
        r.update(plan=obj.plan_id.hex, used_seconds=obj.used_seconds, used_bytes=obj.used_bytes,
                 period_start=_out(obj.period_start))
        r["slots"], r["epoch"] = slots_of("member", obj, ts)
        # each box encrypts with its own key: the password itself travels (like API logins'), so a partner's
        # routers can log the member in with a hashed (CHAP) login too
        r["clear"] = obj.clear_password() or ""
    elif kind == "taptap":
        r.update(token=obj.token, wg_private=obj.wg_private)
    elif kind == "apiusers":
        r["password"] = obj.password
    return r


# ------------------------------------------------------------------ usage per box
def _epoch(kind, obj):
    v = obj.counted_from if kind == "voucher" else obj.period_start
    return v.isoformat() if v else ""


def slots_of(kind, obj, ts):
    """{node: [seconds, bytes]} for every box, this one included (its part = the total minus the others)."""
    c = Counter.objects.filter(kind=kind, obj=obj.pk).first()
    ep = _epoch(kind, obj)
    others = dict(c.slots) if c and c.epoch == ep else {}
    others.pop(ts.node_id, None)
    mine = [max(0, obj.used_seconds - sum(int(v[0]) for v in others.values())),
            max(0, obj.used_bytes - sum(int(v[1]) for v in others.values()))]
    return {**others, ts.node_id: mine}, ep


def merge_slots(kind, obj, remote, epoch, ts):
    """Take what another box knows about the usage; returns (seconds, bytes) the totals should now be, or None
    when its count is from before a renewal (ignored) — a newer count replaces ours (renewed over there)."""
    ep = _epoch(kind, obj)
    remote = {k: [int(v[0]), int(v[1])] for k, v in (remote or {}).items()}
    c, _ = Counter.objects.get_or_create(kind=kind, obj=obj.pk, defaults={"epoch": ep, "slots": {}})
    if (epoch or "") < ep:
        return None
    if (epoch or "") > ep:
        mine = remote.pop(ts.node_id, [0, 0])
        c.epoch, c.slots = epoch, remote
        c.save()
        return mine[0] + sum(v[0] for v in remote.values()), mine[1] + sum(v[1] for v in remote.values())
    if c.epoch != ep:
        c.epoch, c.slots = ep, {}
    others = {k: list(v) for k, v in c.slots.items() if k != ts.node_id}
    mine = [max(0, obj.used_seconds - sum(v[0] for v in others.values())),
            max(0, obj.used_bytes - sum(v[1] for v in others.values()))]
    for node, (s, b) in remote.items():
        if node == ts.node_id:            # what we had counted ourselves and lost (an old backup): take it back
            mine = [max(mine[0], s), max(mine[1], b)]
        else:
            old = others.get(node, [0, 0])
            others[node] = [max(old[0], s), max(old[1], b)]
    if others != c.slots:
        c.slots = others
        c.save()
    return mine[0] + sum(v[0] for v in others.values()), mine[1] + sum(v[1] for v in others.values())


# ------------------------------------------------------------------ taking rows in
class Result(dict):
    def add(self, what, n=1):
        self[what] = self.get(what, 0) + n


def take(kind, rows, peer, recovering=False):
    """Apply rows from a peer; → counts: new, changed, same, skipped, conflict, recovered."""
    ts = settings()
    res = Result()
    fn = {"vouchers": _take_voucher, "members": _take_member, "sessions": _take_session, "sales": _take_sale,
          "gone": _take_gone, "taptap": _take_taptap, "apiusers": _take_apiuser}.get(kind, _take_lww)
    for row in rows:
        try:
            with transaction.atomic():
                what = fn(kind, row, peer, ts)
        except IntegrityError as e:
            what = "conflict"
            log.info("team: %s %s from %s: %s", kind, row.get("id"), peer.name, e)
        except Exception:
            log.exception("team: %s %s from %s", kind, row.get("id"), peer.name)
            what = "skipped"
        res.add(what or "same")
        if recovering and what == "new":
            res.add("recovered")
    return res


def _partner_home(row, peer, ts):
    """For a partner's row: 'theirs', 'mine', or None (not for us)."""
    home = row.get("home") or ""
    if home == ts.site_id:
        return "mine"
    if home and home == peer.site_id and peer.keep_theirs:
        return "theirs"
    return None


def _mark_home(vals, row, peer, ts, obj=None):
    """ros_extra keeps its own keys, plus the partner site the row belongs to — nothing when it is this site's."""
    extra = dict((vals.get("ros_extra") if "ros_extra" in vals else getattr(obj, "ros_extra", None)) or {})
    home = row.get("home") or ""
    if home and home != ts.site_id:
        extra["home"] = home
        if peer.kind == "partner" or not extra.get("home_name"):
            extra["home_name"] = peer.name if peer.kind == "partner" else extra.get("home_name", "a partner")
    else:
        extra.pop("home", None)
        extra.pop("home_name", None)
    vals["ros_extra"] = extra


def _stamp(M, pk, u, c=None):
    upd = {"updated": u}
    if c:
        upd["created"] = c
    M.objects.filter(pk=pk).update(**upd)


def _take_lww(kind, row, peer, ts):
    M = _models()[kind]
    if peer.kind == "partner" and _partner_home(row, peer, ts) is None:
        return "skipped"
    u = _when(row["u"])
    obj = M.objects.filter(pk=row["id"]).first()
    if obj is None and kind == "macs":
        obj = M.objects.filter(mac__iexact=row.get("mac", "")).first()
    if obj is not None and obj.updated >= u:
        return "same"
    vals = _vals(M, kind, row)
    if vals is None:
        return "skipped"                       # its parent has not arrived yet: it comes again with the next pull
    if kind == "plans":
        _mark_home(vals, row, peer, ts, obj)
        if (vals["ros_extra"] or {}).get("home"):
            vals["sell_online"] = False         # a partner's plan: their codes work here, it is not sold here
    if obj is None:
        obj = M(id=row["id"], **vals)
        obj.save()
        _stamp(M, obj.pk, u, _when(row.get("c")))
        return "new"
    for k, v in vals.items():
        setattr(obj, k, v)
    obj.save()
    _stamp(M, obj.pk, u)
    return "changed"


def _take_voucher(kind, row, peer, ts):
    from apps.hotspot.models import Plan, Voucher
    side = _partner_home(row, peer, ts) if peer.kind == "partner" else "team"
    if side is None:
        return "skipped"
    u = _when(row["u"])
    v = Voucher.objects.select_related("plan").filter(pk=row["id"]).first()
    if v is None:
        if Voucher.objects.filter(code=row["code"]).exists():
            TeamEvent.objects.create(kind="conflict", peer=peer, text=(
                f"Code {row['code']} exists here and at {peer.name} as two different vouchers: theirs is not used here."),
                detail={"code": row["code"]})
            return "conflict"
        if not Plan.all_objects.filter(pk=row["plan"]).exists():      # a plan in the bin still has its codes
            return "skipped"
        vals = _vals(Voucher, kind, row) or {}
        _mark_home(vals, row, peer, ts)
        v = Voucher(id=row["id"], code=row["code"], plan_id=row["plan"], **vals)
        if peer.kind == "member":
            from apps.hotspot.models import VoucherBatch
            if row.get("batch") and VoucherBatch.objects.filter(pk=row["batch"]).exists():
                v.batch_id = row["batch"]
        for f in ("first_used_at", "expires_at", "ended_at", "counted_from"):
            setattr(v, f, _when(row.get(f)))
        v.status, v.ended_reason = row.get("status") or "unused", row.get("ended_reason") or ""
        v.bound_macs = list(row.get("bound_macs") or [])
        v.used_seconds, v.used_bytes = int(row.get("used_seconds") or 0), int(row.get("used_bytes") or 0)
        v.save()
        Counter.objects.update_or_create(kind="voucher", obj=v.pk, defaults={
            "epoch": row.get("epoch") or "", "slots": {k: x for k, x in (row.get("slots") or {}).items() if k != ts.node_id}})
        _stamp(Voucher, v.pk, u, _when(row.get("c")))
        return "new"

    before = _snap(v)
    newer = u > v.updated
    # 1. usage, per box
    tot = merge_slots("voucher", v, row.get("slots"), row.get("epoch"), ts)
    renewed = (row.get("epoch") or "") > (v.counted_from.isoformat() if v.counted_from else "")
    if renewed:                                     # given again as new over there: start again here too
        v._guard_ok = ("sync", peer.name)
        v.counted_from = _when(row["epoch"])
        for f in ("first_used_at", "expires_at", "ended_at"):
            setattr(v, f, _when(row.get(f)))
        v.status, v.ended_reason = row.get("status") or "unused", row.get("ended_reason") or ""
        v.bound_macs = list(row.get("bound_macs") or [])
        v.extra_seconds, v.extra_bytes = int(row.get("extra_seconds") or 0), int(row.get("extra_bytes") or 0)
    if tot is not None:
        v.used_seconds, v.used_bytes = tot
        if not renewed:
            rf, re_ = _when(row.get("first_used_at")), _when(row.get("expires_at"))
            if rf and (not v.first_used_at or rf < v.first_used_at):
                v.first_used_at, v.expires_at = rf, re_ or v.expires_at
            elif re_ and not v.expires_at:
                v.expires_at = re_
            macs = list(v.bound_macs or [])
            for m in row.get("bound_macs") or []:
                if m not in macs:
                    macs.append(m)
            v.bound_macs = macs[:20]
            rs = row.get("status")
            if rs in Voucher.ENDED and v.status not in Voucher.ENDED:
                v.status, v.ended_at, v.ended_reason = rs, _when(row.get("ended_at")), row.get("ended_reason") or ""
            elif rs == "active" and v.status == "unused":
                v.status = "active"
    # 2. what an admin decided: the newer side wins
    if newer:
        vals = _vals(Voucher, kind, row) or {}
        _mark_home(vals, row, peer, ts, v)
        for k, x in vals.items():
            setattr(v, k, x)
        if Plan.all_objects.filter(pk=row.get("plan")).exists():
            v.plan_id = row["plan"]
        rs = row.get("status")
        if rs == "disabled" and v.status != "disabled":
            v.status = "disabled"
        elif v.status == "disabled" and rs in ("unused", "active") and not v.ended_at:
            v._guard_ok = ("sync", peer.name)       # enabled again over there
            v.status = rs
    if _snap(v) == before:
        if newer:
            _stamp(Voucher, v.pk, u)
        return "same"
    v.save()
    if newer:
        _stamp(Voucher, v.pk, u)
    return "changed"


def _snap(v):
    return {f.attname: getattr(v, f.attname) for f in v._meta.concrete_fields if f.name != "updated"}


def _take_member(kind, row, peer, ts):
    from apps.hotspot.models import Member, Plan
    u = _when(row["u"])
    m = Member.objects.filter(pk=row["id"]).first()
    if not Plan.objects.filter(pk=row["plan"]).exists():
        return "skipped"
    if m is None:
        if Member.objects.filter(username__iexact=row.get("username", "")).exists():
            TeamEvent.objects.create(kind="conflict", peer=peer, text=(
                f"Member {row.get('username')} exists here and at {peer.name} as two different people."))
            return "conflict"
        vals = _vals(Member, kind, row) or {}
        m = Member(id=row["id"], plan_id=row["plan"], used_seconds=int(row.get("used_seconds") or 0),
                   used_bytes=int(row.get("used_bytes") or 0), period_start=_when(row.get("period_start")) or timezone.now(),
                   **vals)
        _member_clear(m, row, True)
        m.save()
        Counter.objects.update_or_create(kind="member", obj=m.pk, defaults={
            "epoch": row.get("epoch") or "", "slots": {k: x for k, x in (row.get("slots") or {}).items() if k != ts.node_id}})
        _stamp(Member, m.pk, u, _when(row.get("c")))
        return "new"
    before = _snap(m)
    if (row.get("epoch") or "") > (m.period_start.isoformat() if m.period_start else ""):
        m.period_start = _when(row["epoch"])       # renewed over there: a new period
    tot = merge_slots("member", m, row.get("slots"), row.get("epoch"), ts)
    if tot is not None:
        m.used_seconds, m.used_bytes = tot
    old_hash = m.password
    if u > m.updated:
        for k, x in (_vals(Member, kind, row) or {}).items():
            setattr(m, k, x)
        m.plan_id = row["plan"]
    _member_clear(m, row, u > m.updated, old_hash)
    if _snap(m) == before:
        return "same"
    newer = u > m.updated
    m.save()
    if newer:
        _stamp(Member, m.pk, u)
    return "changed"


def _member_clear(m, row, took, old_hash=None):
    """The partner's clear password, encrypted with this box's key — taken with the partner's hash (`took`). A hash
    that changed without one (an older partner) drops this box's copy: a copy is never trusted past its hash."""
    from apps.devices.models import decrypt, encrypt
    if not took:
        return
    clear = row.get("clear") or ""
    if clear:
        if decrypt(m.password_enc) != clear:
            m.password_enc = encrypt(clear)
    elif old_hash is not None and m.password != old_hash:
        m.password_enc = ""


SESSION_MAX = ("bytes_up", "bytes_down", "raw_up", "raw_down", "seconds")


def _take_session(kind, row, peer, ts):
    from apps.hotspot.models import Session
    if not row.get("nas_id"):
        return "skipped"
    s = Session.objects.filter(pk=row["id"]).first()
    if s is None and row.get("nas_session_id"):
        s = Session.objects.filter(nas_id=row["nas_id"], nas_session_id=row["nas_session_id"]).first()
    vals = _vals(Session, kind, row)
    if vals is None:
        return "skipped"
    u = _when(row["u"])
    if s is None:
        s = Session(id=row["id"], **vals)
        s.save()
        _stamp(Session, s.pk, u, _when(row.get("c")))
        return "new"
    upd = {}
    for f in SESSION_MAX:
        if (vals.get(f) or 0) > (getattr(s, f) or 0):
            upd[f] = vals[f]
    for f in ("last_activity", "last_tick"):
        if vals.get(f) and vals[f] > getattr(s, f):
            upd[f] = vals[f]
    if vals.get("started_at") and vals["started_at"] < s.started_at:
        upd["started_at"] = vals["started_at"]
    if vals.get("status") == "ended" and s.status != "ended":
        upd.update(status="ended", ended_at=vals.get("ended_at"), end_reason=vals.get("end_reason") or "")
    if u > s.updated:
        for f in ("down_kbps", "up_kbps", "throttled", "rate_down_bps", "rate_up_bps", "hostname", "ip", "mac"):
            if f in vals and vals[f] != getattr(s, f):
                upd[f] = vals[f]
        for f in ("voucher_id", "member_id"):
            if vals.get(f) and not getattr(s, f):
                upd[f] = vals[f]
    if not upd:
        return "same"
    Session.objects.filter(pk=s.pk).update(updated=max(u, s.updated), **upd)
    return "changed"


def _take_sale(kind, row, peer, ts):
    from apps.billing.models import Sale
    if Sale.objects.filter(pk=row["id"]).exists():
        return "same"
    vals = _vals(Sale, kind, row)
    if vals is None:
        return "skipped"
    Sale.objects.create(id=row["id"], **vals)
    _stamp(Sale, row["id"], _when(row["u"]), _when(row.get("c")))
    return "new"


def _take_gone(kind, row, peer, ts):
    M = _models().get(row.get("kind"))
    if M is None or row.get("kind") == "gone":
        return "skipped"
    if peer.kind == "partner":
        if row.get("home") != peer.site_id:
            return "skipped"                      # a partner deletes only its own vouchers and plans here
    at = _when(row["at"])
    obj = M.objects.filter(pk=row["obj"]).first()
    if Gone.objects.filter(obj=row["obj"], kind=row["kind"]).exists() and obj is None:
        return "same"
    Gone.objects.create(kind=row["kind"], obj=row["obj"], key=row.get("key", ""), at=at,
                        home=row.get("home") if peer.kind == "partner" else "")
    if obj is None:
        return "same"
    if obj.updated > at:
        return "skipped"                          # changed here after it was deleted there: kept
    obj._team_quiet = True
    try:
        obj.delete()
    except Exception as e:                        # still in use (a plan with vouchers…): kept, said once
        log.info("team: kept %s %s deleted at %s: %s", row["kind"], row["obj"], peer.name, e)
        return "skipped"
    return "changed"


def _take_taptap(kind, row, peer, ts):
    from apps.taptap.models import TapTapLink
    link = TapTapLink.get()
    u = _when(row["u"])
    if link.updated >= u:
        return "same"
    for k, v in (_vals(TapTapLink, kind, row) or {}).items():
        setattr(link, k, v)
    link.token = row.get("token") or ""
    link.wg_private = row.get("wg_private") or ""
    link.save()
    _stamp(TapTapLink, link.pk, u)
    return "changed"


def _take_apiuser(kind, row, peer, ts):
    from apps.taptap.models import RosApiUser
    u = _when(row["u"])
    obj = RosApiUser.objects.filter(name=row.get("name")).first()
    if obj is not None and obj.updated >= u:
        return "same"
    vals = _vals(RosApiUser, kind, row) or {}
    new = obj is None
    obj = obj or RosApiUser(id=row["id"])
    for k, v in vals.items():
        setattr(obj, k, v)
    obj.set_password(row.get("password") or "")
    obj.save()
    _stamp(RosApiUser, obj.pk, u)
    return "new" if new else "changed"


# ------------------------------------------------------------------ deletions are changes too
def record_gone(sender, instance, **kw):
    if getattr(instance, "_team_quiet", False):
        return
    kind = {v: k for k, v in _models().items()}.get(sender)
    if not kind or kind in ("gone", "taptap", "sessions", "sales"):
        return
    try:
        if not Peer.objects.exists():
            return
        key = getattr(instance, "code", None) or getattr(instance, "username", None) or getattr(instance, "name", "") or ""
        Gone.objects.create(kind=kind, obj=instance.pk, key=str(key)[:80], home=home_of(instance))
    except Exception:
        log.exception("team: recording a deletion")


# ------------------------------------------------------------------ one round with one peer
def pull(peer, kinds=None, recovering=False, only_mine=False, budget=12):
    """Take a peer's changes (each kind until it has no more, or `budget` pages). → {kind: Result}."""
    from . import wire
    ts = settings()
    out = {}
    cursors = dict(peer.cursors or {})
    for kind in kinds or kinds_for(peer, ts):
        key = ("mine:" if only_mine else "") + kind
        cur = EPOCH0 if recovering else (cursors.get(key) or EPOCH0)
        tot = Result()
        for _ in range(budget):
            ans = wire.call(peer, "changes", {"kind": kind, "cursor": cur, "only_mine": only_mine})
            r = take(kind, ans.get("rows") or [], peer, recovering=recovering)
            for k, v in r.items():
                tot.add(k, v)
            cur = ans.get("cursor") or cur
            if not ans.get("more"):
                break
        cursors[key] = cur
        if tot:
            out[kind] = tot
    Peer.objects.filter(pk=peer.pk).update(cursors=cursors, synced_at=timezone.now())
    peer.cursors = cursors
    return out


def push(peer, kinds=None, budget=6):
    """Send a peer our changes (for a peer that cannot reach this box)."""
    from . import wire
    ts = settings()
    sent = {}
    pushed = dict(peer.pushed or {})
    for kind in kinds or kinds_for(peer, ts):
        cur = pushed.get(kind) or EPOCH0
        n = 0
        for _ in range(budget):
            rows, new_cur, more = export(kind, cur, peer)
            if not rows:
                break
            wire.call(peer, "take", {"kind": kind, "rows": rows})
            n += len(rows)
            cur = new_cur
            if not more:
                break
        pushed[kind] = cur
        if n:
            sent[kind] = n
    Peer.objects.filter(pk=peer.pk).update(pushed=pushed)
    peer.pushed = pushed
    return sent


def describe(res):
    """'12 vouchers, 3 sessions' from pull()'s answer (only what changed)."""
    parts = []
    for kind, r in res.items():
        n = r.get("new", 0) + r.get("changed", 0)
        if n:
            parts.append(f"{n} {KIND_LABEL.get(kind, kind)}")
    return ", ".join(parts)
