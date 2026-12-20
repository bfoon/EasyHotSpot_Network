"""Network › Doctor & tools (/network/diag/): the network doctor, and the tools to find a root cause by hand.

GET  /network/diag/                 the page
POST /network/diag/                 the old one-tool form (ping / traceroute / mtr / dns / arping) still works
POST /network/diag/run/             {tool, …} → a result, or {"job": id} for the long ones
GET  /network/diag/job/<id>/        a long tool's steps and result
POST /network/diag/job/<id>/stop/   stop the line watch
POST /network/diag/fix/             {test, key} → one of the doctor's fixes
GET  /network/diag/test/<id>/       a kept result
GET  /network/diag/capture/<name>   a packet capture (.pcap)
POST /network/diag/settings/        the speed-test settings
"""
import json
import os
import re
import uuid

from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.views import View
from django.views.decorators.http import require_GET, require_POST

from agent import client as agent
from apps.core.models import audit

from . import jobs
from . import nettools as nt
from . import routertools as rt
from . import slowdoctor
from .models import NetTest, NetworkSettings, WanLink

QUICK = {"ping", "traceroute", "mtr", "dns", "arping"}
CAPTURE_RE = re.compile(r"^cap-\d{8}-\d{6}-[0-9a-f]{6}\.pcap$")


def _body(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or b"{}")
        except ValueError:
            return {}
    return request.POST.dict()


def _router(pk):
    from apps.mikrotik.models import MikroTik
    try:
        uuid.UUID(str(pk))
    except ValueError:
        raise nt.ToolError("Pick a router.")
    mt = MikroTik.objects.filter(pk=pk, enabled=True).first()
    if mt is None:
        raise nt.ToolError("That router is not on the box (or it is switched off).")
    return mt


def qr_svg(text):
    import io

    import qrcode
    import qrcode.image.svg
    buf = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=6, border=1).save(buf)
    svg = buf.getvalue().decode()
    return svg[svg.index("<svg"):]


def speed_urls(request):
    """Where phones open the speed test: this page's address, and the box's address on each of its networks."""
    from apps.mikrotik.models import MikroTik
    from apps.network.models import Network
    urls = [f"http://{request.get_host()}/speed/"]
    for n in Network.objects.all():
        gw = (n.cidr or "").split("/")[0]
        if gw:
            urls.append(f"http://{gw}/speed/")
    for m in MikroTik.objects.filter(enabled=True).exclude(box_address=None):
        urls.append(f"http://{m.box_address}/speed/")
    return list(dict.fromkeys(urls))


def _context(request, **extra):
    from django.utils.safestring import mark_safe

    from apps.mikrotik.models import MikroTik
    ns = NetworkSettings.get()
    urls = speed_urls(request)
    try:
        qr = mark_safe(qr_svg(urls[0]))
    except Exception:                                    # noqa: BLE001 — no QR, the address is still shown
        qr = ""
    since = timezone.now() - timezone.timedelta(days=30)
    speeds = list(NetTest.objects.filter(kind="speed", created__gte=since).order_by("created")[:400])
    series = {}
    for t in speeds:
        for name, v in (t.summary.get("lines") or {}).items():
            series.setdefault(name, []).append([t.created.isoformat(), (v or [None])[0]])
    doctor = NetTest.objects.filter(kind="doctor").first()
    return {"wans": WanLink.objects.filter(enabled=True).order_by("priority", "name"),
            "routers": MikroTik.objects.filter(enabled=True).order_by("name"),
            "ns": ns, "doctor": doctor, "series": series,
            "devices": NetTest.objects.filter(kind="device")[:12],
            "recent": NetTest.objects.exclude(kind="device")[:20],
            "captures": NetTest.objects.filter(kind="capture", created__gte=timezone.now() - timezone.timedelta(days=1))[:10],
            "running": jobs.running("doctor") or jobs.running("speed"), "speed_urls": urls, "qr": qr, **extra}


class ToolsView(View):
    def get(self, request):
        return render(request, "network/tools.html", _context(request))

    def post(self, request):                             # the old form: one tool, its text
        kind = request.POST.get("kind", "ping")
        target = request.POST.get("target", "").strip()
        iface = request.POST.get("iface") or None
        try:
            res = agent.call("diag", kind=kind, target=target, iface=iface, count=int(request.POST.get("count", 4)),
                             timeout=90)
            output = res["output"] or "(no output)"
        except (agent.AgentError, ValueError) as e:
            output = f"Error: {e}"
        audit(request, "diag", None, kind=kind, target=target)
        return render(request, "network/tools.html", _context(request, output=output, kind=kind, target=target,
                                                              iface=iface))


