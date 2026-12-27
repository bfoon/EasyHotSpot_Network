"""/team/ — the RADIUS team and the partner caches; /api/v1/team/… — what boxes say to each other."""
import ipaddress
import json
import logging

import requests
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit, role_of

from . import control, engine, relay, roam, sync, wire
from .models import AppCopy, Peer, TeamSettings, Tunnel, new_key

log = logging.getLogger("ehs.team")
INVITE_TTL = 900


def _admin(request):
    u = request.user
    return u.is_authenticated and role_of(u) in ("admin", "superadmin")


def _me_url(request, t):
    return t.my_url or f"{request.scheme}://{request.get_host()}"


def _by(request):
    return request.user.get_username() if request.user.is_authenticated else "box"


# ------------------------------------------------------------------ the page
PAGES = {"overview": "team/index.html", "partners": "team/partners.html", "pair": "team/pair.html",
         "tunnels": "team/tunnels.html", "settings": "team/settings.html"}


def page(request, tab="overview"):
    if not _admin(request):
        return redirect_to_login(request.get_full_path())
    if request.method == "POST":
        return _action(request)
    s = engine.summary()
    try:
        relay.cleanup()
    except Exception:
        pass
    t = s["t"]
    relay_ok, relay_why = relay.available(t)
    inv = cache.get(f"team:invite-shown:{request.user.pk}")
    if inv and not cache.get(f"team:invite:{inv['code']}"):
        inv = None                              # used, or expired
    ctx = {**s, "tab": tab, "title": "Boxes together", "invite": inv, "relay_ok": relay_ok, "relay_why": relay_why,
           "relay_name": relay.relay_name(t), "my_url": _me_url(request, t), "story": story(s),
           "members_online": sum(1 for p in s["members"] if p.alive),
           "partners_online": sum(1 for r in s["partners"] if r["p"].alive),
           "tunnels_up": Tunnel.objects.filter(state="up").count(),
           "relay_bad": t.relay_mode != "off" and not relay_ok and Tunnel.objects.exclude(state="closed").exists()}
    if tab == "tunnels":
        ctx.update(tunnels=_tunnels(), relay_result=cache.get(f"team:relay-test:{request.user.pk}"),
                   phone_relay=_phone_relay())
    return render(request, PAGES[tab], ctx)


def index(request):
    return page(request, "overview")


def _phone_relay():
    try:
        from apps.link.models import LinkSettings
        ls = LinkSettings.get()
        return ls.relay_mode != "off" and ls
    except Exception:
        return None


def _tunnels():
    import time as _t
    st = relay.statuses()
    out = []
    for tun in Tunnel.objects.exclude(state="closed").select_related("peer"):
        w = st.get(tun.iface) or {}
        hs = int(w.get("handshake") or 0)
        ago = max(0, int(_t.time()) - hs) if hs else None
        health = "invite" if tun.state == "invite" else ("up" if ago is not None and ago < 180 else "quiet")
        out.append({"t": tun, "ago": ago, "health": health, "rx": w.get("rx") or 0, "tx": w.get("tx") or 0,
                    "expires": tun.created + timezone.timedelta(minutes=20)})
    return out


