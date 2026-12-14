"""EHS Talk pages for the box's staff, the customer web app (/talk/app/) and the app download."""
import datetime
import ipaddress
import os

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone

from apps.core.models import ApplianceSettings, role_of

from . import core, messaging
from .models import ACCESS, Call, Message, PartnerRoute, TalkSettings, TalkUser, Trunk

PAGES = {"overview": "talk/index.html", "people": "talk/people.html", "phones": "talk/phones.html",
         "support": "talk/support.html", "calls": "talk/calls.html", "sites": "talk/sites.html",
         "trunk": "talk/trunk.html", "settings": "talk/settings.html"}


def _admin(request):
    u = request.user
    return u.is_authenticated and role_of(u) in ("admin", "superadmin")


def _staff(request):
    u = request.user
    return u.is_authenticated and role_of(u) not in ("files", "dev", "cctv")


def apk_path():
    from .messaging import media_root
    return os.path.join(media_root(), "ehs-talk.apk")


def gateway_for(request):
    """The box's address as the person's device reaches it (for the app link and desk phone setup)."""
    return request.get_host().split(":")[0]


def page(request, tab="overview"):
    if tab == "support" and _staff(request):
        pass
    elif not _admin(request):
        return redirect_to_login(request.get_full_path())
    if request.method == "POST":
        return _action(request, tab)
    st = TalkSettings.get()
    live = core.status()
    contacts = live.get("contacts") or {}
    today = timezone.localdate()
    since = timezone.make_aware(datetime.datetime.combine(today, datetime.time()))
    ctx = {"tab": tab, "st": st, "title": "Calls & messaging", "live": live, "running": live.get("running"),
           "apps_blocked": bool(live.get("running")) and live.get("ws") is False,
           "signed_in": len(contacts), "trunk": Trunk.get(), "host": gateway_for(request),
           "n_users": TalkUser.objects.filter(enabled=True).count(),
           "support_unread": Message.objects.filter(to=st.SUPPORT, read_at__isnull=True).count(),
           "dirty": ApplianceSettings.get().config_dirty}
    if tab == "overview":
        calls = Call.objects.filter(started__gte=since)
        ctx.update(calls_today=calls.count(), minutes_today=round((calls.aggregate(s=Sum("seconds"))["s"] or 0) / 60),
                   messages_today=Message.objects.filter(created__gte=since).count(),
                   recent=list(Call.objects.all()[:8]), apk=os.path.exists(apk_path()),
                   by_kind=list(TalkUser.objects.values("kind").annotate(n=Count("id")).order_by("kind")),
                   todo=_todo(st, live))
    elif tab == "people":
        q = request.GET.get("q", "").strip()
        qs = TalkUser.objects.select_related("member__plan", "voucher__plan", "user").exclude(kind="phone")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(number__startswith=q) | Q(voucher__code__icontains=q)
                           | Q(member__username__icontains=q))
        rows = [{"u": u, "access": u.access(st), "online": u.number in contacts} for u in qs[:300]]
        staff_without = get_user_model().objects.filter(is_active=True).exclude(
            pk__in=TalkUser.objects.filter(kind="staff").values("user"))
        ctx.update(rows=rows, q=q, ACCESS=dict(ACCESS), staff_without=staff_without)
    elif tab == "phones":
        from apps.network.models import Network
        phones = [{"u": u, "online": u.number in contacts,
                   "server": _gw(u.network) or gateway_for(request)}
                  for u in TalkUser.objects.filter(kind="phone").select_related("network")]
        ctx.update(phones=phones, networks=Network.objects.all(), show=request.GET.get("show"))
    elif tab == "support":
        me = core.for_staff(request.user)
        chats = [c for c in messaging.chats(me) if c["support"]]
        other = request.GET.get("with")
        thread = messaging.thread(me, other, as_support=True) if other else []
        if other:
            messaging.mark_read(me, other, as_support=True)
        ctx.update(chats=chats, other=other, thread=thread,
                   other_name=next((c["name"] for c in chats if c["with"] == other), ""))
    elif tab == "calls":
        kind = request.GET.get("kind", "")
        qs = Call.objects.all()
        if kind:
            qs = qs.filter(kind=kind)
        week = timezone.now() - datetime.timedelta(days=7)
        ctx.update(calls=list(qs[:300]), kind=kind, KINDS=Call.KINDS,
                   week=Call.objects.filter(started__gte=week).aggregate(n=Count("id"), s=Sum("seconds"),
                                                                        c=Sum("cost")))
    elif tab == "sites":
        routes = list(PartnerRoute.objects.select_related("peer"))
        from apps.core.modules import is_enabled
        ctx.update(routes=routes, team_on=is_enabled("team"),
                   clash=[r for r in routes if r.site_code == st.site_code])
    elif tab == "settings":
        from apps.hotspot.models import Plan
        from apps.network.models import Network
        ctx.update(plans=Plan.objects.order_by("position", "name"), ACCESS=ACCESS, networks=Network.objects.all())
    return render(request, PAGES[tab], ctx)


