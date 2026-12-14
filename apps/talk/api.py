"""The apps' API (/talk/api/…): the customer web app, the EHS Talk app and the EHS app all use it.

Sign in once (member login, voucher code, "visitor" on the Wi-Fi, or staff) → a token, sent back as
`Authorization: Talk <token>`. Calls themselves go to the call server over wss://<box>/talk/ws with the SIP
login the sign-in gives."""
import json
import os
import time

from django.core.cache import cache
from django.http import FileResponse, Http404, JsonResponse
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt

from . import core, messaging
from .models import Message, TalkSettings, TalkUser


def _json(request):
    try:
        return json.loads(request.body or b"{}") if request.content_type == "application/json" else request.POST
    except ValueError:
        return {}


def _err(msg, status=400):
    return JsonResponse({"error": msg}, status=status)


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _staff_user(request):
    """A signed-in box user (browser session) or the EHS app (its tunnel token)."""
    u = getattr(request, "user", None)
    if u is not None and u.is_authenticated:
        return u
    if request.META.get("HTTP_AUTHORIZATION", "").startswith("Link "):
        from rest_framework.exceptions import AuthenticationFailed

        from apps.link.auth import LinkTokenAuthentication
        try:
            got = LinkTokenAuthentication().authenticate(request)
        except AuthenticationFailed:
            return None
        return got[0] if got else None
    return None


def me_from(request):
    h = request.META.get("HTTP_AUTHORIZATION", "")
    token = h[5:].strip() if h.startswith("Talk ") else request.GET.get("t", "")
    u = core.by_token(token)
    if u is not None and (u.last_seen is None or (timezone.now() - u.last_seen).total_seconds() > 60):
        TalkUser.objects.filter(pk=u.pk).update(last_seen=timezone.now())
    return u


def authed(fn):
    @csrf_exempt
    def view(request, *a, **kw):
        me = me_from(request)
        if me is None:
            return _err("Sign in again.", 401)
        return fn(request, me, *a, **kw)
    return view


def _limited(request, what, n, seconds):
    key = f"ehs:talk:rl:{what}:{_ip(request)}"
    c = cache.get(key, 0)
    if c >= n:
        return True
    cache.set(key, c + 1, seconds)
    return False


@csrf_exempt
def signin(request):
    if request.method != "POST":
        return _err("POST", 405)
    if _limited(request, "signin", 20, 300):
        return _err("Too many tries — wait a few minutes.", 429)
    d = _json(request)
    how = d.get("how", "")
    st = TalkSettings.get()
    u = None
    if how == "member":
        from apps.hotspot.models import Member
        m = Member.objects.filter(username=(d.get("user") or "").strip()).select_related("plan").first()
        if m is None or not m.check_password(d.get("password") or "") or not m.active:
            return _err("Wrong username or password.", 403)
        u = core.for_member(m, d.get("name"))
    elif how == "voucher":
        from apps.hotspot.models import Voucher
        code = (d.get("code") or "").strip().upper().replace(" ", "")
        v = Voucher.objects.filter(code__iexact=code).select_related("plan").first()
        pw = d.get("password") or ""
        if v is None or (v.password and pw != v.password) or v.status not in ("unused", "active"):
            return _err("That code is not valid (or it is used up).", 403)
        u = core.for_voucher(v, d.get("name"))
    elif how == "guest":
        if st.guests == "off":
            return _err("Sign in with your voucher code or member login.", 403)
        from apps.hotspot.services.auth import mac_for_ip
        mac = mac_for_ip(_ip(request)) or ""
        if not mac:
            return _err("Connect to the Wi-Fi first.", 403)
        u = core.for_guest(mac, d.get("name"))
    elif how == "staff":
        user = _staff_user(request)
        from apps.core.models import role_of
        if user is None or role_of(user) in ("files", "dev"):
            return _err("Sign in to the box first.", 403)
        u = core.for_staff(user)
    else:
        return _err("how: member, voucher, guest or staff")
    name = (d.get("name") or "").strip()[:60]
    if name and how != "staff":
        u.name = name
        u.save(update_fields=["name", "updated"])
    token = u.new_token()
    core.apply()                                          # the call server learns the new number now
    return JsonResponse({"token": token, "me": core.card(u, st)})


@authed
def me(request, me):
    if request.method == "POST":
        d = _json(request)
        if d.get("name"):
            me.name = str(d["name"]).strip()[:60] or me.name
        if "discoverable" in d:
            me.discoverable = str(d["discoverable"]).lower() in ("1", "true", "on", "yes")
        me.save(update_fields=["name", "discoverable", "updated"])
        core.apply()
    return JsonResponse({"me": core.card(me)})


@authed
def signout(request, me):
    me.token_hash = ""
    me.save(update_fields=["token_hash", "updated"])
    return JsonResponse({"ok": True})


@authed
def chats(request, me):
    return JsonResponse({"chats": messaging.chats(me), "now": time.time()})