def _lines(d):
    names = d.get("lines") or d.get("line") or []
    if isinstance(names, str):
        names = [n for n in names.split(",") if n]
    return names or None


@require_POST
def run(request):
    d = _body(request)
    tool = d.get("tool", "")
    user = request.user
    try:
        if tool in QUICK:
            target = str(d.get("target") or "1.1.1.1").strip()
            r = agent.call("diag", kind=tool, target=target, iface=d.get("iface") or None,
                           count=int(d.get("count") or 4), timeout=120)
            audit(request, "diag", None, kind=tool, target=target)
            return JsonResponse({"ok": True, "output": r.get("output") or "(no output)"})
        if tool == "path":
            r = nt.path(str(d.get("target") or "1.1.1.1").strip(), iface=d.get("iface") or None,
                        count=int(d.get("count") or 10))
            nt.save_test("path", f"Path to {r['target']}" + (f" — loss from {r['loss_from']}" if r["loss_from"] else ""),
                         r, by=user, summary={"hops": len(r["hops"]), "loss_from": r["loss_from"]})
            return JsonResponse({"ok": True, **r})
        if tool == "dnsbench":
            r = nt.dns_bench()
            nt.save_test("dns", "DNS: fastest " + (", ".join(r["fastest"]) or "—"), r, by=user)
            return JsonResponse({"ok": True, **r})
        if tool == "mtu":
            rows = nt.mtu(str(d.get("target") or "1.1.1.1"), names=_lines(d))
            nt.save_test("mtu", " · ".join(f"{x['line']} {x.get('mtu') or '?'}" for x in rows), {"rows": rows}, by=user)
            return JsonResponse({"ok": True, "rows": rows})
        if tool == "port":
            host, port = str(d.get("host") or "").strip(), d.get("port") or 443
            rows = nt.port(host, int(port), names=_lines(d))
            nt.save_test("port", f"{host}:{port} " + " · ".join(f"{x['line']} {'open' if x.get('open') else 'closed'}"
                                                                 for x in rows), {"rows": rows}, by=user)
            return JsonResponse({"ok": True, "rows": rows})
        if tool == "facts":
            f = nt.facts()
            return JsonResponse({"ok": True, "facts": f, "lines": nt.lines(f)})
        if tool == "share":
            return JsonResponse({"ok": True, **nt.share()})
        if tool == "top":
            return JsonResponse({"ok": True, **nt.top(int(d.get("seconds") or 3))})
        if tool == "router_top":
            return JsonResponse({"ok": True, **rt.torch(_router(d.get("router")), d.get("iface") or "",
                                                         int(d.get("seconds") or 3))})
        if tool == "router_ping":
            from apps.mikrotik.services import routeros
            mt = _router(d.get("router"))
            with routeros.api(mt, timeout=20) as c:
                r = rt.ping(c, str(d.get("target") or "1.1.1.1").strip(), int(d.get("count") or 5))
            return JsonResponse({"ok": True, **r})
        # the long ones: a job the page follows
        if tool == "doctor":
            routers = d.get("routers") or None
            quick = bool(d.get("quick"))
            audit(request, "network.doctor", None, quick=quick)
            jid = jobs.start("doctor", lambda job: slowdoctor.run(step=job.step, routers=routers, quick=quick, by=user),
                             by=user)
            return JsonResponse({"ok": True, "job": jid})
        if tool == "speed":
            names, up, secs = _lines(d), d.get("up", True) not in (False, "0", "false", ""), int(d.get("seconds") or 8)
            jid = jobs.start("speed", lambda job: nt.speed(names=names, up=up, seconds=secs, by=user, step=job.step),
                             by=user)
            return JsonResponse({"ok": True, "job": jid})
        if tool == "watch":
            secs, names = int(d.get("seconds") or 120), _lines(d)

            def watch(job):
                pts = []

                def on_round(r, n):
                    pts.append(r)
                    job.put(rounds=pts[-180:], n=n, of=secs)
                res = nt.watch(secs, names, on_round=on_round, stop=job.stopped)
                nt.save_test("watch", " · ".join(f"{x['line']}: {x['verdict']}" for x in res["lines"]), res, by=user,
                             summary={x["line"]: [x["gw_loss"], x["net_loss"], x["median_ms"]] for x in res["lines"]})
                return res
            return JsonResponse({"ok": True, "job": jobs.start("watch", watch, by=user)})
        if tool == "capture":
            iface, flt, secs = d.get("iface") or "any", str(d.get("filter") or ""), int(d.get("seconds") or 10)
            audit(request, "network.capture", None, iface=iface, filter=flt, seconds=secs)
            return JsonResponse({"ok": True, "job": jobs.start("capture", lambda job: nt.capture(iface, flt, secs, by=user),
                                                               by=user)})
        if tool == "router_speed":
            mt = _router(d.get("router"))
            ns = NetworkSettings.get()

            def go(job):
                job.step("router", f"Measuring {mt.name}…", "run")
                r = rt.examine(mt, speed=True, cap_mb=ns.speedtest_mb or 25)
                nt.save_test("router", f"{mt.name}: box → router {nt.fmt((r.get('from_box') or {}).get('mbps'))}, "
                             f"internet {nt.fmt((r.get('from_net') or {}).get('mbps'))}", r, by=user,
                             summary={"router": mt.name, "box": (r.get("from_box") or {}).get("mbps"),
                                      "net": (r.get("from_net") or {}).get("mbps"), "cpu": r.get("cpu_load")})
                job.step("router", f"{mt.name} measured", "ok" if r.get("ok") else "fail")
                return r
            return JsonResponse({"ok": True, "job": jobs.start("router", go, by=user)})
        return JsonResponse({"ok": False, "error": "Unknown tool."}, status=400)
    except (nt.ToolError, ValueError, agent.AgentError) as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    except Exception as e:                                # noqa: BLE001 — a router's own words, not a stack trace
        from apps.mikrotik.services import routeros
        return JsonResponse({"ok": False, "error": routeros.router_message(e)}, status=400)


