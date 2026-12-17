"""URLs for tests/test_background.py: views that take a while."""
import time

from django.contrib import messages
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.urls import include, path


def slow(request):
    time.sleep(float(request.POST.get("secs", "0.6")))
    messages.success(request, "Router connected: 2 profiles ask this box.")
    return HttpResponseRedirect("/bgtest/done/")


def quick(request):
    messages.success(request, "Saved.")
    return HttpResponseRedirect("/bgtest/done/")


def broken(request):
    time.sleep(0.6)
    raise RuntimeError("the router hung up")


def refused(request):
    time.sleep(0.6)
    messages.error(request, "No hotspot server profile found on the router.")
    return HttpResponseRedirect("/bgtest/done/")


def report(request):
    time.sleep(0.6)
    r = HttpResponse(b"a,b\n1,2\n", content_type="text/csv")
    r["Content-Disposition"] = 'attachment; filename="report.csv"'
    return r


def api(request):
    time.sleep(0.6)
    return JsonResponse({"ok": True})


urlpatterns = [
    path("bgtest/slow/", slow), path("bgtest/quick/", quick), path("bgtest/broken/", broken),
    path("bgtest/refused/", refused), path("bgtest/report/", report), path("bgtest/api/", api),
    path("", include("easyhotspot.urls")),
]