def story(s):
    """How they work together, in plain words, for what is set up now."""
    t, members, w = s["t"], s["members"], s["winner"]
    out = []
    if t.mode == "solo" and not members:
        out.append("This box works on its own. Pair a second box to have a backup or to share the logins.")
    elif t.mode == "failover":
        main = w["name"] if w else t.label
        others = [m.name for m in members if m.node_id != (w or {}).get("node")] + ([t.label] if w and not w["me"] else [])
        out.append(f"Routers ask {main} first. If it does not answer within 3 seconds they ask "
                   f"{' then '.join(others) or 'the next box'} — by themselves, for every login.")
        out.append(f"If {main} is quiet for 12 seconds, the next box by priority becomes the main: the routers are "
                   "re-pointed at it at once and it takes over the router chores.")
        out.append("When the main comes back it first takes everything that happened while it was away, "
                   + ("then it is the main again." if t.preempt else "and then stands by: whoever is main stays main."))
    elif t.mode == "balance":
        out.append("Every box answers logins: each router asks a different box first, so the work is shared. If a "
                   "box goes quiet, its routers are moved to the others within seconds, and back when it returns.")
    if t.mode != "solo":
        if t.taptap_face == "main":
            out.append("TapTap sees one router: the box acting as main runs the TapTap link and tunnel with the "
                       "same token and key, so when the main changes, TapTap sees nothing but a short pause.")
        else:
            out.append("Each box is its own router in TapTap; their heartbeats say which is main, so TapTap shows "
                       "how they work together.")
        out.append("Every box holds the same plans, vouchers, members, routers, sales and sessions. Usage is "
                   "counted per box and added up, so nothing is lost or counted twice, even if the boxes lose "
                   "sight of each other for a while.")
    if s["partners"]:
        out.append("Partners keep copies of each other's vouchers and plans (each side chooses), so a code bought "
                   "at one site works at the other — and a box that lost data takes back what is missing from them.")
    return out


