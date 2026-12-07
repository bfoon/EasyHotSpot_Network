"""REST endpoints the lab engine (built-in or on another machine) talks to.  Token auth."""
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from . import services
from .models import LabRun
from .permissions import LabEngine


@api_view(["GET"])
@permission_classes([LabEngine])
def hello(request):
    return Response(services.hello())


@api_view(["POST"])
@permission_classes([LabEngine])
def start(request):
    run = services.start_run(request.data, request.user)
    return Response({"run": str(run.pk)})


@api_view(["POST"])
@permission_classes([LabEngine])
def vouchers(request):
    run = LabRun.objects.filter(status="running").order_by("-started_at").first()
    try:
        return Response(services.issue_vouchers(request.data.get("quantity", 1), request.data.get("plan") or "", run))
    except ValueError as e:
        return Response({"error": str(e)}, status=400)


@api_view(["GET"])
@permission_classes([LabEngine])
def observe(request):
    try:
        since = float(request.query_params.get("since") or 0)
    except ValueError:
        since = 0
    return Response(services.observe(since))


@api_view(["POST"])
@permission_classes([LabEngine])
def finish(request):
    run = get_object_or_404(LabRun, pk=request.data.get("run"))
    summary = request.data.get("summary") or {}
    services.finish_run(run, summary, request.data.get("report") or "",
                        status="failed" if summary.get("status") == "error" else "done")
    return Response({"ok": True})


@api_view(["POST"])
@permission_classes([LabEngine])
def cleanup(request):
    return Response(services.cleanup())
