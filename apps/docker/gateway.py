"""/gw/<app or project>/… — one API for every web app, for any program of yours (key: Authorization: Bearer ehk_… or
X-API-Key). What a key may do is on Docker › API & access; services/access.py checks it at every call.

    GET  /gw/shop/                     what this key may do
    GET  /gw/shop/openapi.json         the same, for tools that read OpenAPI
    ANY  /gw/shop/app/<path>           the app's own pages and API
    GET  /gw/shop/data/                its tables           GET  /gw/shop/data/orders/?status=eq.paid&order=-id&limit=20
    POST /gw/shop/data/orders/         add a row            GET | PATCH | DELETE /gw/shop/data/orders/17/
    POST /gw/shop/do/<operation>       any operation: status, logs, deploy, restart, files, read_file, commit …
    POST /gw/shop/mcp                  the same operations for an AI (Model Context Protocol)

On the public address the same paths start with /_ehs/ instead of /gw/<app>/."""
import json
import re
import time

from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.urls import re_path
from django.views.decorators.csrf import csrf_exempt

from .models import WebApp
from .services import access as A

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade",
       "set-cookie", "content-security-policy", "x-frame-options", "server", "date"}
NAME = r"(?P<name>[a-z0-9][a-zA-Z0-9_.-]{0,99})"
# an answer of an app is never a page of this website: no scripts here, no guessing what it is
SAFE = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
MCP_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


def _key(request):
    k = request.headers.get("X-API-Key", "").strip()
    if k:
        return k
    auth = request.headers.get("Authorization", "")
    return auth[7:].strip() if auth[:7].lower() == "bearer " else ""


def _cors(request, resp, row):
    """Only websites the key's owner named may read answers in a browser."""
    origin = request.headers.get("Origin", "")
    if origin and row is not None:
        ok = [o.strip().rstrip("/") for o in row.origins.replace(",", "\n").splitlines() if o.strip()]
        if "*" in ok or origin.rstrip("/") in ok:
            resp["Access-Control-Allow-Origin"] = origin
            resp["Vary"] = "Origin"
    return resp