def _action(request):
    a = request.POST.get("action", "")
    t = TeamSettings.get()
    by = _by(request)
    try:
        if a == "settings":
            t.name = request.POST.get("name", "").strip()[:60]
            t.my_url = wire.base(request.POST.get("my_url", ""))[:200]
            t.radius_address = request.POST.get("radius_address", "").strip() or None
            if request.POST.get("mode") in dict(TeamSettings.MODES):
                t.mode = request.POST["mode"]
            if request.POST.get("taptap_face") in dict(TeamSettings.FACES):
                t.taptap_face = request.POST["taptap_face"]
            t.preempt = bool(request.POST.get("preempt"))
            t.allow_control = bool(request.POST.get("allow_control"))
            t.priority = max(0, min(999, int(request.POST.get("priority") or t.priority)))
            t.save()
            cache.delete("team:my-radius-address")
            messages.success(request, "Saved. The other boxes hear about it with the next heartbeat (2 seconds).")
        elif a == "wide":
            vip, first = request.POST.get("vip", "").strip(), request.POST.get("radius", "")
            if vip:
                ipaddress.IPv4Address(vip)               # ValueError: said below
                if vip in [t.radius_address, engine.my_radius_address(t)] + list(Peer.objects.values_list("radius_address", flat=True)):
                    raise ValueError(f"{vip} belongs to one of the boxes. The team needs an address that no device uses.")
            if first and first not in [t.node_id] + list(Peer.objects.filter(kind="member").values_list("node_id", flat=True)):
                first = ""
            control.set_wide(t, vip=vip, radius=first)
            messages.success(request, "Saved for the whole team.")
        elif a == "invite" and request.POST.get("kind") == "relay":
            text, code = relay.invite(by)
            cache.set(f"team:invite-shown:{request.user.pk}", {"code": code, "kind": "partner", "relay": True,
                                                             "text": f"{text}#{code}", "blob": text}, INVITE_TTL)
        elif a == "invite":
            kind = "partner" if request.POST.get("kind") == "partner" else "member"
            code = wire.invite_code()
            cache.set(f"team:invite:{code}", {"kind": kind, "by": by}, INVITE_TTL)
            url = _me_url(request, t)
            cache.set(f"team:invite-shown:{request.user.pk}", {"code": code, "kind": kind,
                                                             "text": f"ehs-team://{url.split('://', 1)[-1]}#{code}"},
                      INVITE_TTL)
        elif a == "join":
            peer = join(request.POST.get("invite", ""), request.POST.get("address", ""), _me_url(request, t),
                        code=request.POST.get("code", ""))
            if peer.kind == "member":
                TeamSettings.objects.filter(pk=t.pk).update(allow_control=bool(request.POST.get("allow_control")))
            messages.success(request, f"Paired with {peer.name} as {'a team member' if peer.kind == 'member' else 'a partner'}"
                                      f"{' through the relay' if peer.via == 'relay' else ''}.")
        elif a == "peer":
            p = get_object_or_404(Peer, pk=request.POST.get("peer"))
            p.url = wire.base(request.POST.get("url", ""))[:200]
            p.enabled = bool(request.POST.get("enabled"))
            if p.kind == "partner":
                p.share_mine = bool(request.POST.get("share_mine"))
                p.keep_theirs = bool(request.POST.get("keep_theirs"))
            p.save()
            messages.success(request, f"{p.name} saved.")
        elif a == "remove":
            p = get_object_or_404(Peer, pk=request.POST.get("peer"))
            try:
                wire.call(p, "bye", {"by": by}, timeout=(2, 4))
            except wire.WireError:
                pass
            engine.event("left", f"{by} unpaired {p.name}.")
            relay.teardown(p)
            p.delete()
            if t.mode != "solo" and not Peer.objects.filter(kind="member").exists():
                t.mode, t.acting = "solo", True
                t.save()
            messages.success(request, "Unpaired. What was copied stays; nothing travels between them any more.")
        elif a in ("relay", "relay_test", "relay_copy"):
            if a == "relay_copy" and _phone_relay():
                ls = _phone_relay()
                t.relay_mode, t.relay_url, t.relay_tenant = ls.relay_mode, ls.relay_url, ls.relay_tenant or "default"
                t.relay_secret = ls.relay_secret
            else:
                if request.POST.get("relay_mode") in dict(TeamSettings.RELAYS):
                    t.relay_mode = request.POST["relay_mode"]
                t.relay_url = request.POST.get("relay_url", "").strip()[:200]
                t.relay_tenant = (request.POST.get("relay_tenant", "").strip() or "default")[:40]
                if request.POST.get("relay_secret"):
                    t.relay_secret = request.POST["relay_secret"].strip()
            t.save()
            if a == "relay_test":
                cache.set(f"team:relay-test:{request.user.pk}", relay.check(t), 120)
            else:
                messages.success(request, f"Relay for other sites: {relay.relay_name(t)}.")
        elif a in ("tunnel_up", "tunnel_cancel"):
            tun = get_object_or_404(Tunnel, pk=request.POST.get("tunnel"))
            if a == "tunnel_up":
                relay._up(tun)
                messages.success(request, f"Tunnel {tun.iface} written again and restarted.")
            else:
                relay.close(tun)
                tun.delete()
                cache.delete(f"team:invite-shown:{request.user.pk}")
                messages.success(request, "Invite cancelled: its tunnel end and relay ports are gone.")
        elif a == "sync":
            engine.round_()
            messages.success(request, "Heartbeats sent and copies taken.")
        elif a == "recover":
            p = get_object_or_404(Peer, pk=request.POST.get("peer"))
            res = engine.recover(p, by=by)
            back = sum(r.get("recovered", 0) for r in res.values())
            messages.success(request, f"Checked with {p.name}: {back} missing record(s) brought back"
                                      f"{' — ' + sync.describe(res) if res else ''}.")
        elif a == "drill":
            until = engine.drill(int(request.POST.get("minutes") or 2), by=by)
            messages.info(request, f"Drill: this box steps aside until {until:%H:%M:%S}. Watch the routers and TapTap follow.")
        elif a == "make_main":
            engine.make_main(by=by)
            messages.success(request, "This box goes first now. It takes over within a few seconds, once it has caught up.")
        elif a == "repoint":
            done = engine.repoint(force=True) if TeamSettings.get().acting else []
            messages.success(request, f"Routers given the team's order: {', '.join(done) or 'none needed it (or this box is not the main)'}.")
    except (wire.WireError, ValueError) as e:
        messages.error(request, str(e))
    except Exception as e:                       # the agent (tunnels): say it, never a 500
        log.exception("team page action %s", a)
        messages.error(request, f"That did not work: {e}")
    nxt = request.POST.get("next") or request.META.get("HTTP_REFERER", "")
    nxt = "/" + nxt.split("://", 1)[-1].split("/", 1)[-1] if "://" in nxt else nxt
    return redirect(nxt if nxt.startswith("/team/") else "/team/")


