"""Webhook: anything that can call a web address.

    GET  /iot/hook/<token>/?device=gate&contact=open
    POST /iot/hook/<token>/     {"device": "gate", "contact": "open", "battery": 87}
    POST /iot/hook/<token>/gate {"contact": "open"}

The device name becomes a thing the first time it is heard; values use the box's words (contact, occupancy,
smoke, water_leak, temperature, state…).  Also understood: Shelly action URLs (?device=…&contact=open), and a
list of readings at once ({"readings": [{…}, {…}]}).  A thing can be given a command address (config
"command_url": "http://esp32.local/relay?cmd={cmd}") to be switched by automations."""
import json
import logging

import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from ..services import signals
from . import GatewayError

log = logging.getLogger("ehs.iot")
SKIP = {"device", "name", "id", "token", "kind", "area"}


@csrf_exempt
def hook(request, token, device=""):
    from ..models import Gateway
    gw = Gateway.objects.filter(token=token, kind="webhook", enabled=True).first()
    if gw is None:
        return JsonResponse({"error": "unknown address"}, status=404)
    items = []
    if request.method == "POST" and request.body:
        try:
            body = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            body = dict(request.POST.items())
        if isinstance(body, dict) and isinstance(body.get("readings"), list):
            items = [x for x in body["readings"] if isinstance(x, dict)]
        elif isinstance(body, list):
            items = [x for x in body if isinstance(x, dict)]
        elif isinstance(body, dict):
            items = [body]
    q = {k: v for k, v in request.GET.items()}
    if q and not items:
        items = [q]
    elif q:
        items = [dict(q, **i) for i in items]
    n = 0
    for it in items:
        dev = str(it.get("device") or it.get("name") or it.get("id") or device or "webhook")[:120]
        props = {k: v for k, v in it.items() if k not in SKIP}
        t = signals.ingest(gw, f"hook:{dev}", props, name=dev, kind=it.get("kind") or None,
                           info={"via": "Webhook", "ip": getattr(request, "client_ip", "")})
        if t and it.get("area") and not t.area:
            from ..models import Thing
            Thing.objects.filter(pk=t.pk).update(area=str(it["area"])[:80])
        n += 1 if t else 0
    from django.utils import timezone
    Gateway.objects.filter(pk=gw.pk).update(status="ok", last_seen=timezone.now(), status_note=f"last call: {n} thing(s)")
    return JsonResponse({"ok": True, "things": n})


def command(thing, cmd, value=None):
    url = (thing.config or {}).get("command_url")
    if not url:
        raise GatewayError(f"give {thing.name} a command address (http://…{{cmd}}) to switch it")
    url = url.replace("{cmd}", cmd).replace("{value}", str(value or ""))
    if not url.startswith(("http://", "https://")):
        raise GatewayError("the command address must start with http://")
    try:
        r = requests.get(url, timeout=6)
    except requests.RequestException as e:
        raise GatewayError(f"the device did not answer ({e.__class__.__name__})") from None
    if r.status_code >= 400:
        raise GatewayError(f"the device answered {r.status_code}")
    return f"{thing.name}: {cmd}"
