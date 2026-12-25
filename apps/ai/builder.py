"""Tools that come and go with what the owner allows:

* ``project_…`` — the web apps and projects the AI was let into (Docker › API & access): read code, search, commit,
  deploy, logs, rows of the database. The operations and their rules are apps/docker/services/access.py's: the row is
  asked again at every call, so taking the access away works in the middle of an answer.
* the owner's own tools (AI › Skills & tools): an API with a fixed address and a sealed key. The AI fills in values,
  never the address."""
import json
import logging
import re
import shlex
from urllib.parse import parse_qsl, quote, urlsplit

import requests

log = logging.getLogger("ehs.ai")
SLUG = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
FIELD = re.compile(r"\{([a-z][a-z0-9_]{0,39})\}")
ANSWER = 200_000
TYPES = ("string", "integer", "number", "boolean")


class ToolError(ValueError):
    pass


def tools():
    out = []
    try:
        out += _projects()
    except Exception:                                    # noqa: BLE001 — the AI works without them
        log.exception("project tools")
    try:
        out += _own()
    except Exception:                                    # noqa: BLE001
        log.exception("own tools")
    return out + _skills()


# ─────────────────────────────── projects ───────────────────────────────
def _projects():
    from apps.core.modules import is_enabled
    if not is_enabled("docker"):
        return []
    from apps.docker.services import access as A

    from .tools import ACT, READ, Tool
    rows = {r.target: r for r in A.ai_rows()}
    if not rows:
        return []
    may = {}
    for name, r in rows.items():
        for o in A.allowed(r):
            may.setdefault(o.name, []).append(name)

    def make(o, names):
        def fn(ctx, project="", **args):
            row = rows.get(project or (names[0] if len(names) == 1 else ""))
            if row is None:
                return {"error": f"Choose a project: {', '.join(names)}."}
            return A.run(row, o.name, args, who=f"AI for {ctx.get('user') or 'the owner'}")

        def risk(args):
            row = rows.get(args.get("project") or names[0])
            quiet = o.name == "commit" and row is not None and row.commit_to == "branch"
            look = o.name == "request" and (args.get("method") or "GET") == "GET"
            return "granted" if row is not None and (quiet or look or not row.ask_first) else "high"

        def summary(args):
            hint = args.get("message") or args.get("table") or args.get("action") or args.get("path") or ""
            return f"{args.get('project') or names[0]}: {o.name.replace('_', ' ')} {str(hint)[:160]}".strip()
        params = {"project": {"type": "string", "enum": names}, **o.params}
        return Tool(f"project_{o.name}", o.about, params, fn, kind=ACT if o.acts else READ, risk=risk, summary=summary,
                    required=(["project"] if len(names) > 1 else []) + o.required)

    def listing(ctx):
        return [{"project": n, "may": r.scopes, "commits_go": "live branch" if r.commit_to == "live" else "own branch, for review",
                 "tables": r.tables} for n, r in rows.items()]
    return [Tool("project_list", "The projects and web apps you may work on, and what you may do with each.", {}, listing)] + \
        [make(A.OPS[k], v) for k, v in may.items()]


# ─────────────────────────────── the owner's own tools ───────────────────────────────
def _own():
    from .models import AiTool
    return [as_tool(t) for t in AiTool.objects.filter(enabled=True)]


def as_tool(t):
    from .tools import ACT, READ, Tool
    params = {p["name"]: {"type": p.get("type", "string"), "description": p.get("about", "")} for p in t.params}

    def fn(ctx, **args):
        return call(t, args)
    out = Tool(t.slug, t.description, params, fn, kind=ACT if t.acts else READ, risk="high",
               summary=lambda a: f"{t.slug}: {json.dumps(a, default=str)[:200]}", required=[p["name"] for p in t.params if p.get("required")])
    out.custom = True
    return out


