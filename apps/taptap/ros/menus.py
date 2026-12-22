"""
RouterOS menus served by EasyHotSpot's API, mapped onto EasyHotSpot data.

TapTap Network (and Winbox-style tools) manage hotspot users, profiles, active
sessions, IP bindings and walled garden exactly as on a MikroTik; reads of the
system/network menus describe this box truthfully.  Menus EasyHotSpot does not
model are kept in a generic store (RosObject) so add/print round-trips work;
writes that would need RouterOS-only features are refused with a clear !trap.
"""
import contextlib
import ipaddress
import json
import os
import platform
import subprocess
import time

import psutil
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import RosApiUser, RosIdMap, RosObject
from .protocol import Trap
from .values import fmt_duration, fmt_rate, parse_duration, parse_rate, ros_bool, yesno

ROS_VERSION = "7.16 (stable)"
BOOT_TIME = psutil.boot_time()


def _s(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return yesno(v)
    return str(v)


class Menu:
    writable = True
    kind = None

    def rows(self, ctx):
        return []

    def add(self, ctx, attrs):
        raise Trap("this menu is read-only on EasyHotSpot")

    def set(self, ctx, rid, attrs):
        raise Trap("this menu is read-only on EasyHotSpot")

    def remove(self, ctx, rid):
        raise Trap("this menu is read-only on EasyHotSpot")

    def verb(self, ctx, verb, attrs):
        raise Trap("no such command")


class Ctx:
    def __init__(self, user, peer):
        self.user, self.peer = user, peer


# ---------------------------------------------------------------- hotspot
def _plan_for_profile(name, create=True):
    """The plan behind a profile name. A plan in the box's bin is still a profile to TapTap (its users exist, as on a
    router), so Plan.all_objects throughout this menu."""
    from apps.hotspot.models import Plan
    p = Plan.objects.filter(name=name).first() or Plan.all_objects.filter(name=name).first()
    if p or not create:
        return p
    return Plan.all_objects.create(name=name, price=0, plan_type="uptime", minutes=0, validity_days=0, down_kbps=0,
                               up_kbps=0, max_devices=1, sell_online=False, active=name != "default",
                               source="taptap", color="#1d6fa5", position=90)


def _box_made(v):
    """Extra fields on a voucher the box made itself (no RouterOS has them, every RouterOS client ignores them).
    TapTap (core/ehs_sync.py) files these vouchers under a TapTap batch of the same name, at their price."""
    extra = {"ehs-price": f"{v.price:.2f}"}
    if v.batch_id:
        extra.update({"ehs-batch": v.batch_id.hex if hasattr(v.batch_id, "hex") else str(v.batch_id),
                      "ehs-batch-name": v.batch.name[:120], "ehs-batch-size": str(v.batch.quantity),
                      "ehs-batch-plan": v.batch.plan.name})          # the batch changed plan on the box: TapTap's too
    moved = (v.ros_extra or {}).get("plan_moved")
    if moved:
        extra["ehs-plan-moved"] = moved                 # the box changed its plan then: TapTap takes its new price
    if v.sold:
        extra["ehs-sold"] = "true"
    return extra


def _profile_note(p):
    """What a TapTap that has never heard of EasyHotSpot can still read on a profile: its price and length.
    (TapTap reads "price …" and "validity: …" from a profile comment, like Mikhmon's.)"""
    from django.conf import settings
    parts = []
    if p.price:
        parts.append(f"price {p.price:.2f} {getattr(settings, 'CURRENCY', '')}".strip())
    if p.plan_type == "validity" and p.minutes:
        parts.append(f"validity: {fmt_duration(p.minutes * 60)}")
    return ("EasyHotSpot plan · " + " · ".join(parts)) if parts else ""


class HotspotUserProfiles(Menu):
    kind = "hs-profile"

    def rows(self, ctx):
        from apps.hotspot.models import Plan
        from django.db.models import Exists, OuterRef, Q

        from apps.hotspot.models import Voucher
        # plans in use, and plans in the bin that still have codes (a router keeps a profile while its users exist)
        plans = list(Plan.all_objects.filter(Q(deleted_at__isnull=True) | Q(
            Exists(Voucher.objects.filter(plan=OuterRef("pk"))))))
        ids = RosIdMap.bulk_rids(self.kind, [p.pk for p in plans])
        out = []
        if not any(p.name == "default" for p in plans):
            out.append({".id": "*0", "name": "default", "shared-users": "1", "rate-limit": "", "status-autorefresh": "1m",
                        "add-mac-cookie": "true", "mac-cookie-timeout": "3d", "keepalive-timeout": "2m",
                        "idle-timeout": "none", "session-timeout": "0s", "transparent-proxy": "false",
                        "address-pool": "none", "default": "true"})
        for p in plans:
            x = p.ros_extra or {}
            row = {".id": ids[str(p.pk)], "name": p.name, "shared-users": str(p.max_devices),
                   "rate-limit": fmt_rate(p.up_kbps, p.down_kbps), "add-mac-cookie": "true",
                   "mac-cookie-timeout": x.get("mac-cookie-timeout", "3d"), "keepalive-timeout": x.get("keepalive-timeout", "2m"),
                   "idle-timeout": x.get("idle-timeout", "none"), "session-timeout": x.get("session-timeout", "0s"),
                   "status-autorefresh": "1m", "transparent-proxy": "false", "address-pool": "none",
                   "default": yesno(p.name == "default")}
            for k in ("on-login", "on-logout", "parent-queue", "open-status-page"):
                if k in x:
                    row[k] = x[k]
            note = x.get("comment") or (_profile_note(p) if p.source != "taptap" else "")
            if note:
                row["comment"] = note
            if p.source != "taptap" and p.price:
                row["ehs-price"] = f"{p.price:.2f}"
            out.append(row)
        return out

    def _apply(self, p, attrs):
        if "name" in attrs:
            p.name = attrs["name"][:60]
        if "shared-users" in attrs:
            v = attrs["shared-users"]
            p.max_devices = 1000 if v in ("unlimited", "") else max(1, int(v))
        if "rate-limit" in attrs:
            up, down = parse_rate(attrs["rate-limit"])
            p.up_kbps, p.down_kbps = up, down
        extra = dict(p.ros_extra or {})
        for k, v in attrs.items():
            if k not in ("name", "shared-users", "rate-limit", ".id") and not k.startswith("ehs-"):
                extra[k] = v
        p.ros_extra = extra
        from ..align import apply_profile
        apply_profile(p, attrs)                         # TapTap's price, name, member plan (ehs-* fields)

    def add(self, ctx, attrs):
        from apps.hotspot.models import Plan
        name = attrs.get("name")
        if not name:
            raise Trap("missing name")
        if Plan.objects.filter(name=name).exists():
            raise Trap("failure: profile with the same name already exists")
        for old in Plan.all_objects.filter(name=name, deleted_at__isnull=False):   # TapTap makes it again: the
            old.name = f"{name[:44]} (in the bin)"                                  # binned one steps aside
            old.save(update_fields=["name", "updated"])
        p = Plan(name=name, price=0, plan_type="uptime", minutes=0, validity_days=0, sell_online=False,
                 source="taptap", color="#1d6fa5", position=90, down_kbps=0, up_kbps=0)
        self._apply(p, attrs)
        p.save()
        return RosIdMap.rid(self.kind, p.pk)

    def _get(self, rid):
        from apps.hotspot.models import Plan
        if rid in ("*0", "default"):
            return _plan_for_profile("default")
        key = RosIdMap.key_for(self.kind, rid)
        p = Plan.all_objects.filter(pk=key).first() if key else Plan.all_objects.filter(name=rid).first()
        if not p:
            raise Trap("no such item")
        return p

    def set(self, ctx, rid, attrs):
        p = self._get(rid)
        self._apply(p, attrs)
        p.save()

    def remove(self, ctx, rid):
        from apps.hotspot.models import Member
        p = self._get(rid)
        if p.vouchers.exists() or Member.objects.filter(plan=p).exists():
            raise Trap("failure: profile is in use by hotspot users")
        from apps.hotspot.services import plan_bin
        try:
            plan_bin.delete(p, None)                    # sales/payments on it: binned (the books keep the plan)
        except plan_bin.PlanInUse as e:
            raise Trap(f"failure: {e}")


class HotspotUsers(Menu):
    kind = "hs-user"

    def _usage(self, vouchers):
        from django.db.models import Sum
        from apps.hotspot.models import Session
        agg = {r["voucher_id"]: r for r in Session.objects.filter(voucher__in=vouchers).values("voucher_id")
               .annotate(up=Sum("bytes_up"), down=Sum("bytes_down"), t=Sum("seconds"))}
        return agg

    def _member_rows(self, filters=None):
        """Members, as the hotspot users TapTap wrote (their passwords stay the box's: RouterOS 7 hides them too)."""
        from apps.hotspot.models import Member

        from ..align import member_row_limit
        from ..clock import row_fields as clock_fields
        qs = Member.objects.select_related("plan")
        if filters and filters.get("name"):
            qs = qs.filter(username=filters["name"])
        ms = list(qs)
        ids = RosIdMap.bulk_rids(self.kind, [f"m:{m.pk}" for m in ms])
        out = []
        for m in ms:
            row = {".id": ids[f"m:{m.pk}"], "server": "all", "name": m.username, "profile": m.plan.name,
                   "uptime": fmt_duration(m.used_seconds or 0), "bytes-in": "0", "bytes-out": _s(m.used_bytes or 0),
                   "packets-in": "0", "packets-out": "0", "dynamic": "false", "disabled": yesno(not m.active),
                   "comment": m.note or f"TapTap member {m.username}" + (f" · {m.full_name}" if m.full_name else "")}
            lim = member_row_limit(m)
            if lim is not None:
                row["limit-uptime"] = fmt_duration(lim)
            row.update(clock_fields(m))                 # ehs-ends: TapTap checks the box keeps its time
            if m.email:
                row["email"] = m.email
            out.append(row)
        return out

    def rows(self, ctx, filters=None):
        from apps.hotspot.models import Voucher

        from ..align import adopt_member_vouchers
        from ..clock import row_fields as clock_fields
        adopt_member_vouchers()                         # members that came in as codes before: members now
        qs = Voucher.objects.select_related("plan", "batch", "batch__plan").filter(removed_at__isnull=True)
        if filters and filters.get("name"):
            qs = qs.filter(code=filters["name"])
        vs = list(qs)
        ids = RosIdMap.bulk_rids(self.kind, [v.pk for v in vs])
        usage = self._usage(vs) if vs else {}
        out = []
        for v in vs:
            u = usage.get(v.pk, {})
            x = v.ros_extra or {}
            row = {".id": ids[str(v.pk)], "server": x.get("server", "all"), "name": v.code,
                   "password": v.password or v.code, "profile": v.plan.name,
                   "uptime": fmt_duration(max(v.used_seconds, int(u.get("t") or 0))),
                   "bytes-in": _s(int(u.get("up") or 0)), "bytes-out": _s(int(u.get("down") or 0)),
                   "packets-in": "0", "packets-out": "0", "dynamic": "false",
                   "disabled": yesno(v.status == "disabled"),
                   "comment": v.note}
            if v.limit_uptime is not None:
                row["limit-uptime"] = fmt_duration(v.limit_uptime)
            elif v.plan.plan_type == "uptime" and v.plan.minutes:
                row["limit-uptime"] = fmt_duration(v.plan.minutes * 60)
            if v.limit_bytes:
                row["limit-bytes-total"] = _s(v.limit_bytes)
            if v.locked_mac:
                row["mac-address"] = v.locked_mac.upper()
            if x.get("email"):
                row["email"] = x["email"]
            if x.get("address"):
                row["address"] = x["address"]
            if not row["comment"]:
                row.pop("comment")
            if v.source != "taptap":
                row.update(_box_made(v))
            else:
                row.update(clock_fields(v))             # ehs-ends: TapTap checks the box keeps its time
            out.append(row)
        return out + self._member_rows(filters)

    def _apply(self, v, attrs, ctx):
        if "name" in attrs:
            if not attrs["name"] or len(attrs["name"]) > 32:
                raise Trap("failure: name must be 1 to 32 characters on EasyHotSpot")
            v.code = attrs["name"]
        if "password" in attrs:
            v.password = "" if attrs["password"] == v.code else attrs["password"][:64]
        if "profile" in attrs:
            old_plan = v.plan if v.pk and v.plan_id else None
            v.plan = _plan_for_profile(attrs["profile"] or "default")
            if old_plan is not None and old_plan.pk != v.plan_id and v.source != "taptap":
                # TapTap moved a code the box made to another plan: the box's own rules (its price when not sold,
                # the time left when in use) — apps/hotspot/services/plan_swap.py
                from apps.hotspot.services.plan_swap import follow_taptap
                if follow_taptap(v, old_plan, attrs):
                    v._plan_followed = (old_plan.name, v.plan.name)
        before = (v.limit_uptime, v.limit_bytes)
        if "limit-uptime" in attrs:
            sec = parse_duration(attrs["limit-uptime"])
            v.limit_uptime = sec if sec else None
        if "limit-bytes-total" in attrs:
            v.limit_bytes = int(attrs["limit-bytes-total"] or 0) or None
        if "mac-address" in attrs:
            v.locked_mac = (attrs["mac-address"] or "").lower()
            if v.locked_mac == "00:00:00:00:00:00":
                v.locked_mac = ""
        if "comment" in attrs:
            v.note = attrs["comment"][:200]
        if "disabled" in attrs:
            if ros_bool(attrs["disabled"]):
                v.status = "disabled"
            elif v.status == "disabled":
                v.status = "active" if v.first_used_at else "unused"
        extra = dict(v.ros_extra or {})
        for k in ("server", "email", "address", "limit-bytes-in", "limit-bytes-out", "routes"):
            if k in attrs:
                extra[k] = attrs[k]
        v.ros_extra = extra
        if any(k.startswith("ehs-") for k in attrs) and (v.source == "taptap" or not v.batch_id):
            # TapTap's own codes, and codes with no batch yet (brought in from a router): never a box batch
            from ..align import apply_batch
            apply_batch(v, attrs)                       # TapTap's batch and price (ehs-batch, ehs-price)
        more_c = False
        if v.source == "taptap":
            from ..clock import take_voucher
            more_c = take_voucher(v, attrs)             # TapTap's clock: ehs-ends / ehs-time (apps/taptap/clock.py)
        # an ended code comes back only when TapTap really gives it more (a higher limit): that is the TapTap
        # admin adding time. Sending the same limits again (a re-sync, a new router) leaves it ended.
        if v.pk and v.is_ended and v.is_usable_ignoring_status():
            more_t = v.limit_uptime is not None and (before[0] is None or v.limit_uptime > before[0])
            more_b = v.limit_bytes is not None and (before[1] is None or v.limit_bytes > before[1])
            if more_t or more_b or more_c:              # TapTap's clock says time is left: TapTap is in charge
                v._guard_ok = ("taptap-limit", "TapTap")
                v.status = "active" if v.first_used_at else "unused"
                v.ended_at, v.ended_reason = None, ""
                v._taptap_more = (more_t or more_c, more_b)

    def _add_member(self, attrs):
        from apps.hotspot.models import Member, Voucher

        from ..align import apply_member, voucher_to_member
        name = attrs["name"]
        if Member.objects.filter(username__iexact=name).exists():
            raise Trap("failure: already have user with this name for this server")
        v = Voucher.objects.filter(code=name, removed_at__isnull=True).first()
        if v is not None:                              # a code TapTap now makes a member: the same login, a member
            m = voucher_to_member(v, attrs, _plan_for_profile)
        else:
            m = apply_member(Member(plan=_plan_for_profile(attrs.get("profile") or "default")), attrs,
                             _plan_for_profile)
            m.save()
        return RosIdMap.rid(self.kind, f"m:{m.pk}")

    def add(self, ctx, attrs):
        from apps.hotspot.models import Voucher
        from apps.hotspot.services import guard

        from ..align import is_member
        name = attrs.get("name", "")
        if not name:
            raise Trap("missing name")
        if is_member(attrs):
            return self._add_member(attrs)
        old = Voucher.objects.filter(code=name).first()
        if old and old.removed_at:
            # TapTap removed it earlier and sends it again (a re-sync, a new router): the same code comes back
            # with everything it used — never as new
            with guard.acting("TapTap"):
                old.removed_at = None
                self._apply(old, {k: v for k, v in attrs.items() if k != "name"}, ctx)
                old.save()
                if old.is_ended:
                    guard.record(old, "blocked", "TapTap added it again — kept ended, with its old usage.", by="TapTap")
            return RosIdMap.rid(self.kind, old.pk)
        if old:
            raise Trap("failure: already have user with this name for this server")
        v = Voucher(code=name, plan=_plan_for_profile(attrs.get("profile") or "default"), source="taptap",
                    sold=False, price=0)
        self._apply(v, attrs, ctx)
        v.price = v.plan.price
        tomb = guard.tombstone(name)
        if tomb:                                   # deleted after it was used: it may not start again as new
            v.status, v.ended_reason = "exhausted", "ended before it was deleted"
            v.used_seconds = int(tomb.detail.get("used_seconds") or 0)
            v.used_bytes = int(tomb.detail.get("used_bytes") or 0)
        with guard.acting("TapTap"):
            v.save()
        if tomb:
            guard.record(v, "blocked", "TapTap added a code that had ended and was deleted — kept ended.", by="TapTap")
        return RosIdMap.rid(self.kind, v.pk)

    def _get(self, rid):
        from apps.hotspot.models import Member, Voucher
        key = RosIdMap.key_for(self.kind, rid) if str(rid).startswith("*") else None
        if key and key.startswith("m:"):
            m = Member.objects.filter(pk=key[2:]).first()
            if not m:
                raise Trap("no such item")
            return m
        v = Voucher.objects.filter(pk=key).first() if key else \
            Voucher.objects.filter(code=rid, removed_at__isnull=True).first()
        if not v and not key:
            v = Member.objects.filter(username=rid).first()
        if not v:
            raise Trap("no such item")
        return v

    def _set_member(self, m, attrs):
        from apps.hotspot.services.auth import close_session

        from ..align import apply_member
        apply_member(m, attrs, _plan_for_profile)
        m.save()
        if not m.active:
            for s in m.sessions.filter(status="active"):
                close_session(s, "disabled by TapTap")

    def set(self, ctx, rid, attrs):
        from apps.hotspot.models import Member
        from apps.hotspot.services import guard
        from apps.hotspot.services.auth import close_session

        from ..align import is_member, voucher_to_member
        batches = set()
        for one in str(rid).split(","):
            v = self._get(one)
            if isinstance(v, Member):
                self._set_member(v, attrs)
                continue
            if v.source == "taptap" and is_member(attrs, v.plan.name, v.note):
                voucher_to_member(v, attrs, _plan_for_profile)       # TapTap made this code a member
                continue
            self._apply(v, attrs, ctx)
            with guard.acting("TapTap"):
                v.save()
            more = getattr(v, "_taptap_more", None)
            if more:
                guard.record(v, "time_added" if more[0] else "data_added",
                             "TapTap's time says it has time left — it can be used again."
                             if "ehs-ends" in attrs else "TapTap raised its limit — it can be used again.", by="TapTap")
            moved = getattr(v, "_plan_followed", None)
            if moved:
                guard.record(v, "plan", f"Plan {moved[0]} → {moved[1]} by TapTap.", by="TapTap",
                             detail={"from": moved[0], "to": moved[1]})
                batches.add(v.batch_id)
            if v.status == "disabled":
                for s in v.sessions.filter(status="active"):
                    close_session(s, "disabled by TapTap")
        if batches:
            from apps.hotspot.services.plan_swap import settle_batches
            settle_batches(batches)                     # TapTap moved the whole batch: it is the new plan's batch

    def remove(self, ctx, rid):
        from apps.hotspot.services import guard
        from apps.hotspot.services.auth import close_session
        from apps.hotspot.models import Member
        for one in str(rid).split(","):
            v = self._get(one)
            for s in v.sessions.filter(status="active"):
                close_session(s, "removed by TapTap")
            if isinstance(v, Member):                   # a member TapTap removed: gone from the box too
                v.delete()
                continue
            if v.first_used_at or v.used_seconds or v.used_bytes or v.is_ended or v.sessions.exists():
                # used: kept out of sight (and out of every router) so the code can't come back as new
                v.removed_at = timezone.now()
                with guard.acting("TapTap"):
                    v.save(update_fields=["removed_at", "updated"])
                guard.evict_soon([v.code])
            else:
                with guard.acting("TapTap"):
                    v.delete()

    def verb(self, ctx, verb, attrs):
        if verb == "reset-counters":
            from apps.hotspot.services import guard
            for one in str(attrs.get(".id", "")).split(","):
                if one:
                    v = self._get(one)
                    if not hasattr(v, "is_ended"):     # a member: its counters start again each renewal
                        v.used_seconds, v.used_bytes, v.period_start = 0, 0, timezone.now()
                        v.save(update_fields=["used_seconds", "used_bytes", "period_start"])
                        continue
                    if not (v.used_seconds or v.used_bytes or v.first_used_at or v.is_ended):
                        continue                    # nothing to reset
                    # resetting makes a used code new again: Hotspot settings decide (ask the admin by default)
                    guard.request(v, "reset", "TapTap", "reset its counters (it would be like new again)",
                                  {"used_seconds": v.used_seconds, "used_bytes": v.used_bytes})
            return None
        raise Trap("no such command")


class HotspotActive(Menu):
    kind = "hs-active"

    def rows(self, ctx):
        from apps.hotspot.models import HotspotSettings, Session
        hs = HotspotSettings.get()
        ss = list(Session.objects.filter(status="active").select_related("voucher__plan", "member__plan", "network"))
        ids = RosIdMap.bulk_rids(self.kind, [s.pk for s in ss])
        out = []
        now = timezone.now()
        for s in ss:
            owner = s.voucher or s.member
            left = owner.seconds_left() if owner else max(0, hs.trial_minutes * 60 - s.seconds)
            user = s.voucher.code if s.voucher else (s.member.username if s.member else f"T-{s.mac}")
            row = {".id": ids[str(s.pk)], "server": s.network.name if s.network else "hotspot1", "user": user,
                   "domain": "", "address": s.ip, "mac-address": (s.mac or "").upper(),
                   "login-by": "cookie" if s.user_agent == "" else "http-chap",
                   "uptime": fmt_duration((now - s.started_at).total_seconds()),
                   "idle-time": fmt_duration((now - s.last_activity).total_seconds()),
                   "keepalive-timeout": "2m", "bytes-in": _s(s.bytes_up), "bytes-out": _s(s.bytes_down),
                   "packets-in": "0", "packets-out": "0", "radius": "false", "blocked": "false"}
            if left is not None:
                row["session-time-left"] = fmt_duration(left)
            out.append(row)
        return out

    def remove(self, ctx, rid):
        from apps.hotspot.models import Session
        from apps.hotspot.services.auth import close_session
        for one in str(rid).split(","):
            key = RosIdMap.key_for(self.kind, one)
            s = Session.objects.filter(pk=key, status="active").first() if key else None
            if not s:
                raise Trap("no such item")
            close_session(s, "removed by TapTap")


class HotspotHosts(Menu):
    kind = "hs-host"

    def rows(self, ctx):
        from apps.hotspot.models import MacRule, Session
        active = {s.mac: s for s in Session.objects.filter(status="active") if s.mac}
        bypass = set(MacRule.objects.filter(action="bypass").values_list("mac", flat=True))
        try:
            from agent import client as agent
            neigh = agent.call("neighbors", timeout=5) or []
        except Exception:
            neigh = []
        from apps.network.models import Network
        hs_nets = [ipaddress.IPv4Interface(n.cidr).network for n in Network.objects.filter(zone="hotspot")]
        rows, seen = [], set()
        for n in neigh:
            try:
                if not any(ipaddress.IPv4Address(n["ip"]) in net for net in hs_nets):
                    continue
            except ValueError:
                continue
            mac = n["mac"].lower()
            seen.add(mac)
            s = active.get(mac)
            rows.append({"mac": mac, "ip": n["ip"], "auth": bool(s), "bypassed": mac in bypass, "s": s})
        for mac, s in active.items():
            if mac not in seen:
                rows.append({"mac": mac, "ip": s.ip, "auth": True, "bypassed": mac in bypass, "s": s})
        ids = RosIdMap.bulk_rids(self.kind, [r["mac"] for r in rows])
        return [{".id": ids[r["mac"]], "mac-address": r["mac"].upper(), "address": r["ip"], "to-address": r["ip"],
                 "server": "hotspot1", "authorized": yesno(r["auth"]), "bypassed": yesno(r["bypassed"]),
                 "blocked": "false", "dynamic": "true", "uptime": fmt_duration((timezone.now() - r["s"].started_at).total_seconds()) if r["s"] else "0s",
                 "bytes-in": _s(r["s"].bytes_up if r["s"] else 0), "bytes-out": _s(r["s"].bytes_down if r["s"] else 0)}
                for r in rows]

    def remove(self, ctx, rid):
        from apps.hotspot.models import Session
        from apps.hotspot.services.auth import close_session
        for one in str(rid).split(","):
            mac = RosIdMap.key_for(self.kind, one)
            for s in Session.objects.filter(status="active", mac=mac):
                close_session(s, "host removed by TapTap")


class HotspotCookies(Menu):
    kind = "hs-cookie"

    def rows(self, ctx):
        from apps.hotspot.models import Voucher
        rows = []
        for v in Voucher.objects.filter(status="active").exclude(bound_macs=[]):
            for mac in v.bound_macs:
                rows.append((f"{v.pk}|{mac}", v, mac))
        ids = RosIdMap.bulk_rids(self.kind, [k for k, _, _ in rows])
        return [{".id": ids[k], "user": v.code, "domain": "", "mac-address": mac.upper(),
                 "expires-in": fmt_duration(v.seconds_left() or 259200)} for k, v, mac in rows]

    def remove(self, ctx, rid):
        from apps.hotspot.models import Voucher
        for one in str(rid).split(","):
            key = RosIdMap.key_for(self.kind, one)
            if not key:
                raise Trap("no such item")
            vid, mac = key.split("|", 1)
            v = Voucher.objects.filter(pk=vid).first()
            if v:
                v.bound_macs = [m for m in v.bound_macs if m != mac]
                v.save(update_fields=["bound_macs", "updated"])


class IpBindings(Menu):
    kind = "hs-binding"

    def rows(self, ctx):
        from apps.hotspot.models import MacRule
        rules = list(MacRule.objects.all())
        ids = RosIdMap.bulk_rids(self.kind, [r.pk for r in rules])
        return [{".id": ids[str(r.pk)], "mac-address": r.mac.upper(), "address": "0.0.0.0", "to-address": "0.0.0.0",
                 "server": "all", "type": "bypassed" if r.action == "bypass" else "blocked", "comment": r.comment,
                 "disabled": "false"} for r in rules]

    def add(self, ctx, attrs):
        from apps.hotspot.models import MacRule
        mac = (attrs.get("mac-address") or "").lower()
        if not mac:
            raise Trap("EasyHotSpot binds devices by MAC address — mac-address is required")
        typ = attrs.get("type", "regular")
        if typ == "regular":
            raise Trap("type=regular has no effect on EasyHotSpot; use bypassed or blocked")
        if ros_bool(attrs.get("disabled", "no")):
            raise Trap("disabled bindings are not stored on EasyHotSpot")
        r, _ = MacRule.objects.update_or_create(mac=mac, defaults={"action": "bypass" if typ == "bypassed" else "block",
                                                                   "comment": attrs.get("comment", "TapTap")[:120]})
        _schedule_apply()
        return RosIdMap.rid(self.kind, r.pk)

    def _get(self, rid):
        from apps.hotspot.models import MacRule
        key = RosIdMap.key_for(self.kind, rid)
        r = MacRule.objects.filter(pk=key).first() if key else None
        if not r:
            raise Trap("no such item")
        return r

    def set(self, ctx, rid, attrs):
        r = self._get(rid)
        if ros_bool(attrs.get("disabled", "no")):
            r.delete()
        else:
            if "type" in attrs and attrs["type"] in ("bypassed", "blocked"):
                r.action = "bypass" if attrs["type"] == "bypassed" else "block"
            if "mac-address" in attrs:
                r.mac = attrs["mac-address"].lower()
            if "comment" in attrs:
                r.comment = attrs["comment"][:120]
            r.save()
        _schedule_apply()

    def remove(self, ctx, rid):
        for one in str(rid).split(","):
            self._get(one).delete()
        _schedule_apply()


class WalledGardenMenu(Menu):
    """Allow entries are the box's walled garden (free sites before login). Deny entries — TapTap's "keep phone
    connection tests behind the login page" rules — need nothing on the box (everything not allowed waits for a
    login): they are only kept so TapTap finds and replaces them, and never become free sites."""
    kind = "hs-walled"
    DENY = "/ip/hotspot/walled-garden#deny"

    def rows(self, ctx):
        from apps.hotspot.models import WalledGarden
        ws = list(WalledGarden.objects.all())
        deny = list(RosObject.objects.filter(path=self.DENY))
        ids = RosIdMap.bulk_rids(self.kind, [w.pk for w in ws] + [f"deny:{o.pk}" for o in deny])
        out = [{".id": ids[f"deny:{o.pk}"], "action": "deny", "server": "all", "disabled": "false",
                **{k: _s(v) for k, v in o.data.items() if k not in (".id", "action")}} for o in deny]
        return out + [{".id": ids[str(w.pk)], "dst-host": w.entry, "action": "allow", "server": "all",
                       "disabled": yesno(not w.enabled), "comment": w.comment} for w in ws]

    def add(self, ctx, attrs):
        from apps.hotspot.models import WalledGarden
        host = attrs.get("dst-host") or attrs.get("dst-address")
        if not host:
            raise Trap("dst-host is required")
        if str(attrs.get("action", "allow")).lower() in ("deny", "reject", "drop"):
            o = RosObject.objects.create(path=self.DENY, data={k: v for k, v in attrs.items()
                                                                if k not in (".id", "place-before")})
            return RosIdMap.rid(self.kind, f"deny:{o.pk}")
        w = WalledGarden.objects.create(entry=host[:253], comment=attrs.get("comment", "TapTap")[:120],
                                        enabled=not ros_bool(attrs.get("disabled", "no")))
        _schedule_apply()
        return RosIdMap.rid(self.kind, w.pk)

    def remove(self, ctx, rid):
        from apps.hotspot.models import WalledGarden
        allow = False
        for one in str(rid).split(","):
            key = RosIdMap.key_for(self.kind, one) or ""
            if key.startswith("deny:"):
                RosObject.objects.filter(pk=key[5:], path=self.DENY).delete()
            elif key:
                WalledGarden.objects.filter(pk=key).delete()
                allow = True
        if allow:
            _schedule_apply()


def _schedule_apply():
    """Bindings / walled garden live in the firewall: re-apply shortly (debounced)."""
    from django.core.cache import cache
    if cache.add("ehs:taptap:apply", 1, 10):
        try:
            from .tasks_glue import delayed_apply
            delayed_apply()
        except Exception:
            pass


# ----------------------------------------------------------------- system
class Identity(Menu):
    def rows(self, ctx):
        from apps.core.models import ApplianceSettings
        return [{"name": ApplianceSettings.get().hostname}]

    def verb(self, ctx, verb, attrs):
        if verb == "set" and attrs.get("name"):
            from apps.core.models import ApplianceSettings
            ApplianceSettings.objects.update(hostname=attrs["name"][:63])
            return None
        raise Trap("no such command")


class Resource(Menu):
    def rows(self, ctx):
        vm = psutil.virtual_memory()
        du = psutil.disk_usage("/")
        return [{"uptime": fmt_duration(time.time() - BOOT_TIME), "version": ROS_VERSION,
                 "build-time": "2026-12-01 00:00:00", "factory-software": "7.16",
                 "free-memory": _s(vm.available), "total-memory": _s(vm.total), "cpu": platform.processor() or "x86_64",
                 "cpu-count": _s(psutil.cpu_count()), "cpu-frequency": _s(int((psutil.cpu_freq() or type("f", (), {"current": 0})).current)),
                 "cpu-load": _s(int(psutil.cpu_percent(0.2))), "free-hdd-space": _s(du.free), "total-hdd-space": _s(du.total),
                 "architecture-name": "x86_64", "board-name": "EasyHotSpot", "platform": "EasyHotSpot",
                 "write-sect-since-reboot": "0", "write-sect-total": "0"}]


class Routerboard(Menu):
    def rows(self, ctx):
        mid = ""
        try:
            mid = open("/etc/machine-id").read().strip()[:12].upper()
        except OSError:
            pass
        return [{"routerboard": "false", "model": "EasyHotSpot x86", "serial-number": mid or "EHS0001",
                 "firmware-type": "x86", "factory-firmware": settings.VERSION, "current-firmware": settings.VERSION,
                 "upgrade-firmware": settings.VERSION}]


class Clock(Menu):
    def rows(self, ctx):
        now = timezone.localtime()
        return [{"time": now.strftime("%H:%M:%S"), "date": now.strftime("%Y-%m-%d"), "time-zone-name": settings.TIME_ZONE,
                 "time-zone-autodetect": "false", "gmt-offset": now.strftime("%z")[:3] + ":" + now.strftime("%z")[3:],
                 "dst-active": "false"}]

    def verb(self, ctx, verb, attrs):
        if verb == "set":
            return None   # the box keeps time with NTP (chrony); accepted for compatibility
        raise Trap("no such command")


class Users(Menu):
    kind = "user"

    def rows(self, ctx):
        us = list(RosApiUser.objects.all())
        ids = RosIdMap.bulk_rids(self.kind, [u.pk for u in us])
        return [{".id": ids[str(u.pk)], "name": u.name, "group": u.group, "address": u.address, "disabled": yesno(u.disabled),
                 "comment": u.comment, "last-logged-in": u.last_login_at.strftime("%Y-%m-%d %H:%M:%S") if u.last_login_at else ""}
                for u in us]

    def _need_full(self, ctx):
        if ctx.user.group != "full":
            raise Trap("not enough permissions (9)")

    def add(self, ctx, attrs):
        self._need_full(ctx)
        if RosApiUser.objects.filter(name=attrs.get("name", "")).exists() or not attrs.get("name"):
            raise Trap("failure: user with the same name already exists")
        u = RosApiUser(name=attrs["name"], group=attrs.get("group", "full"), address=attrs.get("address", ""),
                       comment=attrs.get("comment", ""), disabled=ros_bool(attrs.get("disabled", "no")))
        u.set_password(attrs.get("password", ""))
        u.save()
        return RosIdMap.rid(self.kind, u.pk)

    def _get(self, rid):
        key = RosIdMap.key_for(self.kind, rid) if str(rid).startswith("*") else None
        u = RosApiUser.objects.filter(pk=key).first() if key else RosApiUser.objects.filter(name=rid).first()
        if not u:
            raise Trap("no such item")
        return u

    def set(self, ctx, rid, attrs):
        self._need_full(ctx)
        u = self._get(rid)
        for k in ("group", "address", "comment"):
            if k in attrs:
                setattr(u, k, attrs[k])
        if "disabled" in attrs:
            u.disabled = ros_bool(attrs["disabled"])
        if "password" in attrs:
            u.set_password(attrs["password"])
        if "name" in attrs:
            u.name = attrs["name"]
        u.save()

    def remove(self, ctx, rid):
        self._need_full(ctx)
        u = self._get(rid)
        if u == ctx.user:
            raise Trap("cannot remove yourself")
        u.delete()


class UserGroups(Menu):
    def rows(self, ctx):
        pol = "local,telnet,ssh,ftp,reboot,read,write,policy,test,winbox,password,web,sniff,sensitive,api,romon,rest-api"
        return [{".id": "*1", "name": "read", "policy": "local,read,test,api,!write,!policy"},
                {".id": "*2", "name": "write", "policy": "local,read,write,test,api,!policy"},
                {".id": "*3", "name": "full", "policy": pol}] + [
                {".id": f"*{10 + i:X}", "name": o.data.get("name", ""), "policy": o.data.get("policy", "")}
                for i, o in enumerate(RosObject.objects.filter(path="/user/group"))]

    def add(self, ctx, attrs):
        return Generic("/user/group").add(ctx, attrs)

    def set(self, ctx, rid, attrs):
        if rid in ("*1", "*2", "*3"):
            return None
        return Generic("/user/group").set(ctx, rid, attrs)


# ---------------------------------------------------------------- network
def _ifaces():
    stats, addrs, io = psutil.net_if_stats(), psutil.net_if_addrs(), psutil.net_io_counters(pernic=True)
    out = []
    for name in sorted(stats):
        if name == "lo":
            continue
        st = stats[name]
        mac = next((a.address for a in addrs.get(name, []) if a.family == psutil.AF_LINK), "")
        typ = "ether"
        if name.startswith("br"):
            typ = "bridge"
        elif name.startswith(("wg", "taptap")):
            typ = "wg"
        elif name.startswith("vlan") or "." in name:
            typ = "vlan"
        elif name.startswith("ppp"):
            typ = "pppoe-out"
        elif name.startswith("ifb"):
            continue
        c = io.get(name)
        out.append({"name": name, "type": typ, "mtu": _s(st.mtu), "actual-mtu": _s(st.mtu), "mac-address": mac.upper(),
                    "running": yesno(st.isup), "disabled": "false", "rx-byte": _s(c.bytes_recv if c else 0),
                    "tx-byte": _s(c.bytes_sent if c else 0), "rx-packet": _s(c.packets_recv if c else 0),
                    "tx-packet": _s(c.packets_sent if c else 0), "speed": f"{st.speed}Mbps" if st.speed else ""})
    return out


class Interfaces(Menu):
    kind = "iface"

    def __init__(self, only=None):
        self.only = only

    def rows(self, ctx):
        rows = [r for r in _ifaces() if not self.only or r["type"] in self.only]
        ids = RosIdMap.bulk_rids(self.kind, [r["name"] for r in rows])
        return [{".id": ids[r["name"]], **r} for r in rows]

    def set(self, ctx, rid, attrs):
        raise Trap("ports are configured in EasyHotSpot (Network › Interfaces); refused to keep the box reachable")


class Addresses(Menu):
    def rows(self, ctx):
        out, i = [], 1
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo":
                continue
            for a in addrs:
                if a.family == 2 and a.netmask:
                    iface = ipaddress.IPv4Interface(f"{a.address}/{a.netmask}")
                    out.append({".id": f"*{i:X}", "address": str(iface.with_prefixlen), "network": str(iface.network.network_address),
                                "interface": name, "actual-interface": name, "disabled": "false", "dynamic": "false"})
                    i += 1
        for r in _mt_rows("addresses"):                     # the MikroTiks' hotspot addresses (see mikrotik_views)
            with contextlib.suppress(ValueError):
                r["network"] = str(ipaddress.IPv4Interface(r["address"]).network.network_address)
            out.append({**r, "actual-interface": r.get("interface", ""), "dynamic": "true",
                        "disabled": r.get("disabled") or "false"})
        return out


class Routes(Menu):
    def rows(self, ctx):
        try:
            data = json.loads(subprocess.run(["ip", "-j", "route", "show"], capture_output=True, text=True, timeout=5).stdout or "[]")
        except Exception:
            data = []
        out = []
        for i, r in enumerate(data, 1):
            dst = r.get("dst", "")
            dst = "0.0.0.0/0" if dst == "default" else (dst if "/" in dst else f"{dst}/32")
            row = {".id": f"*{i:X}", "dst-address": dst, "gateway": r.get("gateway", r.get("dev", "")),
                   "distance": _s(r.get("metric", 1) if r.get("metric", 0) < 255 else 1), "active": "true",
                   "dynamic": yesno(r.get("protocol") in ("kernel", "dhcp")), "static": yesno(r.get("protocol") not in ("kernel", "dhcp")),
                   "routing-table": "main", "immediate-gw": f"{r.get('gateway', '')}%{r.get('dev', '')}".strip("%"),
                   "disabled": "false"}
            if r.get("protocol") == "kernel":
                row["connect"] = "true"
            out.append(row)
        return out


class DhcpClients(Menu):
    def rows(self, ctx):
        from apps.network.models import WanLink
        out = []
        addrs = psutil.net_if_addrs()
        for i, w in enumerate(WanLink.objects.filter(proto="dhcp"), 1):
            ip = next((a for a in addrs.get(w.iface, []) if a.family == 2), None)
            out.append({".id": f"*{i:X}", "interface": w.iface, "status": "bound" if ip else "searching...",
                        "address": f"{ip.address}/{ipaddress.IPv4Network(f'0.0.0.0/{ip.netmask}').prefixlen}" if ip else "",
                        "gateway": w.gateway or "", "add-default-route": "yes", "use-peer-dns": "no", "disabled": yesno(not w.enabled),
                        "comment": w.name})
        return out


class DhcpServers(Menu):
    def rows(self, ctx):
        from apps.network.models import Network
        return [{".id": f"*{i:X}", "name": n.name, "interface": n.iface, "address-pool": f"pool-{n.name}",
                 "lease-time": n.lease_time, "disabled": yesno(not n.dhcp_enabled), "authoritative": "yes"}
                for i, n in enumerate(Network.objects.all(), 1)]


class Pools(Menu):
    def rows(self, ctx):
        from apps.network.models import Network
        return [{".id": f"*{i:X}", "name": f"pool-{n.name}", "ranges": f"{n.dhcp_start}-{n.dhcp_end}"}
                for i, n in enumerate(Network.objects.filter(dhcp_enabled=True), 1)]


class Leases(Menu):
    def rows(self, ctx):
        from apps.network.services import read_leases
        out = []
        for i, l in enumerate(read_leases(), 1):
            left = (l["expires"] - timezone.now()).total_seconds() if l["expires"] else 0
            out.append({".id": f"*{i:X}", "address": l["ip"], "mac-address": l["mac"].upper(), "host-name": l["hostname"],
                        "status": "bound", "expires-after": fmt_duration(left), "dynamic": "true", "server": "dhcp1",
                        "active-address": l["ip"], "active-mac-address": l["mac"].upper()})
        return out


class Arp(Menu):
    def rows(self, ctx):
        try:
            from agent import client as agent
            neigh = agent.call("neighbors", timeout=5) or []
        except Exception:
            neigh = []
        return [{".id": f"*{i:X}", "address": n["ip"], "mac-address": n["mac"].upper(), "interface": n["iface"],
                 "dynamic": "true", "complete": yesno(n.get("state") not in ("FAILED", "INCOMPLETE"))}
                for i, n in enumerate(neigh, 1)]


class Neighbors(Menu):
    def rows(self, ctx):
        from apps.devices.models import Device
        out = []
        for i, d in enumerate(Device.objects.exclude(kind__in=["client", "gateway"]).exclude(mac="")[:500], 1):
            out.append({".id": f"*{i:X}", "interface": d.uplink_port or "ether1", "address": d.ip or "",
                        "mac-address": d.mac.upper(), "identity": d.name, "platform": d.vendor or "",
                        "board": d.model or "", "version": d.firmware or "", "discovered-by": "mndp,lldp"})
        return out


class Bridges(Menu):
    def rows(self, ctx):
        from apps.network.models import Bridge
        return [{".id": f"*{i:X}", "name": b.name, "protocol-mode": "rstp" if b.stp else "none", "disabled": "false"}
                for i, b in enumerate(Bridge.objects.all(), 1)]


class BridgePorts(Menu):
    def rows(self, ctx):
        from apps.network.models import Bridge
        out, i = [], 1
        for b in Bridge.objects.all():
            for p in b.port_list():
                out.append({".id": f"*{i:X}", "interface": p, "bridge": b.name, "disabled": "false", "horizon": "none",
                            "isolated": yesno(b.isolate_ports)})
                i += 1
        return out


MT_BASE = 0x1000       # ids of the MikroTiks' hotspot rows the box shows TapTap: *1000 upwards, never the box's own


def mikrotik_views():
    """The hotspots of the MikroTiks this box serves (RADIUS) — they do the routing for their customers, so
    TapTap must see them: their login address is where TapTap's online page and QR codes send phones.
    Names and interfaces carry a prefix (mt1-…) so they never collide with the box's own."""
    try:
        from apps.mikrotik.models import MikroTik
        out = []
        for i, mt in enumerate(MikroTik.objects.filter(enabled=True, mode="hotspot").order_by("created"), 1):
            view = (mt.setup or {}).get("hotspot_view")
            if view and view.get("servers"):
                out.append((i, mt, view))
        return out
    except Exception:                                       # noqa: BLE001
        return []


def _mt_rows(kind):
    out, n = [], 0
    for i, mt, view in mikrotik_views():
        pre = f"mt{i}-"
        for r in view.get(kind) or []:
            row = dict(r)
            for k in ("name", "interface", "profile"):
                if row.get(k):
                    row[k] = pre + row[k]
            if kind == "servers":
                row["comment"] = f"MikroTik {mt.name} (served by EasyHotSpot)"
            row[".id"] = f"*{MT_BASE + n:X}"
            n += 1
            out.append(row)
    return out


def _is_mt(rid):
    try:
        return int(str(rid).lstrip("*"), 16) >= MT_BASE
    except ValueError:
        return False


class HotspotServers(Menu):
    def rows(self, ctx):
        from apps.network.models import Network
        return [{".id": f"*{i:X}", "name": n.name, "interface": n.iface, "address-pool": f"pool-{n.name}",
                 "profile": "hsprof1", "idle-timeout": "5m", "keepalive-timeout": "none", "disabled": "false"}
                for i, n in enumerate(Network.objects.filter(zone="hotspot"), 1)] + _mt_rows("servers")

    def verb(self, ctx, verb, attrs):
        if verb == "reset-html":
            # MikroTik's default pages: on the box that is EasyHotSpot's own page (TapTap's are kept in the library)
            from apps.hotspot import designs
            designs.flash_reset()
            return None
        raise Trap("no such command")


class HotspotProfiles(Menu):
    def rows(self, ctx):
        from apps.hotspot.models import HotspotSettings
        hs = HotspotSettings.get()
        return [{".id": "*1", "name": "hsprof1", "dns-name": hs.portal_host, "html-directory": "flash/hotspot",
                 "login-by": "cookie,http-chap,http-pap,mac-cookie", "http-cookie-lifetime": "3d", "use-radius": "no",
                 "hotspot-address": ""}] + _mt_rows("profiles")

    def set(self, ctx, rid, attrs):
        rid = ",".join(x for x in str(rid).split(",") if not _is_mt(x))   # a MikroTik's own profile stays its own
        if not rid:
            return None
        if "dns-name" in attrs:
            from apps.hotspot.models import HotspotSettings
            HotspotSettings.objects.update(portal_host=attrs["dns-name"][:100])
            Generic("/ip/dns/static")._changed()      # TapTap's friendly name goes on to the MikroTiks
        return None


class Dns(Menu):
    def rows(self, ctx):
        from apps.network.models import NetworkSettings
        ns = NetworkSettings.get()
        return [{"servers": ns.dns_upstream, "allow-remote-requests": "true", "cache-size": f"{ns.dns_cache_size}KiB",
                 "dynamic-servers": ""}]

    def verb(self, ctx, verb, attrs):
        if verb == "set":
            from apps.network.models import NetworkSettings
            ns = NetworkSettings.get()
            if attrs.get("servers"):
                ns.dns_upstream = attrs["servers"]
                ns.save()
            return None
        raise Trap("no such command")


class AddressLists(Menu):
    """The box's address lists (Security › Firewall). A list TapTap names the MikroTik way (TT-APP-12) is kept as
    tt_app_12 and shown back under its own name; entries may be site names (App control) — the box's DNS fills in
    their addresses."""
    kind = "addrlist"

    @staticmethod
    def _shown(al):
        d = al.description or ""
        return d[len("TapTap: "):] if d.startswith("TapTap: ") else al.name

    def rows(self, ctx):
        from apps.firewall.models import AddressList
        rows = []
        for al in AddressList.objects.all():
            for e in al.entry_list():
                rows.append((f"{al.name}|{e}", self._shown(al), e))
        ids = RosIdMap.bulk_rids(self.kind, [k for k, _, _ in rows])
        return [{".id": ids[k], "list": l, "address": e, "disabled": "false", "dynamic": "false"} for k, l, e in rows]

    def add(self, ctx, attrs):
        from django.core.exceptions import ValidationError

        from apps.firewall.models import AddressList

        from ..appctl import al_name
        shown = (attrs.get("list") or "taptap").strip()
        name = al_name(shown)
        addr = (attrs.get("address") or "").strip()
        if not addr:
            raise Trap("address is required")
        desc = f"TapTap: {shown}" if shown != name else "Managed from TapTap"
        al, _ = AddressList.objects.get_or_create(name=name, defaults={"description": desc[:120]})
        if addr not in al.entry_list():
            before = al.entries
            al.entries = (al.entries.rstrip() + "\n" + addr).strip()
            try:
                al.full_clean()
            except ValidationError as e:
                al.entries = before
                raise Trap(f"{addr}: not an address, network or site name ({'; '.join(e.messages)[:120]})") from None
            al.save()
        _schedule_apply()
        return RosIdMap.rid(self.kind, f"{name}|{addr}")

    def remove(self, ctx, rid):
        from apps.firewall.models import AddressList
        for one in str(rid).split(","):
            key = RosIdMap.key_for(self.kind, one)
            if not key:
                raise Trap("no such item")
            name, addr = key.split("|", 1)
            al = AddressList.objects.filter(name=name).first()
            if al:
                al.entries = "\n".join(l for l in al.entries.splitlines() if l.split("#")[0].strip() != addr)
                if not al.entry_list() and (al.description or "").startswith("TapTap: "):
                    al.delete()                          # TapTap's own list, now empty
                else:
                    al.save()
        _schedule_apply()


def queue_limit_for(ip):
    """(down_kbps, up_kbps) of an enabled static /queue simple whose target is this IP, else None."""
    ip = str(ip)
    for o in RosObject.objects.filter(path="/queue/simple"):
        d = o.data
        if ros_bool(str(d.get("disabled", "false"))):
            continue
        targets = [t.strip().split("/")[0] for t in str(d.get("target", "")).split(",") if t.strip()]
        if ip in targets and d.get("max-limit"):
            up, down = parse_rate(str(d["max-limit"]))
            return down, up
    return None


class SimpleQueues(Menu):
    """Per-client shaper queues (dynamic, one per logged-in client) plus static queues.

    Static queues — what TapTap's "limit", "speed_queues" and fair-usage commands add — are
    real here: a queue whose target is a client's IP sets that client's speed on the shaper
    (now, and again at each new login), and removing it gives the plan speed back."""
    store = None

    def __init__(self):
        self.store = Generic("/queue/simple")

    def rows(self, ctx):
        from apps.hotspot.models import Session
        out = [{**r, "dynamic": "false"} for r in self.store.rows(ctx)]
        for i, s in enumerate(Session.objects.filter(status="active").select_related("voucher", "member"), 1):
            out.append({".id": f"*{0xF0000 + i:X}", "name": f"<hotspot-{s.label}>", "target": f"{s.ip}/32",
                        "max-limit": f"{s.up_kbps * 1000}/{s.down_kbps * 1000}", "dynamic": "true", "disabled": "false",
                        "rate": f"{s.rate_up_bps}/{s.rate_down_bps}"})
        return out

    def _targets(self, rid):
        out = set()
        for one in str(rid).split(","):
            try:
                o = self.store._get(one)
            except Trap:
                continue
            out.update(t.strip().split("/")[0] for t in str(o.data.get("target", "")).split(",") if t.strip())
        return out

    def _enforce(self, ips):
        from apps.hotspot.models import Session
        from apps.hotspot.services.auth import _rates
        from agent import client as agent
        for s in Session.objects.filter(status="active", ip__in=list(ips)).select_related("voucher__plan", "member__plan"):
            lim = queue_limit_for(s.ip)
            if lim is None:
                owner = s.voucher if s.voucher_id else s.member if s.member_id else None
                plan = getattr(owner, "plan", None)
                if plan is None:
                    continue
                down, up, _ = _rates(plan, getattr(owner, "used_bytes", 0) or 0)
            else:
                down, up = lim
            if (down, up) != (s.down_kbps, s.up_kbps):
                s.down_kbps, s.up_kbps = down, up
                s.save(update_fields=["down_kbps", "up_kbps"])
                agent.call("hs_set_rate", ip=s.ip, down_kbps=down, up_kbps=up)

    def add(self, ctx, attrs):
        if not attrs.get("target"):
            raise Trap("failure: target is required")
        if attrs.get("name") and RosObject.objects.filter(path="/queue/simple", data__name=attrs["name"]).exists():
            raise Trap("failure: already have such name")
        rid = self.store.add(ctx, attrs)
        self._enforce(self._targets(rid))
        return rid

    def set(self, ctx, rid, attrs):
        if str(rid).startswith("*F"):
            raise Trap("failure: dynamic queues are managed by the hotspot")
        before = self._targets(rid)
        self.store.set(ctx, rid, attrs)
        self._enforce(before | self._targets(rid))

    def remove(self, ctx, rid):
        if str(rid).startswith("*F"):
            raise Trap("failure: dynamic queues are managed by the hotspot")
        before = self._targets(rid)
        self.store.remove(ctx, rid)
        self._enforce(before)


class Logs(Menu):
    def rows(self, ctx):
        from apps.core.models import AuditLog
        out = []
        for i, l in enumerate(reversed(list(AuditLog.objects.all()[:200])), 1):
            out.append({".id": f"*{i:X}", "time": timezone.localtime(l.created).strftime("%Y-%m-%d %H:%M:%S"),
                        "topics": "system,info", "message": f"{l.action} {l.object_type} {l.object_repr}".strip()})
        return out


class Files(Menu):
    """Backups, and the hotspot folder TapTap's Portal Studio fills (flash/hotspot/…)."""

    def rows(self, ctx):
        from apps.backup.models import BackupFile
        from apps.hotspot import designs
        out = [{"name": b.filename, "type": "backup", "size": _s(b.size),
                "creation-time": timezone.localtime(b.created).strftime("%Y-%m-%d %H:%M:%S")}
               for b in BackupFile.objects.all()]
        out += [{"name": "flash/hotspot", "type": "directory", "size": "0"}] + designs.folder_rows()
        return [{".id": f"*{i:X}", **r} for i, r in enumerate(out, 1)]

    def remove(self, ctx, rid):
        from apps.hotspot import designs
        rows = {r[".id"]: r["name"] for r in self.rows(ctx)}
        for one in str(rid).split(","):
            name = rows.get(one) or one
            if name == "flash/hotspot":
                designs.flash_reset()
            elif designs.hotspot_name(name):
                designs.flash_remove(designs.hotspot_name(name))
            else:
                raise Trap("backups are managed by EasyHotSpot (System › Backup)")


class Generic(Menu):
    """Stores anything else (scheduler entries, scripts, services, firewall extras TapTap may add)."""

    def __init__(self, path):
        self.path = path
        self.kind = "gen:" + path

    def rows(self, ctx):
        objs = list(RosObject.objects.filter(path=self.path))
        ids = RosIdMap.bulk_rids(self.kind, [o.pk for o in objs])
        return [{".id": ids[str(o.pk)], **{k: _s(v) for k, v in o.data.items() if not k.startswith("_")}} for o in objs]

    def _changed(self):
        """TapTap's login addresses (/ip dns static … "TapTap login address") go on to every MikroTik the box
        serves, pointing at that router's own hotspot address."""
        if self.path == "/ip/dns/static":
            def go():
                with contextlib.suppress(Exception):
                    from apps.mikrotik.tasks import keep_login_names
                    keep_login_names.apply_async(countdown=5)
            transaction.on_commit(go)

    def add(self, ctx, attrs):
        data = {k: v for k, v in attrs.items() if k != ".id"}
        data.setdefault("disabled", "false")
        o = RosObject.objects.create(path=self.path, data=data)
        self._changed()
        return RosIdMap.rid(self.kind, o.pk)

    def _get(self, rid):
        key = RosIdMap.key_for(self.kind, rid) if str(rid).startswith("*") else None
        o = RosObject.objects.filter(pk=key, path=self.path).first() if key else \
            RosObject.objects.filter(path=self.path, data__name=rid).first()
        if not o:
            raise Trap("no such item")
        return o

    def set(self, ctx, rid, attrs):
        for one in str(rid).split(","):
            o = self._get(one)
            o.data = {**o.data, **{k: v for k, v in attrs.items() if k != ".id"}}
            o.save()
        self._changed()

    def remove(self, ctx, rid):
        for one in str(rid).split(","):
            self._get(one).delete()
        self._changed()


REFUSE_WRITES = ("/ip/firewall/filter", "/ip/firewall/nat", "/ip/firewall/mangle", "/ip/address", "/ip/route",
                 "/interface/bridge", "/interface/bridge/port", "/ip/dhcp-client", "/ip/dhcp-server", "/ip/pool",
                 "/interface/ethernet", "/interface", "/ip/hotspot", "/routing/rule", "/routing/table")


class FirewallView(Menu):
    """Firewall is EasyHotSpot's own (nftables); shown read-only so TapTap's analysis pages work. TapTap's App
    control rows (comment "TT-APP …") are the exception: kept as TapTap wrote them and enforced by the box
    (apps/taptap/appctl.py)."""

    def __init__(self, table):
        self.table = table
        self.kind = f"fw:{table}"
        self.path = f"/ip/firewall/{table}"

    def _mine(self):
        return list(RosObject.objects.filter(path=self.path))

    def rows(self, ctx):
        from apps.firewall.models import FirewallRule, PortForward
        if self.table == "nat":
            from apps.network.models import WanLink
            rows = [(f"wan:{w.pk}", {"chain": "srcnat", "action": "masquerade", "out-interface": w.iface,
                                     "comment": f"EasyHotSpot {w.name}"}) for w in WanLink.objects.filter(enabled=True)]
            rows += [(f"fwd:{f.pk}", {"chain": "dstnat", "action": "dst-nat", "protocol": f.proto,
                                      "dst-port": f.ext_port, "to-addresses": f.to_ip,
                                      "to-ports": _s(f.to_port or f.ext_port), "comment": f.comment})
                     for f in PortForward.objects.filter(enabled=True)]
        elif self.table == "filter":
            rows = [(f"ehs:{r.pk}", {"chain": r.chain if r.chain == "input" else "forward", "action": r.action,
                                     "protocol": "" if r.proto == "any" else r.proto, "dst-port": r.dport,
                                     "src-address": r.src, "dst-address": r.dst, "comment": str(r),
                                     "disabled": yesno(not r.enabled)})
                    for r in FirewallRule.objects.all()]
        else:
            rows = []
        rows += [(f"obj:{o.pk}", {k: _s(v) for k, v in o.data.items() if not k.startswith("_")}) for o in self._mine()]
        ids = RosIdMap.bulk_rids(self.kind, [k for k, _ in rows])
        return [{".id": ids[k], "dynamic": "false", "disabled": "false", **{x: v for x, v in r.items() if v != ""}}
                for k, r in rows]

    @staticmethod
    def _taptap(attrs):
        return str(attrs.get("comment", "")).startswith("TT-APP")

    def add(self, ctx, attrs):
        if self.table == "nat" or not self._taptap(attrs):
            raise Trap("the firewall is managed by EasyHotSpot (Security › Firewall); this rule was not added")
        data = {k: v for k, v in attrs.items() if k not in (".id", "place-before", "place-after")}
        data.setdefault("disabled", "false")
        o = RosObject.objects.create(path=self.path, data=data)
        _schedule_apply()
        return RosIdMap.rid(self.kind, f"obj:{o.pk}")

    def _obj(self, rid):
        key = RosIdMap.key_for(self.kind, rid) or ""
        if not key.startswith("obj:"):
            raise Trap("the firewall is managed by EasyHotSpot (Security › Firewall); only TapTap's App control "
                       "rules can be changed from TapTap")
        o = RosObject.objects.filter(pk=key[4:], path=self.path).first()
        if not o:
            raise Trap("no such item")
        return o

    def set(self, ctx, rid, attrs):
        for one in str(rid).split(","):
            o = self._obj(one)
            o.data = {**o.data, **{k: v for k, v in attrs.items() if k not in (".id", "place-before")}}
            o.save()
        _schedule_apply()

    def remove(self, ctx, rid):
        for one in str(rid).split(","):
            self._obj(one).delete()
        _schedule_apply()


def menu_for(path):
    p = path.rstrip("/") or "/"
    table = {
        "/ip/hotspot/user": HotspotUsers(), "/ip/hotspot/user/profile": HotspotUserProfiles(),
        "/ip/hotspot/active": HotspotActive(), "/ip/hotspot/host": HotspotHosts(),
        "/ip/hotspot/cookie": HotspotCookies(), "/ip/hotspot/ip-binding": IpBindings(),
        "/ip/hotspot/walled-garden": WalledGardenMenu(), "/ip/hotspot/walled-garden/ip": WalledGardenMenu(),
        "/ip/hotspot": HotspotServers(), "/ip/hotspot/profile": HotspotProfiles(),
        "/system/identity": Identity(), "/system/resource": Resource(), "/system/routerboard": Routerboard(),
        "/system/clock": Clock(), "/user": Users(), "/user/group": UserGroups(),
        "/interface": Interfaces(), "/interface/ethernet": Interfaces(only=("ether",)),
        "/interface/wireguard": Interfaces(only=("wg",)), "/interface/vlan": Interfaces(only=("vlan",)),
        "/interface/pppoe-client": Interfaces(only=("pppoe-out",)),
        "/interface/bridge": Bridges(), "/interface/bridge/port": BridgePorts(), "/interface/bridge/host": Arp(),
        "/ip/address": Addresses(), "/ip/route": Routes(), "/ip/dhcp-client": DhcpClients(),
        "/ip/dhcp-server": DhcpServers(), "/ip/dhcp-server/lease": Leases(), "/ip/pool": Pools(), "/ip/arp": Arp(),
        "/ip/neighbor": Neighbors(), "/ip/dns": Dns(), "/ip/firewall/address-list": AddressLists(),
        "/ip/firewall/filter": FirewallView("filter"), "/ip/firewall/nat": FirewallView("nat"),
        "/ip/firewall/mangle": FirewallView("mangle"), "/queue/simple": SimpleQueues(), "/log": Logs(), "/file": Files(),
    }
    return table.get(p) or Generic(p)
