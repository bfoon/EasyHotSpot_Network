"""System › Open from anywhere: open the door for a while, give keys, answer knocks, see who came."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.models import audit, role_of
from apps.network import myaddress

from . import door, relay
from .models import OutsideKey, OutsideSettings, OutsideTicket, OutsideVisit


def _admin(u):
    return role_of(u) in ("admin", "superadmin")


def _state(request):
    from apps.docker.services import share
    s, now, line = OutsideSettings.get(), timezone.now(), share.state()
    is_on = relay.on()
    return {"open": is_on, "url": s.url if is_on else "", "line": bool(line.get("ok")), "line_text": "" if line.get("ok") else line.get("text") or "",
            "left": max(0, int((s.until - now).total_seconds())) if s.until and is_on else None, "outside": bool(getattr(request, "outside", False)),
            "knocks": [{"id": str(t.pk), "name": t.name or "No name given", "browser": t.browser, "ip": t.ip, "choices": t.choices,
                        "left": int((t.until - now).total_seconds())} for t in door.waiting()] if is_on else [],
            "keys": [{"id": str(k.pk), "name": k.name, "browser": k.browser, "how": k.how, "here": k.fresh, "user": k.last_user, "ip": k.last_ip,
                      "last": k.last_at.isoformat() if k.last_at else "", "until": k.until.isoformat(), "mine": str(k.pk) == getattr(request, "outside_key", "")}
                     for k in OutsideKey.objects.filter(until__gt=now)],
            "spares": OutsideTicket.objects.filter(kind="spare", state="waiting", until__gt=now).count(),
            "visits": [{"at": v.at.isoformat(), "what": v.what, "text": v.text, "ip": v.ip, "good": v.good} for v in OutsideVisit.objects.all()[:40]]}


@login_required
def page(request):
    if not _admin(request.user):
        return HttpResponseForbidden("For admins.")
    s = OutsideSettings.get()
    return render(request, "outside/page.html", {"s": s, "hours": door.HOURS, "who": OutsideSettings.WHO, "state": _state(request),
                                                 "places": myaddress.now(0), "outside": getattr(request, "outside", False), "minutes": door.LINK_MINUTES})


@login_required
def live(request):
    if not _admin(request.user):
        return JsonResponse({"error": "For admins."}, status=403)
    return JsonResponse(_state(request), headers={"Cache-Control": "no-store"})


@login_required
@require_POST
def do(request, what):
    """Everything the page does. From outside only the careful half works: closing, taking keys away, answering a knock."""
    from .services import qr
    if not _admin(request.user):
        return JsonResponse({"error": "For admins."}, status=403)
    out, u, P = {}, request.user, request.POST
    if getattr(request, "outside", False) and what not in ("close", "forget", "yes", "no"):
        return JsonResponse({"error": "This works on the box's own network only. From outside you can close the door, take keys away and answer a knock."}, status=403)
    try:
        if what == "open":
            if not u.check_password(P.get("password") or ""):
                return JsonResponse({"error": "That is not your password."}, status=400)
            door.open_up(int(P.get("hours") or 1), by=u.get_username())
            audit(request, "outside.open", None, hours=P.get("hours"))
        elif what == "close":
            door.close(by=u.get_username())
            audit(request, "outside.close", None)
        elif what == "key":
            url, until = door.new_link(u, (P.get("name") or "").strip())
            out = {"link": url, "qr": qr(url), "seconds": int((until - timezone.now()).total_seconds())}
            audit(request, "outside.key", None)
        elif what == "spares":
            out = {"spares": door.new_spares(u)}
            audit(request, "outside.spares", None)
        elif what == "forget":
            k = OutsideKey.objects.filter(pk=P.get("id") or None).first()
            if k:
                k.delete()
                door.note("key", f"{k.name}: the key was taken away by {u.get_username()}")
                audit(request, "outside.forget", None, key=k.name)
        elif what == "yes":
            door.answer(P.get("id"), P.get("number") or "", u)
            audit(request, "outside.knock", None, answer="yes")
        elif what == "no":
            door.answer(P.get("id"), None, u)
        elif what == "rules":
            s = OutsideSettings.get()
            s.who = P["who"] if P.get("who") in dict(OutsideSettings.WHO) else s.who
            s.look_only, s.rooms_closed, s.knocking = P.get("look_only") == "1", P.get("rooms_closed") == "1", P.get("knocking") == "1"
            s.key_days = max(1, min(365, int(P.get("key_days") or 30)))
            s.save()
            audit(request, "outside.rules", None, who=s.who, look_only=s.look_only, rooms_closed=s.rooms_closed)
        else:
            return JsonResponse({"error": "What?"}, status=404)
    except door.DoorError as e:
        return JsonResponse({"error": str(e), "state": _state(request)}, status=400)
    except (ValueError, TypeError):
        return JsonResponse({"error": "That is not a number."}, status=400)
    return JsonResponse({**out, "state": _state(request)}, headers={"Cache-Control": "no-store"})


urlpatterns = [path("", page), path("live.json", live), path("do/<slug:what>/", do)]