def _gw(network):
    try:
        return str(ipaddress.IPv4Interface(network.cidr).ip) if network else None
    except ValueError:
        return None


def _todo(st, live=None):
    from apps.core.modules import is_enabled
    out = []
    if ApplianceSettings.get().config_dirty:
        out.append(("Press Apply: it starts the call server and opens its ports", "/system/apply/"))
    live = live if live is not None else core.status()
    if live.get("running") and live.get("ws") is False:
        out.append(("The apps can't sign in to the call server yet: the box restarts it as soon as no call is going "
                    "on (within a few minutes). Desk phones are not affected", "/talk/"))
    if not TalkUser.objects.filter(support=True, enabled=True).exists():
        out.append(("Choose who answers the support line (Numbers & people, or a desk phone)", "/talk/people/"))
    if not is_enabled("team"):
        out.append(("Partner sites: turn on Boxes together to reach other sites' numbers", "/system/modules/"))
    return out


def _action(request, tab):
    a = request.POST.get("action", "")
    st = TalkSettings.get()
    back = request.POST.get("next") or f"/talk/{tab + '/' if tab != 'overview' else ''}"
    if a == "settings" and _admin(request):
        before = (list(st.networks or []),)
        st.networks = [n for n in request.POST.getlist("networks") if n]
        for f in ("guests", "staff_access"):
            v = request.POST.get(f)
            if v in dict(ACCESS):
                setattr(st, f, v)
        code = "".join(c for c in request.POST.get("site_code", "") if c.isdigit())
        if len(code) == 2 and code != st.site_code:
            if code == "10" or code.startswith("0"):
                messages.error(request, "Choose a site code from 11 to 99.")
            else:
                st.site_code = code
        st.support_name = (request.POST.get("support_name") or st.support_name)[:40]
        st.welcome = (request.POST.get("welcome") or "")[:300]
        st.discoverable = request.POST.get("discoverable") == "on"
        for f, lo, hi in (("support_ring", 5, 120), ("max_file_mb", 1, 64), ("keep_days", 1, 3650)):
            try:
                setattr(st, f, max(lo, min(hi, int(request.POST.get(f, getattr(st, f))))))
            except ValueError:
                pass
        st.updated_at = timezone.now()
        st.save()
        from apps.hotspot.models import Plan
        for p in Plan.objects.all():                   # what each plan may do: the matrix
            v = request.POST.get(f"plan_{p.pk}")
            if v in dict(ACCESS) and v != p.talk:
                Plan.objects.filter(pk=p.pk).update(talk=v)
        if before != (list(st.networks or []),):
            ApplianceSettings.objects.update(config_dirty=True)
        core.apply()
        messages.success(request, "Saved — the call server follows at once.")
    elif a == "user" and _admin(request):
        u = get_object_or_404(TalkUser, pk=request.POST.get("id"))
        if "name" in request.POST:
            u.name = request.POST["name"].strip()[:60] or u.name
        for f in ("enabled", "support", "discoverable"):
            if f"set_{f}" in request.POST:
                setattr(u, f, request.POST.get(f) == "on")
        u.save()
        core.apply()
    elif a == "staff_add" and _admin(request):
        user = get_object_or_404(get_user_model(), pk=request.POST.get("user"))
        u = core.for_staff(user)
        core.apply()
        messages.success(request, f"{u.name} has the number {u.number}.")
    elif a == "phone_add" and _admin(request):
        from apps.network.models import Network
        net = Network.objects.filter(pk=request.POST.get("network") or None).first()
        u = TalkUser.objects.create(kind="phone", name=(request.POST.get("name") or "Desk phone")[:60], network=net,
                                    support=request.POST.get("support") == "on")
        core.apply()
        return redirect(f"/talk/phones/?show={u.pk}")
    elif a in ("phone_delete", "user_delete") and _admin(request):
        u = get_object_or_404(TalkUser, pk=request.POST.get("id"))
        u.delete()
        core.apply()
    elif a == "phone_secret" and _admin(request):
        u = get_object_or_404(TalkUser, pk=request.POST.get("id"), kind="phone")
        u.sip_secret = ""
        u.save()
        core.apply()
        return redirect(f"/talk/phones/?show={u.pk}")
    elif a == "reply" and _staff(request):
        me = core.for_staff(request.user)
        try:
            messaging.send(me, request.POST.get("to", ""), text=request.POST.get("text", ""),
                           upload=request.FILES.get("file"), as_support=True)
        except messaging.SendError as e:
            messages.error(request, str(e))
        return redirect(f"/talk/support/?with={request.POST.get('to', '')}")
    elif a == "broadcast" and _staff(request):
        me = core.for_staff(request.user)
        try:
            n = messaging.broadcast(me, request.POST.get("text", "").strip(), to=request.POST.get("to", "online"))
            messages.success(request, f"Sent to {n} customer{'s' if n != 1 else ''}.")
        except messaging.SendError as e:
            messages.error(request, str(e))
    elif a == "trunk" and _admin(request):
        t = Trunk.get()
        for f in ("name", "host", "username", "caller_id", "country", "inbound", "currency"):
            if f in request.POST:
                setattr(t, f, request.POST[f].strip()[:120])
        if request.POST.get("password"):
            t.password = request.POST["password"][:120]
        for f in ("enabled", "register"):
            setattr(t, f, request.POST.get(f) == "on")
        try:
            t.port = int(request.POST.get("port") or 5060)
            t.price_per_min = max(0, round(float(request.POST.get("price_per_min") or 0), 2))
        except ValueError:
            pass
        t.save()
        ApplianceSettings.objects.update(config_dirty=True)      # the provider's address in the firewall
        core.apply()
        messages.success(request, "Saved. Press Apply so the firewall lets the provider in.")
    elif a == "sites_check" and _admin(request):
        from . import partners
        out = partners.refresh()
        core.apply()
        if out.get("skipped"):
            messages.error(request, "Turn on Boxes together first: partner sites are the boxes paired there.")
        else:
            messages.success(request, f"{out['ok']} site(s) answered, {out['away']} away.")
    elif a == "apk" and _admin(request):
        f = request.FILES.get("apk")
        if f and f.name.endswith(".apk") and f.size < 300 * 1024 * 1024:
            os.makedirs(os.path.dirname(apk_path()), exist_ok=True)
            with open(apk_path(), "wb") as out:
                for c in f.chunks():
                    out.write(c)
            messages.success(request, "The EHS Talk app is ready to download from /talk/app.apk.")
    return redirect(back)


