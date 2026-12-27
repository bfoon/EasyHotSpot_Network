"""What the program does, and why. Read from the code itself: its addresses, its records, the services it talks to, its
timed jobs, its own explanations (README, docstrings) — and from Git, which knows when a part came and what for.

→ a map: doors (addresses) → parts → records and outside services, a story in plain words, and a line for every file."""
import ast
import json
import re
from collections import Counter, defaultdict

LANG = {"py": "Python", "js": "JavaScript", "jsx": "JavaScript", "mjs": "JavaScript", "cjs": "JavaScript", "ts": "TypeScript", "tsx": "TypeScript", "vue": "Vue", "svelte": "Svelte", "php": "PHP", "html": "HTML",
        "htm": "HTML", "css": "CSS", "scss": "CSS", "dart": "Dart", "java": "Java", "kt": "Kotlin", "go": "Go", "rs": "Rust", "rb": "Ruby", "cs": "C#", "c": "C", "h": "C", "cpp": "C++", "swift": "Swift", "sh": "Shell", "sql": "SQL"}
OUTSIDE = (("Twilio (texts, calls)", r"\btwilio\b"), ("Firebase", r"\bfirebase|\bfcm\b|google-services\.json"), ("Stripe (payments)", r"\bstripe\b"), ("PayPal (payments)", r"\bpaypal"),
           ("Wave (payments)", r"\bapi\.wave\.com|\bwave_(api|checkout)"), ("ModemPay (payments)", r"modempay"), ("Flutterwave (payments)", r"flutterwave"), ("Paystack (payments)", r"paystack"),
           ("WhatsApp", r"graph\.facebook\.com|callmebot|\bwhatsapp"), ("Telegram", r"api\.telegram\.org|\btelebot|python-telegram"), ("E-mail", r"\bsend_mail\(|smtplib|EMAIL_HOST|nodemailer|EmailMessage\(|EmailMultiAlternatives"),
           ("Google Maps", r"maps\.googleapis|google\.maps"), ("OpenStreetMap", r"openstreetmap|leaflet|nominatim"), ("Amazon S3", r"\bboto3\b|aws-sdk|S3Boto"), ("OpenAI", r"\bopenai\b"), ("Anthropic", r"\banthropic\b"),
           ("Africa's Talking", r"africastalking"), ("OneSignal", r"onesignal"), ("Sentry", r"sentry_sdk|@sentry"), ("Google sign-in", r"accounts\.google\.com|google-auth|GoogleOAuth"), ("GitHub", r"api\.github\.com"),
           ("MikroTik routers", r"routeros|librouteros|mikrotik"), ("Redis", r"\bredis\b|channels_redis"), ("Live connections (WebSocket)", r"\bchannels\b|WebsocketConsumer|socket\.io|\bnew WebSocket\("))
PERSONAL = (("phone numbers", r"phone|mobile|msisdn|whatsapp"), ("e-mail addresses", r"e_?mail"), ("passwords", r"^password|passcode|^pin$"), ("home or work addresses", r"address|street|^city$|postcode"),
            ("places (GPS)", r"latitude|longitude|^lat$|^lng$|^lon$|location|coords"), ("birthdays", r"birth|^dob$|^age$"), ("ID documents", r"passport|national_id|id_card|id_number|^ssn$|^tin$"),
            ("photos", r"photo|avatar|selfie|portrait|face"), ("health", r"blood|medical|diagnos|allerg|health"), ("payments", r"amount|^price|balance|card_|iban|account_number|salary"), ("messages", r"^message|^body$|^comment"))