def check(t):
    """A tool as it may be saved, or a ToolError in plain words."""
    from .tools import REGISTRY
    if not SLUG.match(t.slug or "") or t.slug in REGISTRY or t.slug.startswith("project_") or t.slug in ("use_skill", "save_skill"):
        raise ToolError("The name: small letters, digits and _, 3 to 40 of them, and not one the box uses already.")
    if len((t.description or "").strip()) < 10:
        raise ToolError("Describe in a sentence what it does: the AI chooses its tools by that.")
    if t.method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ToolError("Choose GET, POST, PUT, PATCH or DELETE.")
    if t.url.startswith("app:"):
        from apps.docker.models import WebApp
        name, _, path = t.url[4:].partition("/")
        if not WebApp.objects.filter(name=name).exists():
            raise ToolError(f"There is no web app “{name[:40]}” on the box.")
        where = name
    else:
        u = urlsplit(t.url)
        where = u.netloc
        if u.scheme not in ("http", "https") or not u.hostname or u.username:
            raise ToolError("The address starts with https:// (or app:NAME/ for a web app of this box).")
    if "{" in where:
        raise ToolError("The host is fixed: {values} go into the path or after the question mark.")
    names = set()
    for p in t.params:
        if not re.match(r"^[a-z][a-z0-9_]{0,39}$", str(p.get("name", ""))) or p["name"] in names or p.get("type", "string") not in TYPES:
            raise ToolError(f"Parameter “{str(p.get('name'))[:30]}”: small letters, digits and _, each once.")
        names.add(p["name"])
    lost = set(FIELD.findall(t.url) + FIELD.findall(t.body or "")) - names
    if lost:
        raise ToolError(f"{{{sorted(lost)[0]}}} is used but is not in the parameters.")
    if t.body:
        try:
            json.loads(t.body)
        except ValueError:
            raise ToolError('The body is JSON; put quotes around the values: {"total": "{total}"}.') from None
    return t


def _fill_body(v, args):
    if isinstance(v, dict):
        return {k: _fill_body(x, args) for k, x in v.items()}
    if isinstance(v, list):
        return [_fill_body(x, args) for x in v]
    if isinstance(v, str):
        m = FIELD.fullmatch(v)
        if m:
            return args.get(m.group(1))
        return FIELD.sub(lambda m: str(args.get(m.group(1), "")), v)
    return v


def call(t, args):
    """Ask the API. The AI's values are quoted: they can never change the host, the path's shape or another value."""
    from .models import AiTool
    names = {p["name"] for p in t.params}
    args = {k: v for k, v in args.items() if k in names and v is not None}
    missing = [p["name"] for p in t.params if p.get("required") and p["name"] not in args]
    if missing:
        return {"error": f"missing: {', '.join(missing)}"}
    used = set(FIELD.findall(t.url))
    url = FIELD.sub(lambda m: quote(str(args.get(m.group(1), "")), safe=""), t.url)
    if any(seg in (".", "..") for seg in url.split("?")[0].split("/")):
        return {"error": "a value may not be . or .."}
    left = {k: v for k, v in args.items() if k not in used}
    kw = {}
    if t.body:
        kw["json"] = _fill_body(json.loads(t.body), args)
    elif left and t.method in ("GET", "DELETE"):
        kw["params"] = left
    elif t.method in ("POST", "PUT", "PATCH"):
        kw["json"] = left
    err = ""
    try:
        if url.startswith("app:"):
            from apps.docker.models import DockerSettings, WebApp
            from apps.docker.services.access import local_request
            if DockerSettings.get().access_stopped:
                return {"error": "All access is stopped on this box."}
            name, _, path = url[4:].partition("/")
            r = local_request(WebApp.objects.get(name=name), t.method, path, params=kw.get("params"), body=kw.get("json"),
                              headers=headers(t), stream=True)
        else:
            r = requests.request(t.method, url, headers=headers(t), timeout=(8, 40), allow_redirects=False, stream=True, **kw)
        with r:
            raw = r.raw.read(ANSWER, decode_content=True)
            try:
                data = json.loads(raw)
            except ValueError:
                data = raw.decode(r.encoding or "utf-8", "replace")
        out = {"status": r.status_code, "answer": data}
        if r.status_code >= 400:
            err = f"answered {r.status_code}"
    except Exception as e:                               # noqa: BLE001 — the AI hears it and can try another way
        err = f"{e.__class__.__name__}: {e}" if not isinstance(e, requests.RequestException) else f"no answer ({e.__class__.__name__})"
        for v in headers(t).values():                    # a key never travels in an error
            err = err.replace(v, "••••")
        out = {"error": err[:300]}
    from django.db.models import F
    AiTool.objects.filter(pk=t.pk).update(calls=F("calls") + 1, last_error=err[:200])
    return out


def headers(t):
    from apps.devices.models import decrypt
    if not t.headers_enc:
        return {}
    try:
        return {str(k): str(v) for k, v in json.loads(decrypt(t.headers_enc) or "{}").items()}
    except ValueError:
        return {}


def set_headers(t, h):
    from apps.devices.models import encrypt
    t.headers_enc = encrypt(json.dumps(h)) if h else ""


def header_lines(text):
    out = {}
    for ln in (text or "").splitlines():
        if ln.strip():
            k, colon, v = ln.partition(":")
            if not colon or not re.match(r"^[A-Za-z0-9-]{1,60}$", k.strip()):
                raise ToolError(f"A header is “Name: value”, not “{ln[:40]}”.")
            out[k.strip()] = v.strip()
    return out