def join(invite, address, my_url, code=""):
    """This box joins the box that made the invite (directly, or through the relay when the invite carries a tunnel)."""
    if relay.is_relay_invite(invite):
        return relay.join(invite, code)
    url, c = wire.parse_invite(invite)
    url = url or wire.base(address)
    code = wire.norm_code(code) or c
    if not url or not code:
        raise wire.WireError("Paste the whole invite (ehs-team://…#XXXX-XXXX-XXXX), or its address and code.")
    return pair_with(url, code, my_url)


def pair_with(url, code, my_url):
    t = TeamSettings.get()
    body = {"code": code, "node": t.node_id, "site": t.site_id, "name": t.label, "url": my_url, "priority": t.priority}
    try:
        try:
            r = requests.post(url + wire.PREFIX + "pair", json=body, timeout=(4, 15), verify=False)
        except requests.exceptions.SSLError:
            r = requests.post(url.replace("https://", "http://", 1) + wire.PREFIX + "pair", json=body, timeout=(4, 15))
    except requests.RequestException as e:
        raise wire.WireError(wire._why(e)) from e
    if r.status_code == 404:
        raise wire.WireError("Nothing answers for boxes there: check the address, and that it runs EasyHotSpot with "
                             "RADIUS team & partners turned on.")
    if r.status_code != 200:
        raise wire.WireError("It refused: the code is wrong, used already or older than 15 minutes. Make a new invite.")
    try:
        ans = json.loads(wire.fernet(code).decrypt(r.content))
    except Exception as e:
        raise wire.WireError("Its answer could not be read.") from e
    peer, _ = Peer.objects.update_or_create(node_id=ans["node"], defaults=dict(
        name=ans.get("name") or "box", kind=ans["kind"], url=wire.base(ans.get("url") or url), site_id=ans.get("site", ""),
        priority=int(ans.get("priority") or 10), enabled=True, status="new"))
    peer.key = ans["key"]
    peer.save()
    if ans["kind"] == "member":                      # one team = one site; the newcomer follows the team's ways
        t.site_id = ans["site"]
        t.mode = ans.get("mode") if ans.get("mode") in ("failover", "balance") else "failover"
        t.taptap_face = ans.get("face") or t.taptap_face
        t.preempt = bool(ans.get("preempt", True))
        t.priority = int(ans.get("your_priority") or t.priority)
        t.acting, t.ready = False, False             # catches up first
        t.save()
    engine.event("joined", f"Paired with {peer.name} ({'team member' if peer.kind == 'member' else 'partner'}).", peer)
    if ans.get("relay"):
        peer.url = url                               # its address inside the tunnel, not the one it knows itself by
        peer.save()
    engine.beat(peer)
    return peer


# ------------------------------------------------------------------ what boxes say to each other
def _deny():
    return HttpResponseForbidden("no")