VERBS = {"add": "add", "create": "make", "new": "make", "edit": "change", "update": "change", "change": "change", "delete": "delete", "remove": "remove", "list": "see all", "detail": "open", "view": "see", "show": "see",
         "login": "sign in", "logout": "sign out", "register": "register", "signup": "register", "send": "send", "upload": "upload", "download": "download", "export": "export", "import": "import", "search": "search",
         "approve": "approve", "reject": "reject", "assign": "assign", "pay": "pay", "checkout": "pay", "print": "print", "report": "see reports", "dashboard": "see an overview", "home": "see the start page", "index": "see the start page",
         "toggle": "switch on or off", "cancel": "cancel", "trigger": "raise", "resolve": "resolve", "accept": "accept", "track": "follow", "subscribe": "subscribe", "reset": "reset", "scan": "scan", "sync": "keep in step"}
SMALL = {"the", "a", "of", "to", "api", "view", "views", "page", "by", "for", "get", "post", "json", "ajax", "do", "my", "all", "and", "htmx", "partial", "modal"}


def _const(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


# ------------------------------------------------------------------ the doors: addresses of the app
def django_routes(proj):
    out, seen = [], set()
    mods = {m.path: m for m in proj.mods.values() if re.search(r"(^|/)urls(_\w+)?\.py$|/urls/|urlpatterns", m.path) or "urlpatterns" in m.text}
    if not mods:
        return out
    included = set()

    def entries(m):
        """(call, line) of every path()/re_path()/url() in this file; and router.register()"""
        for n in ast.walk(m.tree):
            if isinstance(n, ast.Call):
                f = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ""
                if f in ("path", "re_path", "url") and len(n.args) >= 2:
                    yield "path", n
                elif f == "register" and len(n.args) >= 2 and _const(n.args[0]) is not None and "admin" not in ast.unparse(n.func):
                    yield "router", n

    def inc_target(n):
        if isinstance(n, ast.Call) and (n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")) == "include" and n.args:
            a = n.args[0]
            a = a.elts[0] if isinstance(a, ast.Tuple) and a.elts else a
            return _const(a) or ast.unparse(a)
        return None

    def walk(m, prefix, wrap, depth):
        if depth > 6 or (m.path, prefix) in seen:
            return
        seen.add((m.path, prefix))
        for kind, n in entries(m):
            raw = _const(n.args[0])
            if raw is None:
                continue
            url = prefix + re.sub(r"^\^|\$$", "", raw)
            if kind == "router":
                url += "/"
            view = n.args[1]
            inc = inc_target(view)
            if inc:
                t = proj._mod(inc)
                if t is not None and t.path in mods:
                    included.add(t.path)
                    walk(t, url, wrap, depth + 1)
                continue
            w, text = view, []
            while isinstance(w, ast.Call) and not (isinstance(w.func, ast.Attribute) and w.func.attr == "as_view"):
                if not w.args or not isinstance(w.args[0], (ast.Name, ast.Attribute, ast.Call)):
                    w = w.func                                   # page("repos"): a function that makes the view
                    break
                text.append(ast.unparse(w.func))                # login_required(view), cache_page(60)(view)
                w = w.args[0]
            if isinstance(w, ast.Call):
                w = w.func.value
            name = ast.unparse(w)
            hit = proj.target(m, name) or _class(proj, m, name)
            out.append({"url": "/" + re.sub(r"\(\?P<(\w+)>[^)]*\)", r"<\1>", url).replace("\\", "").lstrip("/"), "fn": hit[1] if hit else name.rsplit(".", 1)[-1], "path": hit[0].path if hit else "",
                        "at": m.path, "line": n.lineno, "wrap": " ".join(text), "name": next((_const(k.value) for k in n.keywords if k.arg == "name"), "") or ""})
    roots = [m for m in mods.values() if any(re.search(rf"ROOT_URLCONF\s*=\s*[\"']{re.escape(m.path[:-3].replace('/', '.').split('.', 0)[0])}", x.text) for x in proj.mods.values())]
    roots = roots or [m for m in mods.values() if "admin.site.urls" in m.text] or sorted(mods.values(), key=lambda m: m.path.count("/"))[:1]
    for m in roots:
        walk(m, "", "", 0)
    for m in mods.values():                                      # whatever nobody includes is shown all the same
        if m.path not in included and m not in roots:
            walk(m, "", "", 0)
    return out[:3000]


def _class(proj, m, name):
    if name in m.classes:
        return m, name
    head, _, rest = name.partition(".")
    if head in m.imports:
        src, what = m.imports[head]
        if src.startswith("."):
            up = len(src) - len(src.lstrip("."))
            pk = m.path.split("/")[:-1]
            pk = pk[:len(pk) - (up - 1)] if up > 1 else pk
            src = ".".join(pk + ([src.lstrip(".")] if src.lstrip(".") else []))
        for full, c in ((src, what), (f"{src}.{what}", rest)):
            t = proj._mod(full)
            if t is not None and c in t.classes:
                return t, c
            if t is not None and c in t.imports:                 # views/__init__.py that gathers them
                got = proj.target(t, c) or _class(proj, t, c)
                if got:
                    return got
    return None


def other_routes(proj, texts):
    out = []
    for m in proj.mods.values():
        for q, fn in m.funcs.items():
            for d in fn.decorator_list:
                if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("route", "get", "post", "put", "delete", "patch") and d.args and (_const(d.args[0]) or "").startswith("/"):
                    out.append({"url": _const(d.args[0]), "fn": q, "path": m.path, "at": m.path, "line": d.lineno, "wrap": "", "name": "", "how": d.func.attr.upper().replace("ROUTE", "")})
    for path, text in texts.items():
        ext = path.rsplit(".", 1)[-1]
        if ext in ("js", "ts", "mjs", "cjs") and re.search(r"express|koa|fastify|Router\(", text):
            for m in re.finditer(r"\b(?:app|router|server|fastify|api)\.(get|post|put|patch|delete|all)\(\s*['\"`](/[^'\"`]*)['\"`]\s*,?([^\n]*)", text):
                out.append({"url": m.group(2), "fn": "", "path": path, "at": path, "line": text.count("\n", 0, m.start()) + 1, "wrap": m.group(3)[:200], "name": "", "how": m.group(1).upper(),
                            "guarded": bool(re.search(r"auth|protect|verify|isAdmin|requireUser|jwt", m.group(3), re.I))})
        elif ext == "php" and "Route::" in text:
            for m in re.finditer(r"Route::(get|post|put|patch|delete|any|resource)\(\s*['\"]([^'\"]*)['\"]", text):
                out.append({"url": "/" + m.group(2).lstrip("/"), "fn": "", "path": path, "at": path, "line": text.count("\n", 0, m.start()) + 1, "wrap": "", "name": "", "how": m.group(1).upper(), "guarded": "auth" in text})
    return out[:2000]


# ------------------------------------------------------------------ what it keeps
def models(proj):
    out = []
    bases = {}
    for m in proj.mods.values():
        for c in m.classes.values():
            bases[c.name] = " ".join(ast.unparse(b) for b in c.bases)

    def is_model(name, depth=0):
        b = bases.get(name, "")
        return bool(re.search(r"\bmodels\.Model\b|\bModel\b|db\.Model|AbstractUser|AbstractBaseUser|TimeStampedModel|\bBase\b|SQLModel|Document\b", b)) or depth < 4 and any(is_model(x.rsplit(".", 1)[-1], depth + 1) for x in re.findall(r"[\w.]+", b) if x.rsplit(".", 1)[-1] in bases)
    for m in proj.mods.values():
        if re.search(r"(^|/)(tests?|migrations)(/|\.py)", m.path) or not re.search(r"model|db|schema|entit", m.path + m.text[:3000]):
            continue
        for c in m.classes.values():
            if not is_model(c.name):
                continue
            fields, links = [], []
            for x in c.body:
                n, v = (x.targets[0], x.value) if isinstance(x, ast.Assign) and len(x.targets) == 1 else (x.target, x.value) if isinstance(x, ast.AnnAssign) else (None, None)
                if not isinstance(n, ast.Name) or not isinstance(v, ast.Call):
                    continue
                kind = ast.unparse(v.func).rsplit(".", 1)[-1]
                if re.search(r"Field|Key|Column|relationship|OneToOne|ManyToMany", kind):
                    fields.append(n.id)
                    if v.args and re.search(r"ForeignKey|OneToOne|ManyToMany|relationship", kind):
                        links.append(ast.unparse(v.args[0]).strip("'\"").rsplit(".", 1)[-1])
            meta = [x for x in c.body if isinstance(x, ast.ClassDef) and x.name == "Meta"]
            if meta and "abstract = True" in ast.unparse(meta[0]):
                continue
            out.append({"name": c.name, "path": m.path, "line": c.lineno, "fields": fields[:60], "links": links, "doc": (ast.get_docstring(c) or "").split("\n")[0][:160]})
    return out[:400]


def spoken(name):
    """DistressAlarm, send_alarm → "distress alarm", "send alarm" """
    return re.sub(r"[_\W]+", " ", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)).strip().lower()


def _does(fn):
    w = [x for x in spoken(fn.split(".")[0]).split() if x not in SMALL]
    if not w:
        return ""
    for i, x in enumerate(w):
        if x in VERBS:
            rest = " ".join(w[:i] + w[i + 1:])
            v = VERBS[x]
            rest = re.sub(r"[^aeiou]y$", lambda m: m.group(0)[0] + "ie", rest) + "s" if v == "see all" and rest and not rest.endswith("s") else rest
            return f"{v} {rest}".strip() if v.split()[0] in ("add", "make", "change", "delete", "remove", "open", "see", "send", "upload", "download", "export", "import", "search", "approve", "reject", "assign", "print",
                                                             "cancel", "raise", "resolve", "accept", "follow", "reset", "scan", "switch", "keep") and not v.startswith(("see an", "see the", "see reports")) else v
    return ""


def part_of(path):
    """The part of the project a file belongs to: its Django app, or its first folder that means something."""
    bits = path.split("/")[:-1]
    bits = [b for b in bits if b not in ("apps", "src", "app", "lib", "server", "backend", "frontend", "services", "views", "models", "api", "management", "commands", "templates", "static", "tests", "components", "pages", "routes", "controllers", "main", "java", "kotlin")]
    return bits[0] if bits else "main"


def look(proj, texts, files, log, ask=None):
    """ask(routes) may write into each address whether it asks for a sign-in (pycode.doors)."""
    routes = django_routes(proj)
    django = bool(routes) or any("INSTALLED_APPS" in m.text for m in proj.mods.values())
    routes += other_routes(proj, texts)
    if ask:
        ask(routes)
    recs = models(proj)
    all_text = {**{m.path: m.text for m in proj.mods.values()}, **texts}
    code = {p: t for p, t in all_text.items() if not re.search(r"(^|/)(tests?|migrations|docs?)/|(^|/)test_|\.(md|txt|lock)$", p)}
    outside = {}
    for label, rx in OUTSIDE:
        c = re.compile(rx, re.I if label not in ("E-mail",) else 0)
        hits = [p for p, t in code.items() if c.search(t)]
        if hits:
            outside[label] = hits[:40]
    personal = {}
    for what, rx in PERSONAL:
        c = re.compile(rx, re.I)
        w = sorted({r["name"] for r in recs if any(c.search(f) for f in r["fields"])})
        if w:
            personal[what] = w[:8]
    jobs = []
    for m in proj.mods.values():
        for q, fn in m.funcs.items():
            if any(re.search(r"\b(shared_task|task|periodic_task|scheduled_job|cron)\b", ast.unparse(d)) for d in fn.decorator_list):
                jobs.append({"name": q, "path": m.path, "line": fn.lineno, "doc": (ast.get_docstring(fn) or "").split("\n")[0][:160]})
        if "/management/commands/" in m.path and not m.path.endswith("__init__.py"):
            h = re.search(r"help\s*=\s*[\"'(]+([^\"']{3,160})", m.text)
            jobs.append({"name": m.path.rsplit("/", 1)[-1][:-3], "path": m.path, "line": 1, "doc": h.group(1) if h else "", "command": True})
    parts = _parts(proj, routes, recs, outside, files, code, log)
    readme = next((t for p, t in texts.items() if re.fullmatch(r"readme(\.\w+)?", p, re.I)), "")
    intro = next((re.sub(r"[*_`>#\[\]]|\(http[^)]*\)", "", b).strip() for b in re.split(r"\n\s*\n", readme) if len(b) > 40 and not re.match(r"\s*(#|!\[|\[!|```|<|\||[-*] )", b)), "")
    return {"django": django, "routes": [{k: r.get(k, "") for k in ("url", "fn", "path", "line", "guarded", "writes", "how")} for r in routes[:600]], "models": recs[:200], "outside": {k: len(v) for k, v in outside.items()},
            "personal": personal, "jobs": jobs[:80], "parts": parts, "intro": re.sub(r"\s+", " ", intro)[:500]}, routes


def _parts(proj, routes, recs, outside, files, code, log):
    by = defaultdict(lambda: {"files": 0, "lines": 0, "routes": [], "models": [], "outside": [], "uses": Counter()})
    for p, n in files.items():
        if p in code:
            by[part_of(p)]["files"] += 1
            by[part_of(p)]["lines"] += n
    names = {r["name"]: part_of(r["path"]) for r in recs}
    for r in routes:
        by[part_of(r["path"] or r["at"])]["routes"].append(r)
    for r in recs:
        by[part_of(r["path"])]["models"].append(r["name"])
    for label, ps in outside.items():
        for p in ps:
            if label not in by[part_of(p)]["outside"]:
                by[part_of(p)]["outside"].append(label)
    for m in proj.mods.values():
        me = part_of(m.path)
        for n, (src, what) in m.imports.items():
            if what in names and names[what] != me:
                by[me]["uses"][names[what]] += 1
    out = []
    for k, d in by.items():
        if not d["routes"] and not d["models"] and d["lines"] < 40:
            continue
        born = [c for c in log if k in c["parts"]]
        does = [x for x in dict.fromkeys(_does(r["fn"]) for r in d["routes"]) if x]
        doc = next(((ast.get_docstring(m.tree) or "").split("\n\n")[0] for m in sorted(proj.mods.values(), key=lambda m: ("views" not in m.path, len(m.path))) if part_of(m.path) == k and ast.get_docstring(m.tree)), "")
        out.append({"key": k, "files": d["files"], "lines": d["lines"], "doors": len(d["routes"]), "open": sum(1 for r in d["routes"] if not r.get("guarded")), "models": d["models"][:24], "outside": d["outside"], "does": does[:9],
                    "uses": [u for u, _n in d["uses"].most_common(6)], "doc": re.sub(r"\s+", " ", doc)[:300],
                    "since": born[-1]["when"] if born else "", "changed": born[0]["when"] if born else "", "commits": len(born),
                    "why": [{"text": c["text"], "when": c["when"], "sha": c["sha"]} for c in _telling(born)]})
    return sorted(out, key=lambda x: (-x["doors"], -x["lines"]))[:40]


def _telling(cs):
    """The commit messages that say something: "Add panic button for members", not "hotfix"."""
    good = [c for c in cs if len(c["text"].split()) >= 3 and not re.match(r"(?i)^(merge|wip|update|fix|hotfix|test|changes?|initial commit)\b\s*(branch.*|\w*)$", c["text"])]
    first = good[-1:] if good else []
    return ([*first, *[c for c in good if c not in first]])[:4]


def history(text):
    """git log --format=%x01%H%x02%cs%x02%s --name-only → [{"sha", "when", "text", "parts", "files"}], newest first"""
    out = []
    for block in text.split("\x01")[1:]:
        head, _, names = block.partition("\n")
        sha, when, said = (head.split("\x02") + ["", ""])[:3]
        fs = [f for f in names.split("\n") if f]
        out.append({"sha": sha[:10], "when": when, "text": said[:160], "parts": {part_of(f) for f in fs}, "files": fs[:400]})
    return out


def says(path, mod=None, text=""):
    """What a file is for, in one line."""
    if mod is not None:
        d = (ast.get_docstring(mod.tree) or "").split("\n")[0].strip()
        if len(d) > 12:
            return d[:200]
    name = path.rsplit("/", 1)[-1]
    p = part_of(path)
    std = {"models.py": f"The records {p} keeps", "views.py": f"What {p} answers when somebody opens a page", "urls.py": f"The addresses of {p}", "admin.py": f"How {p} shows in the admin pages", "forms.py": f"The forms of {p}",
           "serializers.py": f"How {p} speaks to apps (API)", "tasks.py": f"Work {p} does in the background", "settings.py": "The settings of the whole app", "consumers.py": f"Live connections of {p}", "signals.py": f"What happens by itself when a record of {p} changes",
           "manage.py": "Starts the app's own commands", "wsgi.py": "Where the web server starts the app", "asgi.py": "Where the web server starts the app", "package.json": "The app's libraries and commands", "Dockerfile": "How the app is built"}
    if name in std:
        return std[name]
    if mod is not None:
        cl, fn = list(mod.classes)[:3], [f for f in mod.funcs if "." not in f and not f.startswith("_")][:4]
        if cl or fn:
            return ("Has " + ", ".join([spoken(c) for c in cl] + [spoken(f) for f in fn]))[:200]
    m = re.search(r"\A\s*(?:/\*+|//|<!--|\{#)\s*(.{12,200}?)(?:\*/|-->|#\}|\n)", text)
    said = m.group(1).strip(" *=-#/") if m else ""
    return said if len(re.findall(r"[^\W\d_]", said)) > 8 else ""


def story(name, d, langs):
    """A few sentences a person who does not write code understands."""
    out = []
    main = " and ".join([k for k, _n in langs if k not in ("HTML", "CSS", "Shell", "SQL")][:2]) or " and ".join(k for k, _n in langs[:2]) or "code"
    what = "web app" if d["routes"] else "program"
    out.append(f"{name} is a {what} written in {main}" + (" with Django" if d["django"] else "") + "." + (f" {d['intro']}" if d["intro"] else ""))
    can = [x for p in d["parts"] for x in p["does"]]
    can = list(dict.fromkeys(can))[:10]
    if can:
        out.append("People can " + (", ".join(can[:-1]) + " and " + can[-1] if len(can) > 1 else can[0]) + ".")
    if d["models"]:
        top = Counter(x for m in d["models"] for x in m["links"])
        big = sorted(d["models"], key=lambda m: (-top[m["name"]], -len(m["fields"])))[:6]
        out.append(f"It keeps {len(d['models'])} kinds of records. The most important: " + ", ".join(spoken(m["name"]) for m in big) + ".")
    if d["personal"]:
        out.append("It holds things about people: " + ", ".join(d["personal"]) + ". These need the best care.")
    if d["outside"]:
        out.append("It talks to " + ", ".join(list(d["outside"])[:8]) + ".")
    live = [j for j in d["jobs"] if not j.get("command")]
    if live:
        out.append(f"{len(live)} job{'s' if len(live) > 1 else ''} run{'' if len(live) > 1 else 's'} in the background" + (f", such as {spoken(live[0]['name'])}." if live else "."))
    if d["routes"]:
        o = sum(1 for r in d["routes"] if not r.get("guarded"))
        out.append(f"It has {len(d['routes'])} addresses; {o} of them open without signing in." if d["django"] or any(r.get("guarded") for r in d["routes"]) else f"It has {len(d['routes'])} addresses.")
    return out


def package(text):
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}