def gate(fn):
    @csrf_exempt
    def view(request, name, **kw):
        if request.method == "OPTIONS":                     # a browser asks first, without the key: the answer is general
            r = HttpResponse(status=204)
            if request.headers.get("Origin"):
                r["Access-Control-Allow-Origin"] = request.headers["Origin"]
                r["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE"
                r["Access-Control-Allow-Headers"] = "Authorization, X-API-Key, Content-Type, Mcp-Protocol-Version, Mcp-Session-Id"
                r["Access-Control-Max-Age"] = "600"
                r["Vary"] = "Origin"
            return r
        row = None
        try:
            row = A.by_key(_key(request), name, _ip(request))
            resp = fn(request, row, **kw)
        except A.AccessError as e:
            resp = JsonResponse({"error": str(e)}, status=e.status)
            if e.status == 401:
                resp["WWW-Authenticate"] = "Bearer"
        for k, v in SAFE.items():
            resp.headers.setdefault(k, v)
        return _cors(request, resp, row)
    return view


def _body(request):
    if not request.body:
        return {}
    try:
        b = json.loads(request.body)
    except ValueError:
        raise A.AccessError("The body is not JSON.", 400) from None
    if not isinstance(b, dict):
        raise A.AccessError("The body must be a JSON object.", 400)
    return b


@gate
def info(request, row):
    return JsonResponse({"name": row.target, "key": row.name, "may": row.scopes, "calls_a_minute": row.rate,
                         "until": row.expires.isoformat() if row.expires else None,
                         "operations": {o.name: {"about": o.about, "body": o.schema()} for o in A.allowed(row)}})


@gate
def openapi(request, row):
    base = "/_ehs" if request.headers.get("X-EHS-Public") else f"/gw/{row.target}"
    ok = {"200": {"description": "The answer"}, "403": {"description": "Not allowed, or stopped"}}
    paths = {f"{base}/do/{o.name}": {"post": {"operationId": o.name, "summary": o.about, "responses": ok, **({"requestBody": {
        "content": {"application/json": {"schema": o.schema()}}}} if o.params else {})}} for o in A.allowed(row)}
    return JsonResponse({"openapi": "3.1.0", "info": {"title": f"{row.target} on EasyHotSpot", "version": "1"},
                         "servers": [{"url": "/"}], "security": [{"key": []}],
                         "components": {"securitySchemes": {"key": {"type": "http", "scheme": "bearer"}}}, "paths": paths})


@gate
def do(request, row, what):
    if request.method != "POST":
        raise A.AccessError("Use POST.", 405)
    return JsonResponse(A.run(row, what, _body(request), ip=_ip(request)), json_dumps_params={"default": str})


# ─────────────────────────────── the database, the REST way ───────────────────────────────
def _query(q):
    """?status=eq.paid&total=gt.100&order=-id&limit=20&offset=0&columns=id,total — a value alone means eq."""
    where, args = {}, {}
    for k in q:
        v = q.get(k)
        if k in ("limit", "offset"):
            if not v.isdigit():
                raise A.AccessError(f"{k} is a number.", 400)
            args[k] = int(v)
        elif k == "order":
            args["order"] = v
        elif k == "columns":
            args["columns"] = [c for c in v.split(",") if c]
        else:
            for v in q.getlist(k):
                m = re.match(r"^(eq|ne|lt|lte|gt|gte|like|in)\.(.*)$", v, re.S)
                o, val = (m.group(1), m.group(2)) if m else ("eq", v)
                where.setdefault(k, {})[o] = val.split(",") if o == "in" else None if val == "null" and o in ("eq", "ne") else val
    return {**args, "where": where}


@gate
def data(request, row, table="", pk=""):
    ip, m = _ip(request), request.method
    if not table:
        out = A.run(row, "tables", ip=ip)
    elif m == "GET" and pk:
        t = A.run(row, "tables", ip=ip).get(table)
        got = A.run(row, "rows", {"table": table, "where": {t["key"]: pk}, "limit": 1}, ip=ip)["rows"] if t and t["key"] else []
        if not got:
            raise A.AccessError("There is no such row.", 404)
        out = got[0]
    elif m == "GET":
        out = A.run(row, "rows", {"table": table, **_query(request.GET)}, ip=ip)
    elif m == "POST" and not pk:
        return JsonResponse(A.run(row, "row_add", {"table": table, "values": _body(request)}, ip=ip), status=201)
    elif m in ("PATCH", "PUT") and pk:
        out = A.run(row, "row_change", {"table": table, "id": pk, "values": _body(request)}, ip=ip)
    elif m == "DELETE" and pk:
        out = A.run(row, "row_delete", {"table": table, "id": pk}, ip=ip)
    else:
        raise A.AccessError("Not this way: GET a table, POST to it, or GET, PATCH, DELETE one row.", 405)
    return JsonResponse(out, json_dumps_params={"default": str})


# ─────────────────────────────── the app itself ───────────────────────────────
@gate
def through(request, row, path):
    """The app's own answer, as it comes. The key stays here; the app's own sign-in goes through when the key was sent
    as X-API-Key."""
    A.check(row, "site")
    if not row.app_id:
        raise A.AccessError("This project is not a web app.", 400)
    if request.method not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
        raise A.AccessError("Not this method.", 405)
    raw = request.get_full_path()[len(f"/gw/{row.target}/app"):] or "/"
    headers = {"X-EHS-Key-Name": re.sub(r"[^\x20-\x7e]", "", row.name), "X-Forwarded-For": _ip(request), "Accept-Encoding": "identity"}
    for h in ("Content-Type", "Accept", "Accept-Language", "If-None-Match", "If-Modified-Since", "Range", "User-Agent"):
        if request.headers.get(h):
            headers[h] = request.headers[h]
    if request.headers.get("X-API-Key") and request.headers.get("Authorization"):
        headers["Authorization"] = request.headers["Authorization"]
    t0 = time.monotonic()
    try:
        r = A.local_request(row.app, request.method, raw, headers=headers, data=request.body or None, stream=True, timeout=100)
    except A.AccessError as e:
        A.used(row, f"{request.method} {path or '/'}", ok=False, note=e, ip=_ip(request))
        raise
    A.used(row, f"{request.method} {path or '/'}", ok=r.status_code < 500, note=str(r.status_code), ms=int((time.monotonic() - t0) * 1000), ip=_ip(request))

    def parts():
        try:
            yield from r.raw.stream(32768, decode_content=False)
        finally:
            r.close()
    resp = StreamingHttpResponse(parts(), status=r.status_code)
    del resp.headers["Content-Type"]
    for k, v in r.headers.items():
        if k.lower() not in HOP:
            resp.headers[k] = v
    return resp


# ─────────────────────────────── for an AI: the Model Context Protocol ───────────────────────────────
def _rpc(id, result=None, error=None):
    return {"jsonrpc": "2.0", "id": id, **({"error": error} if error else {"result": result})}


def _mcp_one(row, msg, ip):
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _rpc(None, error={"code": -32600, "message": "not a JSON-RPC message"})
    mid, method, p = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None                                         # a notification
    if method == "initialize":
        v = p.get("protocolVersion")
        return _rpc(mid, {"protocolVersion": v if v in MCP_VERSIONS else MCP_VERSIONS[0], "capabilities": {"tools": {}},
                          "serverInfo": {"name": f"easyhotspot-{row.target}", "version": "1"},
                          "instructions": f"The project “{row.target}” on its owner's EasyHotSpot box. Read before you change "
                                          "something. Commits go to your own branch and wait for the owner, unless a tool says otherwise."})
    if method == "ping":
        return _rpc(mid, {})
    if method == "tools/list":
        return _rpc(mid, {"tools": [{"name": o.name, "description": o.about, "inputSchema": o.schema(),
                                     "annotations": {"readOnlyHint": not o.acts}} for o in A.allowed(row)]})
    if method == "tools/call":
        try:
            out, bad = A.run(row, str(p.get("name") or ""), p.get("arguments") or {}, ip=ip), False
            text = json.dumps(out, default=str, ensure_ascii=False)
        except A.AccessError as e:
            text, bad = str(e), True
        return _rpc(mid, {"content": [{"type": "text", "text": text[:100000]}], "isError": bad})
    return _rpc(mid, error={"code": -32601, "message": f"no method {str(method)[:40]}"})


@gate
def mcp(request, row):
    if request.method != "POST":
        raise A.AccessError("This server only answers POST (no event stream).", 405)
    try:
        msg = json.loads(request.body or b"")
    except ValueError:
        return JsonResponse(_rpc(None, error={"code": -32700, "message": "not JSON"}), status=400)
    many = isinstance(msg, list)
    out = [r for r in (_mcp_one(row, m, _ip(request)) for m in (msg[:20] if many else [msg])) if r is not None]
    if not out:
        return HttpResponse(status=202)
    return JsonResponse(out if many else out[0], safe=False)


# ─────────────────────────────── an app that sleeps ───────────────────────────────
@csrf_exempt
def wake(request, name):
    """nginx (or ehs-share) sends a visitor here when nothing answers on the app's port."""
    a = WebApp.objects.filter(name=name).first() if request.headers.get("X-EHS-Wake") else None
    from apps.team.models import AppCopy
    r = AppCopy.objects.filter(name=name).first() if request.headers.get("X-EHS-Wake") else None
    if r is not None and (a is None or r.pk == a.pk):            # it lives on another box, or moves this very moment
        out = render(request, "docker/wake.html", {"title": r.title or name, "waking": True}, status=503)
        out["Retry-After"], out["Cache-Control"] = "3", "no-store"
        return out
    if a is None:
        return HttpResponse("Not found", status=404, content_type="text/plain")
    if a.status == "sleeping":
        from .tasks import app_wake
        app_wake.delay(str(a.pk))
    waking = a.status in ("sleeping", "starting", "deploying") or (a.status == "running" and a.health != "down")
    if "text/html" not in request.headers.get("Accept", "") or request.method != "GET":
        r = JsonResponse({"error": "waking up, try again in a few seconds" if waking else "this app is not running"}, status=503)
    else:
        r = render(request, "docker/wake.html", {"title": a.title, "waking": waking}, status=503)
    if waking:
        r["Retry-After"] = "3"
    r["Cache-Control"] = "no-store"
    return r


urlpatterns = [
    re_path(rf"^{NAME}/$", info),
    re_path(rf"^{NAME}/openapi\.json$", openapi),
    re_path(rf"^{NAME}/do/(?P<what>[a-z_]{{1,40}})/?$", do),
    re_path(rf"^{NAME}/data/$", data),
    re_path(rf"^{NAME}/data/(?P<table>[A-Za-z_][A-Za-z0-9_$]{{0,62}})/?$", data),
    re_path(rf"^{NAME}/data/(?P<table>[A-Za-z_][A-Za-z0-9_$]{{0,62}})/(?P<pk>[^/]{{1,200}})/?$", data),
    re_path(rf"^{NAME}/app(?P<path>/.*)?$", through),
    re_path(rf"^{NAME}/mcp/?$", mcp),
]
