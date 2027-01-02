"""/news/<token>/ — one edition of somebody's newspaper for whoever has its link: the paper alone, no menus, no sign-in, no
scripts. The link names one edition, cannot be guessed, and ends by itself. News of the box is left out unless its reader
wanted it in; the reader's name never stands there."""
import os
import re
import secrets
from functools import lru_cache

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import path
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.safestring import mark_safe

from apps.core.models import ApplianceSettings

from . import news, notices, press, relay
from .models import BuddyPerson, BuddySettings, Paper

SAFE = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}


def setup_of(user):
    return notices.clean((BuddyPerson.objects.filter(user=user).first() or BuddyPerson()).paper)


def open_link(x, days):
    """Give an edition its link (the same one while it is open)."""
    if not x.token:
        x.token = secrets.token_urlsafe(24)
    x.link_until = timezone.now() + timezone.timedelta(days=days)
    x.save(update_fields=["token", "link_until", "updated"])
    return x.token


def link(x, setup=None):
    """→ (the address, does it open from anywhere) or ("", False)"""
    if not alive(x):
        return "", False
    at, far = relay.base((setup or setup_of(x.user))["mail"]["base"])
    return (f"{at}/{x.token}/" if at else ""), far


def alive(x):
    return bool(x.token and x.status == "ready" and x.link_until and x.link_until > timezone.now())


def _get(token):
    b = BuddySettings.get()
    x = Paper.objects.select_related("user").filter(token=token).first() if b.enabled and b.news and len(token) >= 24 else None
    if x is None or not alive(x) or not x.user.is_active:
        raise Http404
    return x


@lru_cache(maxsize=2)
def _css(at):
    with open(os.path.join(settings.BASE_DIR, "static", "buddy", "np.css"), encoding="utf-8") as f:
        return mark_safe(re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S).replace("url(fonts/", "url(../type/"))


def context(x, public=True):
    """An edition for a template: with dates, and the side column as its reader wants it."""
    from .views import _at, _side
    setup = setup_of(x.user)
    for g in x.pages:
        for r in g["stories"]:
            r["at"] = _at(r["when"])
    side = [g for g in _side(x, setup) if not public or not g.get("private") and (g["kind"] != "box" or setup["mail"]["box"])]
    from .countries import NAMES
    return {"x": x, "b": BuddySettings.get(), "side": side, "style": setup["style"], "public": public, "country": NAMES.get(x.country, ""), "no": Paper.objects.filter(user=x.user, created__lte=x.created).count()}


def page(request, token):
    x = _get(token)
    r = render(request, "buddy/public.html", {**context(x), "css": _css(os.path.getmtime(os.path.join(settings.BASE_DIR, "static", "buddy", "np.css")))})
    for k, v in SAFE.items():
        r[k] = v
    return r


def pic(request, token, n):
    x = _get(token)
    f = os.path.join(news.folder(x), f"{int(n)}.jpg")
    if not os.path.isfile(f):
        raise Http404
    r = FileResponse(open(f, "rb"), content_type="image/jpeg")
    r["Cache-Control"], r["X-Content-Type-Options"] = "private, max-age=3600", "nosniff"
    return r


def font(request, name):
    if name not in press.FONTS:
        raise Http404
    with open(os.path.join(settings.BASE_DIR, "static", "buddy", "fonts", f"{name}.ttf"), "rb") as f:
        r = HttpResponse(f.read(), content_type="font/ttf")
    r["Cache-Control"], r["Access-Control-Allow-Origin"] = "public, max-age=604800", "*"
    return r


# ------------------------------------------------------------------ by email
def mail(x):
    """The edition to its reader's own address: the headlines in the email, and the link to the whole paper. → "" or why not"""
    from apps.core.services import mail as post
    setup = setup_of(x.user)
    to = setup["mail"]["to"] or x.user.email
    if not to:
        why = "There is no email address to send it to."
    else:
        open_link(x, setup["mail"]["days"])
        url, far = link(x, setup)
        c = {**context(x), "url": url, "far": far, "days": setup["mail"]["days"], "look": LOOK[setup["style"]], "appliance": ApplianceSettings.get()}
        heads = [r["title"] for g in x.pages for r in g["stories"][:2]][:6]
        text = f"{x.title}, {date_format(timezone.localtime(x.created), 'l, j F Y')}\n\n" + "\n".join(f"- {h}" for h in heads) + (f"\n\nRead the whole paper:\n{url}\n" if url else "\n")
        ok, why = post.send(to, re.sub(r"[\r\n]+", " ", f"{x.title}: {heads[0] if heads else 'your paper of today'}")[:150], text, html=render_to_string("buddy/mail.html", c))
        why = "" if ok else why or "The email did not go out."
    x.mailed, x.mail_note = None if why else timezone.now(), why[:300]
    x.save(update_fields=["mailed", "mail_note", "updated"])
    return why


# paper, ink, quiet ink, line, accent, headline font: mail programs know no variables and no fonts of ours
LOOK = {"broadsheet": ("#f9f4e7", "#1d1914", "#5d5344", "#b7ac94", "#1d1914", "Georgia,'Times New Roman',serif"), "street": ("#ffffff", "#111111", "#55585c", "#c9ccd0", "#d3121d", "Impact,'Arial Black',Arial,sans-serif"),
        "market": ("#fce9da", "#2b2320", "#6d5a4f", "#d8bda8", "#0b6470", "Georgia,'Times New Roman',serif"), "glossy": ("#ffffff", "#17202b", "#5b6672", "#d5dbe1", "#12507b", "Didot,Georgia,serif"),
        "gazette": ("#f3f6ef", "#14251b", "#4a5c50", "#a9b8ab", "#0b5a35", "Georgia,'Times New Roman',serif"), "wire": ("#f1f5ea", "#20241c", "#5a6152", "#b9c4ac", "#20241c", "'Courier New',Courier,monospace")}

urlpatterns = [path("type/<slug:name>.ttf", font), path("<str:token>/", page), path("<str:token>/<int:n>.jpg", pic)]
