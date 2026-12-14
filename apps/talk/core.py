"""EHS Talk on the box: who has which number, what they may do, the call server's configuration, the call log."""
import datetime
import hashlib
import ipaddress
import json
import logging
import re

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import asterisk
from .models import RANK, Call, PartnerRoute, TalkSettings, TalkUser, Trunk, hash_token

log = logging.getLogger("ehs.talk")
APPLIED_KEY = "ehs:talk:applied"
# Raised when the agent's side of talk_apply learns something: the files go once more at once after the update.
# 2: the agent's own modules.conf without chan_sip, and the apps' WebSocket checked (agent/talk.py).
AGENT_REV = 2


# ------------------------------------------------------------------ numbers
def normalize(number, st=None):
    """What someone typed → the number as the box keys it: "100", "3456", partner "342005", outside "+2207001234".
    Their own site's code in front is dropped ("21 3456" on site 21 → "3456"). None when it can't be a number."""
    st = st or TalkSettings.get()
    raw = (number or "").strip()
    plus = raw.startswith("+")
    n = re.sub(r"\D", "", raw)
    if not n:
        return None
    if plus:
        return "+" + n
    if n.startswith("00") and len(n) > 6:
        return "+" + n[2:]
    if len(n) == 6 and n[:2] == st.site_code:
        return n[2:]
    if len(n) == 5 and n[:2] == st.site_code and n[2:] == st.SUPPORT:
        return st.SUPPORT
    if len(n) in (3, 4, 5, 6):
        return n
    if len(n) >= 7:
        return n
    return None


def kind_of(number, st=None):
    """support / local / partner / outside / echo / None."""
    st = st or TalkSettings.get()
    if not number:
        return None
    if number == st.SUPPORT:
        return "support"
    if number == st.ECHO:
        return "echo"
    if number.startswith("+") or len(number) >= 7:
        return "outside"
    if len(number) == 4:
        return "local"
    if len(number) in (5, 6) and PartnerRoute.objects.filter(site_code=number[:2]).exists():
        return "partner"
    return None


def allowed(access, kind):
    if kind is None or access == "off":
        return False
    if kind in ("support", "echo"):
        return RANK[access] >= RANK["support"]
    if kind in ("local", "partner"):
        return RANK[access] >= RANK["onnet"]
    if kind == "outside":
        return access == "world" and Trunk.get().ready()
    return False


# ------------------------------------------------------------------ people
def for_member(member, name=None):
    u = TalkUser.objects.filter(member=member).first()
    if u is None:
        u = TalkUser.objects.create(kind="member", member=member,
                                    name=(name or member.full_name or member.username)[:60],
                                    discoverable=TalkSettings.get().discoverable)
    return u


def for_voucher(voucher, name=None):
    u = TalkUser.objects.filter(voucher=voucher).first()
    if u is None:
        u = TalkUser.objects.create(kind="voucher", voucher=voucher, name=(name or f"Guest {voucher.code[-4:]}")[:60],
                                    discoverable=TalkSettings.get().discoverable)
    return u


def for_guest(mac, name=None):
    mac = (mac or "").lower()
    u = TalkUser.objects.filter(kind="guest", mac=mac).first() if mac else None
    if u is None:
        u = TalkUser.objects.create(kind="guest", mac=mac, name=(name or "Visitor")[:60])
    return u


def for_staff(user):
    u = TalkUser.objects.filter(user=user, kind="staff").first()
    if u is None:
        name = (user.get_full_name() or user.get_username())[:60]
        u = TalkUser.objects.create(kind="staff", user=user, name=name, support=True)
    return u


def by_token(token):
    if not token:
        return None
    return TalkUser.objects.select_related("member__plan", "voucher__plan", "user").filter(
        token_hash=hash_token(token), enabled=True).first()


def card(u, st=None):
    """What an app needs to know about its user, including how to sign in to the call server."""
    st = st or TalkSettings.get()
    acc = u.access(st)
    return {"number": u.number, "full": f"{st.site_code}{u.number}", "name": u.name, "kind": u.kind, "access": acc,
            "access_label": dict(TalkUser._meta.get_field("kind").choices).get(u.kind, ""),
            "can": {"support": RANK[acc] >= 1, "onnet": RANK[acc] >= 2, "world": acc == "world" and Trunk.get().ready()},
            "discoverable": u.discoverable, "support": u.support,
            "sip": {"user": u.number, "password": u.sip_secret, "ws_path": "/talk/ws", "realm": "asterisk"}
            if acc != "off" else None,
            "site": st.site_code, "support_number": st.SUPPORT, "support_name": st.support_name,
            "echo_number": st.ECHO, "welcome": st.welcome, "max_file_mb": st.max_file_mb}


# ------------------------------------------------------------------ the call server's configuration
def _media_address(u):
    if u.kind == "phone" and u.network_id:
        try:
            return str(ipaddress.IPv4Interface(u.network.cidr).ip)
        except (ValueError, AttributeError):
            return None
    return None