def from_curl(text):
    """The curl line of an API's documentation → what the form needs. Values in the query, the body, and numbers in the
    path become parameters."""
    try:
        argv = shlex.split((text or "").replace("\\\r\n", " ").replace("\\\n", " "))
    except ValueError:
        raise ToolError("The curl line is not complete (a quote is missing).") from None
    if not argv or not argv[0].endswith("curl"):
        raise ToolError("Paste a line that starts with curl.")
    url, method, heads, data, i = "", "", {}, "", 1
    while i < len(argv):
        a = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if a in ("-X", "--request"):
            method, i = nxt.upper(), i + 1
        elif a in ("-H", "--header"):
            heads.update(header_lines(nxt))
            i += 1
        elif a in ("-d", "--data", "--data-raw", "--data-binary", "--json"):
            data, i = nxt, i + 1
        elif a in ("-u", "--user"):
            import base64
            heads["Authorization"] = "Basic " + base64.b64encode(nxt.encode()).decode()
            i += 1
        elif a in ("--url",):
            url, i = nxt, i + 1
        elif not a.startswith("-") and not url:
            url = a
        i += 1
    u = urlsplit(url if "://" in url else "https://" + url)
    if not u.hostname:
        raise ToolError("There is no address in that curl line.")
    params, segs = [], []

    def add(name, value, required=False):
        base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "value"
        base = base if base[0].isalpha() else "v_" + base
        n, k = base[:36], 2
        while any(p["name"] == n for p in params):
            n, k = f"{base[:34]}_{k}", k + 1
        kind = "boolean" if isinstance(value, bool) else "integer" if isinstance(value, int) else "number" if isinstance(value, float) else "string"
        params.append({"name": n, "type": kind, "about": f"for example {value}"[:120], "required": required})
        return "{" + n + "}"
    for s in u.path.split("/"):
        segs.append(add("id", int(s), True) if s.isdigit() else s)
    query = "&".join(f"{quote(k)}={add(k, v)}" for k, v in parse_qsl(u.query, keep_blank_values=True))
    body = ""
    if data:
        try:
            j = json.loads(data)
        except ValueError:
            raise ToolError("Its data is not JSON: only JSON APIs work here.") from None
        body = json.dumps({k: add(k, v, True) if isinstance(v, (str, int, float, bool)) else v for k, v in j.items()} if isinstance(j, dict) else j)
    heads = {k: v for k, v in heads.items() if k.lower() not in ("content-type", "accept", "user-agent", "host")}
    method = method or ("POST" if data else "GET")
    return {"slug": re.sub(r"[^a-z0-9]+", "_", (u.hostname.split(".")[-2] if u.hostname.count(".") else u.hostname) + "_" +
                           next((s for s in reversed(u.path.split("/")) if s and not s.isdigit()), "api")).strip("_").lower()[:40],
            "method": method, "url": f"{u.scheme}://{u.netloc}{'/'.join(segs)}" + (f"?{query}" if query else ""), "params": params,
            "body": body, "headers": heads, "acts": method != "GET"}


# ─────────────────────────────── skills, as tools ───────────────────────────────
def _skills():
    from .models import AiSkill
    from .tools import ACT, READ, Tool

    def use(ctx, name):
        s = AiSkill.objects.filter(slug=name, enabled=True).first()
        return {"skill": s.slug, "instructions": s.instructions} if s else {"error": "no such skill"}

    def save(ctx, name, title, when, instructions):
        slug = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:40]
        if len(slug) < 3 or len(str(instructions)) < 30:
            raise ToolError("A skill needs a name and its steps.")
        s, made = AiSkill.objects.update_or_create(slug=slug, defaults={"title": str(title)[:80], "when": str(when)[:240],
                                                                        "instructions": str(instructions)[:12000],
                                                                        "created_by": f"AI for {ctx.get('user', '')}"[:60]})
        return {"saved": f"/{s.slug}", "new": made}
    out = [Tool("save_skill", "Save a way of working as a skill, when the owner asks to remember how something is done. The owner approves it.",
                {"name": {"type": "string", "description": "short-name-with-dashes"}, "title": {"type": "string"},
                 "when": {"type": "string", "description": "one sentence: when to use it"},
                 "instructions": {"type": "string", "description": "the steps, in Markdown"}},
                save, kind=ACT, risk="high", summary=lambda a: f"Save the skill /{a.get('name', '')}: {a.get('when', '')}"[:290],
                required=("name", "title", "when", "instructions"))]
    if AiSkill.objects.filter(enabled=True).exists():
        out.append(Tool("use_skill", "Read a skill's instructions before you do what it is for.", {"name": {"type": "string"}}, use,
                        kind=READ, required=("name",)))
    return out
