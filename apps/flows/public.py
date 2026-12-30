"""/f/flow/<token>/ — where a request stands, for who has the link: people without an account."""
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import path

from apps.files import parts

from . import engine
from .models import Case
from .views import answers, fix_json

WORD = {"approve": "Somebody decides", "task": "Somebody works on it", "sign": "Waiting for a signature", "fix": "Waiting for you", "wait": "Waiting", "ai": "It is checked"}


def follow(request, token):
    c = Case.objects.select_related("flow", "version").filter(token=token).first()
    if c is None or not parts.on("flows"):
        raise Http404
    now = list(c.steps.filter(state="open"))
    fix, err = next((s for s in now if s.kind == "fix"), None), ""
    if request.method == "POST" and fix is not None:
        try:
            engine.answer(c.pk, fix.pk, answers(c, {k[2:]: v for k, v in request.POST.items() if k.startswith("q_")}), c.starter_name)
            return redirect(f"/f/flow/{token}/")
        except engine.FlowError as e:
            err = str(e)
    say = [e for e in c.events.filter(kind__in=("start", "back", "answer", "end"))]
    return render(request, "flows/follow.html", {"title": c.title, "case": c, "now": sorted({WORD.get(s.kind, "On its way") for s in now}), "fix": fix_json(c, fix) if fix else None, "err": err, "events": say})


urlpatterns = [path("<str:token>/", follow)]