def state():
    st = TalkSettings.get()
    users = []
    for u in TalkUser.objects.filter(enabled=True).select_related("member__plan", "voucher__plan", "network"):
        acc = u.access(st)
        if acc == "off":
            continue
        users.append({"number": u.number, "name": u.name, "secret": u.sip_secret, "access": acc,
                      "webrtc": u.webrtc(), "media_address": _media_address(u)})
    t = Trunk.get()
    trunk = None
    if t.ready():
        trunk = {"host": t.host, "port": t.port, "username": t.username, "password": t.password,
                 "register": t.register, "caller_id": t.caller_id, "country": t.country, "inbound": t.inbound}
    partners = [{"site": r.site_code, "address": r.address, "my_address": r.my_address}
                for r in PartnerRoute.objects.filter(ok=True).exclude(site_code=st.site_code)]
    support = list(TalkUser.objects.filter(enabled=True, support=True).values_list("number", flat=True))
    return {"site": st.site_code, "support": {"number": st.SUPPORT, "name": st.support_name, "ring": st.support_ring,
                                              "members": support},
            "users": users, "partners": partners, "trunk": trunk, "rtp": (st.rtp_start, st.rtp_end), "echo": st.ECHO}


def files():
    return asterisk.render(state())


def fingerprint(f):
    return hashlib.sha256(json.dumps(f, sort_keys=True).encode()).hexdigest()


def apply(force=False):
    """Give the call server its configuration when it changed (a new number, an expired voucher, a partner)."""
    from apps.core.modules import is_enabled
    if not is_enabled("talk"):
        return {"skipped": "module off"}
    f = files()
    fp = fingerprint({"files": f, "agent": AGENT_REV})
    if not force and cache.get(APPLIED_KEY) == fp:
        return {"changed": False}
    from agent import client as agent
    try:
        out = agent.call("talk_apply", files=f)
    except agent.AgentError as e:
        log.warning("talk: could not apply: %s", e)
        return {"error": str(e)}
    # remembered for 10 minutes, not for ever: then the files go once more and a call server that stopped since is
    # started again (agent/talk.py) — even when no number, plan or partner changed.  Not at all while the apps can't
    # sign in (their WebSocket, agent/talk.py): asked again at the next sync, 30 s later.
    if (out or {}).get("ws") is not False:
        cache.set(APPLIED_KEY, fp, 600)
    elif out.get("ws_fix"):
        log.warning("talk: the apps can't sign in to the call server — %s", out["ws_fix"])
    return {"changed": True, **(out or {})}


def status():
    """Phones and apps signed in right now, and calls in progress (from the call server)."""
    from agent import client as agent
    try:
        return agent.call("talk_status") or {}
    except agent.AgentError as e:
        return {"error": str(e)}


# ------------------------------------------------------------------ the call log
def import_calls(text=None):
    """Read what the call server logged since last time into Call rows (one row per call)."""
    if text is None:
        from agent import client as agent
        try:
            text = (agent.call("talk_cdr_take") or {}).get("text", "")
        except agent.AgentError:
            return 0
    rows = asterisk.parse_cdr(text)
    if not rows:
        return 0
    t = Trunk.get()
    n = 0
    best = {}
    for r in rows:                                        # a call may log several legs: keep the one that talked
        cur = best.get(r["uid"])
        if cur is None or (r["billsec"], r["duration"]) > (cur["billsec"], cur["duration"]):
            best[r["uid"]] = r
    with transaction.atomic():
        for uid, r in best.items():
            try:
                started = timezone.make_aware(datetime.datetime.strptime(r["start"], "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                started = timezone.now()
            name = ""
            m = re.match(r'^"?(.*?)"?\s*<', r["clid"])
            if m:
                name = m.group(1).replace('""', '"').strip('"')
            status = {"ANSWERED": "answered", "NO ANSWER": "no answer", "BUSY": "busy"}.get(r["status"], "failed")
            kind = r["kind"] if r["kind"] in dict(Call.KINDS) else "local"
            cost = 0
            if kind == "outside" and status == "answered" and t.price_per_min:
                import math
                cost = t.price_per_min * math.ceil(r["billsec"] / 60)
            obj, created = Call.objects.get_or_create(uid=uid[:64], defaults={
                "started": started, "caller": r["src"][:32], "caller_name": name[:60], "callee": r["dst"][:32],
                "kind": kind, "seconds": r["billsec"], "ringing": max(0, r["duration"] - r["billsec"]),
                "status": status, "cost": cost})
            if not created and r["billsec"] > obj.seconds:
                obj.seconds, obj.status, obj.cost = r["billsec"], status, cost
                obj.save(update_fields=["seconds", "status", "cost", "updated"])
            n += 1
    return n


def call_rows_for(number, limit=50):
    st = TalkSettings.get()
    full = f"{st.site_code}{number}"
    from django.db.models import Q
    return list(Call.objects.filter(Q(caller=number) | Q(callee=number) | Q(caller=full) | Q(callee=full))[:limit])