@csrf_exempt
def api_pair(request):
    if request.method != "POST":
        return _deny()
    ip = request.META.get("REMOTE_ADDR", "")
    tries = cache.get(f"team:pair-tries:{ip}", 0)
    if tries > 10:
        return HttpResponse("too many tries", status=429)
    cache.set(f"team:pair-tries:{ip}", tries + 1, 600)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return _deny()
    code = wire.norm_code(body.get("code"))
    inv = cache.get(f"team:invite:{code}") if code else None
    node = str(body.get("node") or "")[:32]
    t = TeamSettings.get()
    if not inv or not node or node == t.node_id:
        return _deny()
    cache.delete(f"team:invite:{code}")
    kind = inv["kind"]
    key = new_key()
    their_prio = None
    if kind == "member":
        prios = [t.priority] + list(Peer.objects.filter(kind="member").values_list("priority", flat=True))
        their_prio = max(prios) + 10
    peer, _ = Peer.objects.update_or_create(node_id=node, defaults=dict(
        name=(body.get("name") or "box")[:60], kind=kind, url=wire.base(body.get("url") or "")[:200],
        site_id=(body.get("site") or "")[:32] if kind == "partner" else t.site_id, enabled=True, status="new",
        priority=their_prio or int(body.get("priority") or 10)))
    peer.key = key
    peer.save()
    if inv.get("relay"):
        relay.hub_paired(peer, inv)                  # it came through the tunnel: reach it there
    if kind == "member" and t.mode == "solo":
        t.mode, t.acting, t.ready = "failover", True, True
        t.save()
    engine.event("joined", f"{peer.name} joined {'the team' if kind == 'member' else 'as a partner'} "
                           f"(invite by {inv.get('by', 'admin')}).", peer)
    ans = {"node": t.node_id, "site": t.site_id, "name": t.label, "key": key, "kind": kind, "mode": t.mode,
           "face": t.taptap_face, "preempt": t.preempt, "priority": t.priority, "your_priority": their_prio,
           "url": t.my_url, "relay": bool(inv.get("relay"))}
    return HttpResponse(wire.fernet(code).encrypt(json.dumps(ans).encode()), content_type="application/octet-stream")


def _signed(fn):
    @csrf_exempt
    def view(request):
        if request.method != "POST":
            return _deny()
        try:
            peer, data = wire.receive(request)
        except wire.WireError:
            return _deny()
        out = fn(request, peer, data)
        return HttpResponse(wire.answer(peer, out), content_type="application/octet-stream")
    return view


@_signed
def api_beat(request, peer, data):
    engine.seen(peer, data)
    return engine.info(for_peer=peer)


@_signed
def api_changes(request, peer, data):
    kind = data.get("kind")
    if kind not in sync.kinds_for(peer):
        return {"rows": [], "cursor": data.get("cursor"), "more": False}
    only = peer.site_id if (data.get("only_mine") and peer.kind == "partner") else None
    rows, cur, more = sync.export(kind, data.get("cursor") or sync.EPOCH0, peer, only_mine_for=only)
    return {"rows": rows, "cursor": cur, "more": more}


@_signed
def api_take(request, peer, data):
    kind = data.get("kind")
    if kind not in sync.kinds_for(peer):
        return {"ok": False}
    return {"ok": True, "result": sync.take(kind, data.get("rows") or [], peer)}


@_signed
def api_code(request, peer, data):
    return roam.answer(peer, data.get("codes") or [])


@_signed
def api_app(request, peer, data):
    from . import copies
    return copies.asked(peer, data)


@_signed
def api_control(request, peer, data):
    return control.obey(peer, data)


def box(request, pk):
    """One of the other boxes: how it is doing, and what can be done from here."""
    if not _admin(request):
        return redirect_to_login(request.get_full_path())
    p = get_object_or_404(Peer, pk=pk, kind="member")
    if request.method == "POST":
        a, by = request.POST.get("a", ""), _by(request)
        try:
            if a == "open":
                return redirect(control.open_url(p, request.user))
            if a == "app":
                r = control.ask(p, "app", name=request.POST.get("name", ""), action=request.POST.get("do", ""), by=by)
            elif a == "service":
                r = control.ask(p, "service", name=request.POST.get("name", ""), by=by)
            elif a == "reboot":
                r = control.ask(p, "power", by=by)
            else:
                raise wire.WireError("Nothing to do.")
            audit(request, f"team.{a}", p, name=request.POST.get("name", ""), do=request.POST.get("do", ""))
            messages.success(request, f"{p.name}: {r.get('say') or 'done'}.")
        except wire.WireError as e:
            messages.error(request, f"{p.name}: {e}")
        return redirect(f"/team/box/{p.pk}/")
    i = p.info or {}
    return render(request, "team/box.html", {**engine.summary(), "tab": "overview", "p": p, "i": i, "load": i.get("load") or {},
                  "services": [{"unit": u, "name": control.SERVICES.get(u, u), "state": st, "can": u in control.RESTART}
                               for u, st in sorted((i.get("services") or {}).items())]})