@authed
def thread(request, me):
    other = request.GET.get("with", "")
    after = parse_datetime(request.GET["after"]) if request.GET.get("after") else None
    before = parse_datetime(request.GET["before"]) if request.GET.get("before") else None
    sup = request.GET.get("as") == "support"
    items = messaging.thread(me, other, after=after, before=before, as_support=sup)
    if items and request.GET.get("read", "1") == "1":
        messaging.mark_read(me, other, as_support=sup)
    return JsonResponse({"messages": items, "with": other})


@authed
def send(request, me):
    if request.method != "POST":
        return _err("POST", 405)
    if _limited(request, f"send:{me.number}", 40, 60):
        return _err("Slow down a little.", 429)
    d = _json(request)
    try:
        m = messaging.send(me, d.get("to", ""), text=d.get("text", ""), kind=d.get("kind", "text"),
                           upload=request.FILES.get("file"), seconds=d.get("seconds") or 0,
                           as_support=str(d.get("as", "")) == "support")
    except messaging.SendError as e:
        return _err(str(e))
    return JsonResponse({"message": messaging.as_dict(m, [m.sender])})


@authed
def read(request, me):
    d = _json(request)
    return JsonResponse({"read": messaging.mark_read(me, d.get("with", ""), as_support=d.get("as") == "support")})


@authed
def file(request, me, pk):
    m = Message.objects.filter(pk=pk).first()
    if m is None or not m.file:
        raise Http404
    mine = messaging._mine(me)
    if m.sender not in mine and m.to not in mine:
        raise Http404
    p = os.path.join(messaging.media_root(), m.file)
    if not os.path.exists(p):
        raise Http404
    r = FileResponse(open(p, "rb"), content_type=m.mime or "application/octet-stream")
    r["Cache-Control"] = "private, max-age=86400"
    return r


@authed
def poll(request, me):
    """Anything new since `since` (a unix time)? Quick to answer: the apps ask every few seconds."""
    try:
        since = float(request.GET.get("since") or 0)
    except ValueError:
        since = 0
    numbers = messaging._mine(me)
    news = any(messaging.changed_since(n, since) for n in numbers)
    out = {"now": time.time(), "news": news}
    if news:
        out["chats"] = messaging.chats(me)
    return JsonResponse(out)


@authed
def directory(request, me):
    """Who can be found by name: staff, the support line, desk phones, customers who chose to be found;
    for staff also everyone online now."""
    from django.db.models import Q
    st = TalkSettings.get()
    q = (request.GET.get("q") or "").strip()
    qs = TalkUser.objects.filter(enabled=True)
    if me.kind != "staff":
        qs = qs.filter(Q(discoverable=True) | Q(kind__in=("staff", "phone")))
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(number__startswith=q))
    people = [{"number": u.number, "name": u.name, "kind": u.kind} for u in qs.exclude(pk=me.pk)[:100]]
    sites = [{"site": r.site_code, "name": r.name, "ok": r.ok} for r in __import__(
        "apps.talk.models", fromlist=["PartnerRoute"]).PartnerRoute.objects.all()]
    return JsonResponse({"people": people, "support": {"number": st.SUPPORT, "name": st.support_name},
                         "sites": sites, "site": st.site_code})


@authed
def calls(request, me):
    rows = core.call_rows_for(me.number)
    st = TalkSettings.get()
    mine = {me.number, f"{st.site_code}{me.number}"}
    return JsonResponse({"calls": [{"at": c.started.isoformat(), "out": c.caller in mine,
                                    "with": c.callee if c.caller in mine else c.caller,
                                    "name": "" if c.caller in mine else c.caller_name, "seconds": c.seconds,
                                    "status": c.status, "kind": c.kind} for c in rows]})


@authed
def online(request, me):
    """Staff: customers on the Wi-Fi now, with their numbers — to call or message them."""
    if me.kind != "staff":
        return _err("Staff only.", 403)
    from apps.hotspot.models import Session
    out = []
    live = Session.objects.filter(status="active").select_related("voucher", "member")
    by_member = {u.member_id: u for u in TalkUser.objects.filter(member__isnull=False)}
    by_voucher = {u.voucher_id: u for u in TalkUser.objects.filter(voucher__isnull=False)}
    for s in live[:500]:
        u = by_member.get(s.member_id) or by_voucher.get(s.voucher_id)
        out.append({"ip": s.ip, "who": (s.member.username if s.member else s.voucher.code if s.voucher else "trial"),
                    "number": u.number if u else "", "name": u.name if u else "", "since": s.started_at.isoformat()})
    return JsonResponse({"online": out})


@authed
def broadcast(request, me):
    d = _json(request)
    try:
        n = messaging.broadcast(me, (d.get("text") or "").strip(), to=d.get("to", "online"))
    except messaging.SendError as e:
        return _err(str(e), 403)
    return JsonResponse({"sent": n})


@authed
def live(request, me):
    """For staff: who is signed in to calls and the calls going on now."""
    if me.kind != "staff":
        return _err("Staff only.", 403)
    return JsonResponse(core.status())


urlpatterns = [
    path("signin", signin), path("me", me), path("signout", signout), path("chats", chats), path("thread", thread),
    path("send", send), path("read", read), path("file/<uuid:pk>", file), path("poll", poll),
    path("directory", directory), path("calls", calls), path("online", online), path("broadcast", broadcast),
    path("live", live),
]
