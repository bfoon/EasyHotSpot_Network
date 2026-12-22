"""/api/v1/docker/helper/… — what the Windows build PCs ask. Each one signs every request with its own key
(Authorization: Bearer …); the box keeps only the key's hash."""
import json
import tempfile

from django.http import FileResponse, HttpResponseForbidden, JsonResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt

from .models import HelperJob
from .services import helpers


def _helper(request):
    auth = request.headers.get("Authorization", "")
    return helpers.by_token(auth[7:].strip() if auth.startswith("Bearer ") else "")


def _job(request, job_id):
    h = _helper(request)
    if h is None:
        return None, None
    hj = HelperJob.objects.filter(pk=job_id, helper=h).select_related("pjob__pipeline", "helper").first()
    return h, hj


@csrf_exempt
def poll(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST"}, status=405)
    h = _helper(request)
    if h is None:
        return JsonResponse({"error": "unknown key: add the PC again on the box (Docker apps & tools › Windows build PCs)"},
                            status=403)
    try:
        info = json.loads(request.body or b"{}")
    except ValueError:
        info = {}
    helpers.seen(h, info if isinstance(info, dict) else {}, getattr(request, "META", {}).get("REMOTE_ADDR", ""))
    job = helpers.next_job(h)
    return JsonResponse({"job": job} if job else {"wait": 10})


def source(request, job_id):
    h, hj = _job(request, job_id)
    if hj is None:
        return HttpResponseForbidden("no such step for this PC")
    p = hj.source_path()
    if not p.exists():
        return JsonResponse({"error": "the step's files are gone (it was canceled)"}, status=410)
    return FileResponse(open(p, "rb"), content_type="application/zip", filename=f"{hj.pk}.zip")


@csrf_exempt
def log(request, job_id):
    h, hj = _job(request, job_id)
    if hj is None:
        return HttpResponseForbidden("no such step for this PC")
    try:
        text = str(json.loads(request.body or b"{}").get("text", ""))
    except (ValueError, AttributeError):
        text = ""
    helpers.log(hj, text)
    return JsonResponse({"ok": True, "canceled": hj.status == "canceled"})


@csrf_exempt
def done(request, job_id):
    h, hj = _job(request, job_id)
    if hj is None:
        return HttpResponseForbidden("no such step for this PC")
    if hj.status != "running":
        return JsonResponse({"ok": True, "ignored": hj.status})
    try:
        code = int(request.GET.get("code", "1"))
    except ValueError:
        code = 1
    import zipfile
    kept = 0
    with tempfile.NamedTemporaryFile(suffix=".zip", dir=_tmp()) as tmp:
        size = 0
        while True:                                    # streamed: a build's files can be hundreds of MB
            chunk = request.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_UPLOAD:
                helpers.finish(hj, 1)
                return JsonResponse({"error": "the files are larger than 4 GB"}, status=413)
            tmp.write(chunk)
        tmp.flush()
        if size and zipfile.is_zipfile(tmp.name):
            kept = helpers.finish(hj, code, tmp.name)
        else:
            helpers.finish(hj, code)
    return JsonResponse({"ok": True, "files": kept})


MAX_UPLOAD = 4 * 1024 ** 3


def _tmp():
    from pathlib import Path

    from django.conf import settings
    d = Path(settings.DATA_DIR) / "docker" / "helper"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


urlpatterns = [
    path("helper/poll", poll),
    path("helper/job/<uuid:job_id>/source", source),
    path("helper/job/<uuid:job_id>/log", log),
    path("helper/job/<uuid:job_id>/done", done),
]