def apps(request):
    """EasyMove: which box keeps what of which web app."""
    from . import copies
    if not _admin(request):
        return redirect_to_login(request.get_full_path())
    if request.method == "POST":
        d, a, by = request.POST, request.POST.get("a", ""), _by(request)
        try:
            if a == "plan":
                from apps.docker.models import WebApp
                app = get_object_or_404(WebApp, pk=d.get("app"))
                nodes = {k[5:]: v for k, v in d.items() if k.startswith("node:") and v in dict(AppCopy.ROLES)}
                row = copies.plan(app, nodes, auto=bool(d.get("auto")))
                audit(request, "team.copies", app, nodes=nodes)
                messages.success(request, f"{app}: " + ("the copies are being made. The first one takes a few minutes; you see it here. If the boxes can't reach "
                                                        "each other, press Apply once on both." if row and nodes else "it stays on this box only."))
            else:
                r = get_object_or_404(AppCopy, pk=d.get("app"))
                if a == "move" and r.home == TeamSettings.get().node_id and d.get("to") in r.nodes:
                    AppCopy.objects.filter(pk=r.pk).update(wish={"move": d["to"], "by": by})
                    messages.info(request, f"{r} moves to {copies.who(d['to'])}. It is away for some seconds, and nothing is lost.")
                elif a == "force" and r.home != TeamSettings.get().node_id and r.state.get("ready"):
                    AppCopy.objects.filter(pk=r.pk).update(wish={"force": by})
                    messages.info(request, f"This box takes over {r} now.")
                audit(request, f"team.app-{a}", r, to=d.get("to", ""))
        except copies.Stop as e:
            messages.error(request, str(e))
        return redirect("/team/apps/")
    return render(request, "team/apps.html", {**engine.summary(), **copies.table(), "tab": "apps", "roles": AppCopy.ROLES})


def enter(request):
    if control.enter(request, request.GET.get("t", "")) is None:
        messages.error(request, "This way in was used already or is older than a minute. Press Open again on the other box.")
        return redirect("/login/")
    messages.info(request, f"You are on {TeamSettings.get().label} now.")
    return redirect("/")


@_signed
def api_bye(request, peer, data):
    relay.teardown(peer)
    Peer.objects.filter(pk=peer.pk).update(enabled=False, status="offline")
    engine.event("left", f"{peer.name} unpaired this box (by {data.get('by', 'its admin')}). Nothing travels any more.", peer)
    return {"ok": True}


def api_status(request):
    """For the page's own live region and for scripts: a short summary (admins only)."""
    if not _admin(request):
        return _deny()
    s = engine.summary()
    w = s["winner"]
    return JsonResponse({"mode": s["t"].mode, "main": w["name"] if w else s["t"].label, "acting": s["t"].acting,
                         "members": [{"name": p.name, "status": p.status, "acting": p.acting} for p in s["members"]],
                         "partners": [{"name": r["p"].name, "status": r["p"].status} for r in s["partners"]]})


urlpatterns = [path("", index), path("partners/", page, {"tab": "partners"}), path("pair/", page, {"tab": "pair"}),
               path("tunnels/", page, {"tab": "tunnels"}), path("settings/", page, {"tab": "settings"}),
               path("apps/", apps), path("box/<uuid:pk>/", box), path("enter/", enter), path("status.json", api_status)]
api_urlpatterns = [path("pair", api_pair), path("beat", api_beat), path("changes", api_changes), path("take", api_take),
                   path("code", api_code), path("control", api_control), path("app", api_app), path("bye", api_bye)]
