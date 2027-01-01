"""/pocket/ — get the apps; /pocket/chat/, /pocket/meet/, /pocket/photos/, /pocket/files/ and /pocket/protect/ are the same screens in a browser (an iPhone puts them on its home screen)."""
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles import finders
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.views.decorators.csrf import ensure_csrf_cookie

from apps.core.models import audit
from apps.files import access
from apps.link.views import qr_data_uri

from . import apks
from .protect import profile

NAMES = {"chat": "EHS Chat", "meet": "EHS Meeting Notes", "photos": "EHS Photos", "files": "EHS Files", "protect": "EasyProtect"}

MORE = {"files": ("pocket/paper.js",), "protect": ("pocket/links.js",), "chat": [f"pocket/{n}.js" for n in ("voice", "chat-cards", "chat-call", "chat-room")], "meet": [f"pocket/{n}.js" for n in ("voice", "meet-ears", "meet-pen", "meet-room")]}


def get(request):
    """Open to everybody on the box's network, like the other app's page: a phone has to load the app before it can sign in."""
    admin = access.is_admin(request.user)
    if request.method == "POST":
        if not admin:
            raise Http404
        try:
            if request.FILES.get("apk"):
                i = apks.upload(request.FILES["apk"])
            else:
                i = list(apks.fetch().values())[0]
            audit(request, "pocket.apk", None, version=i["version"])
            messages.success(request, f"{i['file']} is ready for the phones.")
        except Exception as e:                                # noqa: BLE001 — no internet, no release, a wrong file
            messages.error(request, str(e)[:300])
        return redirect("/pocket/")
    have = apks.info()
    url = request.build_absolute_uri("/pocket/")
    return render(request, "pocket/get.html", {"title": "The apps for your phone", "apps": [{"key": k, "name": n, **have.get(k, {})} for k, n in NAMES.items()], "admin": admin, "qr": qr_data_uri(url, 6), "url": url})


def load(request, which):
    p = apks.path(which) if which in NAMES else None
    if p is None:
        raise Http404("That app is not on this box yet.")
    r = FileResponse(open(p, "rb"), content_type="application/vnd.android.package-archive", as_attachment=True, filename=p.name)
    r["X-Content-Type-Options"] = "nosniff"
    return r


@ensure_csrf_cookie
@login_required
def app(request, which):
    if which not in NAMES:
        raise Http404
    if not access.can_use(request.user):
        return render(request, "files/no_access.html", {"title": NAMES[which]}, status=403)
    return render(request, "pocket/app.html", {"which": which, "name": NAMES[which], "css": f"pocket/{which}.css", "js": f"pocket/{which}.js", "more": MORE.get(which, ())})


def manifest(request, which):
    if which not in NAMES:
        raise Http404
    i = [{"src": f"/static/pocket/{which}-{s}.png", "sizes": f"{s}x{s}", "type": "image/png", "purpose": "any"} for s in (192, 512)]
    return HttpResponse(json.dumps({"name": NAMES[which], "short_name": NAMES[which].removeprefix("EHS "), "id": f"/pocket/{which}/", "start_url": f"/pocket/{which}/", "scope": f"/pocket/{which}/", "display": "standalone", "background_color": "#0c1311",
                                    "theme_color": "#0c1311", "icons": i}), content_type="application/manifest+json")


def worker(request, which):
    """The screens also open while the box is away."""
    f = finders.find("pocket/worker.js")
    if which not in NAMES or not f:
        raise Http404
    r = HttpResponse(open(f).read(), content_type="application/javascript")
    r["Cache-Control"] = "no-cache"
    return r


urlpatterns = [path("", get), path("protect.mobileconfig", profile), path("<slug:which>.apk", load), path("<slug:which>/", app), path("<slug:which>/manifest.webmanifest", manifest), path("<slug:which>/worker.js", worker)]