@require_GET
def job(request, jid):
    rec = jobs.get(jid)
    if rec is None:
        raise Http404
    return JsonResponse(rec)


@require_POST
def job_stop(request, jid):
    jobs.stop(jid)
    return JsonResponse({"ok": True})


@require_POST
def fix(request):
    d = _body(request)
    try:
        uuid.UUID(str(d.get("test")))
        t = NetTest.objects.get(pk=d.get("test"), kind="doctor")
    except (ValueError, NetTest.DoesNotExist):
        return JsonResponse({"ok": False, "error": "That report is gone — run the doctor again."}, status=404)
    try:
        did = slowdoctor.apply_fix(t, str(d.get("key") or ""), by=request.user)
    except ValueError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    audit(request, "network.doctor.fix", None, key=d.get("key"), did=did)
    fixed = list(t.result.get("fixed") or [])
    fixed.append(d.get("key"))
    t.result["fixed"] = fixed
    t.save(update_fields=["result", "updated"])
    return JsonResponse({"ok": True, "did": did})


@require_GET
def test(request, pk):
    try:
        uuid.UUID(str(pk))
        t = NetTest.objects.get(pk=pk)
    except (ValueError, NetTest.DoesNotExist):
        raise Http404
    return JsonResponse({"id": str(t.pk), "kind": t.kind, "title": t.title, "at": t.created.isoformat(),
                         "result": t.result, "summary": t.summary})


@require_GET
def capture_file(request, name):
    from agent.nettools import CAPTURE_DIR
    if not CAPTURE_RE.match(name):
        raise Http404
    p = os.path.join(CAPTURE_DIR, name)
    if not os.path.exists(p):
        raise Http404
    audit(request, "network.capture.download", None, name=name)
    return FileResponse(open(p, "rb"), as_attachment=True, filename=name, content_type="application/vnd.tcpdump.pcap")


@require_POST
def tool_settings(request):
    d = _body(request)
    ns = NetworkSettings.get()
    url = str(d.get("speedtest_url") or "").strip()
    if url and not re.match(r"^https?://[A-Za-z0-9.\-:/?=&_%~+]{1,400}$", url):
        return JsonResponse({"ok": False, "error": "That address does not look like a web address (http://…)."}, status=400)
    ns.speedtest_url = url
    try:
        ns.speedtest_every = max(0, min(int(d.get("speedtest_every") or 0), 168))
        ns.speedtest_mb = max(5, min(int(d.get("speedtest_mb") or 25), 500))
    except ValueError:
        return JsonResponse({"ok": False, "error": "Hours and megabytes are whole numbers."}, status=400)
    ns.save()
    audit(request, "network.speedtest.settings", None, every=ns.speedtest_every, mb=ns.speedtest_mb)
    return JsonResponse({"ok": True})


urlpatterns = [
    path("diag/", ToolsView.as_view()),
    path("diag/run/", run),
    path("diag/job/<str:jid>/", job),
    path("diag/job/<str:jid>/stop/", job_stop),
    path("diag/fix/", fix),
    path("diag/test/<str:pk>/", test),
    path("diag/capture/<str:name>", capture_file),
    path("diag/settings/", tool_settings),
]