# ------------------------------------------------------------------ the customer web app
def webapp(request, rest=""):
    from apps.core.modules import is_enabled
    if not is_enabled("talk"):
        raise Http404
    st = TalkSettings.get()
    if rest == "manifest.webmanifest":
        import json
        return HttpResponse(json.dumps({
            "name": "EHS Talk", "short_name": "Talk", "start_url": "/talk/app/", "scope": "/talk/app/",
            "display": "standalone", "background_color": "#0b3d2c", "theme_color": "#0b7a4b",
            "icons": [{"src": "/static/talk/icon.svg", "sizes": "any", "type": "image/svg+xml"}]}),
            content_type="application/manifest+json")
    if rest == "sw.js":
        return HttpResponse(SW, content_type="application/javascript")
    return render(request, "talk/app.html", {"st": st, "secure": request.is_secure(),
                                             "apk": os.path.exists(apk_path())})


SW = """// EHS Talk: keeps the app's own files for when the box is slow to answer
const C = 'ehs-talk-v1';
self.addEventListener('install', e => e.waitUntil(caches.open(C).then(c => c.addAll(['/talk/app/']))));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/talk/api/')) return;
  if (u.pathname.startsWith('/static/talk/') || u.pathname === '/talk/app/')
    e.respondWith(fetch(e.request).then(r => { const k = r.clone(); caches.open(C).then(c => c.put(e.request, k)); return r; })
      .catch(() => caches.match(e.request)));
});
"""


def support_file(request, pk):
    """A voice note, picture or file in the support inbox, for staff signed in on the web."""
    if not _staff(request):
        return redirect_to_login(request.get_full_path())
    st = TalkSettings.get()
    m = Message.objects.filter(pk=pk).first()
    if m is None or not m.file or st.SUPPORT not in (m.sender, m.to):
        raise Http404
    p = os.path.join(messaging.media_root(), m.file)
    if not os.path.exists(p):
        raise Http404
    return FileResponse(open(p, "rb"), content_type=m.mime or "application/octet-stream")


def apk(request):
    from apps.core.modules import is_enabled
    if not is_enabled("talk") or not os.path.exists(apk_path()):
        raise Http404
    return FileResponse(open(apk_path(), "rb"), as_attachment=True, filename="ehs-talk.apk",
                        content_type="application/vnd.android.package-archive")


urlpatterns = [path("", page, {"tab": "overview"}), path("app/", webapp), path("app/<str:rest>", webapp),
               path("app.apk", apk), path("support/file/<uuid:pk>", support_file)] + [
    path(f"{t}/", page, {"tab": t}) for t in ("people", "phones", "support", "calls", "sites", "trunk", "settings")]
